"use strict";
/* Metric charts of the result screen (#298; the professor's feedback of 21 December 2026: metrics as charts, not only
   numbers). One form throughout, the dumbbell: per item a grey dot (before) and a blue dot (after) on a track, the
   values beside it in text and the direction as an icon and a word, never by colour alone. Charts:
   - a module card (app.js, renderModule): the 5 primary metrics, each row on its own scale (MI on 0–100), and the
     code smells by type on one shared scale;
   - a project run (project.js): one metric at a time, chosen above the chart, a row per module on one shared scale,
     and the smells of all modules by type;
   - a comparison (compare.js): one metric at a time, a row per approach on one shared scale.
   Every value is printed beside its row, so there is no tooltip; a row lights up on hover and keyboard focus and
   reads out before, after and the verdict (aria-label). Every chart has a table view. The function-level charts of #298 (complexity distribution, most improved functions)
   wait for the function metrics of the analyzer (#293). Plain HTML and CSS, no library; loaded after app.js and uses
   its helpers (el, number, compare, signed, METRICS …). Colours: the screen's one dark theme; blue is the accent of
   the after value, grey the before value as context (dataviz emphasis form), checked against the surface #181818. */

// tool/analyzer/names.py, name_tr (i18n.js translates them)
const SMELL_NAME_TR = {
  S01: "Uzun fonksiyon", S02: "Büyük sınıf", S03: "Uzun parametre listesi",
  S07: "Ölü kod (kullanılmayan import ya da değişken)", S09: "Karmaşık koşul", S10: "Derin iç içe yapı",
  S11: "Sihirli sayı", S18: "Döngüsel bağımlılık", S19: "Yutulan ya da fazla genel yakalanan hata",
  S20: "Değiştirilebilir varsayılan argüman", S21: "Tutarsız ya da gereksiz return", S23: "Atlatılmış tip güvenliği",
};

const VERDICT = {
  better: {icon: "✓", text: "iyileşti", cls: "is-better"},
  worse: {icon: "✗", text: "kötüleşti", cls: "is-worse"},
  same: {icon: "=", text: "değişmedi", cls: "is-same"},
};

/** A dumbbell chart. rows: [{label, sub, before, after, max, metric, kind}] where kind is "better", "worse" or
    "same" (null: not compared) and metric formats the values (app.js number(), signed()). */
function dumbbell(rows, {title, note, columns = ["", "Önce", "Sonra", "Fark", "Sonuç"]}) {
  const items = rows.map((row) => {
    const max = row.max > 0 ? row.max : 1;
    const at = (value) => `${Math.max(0, Math.min(100, (value / max) * 100))}%`;
    const has = isNumber(row.before) && isNumber(row.after);
    const verdict = VERDICT[row.kind] || null;
    const delta = has ? signed(row.after - row.before, row.metric || {}) : "—";
    const values = `${number(row.before, row.metric || {})} → ${number(row.after, row.metric || {})}`;
    const low = has ? Math.min(row.before, row.after) : 0, high = has ? Math.max(row.before, row.after) : 0;
    return el("li", {class: `dumbbell-row ${verdict ? verdict.cls : ""}`, tabindex: "0",
                     "aria-label": `${row.label}: önce ${number(row.before, row.metric || {})}, sonra ${number(row.after, row.metric || {})}${verdict ? `, ${verdict.text}` : ""}`},
      el("span", {class: "dumbbell-label"}, el("span", {text: row.label}), row.sub ? el("span", {class: "muted small", text: row.sub}) : null),
      el("span", {class: "dumbbell-track", "aria-hidden": "true"},
        has ? el("span", {class: "dumbbell-span", style: `left: ${at(low)}; width: calc(${at(high)} - ${at(low)})`}) : null,
        has ? el("span", {class: "dumbbell-dot before", style: `left: ${at(row.before)}`}) : null,
        has ? el("span", {class: "dumbbell-dot after", style: `left: ${at(row.after)}`}) : null),
      el("span", {class: "dumbbell-values", text: has ? values : "—"}),
      el("span", {class: "dumbbell-verdict"}, verdict ? el("span", {class: "verdict-icon", "aria-hidden": "true", text: verdict.icon}) : null,
         verdict ? el("span", {text: `${delta} · ${verdict.text}`}) : el("span", {class: "muted", text: delta})));
  });
  const table = el("table", {class: "chart-table"},
    el("thead", null, el("tr", null, columns.map((c) => el("th", {scope: "col", text: c})))),
    el("tbody", null, rows.map((row) => el("tr", null,
      el("th", {scope: "row", text: row.label}),
      el("td", {text: number(row.before, row.metric || {})}), el("td", {text: number(row.after, row.metric || {})}),
      el("td", {text: isNumber(row.before) && isNumber(row.after) ? signed(row.after - row.before, row.metric || {}) : "—"}),
      el("td", {text: VERDICT[row.kind] ? VERDICT[row.kind].text : "—"})))));
  return el("figure", {class: "chart"},
    el("figcaption", null, el("span", {class: "chart-title", text: title}), note ? el("span", {class: "chart-note", text: note}) : null),
    el("div", {class: "chart-legend", "aria-hidden": "true"},
      el("span", null, el("span", {class: "dumbbell-dot before key"}), "önce"),
      el("span", null, el("span", {class: "dumbbell-dot after key"}), "sonra")),
    el("div", {class: "chart-body"}, el("ol", {class: "dumbbell"}, items)),
    el("details", {class: "chart-table-view"}, el("summary", {text: "Tablo olarak göster"}), table));
}

