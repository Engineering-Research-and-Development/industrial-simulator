"use strict";
// Industrial extensions of the UI: asset types, instance profiles (parameters, sensors, composites, conditions,
// behaviors), synchronisation modes, live measurements, external ingestion (REST / MQTT) and dataset sessions.
// Loaded after app.js and forms.js; uses their helpers (api, act, toast, esc, fmt, h, buildForm, …).

const enc = encodeURIComponent;
const PROFILE_SECTIONS = ["parameters", "sensors", "composites", "conditions", "behaviors"];
const OVERRIDABLE = ["sensors", "composites", "conditions", "behaviors"];
const SECTION_ID = { parameters: "name", sensors: "id", composites: "id", conditions: "id", behaviors: "id" };
// Profiles reference the data catalogue: "setpoint" (machine parameter), "temp" (sensor measurement) and "health"
// (composite measurement) must be defined in the Data tab; name, type and unit come from there.
const PROFILE_SKELETON = {
  parameters: [{ parameter: "setpoint", default: 900, min: 0, max: 2000 }],
  sensors: [{ measurement: "temp", sample_interval_s: 5, external_key: "TT101",
    model: { type: "first_order", target: "param.setpoint", time_constant_s: 30, initial: 20 }, noise_std: 1 }],
  composites: [{ measurement: "health", expression: "clamp(sensor.temp / param.setpoint, 0, 1)" }],
  conditions: [{ id: "cold", severity: "warning", activation: "sensor.temp < 500", deactivation: "sensor.temp > 520",
    effects: [{ target: "processing_time_s", op: "multiply", value: 1.5 }] }],
  behaviors: [],
};
const EXPR_HELP = "Variables (ids from the Data tab): param.<id>, sensor.<id>, composite.<id>, condition.<id> (active?), feature.<name> (speed_pct, processing_time_s, …), " +
  "state.<state>|operational, cycle.active|elapsed_s|progress, recipe.<parameter>|processing_time_s, config.<field>, t (sim time), self (behaviors / sensor models). " +
  "Functions: min max abs clamp avg sum sqrt exp log log10 round floor ceil pow sin cos tanh sigmoid if_ coalesce isnum. " +
  "Operators: + - * / // % ** and or not, comparisons and 'a if cond else b'.";

const originBadge = (o) => `<span class="origin ${esc(o)}" title="${esc(o)}">${esc(o)}</span>`;
const num = (v, d = 3) => (typeof v === "number" ? +v.toFixed(d) : showValue(v));
const pretty = (v) => JSON.stringify(v, null, 2);
function openSection(key, html, summary, collapsed = true) {
  return `<details class="section" data-sec="${esc(key)}" ${SECTION_OPEN[key] ?? !collapsed ? "open" : ""}><summary>${summary}</summary>${html}</details>`;
}
function bindSections(root) {
  root.querySelectorAll("details[data-sec]").forEach((d) => d.addEventListener("toggle", () => (SECTION_OPEN[d.dataset.sec] = d.open)));
}

// ------------------------------------------------------------------ generic JSON dialog
function openJsonDialog({ title, subtitle, value, rows = 18, submitLabel = "Save", onSubmit, extra }) {
  const ta = h("textarea", { rows, class: "code" });
  ta.value = typeof value === "string" ? value : pretty(value ?? {});
  const err = h("div", { class: "form-error" });
  const submit = h("button", { type: "button", class: "primary" }, submitLabel);
  submit.onclick = async () => {
    err.textContent = "";
    let v;
    try { v = JSON.parse(ta.value); } catch (e) { err.textContent = "Invalid JSON: " + e.message; return; }
    submit.disabled = true;
    try { await onSubmit(v); closeModal(); } catch (e) { err.textContent = e.message; } finally { submit.disabled = false; }
  };
  const box = h("div", { class: "dialog wide" }, h("h3", {}, title), subtitle ? h("p", { class: "hint" }, subtitle) : null,
    ta, extra || null, err, h("div", { class: "row end" }, h("button", { type: "button", onclick: closeModal }, "Cancel"), submit));
  $("#modal-content").replaceChildren(box);
  $("#modal").classList.remove("hidden");
  ta.focus();
}

