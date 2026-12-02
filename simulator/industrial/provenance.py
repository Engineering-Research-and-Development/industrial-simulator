"""Human-readable explanation of product attribute provenance.

Attribute mappings (producers and transformers) record a provenance entry per attribute when they are
evaluated (see :meth:`IndustrialHub.resolve_attributes`). This module turns such an entry into a
structured explanation that answers, for one product attribute:

* which attribute was populated (and its catalogue name / unit),
* which source provided the value (sensor or composite measurement, machine parameter, input product
  attribute, expression, production order, cycle field, external event, ...),
* how the value was obtained (``method``: copied, calculated, aggregated, inherited, constant, default,
  external or not populated),
* when the mapping was evaluated.

Names and units are taken from the central data catalogue so the UI, product records and dataset
exports describe attributes and sources consistently.
"""

from __future__ import annotations

from typing import Any

# provenance ``kind`` -> normalised method shown to users
METHODS = {
    "copied": "copied", "metadata": "copied", "aggregated": "aggregated", "calculated": "calculated",
    "inherited": "inherited", "constant": "constant", "default": "default", "external": "external",
    "skipped": "not populated", "missing": "not populated",
}
METHOD_TEXT = {
    "copied": "Copied unchanged from the source",
    "aggregated": "Aggregated from several source observations",
    "calculated": "Calculated by an expression",
    "inherited": "Inherited from the input product(s) consumed by the cycle",
    "constant": "Fixed value configured on the producer/transformer",
    "default": "Default value of the attribute definition",
    "external": "Reported by an external system",
    "not populated": "No value was recorded",
}
SOURCE_LABELS = {
    "measurement": "measurement", "parameter": "machine parameter", "feature": "cycle feature",
    "condition": "working condition", "order": "production order", "cycle": "production cycle",
    "expression": "expression", "input": "input product attribute", "constant": "constant",
    "static_config": "static configuration", "attribute_default": "attribute default", "external": "external event",
}
# History-entry attributes describing the machine (not the product) during an activity.
MACHINE_CONTEXT_KEYS = frozenset({"readings", "working_conditions", "classification", "transformer_speed",
                                  "time_multiplier", "config_version", "speed_pct", "behaviors_applied",
                                  "interval_s", "length_m", "speed_m_s"})

STATUS_TEXT = {
    "ok": "", "missing_default": "the source had no value; the mapping default was used",
    "missing_type_default": "the source had no value; the attribute default was used",
    "missing": "the source had no value and no default exists",
    "missing_null": "the source had no value; the attribute was left empty",
    "missing_skipped": "the source had no value; the mapping was skipped",
    "condition_false": "the mapping condition was false; the mapping was skipped",
    "invalid": "the computed value violated the attribute definition and was rejected",
    "required_missing": "the attribute is required but no value was produced",
    "undefined": "the attribute is not defined for this product type",
}


def split_history_attributes(attrs: dict | None) -> tuple[dict, dict]:
    """Split a history entry's attributes into product-activity attributes and machine context.

    Machine context (operating readings, speed, working conditions, classification, configuration
    version) describes the machine during the activity; it belongs to machine datasets and is kept
    apart from the product's own history.
    """
    product, machine = {}, {}
    for k, v in (attrs or {}).items():
        (machine if k in MACHINE_CONTEXT_KEYS else product)[k] = v
    return product, machine


def _cat_name(cat, kind: str, ref: Any) -> tuple[str | None, str]:
    d = cat.find(kind, ref) if cat is not None else None
    return (d.name, d.unit) if d is not None else (None, "")


