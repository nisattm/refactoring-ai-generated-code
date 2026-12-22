"use strict";
/* Stage 3 (Week 8): a project in a zip (docs/tool-api.md 2.1, 3.1). Loaded after app.js, compare.js and preview.js
   and uses their helpers. The service unpacks the zip, finds the modules with the engine's rules and their imports
   inside the project, and suggests some of them; the user adds or removes modules up to 3.000 lines and the job
   gets them in `modules`. The order shown is the engine's (tool/refactor/codemap.py, waves): a module comes after
   every selected module that imports it, and the modules of one wave do not import each other and run at the same
   time. Progress and result have a row per module; a module's result opens in the Stage 1 view (renderModule), in a
   comparison first in the three cards of Stage 2.

   The service returns the modules as they were sent (GET /api/submissions/{id}, `original_modules`, #290): the
   evaluation shows a module's code under its facts, and a result offers its changes one by one as for one file
   (hunks.js). An older service has no such field: then the facts alone and the plain unified diff (app.js,
   renderDiff). */

const PROJECT_MAX_LINES = 10000; // docs/tool-api.md, section 8; tool/server/intake.py
const SELECTED_MAX_LINES = 3000;
const MODULE_MAX_LINES = 1000; // one module, as one file: the engine refuses more (tool/refactor/engine.py, MAX_LINES)
const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;
const SELECTION_KEY = "refactor-tool:selection:"; // sessionStorage, per submission: the selected module names
const ENGINE_PARALLEL = 3; // modules of one wave at the same time: tool/refactor/refactor.py --parallel, default 3

// problems of the whole zip (tool/server/intake.py: unpack, describe_project)
const PROJECT_PROBLEM_TEXT = {
  bad_zip: "Dosya geçerli bir zip değil.",
  empty: "Zip'te refactor edilecek modül yok (yalnızca .py dosyaları açılır; test dosyaları ve __init__.py modül değildir).",
  too_large: "Zip çok büyük: en fazla 2.000 Python dosyası ve açılmış hâlde 50 MB.",
  too_many_lines: `Proje ${INTEGER.format(PROJECT_MAX_LINES)} satır sınırını aşıyor.`,
};
// a module's own problems, short for the list
const MODULE_PROBLEM_TEXT = {
  syntax_error: "Sözdizimi hatası",
  unsupported_import: "Standart kütüphane dışı import",
  not_text: "UTF-8 metin değil",
  empty: "Boş dosya",
  not_python: "Python dosyası değil",
  too_many_lines: "Çok uzun",
  bad_module_name: "Adı import edilemez",
};
// the per-module metrics of the list (docs/tool-api.md 3.1, modules[].metrics); short headers, the full name as title
const MODULE_METRICS = [
  {key: "mean_cc", head: "CC"},
  {key: "mean_cognitive", head: "Bilişsel"},
  {key: "mi_weighted", head: "MI"},
  {key: "duplication_pct", head: "Tekrar"},
  {key: "smell_count", head: "Koku"},
].map((column) => ({...column, metric: METRICS.find((m) => m.key === column.key)}));
const ONE_DECIMAL = new Intl.NumberFormat("tr-TR", {maximumFractionDigits: 1});

function isProject(submission) {
  return Boolean(submission) && submission.kind === "project";
}

/** A job of a zip. Its evaluation says so (kind; an older one without it is a file); without the evaluation: the
    zip's name (the service takes any ".zip" as a project), or more than one module. */
function isProjectJob(job) {
  if (!job) return false;
  const submission = state.submission;
  if (submission && submission.submission_id === job.submission_id) return isProject(submission);
  return /\.zip$/i.test(job.filename || "") || (Array.isArray(job.modules) && job.modules.length > 1);
}

/** "3 modül" for the header of a zip's job, else null. */
function moduleCount(job) {
  return isProjectJob(job) && Array.isArray(job.modules) ? `${INTEGER.format(job.modules.length)} modül` : null;
}

function modulesOf(submission) {
  return submission && Array.isArray(submission.modules) ? submission.modules : [];
}

/** A module's problems; one over the engine's 1.000 lines (tool/refactor/engine.py, MAX_LINES) gets too_many_lines
    here, since the service does not check it per module yet (review of this branch). */
function moduleProblems(module) {
  const problems = Array.isArray(module.problems) ? module.problems : [];
  if (isNumber(module.lines) && module.lines > MODULE_MAX_LINES && !problems.some((p) => p.code === "too_many_lines")) {
    return [...problems, {code: "too_many_lines", message: `${module.lines} lines; the limit is ${MODULE_MAX_LINES}`, path: module.path}];
  }
  return problems;
}

function selectable(submission, module) {
  return submission.supported !== false && module.supported !== false && !moduleProblems(module).length;
}

/** Module name → the project's modules it imports (modules[].imports). */
function edgesOf(submission) {
  return Object.fromEntries(modulesOf(submission).map((m) => [m.name, Array.isArray(m.imports) ? m.imports : []]));
}

/** The engine's order, as tool/refactor/codemap.py waves(): each wave holds the remaining modules that no remaining
    selected module imports; an import cycle is broken by taking the module with the fewest importers alone. */
