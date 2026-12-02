"use strict";
// Asset type form widgets: composite measurements, working conditions and behaviour models, plus the
// pre-save validation of the whole draft. Every reference (parameter, sensor, composite) must exist in the data
// catalogue; expressions use the controlled expression language (no code execution). Loaded after catalogue.js.

const COND_SEVERITIES = [["info", "normal"], ["warning", "warning"], ["critical", "critical"]];
const COND_ACTIONS = [["none", "no action"], ["block", "block production (machine unavailable)"], ["stop", "stop production"],
  ["fault", "fault (machine failed)"]];
const EFFECT_OPS_UI = [["multiply", "× multiply"], ["add", "+ add"], ["set", "= set"], ["min", "min"], ["max", "max"]];
const FEATURES_UI = {
  transformer: ["speed_pct", "time_multiplier", "processing_time_s", "quality_score", "defect_probability"],
  producer: ["interval_s", "batch_quantity", "defect_probability"],
};
const ALL_FEATURES = [...new Set(Object.values(FEATURES_UI).flat())];
const FEATURE_HELP = { speed_pct: "production speed (%)", time_multiplier: "cycle-time multiplier", processing_time_s: "processing time (s)",
  quality_score: "quality score (0–1)", defect_probability: "defect probability (0–1)", interval_s: "production interval (s)",
  batch_quantity: "batch size" };
const STATE_UI = ["running", "processing", "blocked", "idle", "operational", "stopped", "failed"];
const IDENT_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;

