// Settings fields shared by the IO Floorplanner and IO Router: build a labelled input for one
// io-planner.yml value, read it back, and tell whether it changed. A field is
//   { path: [key, ...], label, kind: number | text | select | list | edges | map, ... }
// (see settingsSections in io_router.html). The page defining the form must provide
// onSettingsInput(f, quiet), which buildField calls when a field is edited.

const RING_EDGE_NAMES = ["left", "top", "right", "bottom"];   // the edges io_ring.py builds (bottom is optional)

function sfEsc(s) {
  return String(s).replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}

// Look up a dotted Hammer-style key, written either flat ("io-planner.io.grid: ...")
// or nested ("io-planner: {io: {grid: ...}}").
function configGet(cfg, key) {
  if (cfg && key in cfg) return cfg[key];
  const parts = key.split(".");
  for (let i = parts.length - 1; i > 0; i--) {
    const head = parts.slice(0, i).join(".");
    if (cfg && cfg[head] && typeof cfg[head] === "object" && !Array.isArray(cfg[head])) {
      const v = configGet(cfg[head], parts.slice(i).join("."));
      if (v !== undefined) return v;
    }
  }
  return undefined;
}

// Use the same plugin, project overrides and bump layers as the command-line planner.
async function hammerSettings() {
  const response = await fetch("/api/hammer-settings", {cache:"no-store"});
  const cfg = await response.json();
  if (!response.ok) throw new Error(cfg.error || response.statusText);
  return cfg;
}

// The IO cells by role, from the Hammer plugin's keys in cfg (planner_tech.pdk_cells and cell_kinds):
// { kinds: [[cell name or prefix, kind], ...] (first match wins), fillerPrefix, corner }.
const EDGE_ROLES = ["pad", "vdd", "vddio", "poc", "rte", "cut"];
function cellRoles(cfg) {
  const need = key => {
    const v = configGet(cfg, key);
    if (v === undefined || v === null || v === "") throw new Error(`${key} is not set (check the Hammer IO settings)`);
    return v;
  };
  const edges = need("io-planner.io.edges"), corner = String(need("io-planner.cells.corner"));
  const fillerPrefix = String(need("io-planner.cells.filler_prefix"));
  const kinds = new Map();
  for (const [edge, t] of Object.entries(edges)) {
    for (const role of EDGE_ROLES) {
      if (!t || !t[role]) throw new Error(`io-planner.io.edges.${edge} has no ${role}`);
      if (!kinds.has(String(t[role]))) kinds.set(String(t[role]), role);
    }
  }
  if (!kinds.has(corner)) kinds.set(corner, "corner");
  const list = [...kinds.entries()].sort((a, b) => b[0].length - a[0].length);
  return { kinds: [...list, [fillerPrefix, "filler"]], fillerPrefix, corner };
}

function pathGet(doc, path) {
  let v = configGet(doc || {}, path[0]);
  for (const p of path.slice(1)) { if (v === null || v === undefined || typeof v !== "object") return undefined; v = v[p]; }
  return v;
}
// Compare field values: object keys in any order, snap edges in any order.
function sfKey(field, v) {
  if (v === undefined || v === null) return "";
  if (field.kind === "edges" && Array.isArray(v)) v = [...v].sort();
  const norm = x => Array.isArray(x) ? x.map(norm)
    : x && typeof x === "object" ? Object.fromEntries(Object.keys(x).sort().map(k => [k, norm(x[k])])) : x;
  return JSON.stringify(norm(v));
}

