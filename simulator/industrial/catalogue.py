"""Central data catalogue: the single source of truth for data definitions.

The catalogue holds four *distinct* kinds of definitions that share common metadata and
validation mechanisms but keep their own semantics:

* :class:`ProductAttributeDefinition` – a property that describes a product (``grade``, ``purity``).
* :class:`MachineParameterDefinition` – a configuration / operating setting of a machine (``setpoint``).
* :class:`SensorMeasurementDefinition` – a value observed by a sensor (``temp``).
* :class:`CompositeMeasurementDefinition` – a value derived by calculation (``health``).

Every definition has a stable, immutable identifier (usable in expressions as ``param.<id>``,
``sensor.<id>``, ``composite.<id>``), a name, description, data type, optional unit and validation
constraints (``min``/``max``/``allowed``).

Configuration entities never define attributes, parameters or measurements themselves; they hold
*usages* that reference a definition and only add context-specific settings:

* product type attribute usage ``{attribute, required, default, min, max, allowed}``
* asset profile parameter usage ``{parameter, default, overridable, min, max, allowed}``
* asset profile sensor usage ``{measurement, <instrumentation>, min, max}``
* asset profile composite usage ``{measurement, expression, missing, default}``

Usage constraints may only *narrow* the catalogue constraints. :meth:`Catalogue.resolve_profile`
and :meth:`Catalogue.resolve_attributes` merge definitions and usages into the enriched items used
at runtime (which also carry the legacy keys ``name``/``id``/``type`` so that expression and
runtime code is independent of the storage shape).
"""

from __future__ import annotations

import copy
from typing import Any, Callable, ClassVar

from ..errors import ConflictError, NotFoundError, ValidationError
from . import units as units_mod
from .definitions import (PARAMETER_BOUNDARIES, SENSOR_DATA_TYPES, VALUE_TYPES, _choice, _num, _obj, _str,
                          coerce_value, ident)

STATUSES = ("active", "deprecated")
KINDS = ("product-attributes", "machine-parameters", "sensor-measurements", "composite-measurements")
SCENARIO_KEYS = {k: k.replace("-", "_") for k in KINDS}
KIND_LABELS = {"product-attributes": "product attribute", "machine-parameters": "machine parameter",
               "sensor-measurements": "sensor measurement", "composite-measurements": "composite measurement"}
NUMERIC = ("number", "integer")
# Built-in product fields that mappings, conditions and datasets may reference besides catalogue attributes.
PRODUCT_FIELDS = ("quality_score", "is_defective", "lot_number", "product_type_id", "label", "id",
                  "production_timestamp", "external_id")
PRODUCT_MEASUREMENTS = ("quality_score",)


# =========================================================================== definitions