// expression tester shared by dialogs and the inspector
function expressionTester(scope) {
  const input = h("input", { placeholder: "expression, e.g. sensor.temp * 1.8 + 32", class: "grow" });
  const out = h("div", { class: "help" });
  const run = async () => {
    try {
      const r = await api("POST", "/api/expressions/validate", { expression: input.value, ...scope() });
      out.innerHTML = r.valid
        ? `<span class="ok">valid</span> · variables: ${esc((r.variables || []).join(", ") || "none")}${"value" in r && r.value !== undefined
          ? ` · current value: <b>${esc(showValue(r.value))}</b>${r.status && r.status !== "ok" ? ` (${esc(r.status)})` : ""}` : ""}`
        : `<span class="bad">${esc(r.error)}</span>`;
    } catch (e) { out.innerHTML = `<span class="bad">${esc(e.message)}</span>`; }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") run(); });
  return h("div", { class: "expr-tester" }, h("div", { class: "row" }, input, h("button", { type: "button", onclick: run }, "Check")),
    out, h("div", { class: "help" }, EXPR_HELP));
}

// ------------------------------------------------------------------ inspector: industrial panel
function itemSummary(section, it) {
  switch (section) {
    case "sensors": {
      const m = it.model || {};
      return `${esc(it.unit || "")} · ${esc(it.source)}${m.type && m.type !== "none" ? ` · ${esc(m.type)}` : ""}` +
        `${it.external_key ? ` · key <code>${esc(it.external_key)}</code>` : ""} · every ${num(it.sample_interval_s)} s${it.enabled === false ? " · disabled" : ""}`;
    }
    case "composites": return `<code>${esc(it.expression)}</code>`;
    case "conditions": return `<span class="sev ${esc(it.severity)}">${esc(it.severity)}</span> on <code>${esc(it.activation)}</code>` +
      `${it.deactivation ? ` off <code>${esc(it.deactivation)}</code>` : ""}${it.action && it.action !== "none" ? ` · action <b>${esc(it.action)}</b>` : ""}` +
      `${(it.effects || []).length ? ` · ${it.effects.map((e) => `${esc(e.target)} ${esc(e.op)} ${esc(showValue(e.value))}`).join(", ")}` : ""}` +
      `${it.state?.active ? ' · <b class="bad">ACTIVE</b>' : ""}`;
    case "behaviors": return `${esc(it.output)} = <code>${esc(it.expression)}</code>${it.when ? ` when <code>${esc(it.when)}</code>` : ""}`;
    default: return "";
  }
}

function measurementsHtml(meas) {
  const latest = Object.values(meas.latest || {});
  return latest.length
    ? `<table class="hist fixed"><colgroup><col style="width:34%"><col style="width:26%"><col style="width:20%"><col></colgroup>
        <tr><th>measurement</th><th>value</th><th>quality</th><th>t</th></tr>
        ${latest.map((o) => `<tr title="source: ${esc(o.source)}"><td class="trunc">${esc(o.measurement_id)}${o.kind === "composite" ? ' <span class="muted">(comp.)</span>' : ""}</td>
          <td class="trunc"><b>${esc(num(o.value))}</b> <span class="muted">${esc(o.unit || "")}</span></td>
          <td class="${o.quality === "good" ? "" : "bad"}">${esc(o.quality)}</td><td>${fmt(o.sim_time)}</td></tr>`).join("")}</table>`
    : '<p class="hint">no measurements yet</p>';
}
function classificationHtml(d) {
  const conds = d.active_conditions || [];
  return `Classification <b class="cls ${esc(d.classification)}">${esc(d.classification || "normal")}</b>
      ${conds.map((c) => `<span class="chip sev ${esc(c.severity)}">${esc(c.id)}</span>`).join(" ") || '<span class="muted">no active conditions</span>'}`;
}
function problemsHtml(d) {
  const problems = [...(d.problems || []), ...(d.evaluation_errors || []).map((e) => (typeof e === "string" ? e : `${e.item || ""}: ${e.error || showValue(e)}`))];
  return problems.map((p) => `<div class="bad trunc" title="${esc(showValue(p))}">⚠ ${esc(showValue(p))}</div>`).join("");
}
function syncSummary(s) {
  const ext = Object.entries(s.categories || {}).filter(([, v]) => v === "external").map(([k]) => k);
  return `<b>${esc(s.mode)}</b>${ext.length ? ` · external: ${esc(ext.join(", "))}` : ""} · ${esc(s.reconciliation)} · late ${esc(s.late_policy)}`;
}
// structural signature: when it changes (type update, definitions edited elsewhere) the panel is re-mounted
const industrialSig = (d) => JSON.stringify([d.type, d.sync, (d.parameters || []).map((p) => [p.name, p.overridden]),
  PROFILE_SECTIONS.map((s) => (d[s] || []).map((x) => [x[SECTION_ID[s]], x.origin]))]);

function syncDialog(a, s, onDone) {
  const sel = (name, opts, v) => `<select data-sync="${name}">${opts.map((o) => `<option ${o === v ? "selected" : ""}>${o}</option>`).join("")}</select>`;
  const box = h("div", { class: "dialog" });
  box.innerHTML = `<h3>Synchronisation · ${esc(a.name)}</h3><div class="kv">
      <div>Mode</div><div>${sel("mode", ["simulation", "external", "hybrid"], s.mode)}</div>
      <div>External id</div><div><input data-sync="external_id" value="${esc(s.external_id || "")}" placeholder="${esc(a.id)}"></div>
      ${Object.entries(s.categories).map(([k, v]) => `<div>${esc(k)}</div><div>${sel(`cat:${k}`, ["simulation", "external"], v)}</div>`).join("")}
      <div>Reconciliation</div><div>${sel("reconciliation", ["lenient", "strict"], s.reconciliation)}</div>
      <div>Late messages</div><div>${sel("late_policy", ["store", "apply", "discard"], s.late_policy)}</div>
      <div>Time base</div><div>${sel("time_mode", ["arrival", "source"], s.time_mode)}</div>
      <div>Max lateness</div><div><input data-sync="max_lateness_s" type="number" min="0" step="any" value="${s.max_lateness_s}" class="num"> s</div>
    </div><p class="help">Hybrid mode: categories set to <i>external</i> are driven by ingested messages (REST <code>POST /api/ingestion/events</code> or MQTT),
      the others keep being simulated. Mode presets the categories; per-category choices refine it.</p><div class="form-error"></div>`;
  const modeSel = box.querySelector('[data-sync="mode"]');
  const catSels = [...box.querySelectorAll('[data-sync^="cat:"]')];
  const syncCats = () => catSels.forEach((c) => { if (modeSel.value !== "hybrid") c.value = modeSel.value; c.disabled = modeSel.value !== "hybrid"; });
  modeSel.addEventListener("change", syncCats);
  syncCats();
  const submit = h("button", { type: "button", class: "primary" }, "Apply synchronisation");
  submit.onclick = async () => {
    const patch = { categories: {} };
    box.querySelectorAll("[data-sync]").forEach((i) => {
      const k = i.dataset.sync;
      if (k.startsWith("cat:")) patch.categories[k.slice(4)] = i.value;
      else if (k === "max_lateness_s") patch[k] = Number(i.value);
      else if (k === "external_id") patch[k] = i.value.trim() || null;
      else patch[k] = i.value;
    });
    try { await api("PUT", `/api/assets/${enc(a.id)}/sync`, patch); closeModal(); toast("Synchronisation updated", true); onDone(); }
    catch (e) { box.querySelector(".form-error").textContent = e.message; }
  };
  box.append(h("div", { class: "row end" }, h("button", { type: "button", onclick: closeModal }, "Cancel"), submit));
  $("#modal-content").replaceChildren(box);
  $("#modal").classList.remove("hidden");
}

registerInspectorSection({
  id: "industrial", order: 30, title: "Industrial profile", collapsible: true, bodyClass: "industrial",
  summary: (a, shared) => {
    const d = shared.industrial?.[a.id];
    if (!d) return "";
    return `${d.type ? `<span class="chip" title="${esc(d.type.id)}">${esc(d.type.name || d.type.id)} v${d.type.bound_version}</span>` : '<span class="muted">unbound</span>'}
      <b class="cls ${esc(d.classification)}">${esc(d.classification || "normal")}</b>`;
  },
  async mount(a, body, shared, sec) {
    const d = await renderIndustrialPanel(a, body);
    (shared.industrial ||= {})[a.id] = d;
    sec.sig = industrialSig(d);
    sec.setSummary(a);
  },
  async refresh(a, body, shared, prev, sec) {
    const id = enc(a.id);
    const [d, meas] = await Promise.all([api("GET", `/api/assets/${id}/industrial`),
      api("GET", `/api/assets/${id}/measurements?limit=1`).catch(() => ({ latest: {} }))]);
    if (insView?.id !== a.id) return;
    (shared.industrial ||= {})[a.id] = d;
    sec.setSummary(a);
    if (industrialSig(d) !== sec.sig && !inspectorDirty && !body.contains(document.activeElement)) return this.mount(a, body, shared, sec);
    setHtml(body.querySelector(".ind-cls"), classificationHtml(d));
    setHtml(body.querySelector(".ind-problems"), problemsHtml(d));
    setHtml(body.querySelector(".ind-meas-body"), measurementsHtml(meas));
    const n = Object.keys(meas.latest || {}).length;
    setHtml(body.querySelector('[data-sec="ind-meas"] > summary'), `Live measurements (${n})`);
    setHtml(body.querySelector(".ind-sync-sum"), syncSummary(d.sync));
    const feat = body.querySelector(".ind-features");
    if (feat && feat.closest("details")?.open) setHtml(feat, esc(pretty(d.last_features || {})));
  },
});

async function renderIndustrialPanel(a, el) {
  const id = enc(a.id);
  const [d, types, meas] = await Promise.all([
    api("GET", `/api/assets/${id}/industrial`), api("GET", "/api/asset-types").catch(() => []),
    api("GET", `/api/assets/${id}/measurements?limit=1`).catch(() => ({ latest: {} }))]);
  const bound = d.type;
  const typeHtml = bound
    ? `<div class="row">Type <b>${esc(bound.name || bound.id)}</b> <code>${esc(bound.id)}</code> v${bound.bound_version}
        ${bound.outdated ? `<span class="badge blocked">outdated → v${bound.current_version}</span>` : '<span class="badge running">up to date</span>'}</div>
       <div class="row">${bound.outdated ? '<button data-ind="sync-preview">Preview update</button><button data-ind="sync" class="primary">Update to latest</button>' : ""}
        <button data-ind="unbind" title="Keep the effective definitions as local items">Detach from type</button></div>`
    : `<div class="row"><select id="ind-bind-type">${types.filter((t) => t.kind === a.kind).map((t) => `<option value="${esc(t.id)}">${esc(t.name)} (${esc(t.id)}) v${t.version}</option>`).join("")}</select>
        <button data-ind="bind">Bind to type</button><button data-ind="save-type" title="Create an asset type from this asset">Save as type…</button></div>`;
  const latest = Object.values(meas.latest || {});
  const params = d.parameters || [];
  const paramHtml = params.length
    ? `<table class="hist"><tr><th>parameter</th><th>value</th><th></th></tr>${params.map((p) => `<tr><td>${esc(p.label || p.name)}
        ${p.unit ? `<span class="muted">[${esc(p.unit)}]</span>` : ""}</td><td>${p.allowed
          ? `<select data-param="${esc(p.name)}">${p.allowed.map((x) => `<option ${x === p.value ? "selected" : ""}>${esc(x)}</option>`).join("")}</select>`
          : p.type === "boolean" ? `<input type="checkbox" data-param="${esc(p.name)}" ${p.value ? "checked" : ""}>`
          : `<input data-param="${esc(p.name)}" data-type="${esc(p.type)}" value="${esc(showValue(p.value))}" ${p.overridable === false ? "readonly" : ""} class="num">`}</td>
        <td>${originBadge(p.overridden ? "override" : p.origin)}${p.min !== null || p.max !== null ? ` <span class="muted">${num(p.min) ?? ""}…${num(p.max) ?? ""}</span>` : ""}</td></tr>`).join("")}</table>
       <div class="row"><button data-ind="params" class="primary">Apply parameters</button></div>`
    : '<p class="hint">no parameters</p>';
  const sectionHtml = (section) => {
    const items = d[section] || [];
    const edit = `<div class="row"><button class="small" data-local="${esc(section)}" title="Add or change the ${esc(section)} defined on this asset only">Edit ${esc(section)}…</button></div>`;
    if (!items.length) return `<p class="hint">none</p>${edit}`;
    return `<table class="hist">${items.map((it) => {
      const key = it[SECTION_ID[section]];
      const canOverride = bound && OVERRIDABLE.includes(section) && it.origin !== "local";
      return `<tr><td><b>${esc(key)}</b> ${originBadge(it.origin)}</td><td>${itemSummary(section, it)}</td><td class="nowrap">
        ${canOverride ? `<button class="small" data-override="${esc(section)}" data-key="${esc(key)}">Override</button>` : ""}
        ${it.origin === "override" ? `<button class="small" data-reset="${esc(section)}" data-key="${esc(key)}">Reset</button>` : ""}</td></tr>`;
    }).join("")}</table>${edit}`;
  };
  const syncHtml = `<div class="adv-row"><span class="adv-sum ind-sync-sum">${syncSummary(d.sync)}</span>
    <button class="small" data-ind="sync-edit">Edit…</button></div>`;
  el.innerHTML = `${typeHtml}
    <div class="row ind-cls">${classificationHtml(d)}</div>
    <div class="problems ind-problems">${problemsHtml(d)}</div>
    ${openSection("ind-meas", `<div class="ind-meas-body">${measurementsHtml(meas)}</div>`, `Live measurements (${latest.length})`, false)}
    ${openSection("ind-params", paramHtml, `Parameters (${params.length})`, !params.length)}
    ${["sensors", "composites", "conditions", "behaviors"].map((sec) =>
      openSection(`ind-${sec}`, sectionHtml(sec), `${sec[0].toUpperCase()}${sec.slice(1)} (${(d[sec] || []).length})`)).join("")}
    ${openSection("ind-local", `<p class="help">Instance-specific items (in addition to the type). Keys must not clash with template items.</p>
      <div class="row"><button data-ind="local">Edit local definitions…</button><button data-ind="local-json" class="small" title="Advanced">{ } JSON…</button></div><div id="ind-expr"></div>`, "Local definitions & expression tester")}
    <div class="sub">Synchronisation</div>${syncHtml}
    ${openSection("ind-features", `<pre class="ind-features">${esc(pretty(d.last_features || {}))}</pre>`, "Last evaluated features")}`;
  bindSections(el);
  el.querySelector("#ind-expr").append(expressionTester(() => ({ asset_id: a.id })));
  el.oninput = (ev) => { if (ev.target.closest("[data-param]")) inspectorDirty = true; };
  const reload = () => { inspectorDirty = false; renderInspector(true); };
  const call = (fn, msg) => act(async () => { const r = await fn(); reload(); return r; }, msg);
  el.onclick = (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.dataset.local) return localDefsDialog(a, d, [b.dataset.local], reload);
    if (b.dataset.override) {
      const sec = b.dataset.override, key = b.dataset.key;
      return openJsonDialog({ title: `Override ${sec.slice(0, -1)} '${key}'`, value: d.overrides?.[sec]?.[key] || {},
        subtitle: "Only the fields given here replace the template values (nested objects are merged). The item id cannot change.",
        onSubmit: async (v) => { await api("PUT", `/api/assets/${id}/overrides/${sec}/${enc(key)}`, v); toast("Override saved", true); reload(); } });
    }
    if (b.dataset.reset) return call(() => api("DELETE", `/api/assets/${id}/overrides/${b.dataset.reset}/${enc(b.dataset.key)}`), "Reset to template");
    switch (b.dataset.ind) {
      case "bind": return call(() => api("POST", `/api/assets/${id}/bind`, { type_id: el.querySelector("#ind-bind-type").value, apply_config: true }), "Bound to type");
      case "unbind": return confirm("Detach from the asset type? Effective definitions become local items.") && call(() => api("POST", `/api/assets/${id}/unbind`), "Detached");
      case "sync": return call(() => api("POST", `/api/assets/${id}/sync-type`), "Updated to the latest type version");
      case "sync-preview": return api("POST", `/api/assets/${id}/sync-type?dry_run=true`).then((r) =>
        openJsonDialog({ title: "Type update preview", value: r, submitLabel: "Apply update", onSubmit: async () => {
          await api("POST", `/api/assets/${id}/sync-type`); toast("Updated", true); reload(); } })).catch((e) => toast(e.message));
      case "save-type": return saveAsTypeDialog(a, d);
      case "params": {
        const vals = {};
        el.querySelectorAll("[data-param]").forEach((i) => {
          if (i.readOnly) return;
          vals[i.dataset.param] = i.type === "checkbox" ? i.checked : i.tagName === "SELECT" ? i.value
            : ["number", "integer"].includes(i.dataset.type) ? Number(i.value) : i.dataset.type === "json" ? smartParse(i.value) : i.value;
        });
        return call(() => api("PUT", `/api/assets/${id}/parameters`, vals), "Parameters applied");
      }
      case "local": return localDefsDialog(a, d, PROFILE_SECTIONS, reload);
      case "local-json": return openJsonDialog({ title: `Local definitions of ${a.id}`, value: d.local,
        subtitle: "Sections: parameters, sensors, composites, conditions, behaviors.", extra: h("div", { class: "help" }, EXPR_HELP),
        onSubmit: async (v) => { await api("PUT", `/api/assets/${id}/local`, v); toast("Local definitions saved", true); reload(); } });
      case "sync-edit": return syncDialog(a, d.sync, reload);
    }
  };
  return d;
}

