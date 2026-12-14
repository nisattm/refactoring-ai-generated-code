"use strict";
/* Stage 2 (Week 8): "ön sonuç", the diff of an attempt as soon as Claude's call ends, while the generated tests and
   the stopper still run (Stage 0, gradebook.py with Sonnet: the refactor about 1 min of 5, waiting for the generated
   tests 3.5 to 4 min). Loaded after app.js and uses its helpers. A preview is never shown as a result: it is amber
   and says it is not verified until the stopper decides; the result itself still comes from module_done and
   GET /api/jobs/{id}.

   Events: the final shape is not agreed yet (Işıl and Fatima); the engine does not write them yet. Accepted, as the
   union of both proposals:
     candidate          {approach, module, attempt, diff, after}: Işıl's (docs/tool-api.md on fix/tool-quota-resume),
                        after = the 5 metrics or null; a later candidate of the same module replaces it
                        + optional (Fatima's): round (null or missing: Single), lines_changed: {added, removed},
                        signature_check: {ok, changed}, before, warnings
     candidate_metrics  {approach, module, attempt, round, before, after, warnings?}: Fatima's, about 10 s later
   A candidate of the same approach, module, attempt and round with the same diff, or with none, completes the
   preview on the screen (metrics coming as a second candidate with `after` filled); a different diff replaces it.
   A `retry` step of the same module means the stopper rejected the candidate. Only previewEventOf() knows the
   shapes. Without these events nothing changes on the screen.

   A candidate is never shown as accepted and never in green, not even after module_done: Iterative keeps the last
   round that passed (not always the last candidate) and Multi-Agent may keep an earlier round, so the accepted code
   is only the one of the result screen. When the stopper has decided, the preview gives way to a neutral line. */

const PREVIEW_TEXT = {
  pending: "Ön sonuç · doğrulanmadı, testler sürüyor",
  signature: "Ön sonuç · imzalar değişti, kabul edilmeyecek",
  rejected: "Testlerden geçmedi, geri alındı",
  rejectedSignature: "İmzalar değiştiği için geri alındı",
  decided: "Bu tur kontrol edildi; tutulan tur sonuçta görünür",
  accepted: "Modül kabul edildi; kabul edilen kod sonuç ekranında",
  unchanged: "Kod değiştirilmedi",
  failed: "Modül refactor edilemedi",
  stopped: "İş durdu; ön sonuç doğrulanmadı",
};
// never "good": a preview is not a result (neutral = the plain banner)
const PREVIEW_KIND = {pending: "warn", signature: "bad", rejected: "bad", rejectedSignature: "bad", decided: "",
                      accepted: "", unchanged: "", failed: "", stopped: "bad"};
const PREVIEW_FINAL = ["accepted", "unchanged", "failed"]; // the result has come: only the label stays

/** {kind: "candidate" | "metrics", ...} for a preview event, else null. The one place that knows the shapes. A
    field that is missing or of the wrong type is null; a candidate without a diff only completes an earlier one. */
function previewEventOf(name, data) {
  if (name !== "candidate" && name !== "candidate_metrics") return null;
  const object = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value : null);
  const event = {
    kind: name === "candidate" ? "candidate" : "metrics",
    approach: typeof data.approach === "string" ? data.approach : null,
    module: typeof data.module === "string" ? data.module : null,
    attempt: isNumber(data.attempt) ? data.attempt : null,
    round: isNumber(data.round) ? data.round : null, // missing: Single
    before: object(data.before),
    after: object(data.after),
    warnings: Array.isArray(data.warnings) ? data.warnings : [],
  };
  if (name === "candidate") {
    event.diff = typeof data.diff === "string" && data.diff.trim() ? data.diff : null;
    event.lines = object(data.lines_changed);
    event.signature = object(data.signature_check);
  }
  return event;
}