class DefinitionBase:
    """Common metadata and constraint validation shared by every catalogue definition."""

    KIND: ClassVar[str] = ""
    DATA_TYPES: ClassVar[tuple] = VALUE_TYPES
    DEFAULT_TYPE: ClassVar[str] = "number"
    IMMUTABLE_IN_USE: ClassVar[tuple] = ("data_type", "unit")

    def __init__(self, **kw: Any) -> None:
        self.id: str = kw["id"]
        self.name: str = kw["name"]
        self.description: str = kw.get("description", "")
        self.data_type: str = kw["data_type"]
        self.unit: str = kw.get("unit", "")
        self.constraints: dict = kw.get("constraints") or {"min": None, "max": None, "allowed": None}
        self.status: str = kw.get("status", "active")
        self.version: int = kw.get("version", 1)
        self.updated_at: float = kw.get("updated_at", 0.0)

    # ------------------------------------------------------------------ parsing
    @classmethod
    def from_dict(cls, raw: Any, field: str | None = None) -> "DefinitionBase":
        field = field or KIND_LABELS[cls.KIND]
        d = _obj(raw, field)
        allowed_keys = cls.field_names()
        unknown = set(d) - allowed_keys
        if unknown:
            raise ValidationError(f"{field}: unknown field(s) {sorted(unknown)}")
        did = ident(d.get("id"), f"{field} id")
        name = _str(d.get("name"), f"{field}.name", max_len=120).strip() or did
        data_type = _choice(d.get("data_type"), f"{field}.data_type", cls.DATA_TYPES, cls.DEFAULT_TYPE)
        unit = _str(d.get("unit"), f"{field}.unit", max_len=40).strip()
        if unit and data_type not in NUMERIC:
            raise ValidationError(f"{field}: only numeric definitions can have a unit")
        version = d.get("version", 1)
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValidationError(f"{field}.version must be a positive integer")
        kw = {"id": did, "name": name, "description": _str(d.get("description"), f"{field}.description",
                                                            max_len=2000),
              "data_type": data_type, "unit": unit,
              "constraints": parse_constraints(d.get("constraints"), data_type, f"{field}.constraints"),
              "status": _choice(d.get("status"), f"{field}.status", STATUSES, "active"),
              "version": version, "updated_at": float(_num(d.get("updated_at", 0.0), f"{field}.updated_at"))}
        cls._parse_extra(d, kw, field)
        return cls(**kw)

    @classmethod
    def field_names(cls) -> set[str]:
        return {"id", "name", "description", "data_type", "unit", "constraints", "status", "version",
                "updated_at"}

    @classmethod
    def _parse_extra(cls, d: dict, kw: dict, field: str) -> None:
        pass

    # ------------------------------------------------------------------ views
    def value_def(self) -> dict:
        """Shape understood by :func:`coerce_value`."""
        return {"type": self.data_type, **self.constraints}

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "description": self.description, "data_type": self.data_type,
                "unit": self.unit, "constraints": copy.deepcopy(self.constraints), "status": self.status,
                "version": self.version, "updated_at": self.updated_at}


class ProductAttributeDefinition(DefinitionBase):
    """Describes a product (e.g. grade, purity, lot). Values live on products."""

    KIND = "product-attributes"

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.default: Any = kw.get("default")

    @classmethod
    def field_names(cls) -> set[str]:
        return super().field_names() | {"default"}

    @classmethod
    def _parse_extra(cls, d: dict, kw: dict, field: str) -> None:
        kw["default"] = coerce_value({"type": kw["data_type"], **kw["constraints"]}, d.get("default"),
                                     f"{field}.default")

    def to_dict(self) -> dict:
        return {**super().to_dict(), "default": copy.deepcopy(self.default)}


class MachineParameterDefinition(DefinitionBase):
    """A configuration / operating setting of a machine (e.g. a temperature setpoint)."""

    KIND = "machine-parameters"

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.default: Any = kw.get("default")
        self.effective: str = kw.get("effective", "next_cycle")

    @classmethod
    def field_names(cls) -> set[str]:
        return super().field_names() | {"default", "effective"}

    @classmethod
    def _parse_extra(cls, d: dict, kw: dict, field: str) -> None:
        kw["default"] = coerce_value({"type": kw["data_type"], **kw["constraints"]}, d.get("default"),
                                     f"{field}.default")
        kw["effective"] = _choice(d.get("effective"), f"{field}.effective", PARAMETER_BOUNDARIES, "next_cycle")

    def to_dict(self) -> dict:
        return {**super().to_dict(), "default": copy.deepcopy(self.default), "effective": self.effective}


class _MeasurementDefinition(DefinitionBase):
    DATA_TYPES = SENSOR_DATA_TYPES

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.quantity: str = kw.get("quantity", "")

    @classmethod
    def field_names(cls) -> set[str]:
        return super().field_names() | {"quantity"}

    @classmethod
    def _parse_extra(cls, d: dict, kw: dict, field: str) -> None:
        q = _str(d.get("quantity"), f"{field}.quantity", max_len=60).strip()
        dim = units_mod.dimension(kw["unit"])
        if q and dim and q != dim:
            raise ValidationError(f"{field}: quantity '{q}' does not match the dimension '{dim}' of unit "
                                  f"'{kw['unit']}'")
        kw["quantity"] = q or dim or ""

    def to_dict(self) -> dict:
        return {**super().to_dict(), "quantity": self.quantity}


