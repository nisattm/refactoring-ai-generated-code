"use strict";
/* The functions behind the means (#298; the professor, 21 December 2026: "what does 'the mean complexity fell by 6'
   mean?"). A mean falls also when a long function is split into small parts, so the card shows the functions
   themselves: the most problematic one before and after, what it was split into, the most improved ones, and how many
   functions are simple or complex before and after.

   Data: RunResult.comparison (docs/tool-api.md 3.4.2), İlay's tool/analyzer/compare.py (#293) on the engine's two
   measurements, added by the service at the end of each run (#291); a job of an older service has none and shows
   no card. Loaded after metrics.js and work.js; uses app.js (el, isNumber, INTEGER),
   metrics.js (gradeOf) and work.js (info). */

const FN_TOP = 5; // rows of the table, as many as compare.py gives (MOST_IMPROVED)

const FN_INFO = "Analizci her fonksiyonu ayrı ölçer (#293). Karar yolu: fonksiyonun bütün yollarını sınamak için " +
  "gereken en az test sayısı. Okuma zorluğu: koşullar iç içe geçtikçe artar. Bir fonksiyon parçalara bölününce " +
  "parçaları da burada kendi değerleriyle görünür.";

/** "45 → 19", or the one value when there is no other. */
function fnPair(a, b) {
  const text = (v) => (isNumber(v) ? INTEGER.format(v) : "—");
  return `${text(a)} → ${text(b)}`;
}

/** A function's name that a narrow column breaks after "_" or "." (validate_ / order), never inside a word. */
function fnCode(name) {
  const pieces = String(name || "").split(/(?<=[^_.][_.])(?=[^_.])/);   // _parse_ / row, __init__ whole
  return el("code", null, pieces.flatMap((piece, i) => (i ? [el("wbr"), piece] : [piece])));
}

function fnName(change, project) {
  return el("span", {class: "fn-name"},
    fnCode(change.unit),
    project && change.module ? el("span", {class: "muted small fn-module", "data-no-i18n": "", text: change.module}) : null);
}

/** The new functions a function was split into, each with its own decision paths. */
function fnParts(parts, long) {
  if (!Array.isArray(parts) || !parts.length) return null;
  return el("span", {class: "fn-parts"}, parts.map((p, i) => el("span", {class: "fn-part"},
    fnCode(p.unit), " ", el("span", {class: "muted", text: long ? `(karar yolu ${INTEGER.format(p.cc)})` : `(${INTEGER.format(p.cc)})`}),
    i < parts.length - 1 ? ", " : "")));
}

/** The most problematic function of the sent code, before and after. */
function fnLead(worst, project) {
  if (!worst || !worst.before || !worst.after) return null;
  const b = worst.before, a = worst.after;
  const row = (name, x, y) => el("li", null, el("span", {class: "muted", text: name}), " ", el("strong", {text: fnPair(x, y)}));
  const parts = fnParts(worst.split_into, true);
  return el("div", {class: "fn-lead"},
    el("p", {class: "fn-lead-title"}, el("span", {text: "En sorunlu fonksiyon"}), " ", fnName(worst, project)),
    el("ul", {class: "fn-lead-values"},
      row("Karar yolu", b.cc, a.cc), row("Okuma zorluğu", b.cognitive, a.cognitive), row("Satır", b.lines, a.lines)),
    isNumber(b.cc) && isNumber(a.cc) && a.cc !== b.cc
      ? el("p", {class: "fn-tests", text: `Bu fonksiyonun bütün yollarını sınamak için en az ${INTEGER.format(b.cc)} test gerekiyordu; şimdi ${INTEGER.format(a.cc)}.`})
      : null,
    parts ? el("p", {class: "fn-split"}, el("span", {text: `${INTEGER.format(worst.split_into.length)} yardımcı fonksiyona bölündü:`}), " ", parts) : null);
}

function fnFacts(f) {
  const c = f.counts || {}, h = f.highest || {};
  const fact = (name, value, kind) => el("div", {class: `fn-fact ${kind || ""}`},
    el("span", {class: "fn-fact-name", text: name}), el("span", {class: "fn-fact-value", text: value}));
  return el("div", {class: "fn-facts"},
    fact("Fonksiyon sayısı", fnPair(c.before, c.after)),
    fact("İyileşen", isNumber(c.improved) ? INTEGER.format(c.improved) : "—", c.improved ? "is-better" : ""),
    fact("Kötüleşen", isNumber(c.worse) ? INTEGER.format(c.worse) : "—", c.worse ? "is-worse" : ""),
    fact("En yüksek karar yolu", fnPair(h.before && h.before.cc, h.after && h.after.cc)));
}

