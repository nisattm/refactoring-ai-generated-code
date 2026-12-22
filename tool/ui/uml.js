"use strict";
/* UML'den kod (#299; the professor's feedback of 21 December 2026: "give the system a UML diagram and have it write the
   code"). A screen of its own, reached from the code screen:
   - the diagram as text, Mermaid classDiagram or PlantUML (class diagrams only), with an example and a live preview
     drawn by architecture.js; lines the screen does not understand are listed with their numbers;
   - "Kodu üret" asks the service (POST /api/uml-jobs, docs/tool-api.md 2.3; tool/server/uml_jobs.py); the result shows the conformance
     (how many of the diagram's classes, fields, methods, inheritances and relations the code has, each counted and
     listed, so the number is never unexplained), the diagram and the code's own diagram side by side, the code, and
     "Değerlendir ve refactor et", which sends the code into the usual flow;
   - an older service answers 404 and the screen offers a sample result (samples/uml-library.json: the code was
     written by hand, the screen says so); a service without the real engine writes a skeleton ("Deneme modu").
   The parser here only draws the preview and counts; the service's `conformance` (İlay, #294) replaces this count. Loaded after architecture.js and uses app.js and architecture.js. */

const UML_SAMPLE_URL = "samples/uml-library.json";
const UML_MODULE = "diyagram";
const UML_POLL_MS = 2000;

const UML_EXAMPLE = `classDiagram
    class Account {
        +str owner
        +float balance
        +deposit(amount: float) None
        +withdraw(amount: float) None
    }
    class SavingsAccount {
        +float rate
        +add_interest() None
    }
    class Bank {
        +dict accounts
        +open(owner: str) Account
        +transfer(source: Account, target: Account, amount: float) None
    }
    Account <|-- SavingsAccount
    Bank "1" o-- "*" Account : holds`;

// ---------------------------------------------------------------- the parser

const UML_RELATION = new RegExp("^([A-Za-z_][\\w.]*)\\s*(?:\"[^\"]*\"\\s*)?" +
  "(<\\|--|--\\|>|<\\|\\.\\.|\\.\\.\\|>|\\*--|--\\*|o--|--o|<--|-->|<\\.\\.|\\.\\.>|--|\\.\\.)" +
  "\\s*(?:\"[^\"]*\"\\s*)?([A-Za-z_][\\w.]*)\\s*(?::.*)?$");
