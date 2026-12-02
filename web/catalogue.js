"use strict";
// Data catalogue: the single source of truth for product attributes, machine parameters, sensor measurements and
// composite measurements. Provides the "Data" tab (definition CRUD with usage counts), picker widgets used by
// configuration forms (which reference definitions instead of introducing names) and the migration report dialog.
// Loaded after forms.js, app.js and industrial.js.

const CAT = {
  attribute: { key: "product_attributes", kind: "product-attributes", title: "Product attributes", one: "product attribute",
    types: ["number", "integer", "boolean", "string", "enum", "json"], hint: "Properties describing a product (purity, grade, lot…)." },
  parameter: { key: "machine_parameters", kind: "machine-parameters", title: "Machine parameters", one: "machine parameter",
    types: ["number", "integer", "boolean", "string", "enum", "json"], hint: "Configuration / operating settings of a machine (setpoints…). Used as param.<id>." },
  sensor: { key: "sensor_measurements", kind: "sensor-measurements", title: "Sensor measurements", one: "sensor measurement",
    types: ["number", "integer", "boolean"], hint: "Values observed by sensors. Used as sensor.<id>." },
  composite: { key: "composite_measurements", kind: "composite-measurements", title: "Composite measurements", one: "composite measurement",
    types: ["number", "integer", "boolean"], hint: "Values derived by calculation; the formula is set where the measurement is used (asset profile). Used as composite.<id>." },
};
const NUMERIC_TYPES = ["number", "integer"];

const catDefs = (ctx, which) => ctx?.catalogue?.[CAT[which].key] || [];
const catFind = (ctx, which, id) => catDefs(ctx, which).find((d) => d.id === id);
function defLabel(d) {
  const name = d.name && d.name !== d.id ? `${d.name} (${d.id})` : d.id;
  return `${name}${d.unit ? ` [${d.unit}]` : ""}${d.status === "deprecated" ? " – deprecated" : ""}`;
}
function defInfo(d) {
  if (!d) return "";
  const c = d.constraints || {};
  const range = c.min !== null && c.min !== undefined || c.max !== null && c.max !== undefined ? ` ${c.min ?? ""}…${c.max ?? ""}` : "";
  return `${d.data_type}${d.unit ? ` · ${d.unit}` : ""}${range}${c.allowed ? ` · ${c.allowed.join("|")}` : ""}`;
}

// <select> of catalogue definitions (deprecated ones only when already selected)
function defSelect(ctx, whiches, value, { filter, placeholder = "— select —", cls = "k def" } = {}) {
  const defs = [].concat(...[].concat(whiches).map((w) => catDefs(ctx, w)))
    .filter((d) => (d.status !== "deprecated" || d.id === value) && (!filter || filter(d) || d.id === value));
  const s = h("select", { class: cls }, h("option", { value: "" }, placeholder), defs.map((d) => h("option", { value: d.id, title: d.description || "" }, defLabel(d))));
  if (value && !defs.some((d) => d.id === value)) s.append(h("option", { value }, `${value} (not in catalogue)`));
  s.value = value || "";
  return s;
}

// value editor typed after a definition (enum → select, boolean → select, numbers → number input)
function typedInput(def, value, placeholder = "value") {
  const t = def?.data_type || "string";
  if (t === "enum" || t === "boolean") {
    const opts = t === "boolean" ? ["true", "false"] : def.constraints?.allowed || [];
    const s = h("select", { class: "num" }, h("option", { value: "" }, placeholder), opts.map((o) => h("option", { value: o }, o)));
    s.value = value === null || value === undefined ? "" : String(value);
    return { el: s, get: () => (s.value === "" ? null : t === "boolean" ? s.value === "true" : s.value) };
  }
  const numeric = NUMERIC_TYPES.includes(t);
  const i = h("input", { class: "num", placeholder, value: showValue(value), type: numeric ? "number" : "text", step: t === "integer" ? 1 : "any" });
  return { el: i, get: () => {
    const v = i.value.trim();
    if (v === "") return null;
    return numeric ? Number(v) : t === "json" ? smartParse(v) : v;
  } };
}
// a cell whose typed value editor follows the selected definition
function typedCell(ctx, which, sel, value, placeholder) {
  const cell = h("span", { class: "inline" });
  let cur = null;
  const render = (v) => { cur = typedInput(catFind(ctx, which, sel.value), v, placeholder); cell.replaceChildren(cur.el); };
  render(value);
  sel.addEventListener("change", () => render(null));
  return { el: cell, get: () => cur.get() };
}
function rangeInputs(u) {
  const min = h("input", { value: u.min ?? "", placeholder: "min", class: "num", type: "number", step: "any", title: "narrower minimum (optional)" });
  const max = h("input", { value: u.max ?? "", placeholder: "max", class: "num", type: "number", step: "any", title: "narrower maximum (optional)" });
  return { min, max, get: () => [min.value === "" ? null : Number(min.value), max.value === "" ? null : Number(max.value)] };
}
const infoSpan = (ctx, which, sel) => {
  const span = h("span", { class: "muted def-info" });
  const sync = () => { const d = catFind(ctx, which, sel.value); span.textContent = defInfo(d); span.title = d?.description || ""; };
  sel.addEventListener("change", sync); sync();
  return span;
};
const NO_DEFS = (which) => `no ${CAT[which].title.toLowerCase()} referenced · definitions are managed in the Data tab`;

