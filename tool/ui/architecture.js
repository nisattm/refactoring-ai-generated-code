"use strict";
/* The architecture view (#297; the professor's feedback of 21 December 2026: the architecture as a diagram when the
   code is sent and after the refactoring, the improvement visible). Two views of the same data:
   - classes and functions: a box per class (fields, methods with their signatures) and a box per module for its
     module-level functions; inheritance (solid line, hollow triangle) and use (dashed arrow) between classes;
   - module dependencies (a project): a box per module, an arrow per import.
   The evaluation screen draws the code as it was sent; the result screen draws it before and after side by side, on
   one layout (a box keeps its place on both sides), with what was added (+, green), removed (−, red, dashed) and
   changed (~, amber); the sign always goes with the colour. A large project shows only what changed and its
   neighbours; zoom with − / + / fit. A list of the changes stands under the diagram (the table view of a chart).

   Data (docs/tool-api.md, 3.4.1): Submission.architecture (before) and RunResult.architecture (after),
   {schema_version, modules: [{name, path, imports}], classes: [{id, name, module, bases, fields, methods: [{name,
   signature}], uses}], functions: [{module, name, signature}]}: the analyzer's (#292) with the evaluation, the service
   adds the one after each run (#291); a job of an older service has neither and shows no panel. Plain SVG, no
   library (Mermaid would be a 3 MB file in the repo, or the internet at the demo); the layout is a simple layered
   one, enough for the tens of boxes of the course's projects. Loaded after app.js and uses its el(). */

const ARCH_STATUS = {
  added: {sign: "+", text: "eklendi"},
  removed: {sign: "−", text: "silindi"},
  changed: {sign: "~", text: "değişti"},
  same: {sign: "", text: "aynı"},
};
const ARCH_MAX_LINES = {result: 14, evaluation: 40}; // lines in a box; the rest is "+N daha", changed lines first
const ARCH_FILTER_FROM = 10; // from this many boxes on, only the changed ones and their neighbours at first
const SVG_NS = "http://www.w3.org/2000/svg";

function svg(tag, attrs, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "text") node.textContent = value;
    else node.setAttribute(key, String(value));
  }
  for (const child of children.flat()) if (child) node.append(child);
  return node;
}

function isArchitecture(value) {
  return Boolean(value && typeof value === "object" && Array.isArray(value.modules));
}

/** The boxes and arrows of one architecture: {nodes: Map id -> {id, title, kind, module, items: Map key -> text},
    edges: Map key -> {from, to, kind}}. kind of an edge: "inherits" (from the subclass to its base), "uses",
    "imports". */
function archGraph(arch, view, loose = false) {
  const nodes = new Map(), edges = new Map();
  if (!isArchitecture(arch)) return {nodes, edges};
  const addEdge = (from, to, kind) => { if (from !== to) edges.set(`${kind}:${from}>${to}`, {from, to, kind}); };
  if (view === "modules") {
    for (const module of arch.modules) {
      const classes = (arch.classes || []).filter((c) => c.module === module.name).length;
      const functions = (arch.functions || []).filter((f) => f.module === module.name).length;
      const items = new Map(), compare = new Map(); // a class line is changed when its class changed
      for (const c of (arch.classes || []).filter((x) => x.module === module.name)) {
        items.set(`c:${c.name}`, `class ${c.name}`);
        compare.set(`c:${c.name}`, JSON.stringify([c.bases, c.fields, c.methods]));
      }
      for (const f of (arch.functions || []).filter((x) => x.module === module.name)) items.set(`f:${f.name}`, `${f.name}()`);
      nodes.set(module.name, {id: module.name, title: module.name, sub: module.path || "", kind: "module", items, compare,
                              counts: {classes, functions}});
      for (const target of module.imports || []) addEdge(module.name, target, "imports");
    }
    for (const edge of [...edges.values()]) if (!nodes.has(edge.to)) edges.delete(`${edge.kind}:${edge.from}>${edge.to}`);
    return {nodes, edges};
  }
  const many = arch.modules.length > 1;
  for (const c of arch.classes || []) {
    const items = new Map();
    for (const field of c.fields || []) items.set(`a:${field}`, field);
    for (const method of c.methods || []) items.set(`m:${method.name}`, `${method.name}${method.signature || "()"}`);
    // loose (a diagram against its code, uml.js): a field or method counts by its name; a diagram writes no self
    const compare = loose ? new Map([...items.keys()].map((key) => [key, key])) : null;
    nodes.set(c.id, {id: c.id, title: c.name, sub: many ? c.module : "", kind: "class", items, compare,
                     fieldCount: (c.fields || []).length});
  }
  const byModule = new Map();
  for (const f of arch.functions || []) {
    if (!byModule.has(f.module)) byModule.set(f.module, new Map());
    byModule.get(f.module).set(`f:${f.name}`, `${f.name}${f.signature || "()"}`);
  }
  for (const [module, items] of byModule) {
    nodes.set(`fn:${module}`, {id: `fn:${module}`, title: module, sub: "modül fonksiyonları", kind: "functions", items, fieldCount: 0});
  }
  for (const c of arch.classes || []) {
    for (const base of c.bases || []) if (nodes.has(base)) addEdge(c.id, base, "inherits");
    for (const used of c.uses || []) if (nodes.has(used)) addEdge(c.id, used, "uses");
  }
  return {nodes, edges};
}