// Form editor for the definitions local to one asset (the same widgets as the asset type form).
async function localDefsDialog(a, d, sections, reload) {
  const ctx = await loadCtx();
  const draft = typeFields(true).filter((s) => s.section)
    .map((s) => s.fields[0]).filter((f) => sections.includes(f.key));
  const intros = typeFields(true).filter((s) => s.section && sections.includes(s.fields[0].key)).map((s) => s.intro);
  const kind = a.kind;
  openFormDialog({ title: `${a.name} · ${sections.length === 1 ? sections[0] : "local definitions"}`,
    subtitle: `${intros.join(" ")} These definitions belong to this asset only (in addition to its asset type).`,
    fields: draft, value: d.local || {}, ctx, submitLabel: "Save",
    onSubmit: async (v) => {
      const body = typeFromForm({ ...v, name: a.name, kind, id: a.id }, { profile: d.local || {} }).profile;
      const next = { ...(d.local || {}) };
      for (const s of sections) next[s] = body[s];
      await api("PUT", `/api/assets/${enc(a.id)}/local`, next);
      toast("Local definitions saved", true); reload();
    } });
}

function saveAsTypeDialog(a, d) {
  const cfg = { ...a.config };
  delete cfg.initial_state;
  const profile = Object.fromEntries(PROFILE_SECTIONS.map((s) => [s, (d.local?.[s] || [])]));
  openJsonDialog({ title: `Create asset type from ${a.id}`, submitLabel: "Create type & bind",
    value: { id: slug(a.name), name: a.name, kind: a.kind, description: "", config: cfg, profile },
    onSubmit: async (v) => {
      const t = await api("POST", "/api/asset-types", v);
      await api("POST", `/api/assets/${enc(a.id)}/bind`, { type_id: t.id, apply_config: false });
      toast(`Asset type '${t.id}' created`, true); inspectorDirty = false; renderInspector(true); renderAssetTypes();
    } });
}