function waves(selected, edges) {
  const remaining = new Set(selected);
  const order = [];
  while (remaining.size) {
    const imported = new Set();
    for (const source of remaining) {
      for (const target of edges[source] || []) if (remaining.has(target)) imported.add(target);
    }
    let modules = [...remaining].filter((m) => !imported.has(m)).sort();
    const cycle = !modules.length;
    if (cycle) {
      const importers = (m) => [...remaining].filter((s) => (edges[s] || []).includes(m)).length;
      modules = [[...remaining].sort().reduce((best, m) => (importers(m) < importers(best) ? m : best))];
    }
    order.push({modules, cycle});
    for (const m of modules) remaining.delete(m);
  }
  return order;
}

function fileSize(bytes) {
  if (bytes < 1024) return `${INTEGER.format(bytes)} B`;
  return bytes < 1024 * 1024 ? `${ONE_DECIMAL.format(bytes / 1024)} KB` : `${ONE_DECIMAL.format(bytes / 1024 / 1024)} MB`;
}

// ---------------------------------------------------------------- 1. input: the zip

const zipInput = {file: null};

function zipChosen() {
  return Boolean(zipInput.file);
}

function chooseZip(file) {
  if (!file) return;
  // a refused file leaves the earlier choice as it was, and the notice says so
  const kept = zipInput.file ? ` Önceki zip seçili kaldı: ${zipInput.file.name}.` : "";
  if (!/\.zip$/i.test(file.name)) {
    showNotice(`Yalnızca .zip dosyası yüklenebilir.${kept}`);
    return;
  }
  if (file.size > MAX_UPLOAD_BYTES) { // the service's limit (docs/tool-api.md, 2.1): not sent at all
    showNotice(`Zip en fazla 20 MB olabilir; bu dosya ${fileSize(file.size)}.${kept}`);
    return;
  }
  hideNotice();
  zipInput.file = file;
  showZip();
}

function clearZip() {
  if (!zipInput.file) return;
  zipInput.file = null;
  showZip();
}

/** The chosen zip takes the place of the text box; "Kaldır" gives it back with its text. */
function showZip() {
  const file = zipInput.file;
  $("zip-box").hidden = !file;
  $("code").hidden = Boolean(file);
  $("filename-label").hidden = Boolean(file);
  if (!file) {
    updateLineCount();
    return;
  }
  $("zip-name").textContent = file.name;
  $("zip-size").textContent = fileSize(file.size);
  $("line-count").textContent = `${fileSize(file.size)} / 20 MB`;
  $("line-count").classList.remove("is-over");
  $("line-note").hidden = true;
}

async function evaluateZip() {
  const file = zipInput.file;
  const form = new FormData();
  form.append("file", file, file.name);
  const {data: submission} = await api("POST", "/submissions", form); // errors: evaluate() shows them
  showEvaluation(submission, null);
}

// ---------------------------------------------------------------- 2. evaluation: the module list

const selection = {submission: null, chosen: new Set(), open: null};

function savedSelection(submissionId) {
  try {
    const names = JSON.parse(sessionStorage.getItem(SELECTION_KEY + submissionId) || "null");
    return Array.isArray(names) ? names.filter((name) => typeof name === "string") : null;
  } catch {
    return null;
  }
}

function saveSelection() {
  try {
    sessionStorage.setItem(SELECTION_KEY + selection.submission.submission_id, JSON.stringify([...selection.chosen]));
  } catch { /* the suggestion again after a reload */ }
}

/** The suggested modules that can be selected, in their order, as long as the total stays within 3.000 lines: the
    service suggests the 3 longest, which can be more (review of #263). */
function suggestedWithinLimit(submission) {
  const suggested = Array.isArray(submission.suggested_modules) ? submission.suggested_modules : [];
  const chosen = [];
  let lines = 0;
  for (const name of suggested) {
    const module = modulesOf(submission).find((m) => m.name === name);
    if (!module || !selectable(submission, module) || !isNumber(module.lines)) continue;
    if (lines + module.lines > SELECTED_MAX_LINES) continue;
    chosen.push(name);
    lines += module.lines;
  }
  return chosen;
}

/** Called by showEvaluation (app.js) for a zip. The selection is this tab's last one, else the suggestion. */
function renderProject(submission) {
  const usable = new Set(modulesOf(submission).filter((m) => selectable(submission, m)).map((m) => m.name));
  const suggested = Array.isArray(submission.suggested_modules) ? submission.suggested_modules : [];
  selection.submission = submission;
  const saved = savedSelection(submission.submission_id);
  selection.chosen = new Set(saved ? saved.filter((name) => usable.has(name)) : suggestedWithinLimit(submission));
  selection.open = null;
  $("suggested-note").textContent = suggestedText(submission, suggested);
  $("eval-code-title").textContent = "Modül";
  renderModuleTable();
  updateSelection();
  const modules = modulesOf(submission);
  const first = modules.find((m) => selection.chosen.has(m.name)) || modules[0];
  if (first) openModule(first.name);
}

