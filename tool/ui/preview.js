"use strict";
/* Stage 2 (Week 8): "ön sonuç", the diff of an attempt as soon as Claude's call ends, while the generated tests and
   the stopper still run (Stage 0, gradebook.py with Sonnet: the refactor about 1 min of 5, waiting for the generated
   tests 3.5 to 4 min). Loaded after app.js and uses its helpers. A preview is never shown as a result: it is amber
   and says it is not verified until the stopper decides; the result itself still comes from module_done and
   GET /api/jobs/{id}.

   Events (Fatima's shape, 14 December; Işıl still has to approve it and the engine does not write them yet):
     candidate          {approach, module, attempt, round, diff, lines_changed: {added, removed}, signature_check: {ok, changed}}
                        when Claude's call ends and the code changed, before the tests; round is null for Single,
                        Iterative sends one per code round
     candidate_metrics  {approach, module, attempt, round, before, after, warnings?}, about 10 s later
   A `retry` step of the same module means the stopper rejected the candidate. Only previewEventOf() knows the
   shape. Without these events nothing changes on the screen.

   A candidate is never shown as accepted and never in green, not even after module_done: Iterative keeps the last
   round that passed (not always the last candidate) and Multi-Agent may keep an earlier round, so the accepted code
   is only the one of the result screen. When the stopper has decided, the preview gives way to a neutral line. */

const PREVIEW_TEXT = {
  pending: "Ön sonuç — testler henüz bitmedi, doğrulanmadı",
  signature: "Ön sonuç — arayüz değişti, bu hal kabul edilmeyecek",
  rejected: "Bu deneme testlerden geçmedi, geri alındı",
  rejectedSignature: "Arayüz değiştiği için bu deneme geri alındı",
  decided: "Stopper bu tur için karar verdi; hangi turun tutulduğu sonuçta görünür",
  accepted: "Sonuç geldi: kabul edildi; kabul edilen kod sonuç ekranında",
  unchanged: "Sonuç geldi: kod değiştirilmeden bırakıldı",
  failed: "Sonuç geldi: modül refactor edilemedi",
  stopped: "İş bitmeden durdu: ön sonuç doğrulanmadı",
};
// never "good": a preview is not a result (neutral = the plain banner)
const PREVIEW_KIND = {pending: "warn", signature: "bad", rejected: "bad", rejectedSignature: "bad", decided: "",
                      accepted: "", unchanged: "", failed: "", stopped: "bad"};
const PREVIEW_FINAL = ["accepted", "unchanged", "failed"]; // the result has come: only the label stays

/** {kind: "candidate" | "metrics", ...} for a preview event, else null. The one place that knows the shape. */
function previewEventOf(name, data) {
  const where = {
    approach: typeof data.approach === "string" ? data.approach : null,
    module: typeof data.module === "string" ? data.module : null,
    attempt: isNumber(data.attempt) ? data.attempt : null,
    round: isNumber(data.round) ? data.round : null,
  };
  const object = (value) => (value && typeof value === "object" ? value : null);
  if (name === "candidate" && typeof data.diff === "string" && data.diff.trim()) {
    return {kind: "candidate", ...where, diff: data.diff, lines: object(data.lines_changed), signature: object(data.signature_check)};
  }
  if (name === "candidate_metrics") {
    return {kind: "metrics", ...where, before: object(data.before), after: object(data.after),
            warnings: Array.isArray(data.warnings) ? data.warnings : []};
  }
  return null;
}

/** Called by app.js for every event before anything else; true when the event was a preview event and needs
    nothing more. Other events of the same approach and module move the preview's label on. */
function takePreview(name, data) {
  const progress = state.progress;
  if (!progress) return false;
  const previews = progress.previews || (progress.previews = {});
  const keyOf = (approach) => approach || approachesOf(state.job)[0] || "";
  const event = previewEventOf(name, data);
  if (event && event.kind === "candidate") {
    const key = keyOf(event.approach);
    const verdict = event.signature && event.signature.ok === false ? "signature" : "pending";
    // the next candidate replaces the last one; stopperSeen: a stopper step of this candidate came
    previews[key] = {...event, verdict, metrics: null, node: null, stopperSeen: false};
    const who = isCompareJob(state.job) ? `${APPROACH_TEXT[key] || key}: ` : "";
    log(data.at, `${who}Ön sonuç geldi (${placeOf(event)}); testler henüz bitmedi`, verdict === "signature" ? "bad" : null);
    renderPreviews();
    return true;
  }
  if (event) { // metrics of the candidate on the screen; late metrics of an older candidate are dropped
    const preview = previews[keyOf(event.approach)];
    if (preview && preview.attempt === event.attempt && preview.round === event.round && preview.module === event.module) {
      preview.metrics = event;
      if (preview.node) paintPreview(preview);
    }
    return true;
  }
  if (name === "job_done") {
    for (const each of Object.values(previews)) {
      if (["pending", "signature", "decided"].includes(each.verdict)) setVerdict(each, "stopped");
    }
    return false;
  }
  const preview = previews[keyOf(data.approach)];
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

function previewNode(preview, open) {
  if (preview.node) return preview.node;
  const files = parseUnifiedDiff(preview.diff);
  const counted = files ? files.flatMap((f) => f.hunks).flatMap((h) => h.lines) : [];
  const lines = preview.lines && isNumber(preview.lines.added) && isNumber(preview.lines.removed)
    ? {add: preview.lines.added, del: preview.lines.removed}
    : {add: counted.filter((l) => l.type === "+").length, del: counted.filter((l) => l.type === "-").length};
  const diff = el("details", {class: "preview-diff", open: open || null},
    el("summary", null, "Ön sonucun farkı ", files || preview.lines ? el("span", {class: "diff-stats"}, `+${lines.add} −${lines.del}`) : null),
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