// product type → product attribute usages {attribute, required, default, min, max, allowed}
WIDGETS.attrUsages = (f, v, ctx) => rowsWidget(v || [], (u = {}) => {
  const sel = defSelect(ctx, "attribute", u.attribute);
  const def = typedCell(ctx, "attribute", sel, u.default, "default");
  const r = rangeInputs(u);
  const allowed = h("input", { value: (u.allowed || []).join(", "), placeholder: "allowed subset", class: "val" });
  const req = h("input", { type: "checkbox", checked: !!u.required });
  const sync = () => {
    const t = catFind(ctx, "attribute", sel.value)?.data_type;
    r.min.style.display = r.max.style.display = NUMERIC_TYPES.includes(t) ? "" : "none";
    allowed.style.display = t === "enum" || t === "string" ? "" : "none";
  };
  sel.addEventListener("change", sync); sync();
  return { cells: [sel, infoSpan(ctx, "attribute", sel), def.el, r.min, r.max, allowed, h("label", { class: "check", title: "required" }, req, "req")],
    get: () => {
      const [min, max] = r.get();
      const al = allowed.style.display === "none" ? [] : allowed.value.split(",").map((s) => s.trim()).filter(Boolean);
      return { attribute: sel.value, required: req.checked, default: def.get(), min: r.min.style.display === "none" ? null : min,
        max: r.max.style.display === "none" ? null : max, allowed: al.length ? al : null };
    } };
}, { addLabel: "+ Reference attribute", empty: NO_DEFS("attribute") });

// asset profile → machine parameter usages {parameter, default, min, max, allowed, overridable}
WIDGETS.paramUsages = (f, v, ctx) => rowsWidget(v || [], (u = { overridable: true }) => {
  const sel = defSelect(ctx, "parameter", u.parameter);
  const catDefault = () => showValue(catFind(ctx, "parameter", sel.value)?.default);
  const def = typedCell(ctx, "parameter", sel, u.default, "default");
  const r = rangeInputs(u);
  const ov = h("input", { type: "checkbox", checked: u.overridable !== false });
  const sync = () => {
    const d = catFind(ctx, "parameter", sel.value);
    r.min.style.display = r.max.style.display = NUMERIC_TYPES.includes(d?.data_type) ? "" : "none";
    const inp = def.el.querySelector("input"); if (inp) inp.placeholder = catDefault() ? `default (${catDefault()})` : "default";
  };
  sel.addEventListener("change", sync); sync();
  return { cells: [sel, infoSpan(ctx, "parameter", sel), def.el, r.min, r.max, h("label", { class: "check", title: "instances may override" }, ov, "overridable")],
    get: () => {
      const [min, max] = r.get();
      const out = { ...u, parameter: sel.value, default: def.get(), min, max, overridable: ov.checked };
      delete out.name;
      return out;
    } };
}, { addLabel: "+ Reference parameter", empty: NO_DEFS("parameter") });