/** The metrics of an event, or null; "before" falls back to the evaluation's metrics of the same code. */
function metricsOf(event) {
  if (!event.after) return null;
  const submission = state.submission && state.job && state.submission.submission_id === state.job.submission_id ? state.submission : null;
  // in a zip the evaluation's metrics are the whole project's: only the module's own (modules[].metrics) fit
  const own = submission && isProjectJob(state.job)
    ? (modulesOf(submission).find((m) => m.name === event.module) || {}).metrics : submission && submission.metrics;
  const before = event.before || (own && typeof own === "object" ? own : null);
  return {before, after: event.after, warnings: event.warnings};
}

/** Called by app.js for every event before anything else; true when the event was a preview event and needs
    nothing more. Other events of the same approach and module move the preview's label on. */
function takePreview(name, data) {
  const progress = state.progress;
  if (!progress) return false;
  const previews = progress.previews || (progress.previews = {});
  const event = previewEventOf(name, data);
  if (event) {
    const key = previewKey(event.approach, event.module);
    const shown = previews[key];
    const same = shown && shown.module === event.module && shown.attempt === event.attempt && shown.round === event.round;
    const sameCode = same && (event.kind === "metrics" || !event.diff || event.diff === shown.diff);
    if (sameCode) { // completes the preview on the screen: metrics, line counts, signature check
      if (event.kind === "candidate") {
        shown.lines = event.lines || shown.lines;
        if (event.signature) {
          shown.signature = event.signature;
          if (shown.verdict === "pending" && event.signature.ok === false) shown.verdict = "signature";
        }
      }
      shown.metrics = metricsOf(event) || shown.metrics;
      if (shown.node) paintPreview(shown);
      return true;
    }
    if (event.kind === "metrics" || !event.diff) return true; // for a candidate no longer on the screen: dropped
    const verdict = event.signature && event.signature.ok === false ? "signature" : "pending";
    // a new candidate replaces the last one; stopperSeen: a stopper step of this candidate came
    previews[key] = {...event, verdict, metrics: metricsOf(event), node: null, stopperSeen: false};
    const approach = event.approach || approachesOf(state.job)[0] || "";
    const whose = [isCompareJob(state.job) && (APPROACH_TEXT[approach] || approach), isProjectJob(state.job) && event.module];
    const who = whose.some(Boolean) ? `${whose.filter(Boolean).join(", ")}: ` : "";
    log(data.at, `${who}Ön sonuç (${placeOf(event)}), doğrulanmadı`, verdict === "signature" ? "bad" : null);
    renderPreviews();
    return true;
  }
  if (name === "job_done") {
    for (const each of Object.values(previews)) {
      if (["pending", "signature", "decided"].includes(each.verdict)) setVerdict(each, "stopped");
    }
    return false;
  }
  const preview = previews[previewKey(data.approach, data.module)];
  if (!preview || (preview.module && data.module && data.module !== preview.module)) return false;
  if (name === "module_done") {
    setVerdict(preview, PREVIEW_FINAL.includes(data.outcome) ? data.outcome : "unchanged");
  } else if (name === "step" && !PREVIEW_FINAL.includes(preview.verdict)) {
    const later = isNumber(data.attempt) && isNumber(preview.attempt) && data.attempt > preview.attempt;
    if (data.step === "retry" || later) {
      setVerdict(preview, preview.signature && preview.signature.ok === false ? "rejectedSignature" : "rejected");
    } else if (data.step === "stopper") {
      preview.stopperSeen = true;
    } else if (data.step === "refactor" && preview.stopperSeen) {
      setVerdict(preview, "decided"); // Iterative: the next round started; whether this round was kept is not known
    }
  }
  return false;
}

/** One preview per approach; in a zip one per approach and module, since the modules of a wave run at the same time. */
function previewKey(approach, module) {
  const key = approach || approachesOf(state.job)[0] || "";
  return isProjectJob(state.job) ? `${key}|${module || ""}` : key;
}

function placeOf(preview) {
  return [preview.attempt && `deneme ${preview.attempt}`, isNumber(preview.round) && `tur ${preview.round}`].filter(Boolean).join(", ") || "deneme";
}

function setVerdict(preview, verdict) {
  if (preview.verdict === verdict) return;
  preview.verdict = verdict;
  if (preview.node) paintPreview(preview); // in place: an open diff stays open
}