// ------------------------------------------------------------------ asset types tab
let typesCache = [];
async function renderAssetTypes() {
  const el = $("#types-catalog");
  if (!el) return;
  try { typesCache = await api("GET", "/api/asset-types"); } catch (e) { el.innerHTML = `<p class="hint">${esc(e.message)}</p>`; return; }
  el.innerHTML = typesCache.map((t) => {
    const p = t.profile || {};
    const counts = PROFILE_SECTIONS.map((s) => `${(p[s] || []).length} ${s}`).join(" · ");
    return `<div class="card"><div class="card-head"><b>${esc(t.name)}</b> <span class="muted">${esc(t.id)} · ${esc(t.kind)} · v${t.version}</span>
      <span class="card-actions"><button class="small" data-tact="edit" data-id="${esc(t.id)}">Edit</button>
      <button class="small" data-tact="dup" data-id="${esc(t.id)}">Duplicate</button>
      ${t.kind !== "conveyor" ? `<button class="small primary" data-tact="deploy" data-id="${esc(t.id)}">Deploy</button>` : ""}
      <button class="small del" data-tact="del" data-id="${esc(t.id)}">Delete</button></span></div>
      ${t.description ? `<div>${esc(t.description)}</div>` : ""}
      <div class="muted">${counts}</div>
      <div>Instances: ${t.instances.length ? t.instances.map((i) => `<span class="link chip" data-asset="${esc(i)}">${esc(i)}${t.outdated_instances.includes(i) ? " ⟳" : ""}</span>`).join(" ") : '<span class="muted">none</span>'}
      ${t.outdated_instances.length ? `<button class="small" data-tact="sync" data-id="${esc(t.id)}">Update ${t.outdated_instances.length} outdated…</button>` : ""}</div></div>`;
  }).join("") || '<p class="hint">No asset types yet. Create one, or select an asset and use “Save as type…” in its inspector.</p>';
}
// sensor definitions edited as rows (advanced fields such as filters, gain or noise are preserved and editable as JSON)
const SENSOR_MODEL_ARG = { none: ["", "externally fed"], constant: ["value", "value"], expression: ["expression", "expression"],
  first_order: ["target", "target expression, e.g. param.setpoint"], random_walk: ["initial", "initial value"] };
WIDGETS.sensorDefs = (f, v, ctx) => rowsWidget(v || [], (s = { measurement: "", sample_interval_s: 5, model: { type: "none" } }) => {
  const meas = defSelect(ctx, "sensor", s.measurement, { placeholder: "— measurement —" });
  const every = h("input", { type: "number", min: 0.001, step: "any", value: s.sample_interval_s ?? 5, class: "num", title: "sample interval (s)" });
  const key = h("input", { value: s.external_key && s.external_key !== s.measurement ? s.external_key : "", placeholder: "ext. key", class: "num", title: "external key (tag)" });
  const model = h("select", { class: "op", title: "simulation model" }, Object.keys(SENSOR_MODEL_ARG).map((x) => h("option", { value: x }, x)));
  model.value = s.model?.type || "none";
  const arg = h("input", { class: "val" });
  const m = s.model || {};
  arg.value = showValue(m.target ?? m.expression ?? m.value ?? m.initial ?? "");
  const sync = () => { arg.placeholder = SENSOR_MODEL_ARG[model.value][1]; arg.style.visibility = model.value === "none" ? "hidden" : "visible"; };
  model.addEventListener("change", sync); sync();
  return { cells: [meas, infoSpan(ctx, "sensor", meas), h("span", { class: "x" }, "every", every, "s"), key, model, arg], get: () => {
    const out = { ...s, measurement: meas.value, sample_interval_s: Number(every.value || 1) };
    for (const k of ["id", "name", "label", "unit", "type", "data_type", "quantity", "description"]) delete out[k];
    if (key.value.trim()) out.external_key = key.value.trim(); else delete out.external_key;
    const mt = model.value, prevM = s.model?.type === mt ? s.model : {};
    if (mt === "none") out.model = { type: "none" };
    else if (mt === "constant") out.model = { type: mt, value: Number(arg.value || 0) };
    else if (mt === "expression") out.model = { type: mt, expression: arg.value.trim() };
    else if (mt === "first_order") out.model = { time_constant_s: 30, initial: 0, ...prevM, type: mt, target: arg.value.trim() };
    else out.model = { step_std: 1, ...prevM, type: mt, initial: Number(arg.value || 0) };
    return out;
  } };
}, { addLabel: "+ Add sensor", empty: NO_DEFS("sensor") });
STACKED_TYPES.add("sensorDefs");

const TYPE_KINDS_UI = ["producer", "transformer", "conveyor", "splitter", "sink"];
const KIND_LABELS = { producer: "Producer", transformer: "Transformer", conveyor: "Conveyor", splitter: "Splitter", sink: "Sink" };

// every configuration setting known to the asset forms: key → {label, kinds, field}
function knownSettings() {
  const out = {};
  for (const [kind, schema] of Object.entries(ASSET_SCHEMAS)) {
    for (const f of flatFields(schema)) {
      if (!f.key || ["object", "mappings", "attrValues", "conditions", "typeSet"].includes(f.type)) continue;
      (out[f.key] ||= { label: f.label || f.key, kinds: [], field: f, suffix: f.suffix }).kinds.push(kind);
    }
  }
  return out;
}
// default configuration of an asset type: settings are chosen from the ones the asset class understands
WIDGETS.configSettings = (f, v, ctx) => {
  const known = knownSettings();
  return rowsWidget(Object.entries(v || {}), ([k, val] = ["", ""]) => {
    const key = h("select", { class: "k def" }, h("option", { value: "" }, "— choose a setting —"),
      Object.entries(known).map(([id, s]) => h("option", { value: id, title: s.kinds.map((x) => KIND_LABELS[x]).join(", ") },
        `${s.label} (${id}) · ${s.kinds.map((x) => KIND_LABELS[x]).join(", ")}`)));
    if (k && !known[k]) key.append(h("option", { value: k }, `${k} (custom)`));
    key.value = k || "";
    const cell = h("span", { class: "ref-box" });
    let cur = val;
    const build = () => {
      const s = known[key.value]?.field;
      let el;
      if (s?.type === "select" && Array.isArray(s.options)) {
        const opts = s.options.map((o) => (Array.isArray(o) ? o : [o, o]));
        el = h("select", { class: "k" }, opts.map(([ov, l]) => h("option", { value: String(ov) }, l)));
        el.value = String(cur);
      } else el = h("input", { class: "v", value: showValue(cur), placeholder: s?.suffix ? `value (${s.suffix})` : "value", type: ["number", "slider", "percent"].includes(s?.type) ? "number" : "text", step: "any" });
      el.addEventListener("input", () => (cur = el.value));
      cell.replaceChildren(el);
      return el;
    };
    let valEl = build();
    key.addEventListener("change", () => { cur = ""; valEl = build(); });
    const hint = (id) => known[id]?.field.help || "";
    key.title = hint(key.value);
    return { cells: [key, cell], get: () => [key.value, smartParse(String(cell.firstChild.value))] };
  }, { addLabel: f.addLabel || "+ Add setting", empty: "no default settings – instances start from the built-in defaults",
    collect: (rows) => Object.fromEntries(rows.filter(([k]) => k)) });
};
STACKED_TYPES.add("configSettings");

