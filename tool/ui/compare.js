"use strict";
/* Stage 2 (Week 8): comparing the three approaches on one file. Loaded after app.js and uses its helpers.
   A compare job (mode "compare", docs/tool-api.md 2.2) runs Single, Iterative and Multi-Agent with the same generated
   tests; its events carry `approach`, and every approach ends with `run_done` (section 4). The progress screen shows a
   lane per approach, the result screen three cards side by side; a card opens that approach's result in the Stage 1
   view (renderModule, with its diff). */

// Multi-Agent's added RunResult field (tool/refactor/runresult.py, multiagent_of; light mode only)
const VERDICT_TEXT = {APPROVE: "onay", REJECT: "ret", "?": "belirsiz"};
const FINDINGS_TEXT = {evaluation: "değerlendirme bulguları", measurement: "ölçüm bulguları"};

function isCompareJob(job) {
  return Boolean(job) && job.mode === "compare";
}

// ---------------------------------------------------------------- the choice (input and evaluation screens)

/** The input screen's switch "Tek yöntem / Üç yöntemi karşılaştır" (radio #compare) and the evaluation screen's box
    (.compare-toggle) show one setting. */
function compareChosen() {
  return $("compare").checked;
}

/** "Tek seferde (Single) · Dengeli (Sonnet)" or "Üç yöntem · Dengeli (Sonnet)" on the evaluation screen. */
function showChoice() {
  const model = MODEL_TEXT[selected("model")];
  const compared = compareChosen();
  $("eval-choice").textContent = compared ? `Üç yöntem · ${model}` : `${approachLabel(selected("approach"))} · ${model}`;
  $("refactor").textContent = compared ? "Karşılaştırmayı başlat" : "Refactor et";
  $("approach-note").hidden = !compared;
  $("approach-group").disabled = compared; // the approach is not used in a comparison; its value is kept
}

function setCompare(checked) {
  for (const toggle of document.querySelectorAll(".compare-toggle")) toggle.checked = checked;
  $("compare").checked = checked;
  $("mode-quick").checked = !checked;
  showChoice();
}

// ---------------------------------------------------------------- progress: a lane per approach

function laneOf(approach) {
  const lanes = state.progress.lanes;
  if (!lanes[approach]) {
    lanes[approach] = {step: null, attempt: 1, module: null, outcome: null, finished: null, reviewed: false, returned: false};
  }
  return lanes[approach];
}

/** Called by app.js for every event of the stream, before its own handler. */
function trackLane(name, data) {
  if (!isCompareJob(state.job) || !state.progress || typeof data.approach !== "string") return;
  trackEvent(laneOf(data.approach), name, data);
}

/** The middle step of the shared list: how many approaches are finished. */
function compareSummaryStep(finished) {
  const approaches = approachesOf(state.job);
  const done = approaches.filter((a) => state.progress.lanes[a] && state.progress.lanes[a].finished).length;
  const started = approaches.some((a) => state.progress.lanes[a] && state.progress.lanes[a].step);
  return {label: "Üç yöntem", state: finished || done === approaches.length ? "done" : started ? "active" : "pending",
          detail: `${done} / ${approaches.length} bitti · aynı testler`, about: STEP_ABOUT.compare};
}

function renderLanes(finished) {
  const approaches = [...new Set([...approachesOf(state.job), ...Object.keys(state.progress.lanes)])];
  $("lanes").replaceChildren(...approaches.map((approach) => {
    const lane = laneOf(approach);
    if (isProjectJob(state.job)) return projectLane(approach, lane, finished); // project.js: a row per module
    const ended = lane.finished || finished;
    const steps = approachSteps(lane, ended, approach);
    steps.push({label: "Bitti", state: lane.finished === "done" ? "done" : lane.finished ? "error" : finished ? "error" : "pending",
                detail: lane.finished ? (lane.finished === "done" ? "" : STATUS_TEXT[lane.finished] || lane.finished)
                  : finished ? "iş durdu" : ""});
    if (ended) {
      for (const item of steps) if (item.state === "active") item.state = "done";
    }
    const list = el("ol", {class: "steps", "aria-label": `${APPROACH_TEXT[approach] || approach}: adımlar`});
    renderStepList(list, steps, {about: false}); // the shared list above explains the steps
    return el("section", {class: "panel lane", "aria-label": approachLabel(approach)},
      el("div", {class: "lane-head"}, approachHeading("h3", approach), laneBadge(lane, finished)),
      list, lanePreview(approach)); // preview.js
  }));
}

