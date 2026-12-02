"""Scenario format migrations.

``industrial-sim-scenario/v1`` documents define product attributes, machine parameters, sensor
measurements and composite measurements *inline* wherever they are used (product types, asset
types, instance bindings, recipes). ``v2`` documents hold one authoritative definition per item in
the top-level ``catalogue`` and every configuration entity references it.

:func:`migrate_scenario` converts a v1 document:

1. **Collect** every inline definition with the path where it was found.
2. **Merge** definitions sharing an id per kind. Compatible definitions are merged (the catalogue
   gets the widest numeric range; narrower ranges, defaults and ``required`` stay on the usage).
   Incompatible ones – a different data type, unit, enum values or parameter effectiveness, or a
   sensor and a composite sharing one id – are *conflicts*.
3. **Infer** definitions for names that v1 used without declaring them (attribute-mapping
   targets, producer static attributes, condition attributes, recipe parameters). Inferred entries
   are reported as warnings so that they can be refined in the catalogue.
4. **Rewrite** usages to references and strip definition fields.

Conflicts abort the migration with a :class:`MigrationError` whose ``report`` lists every conflict
and the paths involved; nothing is loaded. The report of a successful migration lists the created
definitions and the warnings.
"""

from __future__ import annotations

import copy
from typing import Any

from .errors import ValidationError
from .industrial import units as units_mod
from .industrial.catalogue import DEFINITION_CLASSES, KINDS, SCENARIO_KEYS
from .industrial.definitions import _IDENT

FORMAT_V1 = "industrial-sim-scenario/v1"
FORMAT_V2 = "industrial-sim-scenario/v2"
CURRENT_FORMAT = FORMAT_V2
SUPPORTED_FORMATS = (FORMAT_V1, FORMAT_V2)

PA, MP, SM, CM = KINDS
_NUMERIC = ("number", "integer")
_DEF_FIELDS = {
    "parameters": ("name", "label", "type", "unit", "description", "effective"),
    "sensors": ("name", "quantity", "data_type", "unit", "description"),
    "composites": ("name", "unit", "description"),
}


class MigrationError(ValidationError):
    """The document cannot be migrated automatically; ``report`` explains why."""

    def __init__(self, report: dict) -> None:
        lines = [f"- {c['kind']} '{c['id']}': {c['problem']} ({'; '.join(c['details'])})"
                 for c in report["conflicts"]]
        super().__init__("scenario cannot be migrated to the data catalogue format: "
                         f"{len(report['conflicts'])} conflicting definition(s)\n" + "\n".join(lines))
        self.report = report


def infer_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    return "json"