/** Says what "önerilen" means by the data: the problem score once the analyzer sends it, until then the length. */
function suggestedText(submission, suggested) {
  if (!suggested.length) return submission.supported === false ? "" : "Önerilen modül yok.";
  const modules = modulesOf(submission).filter((m) => suggested.includes(m.name));
  const scored = modules.length > 0 && modules.every((m) => isNumber(m.problem_score));
  const blocked = modules.filter((m) => !selectable(submission, m)).length; // e.g. over 1.000 lines
  const left = suggested.length - suggestedWithinLimit(submission).length - blocked;
  return (scored ? `Önerilen: sorun puanı en yüksek ${suggested.length} modül.`
    : `Önerilen: şimdilik en uzun ${suggested.length} modül; sorun puanı gelince en sorunlular önerilecek.`)
    + (blocked ? ` ${blocked} önerilen modül seçilemez; nedeni listede.` : "")
    + (left > 0 ? ` ${left} önerilen modül ${INTEGER.format(SELECTED_MAX_LINES)} satır sınırı yüzünden seçilmedi.` : "")
    + " Modül ekleyip çıkarabilirsiniz.";
}

function renderModuleTable() {
  const submission = selection.submission;
  const suggested = new Set(Array.isArray(submission.suggested_modules) ? submission.suggested_modules : []);
  const rows = modulesOf(submission).map((module) => {
    const usable = selectable(submission, module);
    const box = el("input", {type: "checkbox", disabled: !usable, "aria-label": `${module.name} seç`});
    box.checked = selection.chosen.has(module.name);
    box.addEventListener("change", () => {
      if (box.checked) selection.chosen.add(module.name);
      else selection.chosen.delete(module.name);
      updateSelection();
    });
    const metrics = module.metrics && typeof module.metrics === "object" ? module.metrics : {};
    // one wrapper per cell: on a phone the cell is a two-column grid of its label and this (as the history)
    const cell = (label, className, ...children) => el("td", {"data-label": label, class: className}, el("span", null, ...children));
    const row = el("tr", {"data-module": module.name, tabindex: "0", class: usable ? "is-clickable" : "is-clickable is-unsupported",
                          title: usable ? null : "Seçilemez"},
      el("td", {class: "pick"}, box),
      el("td", {class: "name"},
        el("code", {class: "module-name"}, breakable(module.name)),
        suggested.has(module.name) ? el("span", {class: "tag suggested", text: "önerilen"}) : null,
        el("span", {class: "module-path"}, breakable(module.path || ""))),
      cell("Satır", "num", isNumber(module.lines) ? INTEGER.format(module.lines) : "—"),
      cell("Puan", "num metric-cell", number(module.problem_score)),
      MODULE_METRICS.map((column) => cell(column.head, "num metric-cell", number(metrics[column.key], column.metric))),
      cell("Import ettikleri", "imports", importList(module)),
      cell("Durum", "state", moduleStateText(module, usable)));
    const show = () => {
      openModule(module.name);
      // narrow screens: the facts panel is below the list, out of sight; the focus stays on the row
      if (matchMedia("(max-width: 1000px)").matches) {
        $("eval-grid").scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start"});
      }
    };
    row.addEventListener("click", (event) => {
      if (!event.target.closest("input")) show();
    });
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && event.target === row) show();
    });
    return row;
  });
  const head = (text, title, className) => el("th", {scope: "col", title: title || null, class: className || null, text});
  $("module-table").replaceChildren(el("table", {class: "modules"},
    el("thead", null, el("tr", null,
      el("th", {scope: "col"}, el("span", {class: "visually-hidden", text: "Seç"})),
      head("Modül"), head("Satır", null, "num"), head("Puan", "Sorun puanı", "num metric-cell"),
      MODULE_METRICS.map((c) => head(c.head, `${c.metric.name} (${c.metric.higherIsBetter ? "yüksek" : "düşük"} daha iyi)`, "num metric-cell")),
      head("Import ettikleri", "Projedeki modüllerden import ettikleri"), head("Durum"))),
    el("tbody", null, rows)));
}

/** A module that does not parse imports nothing for the service (codemap.import_edges): its imports are unknown. */
function importsUnknown(module) {
  return Array.isArray(module.problems) && module.problems.some((p) => p.code === "syntax_error" || p.code === "not_text");
}

function importList(module) {
  const imports = Array.isArray(module.imports) ? module.imports : [];
  if (!imports.length) return el("span", {class: "muted", text: importsUnknown(module) ? "bilinmiyor" : "—"});
  return imports.flatMap((name, i) => [i ? ", " : null, el("code", {class: "import", "data-import": name, text: name})]);
}

function moduleStateText(module, usable) {
  const problems = moduleProblems(module);
  if (problems.length) return problems.map((problem) => el("span", {class: "bad-text block", text: moduleProblemText(problem)}));
  return el("span", {class: "muted", text: usable ? "seçilebilir" : "seçilemez"});
}

/** "Standart kütüphane dışı import: numpy · satır 1", "Sözdizimi hatası · satır 3: invalid syntax". */
function moduleProblemText(problem) {
  const name = MODULE_PROBLEM_TEXT[problem.code] || `Sorun: ${problem.code}`;
  const line = problemLine(problem); // app.js
  const message = problem.message || "";
  if (problem.code === "unsupported_import") {
    const found = /'([^']+)'/.exec(message);
    return [`${name}${found ? `: ${found[1]}` : ""}`, isNumber(line) && `satır ${line}`].filter(Boolean).join(" · ");
  }
  if (problem.code === "syntax_error") return `${name} · ${isNumber(line) ? `satır ${line}: ` : ""}${message.replace(/^line \d+: /, "")}`;
  if (problem.code === "too_many_lines") return `${name} · bir modül en fazla ${INTEGER.format(MODULE_MAX_LINES)} satır`;
  return name;
}