/** The rows of the 5 primary metrics of one module; each on its own scale (MI on its 0–100 scale). */
function metricRows(before, after, worse = []) {
  return METRICS.map((metric) => {
    const a = before ? before[metric.key] : null, b = after ? after[metric.key] : null;
    const change = compare(metric, a, b);
    const kind = worse.includes(metric.key) ? "worse" : change ? change.kind : null;
    const max = metric.key === "mi_weighted" ? 100 : Math.max(isNumber(a) ? a : 0, isNumber(b) ? b : 0) * 1.08;
    return {label: metric.name, sub: `${metric.higherIsBetter ? "yüksek" : "düşük"} daha iyi`, before: a, after: b, max, metric, kind};
  });
}

/** The rows of the smells by type, one shared scale; a type only before or only after counts 0 on the other side. */
function smellRows(before, after) {
  const a = before && typeof before === "object" ? before : {}, b = after && typeof after === "object" ? after : {};
  const ids = [...new Set([...Object.keys(a), ...Object.keys(b)])];
  const max = Math.max(1, ...ids.map((id) => Math.max(a[id] || 0, b[id] || 0)));
  const integer = {integer: true, threshold: 1};
  return ids.map((id) => {
    const x = a[id] || 0, y = b[id] || 0;
    return {label: SMELL_NAME_TR[id] || id, sub: id, before: x, after: y, max, metric: integer,
            kind: y < x ? "better" : y > x ? "worse" : "same"};
  }).sort((p, q) => q.before - p.before || q.after - p.after);
}

/** The charts of one accepted module (app.js, renderModule). */
function renderModuleCharts(module, worse) {
  if (!module.before || !module.after) return null;
  const charts = [dumbbell(metricRows(module.before, module.after, worse),
    {title: "5 ana metrik: önce → sonra", note: "Her satır kendi ölçeğinde; bakım kolaylığı 0–100.", columns: ["Metrik", "Önce", "Sonra", "Fark", "Sonuç"]})];
  const smells = smellRows(module.smells_before, module.smells_after);
  if (smells.length) {
    charts.push(dumbbell(smells, {title: "Kod kokuları, türe göre", note: "Bütün satırlar aynı ölçekte.",
                                  columns: ["Koku", "Önce", "Sonra", "Fark", "Sonuç"]}));
  }
  return el("details", {class: "charts", open: true}, el("summary", {text: "Grafikler"}), el("div", {class: "chart-grid"}, charts));
}