// expression input with a picker that inserts catalogue variables (param./sensor./composite./feature./state.)
function exprInput(ctx, value, placeholder, cls = "val") {
  const input = h("input", { class: `${cls} expr`, value: value ?? "", placeholder, spellcheck: "false" });
  const group = (label, items) => (items.length ? h("optgroup", { label }, items.map((v) => h("option", { value: v }, v))) : null);
  const pick = h("select", { class: "op var-pick", title: "insert a variable from the data catalogue" }, h("option", { value: "" }, "＋ variable"),
    group("Machine parameters", catDefs(ctx, "parameter").map((d) => `param.${d.id}`)),
    group("Sensor measurements", catDefs(ctx, "sensor").map((d) => `sensor.${d.id}`)),
    group("Composite measurements", catDefs(ctx, "composite").map((d) => `composite.${d.id}`)),
    group("Production features", ALL_FEATURES.map((f) => `feature.${f}`)),
    group("Machine state", STATE_UI.map((s) => `state.${s}`)));
  pick.addEventListener("change", () => {
    if (!pick.value) return;
    input.value += (input.value && !/[\s(,]$/.test(input.value) ? " " : "") + pick.value;
    pick.value = ""; fire(input);
  });
  return { input, el: h("span", { class: "expr-cell" }, input, pick) };
}
const labelled = (text, ...kids) => h("label", { class: "x lab" }, text, ...kids);
const optSelect = (opts, value, title) => {
  const s = h("select", { class: "op", title }, opts.map(([v, l]) => h("option", { value: v }, l)));
  s.value = opts.some(([v]) => v === value) ? value : opts[0][0];
  return s;
};
const numOrNull = (i) => (i.value.trim() === "" ? null : Number(i.value));

// working condition effect rows: {target, op, value (number or expression)}
function effectsWidget(ctx, effects) {
  return rowsWidget(effects || [], (e = { target: "speed_pct", op: "multiply", value: 0.5 }) => {
    const target = optSelect(ALL_FEATURES.map((f) => [f, `${f} – ${FEATURE_HELP[f]}`]), e.target, "production feature to change");
    const op = optSelect(EFFECT_OPS_UI, e.op, "how the value is applied");
    const val = h("input", { class: "val", value: showValue(e.value), placeholder: "number or expression, e.g. 0.5", title: "number or expression" });
    return { cells: [target, op, val], get: () => {
      const raw = val.value.trim();
      return { target: target.value, op: op.value, value: raw !== "" && Number.isFinite(Number(raw)) ? Number(raw) : raw };
    } };
  }, { addLabel: "+ Add effect", empty: "no effect on production (classification only)" });
}

WIDGETS.compositeDefs = (f, v, ctx) => rowsWidget(v || [], (c = { missing: "skip" }) => {
  const meas = defSelect(ctx, "composite", c.measurement, { placeholder: "— composite measurement —" });
  const expr = exprInput(ctx, c.expression, "formula, e.g. clamp(sensor.temp / param.setpoint, 0, 1)");
  const missing = optSelect([["skip", "skip if input missing"], ["default", "use default"], ["last", "keep last value"]], c.missing, "missing inputs policy");
  const def = h("input", { type: "number", step: "any", class: "num", value: c.default ?? "", placeholder: "default", title: "default when inputs are missing" });
  return { cells: [meas, infoSpan(ctx, "composite", meas), expr.el, missing, def], get: () => ({ ...c, measurement: meas.value,
    expression: expr.input.value.trim(), missing: missing.value, default: numOrNull(def) }) };
}, { addLabel: "+ Add composite measurement", empty: NO_DEFS("composite") });
STACKED_TYPES.add("compositeDefs");

WIDGETS.conditionDefs = (f, v, ctx) => rowsWidget(v || [], (c = { severity: "warning", priority: 0, enabled: true, effects: [], action: "none" }) => {
  const id = h("input", { class: "k", value: c.id ?? "", placeholder: "id, e.g. overheating", title: "condition id (letters, digits, _)" });
  const name = h("input", { class: "k", value: c.name && c.name !== c.id ? c.name : "", placeholder: "display name (optional)" });
  const sev = optSelect(COND_SEVERITIES, c.severity, "classification");
  const prio = h("input", { type: "number", step: 1, class: "num", value: c.priority ?? 0, title: "priority (higher wins on conflicts)" });
  const en = h("input", { type: "checkbox", checked: c.enabled !== false });
  const act = exprInput(ctx, c.activation, "active when, e.g. sensor.temp > 950");
  const deact = exprInput(ctx, c.deactivation ?? "", "clears when (optional), e.g. sensor.temp < 900");
  const on = h("input", { type: "number", min: 0, step: "any", class: "num", value: c.delay_on_s ?? 0 });
  const off = h("input", { type: "number", min: 0, step: "any", class: "num", value: c.delay_off_s ?? 0 });
  const action = optSelect(COND_ACTIONS, c.action, "effect on machine availability");
  const msg = h("input", { class: "val", value: c.message ?? "", placeholder: "message shown when active (optional)" });
  const effects = effectsWidget(ctx, c.effects);
  const block = h("div", { class: "cond-block" },
    h("div", { class: "line" }, id, name, labelled("class", sev), labelled("priority", prio), h("label", { class: "check" }, en, "enabled")),
    h("div", { class: "line" }, labelled("Active when", act.el)),
    h("div", { class: "line" }, labelled("Clears when", deact.el)),
    h("div", { class: "line" }, labelled("after", on, "s"), labelled("clear delay", off, "s"), labelled("action", action), msg),
    h("div", { class: "help" }, "Effects on production features (applied at the start of the next cycle):"), effects.el);
  return { cells: [block], get: () => ({ ...c, id: id.value.trim(), name: name.value.trim() || id.value.trim(), severity: sev.value,
    priority: Number(prio.value || 0), enabled: en.checked, activation: act.input.value.trim(),
    deactivation: deact.input.value.trim() || null, delay_on_s: Number(on.value || 0), delay_off_s: Number(off.value || 0),
    action: action.value, message: msg.value.trim(), effects: effects.get() }) };
}, { addLabel: "+ Add working condition", empty: "no working conditions defined" });
STACKED_TYPES.add("conditionDefs");

WIDGETS.behaviorDefs = (f, v, ctx) => rowsWidget(v || [], (b = { version: 1, enabled: true }) => {
  const id = h("input", { class: "k", value: b.id ?? "", placeholder: "id, e.g. speed_vs_temp" });
  const out = optSelect(ALL_FEATURES.map((x) => [x, `${x} – ${FEATURE_HELP[x]}`]), b.output, "simulation feature this behaviour computes");
  const expr = exprInput(ctx, b.expression, "e.g. 100 - 0.05 * (sensor.temp - param.setpoint)");
  const when = exprInput(ctx, b.when ?? "", "only when (optional), e.g. not condition.overheating");
  const min = h("input", { type: "number", step: "any", class: "num", value: b.min ?? "", placeholder: "min" });
  const max = h("input", { type: "number", step: "any", class: "num", value: b.max ?? "", placeholder: "max" });
  const en = h("input", { type: "checkbox", checked: b.enabled !== false });
  const desc = h("input", { class: "val", value: b.description ?? "", placeholder: "description (optional)" });
  const block = h("div", { class: "cond-block" },
    h("div", { class: "line" }, id, labelled("computes", out), labelled("limit", min, "…", max), h("label", { class: "check" }, en, "enabled")),
    h("div", { class: "line" }, labelled("Value", expr.el)),
    h("div", { class: "line" }, labelled("Only when", when.el)),
    h("div", { class: "line" }, desc));
  return { cells: [block], get: () => ({ ...b, id: id.value.trim(), name: b.name && b.name !== b.id ? b.name : id.value.trim(), output: out.value,
    expression: expr.input.value.trim(), when: when.input.value.trim() || null, min: numOrNull(min), max: numOrNull(max),
    enabled: en.checked, description: desc.value.trim() }) };
}, { addLabel: "+ Add behaviour", empty: "no behaviour models defined" });
STACKED_TYPES.add("behaviorDefs");

// Pre-save validation of the whole draft: structure, catalogue references, expression syntax and variable references.
// Returns a list of problems (empty = valid). The server re-validates on save.
async function validateTypeDraft(body, ctx) {
  const errs = [];
  const p = body.profile || {};
  const kind = body.kind;
  if (!body.name) errs.push("Name is required.");
  if (!IDENT_RE.test((body.id || "").replace(/-/g, "_"))) errs.push("ID must contain only letters, digits, '-' and '_'.");
  const dupes = (items, key, what) => {
    const seen = new Set();
    for (const it of items) { if (seen.has(it[key])) errs.push(`${what} '${it[key]}' is defined more than once.`); seen.add(it[key]); }
  };
  const refs = [["parameters", "parameter", "parameter", "Machine parameter"], ["sensors", "measurement", "sensor", "Sensor measurement"],
    ["composites", "measurement", "composite", "Composite measurement"]];
  for (const [section, key, which, label] of refs) {
    for (const it of p[section] || []) {
      if (!catFind(ctx, which, it[key])) errs.push(`${label} '${it[key]}' is not in the data catalogue.`);
    }
    dupes(p[section] || [], key, label);
  }
  for (const c of p.composites || []) if (!c.expression) errs.push(`Composite '${c.measurement}' needs a formula.`);
  const features = new Set(FEATURES_UI[kind] || []);
  const checks = [];   // [where, expression]
  for (const c of p.conditions || []) {
    const w = `Condition '${c.id || "?"}'`;
    if (!IDENT_RE.test(c.id)) errs.push(`${w}: id must start with a letter/underscore and contain only letters, digits and _.`);
    if (!c.activation) errs.push(`${w}: 'Active when' is required.`); else checks.push([`${w} activation`, c.activation]);
    if (c.deactivation) checks.push([`${w} 'Clears when'`, c.deactivation]);
    for (const e of c.effects) {
      if (!features.has(e.target)) errs.push(`${w}: ${e.target} is not available for a ${kind} (available: ${[...features].join(", ") || "none"}).`);
      if (e.value === "" || e.value === null) errs.push(`${w}: every effect needs a value.`);
      else if (typeof e.value === "string") checks.push([`${w} effect value`, e.value]);
    }
    if (c.action === "block" && !features.size) errs.push(`${w}: 'block' only applies to producers and transformers.`);
  }
  for (const b of p.behaviors || []) {
    const w = `Behaviour '${b.id || "?"}'`;
    if (!IDENT_RE.test(b.id)) errs.push(`${w}: id must start with a letter/underscore and contain only letters, digits and _.`);
    if (!features.has(b.output)) errs.push(`${w}: ${b.output} is not available for a ${kind} (available: ${[...features].join(", ") || "none"}).`);
    if (!b.expression) errs.push(`${w}: a value expression is required.`); else checks.push([`${w} value`, b.expression]);
    if (b.when) checks.push([`${w} 'Only when'`, b.when]);
    if (b.min !== null && b.max !== null && b.min > b.max) errs.push(`${w}: min must not exceed max.`);
  }
  dupes(p.conditions || [], "id", "Condition");
  dupes(p.behaviors || [], "id", "Behaviour");
  for (const c of p.composites || []) if (c.expression) checks.push([`Composite '${c.measurement}'`, c.expression]);
  for (const s of p.sensors || []) for (const k of ["expression", "target"]) if (s.model?.[k]) checks.push([`Sensor '${s.measurement}' model`, s.model[k]]);
  const names = {
    param: new Set((p.parameters || []).map((x) => x.parameter)), sensor: new Set((p.sensors || []).map((x) => x.measurement)),
    composite: new Set((p.composites || []).map((x) => x.measurement)), condition: new Set((p.conditions || []).map((x) => x.id)),
    feature: features, state: new Set([...STATE_UI, "unconfigured"]),
  };
  const known = (v) => {
    const [head, ...rest] = v.split(".");
    if (["t", "self", "dt", "cycle"].includes(head)) return true;
    if (head === "recipe" || head === "config") return rest.length > 0;
    return !!names[head]?.has(rest.join("."));
  };
  const results = await Promise.all(checks.map(([w, expression]) => api("POST", "/api/expressions/validate", { expression })
    .then((r) => [w, r]).catch((e) => [w, { valid: false, error: e.message }])));
  for (const [w, r] of results) {
    if (!r.valid) { errs.push(`${w}: ${r.error}`); continue; }
    const unknown = (r.variables || []).filter((v) => !known(v));
    if (unknown.length) errs.push(`${w}: unknown variable(s) ${unknown.join(", ")} – add the parameter/sensor/composite/condition to this type first.`);
  }
  return [...new Set(errs)];
}