class SensorMeasurementDefinition(_MeasurementDefinition):
    """A value observed by a physical (or simulated) sensor."""

    KIND = "sensor-measurements"
    IMMUTABLE_IN_USE = ("data_type", "unit", "quantity")


class CompositeMeasurementDefinition(_MeasurementDefinition):
    """A value derived by calculation. The formula belongs to the usage (asset profile)."""

    KIND = "composite-measurements"
    IMMUTABLE_IN_USE = ("data_type", "unit", "quantity")


DEFINITION_CLASSES: dict[str, type[DefinitionBase]] = {
    "product-attributes": ProductAttributeDefinition, "machine-parameters": MachineParameterDefinition,
    "sensor-measurements": SensorMeasurementDefinition, "composite-measurements": CompositeMeasurementDefinition,
}


def parse_constraints(raw: Any, data_type: str, field: str) -> dict:
    raw = {} if raw is None else _obj(raw, field)
    unknown = set(raw) - {"min", "max", "allowed"}
    if unknown:
        raise ValidationError(f"{field}: unknown field(s) {sorted(unknown)}")
    out = {"min": None, "max": None, "allowed": None}
    if data_type in NUMERIC:
        out["min"] = _num(raw.get("min"), f"{field}.min", allow_none=True)
        out["max"] = _num(raw.get("max"), f"{field}.max", allow_none=True)
        if out["min"] is not None and out["max"] is not None and out["min"] > out["max"]:
            raise ValidationError(f"{field}: min must not exceed max")
    elif raw.get("min") is not None or raw.get("max") is not None:
        raise ValidationError(f"{field}: min/max only apply to numeric definitions")
    allowed = raw.get("allowed")
    if allowed is not None:
        if data_type not in ("enum", "string"):
            raise ValidationError(f"{field}.allowed only applies to enum and string definitions")
        if not isinstance(allowed, list) or not all(isinstance(a, str) for a in allowed):
            raise ValidationError(f"{field}.allowed must be a list of strings")
        out["allowed"] = list(dict.fromkeys(allowed)) or None
    if data_type == "enum" and not out["allowed"]:
        raise ValidationError(f"{field}: enum definitions need a non-empty 'allowed' list")
    return out


# =========================================================================== usages (narrowing)

def narrow(defn: DefinitionBase, usage: dict, field: str) -> dict:
    """Effective constraints of a usage: catalogue constraints narrowed by the usage's min/max/allowed."""
    c = dict(defn.constraints)
    lo, hi, allowed = usage.get("min"), usage.get("max"), usage.get("allowed")
    if (lo is not None or hi is not None) and defn.data_type not in NUMERIC:
        raise ValidationError(f"{field}: min/max only apply to numeric definitions ('{defn.id}' is "
                              f"{defn.data_type})")
    if lo is not None:
        if c["min"] is not None and lo < c["min"]:
            raise ValidationError(f"{field}: min {lo} widens the catalogue minimum {c['min']} of '{defn.id}'")
        if c["max"] is not None and lo > c["max"]:
            raise ValidationError(f"{field}: min {lo} is above the catalogue maximum {c['max']} of '{defn.id}'")
        c["min"] = lo
    if hi is not None:
        if c["max"] is not None and hi > c["max"]:
            raise ValidationError(f"{field}: max {hi} widens the catalogue maximum {c['max']} of '{defn.id}'")
        if c["min"] is not None and hi < c["min"]:
            raise ValidationError(f"{field}: max {hi} is below the catalogue minimum {c['min']} of '{defn.id}'")
        c["max"] = hi
    if c["min"] is not None and c["max"] is not None and c["min"] > c["max"]:
        raise ValidationError(f"{field}: min must not exceed max")
    if allowed is not None:
        if defn.data_type not in ("enum", "string"):
            raise ValidationError(f"{field}: allowed only applies to enum and string definitions")
        if c["allowed"] is not None:
            extra = [a for a in allowed if a not in c["allowed"]]
            if extra:
                raise ValidationError(f"{field}: allowed values {extra} are not allowed by the catalogue "
                                      f"definition '{defn.id}' ({c['allowed']})")
        if not allowed:
            raise ValidationError(f"{field}: allowed must not be empty")
        c["allowed"] = list(allowed)
    return c