function buildField(f, v) {
  const row = document.createElement("div");
  row.className = "sf-row" + (f.kind === "map" ? " top" : "");
  const id = "sf-" + f.path.join("-").replace(/[^\w-]/g, "_");
  row.innerHTML = `<label for="${id}">${sfEsc(f.label)}</label>`;
  const wrap = document.createElement("div");
  wrap.className = "sf-in";
  const str = x => x === undefined || x === null ? "" : Array.isArray(x) ? x.join(", ") : String(x);
  if (f.kind === "number" || f.kind === "text" || f.kind === "list") {
    const inp = document.createElement("input");
    inp.type = f.kind === "number" ? "number" : "text";
    inp.id = id;
    if (f.kind === "number") inp.step = f.int ? "1" : "any";
    inp.value = str(v);
    inp.placeholder = f.kind === "list" ? "comma separated" : f.required ? "" : "not set";
    wrap.appendChild(inp);
    if (f.unit) wrap.insertAdjacentHTML("beforeend", `<span class="unit">${f.unit}</span>`);
    f.input = inp;
  } else if (f.kind === "select") {
    const sel = document.createElement("select");
    sel.id = id;
    const opts = [...f.options];
    if (str(v) && !opts.includes(str(v))) opts.unshift(str(v));
    if (!f.required) sel.innerHTML = `<option value="">not set</option>`;
    sel.insertAdjacentHTML("beforeend", opts.map(o => `<option>${sfEsc(o)}</option>`).join(""));
    sel.value = str(v);
    wrap.appendChild(sel);
    f.input = sel;
  } else if (f.kind === "edges") {
    const on = new Set(Array.isArray(v) ? v : []);
    const checks = document.createElement("div");
    checks.className = "sf-checks";
    f.checks = RING_EDGE_NAMES.map(edge => {
      const lab = document.createElement("label");
      const cb = document.createElement("input");
      cb.type = "checkbox"; cb.checked = on.has(edge); cb.value = edge;
      lab.append(cb, edge);
      checks.appendChild(lab);
      return cb;
    });
    wrap.appendChild(checks);
  } else if (f.kind === "map") {
    const map = document.createElement("div");
    map.className = "sf-map";
    map.style.flex = "1";
    map.innerHTML = `<div class="sf-maphead"><span>${sfEsc(f.keyHead)}</span><span>${sfEsc(f.valueHead)}</span><span></span></div>`;
    const rows = document.createElement("div");
    rows.className = "sf-map";
    const add = document.createElement("button");
    add.type = "button"; add.className = "btn"; add.textContent = "Add row";
    const addRow = (k, val) => {
      const r = document.createElement("div");
      r.className = "sf-maprow";
      const ki = document.createElement("input"), vi = document.createElement("input"), del = document.createElement("button");
      ki.type = vi.type = "text";
      ki.value = k; vi.value = str(val);
      if (f.value === "number") vi.inputMode = "decimal";
      if (f.value === "list") vi.placeholder = "comma separated";
      del.type = "button"; del.className = "btn"; del.textContent = "×"; del.title = "Remove this row";
      del.addEventListener("click", () => { r.remove(); onSettingsInput(f); });
      r.append(ki, vi, del);
      rows.appendChild(r);
      return ki;
    };
    for (const [k, val] of Object.entries(v && typeof v === "object" ? v : {})) addRow(k, val);
    add.addEventListener("click", () => { addRow("", "").focus(); onSettingsInput(f); });
    map.append(rows, add);
    wrap.appendChild(map);
    f.rows = rows;
  }
  row.appendChild(wrap);
  if (f.hint) row.insertAdjacentHTML("beforeend", `<div class="sf-hint">${sfEsc(f.hint)}</div>`);
  wrap.addEventListener("input", () => onSettingsInput(f));
  wrap.addEventListener("change", () => onSettingsInput(f));
  f.row = row;
  return row;
}

// A field's value as typed: { value } (undefined = left empty) or { error }.
function readField(f) {
  const num = (s, what) => {
    s = String(s).trim();
    if (s === "") return { value: undefined };
    const n = Number(s);
    if (!Number.isFinite(n)) return { error: `${what}: "${s}" isn't a number` };
    if (f.int && !Number.isInteger(n)) return { error: `${what} must be a whole number` };
    if (f.min !== undefined && n < f.min) return { error: `${what} must be at least ${f.min}` };
    return { value: n };
  };
  const list = s => String(s).split(/[\s,]+/).filter(Boolean);
  let r;
  if (f.kind === "number") {
    // a number input reads "" for text it can't parse: tell that apart from empty
    if (f.input.value === "" && f.input.validity && f.input.validity.badInput) return { error: `${f.label} isn't a number` };
    r = num(f.input.value, f.label);
  } else if (f.kind === "text" || f.kind === "select") {
    const s = f.input.value.trim();
    r = { value: s === "" ? undefined : s };
  } else if (f.kind === "list") {
    const l = list(f.input.value);
    r = { value: l.length || f.present ? l : undefined };
    if (f.required && !l.length) return { error: `${f.label} needs at least one entry` };
  } else if (f.kind === "edges") {
    r = { value: f.checks.filter(c => c.checked).map(c => c.value) };
  } else if (f.kind === "map") {
    const out = {};
    for (const row of f.rows.children) {
      const [ki, vi] = row.querySelectorAll("input");
      const k = ki.value.trim(), raw = vi.value.trim();
      if (!k && !raw) continue;
      if (!k) return { error: `${f.label}: a row has no ${f.keyHead.toLowerCase()}` };
      if (k in out) return { error: `${f.label}: "${k}" is listed twice` };
      if (f.value === "number") {
        const x = num(raw, `${f.label} "${k}"`);
        if (x.error) return x;
        if (x.value === undefined) return { error: `${f.label} "${k}" needs a number` };
        out[k] = x.value;
      } else if (f.value === "list") out[k] = list(raw);
      else { if (!raw) return { error: `${f.label} "${k}" needs a value` }; out[k] = raw; }
    }
    r = { value: Object.keys(out).length || f.present ? out : undefined };
  } else r = { value: undefined };
  if (f.required && r.value === undefined) return { error: `${f.label} needs a value` };
  return r;
}

