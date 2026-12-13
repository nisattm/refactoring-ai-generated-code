"use strict";
/* Screens of the refactoring tool, Stage 1 (Week 8): input, evaluation, progress and result of one file.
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
  not_python: "Yalnızca Python dosyaları desteklenir; dosya adı .py ile bitmeli.",
  syntax_error: "Kodda sözdizimi hatası var; Python bu kodu ayrıştıramadı.",
  unsupported_import: "Standart kütüphane dışında bir modül içe aktarılıyor. Test ve refactor konteynerlerinde ağ olmadığı için yalnızca standart kütüphane desteklenir.",
  too_many_lines: "Kod 1.000 satır sınırını aşıyor.",
  empty: "Kod boş.",
};

const REASON_TEXT = {
  tests_failed: "Testler geçmedi. Hiçbir deneme kabul edilmedi; son deneme üretilen testlerden geçemedi. Kod değiştirilmeden bırakıldı.",
  signature_changed: "Genel arayüz değişti. Hiçbir deneme kabul edilmedi; son deneme public fonksiyon ya da sınıf imzalarını değiştirdi. Kod değiştirilmeden bırakıldı.",
  no_change: "Claude kodda değişiklik yapmadı; kod olduğu gibi kaldı.",
  timeout: "Zaman aşımı. Hiçbir denemenin Claude çağrısı süresi içinde bitmedi.",
  call_error: "Claude çağrısı çalışmadı. Hiçbir denemenin çağrısı başarılı olmadı.",
  limit: "Kullanım sınırı doldu. İş bu modül bitmeden durdu; aynı iş daha sonra yeniden başlatılabilir.",
  cancelled: "İş iptal edildi. Bu modül bitmeden durdu.",
};

const ERROR_TEXT = {
  submission_not_found: "Bu değerlendirme bulunamadı (servis verisi silinmiş olabilir).",
  job_not_found: "Bu iş bulunamadı.",
  unsupported_submission: "Kodda sorun var; refactor başlatılamaz.",
  unknown_module: "Seçilen modül bu kodda yok.",
  invalid_request: "Servis isteği geçersiz buldu.",
  too_large: "Kod çok büyük.",
  docker_unavailable: "Docker çalışmıyor; Docker Desktop'ı açıp yeniden deneyin.",
  token_missing: "Claude token dosyası (.env) bulunamadı.",
  job_finished: "İş zaten bitmişti.",
  interrupted: "Servis, iş çalışırken durdu; iş yarıda kaldı.",
  internal: "Beklenmeyen bir hata oluştu.",
  network: "Servise ulaşılamadı. Servis çalışıyor mu?",
};

const STATUS_TEXT = {
  queued: "Sırada bekliyor",
  running: "Çalışıyor",
  waiting_quota: "Kota doldu, pencere açılınca devam edecek",
  done: "Bitti",
  failed: "Hata ile bitti",
  cancelled: "İptal edildi",
};

const OUTCOME_TEXT = {accepted: "Kabul edildi", unchanged: "Değişmeden bırakıldı", failed: "Çalışmadı"};
const APPROACH_TEXT = {single: "Single", iterative: "Iterative", multiagent: "Multi-Agent"};
const MODEL_TEXT = {sonnet: "Standart (Sonnet)", haiku: "Hızlı (Haiku)", opus: "Opus"};
const PLAN_TEXT = {"pynguin+claude": "Pynguin + Claude testleri", "claude-only": "yalnızca Claude testleri (B planı)"};
// Function parts of the problem score (docs/tool-api.md, section 7)
const SCORE_PART_TEXT = {
  cc: "Döngüsel karmaşıklık (CC)",
  cognitive: "Bilişsel karmaşıklık ÷ 2",
  smells: "Kod kokusu × 3",
  duplication: "Tekrarlanan satır ÷ 5",
};

// ---------------------------------------------------------------- small helpers

const $ = (id) => document.getElementById(id);
const DECIMAL = new Intl.NumberFormat("tr-TR", {maximumFractionDigits: 2});
const INTEGER = new Intl.NumberFormat("tr-TR", {maximumFractionDigits: 0});
const USD = new Intl.NumberFormat("tr-TR", {style: "currency", currency: "USD", minimumFractionDigits: 2,
                                            maximumFractionDigits: 2});
const isNumber = (value) => typeof value === "number" && Number.isFinite(value);

/** A DOM element; children are nodes or text (never parsed as HTML). */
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

