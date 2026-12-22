"use strict";
/* What the five primary metrics mean (the professor, 22 December 2026: "Ortalama karmaşıklık 6 azaldı" means nothing
   to a reader; where do the numbers come from?). For each metric:
   - a ruler of grades from the tools' own classes (Radon's CC and MI ranks; SonarQube's limit of 15 for Cognitive
     Complexity and its quality gate of 3 % duplication); the value before (hollow grey) and after (blue) on it, and
     the grade in words ("karmaşık → orta");
   - one plain sentence with the numbers ("Fonksiyon başına ortalama 11,5 karar yolu vardı; şimdi 5,4.");
   - the change as a share of the value before ("%53 azaldı"), percentage points for the duplication, a count for the
     smells; the raw difference stays in the title;
   - "Bu sayı ne demek?": how the tool counts it, and why an average can fall when functions are split.
   Grades on the ruler have equal width (a grade, not a length); the value moves linearly inside its grade. Loaded
   after app.js and uses its helpers (el, number, compare, METRICS, DECIMAL, INTEGER). */

const METRIC_GUIDE = {
  mean_cc: {
    grades: [[1, 5, "basit"], [6, 10, "orta"], [11, 20, "karmaşık"], [21, 30, "çok karmaşık"]],
    source: "Sınıflar: Radon'un McCabe sınıfları (A 1–5, B 6–10, C 11–20, D 21–30, E–F 31 ve üstü).",
    what: "Bir fonksiyonda kodun ayrılabildiği yol sayısı: başlangıçta 1; her if, elif, for, while, except, and, or ve " +
          "koşullu ifade 1 ekler. Bu sayı, fonksiyonun bütün yollarını sınamak için gereken en az test sayısıdır. " +
          "Kartta bütün fonksiyon ve metotların ortalaması var.",
    sentence: (a, b) => (b === undefined ? `Fonksiyon başına ortalama ${a} karar yolu.`
      : `Fonksiyon başına ortalama ${a} karar yolu vardı; şimdi ${b}.`),
  },
  mean_cognitive: {
    grades: [[0, 15, "kabul edilir"], [16, 30, "sınırın üstünde"]],
    source: "Sınır: SonarQube'un fonksiyon başına kabul ettiği en yüksek değer 15.",
    what: "Kodu okuyan birinin zorlanma puanı: her if, for, while, except ve mantık zinciri 1 ekler; iç içe her " +
          "seviye 1 daha ekler. Düz sıralanmış koşullar az, iç içe geçmiş koşullar çok puan alır. Kartta bütün " +
          "fonksiyonların ortalaması var.",
    sentence: (a, b) => (b === undefined ? `Fonksiyon başına ortalama ${a} okuma zorluğu puanı.`
      : `Fonksiyon başına okuma zorluğu ortalama ${a} puandı; şimdi ${b}.`),
  },
  mi_weighted: {
    grades: [[0, 9, "düşük"], [10, 19, "orta"], [20, 100, "yüksek"]],
    source: "Sınıflar: Radon'un MI sınıfları (C 0–9, B 10–19, A 20–100).",
    what: "0–100 arası tek bir puan: dosyanın hacmi (Halstead), toplam karmaşıklığı ve satır sayısı bir formülde " +
          "birleşir; büyüdükçe puan düşer. Dosyaların puanı satır sayılarına göre ağırlıklı ortalanır (ADR 003, D6).",
    zero: "Puan 0: formül dosyanın tamamına uygulanır ve çok uzun bir dosyada 0'ın altına düşer, 0 yazılır. " +
          "Dosya bölünmedikçe bu metrik iyileşmeyi göstermez; karmaşıklık metriklerine bakın.",
    sentence: (a, b) => (b === undefined ? `0–100 ölçeğinde ${a}.` : `0–100 ölçeğinde ${a} idi; şimdi ${b}.`),
  },
  duplication_pct: {
    grades: [[0, 3, "kabul edilir"], [3.01, 10, "fazla"]],
    source: "Sınır: SonarQube'un kalite kapısı, yeni kodda en fazla %3 tekrar.",
    what: "Kod satırlarının yüzde kaçı başka bir yerde aynen tekrar ediyor (jscpd; en az 5 satır ve 50 kelimelik " +
          "kopyalar).",
    sentence: (a, b, x) => (b === undefined ? (x === 0 ? "Tekrar eden kod yok." : `Satırların %${a} kadarı başka yerde aynen tekrar ediyor.`)
      : `Tekrar eden satırların payı %${a} idi; şimdi %${b}.`),
  },
  smell_count: {
    grades: null,
    source: "Türlerin listesi kod kokuları tablosunda.",
    what: "Bulunan kod kokusu sayısı: uzun fonksiyon, uzun parametre listesi, derin iç içe yapı, sihirli sayı, ölü " +
          "kod gibi 12 tür. Aynı türden bir koku bir fonksiyonda bir kez sayılır.",
    sentence: (a, b, x, y) => (b === undefined ? `${a} kod kokusu bulundu.`
      : y < x ? `${a} kod kokusu vardı; ${INTEGER.format(x - y)} tanesi giderildi, ${b} kaldı.`
        : y > x ? `${a} kod kokusu vardı; ${INTEGER.format(y - x)} yeni koku çıktı, şimdi ${b}.`
          : `${a} kod kokusu vardı; sayı değişmedi.`),
  },
};
const AVERAGE_NOTE = "Not: ortalama, uzun bir fonksiyon küçük parçalara bölündüğünde de düşer; en sorunlu " +
                     "fonksiyonlar değerlendirme ekranında tek tek listelenir.";