/** A project run: the chosen metric per module, and the smells of all accepted modules by type (project.js). */
function renderProjectCharts(run) {
  const modules = (run.modules || []).filter((m) => m.outcome === "accepted" && m.before && m.after);
  if (!modules.length) return null;
  const holder = el("div", {class: "chart-slot"});
  const draw = (metric) => {
    const values = modules.flatMap((m) => [m.before[metric.key], m.after[metric.key]]).filter(isNumber);
    const max = metric.key === "mi_weighted" ? 100 : Math.max(0, ...values) * 1.08;
    const rows = modules.map((m) => {
      const change = compare(metric, m.before[metric.key], m.after[metric.key]);
      const worse = Array.isArray(m.worse_metrics) && m.worse_metrics.includes(metric.key);
      return {label: m.module, sub: m.path || "", before: m.before[metric.key], after: m.after[metric.key], max, metric,
              kind: worse ? "worse" : change ? change.kind : null};
    });
    holder.replaceChildren(dumbbell(rows, {title: `${metric.name}, modül başına`,
      note: `${metric.higherIsBetter ? "Yüksek" : "Düşük"} daha iyi; bütün modüller aynı ölçekte.`, columns: ["Modül", "Önce", "Sonra", "Fark", "Sonuç"]}));
  };
  const picker = metricPicker(draw);
  const smellsBefore = {}, smellsAfter = {};
  for (const m of modules) {
    for (const [id, n] of Object.entries(m.smells_before || {})) smellsBefore[id] = (smellsBefore[id] || 0) + n;
    for (const [id, n] of Object.entries(m.smells_after || {})) smellsAfter[id] = (smellsAfter[id] || 0) + n;
  }
  const smells = smellRows(smellsBefore, smellsAfter);
  return el("details", {class: "panel charts", open: true},
    el("summary", {text: `Grafikler · ${APPROACH_TEXT[run.approach] || run.approach}`}),
    picker,
    el("div", {class: "chart-grid"}, holder,
       smells.length ? dumbbell(smells, {title: "Kod kokuları, türe göre (kabul edilen modüller)", note: "Bütün satırlar aynı ölçekte.",
                                         columns: ["Koku", "Önce", "Sonra", "Fark", "Sonuç"]}) : null));
}

/** The five metrics as radio buttons above a chart; draw(metric) runs now for the first and on every choice. */
function metricPicker(draw) {
  const picker = el("div", {class: "segmented chart-picker", role: "radiogroup", "aria-label": "Metrik"},
    METRICS.map((metric, i) => {
      const button = el("button", {type: "button", role: "radio", "aria-checked": String(i === 0), text: metric.name});
      button.addEventListener("click", () => {
        for (const b of picker.children) b.setAttribute("aria-checked", String(b === button));
        draw(metric);
      });
      return button;
    }));
  draw(METRICS[0]);
  return picker;
}

/** A comparison of one module (compare.js, renderCompare): the chosen metric per approach, all on one scale; the
    before value is the same original code for all three. entries: [{approach, module}]. */
function renderCompareCharts(entries) {
  const done = entries.filter((e) => e.module && e.module.outcome === "accepted" && e.module.before && e.module.after);
  if (!done.length) return null;
  const holder = el("div", {class: "chart-slot"});
  const draw = (metric) => {
    const values = done.flatMap((e) => [e.module.before[metric.key], e.module.after[metric.key]]).filter(isNumber);
    const max = metric.key === "mi_weighted" ? 100 : Math.max(0, ...values) * 1.08;
    const rows = done.map(({approach, module}) => {
      const change = compare(metric, module.before[metric.key], module.after[metric.key]);
      const worse = Array.isArray(module.worse_metrics) && module.worse_metrics.includes(metric.key);
      return {label: APPROACH_TEXT[approach] || approach, sub: APPROACH_TECH[approach] || "", before: module.before[metric.key],
              after: module.after[metric.key], max, metric, kind: worse ? "worse" : change ? change.kind : null};
    });
    holder.replaceChildren(dumbbell(rows, {title: `${metric.name}, yönteme göre`,
      note: `${metric.higherIsBetter ? "Yüksek" : "Düşük"} daha iyi; üç yöntem aynı ölçekte, önce değeri aynı kod.`,
      columns: ["Yöntem", "Önce", "Sonra", "Fark", "Sonuç"]}));
  };
  const picker = metricPicker(draw);
  return el("details", {class: "charts", open: true}, el("summary", {text: "Grafik: yöntemler"}), picker, holder);
}