# =========================================================================== registry

class Catalogue:
    """Per-scenario registry of definitions, keyed by kind then id."""

    def __init__(self) -> None:
        self.items: dict[str, dict[str, DefinitionBase]] = {k: {} for k in KINDS}

    # ------------------------------------------------------------------ access
    @staticmethod
    def check_kind(kind: str) -> str:
        if kind not in KINDS:
            raise NotFoundError(f"unknown catalogue kind '{kind}' (expected one of {list(KINDS)})")
        return kind

    def get(self, kind: str, def_id: str) -> DefinitionBase:
        try:
            return self.items[self.check_kind(kind)][def_id]
        except KeyError:
            raise NotFoundError(f"unknown {KIND_LABELS[kind]} '{def_id}' (not in the data catalogue)") from None

    def find(self, kind: str, def_id: Any) -> DefinitionBase | None:
        return self.items[kind].get(def_id) if isinstance(def_id, str) else None

    def ids(self, kind: str) -> set[str]:
        return set(self.items[kind])

    def measurement(self, mid: str) -> DefinitionBase | None:
        return self.items["sensor-measurements"].get(mid) or self.items["composite-measurements"].get(mid)

    def list(self, kind: str, *, include_deprecated: bool = True) -> list[dict]:
        return [d.to_dict() for d in sorted(self.items[self.check_kind(kind)].values(), key=lambda d: d.id)
                if include_deprecated or d.status == "active"]

    def to_dict(self) -> dict:
        return {SCENARIO_KEYS[k]: [d.to_dict() for d in sorted(self.items[k].values(), key=lambda d: d.id)]
                for k in KINDS}

    def is_empty(self) -> bool:
        return not any(self.items.values())

    # ------------------------------------------------------------------ loading
    @classmethod
    def from_dict(cls, raw: Any) -> "Catalogue":
        cat = cls()
        if raw is None:
            return cat
        raw = _obj(raw, "catalogue")
        unknown = set(raw) - set(SCENARIO_KEYS.values())
        if unknown:
            raise ValidationError(f"catalogue: unknown section(s) {sorted(unknown)}")
        for kind in KINDS:
            items = raw.get(SCENARIO_KEYS[kind]) or []
            if not isinstance(items, list):
                raise ValidationError(f"catalogue.{SCENARIO_KEYS[kind]} must be a list")
            for i, it in enumerate(items):
                d = DEFINITION_CLASSES[kind].from_dict(it, f"catalogue.{SCENARIO_KEYS[kind]}[{i}]")
                cat._add(kind, d)
        return cat

    def _add(self, kind: str, d: DefinitionBase) -> None:
        if d.id in self.items[kind]:
            raise ConflictError(f"{KIND_LABELS[kind]} '{d.id}' already exists in the data catalogue")
        if kind in ("sensor-measurements", "composite-measurements") and self.measurement(d.id):
            raise ConflictError(f"measurement '{d.id}' already exists in the data catalogue (sensor and composite "
                                "measurements share one namespace)")
        self.items[kind][d.id] = d

    # ------------------------------------------------------------------ CRUD (sim-aware)
    def create(self, sim, kind: str, data: Any) -> DefinitionBase:
        self.check_kind(kind)
        d = DEFINITION_CLASSES[kind].from_dict({**_obj(data, KIND_LABELS[kind]), "version": 1})
        d.updated_at = sim.now
        self._add(kind, d)
        return d

    def update(self, sim, kind: str, def_id: str, data: Any) -> DefinitionBase:
        cur = self.get(kind, def_id)
        data = _obj(data, KIND_LABELS[kind])
        if "id" in data and data["id"] != def_id:
            raise ValidationError("catalogue identifiers are immutable")
        patch = {k: v for k, v in data.items() if k not in ("version", "updated_at")}
        new = DEFINITION_CLASSES[kind].from_dict({**cur.to_dict(), **patch, "id": def_id})
        if new.to_dict() == cur.to_dict():
            return cur
        used = find_usages(sim, kind, def_id)
        if used:
            locked = [f for f in cur.IMMUTABLE_IN_USE if getattr(cur, f) != getattr(new, f)]
            if locked:
                raise ConflictError(f"{KIND_LABELS[kind]} '{def_id}' is in use ({_usage_text(used)}); "
                                    f"{', '.join(locked)} cannot change. Create a new definition instead.")
        new.version = cur.version + 1
        new.updated_at = sim.now
        self.items[kind][def_id] = new
        try:
            validate_all(sim)
        except ValidationError as exc:
            self.items[kind][def_id] = cur
            raise ConflictError(f"change to {KIND_LABELS[kind]} '{def_id}' would invalidate existing "
                                f"configuration: {exc}") from None
        sim._record_change(f"catalogue:{kind}:{def_id}", cur.to_dict(), new.to_dict(), new.version,
                           "immediate for every referencing configuration")
        sim.industrial.on_catalogue_changed()
        return new

    def delete(self, sim, kind: str, def_id: str) -> None:
        self.get(kind, def_id)
        used = find_usages(sim, kind, def_id)
        if used:
            raise ConflictError(f"{KIND_LABELS[kind]} '{def_id}' is referenced by {_usage_text(used)}; remove the "
                                "references or deprecate the definition instead")
        del self.items[kind][def_id]

    # ------------------------------------------------------------------ resolution
    def _ref(self, kind: str, usage: dict, key: str, field: str) -> DefinitionBase:
        did = usage[key]
        d = self.items[kind].get(did)
        if d is None:
            hint = ""
            if kind in ("sensor-measurements", "composite-measurements"):
                other = "composite-measurements" if kind == "sensor-measurements" else "sensor-measurements"
                if did in self.items[other]:
                    hint = f" ('{did}' is a {KIND_LABELS[other]})"
            raise ValidationError(f"{field}: {KIND_LABELS[kind]} '{did}' is not defined in the data catalogue{hint}")
        return d

    def resolve_parameter(self, u: dict, field: str = "parameter") -> dict:
        d = self._ref("machine-parameters", u, "parameter", field)
        c = narrow(d, u, field)
        vdef = {"type": d.data_type, **c}
        default = u.get("default")
        default = coerce_value(vdef, default if default is not None else d.default, f"{field}.default")
        if default is None:
            raise ValidationError(f"{field}: parameter '{d.id}' needs a default value (none in the usage or "
                                  "the catalogue)")
        return {"parameter": d.id, "name": d.id, "label": d.name, "type": d.data_type, "unit": d.unit,
                "description": d.description, **c, "default": default, "overridable": u["overridable"],
                "effective": d.effective, "narrowing": _narrowing(u)}

    def resolve_sensor(self, u: dict, field: str = "sensor") -> dict:
        d = self._ref("sensor-measurements", u, "measurement", field)
        c = narrow(d, u, field) if d.data_type in NUMERIC else dict(d.constraints)
        out = copy.deepcopy(u)
        out.update({"measurement": d.id, "id": d.id, "name": d.name, "quantity": d.quantity,
                    "data_type": d.data_type, "unit": d.unit, "description": d.description,
                    "min": c["min"], "max": c["max"], "narrowing": _narrowing(u)})
        out["external_key"] = u.get("external_key") or d.id
        return out

    def resolve_composite(self, u: dict, field: str = "composite") -> dict:
        d = self._ref("composite-measurements", u, "measurement", field)
        return {**copy.deepcopy(u), "measurement": d.id, "id": d.id, "name": d.name, "quantity": d.quantity,
                "data_type": d.data_type, "unit": d.unit, "description": d.description,
                "min": d.constraints["min"], "max": d.constraints["max"]}

    def resolve_profile(self, profile: dict, field: str = "profile") -> dict:
        out = copy.deepcopy(profile)
        out["parameters"] = [self.resolve_parameter(p, f"{field}.parameters[{i}]")
                             for i, p in enumerate(profile["parameters"])]
        out["sensors"] = [self.resolve_sensor(s, f"{field}.sensors[{i}]") for i, s in enumerate(profile["sensors"])]
        out["composites"] = [self.resolve_composite(c, f"{field}.composites[{i}]")
                             for i, c in enumerate(profile["composites"])]
        return out

    def resolve_attribute(self, u: dict, field: str = "attribute") -> dict:
        d = self._ref("product-attributes", u, "attribute", field)
        c = narrow(d, u, field)
        vdef = {"type": d.data_type, **c}
        default = u.get("default")
        default = coerce_value(vdef, default if default is not None else d.default, f"{field}.default")
        return {"attribute": d.id, "name": d.id, "label": d.name, "type": d.data_type, "unit": d.unit,
                "description": d.description, **c, "required": u["required"], "default": default,
                "narrowing": _narrowing(u)}

    def resolve_attributes(self, usages: list[dict], field: str = "attributes") -> list[dict]:
        return [self.resolve_attribute(u, f"{field}[{i}]") for i, u in enumerate(usages or [])]

    def attribute_defs(self, sim, product_type_id: str | None) -> dict[str, dict]:
        """Resolved attribute definitions of a product type, by attribute id (tolerant of missing types)."""
        pt = sim.product_types.get(product_type_id) if product_type_id else None
        if pt is None:
            return {}
        out = {}
        for u in pt.attributes:
            d = self.items["product-attributes"].get(u["attribute"])
            if d is not None:
                try:
                    out[d.id] = self.resolve_attribute(u)
                except ValidationError:
                    out[d.id] = {"attribute": d.id, "name": d.id, "type": d.data_type, "unit": d.unit,
                                 **d.constraints, "required": u["required"], "default": None}
        return out

    # ------------------------------------------------------------------ reference checks
    def check_recipe_parameters(self, params: dict, field: str) -> dict:
        out = {}
        for k, v in params.items():
            d = self.items["machine-parameters"].get(k)
            if d is None:
                raise ValidationError(f"{field}: '{k}' is not a machine parameter in the data catalogue")
            out[k] = coerce_value(d.value_def(), v, f"{field}.{k}")
        return out

    def check_static_attributes(self, sim, attrs: dict, product_type_id: str, field: str) -> dict:
        defs = self.attribute_defs(sim, product_type_id)
        out = {}
        for k, v in attrs.items():
            if k not in defs:
                raise ValidationError(f"{field}: '{k}' is not an attribute of product type '{product_type_id}' "
                                      f"(declared: {sorted(defs)})")
            out[k] = coerce_value(defs[k], v, f"{field}.{k}")
        return out

    def check_product_field(self, name: str, field: str) -> None:
        if name in PRODUCT_FIELDS or name in self.items["product-attributes"]:
            return
        if name.startswith("measurements.") and self.check_product_measurement(name.split(".", 1)[1], field):
            return
        raise ValidationError(f"{field}: '{name}' is neither a product attribute in the data catalogue nor a "
                              f"built-in product field {list(PRODUCT_FIELDS)}")

    def check_product_measurement(self, mid: str, field: str) -> bool:
        if mid in PRODUCT_MEASUREMENTS or self.measurement(mid):
            return True
        raise ValidationError(f"{field}: '{mid}' is not a measurement in the data catalogue")

    def check_mappings(self, mappings: list[dict], attr_ids: set[str], field: str, *,
                       config_keys: set[str] | None = None) -> None:
        """Mapping targets must be attributes of the produced type; refs must exist in the catalogue."""
        for i, m in enumerate(mappings):
            f = f"{field}[{i}]"
            if m["attribute"] not in attr_ids:
                raise ValidationError(f"{f}: attribute '{m['attribute']}' is not declared on the product type "
                                      f"(declared: {sorted(attr_ids)})")
            src, ref = m["source"], m.get("ref")
            if src == "measurement" and not self.measurement(ref):
                raise ValidationError(f"{f}: '{ref}' is not a sensor or composite measurement in the data catalogue")
            if src == "parameter" and ref not in self.items["machine-parameters"] and ref not in (config_keys or ()):
                raise ValidationError(f"{f}: '{ref}' is not a machine parameter in the data catalogue")
            if src == "input":
                self.check_product_field(ref, f"{f}.ref")
                if m.get("weight_attribute"):
                    self.check_product_field(m["weight_attribute"], f"{f}.weight_attribute")

    def check_condition(self, cond: dict, field: str) -> None:
        attr = cond["attribute"]
        if attr.startswith("attributes."):
            name = attr.split(".", 1)[1]
            if name not in self.items["product-attributes"]:
                raise ValidationError(f"{field}: '{name}' is not a product attribute in the data catalogue")
        elif attr.startswith("measurements."):
            self.check_product_measurement(attr.split(".", 1)[1], field)