class _Migration:
    def __init__(self, doc: dict) -> None:
        self.doc = copy.deepcopy(doc)
        self.cands: dict[str, dict[str, list[dict]]] = {k: {} for k in KINDS}
        self.inferred: dict[str, dict[str, list[dict]]] = {k: {} for k in KINDS}
        self.conflicts: list[dict] = []
        self.warnings: list[str] = []
        self.defs: dict[str, dict[str, dict]] = {k: {} for k in KINDS}

    # ------------------------------------------------------------------ helpers
    def conflict(self, kind: str, did: str, problem: str, details: list[str]) -> None:
        self.conflicts.append({"kind": kind, "id": did, "problem": problem, "details": details})

    def add(self, kind: str, did: Any, path: str, spec: dict, *, inferred: bool = False) -> None:
        if not isinstance(did, str) or not _IDENT.match(did):
            self.conflict(kind, str(did), "identifier is not valid for the catalogue",
                          [f"{path}: use 1-64 letters, digits or '_' (not starting with a digit)"])
            return
        (self.inferred if inferred else self.cands)[kind].setdefault(did, []).append({"path": path, **spec})

    def _items(self, raw: Any) -> list[dict]:
        return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []

    # ------------------------------------------------------------------ 1. collect
    def collect_profile(self, prof: Any, path: str) -> None:
        if not isinstance(prof, dict):
            return
        for p in self._items(prof.get("parameters")):
            pid = p.get("parameter", p.get("name"))
            t = p.get("type") or "number"
            self.add(MP, pid, f"{path}.parameters.{pid}", {
                "data_type": t, "unit": p.get("unit") or "", "name": p.get("label") or "",
                "description": p.get("description") or "", "min": p.get("min"), "max": p.get("max"),
                "allowed": p.get("allowed") if t in ("enum", "string") else None, "default": p.get("default"),
                "effective": p.get("effective") or "next_cycle"})
        for s in self._items(prof.get("sensors")):
            sid = s.get("measurement", s.get("id"))
            self.add(SM, sid, f"{path}.sensors.{sid}", {
                "data_type": s.get("data_type") or "number", "unit": s.get("unit") or "",
                "name": s.get("name") or "", "description": s.get("description") or "",
                "quantity": s.get("quantity") or "", "min": s.get("min"), "max": s.get("max")})
        for c in self._items(prof.get("composites")):
            cid = c.get("measurement", c.get("id"))
            self.add(CM, cid, f"{path}.composites.{cid}", {
                "data_type": "number", "unit": c.get("unit") or "", "name": c.get("name") or "",
                "description": c.get("description") or "", "min": None, "max": None})

    def collect_override(self, section: str, key: str, patch: Any, path: str) -> None:
        if not isinstance(patch, dict) or section not in ("sensors", "composites"):
            return
        spec = {}
        for f in ("data_type", "unit", "name", "description", "quantity"):
            if f in patch:
                spec[f] = patch[f] or ""
        for f in ("min", "max"):
            if f in patch:
                spec[f] = patch[f]
        if spec:
            self.add(SM if section == "sensors" else CM, key, f"{path}.{section}.{key}", {"partial": True, **spec})

    def collect(self) -> None:
        d = self.doc
        for pt in self._items(d.get("product_types")):
            for a in self._items(pt.get("attributes")):
                aid = a.get("attribute", a.get("name"))
                t = a.get("type") or "number"
                self.add(PA, aid, f"product_types.{pt.get('id')}.attributes.{aid}", {
                    "data_type": t, "unit": a.get("unit") or "", "name": a.get("label") or "",
                    "description": a.get("description") or "", "min": a.get("min"), "max": a.get("max"),
                    "allowed": a.get("allowed") if t in ("enum", "string") else None, "default": a.get("default")})
        for t in self._items(d.get("asset_types")):
            self.collect_profile(t.get("profile"), f"asset_types.{t.get('id')}.profile")
        for a in self._items(d.get("assets")):
            b = a.get("industrial")
            if not isinstance(b, dict):
                continue
            base = f"assets.{a.get('id')}.industrial"
            self.collect_profile((b.get("template") or {}).get("profile"), f"{base}.template.profile")
            self.collect_profile(b.get("local"), f"{base}.local")
            for sec, items in (b.get("overrides") or {}).items():
                if isinstance(items, dict):
                    for k, patch in items.items():
                        self.collect_override(sec, k, patch, f"{base}.overrides")
        for r in self._items(d.get("recipes")):
            for k, v in (r.get("parameters") or {}).items():
                self.add(MP, k, f"recipes.{r.get('id')}.parameters.{k}",
                         {"data_type": infer_type(v), "unit": "", "name": "", "description": "",
                          "min": None, "max": None, "default": None, "effective": "next_cycle"}, inferred=True)

    # ------------------------------------------------------------------ 2. merge
    def build(self) -> None:
        for kind in KINDS:
            for did in sorted(set(self.cands[kind]) | set(self.inferred[kind])):
                full = [c for c in self.cands[kind].get(did, []) if not c.get("partial")]
                partial = [c for c in self.cands[kind].get(did, []) if c.get("partial")]
                if not full:
                    full = self.inferred[kind].get(did, [])
                    if not full:
                        self.conflict(kind, did, "overridden but never defined",
                                      [c["path"] for c in partial])
                        continue
                    types = sorted({c["data_type"] for c in full})
                    if len(types) > 1:
                        full = [{**c, "data_type": "json"} for c in full]
                    self.warnings.append(f"{kind} '{did}' was not declared in v1; created with data type "
                                         f"'{full[0]['data_type']}' (used by {', '.join(c['path'] for c in full)}). "
                                         "Review it in the data catalogue.")
                d = self.merge(kind, did, full + partial)
                if d is not None:
                    self.defs[kind][did] = d
        for did in sorted(set(self.defs[SM]) & set(self.defs[CM])):
            self.conflict("measurement", did, "used both as a sensor and as a composite measurement",
                          [c["path"] for c in self.cands[SM].get(did, []) + self.cands[CM].get(did, [])])

    def merge(self, kind: str, did: str, cands: list[dict]) -> dict | None:
        n_conf = len(self.conflicts)

        def distinct(field: str, *, skip_blank: bool = True) -> list:
            seen: dict = {}
            for c in cands:
                if field not in c or (skip_blank and c[field] in ("", None)):
                    continue
                seen.setdefault(repr(c[field]), (c[field], []))[1].append(c["path"])
            return list(seen.values())

        for field, problem in (("data_type", "different data types"), ("unit", "different units"),
                               ("effective", "different effectiveness boundaries")):
            vals = distinct(field)
            if len(vals) > 1:
                self.conflict(kind, did, problem, [f"{v!r} at {', '.join(p)}" for v, p in vals])
        data_type = (distinct("data_type") or [("number", [])])[0][0]
        if data_type == "enum" or data_type == "string":
            vals = distinct("allowed")
            if len(vals) > 1 and data_type == "enum":
                self.conflict(kind, did, "different enum values", [f"{v!r} at {', '.join(p)}" for v, p in vals])
        if len(self.conflicts) > n_conf:
            return None
        unit = (distinct("unit") or [("", [])])[0][0]
        if unit and data_type not in _NUMERIC:
            self.warnings.append(f"{kind} '{did}': unit '{unit}' dropped (only numeric definitions have units)")
            unit = ""
        names = distinct("name")
        if len(names) > 1:
            self.warnings.append(f"{kind} '{did}': several names {[v for v, _ in names]}; kept {names[0][0]!r}")
        full = [c for c in cands if not c.get("partial")]
        out: dict[str, Any] = {"id": did, "name": names[0][0] if names else did,
                               "description": (distinct("description") or [("", [])])[0][0],
                               "data_type": data_type, "unit": unit}
        cons: dict[str, Any] = {"min": None, "max": None, "allowed": None}
        if data_type in _NUMERIC:
            lows = [c.get("min") for c in full] + [c["min"] for c in cands if c.get("partial") and "min" in c]
            highs = [c.get("max") for c in full] + [c["max"] for c in cands if c.get("partial") and "max" in c]
            cons["min"] = None if any(v is None for v in lows) else min(lows)
            cons["max"] = None if any(v is None for v in highs) else max(highs)
        if data_type in ("enum", "string"):
            allowed = [c.get("allowed") for c in full]
            if data_type == "enum" or all(allowed):
                cons["allowed"] = (allowed[0] if data_type == "enum" else
                                   list(dict.fromkeys(x for a in allowed for x in a)))
        out["constraints"] = cons
        if kind in (PA, MP):
            defaults = distinct("default", skip_blank=False)
            defaults = [v for v in defaults if v[0] is not None]
            out["default"] = defaults[0][0] if len(defaults) == 1 and len(defaults[0][1]) == len(full) else None
        if kind == MP:
            out["effective"] = (distinct("effective") or [("next_cycle", [])])[0][0]
        if kind in (SM, CM):
            q = (distinct("quantity") or [("", [])])[0][0]
            dim = units_mod.dimension(unit)
            if q and dim and q != dim:
                self.warnings.append(f"{kind} '{did}': quantity '{q}' replaced by '{dim}' (dimension of '{unit}')")
                q = dim
            out["quantity"] = q or dim or ""
        try:
            DEFINITION_CLASSES[kind].from_dict(out)
        except ValidationError as exc:
            self.conflict(kind, did, "invalid merged definition", [str(exc)])
            return None
        return out

    # ------------------------------------------------------------------ 3. undeclared names
    def infer_undeclared(self) -> None:
        """Mapping targets, producer static attributes, conditions and recipe parameters (v1 allowed these)."""
        d = self.doc
        types = {pt.get("id"): pt for pt in self._items(d.get("product_types"))}
        declared = {tid: {a.get("attribute", a.get("name")) for a in self._items(pt.get("attributes"))}
                    for tid, pt in types.items()}

        def attr_type(aid: str) -> str | None:
            for c in self.cands[PA].get(aid, []):
                return c["data_type"]
            return None

        def mapping_type(m: dict) -> str:
            src, ref = m.get("source", "constant"), m.get("ref")
            if src == "constant":
                return infer_type(m.get("value"))
            if src in ("measurement", "feature"):
                return "number"
            if src == "parameter":
                for c in self.cands[MP].get(ref, []):
                    return c["data_type"]
            if src == "input":
                agg = m.get("aggregation", "first")
                if agg in ("count", "sum", "avg", "weighted_avg"):
                    return "number"
                if agg in ("any", "all"):
                    return "boolean"
                return attr_type(ref) or "json"
            if src == "cycle":
                return "number" if ref in ("started_at", "ended_at", "duration_s") else "string"
            return "json"

        def declare(tid: str, aid: Any, dtype: str, path: str) -> None:
            if tid not in types or not isinstance(aid, str):
                return
            if aid not in declared[tid]:
                declared[tid].add(aid)
                types[tid].setdefault("attributes", []).append({"attribute": aid})
                self.warnings.append(f"attribute '{aid}' declared on product type '{tid}' (used by {path})")
            if aid not in self.cands[PA]:
                self.add(PA, aid, path, {"data_type": dtype, "unit": "", "name": "", "description": "",
                                         "min": None, "max": None, "allowed": None, "default": None}, inferred=True)

        for r in self._items(d.get("recipes")):
            for j, o in enumerate(self._items(r.get("outputs"))):
                for m in self._items(o.get("attribute_mappings")):
                    declare(o.get("product_type_id"), m.get("attribute"), mapping_type(m),
                            f"recipes.{r.get('id')}.outputs[{j}].attribute_mappings")
        for a in self._items(d.get("assets")):
            cfg = a.get("config") or {}
            if a.get("kind") == "producer":
                tid = cfg.get("product_type_id")
                for m in self._items(cfg.get("attribute_mappings")):
                    declare(tid, m.get("attribute"), mapping_type(m), f"assets.{a.get('id')}.config.attribute_mappings")
                for k, v in (cfg.get("attributes") or {}).items():
                    declare(tid, k, infer_type(v), f"assets.{a.get('id')}.config.attributes")
            conds = cfg.get("rules") if a.get("kind") == "splitter" else (
                cfg.get("completion_criteria") if a.get("kind") == "sink" else None)
            for c in self._items(conds):
                attr = c.get("attribute") or ""
                if attr.startswith("attributes.") and attr[11:] not in self.cands[PA]:
                    v = c.get("value")
                    self.add(PA, attr[11:], f"assets.{a.get('id')}.config",
                             {"data_type": infer_type(v[0] if isinstance(v, list) and v else v), "unit": "",
                              "name": "", "description": "", "min": None, "max": None, "allowed": None,
                              "default": None}, inferred=True)

    # ------------------------------------------------------------------ 4. rewrite
    def _usage_bounds(self, kind: str, did: str, item: dict, out: dict) -> None:
        cons = (self.defs[kind].get(did) or {}).get("constraints", {})
        for f in ("min", "max"):
            v = item.get(f)
            if v is not None and v != cons.get(f):
                out[f] = v
        allowed = item.get("allowed")
        if allowed and allowed != cons.get("allowed"):
            out["allowed"] = allowed

    def convert_profile(self, prof: Any) -> Any:
        if not isinstance(prof, dict):
            return prof
        out = dict(prof)
        params = []
        for p in self._items(prof.get("parameters")):
            pid = p.get("parameter", p.get("name"))
            u: dict[str, Any] = {"parameter": pid, "default": p.get("default"),
                                 "overridable": p.get("overridable", True)}
            self._usage_bounds(MP, pid, p, u)
            params.append(u)
        sensors = []
        for s in self._items(prof.get("sensors")):
            sid = s.get("measurement", s.get("id"))
            u = {"measurement": sid, **{k: v for k, v in s.items()
                                        if k not in _DEF_FIELDS["sensors"] + ("id", "measurement", "min", "max")}}
            self._usage_bounds(SM, sid, s, u)
            sensors.append(u)
        comps = []
        for c in self._items(prof.get("composites")):
            cid = c.get("measurement", c.get("id"))
            comps.append({"measurement": cid, **{k: v for k, v in c.items()
                                                 if k not in _DEF_FIELDS["composites"] + ("id", "measurement")}})
        if "parameters" in prof:
            out["parameters"] = params
        if "sensors" in prof:
            out["sensors"] = sensors
        if "composites" in prof:
            out["composites"] = comps
        return out

    def convert_override(self, section: str, key: str, patch: Any, path: str) -> Any:
        if not isinstance(patch, dict) or section not in _DEF_FIELDS:
            return patch
        kind = SM if section == "sensors" else CM
        d = self.defs[kind].get(key) or {}
        out = {}
        for k, v in patch.items():
            if k in _DEF_FIELDS[section]:
                if k == "name" and v not in ("", None, d.get("name")):
                    self.warnings.append(f"{path}: instance-specific name {v!r} of '{key}' dropped (the catalogue "
                                         f"name is {d.get('name')!r})")
                continue
            if k in ("min", "max") and v == d.get("constraints", {}).get(k):
                continue
            out[k] = v
        return out

    def rewrite(self) -> dict:
        d = self.doc
        for pt in self._items(d.get("product_types")):
            usages = []
            for a in self._items(pt.get("attributes")):
                aid = a.get("attribute", a.get("name"))
                u: dict[str, Any] = {"attribute": aid}
                if a.get("required"):
                    u["required"] = True
                if a.get("default") is not None and a.get("default") != self.defs[PA].get(aid, {}).get("default"):
                    u["default"] = a["default"]
                self._usage_bounds(PA, aid, a, u)
                usages.append(u)
            if "attributes" in pt:
                pt["attributes"] = usages
        for t in self._items(d.get("asset_types")):
            if "profile" in t:
                t["profile"] = self.convert_profile(t["profile"])
        for a in self._items(d.get("assets")):
            b = a.get("industrial")
            if not isinstance(b, dict):
                continue
            if isinstance(b.get("template"), dict) and "profile" in b["template"]:
                b["template"]["profile"] = self.convert_profile(b["template"]["profile"])
            if "local" in b:
                b["local"] = self.convert_profile(b["local"])
            for sec, items in (b.get("overrides") or {}).items():
                if isinstance(items, dict):
                    b["overrides"][sec] = {k: self.convert_override(sec, k, p, f"assets.{a.get('id')}.overrides")
                                           for k, p in items.items()}
        self.clean_dataset_filters()
        d["format"] = FORMAT_V2
        d["catalogue"] = {SCENARIO_KEYS[k]: [self.defs[k][i] for i in sorted(self.defs[k])] for k in KINDS}
        return d

    def clean_dataset_filters(self) -> None:
        ds = self.doc.get("datasets")
        if not isinstance(ds, dict):
            return
        meas = set(self.defs[SM]) | set(self.defs[CM])
        configs = [("datasets.continuous", (ds.get("continuous") or {}).get("config"))]
        configs += [(f"datasets.sessions.{s.get('id')}", s.get("config")) for s in self._items(ds.get("sessions"))]
        for path, cfg in configs:
            if not isinstance(cfg, dict):
                continue
            for key, ok in (("attributes", lambda x: x in self.defs[PA]),
                            ("measurements", lambda x: x in meas or ("." in x and x.split(".", 1)[1] in meas))):
                vals = cfg.get(key)
                if isinstance(vals, list):
                    bad = [v for v in vals if not ok(v)]
                    if bad:
                        self.warnings.append(f"{path}.config.{key}: removed {bad} (not in the data catalogue)")
                        cfg[key] = [v for v in vals if ok(v)]

    def run(self) -> tuple[dict, dict]:
        self.collect()
        self.infer_undeclared()
        self.build()
        report = {"migrated": True, "from": FORMAT_V1, "to": FORMAT_V2,
                  "created": {SCENARIO_KEYS[k]: sorted(self.defs[k]) for k in KINDS},
                  "warnings": self.warnings, "conflicts": self.conflicts}
        if self.conflicts:
            raise MigrationError(report)
        return self.rewrite(), report


def migrate_scenario(doc: dict) -> tuple[dict, dict]:
    """Return ``(v2 document, report)``. v2 documents are returned unchanged (``report.migrated`` false)."""
    if not isinstance(doc, dict):
        raise ValidationError("scenario must be a JSON object")
    fmt = doc.get("format", FORMAT_V1)
    if fmt == FORMAT_V2:
        return doc, {"migrated": False, "from": FORMAT_V2, "to": FORMAT_V2, "warnings": [], "conflicts": []}
    if fmt != FORMAT_V1:
        raise ValidationError(f"unsupported scenario format {fmt!r} (expected one of {list(SUPPORTED_FORMATS)})")
    if "catalogue" in doc:
        raise ValidationError(f"a {FORMAT_V1} scenario cannot contain a 'catalogue'")
    return _Migration(doc).run()


__all__ = ["migrate_scenario", "MigrationError", "FORMAT_V1", "FORMAT_V2", "CURRENT_FORMAT", "SUPPORTED_FORMATS"]
