"use strict";
/* What the system does, shown while it does it (#300; the professor's feedback of 21 December 2026): a lasting line
   under every progress step, the card "Bu işte neler yapıldı" on the result screen and the "i" notes next to the
   metrics. No separate page; toasts stay for short confirmations. Every number of the card comes from the job
   (docs/tool-api.md, 3.3 and 3.4); a value the job does not have is left out, never guessed. Loaded after app.js and
   uses its helpers (el, number, duration, compare, testsRan, parseUnifiedDiff …). */

/** What each step does, in the engine's words (tool/refactor/engine.py, tool/testgen/README.md). */
const STEP_ABOUT = {
  tests: "Pynguin orijinal koddan otomatik test üretir; Claude, refactor'dan ayrı bir çağrıda, kapsanmayan fonksiyonlara test yazar. Testler orijinal kodda iki kez koşulur, geçmeyen test atılır.",
  refactor: {
    single: "Claude modülü tek çağrıda yeniden düzenler: davranış aynı kalmalı, public imzalar değişmemeli.",
    iterative: "Claude küçük turlarla düzenler (en fazla 3 değişiklik turu); testlerden geçmeyen tur geri alınır.",
    multiagent: "Bir ajan düzenler, ikinci ajan inceler; inceleyen uygun bulmazsa bir kez geri gönderir.",
  },
  review: "İkinci ajan değişikliği okur; davranış ya da imza riski görürse düzenleyene geri gönderir.",
  stopper: "Yeni kod, internete kapalı ve salt okunur bir Docker konteynerinde üretilen testlerle çalıştırılır; public fonksiyon ve sınıf imzaları eskisiyle karşılaştırılır.",
  retry: "Önceki deneme kontrolden geçmedi: kod geri alındı, kalan testler Claude'a bildirildi. Modül başına en fazla 3 deneme.",
  done: "Kod önce ve sonra aynı analizörle ölçülür: karmaşıklık, bilişsel karmaşıklık, bakım kolaylığı, tekrar ve kod kokuları.",
  modules: "Modüller import sırasına göre düzenlenir; bir modülün kontrolünde onu import eden modüllerin testleri de koşulur.",
  compare: "Üç yöntem aynı kod ve aynı testlerle ayrı ayrı çalışır; sonuçlar yan yana karşılaştırılır.",
};

/** The "i" note of each metric (ADR 003: D4–D7, smells). */
const METRIC_INFO = {
  mean_cc: "Fonksiyon başına ortalama döngüsel karmaşıklık (Radon): her if, döngü ve mantık operatörü koda bir yol ekler. Düşük daha iyi.",
  mean_cognitive: "Kodun okunmasının ne kadar zor olduğu (complexipy): iç içe yapılar daha çok puan alır. Fonksiyon başına ortalama; düşük daha iyi.",
  mi_weighted: "Bakım kolaylığı indeksi (Radon MI, 0–100), dosyaların satır sayısıyla ağırlıklı ortalaması. Yüksek daha iyi.",
  duplication_pct: "Birbirinin kopyası olan satırların yüzdesi (jscpd). Düşük daha iyi.",
  smell_count: "Analizörün bulduğu kod kokularının sayısı: uzun fonksiyon, derin iç içe yapı, çok parametre, tekrarlanan kod gibi. Düşük daha iyi.",
};

/** A small "i": the note shows on hover and on keyboard focus; screen readers read it as part of the page. Near
    the edge of the window the note moves inward, so it is whole and the page does not scroll sideways. */
function info(text) {
  if (!text) return null;
  const tip = el("span", {class: "info-tip", text});
  const node = el("span", {class: "info", tabindex: "0", role: "note"},
    el("span", {class: "info-mark", "aria-hidden": "true", text: "i"}), tip);
  const place = () => {
    const was = parseFloat(tip.style.getPropertyValue("--shift")) || 0;   // measured where it is, not moved back
    const r = tip.getBoundingClientRect(), edge = 8, width = document.documentElement.clientWidth; // no scrollbar
    const left = r.left - was, right = r.right - was;                     // where it is centred on the mark
    const shift = left < edge ? edge - left : right > width - edge ? width - edge - right : 0;
    tip.style.setProperty("--shift", `${Math.round(shift)}px`);
  };
  node.addEventListener("mouseenter", place);
  node.addEventListener("focus", place);
  return node;
}