/** A module's code as it was sent (Submission.original_modules, #290), or null. */
function originalModule(submission, name) {
  const code = submission && submission.original_modules && typeof submission.original_modules === "object"
    ? submission.original_modules[name] : null;
  return typeof code === "string" ? code : null;
}

/** Shows a module's code (by name, or by path for a smell); its problem lines are marked. */
function openModule(name, path) {
  const submission = selection.submission;
  if (!submission || !isProject(state.submission) || submission.submission_id !== state.submission.submission_id) return;
  const module = modulesOf(submission).find((m) => (name && m.name === name) || (path && m.path === path));
  if (!module) return;
  if (selection.open !== module.name) {
    selection.open = module.name;
    renderModuleInfo(submission, module);
    $("eval-code-note").textContent = module.path || module.name;
  }
  for (const row of document.querySelectorAll("#module-table tr[data-module]")) {
    const open = row.dataset.module === module.name;
    row.classList.toggle("is-open", open);
    if (open) row.setAttribute("aria-current", "true");
    else row.removeAttribute("aria-current");
  }
}

/** A module's facts in the code panel: the service returns no code of a project. */
function renderModuleInfo(submission, module) {
  const usable = selectable(submission, module);
  const problems = moduleProblems(module);
  const imports = Array.isArray(module.imports) ? module.imports : [];
  const importers = modulesOf(submission).filter((m) => Array.isArray(m.imports) && m.imports.includes(module.name)).map((m) => m.name);
  const names = (list, none) => (list.length ? list.flatMap((name, i) => [i ? ", " : null, el("code", {text: name})])
                                             : el("span", {class: "muted", text: none}));
  const metrics = module.metrics && typeof module.metrics === "object" ? module.metrics : null;
  const smells = Array.isArray(module.smells) ? module.smells : [];
  const rows = [
    ["Modül", el("code", {text: module.name})],
    ["Yol", el("code", {text: module.path || "—"})],
    ["Satır", isNumber(module.lines) ? INTEGER.format(module.lines) : "—"],
    ["Durum", problems.length ? problems.map((p) => el("span", {class: "bad-text block", text: moduleProblemText(p)}))
                              : el("span", {class: usable ? null : "muted", text: usable ? "Seçilebilir" : "Seçilemez"})],
    ["Import ettikleri", names(imports, importsUnknown(module) ? "bilinmiyor (kod okunamadı)" : "projeden import yok")],
    ["Onu import edenler", names(importers, "yok")],
    ["Sorun puanı", number(module.problem_score)],
    ["Metrikler", metrics ? METRICS.map((m) => `${m.name} ${number(metrics[m.key], m)}`).join(" · ") : el("span", {class: "muted", text: "Ölçüm yok."})],
    ["Kod kokuları", smells.length ? `${INTEGER.format(smells.length)} koku` : el("span", {class: "muted", text: metrics ? "yok" : "—"})],
  ];
  const code = originalModule(submission, module.name);
  const lines = el("div", {class: "module-code"});
  if (code != null) {
    renderCode(lines, code, problems.map((p) => p.line).filter(isNumber)); // app.js: numbered lines
  }
  $("eval-code").setAttribute("aria-label", code != null ? "Modülün bilgileri ve kodu" : "Modülün bilgileri");
  $("eval-code").replaceChildren(el("div", {class: "module-info"},
    el("dl", null, rows.flatMap(([term, value]) => [el("dt", {text: term}), el("dd", null, value)])),
    code != null ? null
      : el("p", {class: "hint", text: "Projenin kodu servisten gelmiyor; burada modülün bilgileri var. Sonuç ekranında yalnızca değişikliklerin farkı görünür."})),
    code != null ? lines : null);
}

function selectedLines() {
  return modulesOf(selection.submission).filter((m) => selection.chosen.has(m.name))
    .reduce((sum, m) => sum + (isNumber(m.lines) ? m.lines : 0), 0);
}

/** Why the selection cannot start a job, or "". */
function selectionProblem() {
  if (!selection.submission) return "Modül seçilmedi.";
  if (!selection.chosen.size) return "En az bir modül seçin.";
  const lines = selectedLines();
  return lines > SELECTED_MAX_LINES
    ? `Seçilen modüller ${INTEGER.format(lines)} satır; sınır ${INTEGER.format(SELECTED_MAX_LINES)}. Modül çıkarın.` : "";
}

/** The selected modules in the engine's order (sent in this order; the engine orders them again itself). */
function selectedModules() {
  return waves([...selection.chosen], edgesOf(selection.submission)).flatMap((wave) => wave.modules);
}