/** The grade a value falls in ([from, to, label]), the last one for anything above. */
function gradeOf(key, value) {
  const grades = METRIC_GUIDE[key] && METRIC_GUIDE[key].grades;
  if (!grades || !isNumber(value)) return null;
  return grades.find(([, to]) => value <= to) || grades[grades.length - 1];
}

/** "%53 azaldı" / "2,51 puan azaldı" / "14 azaldı" / "değişmedi"; short: "−%53" / "−2,51 puan" / "−14". */
function changeText(metric, before, after, short = false) {
  if (!isNumber(before) || !isNumber(after)) return "—";
  const delta = after - before;
  const change = compare(metric, before, after);
  if (change && change.kind === "same") return short ? "±0" : "değişmedi";
  const word = delta < 0 ? "azaldı" : "arttı", sign = delta < 0 ? "−" : "+";
  if (metric.percent || metric.key === "mi_weighted") { // a share already, or a 0–100 score: the points
    const text = `${DECIMAL.format(Math.round(Math.abs(delta) * 100) / 100)} puan`;
    return short ? `${sign}${text}` : `${text} ${word}`;
  }
  if (metric.integer) {
    const text = INTEGER.format(Math.round(Math.abs(delta)));
    const share = before > 0 ? ` (%${INTEGER.format(Math.round((Math.abs(delta) / before) * 100))})` : "";
    return short ? `${sign}${text}` : `${text} ${word}${share}`;
  }
  if (before === 0) return short ? `${sign}${DECIMAL.format(Math.abs(delta))}` : `${DECIMAL.format(Math.abs(delta))} ${word}`;
  const share = `%${INTEGER.format(Math.round((Math.abs(delta) / before) * 100))}`;
  return short ? `${sign}${share}` : `${share} ${word}`;
}

/** The ruler: a block per grade (range and name), the value before (hollow) and after (filled) on it. */
function renderRuler(key, before, after) {
  const grades = METRIC_GUIDE[key] && METRIC_GUIDE[key].grades;
  if (!grades) return null;
  const n = grades.length;
  const at = (value) => {
    if (!isNumber(value)) return null;
    let i = grades.findIndex(([, to]) => value <= to);
    if (i < 0) return 100; // above the last grade: the right end
    const [from, to] = grades[i];
    const inside = Math.max(0, Math.min(1, (value - from) / Math.max(1e-9, to - from)));
    return ((i + inside) / n) * 100;
  };
  const range = ([from, to], i) => {
    const pct = key === "duplication_pct" ? "%" : "";
    if (!Number.isInteger(from)) return `>${pct}${INTEGER.format(Math.floor(from))}`; // above the limit (duplication)
    return i === n - 1 && key !== "mi_weighted" ? `${pct}${INTEGER.format(from)}+` : `${pct}${INTEGER.format(from)}–${INTEGER.format(to)}`;
  };
  const marks = [[before, "before"], [after, "after"]].filter(([v]) => isNumber(v))
    .map(([v, side]) => el("span", {class: `ruler-dot ${side}`, style: `left: ${at(v)}%`}));
  return el("div", {class: "ruler", "aria-hidden": "true"},
    el("div", {class: "ruler-track"}, grades.map((g, i) => el("span", {class: `ruler-grade g${i}`})), marks),
    el("div", {class: "ruler-labels"}, grades.map((g, i) => el("span", null,
      el("span", {class: "ruler-range", text: range(g, i)}), el("span", {class: "ruler-name", text: g[2]})))));
}

/** "Bu sayı ne demek?": how it is counted, where the grades come from, the notes that apply. */
function renderGuide(key, before, after) {
  const guide = METRIC_GUIDE[key];
  if (!guide) return null;
  const notes = [guide.what, guide.source,
                 (key === "mean_cc" || key === "mean_cognitive") && after !== undefined ? AVERAGE_NOTE : null];
  return el("details", {class: "metric-guide"}, el("summary", {text: "Bu sayı ne demek?"}),
    notes.filter(Boolean).map((text) => el("p", {text})));
}

/** The words under the numbers: the grade before → after, the sentence, the zero note of MI. */
function renderMeaning(metric, before, after) {
  const guide = METRIC_GUIDE[metric.key];
  if (!guide) return null;
  const evaluation = after === undefined;
  const a = number(before, metric).replace(/^%/, ""), b = evaluation ? undefined : number(after, metric).replace(/^%/, "");
  const g1 = gradeOf(metric.key, before), g2 = evaluation ? null : gradeOf(metric.key, after);
  const grade = !g1 ? null : evaluation || !g2 || g1 === g2 ? el("strong", {text: g1[2]})
    : el("strong", null, el("span", {text: g1[2]}), el("span", {class: "arrow", text: " → "}), el("span", {text: g2[2]}));
  const zero = metric.key === "mi_weighted" && before === 0 && (evaluation || after === 0);
  return el("div", {class: "metric-meaning"},
    grade ? el("div", {class: "metric-grade"}, grade) : null,
    renderRuler(metric.key, before, evaluation ? null : after),
    el("p", {class: "metric-sentence", text: guide.sentence(a, b, before, after)}),
    zero ? el("p", {class: "metric-zero", text: guide.zero}) : null,
    renderGuide(metric.key, before, evaluation ? undefined : after));
}