/** The lasting line of a step in approachSteps (app.js) and the summary steps. */
function refactorAbout(approach) {
  return STEP_ABOUT.refactor[approach] || STEP_ABOUT.refactor.single;
}

// ---------------------------------------------------------------- the card "Bu işte neler yapıldı"

const sum = (values) => values.filter(isNumber).reduce((a, b) => a + b, 0);

/** The test generation of the job: shared by every approach of a comparison, so it is one line above the table. */
function workTests(job) {
  const tests = Object.values(job.tests && typeof job.tests === "object" ? job.tests : {}).filter((t) => t && typeof t === "object");
  if (!tests.length) return null;
  const done = tests.filter((t) => t.status === "done");
  const kept = done.map((t) => (t.kept && typeof t.kept === "object" ? t.kept : {}));
  const pynguin = sum(kept.map((k) => k.pynguin)), claude = sum(kept.map((k) => k.claude));
  const dropped = sum(done.map((t) => t.dropped));
  const coverage = done.map((t) => t.line_coverage).filter(isNumber);
  const low = Math.min(...coverage), high = Math.max(...coverage);
  const parts = [
    done.length ? `Pynguin ${INTEGER.format(pynguin)} + Claude ${INTEGER.format(claude)} test üretildi` : "Test üretilemedi",
    tests.length > 1 && `${done.length} / ${tests.length} modül`,
    coverage.length && (low === high ? `satır kapsamı ${number(low, {percent: true})}`
      : `satır kapsamı ${number(low, {percent: true})}–${number(high, {percent: true})}`),
    done.length && `orijinal kodda geçmeyen ${INTEGER.format(dropped)} test atıldı`,
  ].filter(Boolean);
  return parts.join(" · ");
}