/** The status of everything in before ∪ after. after null (the evaluation): all "same". */
function archDiff(before, after) {
  const status = (inBefore, inAfter, changed) => (!after ? "same" : !inBefore ? "added" : !inAfter ? "removed" : changed ? "changed" : "same");
  const nodes = new Map(), edges = new Map();
  const ids = new Set([...before.nodes.keys(), ...(after ? after.nodes.keys() : [])]);
  for (const id of ids) {
    const a = before.nodes.get(id), b = after ? after.nodes.get(id) : null;
    const keys = new Set([...(a ? a.items.keys() : []), ...(b ? b.items.keys() : [])]);
    const items = new Map();
    for (const key of keys) {
      const value = (node) => (node.compare && node.compare.has(key) ? node.compare.get(key) : node.items.get(key));
      const x = a ? value(a) : undefined, y = b ? value(b) : undefined;
      items.set(key, status(x !== undefined, y !== undefined, x !== undefined && y !== undefined && x !== y));
    }
    const changed = [...items.values()].some((s) => s !== "same");
    nodes.set(id, status(Boolean(a), Boolean(b), changed));
    // a box new or gone as a whole: its lines too
    if (after && (!a || !b)) for (const key of keys) items.set(key, a ? "removed" : "added");
    nodes.set(`${id}\u0000items`, items);
  }
  const keys = new Set([...before.edges.keys(), ...(after ? after.edges.keys() : [])]);
  for (const key of keys) edges.set(key, status(before.edges.has(key), Boolean(after && after.edges.has(key)), false));
  return {node: (id) => nodes.get(id), items: (id) => nodes.get(`${id}\u0000items`) || new Map(), edge: (key) => edges.get(key), ids, edgeKeys: keys};
}

/** Width of a text in px, measured in the font it is drawn in. */
function archMeasure(text, font) {
  const ctx = archMeasure.ctx || (archMeasure.ctx = document.createElement("canvas").getContext("2d"));
  ctx.font = font;
  return ctx.measureText(text).width;
}

const ARCH_FONT = () => {
  const style = getComputedStyle(document.documentElement);
  return {mono: `12px ${style.getPropertyValue("--mono") || "monospace"}`, title: `600 13px ${style.getPropertyValue("--sans") || "sans-serif"}`,
          sub: `11px ${style.getPropertyValue("--sans") || "sans-serif"}`};
};
const ARCH_LINE = 17, ARCH_HEAD = 38, ARCH_PAD = 10, ARCH_MAX_TEXT = 56;

function clip(text) { return text.length > ARCH_MAX_TEXT ? `${text.slice(0, ARCH_MAX_TEXT - 1)}…` : text; }

/** The lines a box shows on one side: at most ARCH_MAX_LINES, the changed ones kept first, then "+N daha". */
function archLines(node, items, max) {
  if (!node) return {lines: [], more: 0};
  const all = [...node.items.entries()].map(([key, text]) => ({key, text, status: items.get(key) || "same"}));
  if (all.length <= max) return {lines: all, more: 0};
  const changed = all.filter((l) => l.status !== "same");
  const keep = new Set([...changed, ...all.filter((l) => l.status === "same")].slice(0, max - 1).map((l) => l.key));
  return {lines: all.filter((l) => keep.has(l.key)), more: all.length - keep.size};
}