function laneBadge(lane, finished) {
  if (lane.finished === "done" && lane.outcome) {
    return el("span", {class: `badge ${lane.outcome === "accepted" ? "good" : "bad"}`, text: OUTCOME_TEXT[lane.outcome] || lane.outcome});
  }
  if (lane.finished) return el("span", {class: `badge ${lane.finished === "done" ? "good" : "bad"}`, text: STATUS_TEXT[lane.finished] || lane.finished});
  if (finished) return el("span", {class: "badge bad", text: "durdu"});
  return el("span", {class: "badge", text: lane.step ? "sürüyor" : "sırada"});
}

// ---------------------------------------------------------------- result: three cards side by side

/** The values compared across the cards: the 5 metrics after the change, the time and the cost. Lower is better
    except MI; values closer than the metric's D20 threshold count as equal (ADR 003). */
const CARD_VALUES = [
  ...METRICS.map((metric) => ({key: metric.key, metric, get: (entry) => entry.module && entry.module.after ? entry.module.after[metric.key] : null})),
  {key: "seconds", metric: {higherIsBetter: false, threshold: 0}, get: (entry) => secondsOf(entry)},
  {key: "usd", metric: {higherIsBetter: false, threshold: 0}, get: (entry) => costOf(entry).usd},
];

// One module of a zip (entry.project): its own time and cost only; the run's are those of all its modules.
// The time is compared without the wait for the generated tests: a compare job makes the tests once, in its first
// approach, so only that one waits (first real compare, 15 Dec: Single 2:08 of which 1:20 was the wait, and the
// faster Iterative got "en iyi"). The wait is shown on the card on its own (testWaitOf).
function secondsOf(entry) {
  const own = entry.module && entry.module.seconds;
  if (own && isNumber(own.total)) return Math.max(0, own.total - testWaitOf(entry));
  return !entry.project && entry.run && isNumber(entry.run.seconds) ? entry.run.seconds : null;
}

function testWaitOf(entry) {
  const own = entry.module && entry.module.seconds;
  return own && isNumber(own.waiting_tests) && own.waiting_tests > 0 ? own.waiting_tests : 0;
}

function costOf(entry) {
  const cost = entry.project ? entry.module && entry.module.cost : (entry.run && entry.run.cost) || (entry.module && entry.module.cost);
  return cost && typeof cost === "object" ? cost : {};
}

/** Per value, the approaches with the best value; only accepted single-module results on which generated tests ran
    take part (0 of 0 and no_tests do not: app.js, testsRan), at least two must have the value, and a value all of
    them share is no "best". */
function bestValues(entries) {
  const best = {};
  const eligible = entries.filter((e) => e.module && e.module.outcome === "accepted" && testsRan(e.module));
  for (const value of CARD_VALUES) {
    const values = eligible.map((e) => ({approach: e.approach, v: value.get(e)})).filter((x) => isNumber(x.v));
    if (values.length < 2) continue;
    const sign = value.metric.higherIsBetter ? -1 : 1; // smaller is better after the sign
    const top = Math.min(...values.map((x) => sign * x.v));
    const winners = values.filter((x) => sign * x.v - top <= value.metric.threshold - 1e-9 || sign * x.v === top);
    if (winners.length < values.length) best[value.key] = new Set(winners.map((x) => x.approach));
  }
  return best;
}

/** The three cards; `only` ({module, path}, project.js): the cards of one module of a zip. Returns a function that
    opens the card of an approach. */
