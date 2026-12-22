"use strict";
/* Screens of the refactoring tool, Stage 1 (Week 8): input, evaluation, progress and result of one file. Stage 2 is in
   compare.js (three approaches side by side), history.js (history list, browser notification), hunks.js (accept or
   reject each change) and preview.js (an attempt's diff before the stopper decides); Stage 3 in project.js (a project
   in a zip: module list, order, progress and result per module); those files are loaded after this one and use its helpers.
   Contract: docs/tool-api.md (schema_version 1). Every value comes from the service; fields it does not fill yet
   (metrics, hotspots, smells until the analyzer is connected) are shown as empty, never guessed. Plain JavaScript,
   no build step. Monaco's diff editor is loaded from a CDN on the result screen only; offline, a plain diff is shown. */

const API = "/api";
const MAX_LINES = 1000; // one file (docs/tool-api.md, section 8; tool/server/app.py, MAX_LINES)
const MONACO_BASE = "https://cdn.jsdelivr.net/npm/monaco-editor@0.52.2/min";
const MONACO_TIMEOUT_MS = 15000; // after this the plain diff is shown
const FINISHED = ["done", "failed", "cancelled"];
const CODE_KEY = "refactor-tool:code:"; // sessionStorage, per submission: the service does not return the code

// ---------------------------------------------------------------- texts (on-screen text is Turkish)

// The 5 primary metrics (docs/tool-api.md, 3.1). Thresholds: ADR 003, D20, as in tool/refactor/runresult.py.
const METRICS = [
  {key: "mean_cc", name: "Ortalama karmaşıklık", note: "döngüsel (CC)", higherIsBetter: false, threshold: 0.01},
  {key: "mean_cognitive", name: "Bilişsel karmaşıklık", note: "ortalama", higherIsBetter: false, threshold: 0.01},
  {key: "mi_weighted", name: "Bakım kolaylığı", note: "MI", higherIsBetter: true, threshold: 0.1},
  {key: "duplication_pct", name: "Tekrarlanan kod", note: "yüzde", higherIsBetter: false, threshold: 0.05, percent: true},
  {key: "smell_count", name: "Kod kokusu", note: "sayı", higherIsBetter: false, threshold: 1, integer: true},
];
const METRIC_NAME = Object.fromEntries(METRICS.map((m) => [m.key, m.name]));

const PROBLEM_TEXT = {
  not_python: "Yalnızca .py dosyaları desteklenir.",
  syntax_error: "Sözdizimi hatası: Python kodu ayrıştıramadı.",
  unsupported_import: "Standart kütüphane dışında bir modül kullanılıyor. Konteynerlerde ağ olmadığı için yalnızca standart kütüphane desteklenir.",
  too_many_lines: "1.000 satır sınırı aşıldı.",
  empty: "Kod boş.",
  not_text: "Dosya UTF-8 metin değil.",
  bad_module_name: "Dosya adı Python modül adı olarak kullanılamaz (boşluk, tire, rakamla başlama ya da anahtar kelime); testler ve refactor kodu import edemez.",
};

const REASON_TEXT = {
  tests_failed: "Hiçbir deneme kabul edilmedi; son deneme testlerden geçmedi. Kod değiştirilmedi.",
  signature_changed: "Hiçbir deneme kabul edilmedi; son deneme public imzaları değiştirdi. Kod değiştirilmedi.",
  no_change: "Claude kodu değiştirmedi.",
  timeout: "Zaman aşımı: hiçbir denemenin Claude çağrısı süresinde bitmedi.",
  call_error: "Claude çağrısı hiçbir denemede başarılı olmadı.",
  limit: "Kullanım sınırı doldu; iş bu modül bitmeden durdu. Daha sonra yeniden başlatılabilir.",
  cancelled: "İptal edildi; bu modül bitmeden durdu.",
};

const ERROR_TEXT = {
  submission_not_found: "Değerlendirme bulunamadı (servis verisi silinmiş olabilir).",
  job_not_found: "Bu iş bulunamadı.",
  unsupported_submission: "Bu kod desteklenmiyor; refactor başlatılamaz.",
  unknown_module: "Seçilen modül bu kodda yok.",
  invalid_request: "Geçersiz istek.",
  too_large: "Kod çok büyük.",
  multipart_unavailable: "Serviste dosya yükleme kapalı: python-multipart kurulu değil (python -m pip install python-multipart).",
  not_utf8: "Dosya UTF-8 metin değil.",
  docker_unavailable: "Docker çalışmıyor. Docker Desktop'ı açıp yeniden deneyin.",
  token_missing: "Claude token dosyası (.env) bulunamadı.",
  job_finished: "İş zaten bitmişti.",
  interrupted: "Servis iş sırasında durdu; iş yarıda kaldı.",
  internal: "Beklenmeyen bir hata oluştu.",
  network: "Servise ulaşılamadı.",
};

const STATUS_TEXT = {
  queued: "Sırada",
  running: "Çalışıyor",
  waiting_quota: "Kota bekleniyor",
  done: "Bitti",
  failed: "Hatayla bitti",
  cancelled: "İptal edildi",
};

// "accepted": the stopper kept the refactoring (tests and signatures). Not "Kabul edildi": on the result screen
// that read as the user's own decision on the changes, which the diff below still asks for (16 December).
const OUTCOME_TEXT = {accepted: "Kontrolden geçti", unchanged: "Değiştirilmedi", failed: "Başarısız"};
// RunResult.modules[].warnings other than metrics_worse and no_tests, which get their own banners
const WARNING_TEXT = {};
// Plain names first; the technical name (as in the paper and the engine) is secondary
const APPROACH_TEXT = {single: "Tek seferde", iterative: "Adım adım", multiagent: "İnceleme ile"};
const APPROACH_TECH = {single: "Single", iterative: "Iterative", multiagent: "Multi-Agent"};
const MODEL_TEXT = {sonnet: "Dengeli (Sonnet)", haiku: "Hızlı (Haiku)", opus: "En güçlü (Opus)"};
const PLAN_TEXT = {"pynguin+claude": "Pynguin + Claude testleri", "claude-only": "yalnızca Claude testleri"};
// Function parts of the problem score (docs/tool-api.md, section 7)
const SCORE_PART_TEXT = {
  cc: "Döngüsel karmaşıklık (CC)",
  cognitive: "Bilişsel karmaşıklık ÷ 2",
  smells: "Kod kokusu × 3",
  duplication: "Tekrarlanan satır ÷ 5",
};

// ---------------------------------------------------------------- small helpers

const $ = (id) => document.getElementById(id);
/** "Tek seferde (Single)"; an approach the screen does not know is shown as it comes. */
const approachLabel = (approach) => APPROACH_TEXT[approach] ? `${APPROACH_TEXT[approach]} (${APPROACH_TECH[approach]})` : approach;
/** A heading with the plain name and the technical name beside it, quieter. */
const approachHeading = (tag, approach) => el(tag, null, APPROACH_TEXT[approach] || approach,
  APPROACH_TECH[approach] ? el("span", {class: "tech", text: APPROACH_TECH[approach]}) : null);
const DECIMAL = new Intl.NumberFormat("tr-TR", {maximumFractionDigits: 2});
const INTEGER = new Intl.NumberFormat("tr-TR", {maximumFractionDigits: 0});
const USD = new Intl.NumberFormat("tr-TR", {style: "currency", currency: "USD", minimumFractionDigits: 2,
                                            maximumFractionDigits: 2});
const isNumber = (value) => typeof value === "number" && Number.isFinite(value);
const lower = (text) => String(text).toLocaleLowerCase("tr-TR");

/** A DOM element; children are nodes or text (never parsed as HTML). */
/** A module name or path that may wrap only after "/", "_" or a "." that is not the one of ".py" (clinic. / billing),
    never inside a word. */
function breakable(text) {
  return String(text).split(/(?<=[/_]|\.(?!py$))/).flatMap((part, i) => (i ? [document.createElement("wbr"), part] : [part]));
}

/** A short note at the bottom of the screen that goes away by itself (e.g. "Tümünü kabul et"). */
function toast(text) {
  let box = document.getElementById("toast");
  if (!box) {
    box = el("div", {id: "toast", class: "toast", role: "status", "aria-live": "polite"});
    document.body.append(box);
  }
  box.textContent = text;
  box.classList.add("is-shown");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => box.classList.remove("is-shown"), 3000);
}

function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat()) {
    if (child !== null && child !== undefined && child !== false) node.append(child);
  }
  return node;
}

function number(value, {percent = false, integer = false} = {}) {
  if (!isNumber(value)) return "—";
  const text = (integer ? INTEGER : DECIMAL).format(value);
  return percent ? "%" + text : text;
}

/** "1:42" or "1:02:03". */
function clock(seconds) {
  if (!isNumber(seconds)) return "—";
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), s = total % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

/** "71,2 sn", "1 dk 11 sn", "1 sa 5 dk". */
function duration(seconds) {
  if (!isNumber(seconds)) return "—";
  if (seconds < 60) return `${DECIMAL.format(Math.round(seconds * 10) / 10)} sn`;
  const total = Math.round(seconds), m = Math.floor(total / 60), s = total % 60;
  return m < 60 ? `${m} dk ${s} sn` : `${Math.floor(m / 60)} sa ${m % 60} dk`;
}

function timeOfDay(iso) {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString("tr-TR");
}

// The line boundaries of Python's str.splitlines(), used by the service (line count) and by the engine's difflib
const LINE_BREAK = /\r\n|[\n\v\f\r\x1c\x1d\x1e\x85\u2028\u2029]/g;
const TRAILING_BREAK = /(?:\r\n|[\n\v\f\r\x1c\x1d\x1e\x85\u2028\u2029])$/;
const stripBreak = (line) => line.replace(TRAILING_BREAK, "");

/** The lines with their line breaks, as Python's str.splitlines(keepends=True). */
function linesWithBreaks(text) {
  const lines = [];
  let start = 0;
  for (const match of text.matchAll(LINE_BREAK)) {
    lines.push(text.slice(start, match.index + match[0].length));
    start = match.index + match[0].length;
  }
  if (start < text.length) lines.push(text.slice(start));
  return lines;
}

/** Lines as the service counts them: Python's len(code.splitlines()). */
function countLines(text) {
  return linesWithBreaks(text).length;
}

/** Lines for display, numbered as Python numbers them (\n, \r\n and \r end a line). */
function splitLines(text) {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  if (lines.length > 1 && lines[lines.length - 1] === "") lines.pop();
  return lines;
}