/** A layered layout of boxes: rows from the edges (from above, to below), each row ordered by its neighbours, rows wider
    than maxWidth wrapped. Returns Map id -> {x, y, w, h} and the size. */
function archLayout(boxes, edges, maxWidth) {
  const ids = boxes.map((b) => b.id), size = new Map(boxes.map((b) => [b.id, b]));
  const outs = new Map(ids.map((id) => [id, []]));
  for (const e of edges) if (outs.has(e.from) && outs.has(e.to)) outs.get(e.from).push(e.to);
  // no cycles: a depth-first search drops the edges back to a box on the current path
  const seen = new Map(), kept = [];
  const visit = (v) => {
    seen.set(v, 1);
    for (const w of outs.get(v)) {
      if (seen.get(w) === 1) continue;
      kept.push([v, w]);
      if (!seen.has(w)) visit(w);
    }
    seen.set(v, 2);
  };
  for (const id of ids) if (!seen.has(id)) visit(id);
  // longest path from the top
  const layer = new Map(ids.map((id) => [id, 0]));
  for (let changed = true, guard = 0; changed && guard < ids.length + 1; guard++) {
    changed = false;
    for (const [v, w] of kept) if (layer.get(w) < layer.get(v) + 1) { layer.set(w, layer.get(v) + 1); changed = true; }
  }
  const rows = [];
  for (const id of ids) (rows[layer.get(id)] = rows[layer.get(id)] || []).push(id);
  const order = new Map();
  const place = () => rows.forEach((row) => row.forEach((id, i) => order.set(id, i)));
  place();
  const near = new Map(ids.map((id) => [id, []]));
  for (const [v, w] of kept) { near.get(v).push(w); near.get(w).push(v); }
  for (let sweep = 0; sweep < 4; sweep++) {
    for (const row of rows) {
      if (!row) continue;
      const bary = (id) => { const n = near.get(id); return n.length ? n.reduce((s, x) => s + order.get(x), 0) / n.length : order.get(id); };
      const values = new Map(row.map((id) => [id, bary(id)]));
      row.sort((p, q) => values.get(p) - values.get(q));
      place();
    }
  }
  // wrap wide rows, then coordinates
  const GAP_X = 28, GAP_Y = 52, M = 12;
  const lines = [];
  for (const row of rows.filter(Boolean)) {
    let line = [], width = 0;
    for (const id of row) {
      const w = size.get(id).w;
      if (line.length && width + GAP_X + w > maxWidth) { lines.push(line); line = []; width = 0; }
      width += (line.length ? GAP_X : 0) + w;
      line.push(id);
    }
    if (line.length) lines.push(line);
  }
  const widthOf = (line) => line.reduce((s, id) => s + size.get(id).w, 0) + GAP_X * (line.length - 1);
  const total = Math.max(200, ...lines.map(widthOf));
  const at = new Map();
  let y = M;
  for (const line of lines) {
    let x = M + (total - widthOf(line)) / 2;
    const h = Math.max(...line.map((id) => size.get(id).h));
    for (const id of line) { at.set(id, {x, y, w: size.get(id).w, h: size.get(id).h}); x += size.get(id).w + GAP_X; }
    y += h + GAP_Y;
  }
  return {at, width: total + 2 * M, height: y - GAP_Y + M};
}