function typeFields(editing) {
  return [
    { key: "name", label: "Name", type: "text", required: true, placeholder: "e.g. Electric arc furnace",
      help: "Human-readable name of this reusable machine model.", example: "Electric arc furnace, Rolling mill 2",
      validate: (v) => (v ? "" : "Name is required.") },
    { key: "id", label: "ID", type: "text", readonly: editing, placeholder: "auto from name",
      help: editing ? "IDs are immutable." : "Short unique identifier. Filled in automatically from the name; letters, digits, - and _ only.",
      example: editing ? null : "electric-arc-furnace",
      validate: (v, all) => { const id = v || slug(all.name || ""); return id && IDENT_RE.test(id.replace(/-/g, "_")) ? "" : "Use letters, digits, - and _ only (must start with a letter)."; } },
    editing ? { key: "kind", label: "Asset class", type: "text", readonly: true }
      : { key: "kind", label: "Asset class", type: "select", options: TYPE_KINDS_UI.map((k) => [k, `${KIND_LABELS[k]} – ${KIND_HELP[k]}`]),
        help: "What kind of machine this template describes. Behaviours and condition effects are available for producers and transformers." },
    { key: "description", label: "Description", type: "text", multiline: true, placeholder: "What does this machine do?",
      example: "Melts scrap steel; temperature drives speed and quality." },
    { section: "1. Template configuration", collapsed: true,
      intro: "Starting values for every machine deployed from this type. Optional – each instance can still override them.", fields: [
      { key: "config", label: "Default settings", type: "configSettings", addLabel: "+ Add setting",
        example: "Speed = 80 (transformer), Defect rate = 0.02 (producer)" }] },
    { section: "2. Machine parameters", collapsed: true,
      intro: "Operating settings the machine exposes (for example a temperature set-point). They come from the Data tab; here you may only narrow their default and range.", fields: [
      { key: "parameters", label: "Parameters", type: "paramUsages", example: "setpoint, default 900, range 600–1200",
        help: "Usable in formulas as param.<id>." }] },
    { section: "3. Sensors", collapsed: true,
      intro: "Signals the machine measures. 'none' means the value is fed from outside; other models simulate the signal.", fields: [
      { key: "sensors", label: "Sensors", type: "sensorDefs", example: "temperature, simulated, usable as sensor.temperature",
        help: "Usable in formulas as sensor.<id>." }] },
    { section: "4. Composite measurements", collapsed: true,
      intro: "Values calculated from other measurements, for instance a load percentage.", fields: [
      { key: "composites", label: "Composites", type: "compositeDefs",
        help: "Usable in formulas as composite.<id>.", example: "clamp(sensor.temp / param.setpoint, 0, 1)" }] },
    { section: "5. Working conditions", collapsed: true,
      intro: "Rules that classify the machine as normal, warning or critical and can slow, stop or block production.", fields: [
      { key: "conditions", label: "Conditions", type: "conditionDefs",
        help: "Changes apply from the next cycle; running cycles are never altered.",
        example: "'overheating', critical, active when sensor.temp > 950, clears when sensor.temp < 900; effect: speed_pct × 0.5" }] },
    { section: "6. Behaviour", collapsed: true,
      intro: "Formulas that compute a production feature (speed, quality, defect probability…) from measurements and conditions. Evaluated at the start of each cycle.", fields: [
      { key: "behaviors", label: "Behaviour models", type: "behaviorDefs",
        example: "defect_probability = 0.02 + 0.1 * condition.overheating" }] },
  ];
}
const KIND_HELP = { producer: "creates products", transformer: "turns inputs into outputs (recipe)", conveyor: "moves products between machines",
  splitter: "routes products to two outputs", sink: "collects finished products" };