def _narrowing(u: dict) -> dict:
    return {k: copy.deepcopy(u.get(k)) for k in ("min", "max", "allowed") if u.get(k) is not None}


# =========================================================================== usage tracking

def _usage_text(used: list[dict]) -> str:
    shown = [f"{u['entity']} '{u['id']}'" + (f" ({u['path']})" if u.get("path") else "") for u in used[:6]]
    return ", ".join(shown) + (f" and {len(used) - 6} more" if len(used) > 6 else "")


def _profile_usages(profile: dict, kind: str, def_id: str) -> list[str]:
    paths = []
    if kind == "machine-parameters":
        paths += [f"parameters.{def_id}" for p in profile.get("parameters", []) if p.get("parameter") == def_id]
    if kind == "sensor-measurements":
        paths += [f"sensors.{def_id}" for s in profile.get("sensors", []) if s.get("measurement") == def_id]
    if kind == "composite-measurements":
        paths += [f"composites.{def_id}" for c in profile.get("composites", []) if c.get("measurement") == def_id]
    return paths


def find_usages(sim, kind: str, def_id: str) -> list[dict]:
    """Every configuration entity that references a catalogue definition."""
    Catalogue.check_kind(kind)
    out: list[dict] = []

    def add(entity: str, eid: str, path: str) -> None:
        out.append({"entity": entity, "id": eid, "path": path})

    hub = sim.industrial
    for t in hub.asset_types.values():
        for p in _profile_usages(t.profile, kind, def_id):
            add("asset_type", t.id, f"profile.{p}")
    for aid, b in hub.bindings.items():
        for p in _profile_usages(b.local, kind, def_id):
            add("asset", aid, f"local.{p}")
    if kind == "product-attributes":
        for pt in sim.product_types.values():
            if any(u["attribute"] == def_id for u in pt.attributes):
                add("product_type", pt.id, f"attributes.{def_id}")
    if kind == "machine-parameters":
        for r in sim.recipes.values():
            if def_id in r.parameters:
                add("recipe", r.id, f"parameters.{def_id}")
    from ..assets import Producer, Sink, Splitter
    for r in sim.recipes.values():
        for j, o in enumerate(r.outputs):
            for m in o.attribute_mappings:
                if _mapping_uses(m, kind, def_id):
                    add("recipe", r.id, f"outputs[{j}].attribute_mappings.{m['attribute']}")
    for a in sim.assets.values():
        if isinstance(a, Producer):
            if kind == "product-attributes" and def_id in a.config.get("attributes", {}):
                add("asset", a.id, f"config.attributes.{def_id}")
            for m in a.config.get("attribute_mappings") or []:
                if _mapping_uses(m, kind, def_id):
                    add("asset", a.id, f"config.attribute_mappings.{m['attribute']}")
        conds = []
        if isinstance(a, Splitter):
            conds = [(f"config.rules[{i}]", r) for i, r in enumerate(a.config.get("rules") or [])]
        elif isinstance(a, Sink):
            conds = [(f"config.completion_criteria[{i}]", c)
                     for i, c in enumerate(a.config.get("completion_criteria") or [])]
        for path, c in conds:
            if _condition_uses(c.get("attribute", ""), kind, def_id):
                add("asset", a.id, path)
    for s in sim.datasets.all_sessions():
        cfg = s.config
        if kind == "product-attributes" and def_id in cfg.get("attributes", []):
            add("dataset", s.id, "config.attributes")
        if kind in ("sensor-measurements", "composite-measurements") and any(
                m == def_id or m.endswith(f".{def_id}") for m in cfg.get("measurements", [])):
            add("dataset", s.id, "config.measurements")
    return out