function updateSelection() {
  const submission = selection.submission;
  const lines = selectedLines();
  const over = lines > SELECTED_MAX_LINES;
  const total = $("selection-lines");
  total.textContent = `Seçilen: ${INTEGER.format(selection.chosen.size)} modül · ${INTEGER.format(lines)} / ${INTEGER.format(SELECTED_MAX_LINES)} satır`;
  total.classList.toggle("is-over", over);
  const problem = submission.supported === false ? "" : selectionProblem();
  $("selection-note").hidden = !problem;
  $("selection-note").textContent = problem;
  for (const row of document.querySelectorAll("#module-table tr[data-module]")) {
    const chosen = selection.chosen.has(row.dataset.module);
    row.classList.toggle("is-chosen", chosen);
    const box = row.querySelector("input[type=checkbox]");
    if (box) box.checked = chosen;
  }
  for (const code of document.querySelectorAll("#module-table code.import")) {
    code.classList.toggle("is-chosen", selection.chosen.has(code.dataset.import));
  }
  $("select-suggested").disabled = submission.supported === false;
  $("select-none").disabled = !selection.chosen.size;
  renderOrder();
  saveSelection();
  updateRefactor(); // app.js
}

function renderOrder() {
  const list = $("order");
  if (!selection.chosen.size) {
    list.replaceChildren(el("li", {class: "empty", text: "Modül seçilmedi."}));
    return;
  }
  const order = waves([...selection.chosen], edgesOf(selection.submission));
  list.replaceChildren(...order.map((wave, i) => el("li", null,
    el("span", {class: "order-step", text: String(i + 1)}),
    el("span", {class: "order-modules"},
      wave.modules.flatMap((m, j) => [j ? ", " : null, el("code", {text: m})]),
      wave.modules.length > 1 ? el("span", {class: "muted", text: wave.modules.length > ENGINE_PARALLEL
        ? ` · en fazla ${ENGINE_PARALLEL}'ü aynı anda` : " · aynı anda"}) : null,
      wave.cycle ? el("span", {class: "warn-text", title: "Bu modüller birbirini import ediyor; en az import edilen önce alınır.",
                               text: " · import döngüsü"}) : null))));
}

// ---------------------------------------------------------------- 3. progress: a row per module

/** The step of one module in one approach (the fields of trackEvent in app.js). */
function moduleProgress(approach, module) {
  const all = state.progress.modules || (state.progress.modules = {});
  const key = approach || approachesOf(state.job)[0] || "";
  const lane = all[key] || (all[key] = {});
  return lane[module] || (lane[module] = {step: null, attempt: 1, module, outcome: null, finished: null, reviewed: false, returned: false});
}

/** Called by app.js for every event of the stream, before its own handler. */
function trackModule(name, data) {
  if (!state.progress || !isProjectJob(state.job) || typeof data.module !== "string") return;
  if (name === "step" || name === "module_done") trackEvent(moduleProgress(data.approach, data.module), name, data);
}

/** The job's modules in the engine's order with their wave, once the evaluation (the imports) is there. */
function jobModules(job) {
  const names = Array.isArray(job.modules) ? job.modules : [];
  const submission = state.submission && state.submission.submission_id === job.submission_id ? state.submission : null;
  if (!submission) return names.map((name) => ({name, wave: null}));
  const order = waves(names, edgesOf(submission));
  return order.flatMap((wave, i) => wave.modules.map((name) => ({name, wave: order.length > 1 ? i + 1 : null})));
}

/** The evaluation of a job opened by its address: for the order of its modules. */
async function loadOrder(job) {
  if (state.submission && state.submission.submission_id === job.submission_id) return;
  try {
    const {data: submission} = await api("GET", `/submissions/${encodeURIComponent(job.submission_id)}`);
    if (!state.job || state.job.job_id !== job.job_id) return;
    state.submission = submission;
    if (state.screen === "progress") renderProgress();
  } catch { /* the rows stay in the job's order */ }
}

function doneCount(approach) {
  const rows = (state.progress.modules || {})[approach] || {};
  return (state.job.modules || []).filter((name) => rows[name] && rows[name].outcome).length;
}

function doneText(approach) {
  return `${doneCount(approach)} / ${(state.job.modules || []).length} modül bitti`;
}

/** The test step of a zip: "3 / 4 modül hazır · 1 başarısız". A module whose generation failed is refactored
    without tests (its row and result say so), so it does not fail the step; only all failing does. */
function projectTestsStep(finished) {
  const tests = state.progress.tests;
  const names = state.job.modules || [];
  const ready = names.filter((name) => tests[name] && tests[name].status === "done").length;
  const failed = names.filter((name) => tests[name] && tests[name].status === "failed").length;
  const started = names.some((name) => tests[name]);
  const settled = names.length > 0 && ready + failed === names.length;
  const detail = started ? `${ready} / ${names.length} modül hazır${failed ? ` · ${failed} başarısız` : ""}`
    : finished ? "bilgi gelmedi" : "";
  if (settled && !ready) return {label: "Test üretimi başarısız", state: "error", detail, about: STEP_ABOUT.tests};
  return {label: settled ? "Testler hazır" : "Testler üretiliyor", state: settled ? "done" : started ? "active" : "pending", detail,
          about: STEP_ABOUT.tests}; // work.js
}