/** Lines as the service counts them: Python's len(code.splitlines()). */
function countLines(text) {
  if (!text) return 0;
  const breaks = (text.match(/\r\n|[\n\v\f\r\x1c\x1d\x1e\x85\u2028\u2029]/g) || []).length;
  return /[\n\v\f\r\x1c\x1d\x1e\x85\u2028\u2029]$/.test(text) ? breaks : breaks + 1;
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
    response = await fetch(API + path, {
      method,
      headers: body === undefined ? {} : {"Content-Type": "application/json"},
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network", "");
  }
  let data = null;
  try {
    data = await response.json();
  } catch { /* not JSON */ }
  if (!response.ok) {
    const error = (data && data.error) || {};
    throw new ApiError(response.status, error.code || `http_${response.status}`, error.message, error.details);
  }
  return {status: response.status, data};
}

function errorText(error) {
  if (error instanceof ApiError) {
    return ERROR_TEXT[error.code] || error.message || `Servis hatası (${error.status}).`;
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
  editors: [], // Monaco diff editors and their models, disposed when the result screen is left
};

function show(screen) {
  state.screen = screen;
  hideNotice(); // a notice belongs to the screen it was shown on
  for (const section of document.querySelectorAll(".screen")) {
    section.hidden = section.id !== `screen-${screen}`;
  }
  const order = ["input", "evaluation", "progress", "result"];
  for (const item of document.querySelectorAll(".stepper li")) {
    const position = order.indexOf(item.dataset.screen) - order.indexOf(screen);
    item.classList.toggle("is-current", position === 0);
    item.classList.toggle("is-done", position < 0);
    if (position === 0) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  }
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

function showNotice(text, kind = "error") {
  $("notice-text").textContent = text;
  $("notice").className = `notice ${kind}`;
  $("notice").hidden = false;
}

function hideNotice() {
  $("notice").hidden = true;
}

async function route() {
  const hash = new URLSearchParams(location.hash.slice(1));
  if (hash.get("job")) return resumeJob(hash.get("job"));
  if (hash.get("sub")) return openSubmission(hash.get("sub"));
  show("input");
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

function openFile(file) {
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    $("code").value = reader.result; // UTF-8; a byte order mark is dropped by the reader
    $("filename").value = file.name;
    updateLineCount();
    hideNotice();
  };
  reader.onerror = () => showNotice("Dosya okunamadı.");
  reader.readAsText(file, "utf-8");
}

async function evaluate() {
  const button = $("evaluate");
  const code = $("code").value;
  const filename = $("filename").value.trim() || "main.py";
  button.disabled = true;
  button.textContent = "Değerlendiriliyor…";
  hideNotice();
  try {
    // a .py file is sent like a paste: the service takes JSON only for now (multipart: docs/tool-api.md, 2.1)
    const {data: submission} = await api("POST", "/submissions", {code, filename});
    storeCode(submission.submission_id, code);
    showEvaluation(submission, code);
  } catch (error) {
    showNotice(errorText(error));
  } finally {
    button.disabled = false;
    button.textContent = "Değerlendir";
  }
}

// ---------------------------------------------------------------- 2. evaluation

async function openSubmission(submissionId) {
  try {
    const {data: submission} = await api("GET", `/submissions/${encodeURIComponent(submissionId)}`);
    showEvaluation(submission, submission.original_code ?? storedCode(submission.submission_id));
  } catch (error) {
    setHash(null);
    show("input");
    showNotice(errorText(error));
  }
}

function showEvaluation(submission, code) {
  state.submission = submission;
  setHash("sub", submission.submission_id);
  show("evaluation");

  const meta = [submission.filename, isNumber(submission.lines) && `${INTEGER.format(submission.lines)} satır`,
                isNumber(submission.sloc) && `${INTEGER.format(submission.sloc)} SLOC`,
                isNumber(submission.evaluation_s) && `değerlendirme ${duration(submission.evaluation_s)}`];
  $("eval-meta").textContent = meta.filter(Boolean).join(" · ");

  const problems = Array.isArray(submission.problems) ? submission.problems : [];
  const box = $("eval-problems");
  box.replaceChildren();
  box.hidden = submission.supported !== false && !problems.length;
  if (!box.hidden) {
    box.append(el("h3", {text: "Bu kod refactor edilemez"}),
               el("ul", null, problems.map((problem) => el("li", null,
                 el("span", {text: PROBLEM_TEXT[problem.code] || `Sorun: ${problem.code}`}),
                 problem.message && el("code", {class: "detail", text: problem.line ? `satır ${problem.line}: ${problem.message}` : problem.message})))));
  }

  const metrics = submission.metrics && typeof submission.metrics === "object" ? submission.metrics : null;
  $("eval-metrics").replaceChildren(...METRICS.map((metric) => el("div", {class: "metric"},
    el("div", {class: "metric-name", text: metric.name}),
    el("div", {class: "metric-value", text: number(metrics ? metrics[metric.key] : null, metric)}),
    el("div", {class: "metric-note", text: `${metric.note}, ${metric.higherIsBetter ? "yüksek" : "düşük"} daha iyi`}))));
  $("eval-empty").hidden = Boolean(metrics);

  const marked = problems.filter((p) => isNumber(p.line)).map((p) => p.line);
  renderCode($("eval-code"), code, marked);
  const hotspots = Array.isArray(submission.hotspots) ? submission.hotspots : [];
  $("eval-code-note").textContent = code != null && hotspots.length ? "Bir fonksiyona tıklayınca kodda işaretlenir" : "";
  renderHotspots(hotspots, Boolean(metrics));
  renderSmells(submission, Boolean(metrics));

  const refactor = $("refactor");
  refactor.disabled = submission.supported === false;
  refactor.title = refactor.disabled ? "Kodda sorun olduğu için refactor başlatılamaz" : "";
  $("eval-choice").textContent = `${APPROACH_TEXT[selected("approach")]} · ${MODEL_TEXT[selected("model")]}`;
}

function renderCode(container, code, marked = []) {
  container.replaceChildren();
  if (code == null) {
    container.append(el("p", {class: "empty pad", text: "Kod bu sekmede yok: servis kodu geri vermiyor. Kodu yeniden yapıştırıp değerlendirin."}));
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

function renderHotspots(hotspots, analyzed) {
  const list = $("hotspots");
  const reason = $("hotspot-reason");
  list.replaceChildren();
  reason.hidden = true;
  if (!hotspots.length) {
    list.append(el("li", {class: "empty", text: analyzed ? "Fonksiyon bulunmadı." : "Analizör sonucu yok."}));
    return;
  }
  for (const spot of hotspots.slice(0, 5)) {
    const lines = isNumber(spot.line) ? `satır ${spot.line}${isNumber(spot.end_line) ? "–" + spot.end_line : ""}` : "";
    const button = el("button", {type: "button", class: "hotspot", "aria-pressed": "false"},
      el("span", {class: "hotspot-name", text: spot.unit || "?"}),
      el("span", {class: "hotspot-score", text: `puan ${number(spot.problem_score)}`}),
      el("span", {class: "hotspot-meta", text: [lines, isNumber(spot.cc) && `CC ${spot.cc}`,
                                                isNumber(spot.cognitive) && `bilişsel ${spot.cognitive}`].filter(Boolean).join(" · ")}));
    button.addEventListener("click", () => {
      for (const other of list.querySelectorAll(".hotspot")) other.setAttribute("aria-pressed", "false");
      button.setAttribute("aria-pressed", "true");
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
  reason.replaceChildren(
    el("h4", {text: `Neden ${spot.unit || "bu fonksiyon"}?`}),
    rows.length ? el("table", {class: "parts"}, el("tbody", null, rows,
      el("tr", {class: "total"}, el("th", {scope: "row", text: "Sorun puanı"}), el("td", {text: number(spot.problem_score)}))))
                : el("p", {class: "empty", text: "Puanın parçaları yok."}),
    Array.isArray(spot.smells) && spot.smells.length ? el("p", {class: "muted", text: `Kod kokuları: ${spot.smells.join(", ")}`}) : null);
  reason.hidden = false;
}

function renderSmells(submission, analyzed) {
  const smells = (Array.isArray(submission.modules) ? submission.modules : [])
    .flatMap((module) => (Array.isArray(module.smells) ? module.smells : []))
    .sort((a, b) => (a.line || 0) - (b.line || 0));
  const box = $("smells");
  box.replaceChildren();
  if (!smells.length) {
    box.append(el("p", {class: "empty", text: analyzed ? "Kod kokusu bulunmadı." : "Analizör sonucu yok."}));
    return;
  }
  const rows = smells.map((smell) => {
    const row = el("tr", {class: isNumber(smell.line) ? "is-clickable" : null, tabindex: isNumber(smell.line) ? "0" : null},
      el("td", null, el("code", {text: smell.id || ""})),
      el("td", {text: smell.name || ""}),
      el("td", {text: smell.rule || ""}),
      el("td", {text: smell.unit || smell.path || ""}),
      el("td", {class: "num", text: isNumber(smell.line) ? smell.line : ""}));
    if (isNumber(smell.line)) {
      const mark = () => highlight($("eval-code"), smell.line, smell.line);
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
  const button = $("refactor");
  button.disabled = true;
  hideNotice();
  try {
    const {status, data: job} = await api("POST", "/jobs", {
      submission_id: submission.submission_id, mode: "quick", approach: selected("approach"), model: selected("model"),
    });
    state.job = job;
    // a cached result comes back finished with 200 (docs/tool-api.md, 2.2)
    if (status === 200 || FINISHED.includes(job.status)) showResult(job);
    else showProgress(job);
  } catch (error) {
    showNotice(errorText(error));
  } finally {
    button.disabled = submission.supported === false;
  }
}

// ---------------------------------------------------------------- 3. progress (docs/tool-api.md, section 4)

async function resumeJob(jobId) {
  try {
    const {data: job} = await api("GET", `/jobs/${encodeURIComponent(jobId)}`);
    state.job = job;
    if (FINISHED.includes(job.status)) showResult(job);
    else showProgress(job);
  } catch (error) {
    setHash(null);
    show("input");
    showNotice(errorText(error));
  }
}

function showProgress(job) {
  state.job = job;
  state.shownResult = null;
  state.progress = {status: job.status, resetsAt: null, tests: {}, step: null, attempt: 1, module: null,
                    outcome: null, finished: null, lost: false};
  setHash("job", job.job_id);
  show("progress");
  $("progress-meta").textContent = [job.filename, approachesOf(job).map((a) => APPROACH_TEXT[a] || a).join(", "),
                                    MODEL_TEXT[job.model] || job.model].filter(Boolean).join(" · ");
  $("event-log").replaceChildren();
  resetCancel();
  startClock(job);
  renderProgress();
  openStream(job.job_id);
}

function startClock(job) {
  stopClock();
  // from the job's own times, so a reload shows the same value
  const since = Date.parse(job.started_at || job.created_at);
  const tick = () => {
    $("elapsed").textContent = `Geçen süre ${Number.isNaN(since) ? "—" : clock((Date.now() - since) / 1000)}`;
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
    handler(data);
  });
  on("status", onStatus);
  on("tests", onTests);
  on("step", onStep);
  on("module_done", onModuleDone);
  on("run_done", (data) => log(data.at, `${APPROACH_TEXT[data.approach] || data.approach} bitti (${STATUS_TEXT[data.status] || data.status})`));
  on("error", (data) => log(data.at, `Hata: ${data.message || data.code}`, "bad")); // the service's own `error` event
  on("job_done", onJobDone);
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
  log(data.at, data.cached ? "Önbellekteki sonuç kullanıldı" : `Durum: ${STATUS_TEXT[data.status] || data.status}`);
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
  const text = {running: "Testler üretiliyor", done: `Testler hazır${coverage}`, failed: "Test üretimi başarısız"};
  log(data.at, `${text[data.status] || `Testler: ${data.status}`}${data.module ? ` (${data.module})` : ""}`,
      data.status === "failed" ? "bad" : null);
  renderProgress();
}

function onStep(data) {
  const progress = state.progress;
  progress.step = data.step;
  progress.module = data.module || progress.module;
  progress.outcome = null;
  if (isNumber(data.attempt)) progress.attempt = data.attempt;
  const attempt = `deneme ${progress.attempt}`;
  const text = {
    refactor: `Refactor başladı (${attempt})`,
    waiting_tests: "Stopper üretilen testleri bekliyor",
    stopper: `Stopper çalışıyor: testler ve imza kontrolü (${attempt})`,
    retry: `Deneme ${progress.attempt}/3 başladı; önceki deneme geri alındı`,
  };
  log(data.at, text[data.step] || `Adım: ${data.step}`);
  renderProgress();
}

function onModuleDone(data) {
  state.progress.step = "module_done";
  state.progress.outcome = data.outcome;
  log(data.at, `${data.module || "Modül"}: ${OUTCOME_TEXT[data.outcome] || data.outcome}`,
      data.outcome === "accepted" ? "good" : "bad");
  renderProgress();
}

function onJobDone(data) {
  closeStream();
  stopClock();
  state.progress.finished = data.status;
  log(data.at, `İş bitti: ${STATUS_TEXT[data.status] || data.status}`);
  renderProgress();
  refreshAndShowResult(state.job.job_id);
}

async function refreshAndShowResult(jobId) {
  try {
    const {data: job} = await api("GET", `/jobs/${encodeURIComponent(jobId)}`);
    showResult(job);
  } catch (error) {
    showNotice(errorText(error));
  }
}

/** The steps "Testler üretiliyor → Refactor → Stopper → (Deneme 2/3) → Bitti", rebuilt from the events so far. */
function renderProgress() {
  const progress = state.progress;
  const finished = progress.finished;
  $("progress-title").textContent = finished ? STATUS_TEXT[finished] || "Bitti" : "Refactor sürüyor";
  const quota = $("quota");
  quota.hidden = progress.status !== "waiting_quota" || Boolean(finished);
  if (!quota.hidden) {
    const at = new Date(progress.resetsAt || "");
    const when = Number.isNaN(at.getTime()) ? "" : at.toLocaleTimeString("tr-TR", {hour: "2-digit", minute: "2-digit"});
    quota.textContent = `Kota doldu, pencere açılınca devam edecek${when ? ` (yaklaşık ${when})` : ""}.`;
  }
  $("progress-status").textContent = quota.hidden ? STATUS_TEXT[progress.status] || progress.status || "" : "";

  const tests = Object.values(progress.tests);
  const testState = !tests.length ? "pending"
    : tests.some((t) => t.status === "failed") ? "error"
    : tests.every((t) => t.status === "done") ? "done" : "active";
  const coverage = tests.map((t) => t.coverage).filter(isNumber);
  const step = progress.step;
  const afterRefactor = ["waiting_tests", "stopper", "module_done"].includes(step);
  const steps = [
    {label: testState === "done" ? "Testler hazır" : "Testler üretiliyor", state: testState,
     detail: coverage.length ? `Satır kapsamı ${coverage.map((c) => number(c, {percent: true})).join(", ")}`
       : testState === "error" ? "Test üretimi başarısız"
       : testState === "pending" && finished ? "test bilgisi gelmedi" : ""},
    {label: "Refactor", state: step === "refactor" ? "active" : afterRefactor ? "done" : "pending",
     detail: [progress.module, step === "refactor" && progress.attempt > 1 && `deneme ${progress.attempt}`].filter(Boolean).join(" · ")},
    {label: "Stopper", state: step === "waiting_tests" || step === "stopper" ? "active" : step === "module_done" ? "done" : "pending",
     detail: step === "waiting_tests" ? "üretilen testler bekleniyor"
       : step === "stopper" ? "testler ve imza kontrolü"
       : step === "module_done" ? OUTCOME_TEXT[progress.outcome] || "" : ""},
  ];
  if (progress.attempt > 1) {
    steps.push({label: `Deneme ${progress.attempt}/3`, state: finished ? "done" : "active",
                detail: "önceki deneme geri alındı"});
  }
  steps.push({label: "Bitti", state: !finished ? "pending" : finished === "done" ? "done" : "error",
              detail: finished && finished !== "done" ? STATUS_TEXT[finished] : ""});
  if (finished) {
    for (const item of steps) if (item.state === "active") item.state = "done";
  }
  const stateText = {pending: "bekliyor", active: "sürüyor", done: "tamam", error: "sorun"};
  $("steps").replaceChildren(...steps.map((item) => el("li", {class: `step is-${item.state}`},
    el("span", {class: "step-dot", "aria-hidden": "true"}),
    el("span", {class: "step-label", text: item.label}),
    el("span", {class: "visually-hidden", text: ` (${stateText[item.state]})`}),
    item.detail ? el("span", {class: "step-detail", text: item.detail}) : null)));
  $("cancel").hidden = Boolean(finished);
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
    button.textContent = "Emin misiniz? İşi durdur";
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
    showResult(job);
  } catch (error) {
    if (error.code === "job_finished") { // it finished in the meantime: show its result
      await refreshAndShowResult(jobId);
      showNotice("İş zaten bitmişti; sonucu gösteriliyor.", "info");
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
  setHash("job", job.job_id);
  show("result");

  const started = Date.parse(job.started_at || job.created_at), finished = Date.parse(job.finished_at);
  const meta = [job.filename, approachesOf(job).map((a) => APPROACH_TEXT[a] || a).join(", "), MODEL_TEXT[job.model] || job.model,
                !Number.isNaN(started) && !Number.isNaN(finished) && !job.cached && `süre ${clock((finished - started) / 1000)}`];
  $("result-meta").textContent = meta.filter(Boolean).join(" · ");
  $("result-engine").textContent = job.engine_version ? `Motor sürümü: ${job.engine_version}` : "";

  const message = $("result-job");
  message.replaceChildren();
  if (job.cached) {
    message.append(el("div", {class: "banner info", text: "Önbellekten: aynı kod, yaklaşım ve model daha önce koşulmuştu; sonuç yeniden üretilmedi."}));
  }
  if (job.status === "failed") {
    const error = job.error || {};
    message.append(el("div", {class: "banner bad"}, el("strong", {text: "İş bir sistem hatasıyla bitti. "}),
      el("span", {text: ERROR_TEXT[error.code] || ""}), error.message ? el("code", {class: "detail", text: error.message}) : null));
  } else if (job.status === "cancelled") {
    message.append(el("div", {class: "banner warn", text: "İş iptal edildi." +
      (hasModules(job) ? " Bitmeden önceki sonuçlar aşağıda." : " Sonuç yok.")}));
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
  if (state.shownResult !== job.job_id) return; // the screen changed while waiting
  const original = (submission && typeof submission.original_code === "string") ? submission.original_code : storedCode(job.submission_id);
  const oneModule = runs.length === 1 && (runs[0].modules || []).length === 1;
  for (const run of runs) {
    if (runs.length > 1) container.append(el("h3", {class: "run-title", text: APPROACH_TEXT[run.approach] || run.approach}));
    for (const module of run.modules || []) {
      container.append(renderModule(job, run, module, oneModule ? original : null));
    }
    const notes = [...(run.errors || []), ...(run.notes || [])];
    if (notes.length) {
      container.append(el("div", {class: "panel notes"}, el("h4", {text: "Motorun notları"}),
        el("ul", null, notes.map((n) => el("li", null, el("code", {text: typeof n === "string" ? n : `${n.code || ""}: ${n.message || ""}`}))))));
    }
  }
}

function hasModules(job) {
  return (job.runs || []).some((run) => (run.modules || []).length);
}

function renderModule(job, run, module, original) {
  const outcome = module.outcome;
  const card = el("article", {class: "panel module"});
  const file = module.path || ((job.modules || []).length <= 1 && job.filename) || `${module.module}.py`;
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
      text: `Bazı metrikler kötüleşti${names ? `: ${names}` : ""}. Bu bir ret sebebi değil; değişiklik ${ran ? "testlerden ve imza kontrolünden" : "imza kontrolünden"} geçti.`}));
  }
  for (const other of warnings.filter((w) => w !== "metrics_worse")) {
    card.append(el("div", {class: "banner warn", text: `Uyarı: ${other}`}));
  }

  if (outcome === "accepted") {
    card.append(renderDiff(module, file, original));
  } else {
    card.append(el("div", {class: "banner bad reason-box"},
      el("strong", {text: `${OUTCOME_TEXT[outcome] || "Sonuç"}: `}),
      el("span", {text: REASON_TEXT[module.reason] || (module.reason ? `Neden: ${module.reason}` : "Neden bildirilmedi.")})));
  }

  if (outcome === "accepted") card.append(renderMetricChanges(module.before, module.after, worse)); // else the code is unchanged
  card.append(el("div", {class: "facts"},
    renderTests(module, tests),
    renderSignature(module.signature_check),
    renderTimes(module.seconds),
    renderCost(module.cost)));
  const smells = renderSmellCounts(module.smells_before, module.smells_after);
  if (smells) card.append(smells);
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
      el("div", {class: "metric-name", text: metric.name}),
      el("div", {class: "metric-pair"},
        el("span", {class: "before", text: number(a, metric)}), el("span", {class: "arrow", text: " → "}),
        el("span", {class: "after", text: number(b, metric)})),
      el("div", {class: "metric-delta", text: change ? `${signed(change.delta, metric)} · ${verdict}` : "—"}),
      el("div", {class: "metric-note", text: `${metric.higherIsBetter ? "yüksek" : "düşük"} daha iyi`})));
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
  const text = (metric.integer ? INTEGER : DECIMAL).format(Math.abs(delta));
  const sign = delta > 0 ? "+" : delta < 0 ? "−" : "±";
  return metric.percent ? `${sign}${text} puan` : `${sign}${text}`;
}

function fact(title, ...children) {
  return el("section", {class: "fact"}, el("h4", {text: title}), ...children);
}

/** Whether any generated test ran on the new code; 0 of 0 is never shown as a pass. */
function testsRan(module) {
  const run = module.tests_run || {};
  return (run.passed || 0) + (run.failed || 0) > 0;
}

function noTestsWarning(module, tests) {
  const run = module.tests_run || {};
  const generated = isNumber(run.files) ? run.files > 0 : Boolean(tests && tests.status === "done");
  const waited = module.seconds && module.seconds.waiting_tests;
  return el("div", {class: "banner warn"},
    el("strong", {text: generated ? "Testler koşulamadı: " : "Testler üretilemedi: "}),
    el("span", {text: `davranış testlerle kontrol edilmedi${module.signature_check ? ", yalnızca imza kontrolü yapıldı" : ""}.`}),
    isNumber(waited) && waited > 0 ? el("span", {text: ` Stopper üretilen testleri ${duration(waited)} bekledi.`}) : null,
    run.error ? el("code", {class: "detail", text: run.error}) : null);
}

function renderTests(module, tests) {
  const run = module.tests_run || {};
  const items = [];
  if (testsRan(module)) {
    items.push(el("p", {class: run.failed ? "bad-text" : "good-text"},
                  `${INTEGER.format(run.passed || 0)} geçti · ${INTEGER.format(run.failed || 0)} kaldı`));
  } else {
    items.push(el("p", {class: "warn-text", text: run.files === 0 ? "Hiç test koşulmadı (0 test dosyası)." : "Hiç test koşulmadı."}));
  }
  if (run.error) items.push(el("p", {class: "bad-text", text: `Test koşusu hatası: ${run.error}`}));
  if (tests) {
    if (tests.plan) items.push(el("p", {text: `Plan: ${PLAN_TEXT[tests.plan] || tests.plan}`}));
    if (isNumber(tests.line_coverage)) items.push(el("p", {text: `Satır kapsamı: ${number(tests.line_coverage, {percent: true})}`}));
    if (tests.coverage_warning && tests.status !== "failed") {
      items.push(el("p", {class: "warn-text", text: "Kapsam düşük: davranış kısmen kontrol edildi."}));
    }
    const kept = tests.kept && typeof tests.kept === "object" ? tests.kept : null;
    if (kept) {
      const parts = [isNumber(kept.pynguin) && `Pynguin ${kept.pynguin}`, isNumber(kept.claude) && `Claude ${kept.claude}`,
                     isNumber(tests.dropped) && `atılan ${tests.dropped}`].filter(Boolean);
      if (parts.length) items.push(el("p", {class: "muted", text: `Tutulan testler: ${parts.join(" · ")}`}));
    }
    const generation = {pending: "bekliyor", running: "sürüyor", failed: "başarısız"}[tests.status] || tests.status;
    if (tests.status && tests.status !== "done") items.push(el("p", {class: "warn-text", text: `Test üretimi: ${generation}.`}));
  } else {
    items.push(el("p", {class: "muted", text: "Üretilen testlerin bilgisi yok."}));
  }
  return fact("Testler", items);
}

function renderSignature(check) {
  if (!check || typeof check !== "object") return fact("İmza kontrolü", el("p", {class: "muted", text: "Bilgi yok."}));
  const changed = Array.isArray(check.changed) ? check.changed : [];
  if (check.ok && !changed.length) {
    return fact("İmza kontrolü", el("p", {class: "good-text", text: "Genel arayüz korundu: public fonksiyon ve sınıf imzaları aynı."}));
  }
  return fact("İmza kontrolü", el("p", {class: "bad-text", text: "İmzalar değişti:"}),
              el("ul", {class: "plain"}, changed.map((c) => el("li", null, el("code", {text: c})))));
}

function renderTimes(seconds) {
  const s = seconds && typeof seconds === "object" ? seconds : {};
  const steps = [["Refactor (Claude çağrıları)", s.refactor], ["Üretilen testleri bekleme", s.waiting_tests],
                 ["Stopper (test koşusu)", s.stopper]].filter(([, value]) => isNumber(value));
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
    el("p", {class: "muted small", text: "Max hesabında gerçek ödeme değil; API liste fiyatıyla tahmin."}));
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
  if (original == null) why = "Orijinal kod bu sekmede yok";
  else if (modified == null && files) {
    modified = applyPatch(original, files);
    if (modified == null) why = "Fark, orijinal koda uygulanamadı (satırlar eşleşmiyor)";
  } else if (modified == null) why = "Fark okunamadı";

  const head = el("div", {class: "diff-head"},
    el("strong", {text: "Değişiklikler"}),
    stats ? el("span", {class: "diff-stats"}, el("span", {class: "good-text", text: `+${stats.add}`}), " ",
                                                el("span", {class: "bad-text", text: `−${stats.del}`})) : null);
  const body = el("div", {class: "diff-body"});
  const box = el("div", {class: "diff"}, head, body);
  if (!diff && modified == null) {
    body.append(el("p", {class: "empty pad", text: "Sonuçta fark yok."}));
    return box;
  }
  if (original == null || modified == null) {
    body.append(el("p", {class: "diff-note", text: `${why}; birleşik fark gösteriliyor.`}), renderUnifiedDiff(diff, files));
    return box;
  }

  const labels = el("div", {class: "diff-labels"}, el("span", {text: `Orijinal · ${file}`}), el("span", {text: "Refactor sonrası"}));
  const host = el("div", {class: "diff-host"}, el("p", {class: "empty pad", text: "Fark görünümü yükleniyor…"}));
  body.append(labels, host);
  loadMonaco().then((monaco) => {
    if (!host.isConnected) return;
    host.replaceChildren();
    const editor = monaco.editor.createDiffEditor(host, {
      readOnly: true, originalEditable: false, renderSideBySide: true, automaticLayout: true,
      minimap: {enabled: false}, scrollBeyondLastLine: false, fontSize: 13, ignoreTrimWhitespace: false,
      renderOverviewRuler: true, theme: matchMedia("(prefers-color-scheme: dark)").matches ? "vs-dark" : "vs",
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
    const sideBySide = el("button", {type: "button", class: "ghost small side-toggle", text: "Satır içi göster"});
    sideBySide.addEventListener("click", () => {
      const inline = sideBySide.textContent === "Satır içi göster";
      editor.updateOptions({renderSideBySide: !inline});
      labels.hidden = inline;
      sideBySide.textContent = inline ? "Yan yana göster" : "Satır içi göster";
    });
    const unchanged = el("button", {type: "button", class: "ghost small", text: "Değişmeyenleri gizle"});
    unchanged.addEventListener("click", () => {
      const hide = unchanged.textContent === "Değişmeyenleri gizle";
      editor.updateOptions({hideUnchangedRegions: {enabled: hide}});
      unchanged.textContent = hide ? "Tümünü göster" : "Değişmeyenleri gizle";
    });
    head.append(el("span", {class: "diff-tools"}, unchanged, sideBySide));
  }).catch(() => {
    if (!host.isConnected) return;
    labels.remove();
    host.replaceWith(el("p", {class: "diff-note", text: "Fark görünümü (Monaco) yüklenemedi, internet bağlantısı olmayabilir; birleşik fark gösteriliyor."}),
                     renderUnifiedDiff(diff, files));
  });
  return box;
}

let monacoLoading = null;

function loadMonaco() {
  if (monacoLoading) return monacoLoading;
  monacoLoading = new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("Monaco timed out")), MONACO_TIMEOUT_MS);
    const fail = (error) => {
      clearTimeout(timer);
      reject(error);
    };
    const script = document.createElement("script");
    script.src = `${MONACO_BASE}/vs/loader.js`;
    script.onerror = () => fail(new Error("Monaco loader did not load"));
    script.onload = () => {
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
    document.head.append(script);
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
    are checked, so a removed line "-- x" is never read as a file header). */
function parseUnifiedDiff(text) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  if (lines[lines.length - 1] === "") lines.pop();
  const files = [];
  let file = null, hunk = null, oldLeft = 0, newLeft = 0;
  const newFile = () => {
    file = {oldPath: null, newPath: null, hunks: []};
    files.push(file);
  };
  for (const line of lines) {
    if (hunk && (oldLeft > 0 || newLeft > 0)) {
      const type = line === "" ? " " : line[0]; // some tools drop the space of an empty context line
      if (type === "\\") {
        hunk.lines.push({type, text: line});
        continue;
      }
      if (type === " ") { oldLeft--; newLeft--; } else if (type === "-") oldLeft--; else if (type === "+") newLeft--;
      else return null;
      if (oldLeft < 0 || newLeft < 0) return null;
      hunk.lines.push({type, text: line.slice(1)});
      continue;
    }
    if (line.startsWith("\\")) { // "\ No newline at end of file" after the last line of a hunk
      if (!hunk) return null;
      hunk.lines.push({type: "\\", text: line});
      continue;
    }
    const header = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$/.exec(line);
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
    if (line.startsWith("diff ")) newFile();
    else if (line.startsWith("--- ")) {
      if (!file || file.hunks.length || file.oldPath !== null) newFile();
      file.oldPath = path(line.slice(4));
    } else if (line.startsWith("+++ ")) {
      if (!file || file.hunks.length) return null;
      file.newPath = path(line.slice(4));
    } else if (/^[ +-]/.test(line)) return null; // a diff line outside any hunk
    // other header lines (index, mode, rename) carry nothing needed here
  }
  if (hunk && (oldLeft > 0 || newLeft > 0)) return null; // cut off
  // difflib (tool/refactor/engine.py) writes no "\ No newline" line: its diff just ends without a newline
  const last = hunk && hunk.lines[hunk.lines.length - 1];
  if (last && last.type !== "\\" && !/\n$/.test(text)) hunk.lines.push({type: "\\", text: "\\ No newline at end of file"});
  return files.length ? files : null;
}

/** The original with the diff applied, or null on any mismatch: one file only, hunks in order, every context
    and removed line equal to the original's line at the stated place (no fuzz), and the end-of-file newline. */
function applyPatch(original, files) {
  if (files.length !== 1 || !files[0].hunks.length) return null;
  const source = original.replace(/\r\n?/g, "\n");
  const endsWithNewline = source.endsWith("\n");
  const lines = source === "" ? [] : (endsWithNewline ? source.slice(0, -1) : source).split("\n");
  const out = [];
  let position = 0, oldNoNewline = false, newNoNewline = false, touchesEnd = false;
  for (const hunk of files[0].hunks) {
    const start = hunk.oldCount === 0 ? hunk.oldStart : hunk.oldStart - 1;
    if (start < position || start > lines.length) return null;
    out.push(...lines.slice(position, start));
    position = start;
    if (hunk.newStart !== (hunk.newCount === 0 ? out.length : out.length + 1)) return null;
    let previous = null;
    for (const line of hunk.lines) {
      if (line.type === "\\") {
        if (previous === null) return null;
        if (previous === " " || previous === "-") oldNoNewline = true;
        if (previous === " " || previous === "+") newNoNewline = true;
        continue;
      }
      previous = line.type;
      if (line.type === "+") {
        out.push(line.text);
        continue;
      }
      if (position >= lines.length || lines[position] !== line.text) return null;
      if (line.type === " ") out.push(line.text);
      position++;
    }
    touchesEnd = position === lines.length;
  }
  out.push(...lines.slice(position));
  if (touchesEnd) {
    if (oldNoNewline === endsWithNewline) return null; // the diff's end of file is not the original's
  } else if (oldNoNewline || newNoNewline) return null;
  const newline = touchesEnd ? !newNoNewline : endsWithNewline;
  return out.length ? out.join("\n") + (newline ? "\n" : "") : "";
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
    for (const line of text.replace(/\r\n/g, "\n").split("\n")) {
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
        else if (line.type === "+") row("add", null, newNo++, "+", line.text);
        else if (line.type === "-") row("del", oldNo++, null, "−", line.text);
        else row("ctx", oldNo++, newNo++, "", line.text);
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
      health.docker === true ? "Docker bulundu" : health.docker === false ? "Docker bulunamadı" : null,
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
    $("health").textContent = `Servis: ${parts.filter(Boolean).join(" · ")}`;
  } catch {
    $("health").textContent = "Servis: ulaşılamadı";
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
    $("code").focus();
  });
  $("notice-close").addEventListener("click", hideNotice);
  updateLineCount();
  showHealth();
  route();
});