function fnTable(title, rows, project) {
  if (!rows.length) return null;
  const head = ["Fonksiyon", "Karar yolu", "Okuma zorluğu", "Satır", "Bölündüğü parçalar"];
  return el("div", {class: "fn-table-wrap"},
    el("h4", {text: title}),
    el("table", {class: "fn-table"},
      el("thead", null, el("tr", null, head.map((text) => el("th", {scope: "col", text})))),
      el("tbody", null, rows.map((r) => el("tr", {class: `s-${r.status}`},
        el("th", {scope: "row"}, fnName(r, project)),
        el("td", {class: "num", "data-label": "Karar yolu", text: fnPair(r.before && r.before.cc, r.after && r.after.cc)}),
        el("td", {class: "num", "data-label": "Okuma zorluğu", text: fnPair(r.before && r.before.cognitive, r.after && r.after.cognitive)}),
        el("td", {class: "num", "data-label": "Satır", text: fnPair(r.before && r.before.lines, r.after && r.after.lines)}),
        el("td", {"data-label": "Bölündüğü parçalar"}, fnParts(r.split_into, false) || el("span", {class: "muted", text: "—"})))))));
}

/** How many functions are simple, moderate, complex or very complex (decision paths), before and after: the bars
    of a group share one scale with all the others. */
function fnDistribution(groups) {
  if (!Array.isArray(groups) || !groups.length) return null;
  const max = Math.max(1, ...groups.flatMap((g) => [g.before || 0, g.after || 0]));
  const bar = (value, side) => el("span", {class: "fn-bar-line"},
    el("span", {class: `fn-bar ${side}`, style: `width: ${((value || 0) / max) * 100}%`}),
    el("span", {class: "fn-bar-value", text: INTEGER.format(value || 0)}));
  return el("div", {class: "fn-dist"},
    el("h4", {text: "Karar yoluna göre fonksiyon sayısı"}),
    el("div", {class: "chart-legend"},
      el("span", null, el("span", {class: "dumbbell-dot before key"}), "önce"),
      el("span", null, el("span", {class: "dumbbell-dot after key"}), "sonra")),
    el("ul", {class: "fn-dist-rows"}, groups.map((g) => {
      const from = Math.max(1, g.from || 0);
      const grade = gradeOf("mean_cc", from); // metrics.js: the same names as the metric card
      return el("li", {class: "fn-dist-row"},
        el("span", {class: "fn-dist-label"},
          el("span", {class: "fn-dist-range", text: g.to == null ? `${from}+` : `${from}–${g.to}`}),
          el("span", {class: "muted", text: grade ? grade[2] : ""})),
        el("span", {class: "fn-dist-bars"}, bar(g.before, "before"), bar(g.after, "after")));
    })));
}

/** The card, or null without data. project: the module of each function is shown. */
function renderFunctionCard(comparison, {project = false} = {}) {
  const f = comparison && comparison.functions;
  if (!f || !f.counts) return null;
  const c = f.counts;
  const improved = (f.most_improved || []).slice(0, FN_TOP);
  const worse = (f.changes || []).filter((x) => x.status === "worse")
    .sort((x, y) => ((y.after || {}).problem_score || 0) - ((x.after || {}).problem_score || 0)).slice(0, FN_TOP);
  return el("section", {class: "panel fn-card", "aria-label": "Fonksiyonlar: önce → sonra"},
    el("div", {class: "panel-head"},
      el("h3", null, el("span", {text: "Fonksiyonlar: önce → sonra"}), info(FN_INFO)),
      el("span", {class: "muted small", text: "Ortalamaların arkasındaki fonksiyonlar tek tek"})),
    fnLead(f.worst_before, project),
    fnFacts(f),
    c.added ? el("p", {class: "fn-note", text: `${INTEGER.format(c.added)} yeni fonksiyon var: uzun fonksiyonlar parçalara bölündü. Ortalama bu yüzden de düşer; asıl değişim en sorunlu fonksiyonlarda ve aşağıdaki dağılımda görünür.`}) : null,
    el("div", {class: "fn-grid"},
      el("div", null, fnTable("En çok iyileşen fonksiyonlar", improved, project), fnTable("Kötüleşen fonksiyonlar", worse, project)),
      fnDistribution(f.distribution && f.distribution.cc)));
}

/** A comparison (compare.js, project.js): one card, with the approach to show chosen above it. */
function renderFunctionCards(runs, {project = false} = {}) {
  const withData = (runs || []).filter((run) => run.comparison && run.comparison.functions);
  if (!withData.length) return null;
  if (withData.length === 1) return renderFunctionCard(withData[0].comparison, {project});
  const holder = el("div", {class: "fn-slot"});
  const picker = el("div", {class: "segmented chart-picker fn-picker", role: "radiogroup", "aria-label": "Yöntem"},
    withData.map((run, i) => {
      const button = el("button", {type: "button", role: "radio", "aria-checked": String(i === 0),
                                   text: APPROACH_TEXT[run.approach] || run.approach});
      button.addEventListener("click", () => {
        for (const b of picker.children) b.setAttribute("aria-checked", String(b === button));
        holder.replaceChildren(renderFunctionCard(run.comparison, {project}));
      });
      return button;
    }));
  holder.append(renderFunctionCard(withData[0].comparison, {project}));
  return el("div", {class: "fn-compare"}, picker, holder);
}