/** One side's SVG. side: "before" | "after" | "only". */
function archSvg(graph, diff, layout, side, max, words) {
  const markers = svg("defs", null, ["same", "added", "removed", "changed"].flatMap((s) => [
    svg("marker", {id: `arch-tri-${side}-${s}`, viewBox: "0 0 12 12", refX: 11, refY: 6, markerWidth: 12, markerHeight: 12, orient: "auto-start-reverse", markerUnits: "userSpaceOnUse"},
      svg("path", {d: "M1,1 L11,6 L1,11 Z", class: `arch-marker-tri s-${s}`})),
    svg("marker", {id: `arch-arrow-${side}-${s}`, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 9, markerHeight: 9, orient: "auto-start-reverse", markerUnits: "userSpaceOnUse"},
      svg("path", {d: "M1,1 L9,5 L1,9", class: `arch-marker-arrow s-${s}`})),
  ]));
  const edges = svg("g", {class: "arch-edges"});
  for (const key of diff.edgeKeys) {
    const edge = graph.edges.get(key);
    if (!edge) continue;
    const a = layout.at.get(edge.from), b = layout.at.get(edge.to);
    if (!a || !b) continue;
    const s = diff.edge(key);
    let x1 = a.x + a.w / 2, y1, x2 = b.x + b.w / 2, y2;
    if (b.y >= a.y + a.h) { y1 = a.y + a.h; y2 = b.y; } else if (a.y >= b.y + b.h) { y1 = a.y; y2 = b.y + b.h; } else {
      y1 = a.y + Math.min(a.h, 30); y2 = b.y + Math.min(b.h, 30);
      x1 = a.x + (b.x > a.x ? a.w : 0); x2 = b.x + (b.x > a.x ? 0 : b.w);
    }
    const bend = Math.max(24, Math.abs(y2 - y1) / 2);
    const d = Math.abs(y2 - y1) < 1 ? `M${x1},${y1} C${(x1 + x2) / 2},${y1 - 40} ${(x1 + x2) / 2},${y2 - 40} ${x2},${y2}`
      : `M${x1},${y1} C${x1},${y1 + Math.sign(y2 - y1) * bend} ${x2},${y2 - Math.sign(y2 - y1) * bend} ${x2},${y2}`;
    const marker = edge.kind === "inherits" ? `arch-tri-${side}-${s}` : `arch-arrow-${side}-${s}`;
    edges.append(svg("path", {d, class: `arch-edge k-${edge.kind} s-${s}`, "marker-end": `url(#${marker})`},
      svg("title", {text: `${edge.from} → ${edge.to} (${ARCH_EDGE_TEXT[edge.kind]}${s !== "same" ? `, ${words[s]}` : ""})`})));
  }
  const boxes = svg("g", {class: "arch-boxes"});
  for (const [id, box] of layout.at) {
    const node = graph.nodes.get(id);
    if (!node) continue;
    const s = diff.node(id);
    const {lines, more} = archLines(node, diff.items(id), max);
    const g = svg("g", {class: `arch-box k-${node.kind} s-${s}`, transform: `translate(${box.x},${box.y})`, tabindex: "0",
                        "aria-label": `${node.title}${s !== "same" ? `, ${words[s]}` : ""}`});
    g.append(svg("rect", {class: "arch-rect", width: box.w, height: box.h, rx: 4}),
             svg("rect", {class: "arch-head", width: box.w, height: ARCH_HEAD, rx: 4}),
             svg("text", {class: "arch-title", x: ARCH_PAD, y: 17, "data-no-i18n": ""},
               svg("tspan", {class: "arch-sign", text: ARCH_STATUS[s].sign ? `${ARCH_STATUS[s].sign} ` : ""}), svg("tspan", {text: clip(node.title)})),
             svg("text", {class: "arch-sub", x: ARCH_PAD, y: 31, text: node.kind === "functions" ? "modül fonksiyonları" : node.sub}),
             svg("title", {text: node.title + (node.sub ? ` · ${node.sub}` : "")}));
    let y = ARCH_HEAD + 14;
    let fields = true;
    for (const line of lines) {
      if (fields && !line.key.startsWith("a:") && node.fieldCount) {
        g.append(svg("line", {class: "arch-sep", x1: 0, x2: box.w, y1: y - 11, y2: y - 11}));
        y += 4;
      }
      fields = line.key.startsWith("a:");
      g.append(svg("text", {class: `arch-line s-${line.status}`, x: ARCH_PAD, y, "data-no-i18n": ""},
        svg("tspan", {class: "arch-sign", text: line.status !== "same" ? ARCH_STATUS[line.status].sign : " "}),
        svg("tspan", {dx: 4, text: clip(line.text)}),
        line.text.length > ARCH_MAX_TEXT ? svg("title", {text: line.text}) : null));
      y += ARCH_LINE;
    }
    if (more) g.append(svg("text", {class: "arch-more", x: ARCH_PAD + 12, y, text: `+${more} daha`}));
    if (!lines.length && node.kind === "module") {
      g.append(svg("text", {class: "arch-more", x: ARCH_PAD, y, text: `${node.counts.classes} sınıf · ${node.counts.functions} fonksiyon`}));
    }
    boxes.append(g);
  }
  return svg("svg", {class: "arch-svg", viewBox: `0 0 ${layout.width} ${layout.height}`, width: layout.width, height: layout.height,
                     role: "group", "aria-label": side === "before" ? "Önce" : side === "after" ? "Sonra" : "Mimari"}, markers, edges, boxes);
}

