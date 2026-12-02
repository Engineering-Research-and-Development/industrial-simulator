"""Scenario loading/saving (configuration) and checkpoints (full runtime state).

* **Scenarios** are JSON documents describing product types, recipes, production orders,
  assets, conveyors, layout positions and the RNG seed. Loading a scenario creates a fresh
  simulation at t=0 (this is also how *reset* works).
* **Checkpoints** capture the complete runtime state – active products and locations,
  in-progress cycles and reservations, scheduled events, RNG state, histories and records –
  using Python ``pickle``. Restoring resumes exactly where the checkpoint was taken without
  duplicating products or re-executing scheduled operations. Checkpoints are only written to
  and read from the server-side ``checkpoints`` directory by name; never load checkpoint
  files from untrusted sources.
"""

from __future__ import annotations

import json
import pickle
import re
from pathlib import Path

from .assets import Conveyor
from .engine import DEFAULT_ORDER_ID, Simulation
from .errors import ConflictError, NotFoundError, StorageError, ValidationError
from .industrial.catalogue import Catalogue
from .migrations import CURRENT_FORMAT, migrate_scenario
from .storage import BUILTIN_SCENARIO_DIR, DEFAULT_CHECKPOINT_DIR, atomic_write, fs_errors

SCENARIO_DIR = BUILTIN_SCENARIO_DIR
CHECKPOINT_DIR = DEFAULT_CHECKPOINT_DIR
_NAME = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
SCENARIO_FORMAT = CURRENT_FORMAT


def export_scenario(sim: Simulation) -> dict:
    assets, conveyors = [], []
    ind = sim.industrial.to_scenario()
    for a in sim.assets.values():
        entry = {"id": a.id, "kind": a.kind, "name": a.name, "config": a.to_config_dict(),
                 "position": dict(a.position)}
        if a.id in ind["bindings"]:
            entry["industrial"] = ind["bindings"][a.id]
        if a.id in ind["sync"]:
            entry["sync"] = ind["sync"][a.id]
        if isinstance(a, Conveyor):
            entry["source"] = {"asset_id": a.source[0], "port": a.source[1]}
            entry["target"] = {"asset_id": a.target[0], "port": a.target[1]}
            conveyors.append(entry)
        else:
            assets.append(entry)
    out = {
        "format": SCENARIO_FORMAT,
        "name": sim.name,
        **({"description": sim.description} if getattr(sim, "description", "") else {}),
        "seed": sim.seed,
        "catalogue": sim.catalogue.to_dict(),
        "product_types": [p.to_dict() for p in sim.product_types.values()],
        "recipes": [r.to_dict() for r in sim.recipes.values()],
        "production_orders": [o.to_dict() for o in sim.orders.values() if o.id != DEFAULT_ORDER_ID],
        "assets": assets + conveyors,
    }
    if ind["asset_types"]:
        out["asset_types"] = ind["asset_types"]
    ds = sim.datasets.to_scenario()
    if ds["sessions"] or ds["continuous"]["enabled"]:
        out["datasets"] = ds
    return out