function approachesOf(job) {
  // app.py writes `approaches` (a list); the contract's Job shows none; runs name their own approach
  if (Array.isArray(job.approaches) && job.approaches.length) return job.approaches;
  if (job.approach) return [job.approach];
  return (job.runs || []).map((run) => run.approach).filter(Boolean);
}

function storeCode(submissionId, code) {
  try {
    sessionStorage.setItem(CODE_KEY + submissionId, code);
  } catch { /* storage full or blocked: the result then shows the plain diff */ }
}

function storedCode(submissionId) {
  try {
    return sessionStorage.getItem(CODE_KEY + submissionId);
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------- service calls (docs/tool-api.md, section 2)

class ApiError extends Error {
  constructor(status, code, message, details) {
    super(message || code);
    this.status = status;
    this.code = code;
    this.details = details || {};
  }
}

async function api(method, path, body) {
  let response;
  try {
    const form = body instanceof FormData; // an upload: the browser writes the multipart header itself
    response = await fetch(API + path, {
      method,
      headers: body === undefined || form ? {} : {"Content-Type": "application/json"},
      body: body === undefined || form ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network", "");
  }
  let data = null;
  try {
    data = await response.json();
  } catch { /* not JSON */ }
  if (!response.ok) {
    // the contract's shape (section 5); else FastAPI's {"detail": ...} or a plain-text 500 (no message: errorText says it)
    const error = (data && data.error) || {};
    const detail = data && typeof data.detail === "string" ? data.detail : undefined;
    throw new ApiError(response.status, error.code || `http_${response.status}`, error.message || detail, error.details);
  }
  return {status: response.status, data};
}

function errorText(error) {
  if (error instanceof ApiError) {
    if (ERROR_TEXT[error.code]) return ERROR_TEXT[error.code];
    const message = error.message !== error.code ? error.message : ""; // without a message the constructor keeps the code
    if (error.status >= 500 && !message) return `Serviste beklenmeyen bir hata oluştu (${error.status}).`;
    return message ? `Servis hatası (${error.status}): ${message}` : `Servis hatası (${error.status}).`;
  }
  console.error(error);
  return "Beklenmeyen bir hata oluştu.";
}

// ---------------------------------------------------------------- screens and URL

const state = {
  screen: null,
  submission: null,
  job: null,
  source: null, // EventSource of the running job
  lastEventId: 0,
  clock: null,
  progress: null,
  shownResult: null, // job_id whose result is on the screen
  navigation: 0, // counts address changes, so a late answer for an earlier address is dropped
  renders: 0, // counts result renders, so only the latest one fills the screen
  editors: [], // Monaco diff editors and their models, disposed when the result screen is left
};

function show(screen) {
  state.screen = screen;
  hideNotice(); // a notice belongs to the screen it was shown on
  for (const section of document.querySelectorAll(".screen")) {
    section.hidden = section.id !== `screen-${screen}`;
  }
  const order = ["input", "evaluation", "progress", "result"];
  const step = screen === "uml" ? "input" : screen; // UML'den kod (uml.js) is a way to write the code
  for (const item of document.querySelectorAll(".stepper li")) {
    const position = order.indexOf(item.dataset.screen) - order.indexOf(step);
    item.classList.toggle("is-current", position === 0);
    item.classList.toggle("is-done", position < 0);
    if (position === 0) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  }
  $("history-open").classList.toggle("is-current", screen === "history");
  if (screen !== "result") disposeEditors();
  if (screen !== "progress") {
    closeStream();
    stopClock();
  }
  window.scrollTo(0, 0);
}

/** `#job=<id>` or `#sub=<id>` keeps the screen across a reload. */
function setHash(key, value) {
  const url = new URL(location.href);
  url.hash = key ? `${key}=${encodeURIComponent(value)}` : "";
  history.replaceState(null, "", url.hash ? url : url.pathname + url.search);
}

function showNotice(text, kind = "error", action = null) {
  $("notice-text").textContent = text;
  $("notice").className = `notice ${kind}`;
  const button = $("notice-action");
  button.hidden = !action;
  button.textContent = action ? action.label : "";
  button.onclick = action ? () => {
    hideNotice();
    action.run();
  } : null;
  $("notice").hidden = false;
}

function hideNotice() {
  $("notice").hidden = true;
}

async function route() {
  const navigation = ++state.navigation;
  closeStream(); // the address changed: the job shown so far is no longer followed
  stopClock();
  const hash = new URLSearchParams(location.hash.slice(1));
  if (hash.get("job")) return resumeJob(hash.get("job"), navigation);
  if (hash.get("sub")) return openSubmission(hash.get("sub"), navigation);
  if (hash.has("history")) return showHistory(); // history.js
  if (hash.has("uml")) return showUml(hash.get("uml"), navigation); // uml.js
  show("input");
}

/** After a failed load: an unknown id goes back to the input; otherwise (the service may be restarting) the address
    and the screen stay and the notice offers to try again. */
function loadFailed(error, notFound, retry) {
  if (error.code === notFound) {
    setHash(null);
    show("input");
    showNotice(errorText(error));
    return;
  }
  if (!state.screen) show("input");
  showNotice(errorText(error), "error", {label: "Yeniden dene", run: retry});
}

// ---------------------------------------------------------------- 1. input

function selected(name) {
  const input = document.querySelector(`input[name="${name}"]:checked`);
  return input ? input.value : null;
}

function updateLineCount() {
  const lines = countLines($("code").value);
  const over = lines > MAX_LINES;
  $("line-count").textContent = `${INTEGER.format(lines)} / ${INTEGER.format(MAX_LINES)} satır`;
  $("line-count").classList.toggle("is-over", over);
  $("line-note").hidden = !over;
}

// The .py file opened last: while its text and name are unchanged it is sent as an upload (docs/tool-api.md, 2.1)
let opened = null;
let multipartMissing = false; // the service answered 503 multipart_unavailable: .py files go as JSON from then on

function openFile(file) {
  if (!file) return;
  if (/\.zip$/i.test(file.name)) return chooseZip(file); // project.js
  const reader = new FileReader();
  reader.onload = () => {
    clearZip(); // project.js: the file replaces a chosen zip
    $("code").value = reader.result; // UTF-8; a byte order mark is dropped by the reader
    $("filename").value = file.name;
    opened = {file, text: $("code").value, name: file.name}; // the textarea's value: its line breaks are \n
    updateLineCount();
    hideNotice();
  };
  reader.onerror = () => showNotice("Dosya okunamadı.");
  reader.readAsText(file, "utf-8");
}

/** An opened .py file as an upload (multipart) while it is unchanged, else the text as a paste (JSON). Without
    python-multipart the service answers an upload with 503 multipart_unavailable: then JSON. */
async function submitPython(code, filename) {
  if (opened && !multipartMissing && opened.text === code && opened.name === filename) {
    const form = new FormData();
    form.append("file", opened.file, filename);
    try {
      return (await api("POST", "/submissions", form)).data;
    } catch (error) {
      if (error.code === "invalid_request" && /UTF-8/.test(error.message)) throw new ApiError(400, "not_utf8");
      if (error.code !== "multipart_unavailable") throw error;
      multipartMissing = true;
    }
  }
  return (await api("POST", "/submissions", {code, filename})).data;
}

async function evaluate() {
  const button = $("evaluate");
  const code = $("code").value;
  const filename = $("filename").value.trim() || "main.py";
  button.disabled = true;
  button.textContent = "Değerlendiriliyor…";
  hideNotice();
  try {
    if (zipChosen()) { // project.js
      await evaluateZip();
      return;
    }
    const submission = await submitPython(code, filename);
    storeCode(submission.submission_id, code);
    showEvaluation(submission, code);
  } catch (error) {
    // an upload answered with a plain 500: on Windows a name with < > : " | ? * breaks the service (review of #263)
    const upload = zipChosen() || Boolean(opened);
    const hint = upload && error.status >= 500 && error.code === `http_${error.status}`
      ? " Dosya adında ya da zip'teki yollarda < > : \" | ? * varsa adı değiştirip yeniden deneyin." : "";
    showNotice(error.code === "too_large" ? "Dosya 20 MB'den büyük." : errorText(error) + hint);
  } finally {
    button.disabled = false;
    button.textContent = "Değerlendir";
  }
}

// ---------------------------------------------------------------- 2. evaluation

async function openSubmission(submissionId, navigation) {
  const left = () => navigation !== undefined && navigation !== state.navigation; // the address changed meanwhile
  try {
    const {data: submission} = await api("GET", `/submissions/${encodeURIComponent(submissionId)}`);
    if (!left()) showEvaluation(submission, submission.original_code ?? storedCode(submission.submission_id));
  } catch (error) {
    if (!left()) loadFailed(error, "submission_not_found", () => openSubmission(submissionId));
  }
}

function showEvaluation(submission, code) {
  state.submission = submission;
  setHash("sub", submission.submission_id);
  show("evaluation");

  const project = isProject(submission); // project.js: a zip
  const modules = Array.isArray(submission.modules) ? submission.modules : [];
  const meta = [submission.filename, project && modules.length && `${INTEGER.format(modules.length)} modül`,
                isNumber(submission.lines) && `${INTEGER.format(submission.lines)} satır`,
                isNumber(submission.sloc) && `${INTEGER.format(submission.sloc)} SLOC`,
                isNumber(submission.evaluation_s) && `değerlendirme ${duration(submission.evaluation_s)}`];
  $("eval-meta").textContent = meta.filter(Boolean).join(" · ");

  // in a project a module's own problems are in the module list; here only those of the whole zip
  const problems = (Array.isArray(submission.problems) ? submission.problems : [])
    .filter((problem) => !project || !problem.module)
    .map((problem) => ({...problem, line: problemLine(problem)}));
  const box = $("eval-problems");
  box.replaceChildren();
  box.hidden = submission.supported !== false && !problems.length;
  if (!box.hidden) {
    box.append(...[el("h3", {text: project ? "Bu proje refactor edilemez" : "Bu kod refactor edilemez"}),
               project && !problems.length ? el("p", {text: "Seçilebilen modül yok; nedenleri listede."}) : null,
               el("ul", null, problems.map((problem) => el("li", null,
                 el("span", {text: (project && PROJECT_PROBLEM_TEXT[problem.code]) || PROBLEM_TEXT[problem.code] || `Sorun: ${problem.code}`}),
                 problem.code === "bad_module_name" && problem.suggestion
                   ? el("code", {class: "detail", text: `Önerilen ad: ${problem.suggestion}`})
                   : problem.message && el("code", {class: "detail", text: problem.line
                     ? `satır ${problem.line}: ${problem.message.replace(/^line \d+: /, "")}`
                     : problem.message}))))]
      .filter(Boolean)); // append would show a null as the text "null"
  }

  const metrics = submission.metrics && typeof submission.metrics === "object" ? submission.metrics : null;
  $("eval-metrics").replaceChildren(...METRICS.map((metric) => el("div", {class: "metric"},
    el("div", {class: "metric-name"}, metric.name, info(METRIC_INFO[metric.key])), // work.js
    el("div", {class: "metric-value", text: number(metrics ? metrics[metric.key] : null, metric)}),
    el("div", {class: "metric-note", text: `${metric.note}, ${metric.higherIsBetter ? "yüksek" : "düşük"} daha iyi`}),
    metrics && isNumber(metrics[metric.key]) ? renderMeaning(metric, metrics[metric.key]) : null))); // metrics.js
  const unsupported = submission.supported === false;
  $("eval-metrics").hidden = unsupported; // unsupported code is not measured
  $("eval-empty").hidden = Boolean(metrics) || unsupported;

  const hotspots = Array.isArray(submission.hotspots) ? submission.hotspots : [];
  $("eval-modules").hidden = !project || !modules.length;
  $("order-panel").hidden = !project || !modules.length;
  $("eval-grid").hidden = project && !modules.length; // a zip that could not be read: only its problems
  if (project) {
    renderProject(submission); // project.js: the module list, the selection, the order and a module's code
  } else {
    const marked = problems.filter((p) => isNumber(p.line)).map((p) => p.line);
    $("eval-code-title").textContent = "Kod";
    $("eval-code").setAttribute("aria-label", "Kod, satır numaralarıyla");
    renderCode($("eval-code"), code, marked);
    $("eval-code-note").textContent = code != null && hotspots.length ? "Seçilen fonksiyon kodda işaretlenir" : "";
  }
  const notMeasured = unsupported ? "Desteklenmeyen kod ölçülmez." : "Ölçüm yok.";
  renderHotspots(hotspots, metrics ? "Fonksiyon bulunmadı." : notMeasured);
  renderSmells(submission, metrics ? "Kod kokusu bulunmadı." : notMeasured);

  // architecture.js (#297): classes, functions and module dependencies of the code as it was sent
  const architecture = renderArchitecture(submission.architecture, [], {title: "Mimari"});
  $("eval-architecture").replaceChildren(...(architecture ? [architecture] : []));

  updateRefactor();
  showChoice(); // compare.js: one approach, or the three of a comparison
}

/** "Refactor et" is on for supported code; in a project also only with 1 to 3.000 lines selected (project.js). */
function updateRefactor() {
  const submission = state.submission;
  const refactor = $("refactor");
  const blocked = !submission ? "Kod yok"
    : submission.supported === false ? (isProject(submission) ? "Bu proje desteklenmiyor" : "Bu kod desteklenmiyor")
    : isProject(submission) ? selectionProblem() : "";
  refactor.disabled = Boolean(blocked);
  refactor.title = blocked || "";
}

/** The line of a problem: its `line`, or for a syntax error the number in its message ("line 3: ..."). */
function problemLine(problem) {
  if (isNumber(problem.line)) return problem.line;
  const found = problem.code === "syntax_error" && /^line (\d+)/.exec(problem.message || "");
  return found ? Number(found[1]) : null;
}

function renderCode(container, code, marked = []) {
  container.replaceChildren();
  if (code == null) {
    container.append(el("p", {class: "empty pad", text: "Kod bu sekmede yok. Görmek için kodu yeniden yapıştırıp değerlendirin."}));
    return;
  }
  const lines = el("div", {class: "code-lines"});
  splitLines(code).forEach((text, index) => {
    const n = index + 1;
    lines.append(el("div", {class: marked.includes(n) ? "code-line is-problem" : "code-line", "data-line": n},
                    el("span", {class: "ln", text: n}), el("span", {class: "src", text: text || " "})));
  });
  container.append(lines);
}

function highlight(container, start, end) {
  for (const line of container.querySelectorAll(".code-line.is-marked")) line.classList.remove("is-marked");
  if (!isNumber(start)) return;
  const last = isNumber(end) && end >= start ? end : start;
  for (let n = start; n <= last; n++) {
    const line = container.querySelector(`[data-line="${n}"]`);
    if (line) line.classList.add("is-marked");
  }
  const first = container.querySelector(`[data-line="${start}"]`);
  if (first) container.scrollTo({top: Math.max(0, first.offsetTop - 48), behavior: "smooth"});
}

function renderHotspots(hotspots, emptyText) {
  const list = $("hotspots");
  const reason = $("hotspot-reason");
  list.replaceChildren();
  reason.hidden = true;
  if (!hotspots.length) {
    list.append(el("li", {class: "empty", text: emptyText}));
    return;
  }
  for (const spot of hotspots.slice(0, 5)) {
    const lines = isNumber(spot.line) ? `satır ${spot.line}${isNumber(spot.end_line) ? "–" + spot.end_line : ""}` : "";
    // in a zip the same function name can be in any module: say which file it is in
    const file = isProject(state.submission) ? spot.path || spot.module : null;
    const button = el("button", {type: "button", class: "hotspot", "aria-pressed": "false"},
      el("span", {class: "hotspot-name", text: spot.unit || "?"}),
      el("span", {class: "hotspot-score", text: `puan ${number(spot.problem_score)}`}),
      el("span", {class: "hotspot-meta", text: [file, lines, isNumber(spot.cc) && `CC ${spot.cc}`,
                                                isNumber(spot.cognitive) && `bilişsel ${spot.cognitive}`].filter(Boolean).join(" · ")}));
    button.addEventListener("click", () => {
      for (const other of list.querySelectorAll(".hotspot")) other.setAttribute("aria-pressed", "false");
      button.setAttribute("aria-pressed", "true");
      if (isProject(state.submission)) openModule(spot.module, spot.path); // project.js: the hotspot's module first
      highlight($("eval-code"), spot.line, spot.end_line);
      showReason(spot);
    });
    list.append(el("li", null, button));
  }
}

function showReason(spot) {
  const parts = spot.problem_score_parts && typeof spot.problem_score_parts === "object" ? spot.problem_score_parts : {};
  const rows = Object.entries(parts).map(([key, value]) =>
    el("tr", null, el("th", {scope: "row", text: SCORE_PART_TEXT[key] || key}), el("td", {text: number(value)})));
  const reason = $("hotspot-reason");
  reason.replaceChildren(...[ // replaceChildren would show a null as the text "null"
    el("h4", {text: spot.unit || "?"}),
    rows.length ? el("table", {class: "parts"}, el("tbody", null, rows,
      el("tr", {class: "total"}, el("th", {scope: "row", text: "Sorun puanı"}), el("td", {text: number(spot.problem_score)}))))
                : el("p", {class: "empty", text: "Puanın ayrıntısı yok."}),
    Array.isArray(spot.smells) && spot.smells.length ? el("p", {class: "muted", text: `Kod kokuları: ${spot.smells.join(", ")}`}) : null,
  ].filter(Boolean));
  reason.hidden = false;
}

function renderSmells(submission, emptyText) {
  const smells = (Array.isArray(submission.modules) ? submission.modules : [])
    .flatMap((module) => (Array.isArray(module.smells) ? module.smells : []))
    .sort((a, b) => String(a.path || "").localeCompare(String(b.path || "")) || (a.line || 0) - (b.line || 0));
  const project = isProject(submission); // in a zip, the file of each smell (a module's smells stay together)
  const box = $("smells");
  box.replaceChildren();
  if (!smells.length) {
    box.append(el("p", {class: "empty", text: emptyText}));
    return;
  }
  const rows = smells.map((smell) => {
    const row = el("tr", {class: isNumber(smell.line) ? "is-clickable" : null, tabindex: isNumber(smell.line) ? "0" : null},
      el("td", {class: "id"}, el("code", {text: smell.id || ""})), // ids and rules never break ("S1 / 1", #301)
      // name_tr: İlay's Turkish names; name stays English (data-en: shown by i18n.js in English)
      el("td", {text: smell.name_tr || smell.name || "", "data-en": smell.name_tr && smell.name ? smell.name : null}),
      el("td", {class: "id", text: smell.rule || ""}),
      el("td", null, project && smell.path ? el("span", {class: "module-path"}, breakable(smell.path)) : null,
         smell.unit || (project ? "" : smell.path) || ""),
      el("td", {class: "num", text: isNumber(smell.line) ? smell.line : ""}));
    if (isNumber(smell.line)) {
      const mark = () => {
        if (isProject(state.submission)) openModule(null, smell.path); // project.js: the smell's module first
        highlight($("eval-code"), smell.line, smell.line);
      };
      row.addEventListener("click", mark);
      row.addEventListener("keydown", (event) => { if (event.key === "Enter") mark(); });
    }
    return row;
  });
  box.append(el("table", {class: "smells"},
    el("thead", null, el("tr", null, ["Kod", "Ad", "Kural", "Yer", "Satır"].map((h) => el("th", {scope: "col", text: h})))),
    el("tbody", null, rows)));
}

async function startJob() {
  const submission = state.submission;
  if (!submission || submission.supported === false) return;
  const project = isProject(submission);
  if (project && selectionProblem()) return; // project.js: none selected, or over 3.000 lines
  const button = $("refactor");
  button.disabled = true;
  hideNotice();
  try {
    const {status, data: job} = await api("POST", "/jobs", {
      submission_id: submission.submission_id, mode: compareChosen() ? "compare" : "quick", approach: selected("approach"),
      model: selected("model"),
      // a zip: the selected modules in the engine's order (project.js); a file has one module, chosen by the service
      ...(project ? {modules: selectedModules()} : {}),
    });
    state.job = job;
    trackJob(job); // history.js: notify when it finishes
    // a cached result comes back finished with 200 (docs/tool-api.md, 2.2)
    if (status === 200 || FINISHED.includes(job.status)) showResult(job);
    else showProgress(job);
  } catch (error) {
    const details = error.details || {};
    const unknown = Array.isArray(details.modules) ? details.modules.join(", ") : "";
    showNotice(error.code === "too_large" && project
      ? `Seçilen modüller ${isNumber(details.lines) ? INTEGER.format(details.lines) + " satır" : "çok uzun"}; sınır ${INTEGER.format(SELECTED_MAX_LINES)} satır.`
      : error.code === "unknown_module" && project ? `Bu modül projede yok ya da seçilemez${unknown ? `: ${unknown}` : ""}.`
      : errorText(error));
  } finally {
    updateRefactor();
  }
}

// ---------------------------------------------------------------- 3. progress (docs/tool-api.md, section 4)

async function resumeJob(jobId, navigation) {
  const left = () => navigation !== undefined && navigation !== state.navigation; // the address changed meanwhile
  try {
    const {data: job} = await api("GET", `/jobs/${encodeURIComponent(jobId)}`);
    if (left()) return;
    state.job = job;
    if (FINISHED.includes(job.status)) showResult(job);
    else showProgress(job);
  } catch (error) {
    if (!left()) loadFailed(error, "job_not_found", () => resumeJob(jobId));
  }
}

function showProgress(job) {
  state.job = job;
  state.shownResult = null;
  state.progress = {status: job.status, resetsAt: null, tests: {}, step: null, attempt: 1, module: null,
                    outcome: null, finished: null, lost: false, reviewed: false, returned: false,
                    lanes: {}, modules: {}}; // lanes: compare.js; modules: project.js
  setHash("job", job.job_id);
  show("progress");
  $("progress-meta").textContent = [job.filename, moduleCount(job), approachesOf(job).map(approachLabel).join(", "),
                                    MODEL_TEXT[job.model] || job.model].filter(Boolean).join(" · ");
  $("event-log").replaceChildren();
  $("preview").replaceChildren(); // preview.js
  resetCancel();
  startClock(job);
  renderProgress();
  openStream(job.job_id);
  if (isProjectJob(job)) loadOrder(job); // project.js: the modules' order needs the evaluation's imports
}

function startClock(job) {
  stopClock();
  // from the job's own times, so a reload shows the same value
  const since = Date.parse(job.started_at || job.created_at);
  const tick = () => {
    $("elapsed").textContent = Number.isNaN(since) ? "—" : clock((Date.now() - since) / 1000);
  };
  tick();
  state.clock = setInterval(tick, 1000);
}

function stopClock() {
  clearInterval(state.clock);
  state.clock = null;
}

function openStream(jobId) {
  closeStream();
  state.lastEventId = 0; // a new stream sends every event again; the screen is rebuilt from them
  const source = new EventSource(`${API}/jobs/${encodeURIComponent(jobId)}/events`);
  state.source = source;
  const on = (name, handler) => source.addEventListener(name, (event) => {
    if (state.source !== source || typeof event.data !== "string") return; // an old stream, or a connection error
    const id = Number(event.lastEventId);
    if (id && id <= state.lastEventId) return;
    state.lastEventId = id || state.lastEventId;
    let data;
    try {
      data = JSON.parse(event.data);
    } catch {
      return;
    }
    if (state.progress.lost) {
      state.progress.lost = false;
      $("connection").hidden = true;
    }
    if (takePreview(name, data)) return; // preview.js: an attempt's diff before the stopper decides
    trackLane(name, data); // compare.js: the lane of the event's approach
    trackModule(name, data); // project.js: the row of the event's module
    handler(data);
  });
  on("status", onStatus);
  on("tests", onTests);
  on("step", onStep);
  on("module_done", onModuleDone);
  on("run_done", (data) => log(data.at, `${APPROACH_TEXT[data.approach] || data.approach}: ${lower(STATUS_TEXT[data.status] || data.status)}`));
  on("error", (data) => log(data.at, `Hata: ${data.message || data.code}`, "bad")); // the service's own `error` event
  on("job_done", onJobDone);
  on("candidate", () => {}); // preview.js takes these two in takePreview
  on("candidate_metrics", () => {});
  source.addEventListener("open", () => { // connected again: the banner goes before the next event, which can take minutes
    if (state.source !== source || !state.progress.lost) return;
    state.progress.lost = false;
    $("connection").hidden = true;
  });
  source.addEventListener("error", (event) => {
    if (state.source !== source || typeof event.data === "string") return; // the service's `error` event, above
    // the browser reconnects by itself with Last-Event-ID; a closed stream does not come back
    state.progress.lost = true;
    const closed = source.readyState === EventSource.CLOSED;
    $("connection-text").textContent = closed ? "Bağlantı kapandı." : "Bağlantı koptu, yeniden bağlanılıyor…";
    $("reconnect").hidden = !closed;
    $("connection").hidden = false;
  });
}

function closeStream() {
  // also after job_done: an open EventSource reconnects, and the service would keep that stream open
  if (state.source) state.source.close();
  state.source = null;
}

function log(at, text, kind) {
  $("event-log").append(el("li", {class: kind || null}, el("time", {text: at ? timeOfDay(at) : ""}), el("span", {text})));
}

function onStatus(data) {
  const progress = state.progress;
  progress.status = data.status;
  progress.resetsAt = data.status === "waiting_quota" ? data.resets_at || null : null;
  log(data.at, data.cached ? "Önbellekteki sonuç kullanıldı" : `Durum: ${lower(STATUS_TEXT[data.status] || data.status)}`);
  if (data.status === "running" && state.job && !state.job.started_at) {
    // started_at is set when the job leaves the queue; the elapsed time counts from it
    api("GET", `/jobs/${encodeURIComponent(state.job.job_id)}`).then(({data: job}) => {
      if (state.job && job.job_id === state.job.job_id && state.screen === "progress") {
        state.job = job;
        startClock(job);
      }
    }).catch(() => { /* the clock keeps counting from created_at */ });
  }
  renderProgress();
}

function onTests(data) {
  const progress = state.progress;
  progress.tests[data.module || ""] = {status: data.status, coverage: data.line_coverage};
  const coverage = isNumber(data.line_coverage) ? `, kapsam ${number(data.line_coverage, {percent: true})}` : "";
  const text = {running: "Testler üretiliyor",
                done: data.reused ? `Testler hazır (bu kod için daha önce üretilmişti)${coverage}` : `Testler hazır${coverage}`,
                failed: "Test üretimi başarısız"};
  log(data.at, `${text[data.status] || `Testler: ${data.status}`}${data.module ? ` (${data.module})` : ""}`,
      data.status === "failed" ? "bad" : null);
  renderProgress();
}

/** The step, attempt and outcome of one approach, from its `step`, `module_done` and `run_done` events. `target` is
    state.progress, or in a comparison the lane of the event's approach (compare.js). */
function trackEvent(target, name, data) {
  if (name === "step") {
    // Multi-Agent (light): a refactor right after a review in the same attempt is the Reviewer's return, not a new attempt
    const attempt = isNumber(data.attempt) ? data.attempt : target.attempt;
    target.returned = data.step === "refactor" && target.step === "review" && attempt === target.attempt;
    if (data.step === "review") target.reviewed = true;
    target.step = data.step;
    target.module = data.module || target.module;
    target.outcome = null;
    target.attempt = attempt;
  } else if (name === "module_done") {
    target.step = "module_done";
    target.outcome = data.outcome;
  } else if (name === "run_done") {
    target.finished = data.status;
  }
}

function onStep(data) {
  trackEvent(state.progress, "step", data);
  const compared = isCompareJob(state.job) && typeof data.approach === "string";
  const project = isProjectJob(state.job) && typeof data.module === "string";
  // compare.js and project.js have tracked the lane and the module already
  const progress = project ? moduleProgress(data.approach, data.module) : compared ? laneOf(data.approach) : state.progress;
  const attempt = `deneme ${progress.attempt}`;
  const whose = [compared && (APPROACH_TEXT[data.approach] || data.approach), project && data.module].filter(Boolean);
  const who = whose.length ? `${whose.join(", ")}: ` : "";
  const text = {
    refactor: progress.returned ? `İnceleme geri gönderdi, yeniden düzenleniyor (${attempt})` : `Claude düzenliyor (${attempt})`,
    review: `İnceleniyor (${attempt})`,
    waiting_tests: "Kontrol, üretilen testleri bekliyor",
    stopper: `Kontrol: testler ve imza (${attempt})`,
    retry: `Deneme ${progress.attempt}/3; önceki deneme geri alındı`,
  };
  log(data.at, who + (text[data.step] || `Adım: ${data.step}`));
  renderProgress();
}

function onModuleDone(data) {
  trackEvent(state.progress, "module_done", data);
  const who = isCompareJob(state.job) && data.approach ? `${APPROACH_TEXT[data.approach] || data.approach}, ` : "";
  log(data.at, `${who}${data.module || "Modül"}: ${OUTCOME_TEXT[data.outcome] || data.outcome}`,
      data.outcome === "accepted" ? "good" : "bad");
  renderProgress();
}

function onJobDone(data) {
  closeStream();
  stopClock();
  state.progress.finished = data.status;
  log(data.at, `İş: ${lower(STATUS_TEXT[data.status] || data.status)}`);
  renderProgress();
  jobFinished(state.job, data.status); // history.js: the browser notification
  refreshAndShowResult(state.job.job_id);
}

async function refreshAndShowResult(jobId) {
  const navigation = state.navigation;
  try {
    const {data: job} = await api("GET", `/jobs/${encodeURIComponent(jobId)}`);
    if (navigation === state.navigation) showResult(job); // else the address changed meanwhile
  } catch (error) {
    if (navigation === state.navigation) showNotice(errorText(error));
  }
}

/** The steps "Testler üretiliyor → Düzenleme → Kontrol (the stopper) → (Deneme 2/3) → Bitti", rebuilt from the events so far. */
function renderProgress() {
  const progress = state.progress;
  const finished = progress.finished;
  // the title says the status (Sırada, Çalışıyor, Kota bekleniyor, Bitti …); the hidden line announces it
  $("progress-title").textContent = finished ? STATUS_TEXT[finished] || "Bitti" : STATUS_TEXT[progress.status] || "Çalışıyor";
  const quota = $("quota");
  quota.hidden = progress.status !== "waiting_quota" || Boolean(finished);
  if (!quota.hidden) {
    const at = new Date(progress.resetsAt || "");
    const when = Number.isNaN(at.getTime()) ? "" : at.toLocaleTimeString("tr-TR", {hour: "2-digit", minute: "2-digit"});
    quota.textContent = `Kota doldu; açılınca kaldığı yerden devam eder${when ? ` (tahmini saat ${when})` : ""}.`;
  }
  $("progress-status").textContent = finished || !quota.hidden ? "" : STATUS_TEXT[progress.status] || progress.status || "";

  const tests = Object.values(progress.tests);
  const testState = !tests.length ? "pending"
    : tests.some((t) => t.status === "failed") ? "error"
    : tests.every((t) => t.status === "done") ? "done" : "active";
  const coverage = tests.map((t) => t.coverage).filter(isNumber);
  const project = isProjectJob(state.job); // project.js: coverage and the steps per module are in the module rows
  const steps = [project ? projectTestsStep(finished) // one module's failed generation does not fail the step
    : {label: testState === "done" ? "Testler hazır" : "Testler üretiliyor", state: testState,
       detail: coverage.length ? `Satır kapsamı ${coverage.map((c) => number(c, {percent: true})).join(", ")}`
         : testState === "error" ? "Test üretimi başarısız"
         : testState === "pending" && finished ? "bilgi gelmedi" : "",
       about: STEP_ABOUT.tests}, // work.js: what the step does
  ];
  const compared = isCompareJob(state.job);
  if (compared) steps.push(compareSummaryStep(finished)); // compare.js: every approach has its own lane
  else if (project) steps.push(modulesSummaryStep(finished, approachesOf(state.job)[0])); // project.js
  else steps.push(...approachSteps(progress, finished, approachesOf(state.job)[0]));
  steps.push({label: "Bitti", state: !finished ? "pending" : finished === "done" ? "done" : "error",
              detail: finished && finished !== "done" ? STATUS_TEXT[finished] : "", about: STEP_ABOUT.done});
  if (finished) {
    for (const item of steps) if (item.state === "active") item.state = "done";
  }
  renderStepList($("steps"), steps);
  $("lanes").hidden = !compared;
  if (compared) renderLanes(finished);
  $("module-progress").hidden = !project || compared; // in a comparison every lane has its module rows
  if (project && !compared) renderModuleProgress(finished); // project.js
  $("cancel").hidden = Boolean(finished);
}

/** Düzenleme (refactor) → (İnceleme: the Reviewer) → Kontrol (the stopper) → (Deneme n/3) of one approach. A step name
    the screen does not know is shown as it comes, so a new engine step never breaks the list. */
function approachSteps(progress, finished, approach) {
  const step = progress.step;
  const known = ["refactor", "review", "waiting_tests", "stopper", "retry", "module_done"];
  const unknown = Boolean(step) && !known.includes(step); // shown as it comes, after the refactor
  const afterRefactor = unknown || ["review", "waiting_tests", "stopper", "module_done"].includes(step);
  const steps = [
    {label: step === "refactor" && progress.returned ? "Düzenleme (inceleme geri gönderdi)" : "Düzenleme",
     state: step === "refactor" ? "active" : afterRefactor ? "done" : "pending",
     detail: [progress.module, step === "refactor" && progress.attempt > 1 && `deneme ${progress.attempt}`].filter(Boolean).join(" · "),
     about: refactorAbout(approach)},
  ];
  if (approach === "multiagent" || progress.reviewed) {
    const sentBack = step === "refactor" && progress.returned;
    steps.push({label: "İnceleme",
                state: step === "review" ? "active"
                  : sentBack || (unknown && progress.reviewed) || ["waiting_tests", "stopper", "module_done"].includes(step) ? "done" : "pending",
                detail: step === "review" ? "ikinci ajan inceliyor" : sentBack ? "geri gönderdi" : "", about: STEP_ABOUT.review});
  }
  if (unknown) steps.push({label: `Adım: ${step}`, state: "active", detail: progress.module || ""});
  steps.push({label: "Kontrol", state: step === "waiting_tests" || step === "stopper" ? "active" : step === "module_done" ? "done" : "pending",
              detail: step === "waiting_tests" ? "üretilen testler bekleniyor"
                : step === "stopper" ? "testler ve imza"
                : step === "module_done" ? OUTCOME_TEXT[progress.outcome] || "" : "",
              about: STEP_ABOUT.stopper});
  if (progress.attempt > 1) {
    steps.push({label: `Deneme ${progress.attempt}/3`, state: finished ? "done" : "active", detail: "önceki deneme geri alındı",
                about: STEP_ABOUT.retry});
  }
  return steps;
}

/** `about` (work.js): what the step does, a lasting line under it; off in the narrow lanes of a comparison. */
function renderStepList(list, steps, {about = true} = {}) {
  const stateText = {pending: "bekliyor", active: "sürüyor", done: "tamam", error: "sorun"};
  list.replaceChildren(...steps.map((item) => el("li", {class: `step is-${item.state}`},
    el("span", {class: "step-dot", "aria-hidden": "true"}),
    el("span", {class: "step-label", text: item.label}),
    el("span", {class: "visually-hidden", text: ` (${stateText[item.state]})`}),
    item.detail ? el("span", {class: "step-detail", text: item.detail}) : null,
    about && item.about ? el("span", {class: "step-about", text: item.about}) : null)));
}

let cancelArmed = null;

function resetCancel() {
  clearTimeout(cancelArmed);
  cancelArmed = null;
  const button = $("cancel");
  button.disabled = false;
  button.textContent = "İptal";
  button.classList.remove("is-armed");
}

async function onCancel() {
  const button = $("cancel");
  if (!cancelArmed) { // a second click within 4 s confirms, so a stray click does not lose a long job
    button.textContent = "Durdurmak için tekrar tıklayın";
    button.classList.add("is-armed");
    cancelArmed = setTimeout(resetCancel, 4000);
    return;
  }
  clearTimeout(cancelArmed);
  cancelArmed = null;
  button.disabled = true;
  button.textContent = "İptal ediliyor…";
  const jobId = state.job.job_id;
  try {
    const {data: job} = await api("POST", `/jobs/${encodeURIComponent(jobId)}/cancel`);
    untrack(jobId); // history.js: the user stopped it, no notification
    showResult(job);
  } catch (error) {
    if (error.code === "job_finished") { // it finished in the meantime: show its result
      untrack(jobId);
      await refreshAndShowResult(jobId);
      showNotice("İş zaten bitmişti; sonucu açıldı.", "info");
    } else {
      showNotice(errorText(error));
      resetCancel();
    }
  }
}

// ---------------------------------------------------------------- 4. result

async function showResult(job) {
  if (state.shownResult === job.job_id && state.screen === "result") return; // job_done and the cancel answer can both arrive
  state.job = job;
  state.shownResult = job.job_id;
  const render = ++state.renders;
  setHash("job", job.job_id);
  show("result");

  const started = Date.parse(job.started_at || job.created_at), finished = Date.parse(job.finished_at);
  const meta = [job.filename, moduleCount(job), approachesOf(job).map(approachLabel).join(", "), MODEL_TEXT[job.model] || job.model,
                !Number.isNaN(started) && !Number.isNaN(finished) && !job.cached && `süre ${clock((finished - started) / 1000)}`];
  $("result-meta").textContent = meta.filter(Boolean).join(" · ");
  $("result-engine").textContent = job.engine_version ? `Motor sürümü: ${job.engine_version}` : "";

  const message = $("result-job");
  message.replaceChildren();
  if (job.cached) {
    message.append(el("div", {class: "banner info", text: isProjectJob(job)
      ? "Önbellekten: aynı kod, modüller, yöntem ve model daha önce çalıştırılmıştı."
      : "Önbellekten: aynı kod, yöntem ve model daha önce çalıştırılmıştı."}));
  }
  if (job.status === "failed") {
    const error = job.error || {};
    message.append(el("div", {class: "banner bad"}, el("strong", {text: "Sistem hatası. "}),
      el("span", {text: ERROR_TEXT[error.code] || ""}), error.message ? el("code", {class: "detail", text: error.message}) : null));
  } else if (job.status === "cancelled") {
    message.append(el("div", {class: "banner warn", text: "İptal edildi." +
      (hasModules(job) ? " İptalden önce biten sonuçlar aşağıda." : " Sonuç yok.")}));
  }

  const container = $("result-modules");
  container.replaceChildren();
  const runs = Array.isArray(job.runs) ? job.runs : [];
  if (job.status === "done" && !hasModules(job)) container.append(el("p", {class: "empty", text: "Sonuçta modül yok."}));

  // the original code: the proposed field Submission.original_code, else this tab's copy (sessionStorage)
  let submission = state.submission && state.submission.submission_id === job.submission_id ? state.submission : null;
  if (!submission) {
    try {
      submission = (await api("GET", `/submissions/${encodeURIComponent(job.submission_id)}`)).data;
      state.submission = submission;
    } catch { /* the result is shown without it */ }
  }
  if (render !== state.renders || state.screen !== "result") return; // the screen changed while waiting
  // architecture.js (#297): before → after, under the results
  const architecture = () => { const panel = renderResultArchitecture(job, submission); if (panel) container.append(panel); };
  // functions.js: the functions behind the means, the approach chosen above the card
  const functions = (project) => { const cards = renderFunctionCards(runs, {project}); if (cards) container.append(cards); };
  const work = renderWorkSummary(job); // work.js: "Bu işte neler yapıldı"
  if (work) container.append(work);
  if (isProjectJob(job)) {
    container.append(projectDownloads(job));
    renderProjectResult(job, container, submission); // project.js: a list of modules, each opens its result
    if (isCompareJob(job)) functions(true); // one run alone shows it over its list (project.js)
    architecture();
    return;
  }
  const original = (submission && typeof submission.original_code === "string") ? submission.original_code : storedCode(job.submission_id);
  if (isCompareJob(job)) {
    renderCompare(job, container, original); // compare.js: three cards side by side
    functions(false);
    architecture();
    return;
  }
  const oneModule = runs.length === 1 && (runs[0].modules || []).length === 1;
  for (const run of runs) {
    if (runs.length > 1) container.append(el("h3", {class: "run-title", text: approachLabel(run.approach)}));
    for (const module of run.modules || []) {
      container.append(renderModule(job, run, module, oneModule ? original : null));
    }
    const notes = renderRunNotes(run);
    if (notes) container.append(notes);
  }
  architecture();
}

/** Links to the whole project after each finished run, as a zip (GET /api/jobs/{id}/runs/{approach}/code.zip):
    the refactored modules in place, the others as they were. */
function projectDownloads(job) {
  const runs = (job.runs || []).filter((run) => run.status === "done");
  const box = el("div", {class: "project-downloads"});
  for (const run of runs) {
    const href = `${API}/jobs/${encodeURIComponent(job.job_id)}/runs/${encodeURIComponent(run.approach)}/code.zip`;
    box.append(el("a", {class: "button primary small", href, download: ""},
      el("span", {text: "Projeyi zip olarak indir"}),
      runs.length > 1 ? el("span", {text: ` · ${approachLabel(run.approach)}`}) : null));
  }
  return box;
}

function renderRunNotes(run) {
  const notes = [...(run.errors || []), ...(run.notes || [])];
  if (!notes.length) return null;
  return el("div", {class: "panel notes"}, el("h4", {text: "Motor notları"}),
    el("ul", null, notes.map((n) => el("li", null, el("code", {text: typeof n === "string" ? n : `${n.code || ""}: ${n.message || ""}`})))));
}

function hasModules(job) {
  return (job.runs || []).some((run) => (run.modules || []).length);
}

function renderModule(job, run, module, original) {
  const outcome = module.outcome;
  const card = el("article", {class: "panel module"});
  const file = module.path || ((job.modules || []).length <= 1 && !isProjectJob(job) && job.filename) || `${module.module}.py`;
  card.append(el("div", {class: "module-head"},
    el("h3", {text: file}),
    el("span", {class: `badge ${outcome === "accepted" ? "good" : outcome ? "bad" : ""}`, text: OUTCOME_TEXT[outcome] || outcome || "—"}),
    isNumber(module.attempts) ? el("span", {class: "muted", text: `Deneme ${module.attempts} / 3`}) : null));

  const tests = job.tests && job.tests[module.module];
  const ran = testsRan(module);
  if (outcome === "accepted" && !ran) card.append(noTestsWarning(module, tests));
  const warnings = Array.isArray(module.warnings) ? module.warnings : [];
  const worse = Array.isArray(module.worse_metrics) ? module.worse_metrics : [];
  if (warnings.includes("metrics_worse")) {
    const names = worse.map((key) => METRIC_NAME[key] || key).join(", ");
    card.append(el("div", {class: "banner warn",
      text: `Bazı metrikler kötüleşti${names ? `: ${names}` : ""}. Ret sebebi değil; değişiklik ${ran ? "testlerden ve imza kontrolünden" : "imza kontrolünden"} geçti.`}));
  }
  const reviewer = module.multiagent && typeof module.multiagent === "object" ? cardReviewer(module.multiagent) : null; // compare.js
  if (reviewer) card.append(reviewer);
  for (const other of warnings.filter((w) => w !== "metrics_worse" && w !== "no_tests")) {
    card.append(el("div", {class: "banner warn", text: `Uyarı: ${WARNING_TEXT[other] || other}`}));
  }

  if (outcome !== "accepted") {
    card.append(el("div", {class: "banner bad reason-box"},
      el("strong", {text: `${OUTCOME_TEXT[outcome] || "Sonuç"}: `}),
      el("span", {text: REASON_TEXT[module.reason] || (module.reason ? `Neden: ${module.reason}` : "Neden bildirilmedi.")})));
  }

  // what changed comes first, the long diff last (#301: the metrics were below a diff of ~670 px, out of the first view)
  if (outcome === "accepted") card.append(renderMetricChanges(module.before, module.after, worse)); // else the code is unchanged
  // functions.js: the functions behind the means; one module is the whole run (a project shows it over its list)
  const functions = outcome === "accepted" && !isProjectJob(job) && (run.modules || []).length === 1 ? renderFunctionCard(run.comparison) : null;
  if (functions) card.append(functions);
  const charts = outcome === "accepted" ? renderModuleCharts(module, worse) : null; // charts.js (#298)
  // a module that was not accepted: the stopper facts are those of its last attempt, if any attempt reached the stopper
  const checks = outcome === "accepted" ? [renderTests(module, tests, false), renderSignature(module.signature_check, false)]
    : stopperRan(module) ? [renderTests(module, tests, true), renderSignature(module.signature_check, true)]
    : [fact("Kontrol", el("p", {class: "muted", text: "Hiçbir deneme kontrole ulaşmadı."}))];
  if (charts) card.append(charts);
  card.append(el("div", {class: "facts"}, checks, renderTimes(module.seconds), renderCost(module.cost)));
  const smells = renderSmellCounts(module.smells_before, module.smells_after);
  if (smells) card.append(smells);
  if (outcome === "accepted") card.append(renderDiff(module, file, original));
  return card;
}

function renderMetricChanges(before, after, worse) {
  const row = el("div", {class: "metric-row"});
  for (const metric of METRICS) {
    const a = before ? before[metric.key] : null, b = after ? after[metric.key] : null;
    const change = compare(metric, a, b);
    const flagged = worse.includes(metric.key);
    const kind = flagged ? "worse" : change ? change.kind : null;
    const verdict = {better: "iyileşti", worse: "kötüleşti", same: "değişmedi"}[kind] || "";
    row.append(el("div", {class: `metric ${kind ? "is-" + kind : ""}`},
      el("div", {class: "metric-name"}, metric.name, info(METRIC_INFO[metric.key])), // work.js
      el("div", {class: "metric-pair"},
        el("span", {class: "before", text: number(a, metric)}), el("span", {class: "arrow", text: " → "}),
        el("span", {class: "after", text: number(b, metric)})),
      // the change as a share of the value before (metrics.js); the raw difference in the title
      el("div", {class: "metric-delta", title: change ? `fark ${signed(change.delta, metric)}` : null,
                 text: !change ? "—" : change.kind === "same" && !flagged ? verdict : `${changeText(metric, a, b)} · ${verdict}`}),
      el("div", {class: "metric-note", text: `${metric.higherIsBetter ? "yüksek" : "düşük"} daha iyi`}),
      isNumber(a) && isNumber(b) ? renderMeaning(metric, a, b) : null));
  }
  return row;
}

/** Improvement or worsening past the D20 threshold (ADR 003), as tool/refactor/runresult.py decides it. */
function compare(metric, before, after) {
  if (!isNumber(before) || !isNumber(after)) return null;
  const round4 = (v) => Math.round(v * 1e4) / 1e4;
  const delta = round4(after) - round4(before);
  const gain = metric.higherIsBetter ? delta : -delta;
  const kind = gain >= metric.threshold - 1e-9 ? "better" : -gain >= metric.threshold - 1e-9 ? "worse" : "same";
  return {delta, kind};
}

function signed(delta, metric) {
  const shown = metric.integer ? Math.round(Math.abs(delta)) : Math.round(Math.abs(delta) * 100) / 100; // as displayed
  const text = (metric.integer ? INTEGER : DECIMAL).format(shown);
  const sign = shown === 0 ? "±" : delta > 0 ? "+" : "−";
  return metric.percent ? `${sign}${text} puan` : `${sign}${text}`;
}

function fact(title, ...children) {
  return el("section", {class: "fact"}, el("h4", {text: title}), ...children);
}

/** Whether any generated test ran on the new code; 0 of 0 is never shown as a pass. The engine's warning
    no_tests (accepted without any generated test) counts as none. */
function testsRan(module) {
  const run = module.tests_run || {};
  return !hasWarning(module, "no_tests") && (run.passed || 0) + (run.failed || 0) > 0;
}

function hasWarning(module, warning) {
  return Array.isArray(module.warnings) && module.warnings.includes(warning);
}

/** Whether a stopper run decided anything: the engine writes a passing signature check and 0 test files also
    when no attempt reached the stopper (tool/refactor/runresult.py, build). */
function stopperRan(module) {
  const run = module.tests_run || {};
  const check = module.signature_check || {};
  return (run.passed || 0) + (run.failed || 0) > 0 || run.files > 0 || Boolean(run.error)
    || (Array.isArray(check.changed) && check.changed.length > 0);
}

function noTestsWarning(module, tests) {
  const run = module.tests_run || {};
  const generated = !hasWarning(module, "no_tests")
    && (isNumber(run.files) ? run.files > 0 : Boolean(tests && tests.status === "done"));
  const waited = module.seconds && module.seconds.waiting_tests;
  return el("div", {class: "banner warn"},
    el("strong", {text: generated ? "Testler koşulamadı: " : "Testler üretilemedi: "}),
    el("span", {text: `davranış testlerle kontrol edilmedi${module.signature_check ? ", yalnızca imzalar karşılaştırıldı" : ""}.`}),
    isNumber(waited) && waited > 0 ? el("span", {text: ` Testler için ${duration(waited)} beklendi.`}) : null,
    run.error ? el("code", {class: "detail", text: run.error}) : null);
}

function renderTests(module, tests, lastAttempt) {
  const run = module.tests_run || {};
  const items = [];
  if (testsRan(module)) {
    const counts = `${INTEGER.format(run.passed || 0)} geçti · ${INTEGER.format(run.failed || 0)} kaldı`;
    items.push(el("p", {class: run.failed ? "bad-text" : lastAttempt ? null : "good-text",
                        text: lastAttempt ? `Son deneme: ${counts}` : counts}));
  } else if (hasWarning(module, "no_tests")) {
    items.push(el("p", {class: "warn-text", text: "Üretilen test koşulmadı."}));
  } else {
    items.push(el("p", {class: "warn-text", text: run.files === 0 ? "Test koşulmadı (0 test dosyası)." : "Test koşulmadı."}));
  }
  if (run.error) items.push(el("p", {class: "bad-text", text: `Test hatası: ${run.error}`}));
  if (tests && tests.status === "failed") { // its plan, coverage and counts would describe tests that do not exist
    items.push(el("p", {class: "warn-text", text: "Test üretilemedi."}));
  } else if (tests) {
    if (tests.plan) items.push(el("p", {text: `Plan: ${PLAN_TEXT[tests.plan] || tests.plan}`}));
    if (isNumber(tests.line_coverage)) items.push(el("p", {text: `Satır kapsamı: ${number(tests.line_coverage, {percent: true})}`}));
    if (tests.coverage_warning) items.push(el("p", {class: "warn-text", text: "Kapsam düşük: davranışın bir kısmı kontrol edildi."}));
    const kept = tests.kept && typeof tests.kept === "object" ? tests.kept : null;
    if (kept) {
      const parts = [isNumber(kept.pynguin) && `Pynguin ${kept.pynguin}`, isNumber(kept.claude) && `Claude ${kept.claude}`,
                     isNumber(tests.dropped) && `atılan ${tests.dropped}`].filter(Boolean);
      if (parts.length) items.push(el("p", {class: "muted", text: `Tutulan testler: ${parts.join(" · ")}`}));
    }
    const generation = {pending: "bekliyor", running: "sürüyor"}[tests.status] || tests.status;
    if (tests.status && tests.status !== "done") items.push(el("p", {class: "warn-text", text: `Test üretimi: ${generation}.`}));
  } else {
    items.push(el("p", {class: "muted", text: "Test bilgisi yok."}));
  }
  return fact(lastAttempt ? "Testler (son deneme)" : "Testler", items);
}

function renderSignature(check, lastAttempt) {
  const title = lastAttempt ? "İmza kontrolü (son deneme)" : "İmza kontrolü";
  if (!check || typeof check !== "object") return fact(title, el("p", {class: "muted", text: "Bilgi yok."}));
  const changed = Array.isArray(check.changed) ? check.changed : [];
  if (check.ok && !changed.length) {
    return fact(title, lastAttempt ? el("p", {class: "muted", text: "Son denemede imzalar aynıydı."})
                                   : el("p", {class: "good-text", text: "Public fonksiyon ve sınıf imzaları aynı."}));
  }
  return fact(title, el("p", {class: "bad-text", text: lastAttempt ? "Son denemede imzalar değişti:" : "İmzalar değişti:"}),
              el("ul", {class: "plain"}, changed.map((c) => el("li", null, el("code", {text: c})))));
}

function renderTimes(seconds) {
  const s = seconds && typeof seconds === "object" ? seconds : {};
  const steps = [["Claude çağrıları", s.refactor], ["Test bekleme", s.waiting_tests],
                 ["Test koşusu", s.stopper]].filter(([, value]) => isNumber(value));
  const slowest = Math.max(0, ...steps.map(([, value]) => value));
  const rows = steps.map(([name, value]) => el("tr", {class: value > 0 && value === slowest ? "is-slowest" : null},
    el("th", {scope: "row", text: name}), el("td", {text: duration(value)})));
  if (isNumber(s.total)) {
    rows.push(el("tr", {class: "total"}, el("th", {scope: "row", text: "Toplam"}), el("td", {text: duration(s.total)})));
  }
  return fact("Süre", rows.length ? el("table", {class: "parts"}, el("tbody", null, rows)) : el("p", {class: "muted", text: "Bilgi yok."}));
}

function renderCost(cost) {
  const c = cost && typeof cost === "object" ? cost : {};
  const tokens = [isNumber(c.input_tokens) && `${INTEGER.format(c.input_tokens)} girdi`,
                  isNumber(c.output_tokens) && `${INTEGER.format(c.output_tokens)} çıktı`,
                  isNumber(c.cache_read_tokens) && `${INTEGER.format(c.cache_read_tokens)} önbellekten okunan`,
                  isNumber(c.cache_write_tokens) && `${INTEGER.format(c.cache_write_tokens)} önbelleğe yazılan`].filter(Boolean);
  return fact("Tahmini maliyet",
    el("p", {class: "big", text: isNumber(c.usd) ? USD.format(c.usd) : "—"}),
    tokens.length ? el("p", {class: "muted", text: `${tokens.join(" · ")} token`}) : null,
    el("p", {class: "muted small", text: "API liste fiyatıyla tahmin; Max hesabında gerçek ödeme değil."}));
}

function renderSmellCounts(before, after) {
  const a = before && typeof before === "object" ? before : {}, b = after && typeof after === "object" ? after : {};
  const ids = [...new Set([...Object.keys(a), ...Object.keys(b)])].sort();
  if (!ids.length) return null;
  return el("details", {class: "smell-counts"}, el("summary", {text: "Kod kokuları: önce → sonra"}),
    el("ul", {class: "chips"}, ids.map((id) => {
      const x = a[id] || 0, y = b[id] || 0;
      return el("li", {class: y < x ? "good" : y > x ? "bad" : null}, el("code", {text: id}), ` ${x} → ${y}`);
    })));
}

// ---------------------------------------------------------------- the diff

/** Monaco needs both full texts; the contract has only a unified diff. In order: the proposed fields
    (Submission.original_code, RunResult.modules[].refactored_code), else the diff applied to this tab's copy of the
    code, else the plain unified diff. */
function renderDiff(module, file, original) {
  const diff = typeof module.diff === "string" ? module.diff : "";
  const files = diff ? parseUnifiedDiff(diff) : null;
  const stats = files ? files.flatMap((f) => f.hunks).flatMap((h) => h.lines)
    .reduce((acc, line) => ({add: acc.add + (line.type === "+"), del: acc.del + (line.type === "-")}), {add: 0, del: 0}) : null;

  let modified = typeof module.refactored_code === "string" ? module.refactored_code : null;
  let why = "";
  if (original == null) why = isProjectJob(state.job) ? "Projenin orijinal kodu servisten gelmiyor" : "Orijinal kod bu sekmede yok";
  else if (modified == null && files) {
    modified = applyPatch(original, files);
    if (modified == null) why = "Fark orijinal koda uygulanamadı (satırlar eşleşmiyor)";
  } else if (modified == null) why = "Fark okunamadı";

  const head = el("div", {class: "diff-head"},
    el("strong", {text: "Değişiklikler"}),
    stats ? el("span", {class: "diff-stats"}, el("span", {class: "good-text", text: `+${stats.add}`}), " ",
                                                el("span", {class: "bad-text", text: `−${stats.del}`})) : null);
  const body = el("div", {class: "diff-body"});
  const picker = hunkPicker(file, original, modified, testsRan(module)); // hunks.js: accept or reject each change
  const box = el("div", {class: "diff"}, head, picker.node, body);
  if (!diff && modified == null) {
    picker.disable(null);
    body.append(el("p", {class: "empty pad", text: "Sonuçta fark yok."}));
    return box;
  }
  if (original == null || modified == null) {
    picker.disable(null); // one note says why: the changes cannot be chosen one by one without both texts
    body.append(el("p", {class: "diff-note", text: `${why}: birleşik fark gösteriliyor, değişiklikler tek tek seçilemez.`}),
                renderUnifiedDiff(diff, files));
    return box;
  }

  const labels = el("div", {class: "diff-labels"}, el("span", {text: `${file} · önce`}), el("span", {text: `${file} · sonra`}));
  const host = el("div", {class: "diff-host"}, el("p", {class: "empty pad", text: "Yükleniyor…"}));
  body.append(labels, host);
  const shownFor = state.shownResult;
  const stillShown = () => host.isConnected && state.screen === "result" && state.shownResult === shownFor;
  loadMonaco().then((monaco) => {
    if (!stillShown()) return; // the result was left while Monaco loaded
    host.replaceChildren();
    const editor = monaco.editor.createDiffEditor(host, {
      readOnly: true, originalEditable: false, renderSideBySide: true, automaticLayout: true,
      minimap: {enabled: false}, scrollBeyondLastLine: false, fontSize: 13, ignoreTrimWhitespace: false,
      renderOverviewRuler: true, theme: monacoTheme(monaco),
    });
    const models = {original: monaco.editor.createModel(original, "python"),
                    modified: monaco.editor.createModel(modified, "python")};
    const firstDiff = editor.onDidUpdateDiff(() => { // open at the first change, not at line 1
      firstDiff.dispose();
      const change = (editor.getLineChanges() || [])[0];
      if (change) editor.getModifiedEditor().revealLineInCenter(Math.max(1, change.modifiedStartLineNumber));
    });
    editor.setModel(models);
    state.editors.push({editor, models: [models.original, models.modified]});
    picker.useMonaco(editor);
    // the state is kept here, not read back from the button's text (i18n.js may show that text in English)
    let shownInline = false, unchangedHidden = false;
    const sideBySide = el("button", {type: "button", class: "ghost small side-toggle", text: "Satır içi göster"});
    sideBySide.addEventListener("click", () => {
      const inline = !shownInline;
      shownInline = inline;
      editor.updateOptions({renderSideBySide: !inline});
      labels.hidden = inline;
      sideBySide.textContent = inline ? "Yan yana göster" : "Satır içi göster";
    });
    const unchanged = el("button", {type: "button", class: "ghost small", text: "Değişmeyenleri gizle"});
    unchanged.addEventListener("click", () => {
      const hide = !unchangedHidden;
      unchangedHidden = hide;
      editor.updateOptions({hideUnchangedRegions: {enabled: hide}});
      unchanged.textContent = hide ? "Tümünü göster" : "Değişmeyenleri gizle";
    });
    head.append(el("span", {class: "diff-tools"}, unchanged, sideBySide));
  }).catch(() => {
    if (!stillShown()) return;
    labels.remove();
    const view = renderUnifiedDiff(diff, files);
    host.replaceWith(el("p", {class: "diff-note", text: "Fark görünümü yüklenemedi (internet bağlantısı yok olabilir); birleşik fark gösteriliyor."}),
                     view);
    picker.useUnified(view, files);
  });
  return box;
}

/** The page's dark palette for Monaco (style.css :root), defined once. */
function monacoTheme(monaco) {
  if (!monacoTheme.defined) {
    monaco.editor.defineTheme("refactorit", {base: "vs-dark", inherit: true, rules: [], colors: {
      "editor.background": "#141414", "editorGutter.background": "#141414", "editorLineNumber.foreground": "#5c5c5c",
      "editorLineNumber.activeForeground": "#a0a0a0", "editor.lineHighlightBackground": "#1c1c1c",
      "editorWidget.background": "#1f1f1f", "editorWidget.border": "#3c3c3c", "scrollbarSlider.background": "#35353599",
      "diffEditor.border": "#2a2a2a", "editorOverviewRuler.border": "#2a2a2a",
      // the page's green and red, quieter than vs-dark's olive
      "diffEditor.insertedLineBackground": "#4bc26b17", "diffEditor.insertedTextBackground": "#4bc26b2b",
      "diffEditor.removedLineBackground": "#f2645e17", "diffEditor.removedTextBackground": "#f2645e2b",
      "diffEditorGutter.insertedLineBackground": "#4bc26b26", "diffEditorGutter.removedLineBackground": "#f2645e26",
      "diffEditor.diagonalFill": "#2a2a2a99",
    }});
    monacoTheme.defined = true;
  }
  return "refactorit";
}

let monacoLoading = null;
let monacoScript = null; // the loader's <script>, added once

function loadMonaco() {
  if (window.monaco && window.monaco.editor) return Promise.resolve(window.monaco); // loaded after an earlier timeout
  if (monacoLoading) return monacoLoading;
  monacoLoading = new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("Monaco timed out")), MONACO_TIMEOUT_MS);
    const fail = (error) => {
      clearTimeout(timer);
      reject(error);
    };
    const start = () => {
      // workers from another origin start through a data: URL (Monaco's cross-domain setup)
      window.MonacoEnvironment = {
        getWorkerUrl: () => "data:text/javascript;charset=utf-8," + encodeURIComponent(
          `self.MonacoEnvironment = {baseUrl: "${MONACO_BASE}/"};` +
          `importScripts("${MONACO_BASE}/vs/base/worker/workerMain.js");`),
      };
      window.require.config({paths: {vs: `${MONACO_BASE}/vs`}});
      window.require(["vs/editor/editor.main"], () => {
        clearTimeout(timer);
        resolve(window.monaco);
      }, fail);
    };
    if (window.require && typeof window.require.config === "function") return start(); // the loader is there
    if (monacoScript && !monacoScript.dataset.failed) { // still loading since an earlier try: wait for it
      monacoScript.addEventListener("load", start);
      monacoScript.addEventListener("error", () => fail(new Error("Monaco loader did not load")));
      return;
    }
    monacoScript = document.createElement("script");
    monacoScript.src = `${MONACO_BASE}/vs/loader.js`;
    monacoScript.addEventListener("error", () => {
      monacoScript.dataset.failed = "1";
      fail(new Error("Monaco loader did not load"));
    });
    monacoScript.addEventListener("load", start);
    document.head.append(monacoScript);
  });
  monacoLoading.catch(() => { monacoLoading = null; }); // a later result tries again
  return monacoLoading;
}