def _source(prov: dict, cat) -> dict:
    st = prov.get("source_type")
    mapping = prov.get("mapping") or {}
    ref = prov.get("ref", mapping.get("ref"))
    out: dict[str, Any] = {"type": st, "type_label": SOURCE_LABELS.get(st, st or "unknown"), "ref": ref}
    agg = prov.get("aggregation", mapping.get("aggregation"))
    if st == "measurement":
        d = cat.measurement(ref) if cat is not None and isinstance(ref, str) else None
        kind = "composite measurement" if d is not None and d.KIND == "composite-measurements" else "sensor measurement"
        out.update(type_label=kind, name=d.name if d else ref, unit=prov.get("unit") or (d.unit if d else ""),
                   aggregation=agg, asset_id=prov.get("asset_id"))
        if prov.get("observation_count") is not None:
            out["observation_count"] = prov["observation_count"]
            out["window"] = [prov.get("first_time"), prov.get("last_time")]
        basis = "over the cycle's observations" if prov.get("basis") == "cycle" else (
            "latest observation" if prov.get("basis") == "latest" else "")
        out["text"] = f"{kind} '{out['name']}' on asset {prov.get('asset_id')}" + \
            (f", {agg}" if agg else "") + (f" ({basis})" if basis else "")
    elif st == "parameter":
        name, unit = _cat_name(cat, "machine-parameters", ref)
        out.update(name=name or ref, unit=unit, asset_id=prov.get("asset_id"))
        out["text"] = f"machine parameter '{out['name']}' of asset {prov.get('asset_id')}"
    elif st == "input":
        name, unit = _cat_name(cat, "product-attributes", ref)
        ids = prov.get("input_product_ids") or []
        out.update(name=name or ref, unit=unit, aggregation=agg, input_product_ids=list(ids),
                   input_slot=mapping.get("input_slot"), input_product_type_id=mapping.get("input_product_type_id"))
        out["text"] = f"attribute '{out['name']}' of {len(ids)} input product(s)" + (f", {agg}" if agg else "")
    elif st == "expression":
        out.update(formula=prov.get("formula") or mapping.get("expression"))
        out["text"] = f"expression {out['formula']}"
    elif st == "order":
        out.update(order_id=prov.get("order_id"))
        out["text"] = f"field '{ref}' of production order {prov.get('order_id') or '(none)'}"
    elif st == "cycle":
        out["text"] = f"field '{ref}' of production cycle {prov.get('cycle_id')}"
    elif st == "feature":
        out["text"] = f"cycle feature '{ref}' computed on asset {prov.get('asset_id')}"
    elif st == "condition":
        out["text"] = f"working condition '{ref}' of asset {prov.get('asset_id')}"
    elif st == "constant":
        out.update(value=mapping.get("value"))
        out["text"] = "constant value configured in the mapping"
    elif st == "static_config":
        out["text"] = f"static attribute value configured on asset {prov.get('asset_id')}"
    elif st == "attribute_default":
        out["text"] = "default value of the attribute definition"
    elif st == "external":
        out.update(event_id=prov.get("event_id"))
        ev = f" {prov['event_id']}" if prov.get("event_id") else ""
        out["text"] = f"external event{ev} for asset {prov.get('asset_id')}"
    else:
        out["text"] = "unknown source"
    return out


def _evaluated(prov: dict) -> dict:
    at = prov.get("evaluated_at")
    st = prov.get("source_type")
    if st == "external":
        text = "when the external product update was received"
        trigger = "external_event"
    elif prov.get("cycle_id"):
        text = f"at the end of production cycle {prov['cycle_id']} on asset {prov.get('asset_id')}, " \
               "when the product was created"
        trigger = "cycle_end"
    else:
        text = "when the product was created"
        trigger = "product_creation"
    if at is not None:
        text += f" (t = {at:g} s)"
    cond = (prov.get("mapping") or {}).get("when")
    if cond:
        text += f"; only if {cond}"
    return {"trigger": trigger, "at": at, "cycle_id": prov.get("cycle_id"), "asset_id": prov.get("asset_id"),
            "condition": cond, "text": text}


def explain(attribute: str, prov: dict | None, cat=None) -> dict:
    """Structured, human-readable explanation of one attribute's provenance entry."""
    if not prov:
        return {"attribute": attribute, "method": "unknown", "status": None,
                "summary": "No provenance was recorded for this attribute (set before mappings were tracked)."}
    method = METHODS.get(prov.get("kind"), prov.get("kind") or "unknown")
    src = _source(prov, cat)
    ev = _evaluated(prov)
    status = prov.get("status")
    note = STATUS_TEXT.get(status, status or "")
    if prov.get("error"):
        note = f"{note}: {prov['error']}" if note else prov["error"]
    summary = f"{METHOD_TEXT.get(method, method)} — source: {src['text']}; evaluated {ev['text']}."
    if prov.get("transform"):
        t = prov["transform"]
        summary += f" Value transformed as value × {t.get('scale')} + {t.get('offset')}."
    if note:
        summary += f" Note: {note}."
    return {"attribute": attribute, "method": method, "kind": prov.get("kind"), "status": status,
            "source": src, "evaluated": ev, "transform": prov.get("transform"), "note": note or None,
            "summary": summary}


__all__ = ["explain", "split_history_attributes", "METHODS", "METHOD_TEXT", "SOURCE_LABELS",
           "MACHINE_CONTEXT_KEYS"]
