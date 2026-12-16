"use strict";
/* Stage 2 (Week 8): the history list (GET /api/jobs, docs/tool-api.md 3.5) and the browser notification when a job
   finishes. Loaded after app.js and uses its helpers. A job goes on with the service when the user leaves its screen;
   the list shows it as running and refreshes itself while some job is open. The notification is asked for only when
   the user turns "Bitince bildir" on; without permission or without the Notification API it stays off, silently.
   Only jobs started in this browser notify (their ids are kept in localStorage). Without a service worker nothing
   notifies once every tab of the tool is closed; the list then shows the result when the page is opened again. */

const MY_JOBS_KEY = "refactor-tool:my-jobs"; // localStorage: open jobs started in this browser (to notify)
const STARTED_KEY = "refactor-tool:started"; // localStorage: every job started here, also finished ("bu tarayıcıdan")
const NOTIFY_KEY = "refactor-tool:notify"; // localStorage: "1" when the user turned the notification on
const REFRESH_MS = 5000; // the list and the open jobs are checked this often
const OPEN_STATUSES = ["queued", "running", "waiting_quota"];

const HISTORY_STATUS = {
  queued: {text: "sırada", kind: ""},
  running: {text: "çalışıyor", kind: "info"},
  waiting_quota: {text: "kota bekliyor", kind: "warn", title: "Kota açılınca kaldığı yerden devam eder"},
  done: {text: "bitti", kind: "good"},
  cancelled: {text: "iptal", kind: ""},
  failed: {text: "hata", kind: "bad"},
};
const MODE_TEXT = {quick: "Tek yöntem", compare: "Karşılaştırma"};
const DATE_TIME = new Intl.DateTimeFormat("tr-TR", {day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit"});

// not `history`: that name is the browser's own (window.history), used by app.js
const jobList = {jobs: null, timer: null, loading: null, error: false, shown: null}; // shown: what the list shows
// job id → number of modules of a zip's job. JobSummary (3.5) has no modules: read once from GET /api/jobs/{id}
const moduleCounts = new Map();

// ---------------------------------------------------------------- jobs started in this browser

function readIds(key) {
  try {
    const ids = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(ids) ? ids.filter((id) => typeof id === "string") : [];
  } catch {
    return [];
  }
}

function saveIds(key, ids, keep) {
  try {
    localStorage.setItem(key, JSON.stringify(ids.slice(-keep)));
  } catch { /* storage blocked: no notification and no "bu tarayıcıdan" for jobs of earlier pages */ }
}

function myJobs() {
  return readIds(MY_JOBS_KEY);
}

/** Called by app.js when this browser starts a job. */
function trackJob(job) {
  if (!job || !job.job_id) return;
  const started = readIds(STARTED_KEY);
  if (!started.includes(job.job_id)) saveIds(STARTED_KEY, [...started, job.job_id], 50);
  if (FINISHED.includes(job.status)) return; // a cached result: nothing to wait for
  const ids = myJobs();
  if (!ids.includes(job.job_id)) saveIds(MY_JOBS_KEY, [...ids, job.job_id], 20);
  scheduleRefresh(0);
}

/** No notification for this job any more (it finished, or the user cancelled it). */
function untrack(jobId) {
  const ids = myJobs();
  if (ids.includes(jobId)) saveIds(MY_JOBS_KEY, ids.filter((id) => id !== jobId), 20);
}

// ---------------------------------------------------------------- the notification

function notificationApi() {
  return typeof window.Notification === "function" ? window.Notification : null;
}

function notifyWanted() {
  let flag = null;
  try {
    flag = localStorage.getItem(NOTIFY_KEY);
  } catch { /* blocked: off */ }
  const api = notificationApi();
  return flag === "1" && Boolean(api) && api.permission === "granted";
}

function setNotifyFlag(on) {
  try {
    if (on) localStorage.setItem(NOTIFY_KEY, "1");
    else localStorage.removeItem(NOTIFY_KEY);
  } catch { /* blocked: the setting lasts for this page only */ }
}

/** The "Bitince bildir" boxes (input, progress and history screens) show one setting. */
function showNotifyToggles(note = "") {
  const api = notificationApi();
  const on = notifyWanted();
  const text = !api ? "bu tarayıcıda yok" : api.permission === "denied" ? "tarayıcıda izin kapalı" : note;
  for (const toggle of document.querySelectorAll(".notify-toggle")) {
    toggle.checked = on;
    toggle.disabled = !api;
    const small = toggle.closest("label").querySelector(".notify-note");
    if (small) small.textContent = text ? `(${text})` : "";
  }
}

async function onNotifyToggle(event) {
  const api = notificationApi();
  if (!event.target.checked || !api) {
    setNotifyFlag(false);
    showNotifyToggles();
    return;
  }
  let permission = api.permission;
  if (permission === "default") {
    try {
      permission = await api.requestPermission(); // asked here only: the user has just clicked the box
    } catch {
      permission = "denied";
    }
  }
  setNotifyFlag(permission === "granted");
  showNotifyToggles(permission === "granted" ? "" : "izin verilmedi");
}

/** Called by app.js on job_done of the job on the screen, and by the refresh for jobs that finished elsewhere. */
function jobFinished(job, status) {
  if (!job || !myJobs().includes(job.job_id)) return;
  untrack(job.job_id);
  // looking at it: its screen is shown, or the address names it (at load, before route() has opened it)
  const opening = new URLSearchParams(location.hash.slice(1)).get("job") === job.job_id;
  const shown = state.job && state.job.job_id === job.job_id && (state.screen === "progress" || state.screen === "result");
  if (document.hidden || !(shown || opening)) notify(job, status);
}

function notify(job, status) {
  const api = notificationApi();
  if (!api || !notifyWanted()) return;
  const what = job.mode === "compare" ? "Karşılaştırma" : "Refactor";
  const title = {done: `${what} bitti`, failed: `${what} hata ile bitti`, cancelled: `${what} iptal edildi`}[status] || `${what}: ${status}`;
  const body = [job.filename, approachesOf(job).map(approachLabel).join(", "), MODEL_TEXT[job.model] || job.model]
    .filter(Boolean).join(" · ");
  const t = (text) => (window.i18n ? window.i18n.t(text) : text); // i18n.js: in English while the page is
  try {
    const notification = new api(t(title), {body: t(body), tag: job.job_id}); // one notification per job, also with several tabs
    notification.onclick = () => {
      window.focus();
      notification.close();
      resumeJob(job.job_id, ++state.navigation); // the result (app.js); a load still running for another address is dropped
    };
  } catch { /* some browsers allow notifications only from a service worker: stay silent */ }
}

// ---------------------------------------------------------------- refresh

/** One check: the list (for the screen and the button) and the jobs of this browser that finished meanwhile. */
async function refreshJobs() {
  if (jobList.loading) return jobList.loading;
  jobList.loading = (async () => {
    try {
      const {data} = await api("GET", "/jobs");
      jobList.jobs = Array.isArray(data) ? data : [];
      jobList.error = false;
    } catch {
      jobList.error = true;
    }
    if (!jobList.error) await checkMyJobs();
    showHistoryCount();
    if (state.screen === "history") renderHistory();
    if (!jobList.error && state.screen === "history") loadModuleCounts(); // not awaited: the list is shown already
  })();
  try {
    await jobList.loading;
  } finally {
    jobList.loading = null;
  }
}

async function checkMyJobs() {
  for (const id of myJobs()) {
    let job = jobList.jobs.find((j) => j.job_id === id);
    if (!job) { // older than the list's 50 jobs, or gone
      try {
        job = (await api("GET", `/jobs/${encodeURIComponent(id)}`)).data;
      } catch (error) {
        if (error.code === "job_not_found") untrack(id);
        continue;
      }
    }
    if (FINISHED.includes(job.status)) jobFinished(job, job.status);
  }
}

/** A zip's job (the service takes any ".zip" as a project): "zip · 3 modül" in the list. */
const isZipJob = (job) => /\.zip$/i.test(job.filename || "");

function moduleCountOf(job) {
  return Array.isArray(job.modules) ? job.modules.length : moduleCounts.get(job.job_id);
}

let countsLoading = false;

/** The module counts of the listed zip jobs, one request per job and only once. */
async function loadModuleCounts() {
  if (countsLoading) return;
  countsLoading = true;
  let found = false;
  try {
    for (const job of (jobList.jobs || []).filter((j) => isZipJob(j) && moduleCountOf(j) === undefined)) {
      try {
        const {data} = await api("GET", `/jobs/${encodeURIComponent(job.job_id)}`);
        moduleCounts.set(job.job_id, Array.isArray(data.modules) ? data.modules.length : null);
      } catch {
        moduleCounts.set(job.job_id, null); // gone or unreadable: "zip" only
      }
      found = true;
    }
  } finally {
    countsLoading = false;
  }
  if (found && state.screen === "history") renderHistory();
}

function openJobs() {
  return (jobList.jobs || []).filter((job) => OPEN_STATUSES.includes(job.status));
}

/** Keeps checking while it is useful: the history screen is visible with an open job, or a job of this browser is
    open (then also in a hidden tab when the notification is on; browsers may slow such timers down to once a minute). */
function refreshNeeded() {
  const visible = !document.hidden;
  if (visible && state.screen === "history" && openJobs().length) return true;
  return myJobs().length > 0 && (visible || notifyWanted());
}

function scheduleRefresh(delay = REFRESH_MS) {
  clearTimeout(jobList.timer);
  jobList.timer = setTimeout(async () => {
    jobList.timer = null;
    await refreshJobs();
    if (refreshNeeded()) scheduleRefresh();
  }, delay);
}

function showHistoryCount() {
  const count = openJobs().length;
  const badge = $("history-count");
  badge.hidden = !count;
  badge.textContent = count ? String(count) : "";
  $("history-open").setAttribute("aria-label", count ? `Geçmiş, ${count} iş sürüyor ya da bekliyor` : "Geçmiş");
}

// ---------------------------------------------------------------- the screen

function showHistory() {
  ++state.navigation; // as route() in app.js: a job or evaluation still loading does not replace this screen
  const url = new URL(location.href);
  url.hash = "history";
  history.replaceState(null, "", url);
  show("history");
  renderHistory();
  scheduleRefresh(0);
}

function renderHistory() {
  const box = $("history-list");
  const jobs = jobList.jobs;
  $("history-status").textContent = jobList.error ? "Servise ulaşılamadı; liste güncel olmayabilir."
    : openJobs().length ? `${openJobs().length} iş sürüyor · liste ${REFRESH_MS / 1000} sn'de bir yenilenir` : "";
  const started = readIds(STARTED_KEY);
  const key = JSON.stringify([jobs, started, [...moduleCounts]]);
  if (key === jobList.shown && box.isConnected && box.childElementCount) return; // unchanged: keep the keyboard focus
  jobList.shown = key;
  const focused = box.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
  if (!jobs) {
    box.replaceChildren(el("p", {class: "empty", text: "Yükleniyor…"}));
    return;
  }
  if (!jobs.length) {
    box.replaceChildren(el("p", {class: "empty", text: "Henüz iş yok."}));
    return;
  }
  const mine = new Set(started);
  const rows = jobs.map((job) => {
    const status = HISTORY_STATUS[job.status] || {text: job.status || "?", kind: ""};
    const approaches = (Array.isArray(job.approaches) ? job.approaches : []).map(approachLabel).join(", ");
    const link = el("a", {href: `#job=${encodeURIComponent(job.job_id)}`, class: "history-file", text: job.filename || job.job_id});
    link.addEventListener("click", (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) return; // a new tab opens it by itself
      event.preventDefault();
      resumeJob(job.job_id, ++state.navigation);
    });
    const date = new Date(job.created_at);
    // one wrapper per cell: on a phone the cell is a two-column grid of its label and this
    const cell = (label, ...children) => el("td", {"data-label": label}, el("span", null, ...children));
    const count = moduleCountOf(job);
    const zip = isZipJob(job) ? `zip${isNumber(count) ? ` · ${INTEGER.format(count)} modül` : ""}` : null;
    return el("tr", null,
      cell("Dosya", link, zip ? el("span", {class: "muted small", text: ` · ${zip}`}) : null,
           mine.has(job.job_id) ? el("span", {class: "muted small", text: " · bu tarayıcıdan"}) : null),
      // one method: its name; a comparison: "Karşılaştırma" and the three below it
      job.mode !== "compare" && approaches ? cell("Yöntem", approaches)
        : cell("Yöntem", el("span", {text: MODE_TEXT[job.mode] || job.mode || "—"}),
               approaches ? el("span", {class: "muted small block", text: approaches}) : null),
      cell("Model", MODEL_TEXT[job.model] || job.model || "—"),
      cell("Durum",
           el("span", {class: `badge ${status.kind}`, title: status.title || null, text: status.text}),
           job.cached ? el("span", {class: "tag", text: "önbellekten"}) : null,
           job.outdated ? el("span", {class: "tag warn", title: "Eski bir motor ya da prompt sürümüyle üretildi", text: "eski sürüm"}) : null),
      cell("Tarih", el("time", {datetime: job.created_at || null, text: Number.isNaN(date.getTime()) ? "—" : DATE_TIME.format(date)})));
  });
  box.replaceChildren(el("table", {class: "history"},
    el("thead", null, el("tr", null, ["Dosya", "Yöntem", "Model", "Durum", "Tarih"].map((h) => el("th", {scope: "col", text: h})))),
    el("tbody", null, rows)));
  if (focused) { // a status changed: the focus goes back to the same job's link
    const again = [...box.querySelectorAll("a.history-file")].find((a) => a.getAttribute("href") === focused);
    if (again) again.focus();
  }
}

// ---------------------------------------------------------------- wiring

document.addEventListener("DOMContentLoaded", () => {
  $("history-open").addEventListener("click", showHistory);
  $("history-refresh").addEventListener("click", () => scheduleRefresh(0));
  $("history-new").addEventListener("click", () => {
    setHash(null);
    show("input");
    $("code").focus();
  });
  for (const toggle of document.querySelectorAll(".notify-toggle")) toggle.addEventListener("change", onNotifyToggle);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) scheduleRefresh(0); // back on the tab: up to date at once
  });
  showNotifyToggles();
  scheduleRefresh(0); // the button's count, and jobs of this browser that finished while the page was closed
});
