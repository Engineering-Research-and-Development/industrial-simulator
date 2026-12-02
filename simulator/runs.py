"""Saved simulation runs: the full runtime state of a run together with its scenario and results.

A run is a directory ``<run_dir>/<run_id>/`` containing

* ``state.ckpt`` – the pickled :class:`Simulation` (products, histories, records, RNG, dataset
  sessions and their collected rows), restored exactly like a checkpoint;
* ``scenario.json`` – the scenario definition the run was executed with;
* ``metrics.json`` – the KPIs at the time the run was saved;
* ``run.json`` – metadata (scenario id, sim time, status, timestamps). It is written last, so a
  directory without a valid ``run.json`` is an incomplete save and is reported as invalid.

Runs reuse the checkpoint persistence (pickle of trusted, server-written files) – they only add
metadata and a per-run directory so runs can be listed per scenario, restored and deleted.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .engine import Simulation
from .errors import ConflictError, NotFoundError, StorageError, ValidationError
from .scenario import dump_simulation, export_scenario, read_simulation
from .storage import DEFAULT_RUN_DIR, atomic_write, fs_errors

RUN_FORMAT = "industrial-sim-run/v1"
_NAME = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
META, STATE, SCENARIO, METRICS = "run.json", "state.ckpt", "scenario.json", "metrics.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_path(run_id: str, directory: Path | None = None) -> Path:
    if not isinstance(run_id, str) or not _NAME.match(run_id):
        raise ValidationError("run id must be 1-64 chars of letters, digits, '_' or '-'")
    return (directory or DEFAULT_RUN_DIR) / run_id


def default_run_id(scenario_id: str | None, directory: Path | None = None, prefix: str = "") -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    base = f"{prefix}{scenario_id or 'unsaved'}"[:44] + f"-{stamp}"
    rid, n = base, 2
    while run_path(rid, directory).exists():
        rid, n = f"{base}-{n}", n + 1
    return rid


def _json(obj) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False, default=str) + "\n"


def save_run(sim: Simulation, run_id: str, directory: Path | None = None, *, scenario_id: str | None,
             status: str, name: str | None = None, overwrite: bool = False) -> dict:
    """Persist ``sim`` as run ``run_id``. Raises ConflictError if it exists and ``overwrite`` is false."""
    d = run_path(run_id, directory)
    previous = None
    if d.exists():
        if not overwrite:
            raise ConflictError(f"run '{run_id}' already exists (use overwrite=true or another name)")
        try:
            previous = read_run_meta(run_id, directory)
        except (ValidationError, StorageError, NotFoundError):
            previous = None
    now = _now()
    meta = {"format": RUN_FORMAT, "id": run_id, "name": (name or "").strip() or run_id,
            "scenario_id": scenario_id, "scenario_name": sim.name, "seed": sim.seed, "sim_time": sim.now,
            "started": sim.started, "status": status, "created_at": previous["created_at"] if previous else now,
            "updated_at": now}
    dump_simulation(sim, d / STATE, action=f"save run '{run_id}'")
    atomic_write(d / SCENARIO, _json(export_scenario(sim)), action=f"save the scenario of run '{run_id}'")
    atomic_write(d / METRICS, _json(sim.metrics()), action=f"save the metrics of run '{run_id}'")
    atomic_write(d / META, _json(meta), action=f"save run '{run_id}'")
    return meta


def read_run_meta(run_id: str, directory: Path | None = None) -> dict:
    d = run_path(run_id, directory)
    meta_path = d / META
    if not d.is_dir():
        raise NotFoundError(f"unknown run '{run_id}'")
    if not meta_path.is_file():
        raise ValidationError(f"run '{run_id}' is incomplete (missing {META}); delete it and save again")
    with fs_errors(f"read run '{run_id}'", meta_path):
        text = meta_path.read_text(encoding="utf-8")
    try:
        meta = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"run '{run_id}' has an invalid {META} (line {exc.lineno}: {exc.msg})") from None
    if not isinstance(meta, dict) or meta.get("format") != RUN_FORMAT:
        raise ValidationError(f"run '{run_id}' has an unsupported format (expected {RUN_FORMAT!r})")
    meta["id"] = run_id
    return meta


def list_runs(directory: Path | None = None, scenario_id: str | None = None) -> list[dict]:
    """Runs sorted newest first. Broken run directories are listed with ``valid: false`` and an ``error``."""
    d = directory or DEFAULT_RUN_DIR
    with fs_errors("list runs", d):
        if not d.is_dir():
            return []
        ids = [p.name for p in d.iterdir() if p.is_dir() and _NAME.match(p.name)]
    out = []
    for rid in ids:
        try:
            meta = {**read_run_meta(rid, d), "valid": True}
        except (ValidationError, StorageError, NotFoundError) as exc:
            meta = {"id": rid, "name": rid, "scenario_id": None, "valid": False, "error": str(exc)}
        if scenario_id is None or meta.get("scenario_id") == scenario_id:
            out.append(meta)
    return sorted(out, key=lambda m: (m.get("updated_at") or "", m["id"]), reverse=True)


def load_run(run_id: str, directory: Path | None = None) -> tuple[Simulation, dict]:
    meta = read_run_meta(run_id, directory)
    state = run_path(run_id, directory) / STATE
    if not state.is_file():
        raise ValidationError(f"run '{run_id}' is incomplete (missing {STATE}); delete it and save again")
    return read_simulation(state, what=f"run '{run_id}'"), meta


def read_run_file(run_id: str, kind: str, directory: Path | None = None) -> dict:
    files = {"scenario": SCENARIO, "metrics": METRICS}
    if kind not in files:
        raise NotFoundError(f"unknown run file '{kind}' (expected one of {list(files)})")
    read_run_meta(run_id, directory)
    path = run_path(run_id, directory) / files[kind]
    if not path.is_file():
        raise NotFoundError(f"run '{run_id}' has no {files[kind]}")
    with fs_errors(f"read {files[kind]} of run '{run_id}'", path):
        text = path.read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"{files[kind]} of run '{run_id}' is not valid JSON ({exc.msg})") from None


def delete_run(run_id: str, directory: Path | None = None) -> None:
    d = run_path(run_id, directory)
    if not d.is_dir():
        raise NotFoundError(f"unknown run '{run_id}'")
    with fs_errors(f"delete run '{run_id}'", d):
        shutil.rmtree(d)
