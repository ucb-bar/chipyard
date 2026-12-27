// Change values in YAML text without rewriting the rest of it: comments, blank lines, key order
// and the style of everything that isn't changed stay as they were. Enough YAML for Hammer IO Planner's
// config files (block maps, block lists, flow [..] / {..} values on one line); not a general
// YAML writer. A path is a list of keys and list indexes, e.g.
//   ["vlsi.inputs.placement_constraints", 0, "margins", "left"]
// where the first key is written as-is at the top level (the planner's flat dotted keys).
//
//   YamlEdit.set(text, path, value)   -> new text
//   YamlEdit.remove(text, path)       -> new text (the key and its block gone)
//   YamlEdit.flow(value)              -> the value as one-line YAML
(function (global) {
  "use strict";

  const indentOf = s => s.match(/^ */)[0].length;
  const isContent = s => { const t = s.trim(); return t !== "" && !t.startsWith("#"); };
  const isDash = s => /^\s*-(\s|$)/.test(s);
  const escapeRe = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const isObj = v => v !== null && typeof v === "object" && !Array.isArray(v);
  const isScalar = v => v === null || ["string", "number", "boolean"].includes(typeof v);

  // ---- one-line YAML ----
  const RESERVED = /^(true|false|yes|no|on|off|null|~|y|n)$/i;
  function flowString(s) {
    s = String(s);
    if (/^[A-Za-z_\/.$][\w.\/\-$+]*$/.test(s) && !RESERVED.test(s) && !/^[-+]?(\.\d|\d)/.test(s) && !/^\.(inf|nan)$/i.test(s))
      return s;
    return JSON.stringify(s);   // a JSON string is a valid double-quoted YAML string
  }
  function flow(v) {
    if (v === null || v === undefined) return "null";
    if (typeof v === "number") return Number.isFinite(v) ? String(v) : JSON.stringify(String(v));
    if (typeof v === "boolean") return v ? "true" : "false";
    if (Array.isArray(v)) return "[" + v.map(flow).join(", ") + "]";
    if (isObj(v)) return "{" + Object.entries(v).map(([k, x]) => `${flowString(k)}: ${flow(x)}`).join(", ") + "}";
    return flowString(v);
  }

  // ---- finding a path in the lines ----
  // A node: { line, col, item, end } -- line of the key (or of the "- " of a list item), the
  // column the key (or dash) starts at, and the line after its block.
  const ROOT = n => ({ line: -1, col: -1, item: false, end: n, root: true });

  // The text of line j as seen by the node's children: on a list item's own line, the dash is
  // blanked so the first key reads as an ordinary key at col + 2.
  function viewLine(lines, node, j) {
    const s = lines[j];
    return node.item && j === node.line ? " ".repeat(node.col + 2) + s.slice(node.col + 2) : s;
  }

  function blockEnd(lines, j, col, dashAtCol) {
    let last = j;
    for (let k = j + 1; k < lines.length; k++) {
      if (!isContent(lines[k])) continue;
      const ind = indentOf(lines[k]);
      if (ind < col) break;
      // a block list may sit at its key's own indent ("key:\n- a"); a list item's block can't
      if (ind === col && !(dashAtCol && isDash(lines[k]))) break;
      last = k;
    }
    return last + 1;
  }

  // The node's direct children: { ci, rows: [line indexes at that indent], kind: "map"|"list"|null }.
  function children(lines, node) {
    const start = node.root ? 0 : node.item ? node.line : node.line + 1;
    const rows = [];
    let ci = node.item ? node.col + 2 : Infinity;
    if (!node.item)
      for (let j = start; j < node.end; j++) if (isContent(lines[j])) ci = Math.min(ci, indentOf(lines[j]));
    for (let j = start; j < node.end; j++) {
      const s = viewLine(lines, node, j);
      if (isContent(s) && indentOf(s) === ci) rows.push(j);
    }
    const kind = !rows.length ? null : isDash(viewLine(lines, node, rows[0])) ? "list" : "map";
    return { ci, rows, kind };
  }

  function keyMatch(s, ci) {
    const m = s.slice(ci).match(/^("(?:[^"\\]|\\.)*"|'[^']*'|[^\s#'"\-][^:#]*?|-[^\s:#][^:#]*?)\s*:(?=\s|$)/);
    if (!m || indentOf(s) !== ci) return null;
    let k = m[1];
    if (k.startsWith('"')) k = JSON.parse(k); else if (k.startsWith("'")) k = k.slice(1, -1);
    return { key: k, prefixLen: ci + m[0].length };
  }

  function findKey(lines, node, key) {
    const { ci, rows, kind } = children(lines, node);
    if (kind !== "map") return null;
    for (const j of rows) {
      const m = keyMatch(viewLine(lines, node, j), ci);
      if (m && m.key === String(key)) {
        const valueEmpty = splitComment(lines[j].slice(m.prefixLen)).value === "";
        return { line: j, col: ci, item: false, end: blockEnd(lines, j, ci, valueEmpty), prefixLen: m.prefixLen };
      }
    }
    return null;
  }

  function findItem(lines, node, n) {
    const { ci, rows, kind } = children(lines, node);
    if (kind !== "list") return null;
    const dashes = rows.filter(j => isDash(viewLine(lines, node, j)));
    const j = dashes[n];
    return j === undefined ? null : { line: j, col: ci, item: true, end: blockEnd(lines, j, ci, false) };
  }

  function locate(lines, path) {
    let node = ROOT(lines.length);
    for (const p of path) {
      node = typeof p === "number" ? findItem(lines, node, p) : findKey(lines, node, p);
      if (!node) return null;
    }
    return node;
  }

  // "value   # comment" -> { value, gap, comment }; a # inside quotes or brackets isn't a comment.
  function splitComment(rest) {
    let q = null, depth = 0;
    for (let i = 0; i < rest.length; i++) {
      const c = rest[i];
      if (q) { if (c === "\\" && q === '"') i++; else if (c === q) q = null; continue; }
      if (c === '"' || c === "'") q = c;
      else if (c === "[" || c === "{") depth++;
      else if (c === "]" || c === "}") depth--;
      else if (c === "#" && depth <= 0 && (i === 0 || /\s/.test(rest[i - 1]))) {
        const before = rest.slice(0, i);
        const value = before.trim();
        return { value, gap: value ? before.slice(before.trimEnd().length) || " " : "  ", comment: rest.slice(i) };
      }
    }
    return { value: rest.trim(), gap: "", comment: "" };
  }

  // ---- changing lines ----
  function setKeyLine(lines, node, text) {
    const s = lines[node.line], pre = s.slice(0, node.prefixLen);
    const { gap, comment } = splitComment(s.slice(node.prefixLen));
    lines[node.line] = pre + (text === "" ? "" : " " + text) + (comment ? (gap || "  ") + comment : "");
  }

  function parse(lines) { return global.jsyaml.load(lines.join("\n")) || {}; }
  function getPath(doc, path) {
    let v = doc;
    for (const p of path) { if (v === null || typeof v !== "object") return undefined; v = v[p]; }
    return v;
  }

  function writeNode(lines, path, node, value) {
    if (node.item) {   // a whole list item: rewrite it as one flow value
      const s = lines[node.line];
      lines.splice(node.line, node.end - node.line, s.slice(0, node.col) + "- " + flow(value));
      return;
    }
    const kids = children(lines, node);
    if (isObj(value) && kids.kind === "map" && Object.keys(value).length) {
      // Per child, so each child line keeps its comment.
      for (const j of [...kids.rows].reverse()) {
        const m = keyMatch(lines[j], kids.ci);
        if (m && !(m.key in value)) {
          const child = findKey(lines, node, m.key);
          lines.splice(child.line, child.end - child.line);
          node = locate(lines, path);
        }
      }
      for (const [k, v] of Object.entries(value)) set_(lines, [...path, k], v);
      return;
    }
    if (Array.isArray(value) && kids.kind === "list" && value.length && value.every(isScalar)) {
      const pad = " ".repeat(kids.ci);
      lines.splice(node.line + 1, node.end - node.line - 1, ...value.map(v => pad + "- " + flow(v)));
      setKeyLine(lines, node, "");
      return;
    }
    lines.splice(node.line + 1, node.end - node.line - 1);
    setKeyLine(lines, node, flow(value));
  }

  function set_(lines, path, value) {
    const node = locate(lines, path);
    if (node) return writeNode(lines, path, node, value);
    const parentPath = path.slice(0, -1), last = path[path.length - 1];
    if (!parentPath.length) {   // a new top-level key, at the end of the file
      let at = lines.length;
      while (at > 0 && lines[at - 1].trim() === "") at--;
      lines.splice(at, 0, `${flowString(last)}: ${flow(value)}`);
      return;
    }
    const parent = locate(lines, parentPath);
    if (parent && typeof last === "string" && !parent.item) {
      const kids = children(lines, parent);
      if (kids.kind === "map") {
        lines.splice(parent.end, 0, " ".repeat(kids.ci) + `${flowString(last)}: ${flow(value)}`);
        return;
      }
    }
    // The parent is missing, a flow value or empty: write the whole parent instead.
    const cur = getPath(parse(lines), parentPath);
    const next = Array.isArray(cur) ? cur.slice() : isObj(cur) ? { ...cur } : typeof last === "number" ? [] : {};
    next[last] = value;
    set_(lines, parentPath, next);
  }

  function edit(text, fn) {
    const eol = text.includes("\r\n") ? "\r\n" : "\n";
    const lines = text.split(/\r?\n/);
    fn(lines);
    return lines.join(eol);
  }

  global.YamlEdit = {
    flow,
    set: (text, path, value) => edit(text, lines => set_(lines, path, value)),
    remove: (text, path) => edit(text, lines => {
      const node = locate(lines, path);
      if (node) lines.splice(node.line, node.end - node.line);
    }),
    has: (text, path) => !!locate(text.split(/\r?\n/), path),
  };
})(typeof window !== "undefined" ? window : globalThis);