function typeToForm(t) {
  const p = t.profile || {};
  return { id: t.id, name: t.name, kind: t.kind, description: t.description || "", config: t.config || {},
    parameters: p.parameters || [], sensors: p.sensors || [], composites: p.composites || [], conditions: p.conditions || [],
    behaviors: p.behaviors || [] };
}
function typeFromForm(v, base) {
  const params = (v.parameters || []).filter((p) => p.parameter);
  const keep = (list, key) => (list || []).filter((x) => x[key]);
  return { id: v.id || slug(v.name || ""), name: v.name, kind: v.kind, description: v.description, config: v.config || {},
    profile: { ...(base?.profile || {}), parameters: params, sensors: keep(v.sensors, "measurement"),
      composites: keep(v.composites, "measurement"), conditions: (v.conditions || []).filter((x) => x.id || x.activation),
      behaviors: (v.behaviors || []).filter((x) => x.id || x.expression) } };
}async function saveType(existing, body) {
  if (existing) { const { id, kind, ...rest } = body; await api("PUT", `/api/asset-types/${enc(existing.id)}`, rest); }
  else await api("POST", "/api/asset-types", body);
  toast(existing ? "Asset type saved (new version)" : "Asset type created", true);
  renderAssetTypes();
}
// Form-based create / edit; "Edit as JSON…" remains available for advanced fields.
async function typeFormDialog(existing) {
  const ctx = await loadCtx();
  const base = existing || { kind: "transformer", config: {}, profile: {} };
  const form = openFormDialog({
    title: existing ? `Edit asset type ${existing.id} (v${existing.version})` : "New asset type",
    subtitle: existing ? "Saving creates a new version; instances keep their bound version (and instance overrides) until updated, and active cycles are never changed."
      : "A reusable template for one asset class. Fill in the sections below; every parameter and measurement is picked from the data catalogue. The configuration is validated before saving.",
    fields: typeFields(!!existing), value: existing ? typeToForm(existing) : { kind: "transformer", config: {}, parameters: [], sensors: [], composites: [], conditions: [], behaviors: [] },
    ctx, submitLabel: existing ? "Save new version" : "Create type",
    onBuilt: (f, box) => {
      if (!existing) {
        const [nameIn, idIn] = box.querySelectorAll(".form > .f input");
        let touched = false;
        idIn.addEventListener("input", () => (touched = idIn.value !== ""));
        nameIn.addEventListener("input", () => { if (!touched) idIn.value = slug(nameIn.value); });
      }
      const row = box.querySelector(".row.end");
      row.prepend(h("button", { type: "button", style: "margin-right:auto", title: "Edit the full definition (composites, conditions, behaviors…) as JSON",
        onclick: () => typeJsonDialog(existing, typeFromForm(f.get(), base)) }, "Edit as JSON…"),
      existing ? "" : h("button", { type: "button", title: "Fill in an example furnace profile",
        onclick: () => typeJsonDialog(null, { ...typeFromForm(f.get(), base), profile: PROFILE_SKELETON }) }, "Example…"));
    },
    onSubmit: async (v) => {
      const body = typeFromForm(v, base);
      if (existing) body.kind = existing.kind;
      const problems = await validateTypeDraft(body, ctx);
      if (problems.length) throw new Error(`Cannot save – please fix:\n• ${problems.join("\n• ")}`);
      await saveType(existing, body);
    },
  });
  return form;
}
function typeDialog(existing) { return typeFormDialog(existing).catch((e) => toast(e.message)); }
function typeJsonDialog(existing, draft) {
  const v = draft || (existing ? { name: existing.name, description: existing.description, config: existing.config, profile: existing.profile }
    : { id: "furnace", name: "Furnace", kind: "transformer", description: "", config: { speed_pct: 80 }, profile: PROFILE_SKELETON });
  if (existing) { delete v.id; delete v.kind; }
  openJsonDialog({ title: existing ? `Edit asset type ${existing.id} (v${existing.version})` : "New asset type", value: v, rows: 26,
    subtitle: existing ? "Saving creates a new version. Instances keep their bound version until updated; overrides are preserved."
      : "kind: producer | transformer | conveyor | splitter | sink. config: template configuration. profile: parameters, sensors, composites, conditions, behaviors.",
    extra: expressionTester(() => (existing ? { type_id: existing.id } : {})),
    onSubmit: async (body) => {
      if (existing) await api("PUT", `/api/asset-types/${enc(existing.id)}`, body);
      else await api("POST", "/api/asset-types", body);
      toast(existing ? "Asset type saved (new version)" : "Asset type created", true); renderAssetTypes();
    } });
}
async function deployDialog(t) {
  const ctx = await loadCtx();
  const n = (state?.assets || []).filter((x) => x.kind === t.kind).length + 1;
  openFormDialog({ title: `Deploy ${t.name}`, subtitle: "Creates a new asset bound to this type. Instance config overrides the template.",
    fields: [{ key: "name", label: "Name", type: "text" }, { key: "id", label: "ID", type: "text", placeholder: "auto" },
      ...(t.kind === "transformer" ? [{ key: "recipe_id", label: "Recipe", type: "select", nullable: true,
        options: (c) => c.recipes.map((r) => [r.id, r.name === r.id ? r.id : `${r.name} (${r.id})`]) }] : []),
      ...(t.kind === "producer" ? [{ key: "product_type_id", label: "Produces", type: "select",
        options: (c) => c.types.map((x) => [x.id, typeLabel(c, x.id)]) }] : [])],
    value: { name: `${t.name} ${n}`, recipe_id: t.config.recipe_id ?? ctx.recipes[0]?.id ?? null, product_type_id: t.config.product_type_id ?? ctx.types[0]?.id },
    ctx, submitLabel: "Deploy",
    onSubmit: async (v) => {
      const config = {};
      if (t.kind === "transformer") config.recipe_id = v.recipe_id;
      if (t.kind === "producer") config.product_type_id = v.product_type_id;
      const pos = { x: 80 + (n % 6) * 40, y: 80 + (n % 5) * 40 };
      const a = await api("POST", `/api/asset-types/${enc(t.id)}/deploy`, { name: v.name, id: v.id || undefined, config, position: pos });
      toast(`Deployed ${a.id}`, true); await refresh(); renderAssetTypes(); select(a.id);
    } });
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-tact], #btn-new-asset-type, [data-asset]");
  if (!b) return;
  if (b.dataset.asset) return select(b.dataset.asset);
  if (b.id === "btn-new-asset-type") return typeDialog(null);
  const t = typesCache.find((x) => x.id === b.dataset.id);
  if (!t) return;
  switch (b.dataset.tact) {
    case "edit": return typeDialog(t);
    case "dup": {
      const nid = prompt("New asset type id", `${t.id}-copy`);
      if (nid) act(async () => { await api("POST", `/api/asset-types/${enc(t.id)}/duplicate`, { id: nid, name: `${t.name} (copy)` }); renderAssetTypes(); }, "Duplicated");
      return;
    }
    case "deploy": return deployDialog(t).catch((e) => toast(e.message));
    case "del": return confirm(`Delete asset type '${t.id}'?`) && act(async () => { await api("DELETE", `/api/asset-types/${enc(t.id)}`); renderAssetTypes(); }, "Deleted");
    case "sync": return api("POST", `/api/asset-types/${enc(t.id)}/sync?dry_run=true`).then((r) => openJsonDialog({
      title: `Update instances of ${t.id} to v${t.version}`, value: r, submitLabel: "Apply to all",
      subtitle: "Preview: config changes, preserved and dropped overrides per instance.",
      onSubmit: async () => { await api("POST", `/api/asset-types/${enc(t.id)}/sync`); toast("Instances updated", true); renderAssetTypes(); } })).catch((e) => toast(e.message));
  }
});

// ------------------------------------------------------------------ external ingestion (integration tab)
const MQTT_FIELDS = [
  { row: "Broker", fields: [{ key: "host", type: "text", placeholder: "host" }, { key: "port", type: "number", int: true, min: 1, max: 65535 }] },
  { key: "client_id", label: "Client id", type: "text" },
  { row: "Credentials", fields: [{ key: "username", type: "text", placeholder: "username" }, { key: "password", type: "text", placeholder: "password" }] },
  { key: "tls", label: "TLS", type: "bool", checkLabel: "use TLS" },
  { key: "qos", label: "QoS", type: "select", options: [[0, "0"], [1, "1"], [2, "2"]] },
  { key: "topics", label: "Topics", type: "object", fields: [
    { key: "telemetry", label: "telemetry", type: "text" }, { key: "events", label: "events", type: "text" },
    { key: "configuration", label: "configuration", type: "text" }] },
];
let mqttForm = null;
async function renderIngestion() {
  const el = $("#ingestion");
  if (!el) return;
  let st;
  try { st = await api("GET", "/api/ingestion/status"); } catch (e) { return; }
  const m = st.mqtt;
  if (!mqttForm) {
    mqttForm = buildForm(MQTT_FIELDS, { ...m.config, password: m.config.password ? "***" : "" }, {});
    $("#mqtt-form").replaceChildren(mqttForm.el);
  }
  $("#mqtt-status").innerHTML = `<span class="badge ${m.status === "connected" ? "running" : m.status === "error" ? "failed" : "idle"}">${esc(m.status)}</span>
    received ${m.received} · rejected ${m.rejected}${m.last_error ? ` · <span class="bad">${esc(m.last_error)}</span>` : ""}
    ${(m.subscriptions || []).length ? `<div class="muted">topics: ${m.subscriptions.map((s) => esc(Array.isArray(s) ? s[0] : s)).join(", ")}</div>` : ""}`;
  const counts = Object.entries(st.counts || {}).map(([k, v]) => `${esc(k)}: <b>${v}</b>`).join(" · ") || "no messages yet";
  $("#ingest-status").innerHTML = `<div>${counts}</div>${Object.keys(st.clock_skew || {}).length ? `<div class="muted">clock skew: ${
    Object.entries(st.clock_skew).map(([a, s]) => `${esc(a)} avg ${num(s.avg, 2)} s`).join(", ")}</div>` : ""}`;
}
async function showIngestMessages(status) {
  try {
    const msgs = await api("GET", `/api/ingestion/messages?limit=50${status ? `&status=${status}` : ""}`);
    $("#ingest-log").innerHTML = msgs.slice().reverse().map((r) => `<div class="ev ${r.status === "accepted" ? "" : "warn"}">
      t=${fmt(r.received_at)} <b>${esc(r.status)}</b> ${esc(r.transport)} ${esc(r.event_type || "")} ${esc(r.asset_id || "")} <span class="muted">${esc(r.event_id || "")}</span>
      ${(r.errors || []).map((e) => `<div class="bad">${esc(e)}</div>`).join("")}${(r.warnings || []).map((e) => `<div class="muted">${esc(e)}</div>`).join("")}</div>`).join("") || '<p class="hint">none</p>';
  } catch (e) { toast(e.message); }
}
function sampleEnvelope() {
  const target = (state?.assets || []).find((a) => a.id === selectedId) || (state?.assets || []).find((a) => a.kind === "transformer");
  return { schema_version: "1.0", event_id: `evt-${Date.now()}`, asset_id: target?.id || "asset-id", event_type: "telemetry",
    timestamp: new Date().toISOString(), measurements: { temp: { value: 850.5, unit: "degC" } } };
}
function bindIngestion() {
  if (!$("#ingestion")) return;
  $("#mqtt-save").onclick = () => act(async () => { await api("PUT", "/api/ingestion/mqtt", mqttForm.get()); mqttForm = null; renderIngestion(); }, "MQTT settings saved");
  $("#mqtt-start").onclick = () => act(async () => {
    await api("PUT", "/api/ingestion/mqtt", mqttForm.get());
    const r = await api("POST", "/api/ingestion/mqtt/start"); mqttForm = null; renderIngestion();
    if (r.status === "error") throw new Error(r.last_error || "connection failed");
  }, "Connecting…");
  $("#mqtt-stop").onclick = () => act(async () => { await api("POST", "/api/ingestion/mqtt/stop"); renderIngestion(); }, "Disconnected");
  $("#ingest-sample").onclick = () => ($("#ingest-body").value = pretty(sampleEnvelope()));
  $("#ingest-send").onclick = async () => {
    let body;
    try { body = JSON.parse($("#ingest-body").value); } catch (e) { return toast("Invalid JSON: " + e.message); }
    try {
      const r = await api("POST", "/api/ingestion/events", body);
      $("#ingest-result").textContent = pretty(r);
      const one = r.results ? r.results.every((x) => x.status === "accepted") : r.status === "accepted";
      toast(one ? "Accepted" : "Not (fully) accepted – see result", one);
      renderIngestion();
    } catch (e) { toast(e.message); }
  };
  $("#ingest-msgs").onclick = () => showIngestMessages("");
  $("#ingest-rejected").onclick = () => showIngestMessages("rejected");
}