// {definition id: value} maps: recipe parameters (machine parameters) and producer static attributes
function defValues(which, addLabel) {
  return (f, v, ctx) => rowsWidget(Object.entries(v || {}), ([k, val] = ["", null]) => {
    const sel = defSelect(ctx, which, k);
    const value = typedCell(ctx, which, sel, val);
    return { cells: [sel, infoSpan(ctx, which, sel), value.el], get: () => [sel.value, value.get()] };
  }, { addLabel, empty: f.empty || "none", collect: (rows) => Object.fromEntries(rows.filter(([k]) => k)) });
}
WIDGETS.paramValues = defValues("parameter", "+ Add parameter");
WIDGETS.attrValues = defValues("attribute", "+ Add attribute");

// multi-select of catalogue definitions (values not in the catalogue, e.g. asset-scoped "t1.temp", are kept)
WIDGETS.defMulti = (f, v, ctx) => {
  const defs = [].concat(...f.which.map((w) => catDefs(ctx, w)));
  const extra = (v || []).filter((x) => !defs.some((d) => d.id === x));
  const opts = [...defs.map((d) => [d.id, defLabel(d)]), ...extra.map((x) => [x, x])];
  const boxes = opts.map(([val]) => [val, h("input", { type: "checkbox", checked: (v || []).includes(val) })]);
  return { el: h("div", { class: "checks" }, boxes.length ? boxes.map(([, b], i) => h("label", { class: "check" }, b, opts[i][1]))
    : h("span", { class: "hint" }, "the data catalogue has no definitions of this kind")),
  get: () => boxes.filter(([, b]) => b.checked).map(([val]) => val) };
};
["attrUsages", "paramUsages", "paramValues", "attrValues", "defMulti"].forEach((t) => STACKED_TYPES.add(t));

// datalists of catalogue ids for free-text references (mapping refs, rule attributes)
function catalogueDatalists(ctx) {
  ensureDatalist("dl-cat-attrs", catDefs(ctx, "attribute").map((d) => [d.id, d.name]));
  ensureDatalist("dl-cat-params", catDefs(ctx, "parameter").map((d) => [d.id, d.name]));
  ensureDatalist("dl-cat-meas", [...catDefs(ctx, "sensor"), ...catDefs(ctx, "composite")].map((d) => [d.id, d.name]));
}