function renderCompare(job, container, original, only = null) {
  const runs = Array.isArray(job.runs) ? job.runs : [];
  const approaches = [...new Set([...approachesOf(job), ...runs.map((run) => run.approach).filter(Boolean)])];
  const entries = approaches.map((approach) => {
    const run = runs.find((r) => r.approach === approach) || null;
    let modules = run && Array.isArray(run.modules) ? run.modules : [];
    if (only) modules = modules.filter((m) => m.module === only.module).map((m) => (only.path ? {...m, path: only.path} : m));
    return {approach, run, modules, module: modules.length === 1 ? modules[0] : null, project: Boolean(only)};
  });
  const best = bestValues(entries);
  const detail = el("div", {class: "compare-detail", "aria-live": "polite"},
    el("p", {class: "empty", text: "Farkı ve ayrıntıları görmek için bir kart seçin."}));
  const cards = el("div", {class: "compare-cards"});
  const open = (entry) => {
    for (const card of cards.querySelectorAll(".compare-card")) {
      const chosen = card.dataset.approach === entry.approach;
      card.classList.toggle("is-selected", chosen);
      card.querySelector(".card-open").setAttribute("aria-pressed", String(chosen));
    }
    disposeEditors(); // one diff editor at a time
    detail.replaceChildren(approachHeading("h3", entry.approach));
    detail.firstChild.classList.add("run-title");
    if (!entry.modules.length) detail.append(el("p", {class: "empty", text: "Sonuç yok."}));
    for (const module of entry.modules) {
      detail.append(renderModule(job, entry.run, module, entry.modules.length === 1 ? original : null));
    }
    const notes = entry.run ? renderRunNotes(entry.run) : null;
    if (notes) detail.append(notes);
    detail.scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start"});
  };
  for (const entry of entries) cards.append(compareCard(job, entry, best, () => open(entry)));
  container.append(
    el("p", {class: "muted", text: (only ? "" : "Aynı kod, aynı model, aynı testler; testler bir kez üretilir, süreler bu bekleme olmadan karşılaştırılır. ") + "Her satırın en iyi değeri işaretli" +
      (entries.some((e) => e.module && e.module.outcome === "accepted" && !testsRan(e.module))
        ? "; testi koşulmayan sonuç sayılmaz." : ".")}),
    cards);
  const charts = renderCompareCharts(entries); // charts.js (#298)
  if (charts) container.append(charts);
  container.append(detail);
  return (approach) => {
    const entry = entries.find((e) => e.approach === approach);
    if (entry && entry.modules.length) open(entry);
  };
}

function compareCard(job, entry, best, open) {
  const {approach, run, module} = entry;
  const card = el("article", {class: "panel compare-card", "data-approach": approach, "aria-label": approachLabel(approach)});
  const outcome = module ? module.outcome : null;
  const badge = module
    ? el("span", {class: `badge ${outcome === "accepted" ? "good" : outcome ? "bad" : ""}`, text: OUTCOME_TEXT[outcome] || outcome || "—"})
    : el("span", {class: `badge ${run && run.status === "done" ? "" : "bad"}`,
                  text: run ? STATUS_TEXT[run.status] || run.status || "—" : "Sonuç yok"});
  card.append(el("div", {class: "card-head"}, approachHeading("h3", approach), badge));

  if (!run) {
    card.append(el("p", {class: "empty", text: job.status === "done" ? "Sonuç gelmedi." : "İş bu yöntem bitmeden durdu."}));
  } else if (!module && entry.project) {
    card.append(el("p", {class: "empty", text: "Bu modülün sonucu yok."}));
  } else if (!module) {
    // several modules (a project): their outcomes; the values are compared per file, not here
    card.append(el("ul", {class: "plain"}, entry.modules.map((m) =>
      el("li", null, el("code", {text: m.path || m.module || "?"}), ` · ${OUTCOME_TEXT[m.outcome] || m.outcome || "—"}`))));
  } else {
    if (isNumber(module.attempts)) card.append(el("p", {class: "muted small", text: `Deneme ${module.attempts} / 3`}));
    if (outcome === "accepted" && !testsRan(module)) { // app.js: 0 of 0 and the warning no_tests are no test run
      card.append(el("p", {class: "banner warn small", text: "Test koşulmadı: davranış testlerle kontrol edilmedi."}));
    }
    if (outcome === "accepted") card.append(cardMetrics(module, approach, best));
    else {
      card.append(el("p", {class: "banner bad small",
        text: REASON_TEXT[module.reason] || (module.reason ? `Neden: ${module.reason}` : "Neden bildirilmedi.")}));
    }
  }
  if (run) card.append(cardFacts(entry, best));
  const reviewer = module && module.multiagent && typeof module.multiagent === "object" ? cardReviewer(module.multiagent) : null;
  if (reviewer) card.append(reviewer);

  const button = el("button", {type: "button", class: "card-open", "aria-pressed": "false",
                               disabled: !entry.modules.length, text: "Ayrıntıyı göster"});
  button.addEventListener("click", open);
  card.append(button);
  // the whole card answers a mouse click; the button is the keyboard's way
  card.addEventListener("click", (event) => {
    if (entry.modules.length && !event.target.closest("button, a, summary")) open();
  });
  return card;
}

function bestMark(best, key, approach) {
  return best[key] && best[key].has(approach) ? el("span", {class: "best", text: "en iyi"}) : null;
}