function renderPreviews() {
  if (isCompareJob(state.job)) renderLanes(state.progress.finished); // compare.js puts each lane's preview in it
  else if (isProjectJob(state.job)) renderModuleProgress(state.progress.finished); // project.js: in the module rows
  else {
    const preview = Object.values(state.progress.previews || {})[0];
    $("preview").replaceChildren(...(preview ? [previewNode(preview, true)] : []));
  }
}

/** A lane's preview for compare.js, or null. */
function lanePreview(approach) {
  const preview = (state.progress.previews || {})[approach];
  return preview ? previewNode(preview, false) : null;
}

/** A module row's preview for project.js, or null; once the stopper has decided, the row's outcome says it all. */
function modulePreview(approach, module) {
  const preview = (state.progress.previews || {})[previewKey(approach, module)];
  return preview && !PREVIEW_FINAL.includes(preview.verdict) ? previewNode(preview, false) : null;
}

function previewNode(preview, open) {
  if (preview.node) return preview.node;
  const files = parseUnifiedDiff(preview.diff);
  const counted = files ? files.flatMap((f) => f.hunks).flatMap((h) => h.lines) : [];
  const lines = preview.lines && isNumber(preview.lines.added) && isNumber(preview.lines.removed)
    ? {add: preview.lines.added, del: preview.lines.removed}
    : {add: counted.filter((l) => l.type === "+").length, del: counted.filter((l) => l.type === "-").length};
  const diff = el("details", {class: "preview-diff", open: open || null},
    el("summary", null, "Fark ", files || preview.lines ? el("span", {class: "diff-stats"}, `+${lines.add} −${lines.del}`) : null),
    renderUnifiedDiff(preview.diff, files));
  preview.node = el("section", {class: "preview", "aria-live": "polite"},
    el("p", {class: "preview-label"}), el("div", {class: "preview-signature"}), el("div", {class: "preview-metrics"}), diff);
  paintPreview(preview);
  return preview.node;
}

function paintPreview(preview) {
  const node = preview.node;
  node.className = `preview banner ${PREVIEW_KIND[preview.verdict] ?? "warn"}`;
  const final = PREVIEW_FINAL.includes(preview.verdict);
  for (const part of node.querySelectorAll(".preview-signature, .preview-metrics, .preview-diff")) part.hidden = final;
  const where = [preview.module, placeOf(preview)].filter(Boolean).join(" · ");
  node.querySelector(".preview-label").replaceChildren(el("strong", {text: PREVIEW_TEXT[preview.verdict] || preview.verdict}),
    el("span", {class: "preview-where", text: ` · ${where}`}));
  const changed = preview.signature && Array.isArray(preview.signature.changed) ? preview.signature.changed : [];
  node.querySelector(".preview-signature").replaceChildren(...(preview.signature && preview.signature.ok === false
    ? [el("p", {class: "small", text: "Değişen imzalar:"}), el("ul", {class: "plain small"}, changed.map((c) => el("li", null, el("code", {text: c}))))]
    : []));
  const metrics = preview.metrics;
  const box = node.querySelector(".preview-metrics");
  if (!metrics || !metrics.after) {
    box.replaceChildren(...(preview.verdict === "pending" ? [el("p", {class: "small", text: "Metrikler ölçülüyor…"})] : []));
    return;
  }
  // toned down (CSS): a measured change of code no test has passed yet. In a narrow lane of a comparison: the table
  // of the compare cards (compare.js); alone: the Stage 1 cards.
  const row = isCompareJob(state.job)
    ? cardMetrics({before: metrics.before, after: metrics.after, worse_metrics: []}, preview.approach, {})
    : renderMetricChanges(metrics.before, metrics.after, []);
  row.classList.add("is-unverified");
  box.replaceChildren(el("p", {class: "small", text: "Metrikler (doğrulanmadı)" +
    (metrics.warnings.includes("metrics_worse") ? ": bazı metrikler kötüleşti" : "")}), row);
}