// ------------------------------------------------------------------ Data tab
let dataCatalogue = null;
async function renderDataCatalogue() {
  const el = $("#data-catalogue");
  if (!el) return;
  try { dataCatalogue = await api("GET", "/api/catalogue"); } catch (e) { el.innerHTML = `<p class="hint">${esc(e.message)}</p>`; return; }
  el.innerHTML = Object.entries(CAT).map(([which, spec]) => {
    const defs = dataCatalogue[spec.key] || [];
    return `<div class="cat-head"><h4>${esc(spec.title)} <span class="muted">(${defs.length})</span></h4>
      <button class="small primary" data-cnew="${which}">+ New</button></div><p class="hint">${esc(spec.hint)}</p>
      ${defs.map((d) => defCard(which, d)).join("") || '<p class="hint">none</p>'}`;
  }).join("");
}
function defCard(which, d) {
  const used = d.usage_count || 0;
  const extra = [d.quantity ? `quantity ${esc(d.quantity)}` : "", d.default !== undefined && d.default !== null ? `default <b>${esc(showValue(d.default))}</b>` : "",
    d.effective ? `applies ${esc(d.effective.replace("_", " "))}` : ""].filter(Boolean).join(" · ");
  return `<div class="card def-card${d.status === "deprecated" ? " deprecated" : ""}"><div class="card-head"><b>${esc(d.name)}</b>
    ${d.status === "deprecated" ? '<span class="badge">deprecated</span>' : ""}
    <span class="card-actions"><button class="small" data-cedit="${which}" data-id="${esc(d.id)}">Edit</button>
    <button class="small" data-cuse="${which}" data-id="${esc(d.id)}" title="show where it is used">Used ×${used}</button>
    <button class="small" data-cdep="${which}" data-id="${esc(d.id)}">${d.status === "deprecated" ? "Reactivate" : "Deprecate"}</button>
    <button class="small del" data-cdel="${which}" data-id="${esc(d.id)}" ${used ? 'disabled title="in use: remove the references or deprecate it"' : 'title="delete"'}>✕</button></span></div>
    <div class="muted"><code>${esc(d.id)}</code> · ${esc(defInfo(d))} · v${d.version}</div>
    ${d.description ? `<div>${esc(d.description)}</div>` : ""}${extra ? `<div class="muted">${extra}</div>` : ""}</div>`;
}
function defFields(which, editing, locked) {
  const spec = CAT[which];
  const lockHelp = locked ? "Locked: the definition is in use. Create a new definition to change it." : null;
  const fields = [
    { key: "name", label: "Name", type: "text", placeholder: "e.g. Melt temperature" },
    { key: "id", label: "ID", type: "text", readonly: editing, placeholder: "auto from name",
      help: editing ? "IDs are immutable" : "Stable identifier used in expressions and data: letters, digits and _" },
    { key: "description", label: "Description", type: "text", multiline: true },
    locked ? { key: "data_type", label: "Data type", type: "text", readonly: true, help: lockHelp }
      : { key: "data_type", label: "Data type", type: "select", options: spec.types },
    { key: "unit", label: "Unit", type: "text", readonly: locked, placeholder: "e.g. degC", list: "dl-units",
      showIf: (v) => NUMERIC_TYPES.includes(v.data_type), help: locked ? lockHelp : "Only numeric definitions have a unit" },
  ];
  if (which === "sensor" || which === "composite")
    fields.push({ key: "quantity", label: "Quantity", type: "text", readonly: locked, placeholder: "auto from unit (temperature…)" });
  fields.push({ row: "Range", fields: [{ key: "min", type: "number", step: "any" }, { key: "max", type: "number", step: "any" }],
    showIf: (v) => NUMERIC_TYPES.includes(v.data_type) });
  if (which === "attribute" || which === "parameter")
    fields.push({ key: "allowed", label: "Allowed values", type: "csv", placeholder: "a, b, c", showIf: (v) => ["enum", "string"].includes(v.data_type),
      help: "Required for enum definitions" },
    { key: "default", label: "Default", type: "text", placeholder: which === "parameter" ? "used when the usage sets no default" : "optional" });
  if (which === "parameter")
    fields.push({ key: "effective", label: "Changes apply", type: "select", options: [["next_cycle", "at the next cycle"], ["immediate", "immediately"]] });
  if (editing) fields.push({ key: "status", label: "Status", type: "select", options: [["active", "active"], ["deprecated", "deprecated (hidden from pickers)"]] });
  return fields;
}
function defToForm(d) {
  const c = d.constraints || {};
  return { ...d, min: c.min ?? null, max: c.max ?? null, allowed: c.allowed || [], default: showValue(d.default) };
}
function defFromForm(which, v) {
  const t = v.data_type, numeric = NUMERIC_TYPES.includes(t), listed = ["enum", "string"].includes(t);
  const body = { id: v.id || slug(v.name || "").replace(/-/g, "_"), name: v.name, description: v.description, data_type: t,
    unit: numeric ? v.unit || "" : "",
    constraints: { min: numeric ? v.min : null, max: numeric ? v.max : null, allowed: listed && v.allowed?.length ? v.allowed : null } };
  if (which === "sensor" || which === "composite") body.quantity = numeric ? v.quantity || "" : "";
  if (which === "attribute" || which === "parameter") {
    const d = (v.default ?? "").trim();
    body.default = d === "" ? null : numeric ? Number(d) : t === "boolean" ? d === "true" : t === "json" ? smartParse(d) : d;
  }
  if (which === "parameter") body.effective = v.effective;
  if ("status" in v) body.status = v.status;
  return body;
}
async function defDialog(which, existing) {
  const spec = CAT[which];
  try { ensureDatalist("dl-units", (await api("GET", "/api/units")).map((u) => [u])); } catch { /* units are optional */ }
  const locked = !!existing && (existing.usage_count || 0) > 0;
  openFormDialog({
    title: `${existing ? "Edit" : "New"} ${spec.one}`, subtitle: spec.hint, ctx: {},
    fields: defFields(which, !!existing, locked), value: existing ? defToForm(existing) : { data_type: spec.types[0], effective: "next_cycle" },
    submitLabel: existing ? "Save" : "Create",
    onBuilt: (form, box) => { if (!existing) wireSlug(box); },
    onSubmit: async (v) => {
      if (!v.name) throw new Error("name is required");
      const body = defFromForm(which, v);
      if (existing) { delete body.id; await api("PUT", `/api/catalogue/${spec.kind}/${enc(existing.id)}`, body); }
      else await api("POST", `/api/catalogue/${spec.kind}`, body);
      toast(`${spec.one} ${existing ? "saved" : "created"}`, true);
      renderDataCatalogue();
    },
  });
}
function infoDialog(title, html, subtitle) {
  const body = h("div", { class: "info-body" }); body.innerHTML = html;
  const box = h("div", { class: "dialog wide" }, h("h3", {}, title), subtitle ? h("p", { class: "hint" }, subtitle) : null, body,
    h("div", { class: "row end" }, h("button", { type: "button", class: "primary", onclick: closeModal }, "Close")));
  $("#modal-content").replaceChildren(box);
  $("#modal").classList.remove("hidden");
}
async function usagesDialog(which, id) {
  const spec = CAT[which];
  const u = await api("GET", `/api/catalogue/${spec.kind}/${enc(id)}/usages`);
  infoDialog(`${spec.one} '${id}' is used by`, u.length
    ? `<table class="hist"><tr><th>entity</th><th>id</th><th>where</th></tr>${u.map((x) =>
      `<tr><td>${esc(x.entity.replace("_", " "))}</td><td><code>${esc(x.id)}</code></td><td><code>${esc(x.path)}</code></td></tr>`).join("")}</table>`
    : '<p class="hint">Not referenced by any configuration: it can be deleted.</p>');
}
$("#tab-data")?.addEventListener("click", (ev) => {
  const b = ev.target.closest("button");
  if (!b || b.disabled) return;
  const { cnew, cedit, cuse, cdep, cdel, id } = b.dataset;
  const find = (w) => (dataCatalogue?.[CAT[w].key] || []).find((d) => d.id === id);
  if (cnew) return defDialog(cnew).catch((e) => toast(e.message));
  if (cedit) return defDialog(cedit, find(cedit)).catch((e) => toast(e.message));
  if (cuse) return usagesDialog(cuse, id).catch((e) => toast(e.message));
  if (cdep) {
    const d = find(cdep);
    return act(async () => { await api("PUT", `/api/catalogue/${CAT[cdep].kind}/${enc(id)}`, { status: d.status === "deprecated" ? "active" : "deprecated" }); renderDataCatalogue(); },
      d.status === "deprecated" ? "Reactivated" : "Deprecated (hidden from pickers)");
  }
  if (cdel && confirm(`Delete ${CAT[cdel].one} '${id}'?`))
    act(async () => { await api("DELETE", `/api/catalogue/${CAT[cdel].kind}/${enc(id)}`); renderDataCatalogue(); }, "Deleted");
});