/** The middle step of a quick job of a zip. */
function modulesSummaryStep(finished, approach) {
  const n = (state.job.modules || []).length, done = doneCount(approach);
  const started = Object.values((state.progress.modules || {})[approach] || {}).some((m) => m.step);
  return {label: "Modüller", state: finished || (n && done === n) ? "done" : started ? "active" : "pending", detail: doneText(approach),
          about: `${STEP_ABOUT.modules} ${refactorAbout(approach)} ${STEP_ABOUT.stopper}`};
}

function renderModuleProgress(finished) {
  const approach = approachesOf(state.job)[0];
  $("module-progress").replaceChildren(
    el("div", {class: "panel-head"}, el("h3", {text: "Modüller"}), el("span", {class: "muted small", text: doneText(approach)})),
    moduleRows(approach, finished));
}

/** A lane of a comparison of a zip (compare.js renderLanes): its module rows instead of one module's steps. */
function projectLane(approach, lane, finished) {
  const ended = lane.finished || finished;
  const n = (state.job.modules || []).length;
  const accepted = Object.values((state.progress.modules || {})[approach] || {}).filter((m) => m.outcome === "accepted").length;
  const badge = lane.finished ? el("span", {class: `badge ${lane.finished === "done" ? "" : "bad"}`,
                                            text: lane.finished === "done" ? `${accepted} / ${n} geçti` : STATUS_TEXT[lane.finished] || lane.finished})
    : finished ? el("span", {class: "badge bad", text: "durdu"})
    : el("span", {class: "badge", text: lane.step ? "sürüyor" : "sırada"});
  return el("section", {class: "panel lane", "aria-label": approachLabel(approach)},
    el("div", {class: "lane-head"}, approachHeading("h3", approach), badge),
    el("p", {class: "muted small", text: doneText(approach)}),
    moduleRows(approach, ended));
}

function moduleRows(approach, finished) {
  const stateText = {pending: "bekliyor", active: "sürüyor", done: "tamam", error: "sorun"};
  return el("ol", {class: "module-rows", "aria-label": `${APPROACH_TEXT[approach] || approach}: modüller`},
    jobModules(state.job).map(({name, wave}) => {
      const target = ((state.progress.modules || {})[approach] || {})[name] || null;
      const status = moduleStatus(target, state.progress.tests[name], finished);
      return el("li", {class: `module-row is-${status.state}`},
        el("span", {class: "step-dot", "aria-hidden": "true"}),
        el("code", {class: "module-row-name", text: name}),
        el("span", {class: "module-row-status", text: status.text}),
        el("span", {class: "visually-hidden", text: ` (${stateText[status.state]})`}),
        wave ? el("span", {class: "module-row-wave", title: "Çalışma sırasındaki adımı", text: `${wave}. adım`}) : null,
        modulePreview(approach, name)); // preview.js
    }));
}

function moduleStatus(target, tests, finished) {
  if (target && target.outcome) {
    return {state: target.outcome === "accepted" ? "done" : "error", text: OUTCOME_TEXT[target.outcome] || target.outcome};
  }
  const step = target && target.step;
  if (finished) return {state: finished === "done" ? "pending" : "error", text: step ? "Bitmeden durdu" : "Başlamadı"};
  if (step) {
    const attempt = target.attempt > 1 ? ` (deneme ${target.attempt})` : "";
    const text = {
      refactor: target.returned ? "İnceleme geri gönderdi, yeniden düzenleniyor" : "Claude düzenliyor",
      review: "İnceleniyor", waiting_tests: "Kontrol, üretilen testleri bekliyor", stopper: "Kontrol: testler ve imza",
      retry: "Önceki deneme geri alındı",
    }[step] || `Adım: ${step}`;
    return {state: "active", text: text + attempt};
  }
  if (tests && tests.status === "running") return {state: "active", text: "Testler üretiliyor"};
  if (tests && tests.status === "failed") return {state: "pending", text: "Test üretilemedi · sırada"};
  if (tests && tests.status === "done") {
    return {state: "pending", text: `Testler hazır${isNumber(tests.coverage) ? `, kapsam ${number(tests.coverage, {percent: true})}` : ""} · sırada`};
  }
  return {state: "pending", text: "Sırada"};
}

// ---------------------------------------------------------------- 4. result: a list of modules

/** Called by showResult (app.js) for a zip's job. */
function renderProjectResult(job, container, submission) {
  const runs = Array.isArray(job.runs) ? job.runs : [];
  if (!runs.length) return; // the banner above says why (failed, cancelled)
  const known = submission && submission.submission_id === job.submission_id ? submission : null;
  const pathOf = (name) => {
    const module = modulesOf(known).find((m) => m.name === name);
    return module ? module.path : null;
  };
  const names = [...new Set([...jobModules(job).map((m) => m.name),
                             ...runs.flatMap((run) => (run.modules || []).map((m) => m.module))])].filter(Boolean);
  const view = {job, names, pathOf,
                // the module as it was sent (#290): its changes one by one; without it the plain diff (renderDiff)
                original: (name) => originalModule(known, name),
                withPath: (module) => (pathOf(module.module) ? {...module, path: pathOf(module.module)} : module)};
  if (isCompareJob(job)) renderProjectCompare(view, runs, container);
  else for (const run of runs) renderProjectRun(view, run, container);
}