/** The rows of one run: [label, value, note]. */
function workRows(job, run) {
  const modules = Array.isArray(run.modules) ? run.modules : [];
  const accepted = modules.filter((m) => m.outcome === "accepted");
  const attempts = sum(modules.map((m) => m.attempts));
  const ran = accepted.filter(testsRan).map((m) => m.tests_run || {});
  const passed = sum(ran.map((r) => r.passed)), failed = sum(ran.map((r) => r.failed));
  const checked = modules.filter((m) => m.signature_check && typeof m.signature_check === "object");
  const signatureBroken = checked.filter((m) => !m.signature_check.ok || (m.signature_check.changed || []).length).length;
  let added = 0, removed = 0;
  for (const module of accepted) {
    const files = typeof module.diff === "string" && module.diff ? parseUnifiedDiff(module.diff) : [];
    for (const line of files.flatMap((f) => f.hunks).flatMap((h) => h.lines)) {
      if (line.type === "+") added += 1;
      if (line.type === "-") removed += 1;
    }
  }
  const measured = accepted.filter((m) => m.before && m.after);
  const smellsBefore = sum(measured.map((m) => m.before.smell_count)), smellsAfter = sum(measured.map((m) => m.after.smell_count));
  let better = 0, compared = 0;
  for (const module of measured) {
    for (const metric of METRICS) {
      const change = compare(metric, module.before[metric.key], module.after[metric.key]);
      if (!change) continue;
      compared += 1;
      if (change.kind === "better") better += 1;
    }
  }
  const seconds = isNumber(run.seconds) ? run.seconds : sum(modules.map((m) => m.seconds && m.seconds.total));
  const usd = run.cost && isNumber(run.cost.usd) ? run.cost.usd : null;
  const plural = modules.length > 1;
  return [
    ["Düzenlenen modül", modules.length ? `${INTEGER.format(accepted.length)} / ${INTEGER.format(modules.length)} kabul edildi` : "—",
     "Kabul: yeni kod testlerden ve imza kontrolünden geçti. Geçmeyen modül olduğu gibi kalır."],
    ["Claude denemesi", attempts ? `${INTEGER.format(attempts)}${plural ? " (toplam)" : ""}` : "—",
     "Her deneme yeni bir Claude oturumudur; kontrolden geçmeyen deneme geri alınır. Modül başına en fazla 3."],
    ["Docker'da koşulan test", ran.length ? `${INTEGER.format(passed + failed)} test · ${INTEGER.format(passed)} geçti · ${INTEGER.format(failed)} kaldı` : "koşulmadı",
     "Kabul edilen yeni kod üzerinde, internete kapalı ve salt okunur bir konteynerde; sayılar son denemenindir."],
    ["İmza kontrolü", !checked.length ? "—" : signatureBroken ? `${INTEGER.format(signatureBroken)} modülde imza değişti`
      : `public imzalar aynı${plural ? ` (${INTEGER.format(checked.length)} modül)` : ""}`,
     "Public fonksiyon ve sınıfların adları ve parametreleri eskisiyle karşılaştırılır; kodu kullananlar etkilenmesin."],
    ["Değişen satır", accepted.length ? `+${INTEGER.format(added)} / −${INTEGER.format(removed)} satır` : "yok",
     "Eklenen ve silinen satırlar; aşağıda her değişiklik ayrı ayrı kabul ya da reddedilebilir."],
    ["Kod kokusu", measured.length ? `${INTEGER.format(smellsBefore)} → ${INTEGER.format(smellsAfter)}` : "—", METRIC_INFO.smell_count],
    ["İyileşen metrik", compared ? `${INTEGER.format(better)} / ${INTEGER.format(compared)}` : "—",
     "5 ana metrikten eşiği aşarak iyileşenler (ADR 003, D20)" + (measured.length > 1 ? "; modül başına sayılır." : ".")],
    ["Süre", isNumber(seconds) && seconds > 0 ? duration(seconds) : "—", null],
    ["Tahmini maliyet", isNumber(usd) ? USD.format(usd) : "—", "API liste fiyatıyla tahmin; Max hesabında gerçek ödeme değil."],
  ];
}

/** The card at the top of the result screen; null when no run has a module. */
function renderWorkSummary(job) {
  const runs = (Array.isArray(job.runs) ? job.runs : []).filter((run) => (run.modules || []).length);
  if (!runs.length) return null;
  // in a comparison the cards below compare the time and the cost; the table keeps what was done
  const shown = (row) => runs.length === 1 || !["Süre", "Tahmini maliyet"].includes(row[0]);
  const rows = runs.map((run) => workRows(job, run).filter(shown));
  const head = runs.length > 1
    ? el("thead", null, el("tr", null, el("th", {scope: "col", text: ""}),
        runs.map((run) => el("th", {scope: "col", text: approachLabel(run.approach)}))))
    : null;
  const body = el("tbody", null, rows[0].map(([label, , note], i) => el("tr", null,
    el("th", {scope: "row"}, el("span", {text: label}), info(note)),
    rows.map((r) => el("td", {"data-label": runs.length > 1 ? approachLabel(runs[rows.indexOf(r)].approach) : null, text: r[i][1]})))));
  const tests = workTests(job);
  return el("section", {class: "panel work", "aria-labelledby": "work-title"},
    el("div", {class: "panel-head"}, el("h3", {id: "work-title", text: "Bu işte neler yapıldı"}),
      job.cached ? el("span", {class: "muted small", text: "önbellekten: sayılar ilk çalıştırmanın"}) : null),
    tests ? el("p", {class: "work-tests"}, el("strong", {text: "Test üretimi: "}), el("span", {text: tests}), info(STEP_ABOUT.tests)) : null,
    el("table", {class: `work-table${runs.length > 1 ? " is-compare" : ""}`}, head, body));
}