TAB_RENDER.data = renderDataCatalogue;

// ------------------------------------------------------------------ migration report (scenario load / import)
function showMigrationReport(m) {
  if (!m || (!m.migrated && !(m.conflicts || []).length)) return;
  const created = Object.entries(m.created || {}).filter(([, ids]) => ids.length);
  const conflicts = m.conflicts || [];
  const html = `${conflicts.length ? `<h4 class="bad">Conflicting definitions (${conflicts.length})</h4><p class="hint">The same name is defined differently in several places.
      Make the definitions consistent in the file and import it again; nothing was loaded.</p>
      ${conflicts.map((c) => `<div class="card"><b>${esc(c.kind)} <code>${esc(c.id)}</code></b>: ${esc(c.problem)}
        <ul>${c.details.map((d) => `<li>${esc(d)}</li>`).join("")}</ul></div>`).join("")}` : ""}
    ${created.length && !conflicts.length ? `<h4>Catalogue definitions created</h4>${created.map(([k, ids]) =>
      `<div><b>${esc(k.replace("_", " "))}</b>: ${ids.map((i) => `<span class="chip">${esc(i)}</span>`).join(" ")}</div>`).join("")}` : ""}
    ${(m.warnings || []).length ? `<h4>Warnings</h4><ul>${m.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}`;
  infoDialog(conflicts.length ? "Scenario cannot be migrated" : "Scenario migrated to the data catalogue format", html,
    `${esc(m.from)} → ${esc(m.to)}. ${conflicts.length ? "" : "Review the Data tab; save the scenario to keep the migrated format."}`);
}