const UML_CLASS = /^(?:abstract\s+)?(?:class|interface|enum)\s+([A-Za-z_][\w.]*)\s*(?:~[^~]*~|<[^>]*>)?\s*(?:\[[^\]]*\])?\s*(?:as\s+\w+\s*)?(?:<<[^>]*>>\s*)?(\{)?\s*$/;
const UML_SKIP = /^(?:classDiagram(?:-v2)?|@startuml.*|@enduml|direction\s+\w+|skinparam\b.*|hide\b.*|show\b.*|title\b.*|note\b.*|end note|<<[^>]*>>.*|namespace\b.*|package\b.*|left to right direction|top to bottom direction)$/i;

/** A member line: a method "+lend(isbn: str) Loan" / "lend(isbn: str) : Loan", or a field "+str title" / "title : str". */
function umlMember(raw) {
  const text = raw.trim().replace(/^[+\-#~]\s*/, "").replace(/\{(?:static|abstract|field|method)\}\s*/g, "")
    .replace(/~([^~]*)~/g, "[$1]");
  let m = /^([A-Za-z_]\w*)\s*\(([^)]*)\)\s*[$*]?\s*(?::\s*)?([^$*]*)[$*]?\s*$/.exec(text);
  if (m) {
    const returns = m[3].trim();
    return {kind: "method", name: m[1], signature: `(${m[2].trim()})${returns ? ` -> ${returns}` : ""}`};
  }
  m = /^([A-Za-z_]\w*)\s*:\s*(.+)$/.exec(text) || null;
  if (m) return {kind: "field", name: m[1]};
  m = /^(.+?)\s+([A-Za-z_]\w*)\s*[$*]?$/.exec(text);
  if (m) return {kind: "field", name: m[2]};
  m = /^([A-Za-z_]\w*)$/.exec(text);
  return m ? {kind: "field", name: m[1]} : null;
}

/** {format, arch, problems: [{line, text}]}: the classes of a Mermaid or PlantUML class diagram in the schema of
    docs/tool-api.md 3.4.1, one module. */
function parseUml(source) {
  const format = /@startuml/i.test(source) ? "plantuml" : /^\s*classDiagram/m.test(source) ? "mermaid" : null;
  const classes = new Map(), problems = [];
  const get = (name) => {
    const short = name.split(".").pop();
    if (!classes.has(short)) classes.set(short, {id: short, name: short, module: UML_MODULE, bases: [], fields: [], methods: [], uses: []});
    return classes.get(short);
  };
  const add = (cls, member) => {
    if (!member) return false;
    const list = member.kind === "method" ? cls.methods : cls.fields;
    if (member.kind === "method" ? !list.some((x) => x.name === member.name) : !list.includes(member.name)) {
      list.push(member.kind === "method" ? {name: member.name, signature: member.signature} : member.name);
    }
    return true;
  };
  let open = null;
  source.split(/\r?\n/).forEach((raw, index) => {
    const line = raw.trim();
    if (!line || line.startsWith("%%") || line.startsWith("'") || UML_SKIP.test(line)) return;
    if (open) {
      if (line === "}") { open = null; return; }
      if (!add(open, umlMember(line))) problems.push({line: index + 1, text: raw.trim()});
      return;
    }
    let m = UML_CLASS.exec(line);
    if (m) { const cls = get(m[1]); if (m[2]) open = cls; return; }
    m = UML_RELATION.exec(line);
    if (m) {
      const [, left, arrow, right] = m;
      const a = get(left), b = get(right);
      const link = (from, to, kind) => {
        const list = kind === "inherits" ? from.bases : from.uses;
        if (!list.includes(to.id)) list.push(to.id);
      };
      if (arrow === "<|--" || arrow === "<|..") link(b, a, "inherits");
      else if (arrow === "--|>" || arrow === "..|>") link(a, b, "inherits");
      else if (arrow === "--*" || arrow === "--o" || arrow === "<--" || arrow === "<..") link(b, a, "uses");
      else link(a, b, "uses");
      return;
    }
    m = /^([A-Za-z_][\w.]*)\s*:\s*(.+)$/.exec(line); // Mermaid "Book : +str isbn"
    if (m && add(get(m[1]), umlMember(m[2]))) return;
    problems.push({line: index + 1, text: raw.trim()});
  });
  const list = [...classes.values()];
  return {format, problems, arch: {schema_version: 1, modules: [{name: UML_MODULE, path: null, imports: []}], classes: list, functions: []}};
}

/** The code's architecture made comparable with a diagram: classes by their names, no dunder methods the diagram
    does not have (a diagram does not draw __init__), one module. */
function umlComparable(code, diagram) {
  if (!isArchitecture(code)) return null;
  const short = (id) => String(id).split(".").pop();
  const drawn = new Map((diagram.classes || []).map((c) => [c.name, new Set((c.methods || []).map((m) => m.name))]));
  return {
    schema_version: 1,
    modules: [{name: UML_MODULE, path: null, imports: []}],
    classes: (code.classes || []).map((c) => ({
      ...c, id: c.name, module: UML_MODULE, bases: (c.bases || []).map(short), uses: (c.uses || []).map(short),
      // a diagram writes no self (or cls): the code's signatures leave it out too
      methods: (c.methods || []).filter((m) => !/^__\w+__$/.test(m.name) || (drawn.get(c.name) || new Set()).has(m.name))
        .map((m) => ({...m, signature: String(m.signature || "").replace(/^\((?:self|cls)\b(?:,\s*)?/, "(")})),
    })),
    functions: (code.functions || []).map((f) => ({...f, module: UML_MODULE})),
  };
}

/** How much of the diagram the code has, part by part, with the missing and the extra items. The service's
    `conformance` (#294) replaces it once it is there. */
function umlConformance(diagram, code) {
  const byName = new Map((code.classes || []).map((c) => [c.name, c]));
  const parts = [["Sınıflar", []], ["Alanlar", []], ["Metotlar", []], ["Kalıtım", []], ["İlişkiler", []]];
  const extra = [];
  for (const c of diagram.classes) {
    const k = byName.get(c.name);
    parts[0][1].push([`${c.name}`, Boolean(k)]);
    for (const f of c.fields) parts[1][1].push([`${c.name}.${f}`, Boolean(k && k.fields.includes(f))]);
    for (const m of c.methods) parts[2][1].push([`${c.name}.${m.name}()`, Boolean(k && k.methods.some((x) => x.name === m.name))]);
    for (const b of c.bases) parts[3][1].push([`${c.name} → ${b}`, Boolean(k && k.bases.includes(b))]);
    for (const u of c.uses) parts[4][1].push([`${c.name} → ${u}`, Boolean(k && k.uses.includes(u))]);
  }
  const drawn = new Map(diagram.classes.map((c) => [c.name, c]));
  for (const k of code.classes || []) {
    const c = drawn.get(k.name);
    if (!c) { extra.push(["sınıf", k.name]); continue; }
    for (const m of k.methods) if (!c.methods.some((x) => x.name === m.name)) extra.push(["metot", `${k.name}.${m.name}()`]);
    for (const f of k.fields) if (!c.fields.includes(f)) extra.push(["alan", `${k.name}.${f}`]);
  }
  for (const f of code.functions || []) extra.push(["fonksiyon", `${f.name}()`]);
  const all = parts.flatMap(([, items]) => items);
  const found = all.filter(([, ok]) => ok).length;
  return {
    score: all.length ? Math.round((found / all.length) * 100) : null, found, expected: all.length,
    parts: parts.filter(([, items]) => items.length).map(([name, items]) => ({name, found: items.filter(([, ok]) => ok).length, expected: items.length})),
    missing: all.filter(([, ok]) => !ok).map(([name]) => name), extra, own: true,
  };
}

// ---------------------------------------------------------------- the screen

const uml = {job: null, poll: null, timer: null};

function showUml(value, navigation) {
  show("uml");
  setHash("uml", value || "");
  if (location.hash === "#uml=") history.replaceState(null, "", `${location.pathname}${location.search}#uml`);
  if (!$("uml-text").value.trim()) $("uml-text").value = UML_EXAMPLE;
  umlPreview();
  stopUmlPoll();
  $("uml-result").replaceChildren();
  if (value === "sample") return loadUmlSample(navigation);
  if (value) return loadUmlJob(value, navigation);
}

function stopUmlPoll() {
  clearTimeout(uml.poll);
  uml.poll = null;
}

/** The live preview of the diagram, 300 ms after the last key. */
function umlPreview() {
  clearTimeout(uml.timer);
  uml.timer = setTimeout(() => {
    const {format, arch, problems} = parseUml($("uml-text").value);
    $("uml-format").textContent = !$("uml-text").value.trim() ? "" : format === "plantuml" ? "PlantUML algılandı"
      : format === "mermaid" ? "Mermaid classDiagram algılandı" : "Biçim tanınmadı: ilk satır classDiagram ya da @startuml olmalı";
    const box = $("uml-problems");
    box.hidden = !problems.length;
    box.replaceChildren(...(problems.length ? [el("strong", {text: `Anlaşılmayan ${INTEGER.format(problems.length)} satır (önizlemede yok):`}),
      el("ul", null, problems.slice(0, 8).map((p) => el("li", null, el("span", {class: "muted", text: `satır ${p.line}: `}), el("code", {text: p.text}))))] : []));
    const panel = arch.classes.length ? renderArchitecture(arch, [], {title: "Önizleme"}) : null;
    $("uml-preview").replaceChildren(panel || el("p", {class: "empty pad", text: "Diyagramda sınıf yok."}));
    $("uml-generate").disabled = !arch.classes.length;
  }, 300);
}

async function generateFromUml() {
  const button = $("uml-generate");
  const {format, arch} = parseUml($("uml-text").value);
  if (!arch.classes.length) return;
  button.disabled = true;
  button.textContent = "Gönderiliyor…";
  hideNotice();
  try {
    const model = (document.querySelector("input[name=uml-model]:checked") || {}).value || "sonnet";
    const job = (await api("POST", "/uml-jobs", {uml: $("uml-text").value, format, model})).data;
    showUml(job.job_id);
  } catch (error) {
    if (error.status === 404 || error.status === 405) {
      showNotice("Servis UML'den kod üretmeyi henüz desteklemiyor (#291, #295).", "info",
                 {label: "Örnek sonucu göster", run: () => showUml("sample")});
    } else {
      showNotice(errorText(error));
    }
  } finally {
    button.disabled = false;
    button.textContent = "Kodu üret";
  }
}

async function loadUmlSample(navigation) {
  try {
    const response = await fetch(UML_SAMPLE_URL, {cache: "no-cache"});
    const job = await response.json();
    if (navigation !== undefined && navigation !== state.navigation) return;
    $("uml-text").value = job.uml;
    umlPreview();
    renderUmlResult(job);
  } catch {
    showNotice("Örnek sonuç yüklenemedi.");
  }
}

async function loadUmlJob(jobId, navigation) {
  try {
    const job = (await api("GET", `/uml-jobs/${encodeURIComponent(jobId)}`)).data;
    if (navigation !== undefined && navigation !== state.navigation) return;
    if (typeof job.uml === "string" && !$("uml-text").value.trim()) { $("uml-text").value = job.uml; umlPreview(); }
    renderUmlResult(job);
    if (job.status === "queued" || job.status === "running" || job.status === "waiting_quota") {
      uml.poll = setTimeout(() => { if (state.screen === "uml") loadUmlJob(jobId, navigation); }, UML_POLL_MS);
    }
  } catch (error) {
    showNotice(errorText(error), "error", {label: "Yeniden dene", run: () => loadUmlJob(jobId, navigation)});
  }
}

/** The result: conformance, the diagram and the code side by side, the code and the way on. */
function renderUmlResult(job) {
  const box = $("uml-result");
  const parts = [];
  if (job.sample) {
    parts.push(el("div", {class: "banner info"}, el("strong", {text: "Örnek sonuç. "}),
      el("span", {text: "Servis UML'den kod üretmeyi henüz desteklemiyor (#291, #295); bu kod elle yazıldı ve ekranın nasıl görüneceğini gösterir."})));
  }
  if (job.engine === "fake" && job.status === "done") { // the service without TOOL_ENGINE=real (uml_jobs.py)
    parts.push(el("div", {class: "banner info"}, el("strong", {text: "Deneme modu. "}),
      el("span", {text: "Servis gerçek motorla çalışmıyor: kod Claude'un değil, diyagramın iskeleti; metotlar boş."})));
  }
  if (job.status === "queued" || job.status === "running") {
    parts.push(el("p", {class: "muted", text: job.attempt ? `Kod üretiliyor… deneme ${job.attempt} / 3` : "Kod üretiliyor…"}));
    box.replaceChildren(...parts);
    return;
  }
  if (job.status === "waiting_quota") { // the engine waits for the usage limit to reset (tool/umlgen, resets_at)
    const at = new Date(job.resets_at || "");
    const when = Number.isNaN(at.getTime()) ? "" : at.toLocaleTimeString("tr-TR", {hour: "2-digit", minute: "2-digit"});
    parts.push(el("div", {class: "banner warn", text: `Kota doldu; açılınca kaldığı yerden devam eder${when ? ` (tahmini saat ${when})` : ""}.`}));
    box.replaceChildren(...parts);
    return;
  }
  if (job.status === "cancelled") {
    parts.push(el("div", {class: "banner warn", text: "İptal edildi. Sonuç yok."}));
    box.replaceChildren(...parts);
    return;
  }
  if (job.status === "failed") {
    parts.push(el("div", {class: "banner bad"}, el("strong", {text: "Kod üretilemedi. "}),
      el("span", {text: (job.error && job.error.message) || ""})));
    box.replaceChildren(...parts);
    return;
  }
  const diagram = parseUml(job.uml || $("uml-text").value).arch;
  const code = umlComparable(job.architecture, diagram);
  const generated = job.generated || {};
  const conformance = job.conformance || (code ? umlConformance(diagram, code) : null);
  if (conformance) parts.push(renderConformance(conformance));
  if (code) {
    parts.push(renderArchitecture(diagram, [{label: "Kod", arch: code}], {
      title: "Diyagram ve üretilen kod yan yana", loose: true, sides: ["Diyagram", "Üretilen kod"],
      words: {added: "kodda fazla", removed: "kodda eksik", changed: "farklı"}}));
  }
  if (typeof generated.code === "string") parts.push(renderGeneratedCode(generated));
  box.replaceChildren(...parts.filter(Boolean));
}

function renderConformance(c) {
  const share = isNumber(c.score) ? `%${INTEGER.format(c.score)}` : "—";
  const list = (title, items, kind) => (items && items.length ? el("div", {class: `uml-list ${kind}`},
    el("h4", {text: `${title} (${INTEGER.format(items.length)})`}),
    el("ul", null, items.map((item) => el("li", null, ...(Array.isArray(item) // [kind, name], or a name
      ? [el("span", {class: "muted", text: item[0]}), " ", el("code", {text: item[1]})] : [el("code", {text: item})]))))) : null);
  return el("section", {class: "panel uml-score"},
    el("div", {class: "panel-head"}, el("h3", {text: "Diyagrama uyum"}),
       c.own ? el("span", {class: "muted small", text: "Ekranın sayımı; servisin uyum skoru (#294) gelince onun yerine geçer."}) : null),
    el("div", {class: "uml-score-body"},
      el("div", {class: "uml-score-big"}, el("span", {class: "uml-score-value", text: share}),
        isNumber(c.found) && isNumber(c.expected)
          ? el("span", {class: "muted", text: `Diyagramdaki ${INTEGER.format(c.expected)} öğenin ${INTEGER.format(c.found)} tanesi kodda var.`}) : null),
      el("table", {class: "uml-parts"}, el("tbody", null, (c.parts || []).map((p) => el("tr", null,
        el("th", {scope: "row", text: p.name}),
        el("td", {class: "num", text: `${INTEGER.format(p.found)} / ${INTEGER.format(p.expected)}`}),
        el("td", {class: "uml-meter-cell"}, el("span", {class: "uml-meter", "aria-hidden": "true"},
          el("span", {style: `width: ${p.expected ? (p.found / p.expected) * 100 : 0}%`})))))))),
    el("div", {class: "uml-lists"},
      list("Kodda eksik", c.missing, "missing") || el("p", {class: "muted", text: "Diyagramdaki her öğe kodda var."}),
      list("Diyagramda olmayan", c.extra, "extra")));
}

function renderGeneratedCode(generated) {
  const filename = generated.filename || "main.py";
  const view = el("div", {class: "code-view", tabindex: "0", "aria-label": "Üretilen kod, satır numaralarıyla"});
  renderCode(view, generated.code);
  const download = el("button", {type: "button", class: "ghost small", text: "Kodu indir"});
  download.addEventListener("click", () => {
    const url = URL.createObjectURL(new Blob([generated.code], {type: "text/x-python"}));
    const a = el("a", {href: url, download: filename});
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  const evaluateButton = el("button", {type: "button", class: "primary small", text: "Değerlendir ve refactor et"});
  evaluateButton.addEventListener("click", () => {
    if (typeof zipChosen === "function" && zipChosen()) $("zip-clear").click(); // project.js
    $("code").value = generated.code;
    $("filename").value = filename;
    $("code").dispatchEvent(new Event("input", {bubbles: true})); // the line count
    setHash(null);
    show("input");
    evaluate();
  });
  return el("section", {class: "panel code-panel uml-code"},
    el("div", {class: "panel-head"}, el("h3", null, el("span", {text: "Üretilen kod"}), el("code", {class: "module-name uml-filename", text: filename})),
       el("div", {class: "actions"}, download, evaluateButton)),
    view,
    el("p", {class: "hint", text: "Değerlendirme kodu ölçer; ardından her zamanki gibi refactor edilebilir."}));
}

document.addEventListener("DOMContentLoaded", () => {
  $("open-uml").addEventListener("click", () => showUml(""));
  $("uml-back").addEventListener("click", () => { setHash(null); show("input"); });
  $("uml-example").addEventListener("click", () => { $("uml-text").value = UML_EXAMPLE; umlPreview(); });
  $("uml-text").addEventListener("input", umlPreview);
  $("uml-generate").addEventListener("click", generateFromUml);
  $("uml-sample").addEventListener("click", () => showUml("sample"));
});