/** "3 / 4 modül kontrolden geçti · 1 testsiz · süre … · tahmini maliyet …"; short: "3 / 4 geçti · …" (comparison). An
    accepted module on which no generated test ran is counted (app.js, testsRan). In a comparison only the first
    approach waits for the generated tests: its time is shown without the wait and the wait on its own, as on the
    cards (compare.js, secondsOf; 16 December, clinic.zip: Single 2:20 of which 1:15 was the wait). */
function totalsText(run, n, short = false) {
  const accepted = (run.modules || []).filter((m) => m.outcome === "accepted");
  const untested = accepted.filter((m) => !testsRan(m)).length;
  const cost = run.cost && isNumber(run.cost.usd) ? USD.format(run.cost.usd) : "—";
  const wait = short ? Math.max(0, ...(run.modules || []).map(testWaitSeconds)) : 0;
  const time = isNumber(run.seconds) ? Math.max(0, run.seconds - wait) : run.seconds;
  return [`${accepted.length} / ${n} ${short ? "geçti" : "modül kontrolden geçti"}`, untested && `${untested} testsiz`,
          `süre ${duration(time)}`, wait > 0 && `ayrıca ${duration(wait)} test üretimi bekledi`,
          `tahmini maliyet ${cost}`].filter(Boolean).join(" · ");
}

/** The seconds a module's check waited for the generated tests (0 when it did not wait). */
function testWaitSeconds(module) {
  const wait = module && module.seconds && module.seconds.waiting_tests;
  return isNumber(wait) && wait > 0 ? wait : 0;
}

/** The outcome; accepted without any generated test run is amber, never green (as the Stage 1 card's banner). */
function outcomeBadge(module) {
  if (!module) return el("span", {class: "badge", text: "Sonuç yok"});
  if (module.outcome === "accepted" && !testsRan(module)) {
    return el("span", {class: "badge warn", title: "Davranış testlerle kontrol edilmedi; yalnızca imzalar karşılaştırıldı.",
                       text: `${OUTCOME_TEXT.accepted} · test koşulmadı`});
  }
  return el("span", {class: `badge ${module.outcome === "accepted" ? "good" : module.outcome ? "bad" : ""}`,
                     text: OUTCOME_TEXT[module.outcome] || module.outcome || "—"});
}

/** One approach: a table of the modules (outcome, attempts, time, cost); a row opens the module's result. */
function renderProjectRun(view, run, container) {
  const results = new Map((run.modules || []).map((m) => [m.module, m]));
  const detail = el("div", {class: "project-detail"});
  const rows = view.names.map((name) => {
    const module = results.get(name) || null;
    const cell = (label, className, ...children) => el("td", {"data-label": label, class: className}, el("span", null, ...children));
    const row = el("tr", {"data-module": name, class: module ? "is-clickable" : "is-empty", tabindex: module ? "0" : null},
      el("th", {scope: "row"}, el("code", {class: "module-name"}, breakable(name)),
         view.pathOf(name) ? el("span", {class: "module-path"}, breakable(view.pathOf(name))) : null),
      cell("Sonuç", null, outcomeBadge(module)),
      cell("Deneme", "num", module && isNumber(module.attempts) ? `${module.attempts} / 3` : "—"),
      cell("Süre", "num", module && module.seconds ? duration(module.seconds.total) : "—"),
      cell("Maliyet", "num", module && module.cost && isNumber(module.cost.usd) ? USD.format(module.cost.usd) : "—"));
    if (module) {
      row.addEventListener("click", () => open(name));
      row.addEventListener("keydown", (event) => { if (event.key === "Enter") open(name); });
    }
    return row;
  });
  const table = el("table", {class: "result-modules"},
    el("thead", null, el("tr", null, ["Modül", "Sonuç", "Deneme", "Süre", "Maliyet (tahmini)"].map((h, i) =>
      el("th", {scope: "col", class: i > 1 ? "num" : null, text: h})))),
    el("tbody", null, rows));
  const open = (name) => {
    for (const row of rows) {
      const chosen = row.dataset.module === name;
      row.classList.toggle("is-open", chosen);
      if (chosen) row.setAttribute("aria-current", "true");
      else row.removeAttribute("aria-current");
    }
    disposeEditors(); // one diff editor at a time
    detail.replaceChildren(renderModule(view.job, run, view.withPath(results.get(name)), view.original(name)));
  };
  container.append(el("section", {class: "panel modules-panel", "aria-label": approachLabel(run.approach)},
    el("div", {class: "panel-head"}, el("h3", {text: `Modüller · ${APPROACH_TEXT[run.approach] || run.approach}`}),
       el("span", {class: "small", text: totalsText(run, view.names.length)})),
    el("div", {class: "table-wrap"}, table),
    el("p", {class: "hint", text: "Bir modül seçin; sonucu aşağıda açılır."})));
  const charts = renderProjectCharts(run); // charts.js (#298): a metric per module, the smells by type
  if (charts) container.append(charts);
  const functions = renderFunctionCard(run.comparison, {project: true}); // functions.js: the functions behind the means
  if (functions) container.append(functions);
  container.append(detail);
  const notes = renderRunNotes(run);
  if (notes) container.append(notes);
  const first = view.names.find((name) => results.has(name));
  if (first) open(first);
}