def load_scenario(data: dict, *, seed: int | None = None, event_log_limit: int | None = None) -> Simulation:
    """Build a new simulation from a scenario document. Raises ValidationError atomically.

    Older formats are migrated first (:func:`simulator.migrations.migrate_scenario`); the migration
    report is kept on ``sim.migration_report``. Migration conflicts raise ``MigrationError``."""
    data, report = migrate_scenario(data)
    for key in ("product_types", "production_orders", "recipes", "assets", "asset_types"):
        if not isinstance(data.get(key, []), list):
            raise ValidationError(f"'{key}' must be a list")
    s = data.get("seed") if seed is None else seed
    if s is not None and (isinstance(s, bool) or not isinstance(s, int)):
        raise ValidationError("seed must be an integer or null")
    sim = Simulation(s, event_log_limit=event_log_limit, name=str(data.get("name") or "untitled"))
    sim.description = str(data.get("description") or "")
    sim.migration_report = report
    try:
        sim.catalogue = Catalogue.from_dict(data.get("catalogue"))
        for pt in data.get("product_types", []):
            sim.add_product_type(pt)
        for o in data.get("production_orders", []):
            sim.add_order(o)
        for r in data.get("recipes", []):
            sim.add_recipe(r)
        sim.industrial.load_types(data.get("asset_types", []))
        items = data.get("assets", [])
        if not isinstance(items, list):
            raise ValidationError("assets must be a list")
        for a in items:
            if a.get("kind") != "conveyor":
                sim.add_asset(a.get("kind"), a.get("name", a.get("id", "")), a.get("config") or {},
                              asset_id=a.get("id"), position=a.get("position"))
        for a in items:
            if a.get("kind") == "conveyor":
                sim.add_conveyor(a.get("name", a.get("id", "")), a.get("source"), a.get("target"),
                                 a.get("config") or {}, asset_id=a.get("id"), position=a.get("position"))
        for a in items:
            if a.get("industrial") or a.get("sync"):
                aid = a.get("id")
                if aid not in sim.assets:
                    raise ValidationError("assets with industrial or sync settings need an explicit id")
                sim.industrial.restore_binding(aid, a.get("industrial"), a.get("sync"))
        sim.datasets.load(data.get("datasets"))
    except ValidationError:
        raise
    except (AttributeError, TypeError, KeyError) as exc:
        raise ValidationError(f"malformed scenario: {exc}") from exc
    return sim


def _parse_scenario_file(path: Path, scenario_id: str) -> dict:
    with fs_errors(f"read scenario '{scenario_id}'", path):
        text = path.read_text(encoding="utf-8")
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"scenario file '{path.name}' is not valid JSON "
                              f"(line {exc.lineno}, column {exc.colno}: {exc.msg})") from None
    except UnicodeDecodeError:
        raise ValidationError(f"scenario file '{path.name}' is not UTF-8 text") from None
    if not isinstance(doc, dict):
        raise ValidationError(f"scenario file '{path.name}' must contain a JSON object")
    return doc


def list_builtin_scenarios(directory: Path | None = None) -> list[dict]:
    """List the scenario files. Unreadable or invalid files are reported with ``valid: false`` and an ``error``."""
    d = directory or SCENARIO_DIR
    with fs_errors("list scenarios", d):
        if not d.is_dir():
            return []
        paths = sorted(p for p in d.glob("*.json") if _NAME.match(p.stem))
    out = []
    for path in paths:
        try:
            doc = _parse_scenario_file(path, path.stem)
            out.append({"id": path.stem, "name": doc.get("name", path.stem),
                        "description": doc.get("description", ""), "valid": True})
        except (ValidationError, StorageError, NotFoundError) as exc:
            out.append({"id": path.stem, "name": path.stem, "description": "", "valid": False, "error": str(exc)})
    return out


def _scenario_path(scenario_id: str, directory: Path | None = None) -> Path:
    if not isinstance(scenario_id, str) or not _NAME.match(scenario_id):
        raise ValidationError("scenario id must be 1-64 chars of letters, digits, '_' or '-'")
    return (directory or SCENARIO_DIR) / f"{scenario_id}.json"


def read_builtin_scenario(scenario_id: str, directory: Path | None = None) -> dict:
    path = _scenario_path(scenario_id, directory)
    if not path.is_file():
        raise NotFoundError(f"unknown scenario '{scenario_id}' (no file {path.name} in the scenario directory)")
    return _parse_scenario_file(path, scenario_id)


def scenario_exists(scenario_id: str, directory: Path | None = None) -> bool:
    return _scenario_path(scenario_id, directory).is_file()


def write_scenario(doc: dict, scenario_id: str, directory: Path | None = None, *, overwrite: bool = True) -> Path:
    """Atomically write a scenario document to ``<directory>/<scenario_id>.json``."""
    path = _scenario_path(scenario_id, directory)
    if not overwrite and path.exists():
        raise ConflictError(f"scenario '{scenario_id}' already exists")
    return atomic_write(path, json.dumps(doc, indent=2, ensure_ascii=False) + "\n",
                        action=f"save scenario '{scenario_id}'")