function cardMetrics(module, approach, best) {
  const worse = Array.isArray(module.worse_metrics) ? module.worse_metrics : [];
  const rows = METRICS.map((metric) => {
    const a = module.before ? module.before[metric.key] : null, b = module.after ? module.after[metric.key] : null;
    const change = compare(metric, a, b); // the Stage 1 rule: D20 thresholds, MI higher is better
    const kind = worse.includes(metric.key) ? "worse" : change ? change.kind : null;
    const verdict = {better: "iyileşti", worse: "kötüleşti", same: "değişmedi"}[kind] || "";
    const isBest = best[metric.key] && best[metric.key].has(approach);
    return el("tr", {class: [kind && `is-${kind}`, isBest && "is-best"].filter(Boolean).join(" ") || null},
      el("th", {scope: "row", text: metric.name}),
      el("td", {class: "pair"}, el("span", {class: "before", text: number(a, metric)}), " → ",
         el("strong", {text: number(b, metric)}), bestMark(best, metric.key, approach)),
      el("td", {class: "delta", title: change ? `fark ${signed(change.delta, metric)}` : null},
         change ? changeText(metric, a, b, true) : "—", // metrics.js: −%53, the raw difference in the title
         verdict ? el("span", {class: "visually-hidden", text: ` ${verdict}`}) : null));
  });
  return el("table", {class: "card-metrics"},
    el("caption", {class: "visually-hidden", text: "Metrikler: önce → sonra"}), el("tbody", null, rows));
}

function cardFacts(entry, best) {
  const {approach, module} = entry;
  const items = [];
  if (module && module.outcome !== "accepted" && !stopperRan(module)) {
    items.push(["Kontrol", el("span", {class: "muted", text: "hiçbir deneme ulaşmadı"})]);
  } else if (module) {
    // as the Stage 1 card: a module that was not accepted shows its last attempt, never in green
    const last = module.outcome !== "accepted";
    const run = module.tests_run || {};
    const counts = `${INTEGER.format(run.passed || 0)} geçti · ${INTEGER.format(run.failed || 0)} kaldı`;
    items.push([last ? "Testler (son deneme)" : "Testler", testsRan(module)
      ? el("span", {class: run.failed ? "bad-text" : last ? null : "good-text", text: counts})
      : el("span", {class: "warn-text", text: "koşulmadı"})]);
    const check = module.signature_check;
    const changed = check && Array.isArray(check.changed) ? check.changed : [];
    items.push([last ? "İmza (son deneme)" : "İmza", !check ? el("span", {class: "muted", text: "bilgi yok"})
      : check.ok && !changed.length ? el("span", {class: last ? null : "good-text", text: "korundu"})
      : el("span", {class: "bad-text", text: `değişti (${changed.length})`})]);
  }
  const seconds = secondsOf(entry), cost = costOf(entry), waited = testWaitOf(entry);
  items.push(["Süre", el("span", null, duration(seconds), bestMark(best, "seconds", approach),
    waited ? el("span", {class: "muted", text: ` · ayrıca ${duration(waited)} test üretimi bekledi`}) : null)]);
  items.push(["Maliyet (tahmini)", el("span", null, isNumber(cost.usd) ? USD.format(cost.usd) : "—", bestMark(best, "usd", approach))]);
  return el("dl", {class: "card-facts"}, items.flatMap(([term, value]) => [el("dt", {text: term}), el("dd", null, value)]));
}

/** The Reviewer of Multi-Agent's light mode, when the engine sends the added field `multiagent`. */
function cardReviewer(info) {
  const parts = [];
  if (isNumber(info.returns)) parts.push(info.returns ? `${info.returns} kez geri gönderdi` : "geri göndermedi");
  const verdicts = Array.isArray(info.verdicts) ? info.verdicts : [];
  if (verdicts.length) parts.push(`kararlar: ${verdicts.map((v) => VERDICT_TEXT[v] || (v == null ? "cevap yok" : String(v))).join(" → ")}`);
  if (info.stopped_at_cap) parts.push("ikinci geri göndermede durduruldu");
  if (isNumber(info.kept_round)) parts.push(`tutulan tur ${info.kept_round}`);
  if (typeof info.findings === "string") parts.push(FINDINGS_TEXT[info.findings] || info.findings);
  return parts.length ? el("p", {class: "muted small reviewer", text: `İnceleme: ${parts.join(" · ")}`}) : null;
}

// ---------------------------------------------------------------- wiring

document.addEventListener("DOMContentLoaded", () => {
  for (const toggle of document.querySelectorAll(".compare-toggle")) {
    toggle.addEventListener("change", () => setCompare(toggle.checked));
  }
  for (const input of document.querySelectorAll('input[name="mode"]')) {
    input.addEventListener("change", () => setCompare(compareChosen()));
  }
  for (const input of document.querySelectorAll('input[name="approach"], input[name="model"]')) {
    input.addEventListener("change", showChoice);
  }
  setCompare($("compare").checked); // a box the browser restored (Firefox) also sets the other one and the button
});