const ARCH_EDGE_TEXT = {inherits: "kalıtım", uses: "kullanır", imports: "import eder"};

/** The size of a box: wide enough for its longest line on either side, tall enough for the longer side. */
function archBoxSize(id, before, after, diff, fonts, max) {
  let w = 0, h = 0;
  for (const graph of [before, after].filter(Boolean)) {
    const node = graph.nodes.get(id);
    if (!node) continue;
    const {lines, more} = archLines(node, diff.items(id), max);
    w = Math.max(w, archMeasure(`~ ${clip(node.title)}`, fonts.title), archMeasure(node.kind === "functions" ? "modül fonksiyonları" : node.sub, fonts.sub),
                 ...lines.map((l) => archMeasure(`~ ${clip(l.text)}`, fonts.mono)));
    const extra = node.kind === "module" && !lines.length ? 1 : 0;
    h = Math.max(h, ARCH_HEAD + 8 + (lines.length + (more ? 1 : 0) + extra) * ARCH_LINE + (node.fieldCount && lines.some((l) => !l.key.startsWith("a:")) ? 4 : 0));
  }
  return {w: Math.ceil(Math.max(140, w + 2 * ARCH_PAD + 6)), h: Math.ceil(Math.max(ARCH_HEAD + 10, h))};
}

/** The counts and the list of the changes ("Değişiklikler", the table view of the diagram). */
function archSummary(before, after) {
  const count = (arch) => ({classes: (arch.classes || []).length,
                            functions: (arch.functions || []).length + (arch.classes || []).reduce((s, c) => s + (c.methods || []).length, 0),
                            imports: (arch.modules || []).reduce((s, m) => s + (m.imports || []).length, 0)});
  const a = count(before), b = after ? count(after) : null;
  const part = (label, x, y) => (y === null ? `${INTEGER.format(x)} ${label}` : `${label} ${INTEGER.format(x)} → ${INTEGER.format(y)}`);
  return [part("sınıf", a.classes, b && b.classes), part("fonksiyon ve metot", a.functions, b && b.functions),
          before.modules.length > 1 ? part("modül bağımlılığı", a.imports, b && b.imports) : null].filter(Boolean).join(" · ");
}

function archChanges(beforeArch, afterArch, loose = false) {
  const list = (arch) => {
    const out = new Map();
    for (const c of arch.classes || []) {
      out.set(`class ${c.id}`, {what: "sınıf", name: c.id, text: ""});
      for (const f of c.fields || []) out.set(`field ${c.id}.${f}`, {what: "alan", name: `${c.name}.${f}`, text: ""});
      for (const m of c.methods || []) out.set(`def ${c.id}.${m.name}`, {what: "metot", name: `${c.name}.${m.name}`, text: m.signature || ""});
    }
    for (const f of arch.functions || []) out.set(`def ${f.module}.${f.name}`, {what: "fonksiyon", name: `${f.name}`, text: f.signature || "", module: f.module});
    for (const m of arch.modules || []) for (const i of m.imports || []) out.set(`import ${m.name}>${i}`, {what: "bağımlılık", name: `${m.name} → ${i}`, text: ""});
    return out;
  };
  const a = list(beforeArch), b = list(afterArch);
  const rows = [];
  for (const [key, x] of b) if (!a.has(key)) rows.push({status: "added", ...x});
  for (const [key, x] of a) if (!b.has(key)) rows.push({status: "removed", ...x});
  for (const [key, x] of b) if (!loose && a.has(key) && a.get(key).text !== x.text) rows.push({status: "changed", ...x, was: a.get(key).text});
  return rows;
}

/** The panel. before: an architecture; after: one, or null on the evaluation screen; runs: [{label, arch}] when there
    are several (a comparison) to choose from. A diagram against its code (uml.js): loose (by names), its own words
    for added and removed ("fazla", "eksik") and for the two sides. */