const fieldChanged = (f, r) => !!r.error || sfKey(f, r.value) !== sfKey(f, f.orig);


// The settings the IO Floorplanner edits (a card each, in the column given): the IO ring, the
// bump grid, where the bump assignments come from and the tech plugin. own: io-planner.yml as
// loaded; merged: with its Hammer configs and Hammer plugin (where the tech plugin settings normally are).
function floorplanSections(own, merged) {
  const installKey = [...Object.keys(own), ...Object.keys(merged || {})].find(k => /^technology\.[^.]+\.install_dir$/.test(k));
  const ci = configGet(merged || {}, "io-planner.io.clamp_interval");
  const clampDefault = Number.isInteger(ci) ? ci : 6;   // the Hammer plugin's automatic-clamp interval
  return [
    { title: "IO ring", column: 0, fields: [
      { path: ["io-planner.io.grid"], label: "Placement grid", kind: "number", unit: "µm", required: true, min: 0 },
      { path: ["io-planner.io.snap_edges"], label: "Snap edges", kind: "edges", hint: "pads on these edges are rounded up to the grid" },
      { path: ["io-planner.io.fillers"], label: "Filler cells", kind: "list", required: true, hint: "largest first" },
      { path: ["io-planner.io.spaces"], label: "Spaces", kind: "map", value: "number", keyHead: "Tag", valueHead: "Gap (µm)",
        hint: "the gap a tag in padring.yml puts before a cell" },
      { path: ["io-planner.io.generate", "edges"], label: "Generate from bumps on", kind: "edges", default: ["left", "top", "right"],
        hint: "the edges Generate from bumps puts pads on; untick bottom for a three-sided ring" },
      { path: ["io-planner.io.clamps", "vdd_every"], label: "VDD clamp every", kind: "number", int: true, min: 0, unit: "pads",
        default: clampDefault, hint: "used by Place clamps and Generate from bumps (0 = none)" },
      { path: ["io-planner.io.clamps", "vddio_every"], label: "VDDIO clamp every", kind: "number", int: true, min: 0, unit: "pads",
        default: clampDefault },
    ] },
    { title: "Bump grid", column: 1, sub: "vlsi.inputs.bumps", fields: [
      ...bumpSizeFields(),
      { path: ["vlsi.inputs.bumps_mode"], label: "Mode", kind: "select", options: ["manual", "empty"], required: true },
      { path: ["vlsi.inputs.bumps.cell"], label: "Bump cell", kind: "text", required: true },
      { path: ["vlsi.inputs.bumps.pitch_x"], label: "Pitch x", kind: "number", unit: "µm", min: 0, required: true },
      { path: ["vlsi.inputs.bumps.pitch_y"], label: "Pitch y", kind: "number", unit: "µm", min: 0, required: true },
      { path: ["vlsi.inputs.bumps.global_x_offset"], label: "Offset x", kind: "number", unit: "µm", required: true },
      { path: ["vlsi.inputs.bumps.global_y_offset"], label: "Offset y", kind: "number", unit: "µm", required: true },
    ] },
    { title: "Bump assignments", column: 2, fields: [
      { path: ["io-planner.hammer_configs"], label: "Hammer configs", kind: "list", hint: "files with the bump assignments, relative to the project YAML (skipped if they don't exist)" },
      { path: ["io-planner.bumps.edited_file"], label: "Edited bumps", kind: "text", hint: "where the IO Floorplanner's Save bumps writes" },
      { path: ["io-planner.bumps.shape"], label: "Bump shape", kind: "select", options: ["circle", "octagon", "square"], hint: "only used if the bump LEF has no outline" },
    ] },
    { title: "Hammer technology", column: 2, fields: [
      { path: ["vlsi.core.technology"], label: "Plugin", kind: "text", required: true, hint: "Installed Hammer technology module" },
      ...(installKey ? [{ path: [installKey], label: "Install dir", kind: "text", required: true, hint: installKey }] : []),
    ] },
  ];
}

// The bump array's size and row lettering: the top of the Bump grid card.
function bumpSizeFields() {
  return [
    { path: ["vlsi.inputs.bumps.x"], label: "Columns", kind: "number", int: true, min: 1, required: true },
    { path: ["vlsi.inputs.bumps.y"], label: "Rows", kind: "number", int: true, min: 1, required: true },
    { path: ["io-planner.view.bump_row_first"], label: "Row 1 letter", kind: "text", hint: "the bump map's letter for the first row" },
  ];
}