/** A comparison: modules × approaches; a module opens the three cards of Stage 2 for it, a cell also that card. */
function renderProjectCompare(view, runs, container) {
  const approaches = [...new Set([...approachesOf(view.job), ...runs.map((run) => run.approach).filter(Boolean)])];
  const runOf = (approach) => runs.find((run) => run.approach === approach) || null;
  const resultOf = (approach, name) => {
    const run = runOf(approach);
    return run && Array.isArray(run.modules) ? run.modules.find((m) => m.module === name) || null : null;
  };
  const detail = el("div", {class: "project-detail", "aria-live": "polite"});
  const cells = [];
  const open = (name, approach) => {
    for (const row of rows) row.classList.toggle("is-open", row.dataset.module === name);
    for (const cell of cells) {
      cell.button.setAttribute("aria-pressed", String(cell.name === name && cell.approach === approach));
    }
    disposeEditors();
    detail.replaceChildren(el("h3", {class: "run-title"}, el("code", {text: view.pathOf(name) || name})));
    const openCard = renderCompare(view.job, detail, view.original(name), {module: name, path: view.pathOf(name)}); // compare.js
    if (approach) openCard(approach);
  };
  const rows = view.names.map((name) => {
    const head = el("button", {type: "button", class: "module-open", "aria-label": `${name}: üç yöntemin kartları`},
      el("code", {class: "module-name"}, breakable(name)));
    head.addEventListener("click", () => open(name, null));
    return el("tr", {"data-module": name},
      el("th", {scope: "row"}, head),
      approaches.map((approach) => {
        const module = resultOf(approach, name);
        // without the wait for the generated tests, as the cards (compare.js, secondsOf)
        const facts = module ? [module.seconds && isNumber(module.seconds.total)
                                  && duration(Math.max(0, module.seconds.total - testWaitSeconds(module))),
                                module.cost && isNumber(module.cost.usd) && USD.format(module.cost.usd)].filter(Boolean).join(" · ") : "";
        const button = el("button", {type: "button", class: "cell-open", "aria-pressed": "false", disabled: !module,
                                     "aria-label": `${name}, ${APPROACH_TEXT[approach] || approach}`},
          outcomeBadge(module), facts ? el("span", {class: "muted small", text: facts}) : null);
        button.addEventListener("click", () => open(name, approach));
        cells.push({name, approach, button});
        return el("td", {"data-label": APPROACH_TEXT[approach] || approach}, button);
      }));
  });
  const totals = el("tr", {class: "total"}, el("th", {scope: "row", text: "Toplam"}), approaches.map((approach) => {
    const run = runOf(approach);
    return el("td", {"data-label": APPROACH_TEXT[approach] || approach},
      run ? el("span", {class: "small", text: totalsText(run, view.names.length, true)})
        : el("span", {class: "muted small", text: view.job.status === "done" ? "Sonuç gelmedi." : "Bu yöntem bitmeden durdu."}));
  }));
  container.append(
    el("p", {class: "muted", text: "Aynı kod, aynı model, aynı testler. Bir modül seçin: üç yöntemin kartları açılır; en iyi değerler kartlarda işaretli."}),
    el("div", {class: "table-wrap"}, el("table", {class: "module-grid"},
      el("thead", null, el("tr", null, el("th", {scope: "col", text: "Modül"}), approaches.map((a) => approachHeading("th", a)))),
      el("tbody", null, rows), el("tfoot", null, totals))),
    detail);
  for (const run of runs) {
    const notes = renderRunNotes(run);
    if (notes) container.append(el("div", null, approachHeading("h4", run.approach), notes));
  }
  if (view.names.length) open(view.names[0], null);
}

// ---------------------------------------------------------------- wiring

document.addEventListener("DOMContentLoaded", () => {
  $("open-zip").addEventListener("click", () => $("zip-input").click());
  $("zip-input").addEventListener("change", (event) => {
    chooseZip(event.target.files[0]);
    event.target.value = ""; // the same zip can be chosen again
  });
  $("zip-clear").addEventListener("click", () => {
    clearZip();
    $("code").focus();
  });
  $("select-suggested").addEventListener("click", () => {
    selection.chosen = new Set(suggestedWithinLimit(selection.submission));
    updateSelection();
  });
  $("select-none").addEventListener("click", () => {
    selection.chosen.clear();
    updateSelection();
  });
  // a .py or .zip dropped on the editor opens as with the buttons
  const panel = $("editor-panel");
  const hasFiles = (event) => Boolean(event.dataTransfer) && [...event.dataTransfer.types].includes("Files");
  panel.addEventListener("dragover", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    panel.classList.add("is-drop");
  });
  panel.addEventListener("dragleave", (event) => {
    if (!panel.contains(event.relatedTarget)) panel.classList.remove("is-drop");
  });
  panel.addEventListener("drop", (event) => {
    panel.classList.remove("is-drop");
    const file = hasFiles(event) ? event.dataTransfer.files[0] : null;
    if (!file) return; // dropped text goes into the text box as usual
    event.preventDefault();
    if (/\.(py|zip)$/i.test(file.name)) openFile(file); // app.js hands a zip to chooseZip
    else showNotice("Yalnızca .py ya da .zip dosyası bırakılabilir.");
  });
});