function renderArchitecture(before, runs = [], {title = "Mimari", loose = false, words = null, sides = ["Önce", "Sonra"]} = {}) {
  words = {...Object.fromEntries(Object.entries(ARCH_STATUS).map(([k, v]) => [k, v.text])), ...(words || {})};
  if (!isArchitecture(before)) return null;
  const choices = runs.filter((r) => isArchitecture(r.arch));
  const panel = el("section", {class: "panel arch-panel", "aria-label": title});
  const modular0 = before.modules.length > 1;
  // a project opens on its module dependencies (the overview), one file on its classes and functions
  const state = {view: modular0 ? "modules" : "classes", run: 0, only: null, zoom: null};
  const body = el("div", {class: "arch-body"});
  const summary = el("p", {class: "arch-summary"});
  const changes = el("div", {class: "arch-changes"});
  const tools = el("div", {class: "arch-tools"});
  const modular = modular0 || choices.some((r) => r.arch.modules.length > 1);

  const draw = () => {
    const after = choices.length ? choices[state.run].arch : null;
    const fonts = ARCH_FONT();
    const g1 = archGraph(before, state.view, loose), g2 = after ? archGraph(after, state.view, loose) : null;
    const diff = archDiff(g1, g2);
    const changedIds = [...diff.ids].filter((id) => diff.node(id) !== "same");
    if (state.only === null) state.only = Boolean(after) && changedIds.length > 0 && diff.ids.size >= ARCH_FILTER_FROM;
    let shown = [...diff.ids];
    if (state.only && changedIds.length) {
      const keep = new Set(changedIds);
      for (const graph of [g1, g2].filter(Boolean)) {
        for (const e of graph.edges.values()) {
          if (changedIds.includes(e.from)) keep.add(e.to);
          if (changedIds.includes(e.to)) keep.add(e.from);
        }
      }
      shown = shown.filter((id) => keep.has(id));
    }
    const max = after ? ARCH_MAX_LINES.result : ARCH_MAX_LINES.evaluation;
    const boxes = shown.map((id) => ({id, ...archBoxSize(id, g1, g2, diff, fonts, max)}));
    const layoutEdges = [...diff.edgeKeys].map((k) => (g1.edges.get(k) || g2.edges.get(k)))
      .map((e) => (e.kind === "inherits" ? {from: e.to, to: e.from} : e)); // a base class above its subclasses
    const layout = archLayout(boxes, layoutEdges, after ? 900 : 1400);
    const panes0 = after ? [["before", g1, sides[0]], ["after", g2, sides[1]]] : [["only", g1, null]];
    const panes = panes0.map(([side, graph, label]) => {
      const scroller = el("div", {class: "arch-scroll", tabindex: "0", "aria-label": label || "Mimari diyagramı"},
                          archSvg(graph, diff, layout, side, max, words));
      return {scroller, node: el("div", {class: "arch-pane"}, label ? el("h4", {text: label}) : null, scroller)};
    });
    body.replaceChildren(...panes.map((p) => p.node));
    body.classList.toggle("is-split", Boolean(after));
    // zoom: fit the width at first, never above 1
    const apply = () => {
      for (const p of panes) {
        const s = p.scroller.querySelector("svg");
        s.setAttribute("width", Math.round(layout.width * state.zoom));
        s.setAttribute("height", Math.round(layout.height * state.zoom));
      }
      zoomText.textContent = `%${Math.round(state.zoom * 100)}`;
    };
    state.fit = () => Math.min(1, Math.max(0.2, (panes[0].scroller.clientWidth - 4) / layout.width));
    // at first not below 55 %, so the text stays readable on a phone (the pane scrolls); "Sığdır" fits it all
    requestAnimationFrame(() => { if (state.zoom === null) state.zoom = Math.max(0.55, state.fit()); apply(); });
    state.apply = apply;
    // the two sides scroll together
    if (panes.length === 2) {
      let busy = false;
      for (const [p, q] of [[panes[0], panes[1]], [panes[1], panes[0]]]) {
        p.scroller.addEventListener("scroll", () => {
          if (busy) return;
          busy = true;
          q.scroller.scrollLeft = p.scroller.scrollLeft;
          q.scroller.scrollTop = p.scroller.scrollTop;
          requestAnimationFrame(() => { busy = false; });
        });
      }
    }
    summary.textContent = archSummary(before, after) + (state.only && shown.length < diff.ids.size
      ? ` · gösterilen ${shown.length} / ${diff.ids.size} kutu` : "");
    onlyBox.hidden = !after || !changedIds.length;
    onlyInput.checked = Boolean(state.only);
    if (after) {
      const rows = archChanges(before, after, loose);
      changes.replaceChildren(el("details", {class: "arch-list"},
        el("summary", {text: rows.length ? `Değişiklikler listesi (${INTEGER.format(rows.length)})` : "Mimaride değişiklik yok"}),
        rows.length ? el("ul", null, rows.map((r) => el("li", {class: `s-${r.status}`},
          el("span", {class: "arch-sign", "aria-hidden": "true", text: ARCH_STATUS[r.status].sign}),
          el("span", {class: "muted", text: `${r.what} ${words[r.status]}: `}),
          el("code", {text: r.module ? `${r.module}.${r.name}${r.text}` : `${r.name}${r.text}`}),
          r.status === "changed" ? [el("span", {class: "muted small arch-was", text: "önce:"}), el("code", {text: r.was || "—"})] : null))) : null));
    } else {
      changes.replaceChildren();
    }
  };

  const zoomText = el("span", {class: "arch-zoom-text muted small"});
  const zoomBy = (factor) => { state.zoom = Math.min(2, Math.max(0.2, (state.zoom || 1) * factor)); state.apply(); };
  const onlyInput = el("input", {type: "checkbox"});
  const onlyBox = el("label", {class: "toggle inline small"}, onlyInput, el("span", {text: "Yalnızca değişenler ve komşuları"}));
  onlyInput.addEventListener("change", () => { state.only = onlyInput.checked; state.zoom = null; draw(); });
  const views = modular ? el("div", {class: "segmented arch-views", role: "radiogroup", "aria-label": "Görünüm"},
    [["classes", "Sınıflar ve fonksiyonlar"], ["modules", "Modül bağımlılıkları"]].map(([key, label]) => {
      const b = el("button", {type: "button", role: "radio", "aria-checked": String(key === state.view), text: label});
      b.addEventListener("click", () => {
        state.view = key; state.only = null; state.zoom = null;
        for (const x of views.children) x.setAttribute("aria-checked", String(x === b));
        draw();
      });
      return b;
    })) : null;
  const runPicker = choices.length > 1 ? el("div", {class: "segmented arch-views", role: "radiogroup", "aria-label": "Yöntem"},
    choices.map((r, i) => {
      const b = el("button", {type: "button", role: "radio", "aria-checked": String(i === 0), text: r.label});
      b.addEventListener("click", () => {
        state.run = i; state.only = null; state.zoom = null;
        for (const x of runPicker.children) x.setAttribute("aria-checked", String(x === b));
        draw();
      });
      return b;
    })) : null;
  tools.append(...[views, runPicker, onlyBox,
    el("span", {class: "arch-zoom"},
      el("button", {type: "button", class: "ghost small", "aria-label": "Uzaklaştır", text: "−", onclick: () => zoomBy(1 / 1.25)}),
      zoomText,
      el("button", {type: "button", class: "ghost small", "aria-label": "Yakınlaştır", text: "+", onclick: () => zoomBy(1.25)}),
      el("button", {type: "button", class: "ghost small", text: "Sığdır", onclick: () => { state.zoom = state.fit(); state.apply(); }}))].filter(Boolean));
  const legend = el("div", {class: "arch-legend muted small"},
    choices.length ? ["added", "removed", "changed"].map((s) => el("span", {class: `s-${s}`},
      el("span", {class: "arch-sign", "aria-hidden": "true", text: ARCH_STATUS[s].sign}), ` ${words[s]}`)) : null,
    el("span", null, el("span", {class: "arch-key k-inherits", "aria-hidden": "true"}), " kalıtım"),
    el("span", null, el("span", {class: "arch-key k-uses", "aria-hidden": "true"}), modular ? " kullanır / import eder" : " kullanır"));
  panel.append(el("div", {class: "panel-head"}, el("h3", {text: title}), summary), tools, legend, body, changes);
  draw();
  return panel;
}

/** The result screen: the code as sent (Submission.architecture) and after each run (RunResult.architecture). */
function renderResultArchitecture(job, submission) {
  const before = submission && submission.architecture;
  const runs = (Array.isArray(job.runs) ? job.runs : []).filter((run) => isArchitecture(run.architecture))
    .map((run) => ({label: APPROACH_TEXT[run.approach] || run.approach, arch: run.architecture}));
  if (!isArchitecture(before) || !runs.length) return null;
  return renderArchitecture(before, runs, {title: "Mimari: önce → sonra"});
}