def rename_scenario_file(old_id: str, new_id: str, directory: Path | None = None, *, doc: dict | None = None) -> Path:
    """Rename ``old_id`` to ``new_id`` (never overwriting); ``doc`` replaces the content when given."""
    src, dst = _scenario_path(old_id, directory), _scenario_path(new_id, directory)
    if not src.is_file():
        raise NotFoundError(f"unknown scenario '{old_id}'")
    if src == dst:
        if doc is not None:
            write_scenario(doc, new_id, directory)
        return dst
    if dst.exists():
        raise ConflictError(f"scenario '{new_id}' already exists")
    if doc is not None:
        write_scenario(doc, new_id, directory, overwrite=False)
        with fs_errors(f"remove the old scenario file '{old_id}'", src):
            src.unlink()
    else:
        with fs_errors(f"rename scenario '{old_id}' to '{new_id}'", src):
            src.replace(dst)
    return dst


def delete_scenario(scenario_id: str, directory: Path | None = None) -> None:
    path = _scenario_path(scenario_id, directory)
    if not path.is_file():
        raise NotFoundError(f"unknown scenario '{scenario_id}'")
    with fs_errors(f"delete scenario '{scenario_id}'", path):
        path.unlink()


def new_scenario(current: Simulation, *, name: str, description: str = "", seed: int | None = None,
                 keep_catalog: bool = True, keep_asset_types: bool = True) -> Simulation:
    """A fresh, empty plant (no assets, conveyors or dataset sessions) at t=0.

    The data catalogue of ``current`` is always carried over. The catalogues of ``current`` – product types, recipes, production orders and (optionally) asset
    types – are carried over; the per-kind default asset types always exist in the new scenario."""
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("scenario name must be a non-empty string")
    src = export_scenario(current)
    doc = {"format": SCENARIO_FORMAT, "name": name.strip(), "description": str(description or ""),
           "seed": src["seed"] if seed is None else seed, "catalogue": src["catalogue"], "assets": []}
    if keep_catalog:
        doc.update(product_types=src["product_types"], recipes=src["recipes"],
                   production_orders=src["production_orders"])
    if keep_asset_types and src.get("asset_types"):
        doc["asset_types"] = src["asset_types"]
    sim = load_scenario(doc)
    sim.industrial.ensure_default_types()
    return sim


def _checkpoint_path(name: str, directory: Path | None = None) -> Path:
    if not _NAME.match(name or ""):
        raise ValidationError("checkpoint name must be 1-64 chars of letters, digits, '_' or '-'")
    return (directory or CHECKPOINT_DIR) / f"{name}.ckpt"


def dump_simulation(sim: Simulation, path: Path, *, action: str) -> Path:
    return atomic_write(path, pickle.dumps(sim, protocol=pickle.HIGHEST_PROTOCOL), action=action)


def read_simulation(path: Path, *, what: str) -> Simulation:
    with fs_errors(f"read {what}", path):
        raw = path.read_bytes()
    try:
        sim = pickle.loads(raw)  # trusted, server-written files only
    except Exception as exc:  # truncated file, incompatible code version, ...
        raise ValidationError(f"{what} is corrupt or was written by an incompatible simulator version "
                              f"({type(exc).__name__}: {exc})") from None
    if not isinstance(sim, Simulation):
        raise ValidationError(f"{what} does not contain a simulation")
    return sim


def save_checkpoint(sim: Simulation, name: str, directory: Path | None = None) -> Path:
    return dump_simulation(sim, _checkpoint_path(name, directory), action=f"save checkpoint '{name}'")


def load_checkpoint(name: str, directory: Path | None = None) -> Simulation:
    path = _checkpoint_path(name, directory)
    if not path.is_file():
        raise NotFoundError(f"unknown checkpoint '{name}'")
    return read_simulation(path, what=f"checkpoint '{name}'")


def list_checkpoints(directory: Path | None = None) -> list[str]:
    d = directory or CHECKPOINT_DIR
    with fs_errors("list checkpoints", d):
        return sorted(p.stem for p in d.glob("*.ckpt") if _NAME.match(p.stem)) if d.is_dir() else []


def delete_checkpoint(name: str, directory: Path | None = None) -> None:
    path = _checkpoint_path(name, directory)
    if not path.is_file():
        raise NotFoundError(f"unknown checkpoint '{name}'")
    with fs_errors(f"delete checkpoint '{name}'", path):
        path.unlink()