function disposeEditors() {
  for (const {editor, models} of state.editors) {
    editor.dispose();
    for (const model of models) model.dispose();
  }
  state.editors = [];
}

/** The files and hunks of a unified diff, or null if it is not well formed (the line counts of every hunk
    are checked, so a removed line "-- x" is never read as a file header). Lines are split as Python's
    str.splitlines(keepends=True), as tool/refactor/engine.py makes its diff with difflib, and keep their breaks:
    a last line without a break is a file that ends without one (difflib), as is a "\ No newline" line (git). */
function parseUnifiedDiff(text) {
  const files = [];
  let file = null, hunk = null, oldLeft = 0, newLeft = 0;
  const newFile = () => {
    file = {oldPath: null, newPath: null, hunks: []};
    files.push(file);
  };
  const noNewline = (line) => { // "\ No newline at end of file": the line before it has no break
    const last = hunk && hunk.lines[hunk.lines.length - 1];
    if (!last || last.type === "\\") return false;
    last.text = stripBreak(last.text);
    hunk.lines.push({type: "\\", text: line});
    return true;
  };
  for (const line of linesWithBreaks(text.replace(/\r\n/g, "\n"))) {
    const bare = stripBreak(line);
    if (hunk && (oldLeft > 0 || newLeft > 0)) {
      if (bare.startsWith("\\")) {
        if (!noNewline(bare)) return null;
        continue;
      }
      const type = bare === "" ? " " : line[0]; // some tools drop the space of an empty context line
      if (type === " ") { oldLeft--; newLeft--; } else if (type === "-") oldLeft--; else if (type === "+") newLeft--;
      else return null;
      if (oldLeft < 0 || newLeft < 0) return null;
      hunk.lines.push({type, text: bare === "" ? line : line.slice(1)});
      continue;
    }
    if (bare.startsWith("\\")) { // after the last line of a hunk
      if (!noNewline(bare)) return null;
      continue;
    }
    const header = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$/.exec(bare);
    if (header) {
      if (!file) newFile();
      hunk = {oldStart: Number(header[1]), oldCount: header[2] === undefined ? 1 : Number(header[2]),
              newStart: Number(header[3]), newCount: header[4] === undefined ? 1 : Number(header[4]),
              section: header[5].trim(), lines: []};
      oldLeft = hunk.oldCount;
      newLeft = hunk.newCount;
      file.hunks.push(hunk);
      continue;
    }
    hunk = null;
    const path = (rest) => rest.split("\t")[0].replace(/^[ab]\//, "");
    if (bare.startsWith("diff ")) newFile();
    else if (bare.startsWith("--- ")) {
      if (!file || file.hunks.length || file.oldPath !== null) newFile();
      file.oldPath = path(bare.slice(4));
    } else if (bare.startsWith("+++ ")) {
      if (!file || file.hunks.length) return null;
      file.newPath = path(bare.slice(4));
    } else if (/^[ +-]/.test(bare)) return null; // a diff line outside any hunk
    // other header lines (index, mode, rename) carry nothing needed here
  }
  if (hunk && (oldLeft > 0 || newLeft > 0)) return null; // cut off
  return files.length ? files : null;
}

/** The original with the diff applied, or null on any mismatch: one file only, hunks in order at their stated
    lines, every context and removed line equal to the original's line including its break (no fuzz). */
function applyPatch(original, files) {
  if (files.length !== 1 || !files[0].hunks.length) return null;
  const lines = linesWithBreaks(original.replace(/\r\n?/g, "\n"));
  const out = [];
  let position = 0;
  for (const hunk of files[0].hunks) {
    const start = hunk.oldCount === 0 ? hunk.oldStart : hunk.oldStart - 1;
    if (start < position || start > lines.length) return null;
    out.push(...lines.slice(position, start));
    position = start;
    if (hunk.newStart !== (hunk.newCount === 0 ? out.length : out.length + 1)) return null;
    for (const line of hunk.lines) {
      if (line.type === "\\") continue; // already applied to the line before it
      if (line.type === "+") {
        out.push(line.text);
        continue;
      }
      if (lines[position] !== line.text) return null;
      if (line.type === " ") out.push(line.text);
      position++;
    }
  }
  out.push(...lines.slice(position));
  if (out.slice(0, -1).some((line) => !TRAILING_BREAK.test(line))) return null; // lines would run together
  return out.join("");
}

/** The plain view: the unified diff with coloured lines and both line numbers. */
function renderUnifiedDiff(text, files) {
  const view = el("div", {class: "udiff", role: "region", "aria-label": "Birleşik fark", tabindex: "0"});
  const rows = el("div", {class: "ud-rows"});
  view.append(rows);
  const row = (kind, oldNo, newNo, sign, content) => rows.append(el("div", {class: `ud-row ${kind}`},
    el("span", {class: "ud-no", text: oldNo ?? ""}), el("span", {class: "ud-no", text: newNo ?? ""}),
    el("span", {class: "ud-sign", text: sign}), el("span", {class: "ud-src", text: content || " "})));
  if (!files) { // not well formed: colour by the first character only
    for (const line of linesWithBreaks(text.replace(/\r\n/g, "\n")).map(stripBreak)) {
      const kind = line.startsWith("@@") ? "hunk" : line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "ctx";
      row(kind, null, null, "", line);
    }
    return view;
  }
  for (const file of files) {
    if (file.oldPath || file.newPath) row("file", null, null, "", `${file.oldPath || "?"} → ${file.newPath || "?"}`);
    for (const hunk of file.hunks) {
      row("hunk", null, null, "", `@@ -${hunk.oldStart},${hunk.oldCount} +${hunk.newStart},${hunk.newCount} @@ ${hunk.section}`);
      let oldNo = hunk.oldCount === 0 ? hunk.oldStart + 1 : hunk.oldStart;
      let newNo = hunk.newCount === 0 ? hunk.newStart + 1 : hunk.newStart;
      for (const line of hunk.lines) {
        if (line.type === "\\") row("meta", null, null, "", line.text);
        else if (line.type === "+") row("add", null, newNo++, "+", stripBreak(line.text));
        else if (line.type === "-") row("del", oldNo++, null, "−", stripBreak(line.text));
        else row("ctx", oldNo++, newNo++, "", stripBreak(line.text));
      }
    }
  }
  return view;
}

// ---------------------------------------------------------------- service health (footer)

async function showHealth() {
  try {
    const {data: health} = await api("GET", "/health");
    const parts = [
      health.docker === true ? "Docker var" : health.docker === false ? "Docker yok" : null,
      health.token_file === true ? "token dosyası var" : health.token_file === false ? "token dosyası yok" : null,
    ];
    // the contract's Health has `quota` and containers; the service does not send them yet
    const quota = health.quota && health.quota.state;
    if (quota) parts.push({ok: "kota uygun", low: "kota azaldı", exhausted: "kota doldu"}[quota] || `kota: ${quota}`);
    if (isNumber(health.running_containers) && isNumber(health.max_containers)) {
      parts.push(`konteyner ${health.running_containers}/${health.max_containers}`);
    }
    if (isNumber(health.schema_version) && health.schema_version !== 1) {
      parts.push(`şema sürümü ${health.schema_version} (arayüz 1 bekliyor)`);
    }
    $("health").textContent = `Servis · ${parts.filter(Boolean).join(" · ")}`;
  } catch {
    $("health").textContent = "Servis · ulaşılamadı";
  }
}

// ---------------------------------------------------------------- wiring

document.addEventListener("DOMContentLoaded", () => {
  $("code").addEventListener("input", updateLineCount);
  $("open-file").addEventListener("click", () => $("file-input").click());
  $("file-input").addEventListener("change", (event) => {
    openFile(event.target.files[0]);
    event.target.value = ""; // the same file can be opened again
  });
  $("evaluate").addEventListener("click", evaluate);
  $("eval-back").addEventListener("click", () => {
    setHash(null);
    show("input");
  });
  $("refactor").addEventListener("click", startJob);
  $("cancel").addEventListener("click", onCancel);
  $("reconnect").addEventListener("click", () => {
    $("connection").hidden = true;
    if (state.job) resumeJob(state.job.job_id);
  });
  $("result-back").addEventListener("click", () => state.job && openSubmission(state.job.submission_id));
  $("new-code").addEventListener("click", () => {
    setHash(null);
    show("input");
    if (!zipChosen()) $("code").focus(); // project.js: with a zip chosen the text box is hidden
  });
  $("notice-close").addEventListener("click", hideNotice);
  window.addEventListener("hashchange", route); // an address typed by hand; setHash uses replaceState, so no loop
  updateLineCount();
  showHealth();
  route();
});