def _mapping_uses(m: dict, kind: str, def_id: str) -> bool:
    if kind == "product-attributes":
        return m["attribute"] == def_id or (m["source"] == "input" and def_id in (m.get("ref"),
                                                                                  m.get("weight_attribute")))
    if kind == "machine-parameters":
        return m["source"] == "parameter" and m.get("ref") == def_id
    return m["source"] == "measurement" and m.get("ref") == def_id


def _condition_uses(attr: str, kind: str, def_id: str) -> bool:
    if kind == "product-attributes":
        return attr == f"attributes.{def_id}"
    if kind in ("sensor-measurements", "composite-measurements"):
        return attr == f"measurements.{def_id}"
    return False


def validate_all(sim) -> None:
    """Re-validate every catalogue reference of the simulation (used to guard catalogue edits)."""
    cat = sim.catalogue
    for pt in sim.product_types.values():
        cat.resolve_attributes(pt.attributes, f"product type '{pt.id}' attributes")
    for r in sim.recipes.values():
        cat.check_recipe_parameters(r.parameters, f"recipe '{r.id}' parameters")
    sim.check_attribute_mappings()
    hub = sim.industrial
    for t in hub.asset_types.values():
        hub.resolve_checked(t.profile, t.kind, f"asset type '{t.id}'")
    for aid in list(hub.bindings):
        if aid in sim.assets:
            hub.effective(aid)


def catalogue_summary(sim) -> dict:
    """Catalogue contents with usage counts, for the API/UI."""
    out = {}
    for kind in KINDS:
        rows = []
        for d in sim.catalogue.list(kind):
            used = find_usages(sim, kind, d["id"])
            rows.append({**d, "usage_count": len(used)})
        out[SCENARIO_KEYS[kind]] = rows
    return out


Resolver = Callable[[dict], dict]

__all__ = ["Catalogue", "KINDS", "SCENARIO_KEYS", "KIND_LABELS", "DEFINITION_CLASSES", "DefinitionBase",
           "ProductAttributeDefinition", "MachineParameterDefinition", "SensorMeasurementDefinition",
           "CompositeMeasurementDefinition", "find_usages", "validate_all", "catalogue_summary", "PRODUCT_FIELDS"]