// ------------------------------------------------------------------ datasets tab
const DS_DEFAULT = ["sensor", "cycle", "machine", "product", "product_history", "product_attribute"];
const DS_OPTIONS = () => (dsCache?.datasets || DS_DEFAULT).map((d) => [d, `${d} (${dsCache?.scopes?.[d] || (d.startsWith("product") ? "product" : "machine")})`]);
const DS_FIELDS = (ctx, assets) => [
  { key: "name", label: "Name", type: "text" },
  { key: "experiment", label: "Experiment", type: "text", placeholder: "optional label" },
  { key: "description", label: "Description", type: "text", multiline: true },
  { key: "datasets", label: "Datasets", type: "multi", options: DS_OPTIONS(),
    help: "Product datasets (product, product_history, product_attribute) carry no machine measurements; machine datasets (sensor, cycle, machine) carry no product attributes. Join them on product_id, asset_id, cycle_id and production_order_id." },
  { key: "assets", label: "Assets", type: "multi", options: assets, help: "none selected = all assets" },
  { key: "measurements", label: "Measurements", type: "defMulti", which: ["sensor", "composite"], help: "Data catalogue measurements · none selected = all" },
  { key: "include_composites", label: "Composites", type: "bool", checkLabel: "include composite values" },
  { key: "product_types", label: "Product types", type: "multi", options: ctx.types.map((t) => [t.id, t.name]), help: "none selected = all" },
  { key: "attributes", label: "Attributes", type: "defMulti", which: ["attribute"], help: "Data catalogue product attributes · none selected = all" },
  { key: "include_inherited_history", label: "Product history", type: "bool", checkLabel: "include inherited (input product) history entries" },
  { key: "aggregations", label: "Cycle aggregations", type: "multi", options: ["avg", "min", "max", "initial", "final", "count"] },
  { row: "Sensor sampling", fields: [{ key: "sampling_mode", type: "select", options: [["event", "every observation"], ["periodic", "periodic snapshot"], ["both", "both"]] },
    { key: "sampling_interval", type: "number", min: 0.001, step: "any", suffix: "s" }] },
  { row: "Start", fields: [{ key: "start_type", type: "select", options: [["manual", "manually / now"], ["at_time", "at sim time"]] },
    { key: "start_at", type: "number", min: 0, step: "any", suffix: "s" }] },
  { row: "End", fields: [{ key: "end_type", type: "select", options: [["manual", "manually"], ["at_time", "at sim time"], ["duration", "after duration (s)"],
    ["cycle_count", "after N cycles"], ["product_count", "after N products"]] }, { key: "end_value", type: "number", min: 0, step: "any" }] },
  { row: "Missing values", fields: [{ key: "missing_policy", type: "select", options: [["empty", "empty cell"], ["null", "NULL marker"], ["drop_row", "drop row"], ["fill", "fill value"]] },
    { key: "fill_value", type: "text", placeholder: "fill value" }] },
  { key: "format", label: "Export format", type: "select", options: [["csv", "CSV"], ["jsonl", "JSON lines"]] },
  { key: "autostart", label: "Start", type: "bool", checkLabel: "start collecting immediately" },
];
WIDGETS.multi = (f, v) => {
  const opts = f.options.map((o) => (Array.isArray(o) ? o : [o, o]));
  const boxes = opts.map(([val, label]) => [val, h("input", { type: "checkbox", checked: (v || []).includes(val) })]);
  return { el: h("div", { class: "checks" }, boxes.map(([val, b], i) => h("label", { class: "check" }, b, opts[i][1]))),
    get: () => boxes.filter(([, b]) => b.checked).map(([val]) => val) };
};
WIDGETS.csv = (f, v) => {
  const i = h("input", { value: (v || []).join(", "), placeholder: f.placeholder });
  return { el: i, get: () => i.value.split(",").map((s) => s.trim()).filter(Boolean) };
};
function dsFormValue(s) {
  const c = s?.config || {};
  return { name: s?.name || "Collection session", experiment: s?.experiment || "", description: s?.description || "",
    datasets: c.datasets || dsCache?.datasets || DS_DEFAULT, assets: c.assets || [], measurements: c.measurements || [],
    include_composites: c.include_composites ?? true, include_inherited_history: c.include_inherited_history ?? false, product_types: c.product_types || [], attributes: c.attributes || [],
    aggregations: c.aggregations || ["avg", "min", "max"], sampling_mode: c.sampling?.mode || "event", sampling_interval: c.sampling?.interval_s ?? 1,
    start_type: c.start?.type || "manual", start_at: c.start?.at_s ?? null, end_type: c.end?.type || "manual", end_value: c.end?.value ?? null,
    missing_policy: c.missing?.policy || "empty", fill_value: showValue(c.missing?.fill_value ?? ""), format: c.format || "csv", autostart: !s };
}
function dsConfigFrom(v) {
  return { datasets: v.datasets, assets: v.assets, measurements: v.measurements, include_composites: v.include_composites,
    include_inherited_history: v.include_inherited_history,
    product_types: v.product_types, attributes: v.attributes, aggregations: v.aggregations,
    sampling: { mode: v.sampling_mode, interval_s: v.sampling_interval || 1 },
    start: { type: v.start_type, at_s: v.start_type === "at_time" ? v.start_at : null },
    end: { type: v.end_type, value: v.end_type === "manual" ? null : v.end_value },
    missing: { policy: v.missing_policy, fill_value: smartParse(v.fill_value ?? "") }, format: v.format };
}
async function sessionDialog(existing) {
  const ctx = await loadCtx();
  const assets = (state?.assets || []).filter((a) => a.kind !== "conveyor").map((a) => [a.id, a.name === a.id ? a.id : `${a.name} (${a.id})`]);
  const fields = DS_FIELDS(ctx, assets).filter((f) => !(existing && f.key === "autostart"));
  openFormDialog({ title: existing ? `Edit ${existing.id}` : "New dataset collection session", fields, value: dsFormValue(existing), ctx,
    subtitle: "Column selection/renaming and other advanced options can be edited as JSON afterwards.",
    submitLabel: existing ? "Save" : "Create",
    onSubmit: async (v) => {
      const body = { name: v.name, experiment: v.experiment, description: v.description, config: dsConfigFrom(v) };
      if (existing) await api("PUT", `/api/datasets/sessions/${enc(existing.id)}`, body);
      else await api("POST", "/api/datasets/sessions", { ...body, autostart: v.autostart });
      toast(existing ? "Session saved" : "Session created", true); renderDatasets();
    } });
}
const DS_ACTIONS = { created: ["start"], scheduled: ["stop"], running: ["pause", "stop"], paused: ["resume", "stop"], stopped: [], completed: [] };
function sessionCard(s) {
  const cont = s.mode === "continuous";
  const acts = cont ? (s.status === "running" ? ["stop"] : ["start"]) : DS_ACTIONS[s.status] || [];
  const dl = (d) => `/api/datasets/sessions/${enc(s.id)}/export/${d}`;
  return `<div class="card"><div class="card-head"><b>${esc(s.name)}</b> <span class="muted">${esc(s.id)}${s.experiment ? ` · ${esc(s.experiment)}` : ""}</span>
    <span class="badge ${s.status === "running" ? "running" : s.status === "paused" ? "blocked" : "idle"}">${esc(s.status)}</span>
    <span class="card-actions">${acts.map((x) => `<button class="small ${x === "start" || x === "resume" ? "primary" : ""}" data-ds="${x}" data-id="${esc(s.id)}">${x}</button>`).join("")}
      <button class="small" data-ds="clear" data-id="${esc(s.id)}">clear</button>
      ${!cont && !["running", "paused"].includes(s.status) ? `<button class="small" data-ds="edit" data-id="${esc(s.id)}">edit</button>` : ""}
      <button class="small" data-ds="json" data-id="${esc(s.id)}">JSON</button>
      ${!cont ? `<button class="small del" data-ds="delete" data-id="${esc(s.id)}">✕</button>` : ""}</span></div>
    ${s.description ? `<div>${esc(s.description)}</div>` : ""}
    <div class="muted">rows: ${Object.entries(s.counts).map(([k, v]) => `${k} ${v}${s.truncated?.[k] ? " (truncated)" : ""}`).join(" · ")}
      ${s.duplicates_skipped ? ` · ${s.duplicates_skipped} duplicates skipped` : ""}
      · segments ${(s.segments || []).map(([a, b]) => `${fmt(a)}–${b === null ? "now" : fmt(b)}`).join(", ") || "–"}${s.end_reason ? ` · ended: ${esc(s.end_reason)}` : ""}</div>
    <div class="row">${s.config.datasets.map((d) => `<button class="small" data-ds="preview" data-set="${d}" data-id="${esc(s.id)}">preview ${d}</button>
      <a class="small btnlink" href="${dl(d)}" download>⬇ ${d}</a>`).join("")}
      <a class="small btnlink" href="/api/datasets/sessions/${enc(s.id)}/bundle" download>⬇ zip bundle</a>
      <a class="small btnlink" href="/api/datasets/sessions/${enc(s.id)}/manifest" target="_blank" rel="noopener">manifest</a></div></div>`;
}
let dsCache = null;
async function renderDatasets() {
  const el = $("#ds-sessions");
  if (!el) return;
  try { dsCache = await api("GET", "/api/datasets"); } catch (e) { el.innerHTML = `<p class="hint">${esc(e.message)}</p>`; return; }
  $("#ds-continuous").innerHTML = sessionCard(dsCache.continuous);
  el.innerHTML = dsCache.sessions.slice().reverse().map(sessionCard).join("") || '<p class="hint">No sessions yet.</p>';
}
async function previewDataset(sid, dataset) {
  try {
    const pv = await api("GET", `/api/datasets/sessions/${enc(sid)}/preview/${dataset}?limit=100`);
    const cm = pv.column_metadata || {};
    const tip = (c) => { const m = cm[c] || {};
      return [m.catalogue ? `${m.catalogue.name} [${m.catalogue.kind}: ${m.catalogue.id}]` : "", m.aggregation ? `aggregation: ${m.aggregation}` : "",
        m.role || "", m.description || "", m.unit ? `unit: ${m.unit}` : "", m.time ? `time: ${m.time}` : ""].filter(Boolean).join("\n"); };
    const head = pv.columns.map((c) => `<th title="${esc(tip(c))}">${esc(c)}${pv.units[c] ? `<div class="muted">${esc(pv.units[c])}</div>` : ""}</th>`).join("");
    const body = pv.rows.map((r) => `<tr>${pv.columns.map((c) => `<td>${esc(num(r[c], 4))}</td>`).join("")}</tr>`).join("");
    $("#modal-content").innerHTML = `<div class="dialog wide"><h3>${esc(sid)} · ${esc(dataset)} dataset <span class="badge idle">${esc(pv.scope || "")} dataset</span></h3>
      ${pv.description ? `<p>${esc(pv.description)}</p>` : ""}
      <p class="hint">${pv.total_rows} rows in total; showing the last ${pv.rows.length}. Hover a column header for its catalogue definition, unit and meaning.</p>
      <div class="table-scroll"><table class="hist data">${head ? `<tr>${head}</tr>` : ""}${body}</table></div>
      <div class="row end"><a class="btnlink" href="/api/datasets/sessions/${enc(sid)}/export/${dataset}" download>⬇ Export</a>
      <button onclick="closeModal()">Close</button></div></div>`;
    $("#modal").classList.remove("hidden");
  } catch (e) { toast(e.message); }
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-ds], #btn-new-session");
  if (!b) return;
  if (b.id === "btn-new-session") return sessionDialog(null).catch((e) => toast(e.message));
  const sid = b.dataset.id, all = dsCache ? [dsCache.continuous, ...dsCache.sessions] : [];
  const s = all.find((x) => x.id === sid);
  switch (b.dataset.ds) {
    case "edit": return sessionDialog(s).catch((e) => toast(e.message));
    case "json": return openJsonDialog({ title: `${sid} configuration`, value: s.config,
      subtitle: "Advanced: columns.<dataset>.select / rename, cycle_filter, time_window, cycle_parameters, production_order_ids …",
      onSubmit: async (cfg) => { await api("PUT", `/api/datasets/sessions/${enc(sid)}`, { config: cfg }); toast("Saved", true); renderDatasets(); } });
    case "delete": return confirm(`Delete session ${sid} and its collected rows?`) && act(async () => { await api("DELETE", `/api/datasets/sessions/${enc(sid)}`); renderDatasets(); }, "Deleted");
    case "preview": return previewDataset(sid, b.dataset.set);
    default: return act(async () => { await api("POST", `/api/datasets/sessions/${enc(sid)}/${b.dataset.ds}`); renderDatasets(); }, `${b.dataset.ds}: ok`);
  }
});

// ------------------------------------------------------------------ tab hooks & polling
const TAB_RENDER = { types: renderAssetTypes, datasets: renderDatasets, integration: renderIngestion };
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => TAB_RENDER[b.dataset.tab]?.()));
bindIngestion();
setInterval(() => {
  const active = document.querySelector(".tabs button.active")?.dataset.tab;
  if (active === "datasets" && !$("#modal").classList.contains("hidden")) return;
  if (active === "datasets") renderDatasets();
  if (active === "integration") renderIngestion();
}, 2000);
