"use strict";
/* English for the screens, without touching their logic. The screens write Turkish (app.js and the other files);
   in English this file replaces the text on the page: every text node and the attributes placeholder, title,
   aria-label and data-label (the column label of a table cell on a phone), by (a) an exact dictionary keyed by the
   Turkish text and (b) patterns for texts built with numbers and names; a text no rule knows is split at its
   separators (" · ", ": ", ", " …) and the parts are translated one by one. A MutationObserver translates whatever
   the screens render later. The Turkish original of each node is kept (WeakMap), so switching back restores it.
   Code, diffs, file and module names are never translated (SKIP).

   Language: ?lang=en or ?lang=tr in the address wins, then localStorage["refactorit.lang"], else Turkish.
   window.i18n = {lang, t(text), translate(text), setLang(lang)}; t() is for texts that do not go to the page
   (the browser notification). Loaded before the other scripts. Plain JavaScript, no build step. */

(function () {
  const STORAGE_KEY = "refactorit.lang";
  const LANGS = ["tr", "en"];

  // ---------------------------------------------------------------- the dictionary: Turkish text -> English

  const DICT = {
    // top bar, stepper, notice
    "Adımlar": "Steps",
    "Kod": "Code",
    "Değerlendirme": "Evaluation",
    "İlerleme": "Progress",
    "Sonuç": "Result",
    "Geçmiş": "History",
    "Kapat": "Close",

    // 1. input
    "Python dosyası ya da proje zip'i · yalnızca standart kütüphane": "A Python file or a project zip · standard library only",
    "Dosya adı": "File name",
    "Dosya aç": "Open file",
    "Zip yükle": "Upload zip",
    "Python kodu": "Python code",
    "Python kodunu yapıştırın ya da .py / .zip bırakın": "Paste Python code or drop a .py / .zip file",
    "Kaldır": "Remove",
    "Yalnızca .py dosyaları açılır; her dosya bir modüldür. Test dosyaları ve": "Only .py files are read; each file is a module. Test files and",
    "modül değildir.": "are not modules.",
    "Proje en fazla 10.000 satır; refactor için seçilen modüller toplam en fazla 3.000 satır.":
      "A project can have at most 10,000 lines; the modules selected for refactoring at most 3,000 lines in total.",
    "Modülleri değerlendirmeden sonra seçersiniz.": "You select the modules after the evaluation.",
    "Sınır 1.000 satır.": "The limit is 1,000 lines.",
    "Ayarlar": "Settings",
    "Çalıştırma": "Run",
    "Tek yöntem": "One method",
    "Üç yöntemi karşılaştır": "Compare the three methods",
    "Yöntem": "Method",
    "Tek seferde": "One shot",
    "Adım adım": "Step by step",
    "İnceleme ile": "With review",
    "Claude kodu tek çağrıda düzenler.": "Claude edits the code in one call.",
    "Küçük turlarla düzenler; testten geçmeyen tur geri alınır.": "Edits in small rounds; a round that fails the tests is undone.",
    "Bir ajan düzenler, ikincisi inceler; gerekirse bir kez geri gönderir.":
      "One agent edits, a second one reviews; if needed, it sends the code back once.",
    "Karşılaştırmada üç yöntem de aynı testlerle çalışır.": "In a comparison all three methods run with the same tests.",
    "Model": "Model",
    "Hızlı": "Fast",
    "Dengeli": "Balanced",
    "En güçlü": "Strongest",
    "Testlerden ya da imza kontrolünden geçmeyen deneme geri alınır; en fazla 3 deneme.":
      "An attempt that fails the tests or the signature check is undone; at most 3 attempts.",
    "Ölçülen süre, Tek seferde: 502 satır ≈ 2 dk (çoğu test üretimi; aynı kod tekrar çalışınca testler yeniden kullanılır).":
      "Measured time, One shot: 502 lines ≈ 2 min (mostly test generation; when the same code runs again, its tests are reused).",
    "Değerlendir": "Evaluate",
    "Değerlendiriliyor…": "Evaluating…",
    "Değerlendirme kodu ölçer; testler bu sırada arka planda (Claude ile) hazırlanmaya başlar.":
      "The evaluation measures the code; meanwhile the tests start being prepared in the background (with Claude).",
    "Dosya okunamadı.": "The file could not be read.",
    "Dosya 20 MB'den büyük.": "The file is larger than 20 MB.",
    "Dosya adında ya da zip'teki yollarda < > : \" | ? * varsa adı değiştirip yeniden deneyin.":
      "If the file name or a path in the zip contains < > : \" | ? *, rename it and try again.",
    "Yeniden dene": "Try again",

    // 2. evaluation
    "← Kodu düzenle": "← Edit code",
    "Refactor et": "Refactor",
    "Karşılaştırmayı başlat": "Start comparison",
    "Ölçüm sonucu yok: analizör sonuç vermedi.": "No measurements: the analyzer returned no result.",
    "Modüller": "Modules",
    "Önerilenleri seç": "Select suggested",
    "Seçimi temizle": "Clear selection",
    "Kod, satır numaralarıyla": "Code, with line numbers",
    "Çalışma sırası": "Run order",
    "Bir modül, onu import eden seçili modüllerden sonra düzenlenir; onların testleri de koşulur. Aynı adımdakiler birbirini import etmez, aynı anda çalışır.":
      "A module is edited after the selected modules that import it, and their tests run too. Modules in the same step do not import each other and run at the same time.",
    "En sorunlu 5 fonksiyon": "Top 5 problem functions",
    "Kod kokuları": "Code smells",
    "Bu proje refactor edilemez": "This project cannot be refactored",
    "Bu kod refactor edilemez": "This code cannot be refactored",
    "Seçilebilen modül yok; nedenleri listede.": "No module can be selected; the reasons are in the list.",
    "Sorun": "Problem",
    "yüksek daha iyi": "higher is better",
    "düşük daha iyi": "lower is better",
    "Seçilen fonksiyon kodda işaretlenir": "The selected function is marked in the code",
    "Desteklenmeyen kod ölçülmez.": "Unsupported code is not measured.",
    "Ölçüm yok.": "No measurements.",
    "Fonksiyon bulunmadı.": "No functions found.",
    "Kod kokusu bulunmadı.": "No code smells found.",
    "Kod yok": "No code",
    "Bu proje desteklenmiyor": "This project is not supported",
    "Bu kod desteklenmiyor": "This code is not supported",
    "Kod bu sekmede yok. Görmek için kodu yeniden yapıştırıp değerlendirin.":
      "The code is not in this tab. To see it, paste the code again and evaluate it.",
    "Sorun puanı": "Problem score",
    "Puanın ayrıntısı yok.": "No breakdown of the score.",
    "Ad": "Name",
    "Kural": "Rule",
    "Yer": "Location",
    "Satır": "Lines",
    "Üç yöntem": "Three methods",

    // metrics (app.js METRICS, SCORE_PART_TEXT)
    "Ortalama karmaşıklık": "Mean complexity",
    "döngüsel (CC)": "cyclomatic (CC)",
    "Bilişsel karmaşıklık": "Cognitive complexity",
    "ortalama": "mean",
    "Bakım kolaylığı": "Maintainability",
    "Tekrarlanan kod": "Duplicated code",
    "yüzde": "percent",
    "Kod kokusu": "Code smells",
    "sayı": "count",
    "Döngüsel karmaşıklık (CC)": "Cyclomatic complexity (CC)",
    "Bilişsel karmaşıklık ÷ 2": "Cognitive complexity ÷ 2",
    "Kod kokusu × 3": "Code smells × 3",
    "Tekrarlanan satır ÷ 5": "Duplicated lines ÷ 5",
    "iyileşti": "improved",
    "kötüleşti": "got worse",
    "değişmedi": "unchanged",

    // smells (tool/analyzer/names.py, name_tr); app.js also gives the English name (data-en)
    "Uzun fonksiyon": "Long function",
    "Büyük sınıf": "Large class",
    "Uzun parametre listesi": "Long parameter list",
    "Ölü kod (kullanılmayan import ya da değişken)": "Dead code (unused import or variable)",
    "Karmaşık koşul": "Complex conditional",
    "Derin iç içe yapı": "Deep nesting",
    "Sihirli sayı": "Magic number",
    "Döngüsel bağımlılık": "Cyclic dependency",
    "Yutulan ya da fazla genel yakalanan hata": "Swallowed or broad exception",
    "Değiştirilebilir varsayılan argüman": "Mutable default argument",
    "Tutarsız ya da gereksiz return": "Inconsistent or redundant return",
    "Atlatılmış tip güvenliği": "Bypassed type safety",

    // problems of the code (app.js PROBLEM_TEXT)
    "Yalnızca .py dosyaları desteklenir.": "Only .py files are supported.",
    "Sözdizimi hatası: Python kodu ayrıştıramadı.": "Syntax error: Python could not parse the code.",
    "Standart kütüphane dışında bir modül kullanılıyor. Konteynerlerde ağ olmadığı için yalnızca standart kütüphane desteklenir.":
      "The code uses a module outside the standard library. The containers have no network, so only the standard library is supported.",
    "1.000 satır sınırı aşıldı.": "The 1,000-line limit is exceeded.",
    "Dosya adı Python modül adı olarak kullanılamaz (boşluk, tire, rakamla başlama ya da anahtar kelime); testler ve refactor kodu import edemez.":
      "The file name cannot be a Python module name (a space, a hyphen, a leading digit or a keyword); the tests and the refactoring could not import the code.",
    "Kod boş.": "The code is empty.",
    "Dosya UTF-8 metin değil.": "The file is not UTF-8 text.",

    // reasons (app.js REASON_TEXT)
    "Hiçbir deneme kabul edilmedi; son deneme testlerden geçmedi. Kod değiştirilmedi.":
      "No attempt was accepted; the last attempt failed the tests. The code was not changed.",
    "Hiçbir deneme kabul edilmedi; son deneme public imzaları değiştirdi. Kod değiştirilmedi.":
      "No attempt was accepted; the last attempt changed public signatures. The code was not changed.",
    "Claude kodu değiştirmedi.": "Claude did not change the code.",
    "Zaman aşımı: hiçbir denemenin Claude çağrısı süresinde bitmedi.": "Timeout: no attempt's Claude call finished in time.",
    "Claude çağrısı hiçbir denemede başarılı olmadı.": "The Claude call failed in every attempt.",
    "Kullanım sınırı doldu; iş bu modül bitmeden durdu. Daha sonra yeniden başlatılabilir.":
      "The usage limit was reached; the job stopped before this module finished. It can be started again later.",
    "İptal edildi; bu modül bitmeden durdu.": "Cancelled; the job stopped before this module finished.",

    // errors (app.js ERROR_TEXT)
    "Değerlendirme bulunamadı (servis verisi silinmiş olabilir).": "Evaluation not found (the service data may have been deleted).",
    "Bu iş bulunamadı.": "This job was not found.",
    "Bu kod desteklenmiyor; refactor başlatılamaz.": "This code is not supported; the refactoring cannot start.",
    "Seçilen modül bu kodda yok.": "The selected module is not in this code.",
    "Geçersiz istek.": "Invalid request.",
    "Kod çok büyük.": "The code is too large.",
    "Serviste dosya yükleme kapalı: python-multipart kurulu değil (python -m pip install python-multipart).":
      "File upload is off in the service: python-multipart is not installed (python -m pip install python-multipart).",
    "Docker çalışmıyor. Docker Desktop'ı açıp yeniden deneyin.": "Docker is not running. Open Docker Desktop and try again.",
    "Claude token dosyası (.env) bulunamadı.": "Claude token file (.env) not found.",
    "İş zaten bitmişti.": "The job had already finished.",
    "Servis iş sırasında durdu; iş yarıda kaldı.": "The service stopped during the job; the job was left unfinished.",
    "Beklenmeyen bir hata oluştu.": "An unexpected error occurred.",
    "Servise ulaşılamadı.": "Could not reach the service.",
    "Hata": "Error",

    // statuses and outcomes
    "Sırada": "Queued",
    "Çalışıyor": "Running",
    "Kota bekleniyor": "Waiting for quota",
    "Bitti": "Done",
    "Hatayla bitti": "Ended with an error",
    "İptal edildi": "Cancelled",
    "Kontrolden geçti": "Passed the checks",
    "Değiştirilmedi": "Unchanged",
    "Başarısız": "Failed",
    "Dengeli (Sonnet)": "Balanced (Sonnet)",
    "Hızlı (Haiku)": "Fast (Haiku)",
    "En güçlü (Opus)": "Strongest (Opus)",
    "Pynguin + Claude testleri": "Pynguin + Claude tests",
    "yalnızca Claude testleri": "Claude tests only",

    // 3. progress
    "Geçen süre": "Elapsed time",
    "Bitince bildir": "Notify when done",
    "İptal": "Cancel",
    "Yenile": "Refresh",
    "Sayfa kapansa da iş sürer; Geçmiş'ten açılır.": "The job goes on if the page closes; open it again from History.",
    "Günlük": "Log",
    "Bağlantı kapandı.": "Connection closed.",
    "Bağlantı koptu, yeniden bağlanılıyor…": "Connection lost, reconnecting…",
    "Önbellekteki sonuç kullanıldı": "The cached result was used",
    "Durum": "Status",
    "İş": "Job",
    "Testler üretiliyor": "Generating tests",
    "Testler hazır": "Tests ready",
    "Testler hazır (bu kod için daha önce üretilmişti)": "Tests ready (generated earlier for this code)",
    "Test üretimi başarısız": "Test generation failed",
    "Testler": "Tests",
    "İnceleme geri gönderdi, yeniden düzenleniyor": "The review sent it back; editing again",
    "Claude düzenliyor": "Claude is editing",
    "İnceleniyor": "Reviewing",
    "Kontrol, üretilen testleri bekliyor": "Check: waiting for the generated tests",
    "Kontrol: testler ve imza": "Check: tests and signatures",
    "Adım": "Step",
    "Modül": "Module",
    "bilgi gelmedi": "no information received",
    "Düzenleme (inceleme geri gönderdi)": "Editing (sent back by the review)",
    "Düzenleme": "Editing",
    "İnceleme": "Review",
    "ikinci ajan inceliyor": "the second agent is reviewing",
    "geri gönderdi": "sent it back",
    "Kontrol": "Check",
    "üretilen testler bekleniyor": "waiting for the generated tests",
    "testler ve imza": "tests and signatures",
    "önceki deneme geri alındı": "the previous attempt was undone",
    "Önceki deneme geri alındı": "The previous attempt was undone",
    "bekliyor": "pending",
    "sürüyor": "in progress",
    "tamam": "done",
    "sorun": "problem",
    "Durdurmak için tekrar tıklayın": "Click again to stop",
    "İptal ediliyor…": "Cancelling…",
    "İş zaten bitmişti; sonucu açıldı.": "The job had already finished; its result is open.",
    "aynı testler": "same tests",
    "iş durdu": "job stopped",
    "adımlar": "steps",
    "durdu": "stopped",
    "sırada": "queued",
    "modüller": "modules",
    "Çalışma sırasındaki adımı": "Its step in the run order",
    "Bitmeden durdu": "Stopped before finishing",
    "Başlamadı": "Not started",
    "Test üretilemedi": "Tests could not be generated",

    // 4. result
    "← Değerlendirme": "← Evaluation",
    "Yeni kod": "New code",
    "Motor sürümü": "Engine version",
    "Önbellekten: aynı kod, modüller, yöntem ve model daha önce çalıştırılmıştı.":
      "From cache: the same code, modules, method and model were run before.",
    "Önbellekten: aynı kod, yöntem ve model daha önce çalıştırılmıştı.": "From cache: the same code, method and model were run before.",
    "Sistem hatası.": "System error.",
    "İptal edildi.": "Cancelled.",
    "İptalden önce biten sonuçlar aşağıda.": "The results finished before the cancellation are below.",
    "Sonuç yok.": "No result.",
    "Sonuçta modül yok.": "No modules in the result.",
    "Motor notları": "Engine notes",
    "Uyarı": "Warning",
    "Neden": "Reason",
    "Neden bildirilmedi.": "No reason given.",
    "Hiçbir deneme kontrole ulaşmadı.": "No attempt reached the check.",
    "Testler koşulamadı:": "Tests could not run:",
    "Testler üretilemedi:": "Tests could not be generated:",
    "davranış testlerle kontrol edilmedi, yalnızca imzalar karşılaştırıldı.": "the behaviour was not checked with tests; only the signatures were compared.",
    "davranış testlerle kontrol edilmedi.": "the behaviour was not checked with tests.",
    "Son deneme": "Last attempt",
    "Üretilen test koşulmadı.": "The generated tests did not run.",
    "Test koşulmadı (0 test dosyası).": "No tests ran (0 test files).",
    "Test koşulmadı.": "No tests ran.",
    "Test hatası": "Test error",
    "Test üretilemedi.": "Tests could not be generated.",
    "Plan": "Plan",
    "Satır kapsamı": "Line coverage",
    "Kapsam düşük: davranışın bir kısmı kontrol edildi.": "Low coverage: only part of the behaviour was checked.",
    "Tutulan testler": "Kept tests",
    "Test üretimi": "Test generation",
    "Test bilgisi yok.": "No test information.",
    "Testler (son deneme)": "Tests (last attempt)",
    "İmza kontrolü (son deneme)": "Signature check (last attempt)",
    "İmza kontrolü": "Signature check",
    "Bilgi yok.": "No information.",
    "Son denemede imzalar aynıydı.": "In the last attempt the signatures were the same.",
    "Public fonksiyon ve sınıf imzaları aynı.": "Public function and class signatures are unchanged.",
    "Son denemede imzalar değişti:": "In the last attempt the signatures changed:",
    "İmzalar değişti:": "Signatures changed:",
    "Claude çağrıları": "Claude calls",
    "Test bekleme": "Waiting for tests",
    "Test koşusu": "Test run",
    "Toplam": "Total",
    "Süre": "Time",
    "Tahmini maliyet": "Estimated cost",
    "API liste fiyatıyla tahmin; Max hesabında gerçek ödeme değil.": "Estimated at the API list price; not an actual charge on a Max account.",
    "Kod kokuları: önce → sonra": "Code smells: before → after",

    // what the system does (work.js, #300)
    "Pynguin orijinal koddan otomatik test üretir; Claude, refactor'dan ayrı bir çağrıda, kapsanmayan fonksiyonlara test yazar. Testler orijinal kodda iki kez koşulur, geçmeyen test atılır.":
      "Pynguin generates tests from the original code automatically; Claude, in a call separate from the refactoring, writes tests for the functions left uncovered. The tests run twice on the original code; a test that fails is dropped.",
    "Claude modülü tek çağrıda yeniden düzenler: davranış aynı kalmalı, public imzalar değişmemeli.":
      "Claude refactors the module in one call: the behaviour must stay the same and the public signatures must not change.",
    "Claude küçük turlarla düzenler (en fazla 3 değişiklik turu); testlerden geçmeyen tur geri alınır.":
      "Claude refactors in small rounds (at most 3 rounds that change the code); a round that fails the tests is undone.",
    "Bir ajan düzenler, ikinci ajan inceler; inceleyen uygun bulmazsa bir kez geri gönderir.":
      "One agent refactors, a second agent reviews; if the reviewer disagrees, it sends the change back once.",
    "İkinci ajan değişikliği okur; davranış ya da imza riski görürse düzenleyene geri gönderir.":
      "The second agent reads the change; if it sees a risk to the behaviour or the signatures, it sends it back to the refactoring agent.",
    "Yeni kod, internete kapalı ve salt okunur bir Docker konteynerinde üretilen testlerle çalıştırılır; public fonksiyon ve sınıf imzaları eskisiyle karşılaştırılır.":
      "The new code runs with the generated tests in a read-only Docker container without internet access; the public function and class signatures are compared with the old ones.",
    "Önceki deneme kontrolden geçmedi: kod geri alındı, kalan testler Claude'a bildirildi. Modül başına en fazla 3 deneme.":
      "The previous attempt failed the checks: the code was undone and the failing tests were reported to Claude. At most 3 attempts per module.",
    "Kod önce ve sonra aynı analizörle ölçülür: karmaşıklık, bilişsel karmaşıklık, bakım kolaylığı, tekrar ve kod kokuları.":
      "The code is measured before and after with the same analyzer: complexity, cognitive complexity, maintainability, duplication and code smells.",
    "Modüller import sırasına göre düzenlenir; bir modülün kontrolünde onu import eden modüllerin testleri de koşulur.":
      "The modules are refactored in import order; the check of a module also runs the tests of the modules that import it.",
    "Üç yöntem aynı kod ve aynı testlerle ayrı ayrı çalışır; sonuçlar yan yana karşılaştırılır.":
      "The three approaches run separately on the same code with the same tests; the results are compared side by side.",
    "Fonksiyon başına ortalama döngüsel karmaşıklık (Radon): her if, döngü ve mantık operatörü koda bir yol ekler. Düşük daha iyi.":
      "Mean cyclomatic complexity per function (Radon): every if, loop and boolean operator adds a path through the code. Lower is better.",
    "Kodun okunmasının ne kadar zor olduğu (complexipy): iç içe yapılar daha çok puan alır. Fonksiyon başına ortalama; düşük daha iyi.":
      "How hard the code is to read (complexipy): nested structures score more. Mean per function; lower is better.",
    "Bakım kolaylığı indeksi (Radon MI, 0–100), dosyaların satır sayısıyla ağırlıklı ortalaması. Yüksek daha iyi.":
      "Maintainability index (Radon MI, 0–100), the mean of the files weighted by their lines of code. Higher is better.",
    "Birbirinin kopyası olan satırların yüzdesi (jscpd). Düşük daha iyi.":
      "The percentage of lines that are copies of each other (jscpd). Lower is better.",
    "Analizörün bulduğu kod kokularının sayısı: uzun fonksiyon, derin iç içe yapı, çok parametre, tekrarlanan kod gibi. Düşük daha iyi.":
      "The number of code smells the analyzer finds, such as long functions, deep nesting, many parameters and duplicated code. Lower is better.",
    "Bu işte neler yapıldı":
      "What this job did",
    "önbellekten: sayılar ilk çalıştırmanın":
      "from the cache: the numbers are those of the first run",
    "Düzenlenen modül":
      "Refactored modules",
    "Claude denemesi":
      "Claude attempts",
    "Docker'da koşulan test":
      "Tests run in Docker",
    "Değişen satır":
      "Changed lines",
    "İyileşen metrik":
      "Improved metrics",
    "toplam":
      "total",
    "public imzalar aynı":
      "public signatures unchanged",
    "Kabul: yeni kod testlerden ve imza kontrolünden geçti. Geçmeyen modül olduğu gibi kalır.":
      "Accepted: the new code passed the tests and the signature check. A module that does not pass stays as it was.",
    "Her deneme yeni bir Claude oturumudur; kontrolden geçmeyen deneme geri alınır. Modül başına en fazla 3.":
      "Every attempt is a new Claude session; an attempt that fails the checks is undone. At most 3 per module.",
    "Kabul edilen yeni kod üzerinde, internete kapalı ve salt okunur bir konteynerde; sayılar son denemenindir.":
      "On the accepted new code, in a read-only container without internet access; the numbers are those of the last attempt.",
    "Public fonksiyon ve sınıfların adları ve parametreleri eskisiyle karşılaştırılır; kodu kullananlar etkilenmesin.":
      "The names and parameters of the public functions and classes are compared with the old ones, so code that uses them is not affected.",
    "Eklenen ve silinen satırlar; aşağıda her değişiklik ayrı ayrı kabul ya da reddedilebilir.":
      "Lines added and deleted; below, each change can be accepted or rejected on its own.",
    "5 ana metrikten eşiği aşarak iyileşenler (ADR 003, D20).":
      "The primary metrics (of 5) that improved past their threshold (ADR 003, D20).",
    "5 ana metrikten eşiği aşarak iyileşenler (ADR 003, D20); modül başına sayılır.":
      "The primary metrics (of 5) that improved past their threshold (ADR 003, D20); counted per module.",
    "önce": "before",
    "sonra": "after",
    "Projenin orijinal kodu servisten gelmiyor": "The service does not send the project's original code",
    "Orijinal kod bu sekmede yok": "The original code is not in this tab",
    "Fark orijinal koda uygulanamadı (satırlar eşleşmiyor)": "The diff could not be applied to the original code (the lines do not match)",
    "Fark okunamadı": "The diff could not be read",
    "Değişiklikler": "Changes",
    "Sonuçta fark yok.": "No diff in the result.",
    "Yükleniyor…": "Loading…",
    "Satır içi göster": "Show inline",
    "Yan yana göster": "Show side by side",
    "Değişmeyenleri gizle": "Hide unchanged",
    "Tümünü göster": "Show all",
    "Fark görünümü yüklenemedi (internet bağlantısı yok olabilir); birleşik fark gösteriliyor.":
      "The diff view could not load (there may be no internet connection); showing the unified diff.",
    "Birleşik fark": "Unified diff",

    // footer (service health)
    "Servis": "Service",
    "Docker var": "Docker available",
    "Docker yok": "Docker not available",
    "token dosyası var": "token file found",
    "token dosyası yok": "no token file",
    "kota uygun": "quota OK",
    "kota azaldı": "quota low",
    "kota doldu": "quota used up",
    "kota": "quota",
    "ulaşılamadı": "unreachable",

    // compare.js
    "onay": "approve",
    "ret": "reject",
    "belirsiz": "unclear",
    "değerlendirme bulguları": "evaluation findings",
    "ölçüm bulguları": "measurement findings",
    "Farkı ve ayrıntıları görmek için bir kart seçin.": "Choose a card to see the diff and the details.",
    "Aynı kod, aynı model, aynı testler; testler bir kez üretilir, süreler bu bekleme olmadan karşılaştırılır. Her satırın en iyi değeri işaretli.":
      "Same code, same model, same tests; the tests are generated once, and times are compared without that wait. The best value of each row is marked.",
    "Aynı kod, aynı model, aynı testler; testler bir kez üretilir, süreler bu bekleme olmadan karşılaştırılır. Her satırın en iyi değeri işaretli; testi koşulmayan sonuç sayılmaz.":
      "Same code, same model, same tests; the tests are generated once, and times are compared without that wait. The best value of each row is marked; a result without a test run does not count.",
    "Her satırın en iyi değeri işaretli.": "The best value of each row is marked.",
    "Her satırın en iyi değeri işaretli; testi koşulmayan sonuç sayılmaz.": "The best value of each row is marked; a result without a test run does not count.",
    "Sonuç yok": "No result",
    "Sonuç gelmedi.": "No result received.",
    "İş bu yöntem bitmeden durdu.": "The job stopped before this method finished.",
    "Bu modülün sonucu yok.": "This module has no result.",
    "Test koşulmadı: davranış testlerle kontrol edilmedi.": "No tests ran: the behaviour was not checked with tests.",
    "Ayrıntıyı göster": "Show details",
    "en iyi": "best",
    "Metrikler: önce → sonra": "Metrics: before → after",
    "hiçbir deneme ulaşmadı": "no attempt reached it",
    "koşulmadı": "did not run",
    "İmza (son deneme)": "Signatures (last attempt)",
    "İmza": "Signatures",
    "bilgi yok": "no information",
    "korundu": "unchanged",
    "Maliyet (tahmini)": "Cost (estimated)",
    "geri göndermedi": "did not send it back",
    "kararlar": "verdicts",
    "cevap yok": "no answer",
    "ikinci geri göndermede durduruldu": "stopped at the second send-back",

    // history.js
    "Son işler, en yeni üstte": "Recent jobs, newest first",
    "çalışıyor": "running",
    "kota bekliyor": "waiting for quota",
    "Kota açılınca kaldığı yerden devam eder": "Resumes where it left off when the quota opens",
    "bitti": "done",
    "iptal": "cancelled",
    "hata": "error",
    "Karşılaştırma": "Comparison",
    "bu tarayıcıda yok": "not available in this browser",
    "tarayıcıda izin kapalı": "permission off in the browser",
    "izin verilmedi": "permission not given",
    "Refactor bitti": "Refactor done",
    "Karşılaştırma bitti": "Comparison done",
    "Refactor hata ile bitti": "Refactor ended with an error",
    "Karşılaştırma hata ile bitti": "Comparison ended with an error",
    "Refactor iptal edildi": "Refactor cancelled",
    "Karşılaştırma iptal edildi": "Comparison cancelled",
    "Servise ulaşılamadı; liste güncel olmayabilir.": "Could not reach the service; the list may be out of date.",
    "Henüz iş yok.": "No jobs yet.",
    "bu tarayıcıdan": "from this browser",
    "Dosya": "File",
    "Tarih": "Date",
    "önbellekten": "from cache",
    "Eski bir motor ya da prompt sürümüyle üretildi": "Made with an older engine or prompt version",
    "eski sürüm": "old version",

    // hunks.js
    "Karar vermediğiniz değişiklik kabul sayılır: hepsi kabul edilmiş hal, testlerden ve imza kontrolünden geçen haldir.":
      "A change you have not decided on counts as accepted: the version with every change accepted is the one that passed the tests and the signature check.",
    "Karar vermediğiniz değişiklik kabul sayılır. Test koşulmadı; hepsi kabul edilmiş hal yalnızca imza kontrolünden geçti.":
      "A change you have not decided on counts as accepted. No tests ran; the version with every change accepted only passed the signature check.",
    "Bu seçim test edilmedi. Yalnızca hepsi kabul edilmiş hal testlerden geçti.":
      "This choice was not tested. Only the version with every change accepted passed the tests.",
    "Bu seçim hiç kontrol edilmedi. Yalnızca hepsi kabul edilmiş hal imza kontrolünden geçti.":
      "This choice was not checked at all. Only the version with every change accepted passed the signature check.",
    "Reddedilen değişiklik dosyada eski haliyle kalır.": "A rejected change stays as it was in the file.",
    "kabul edildi": "accepted",
    "reddedildi": "rejected",
    "↶ Geri al": "↶ Undo",
    "Tümünü kabul et": "Accept all",
    "Tümünü reddet": "Reject all",
    "✓ Tümü kabul edildi": "✓ All accepted",
    "✗ Tümü reddedildi": "✗ All rejected",
    "Seçilenlerle indir": "Download with selected",
    "Projeyi zip olarak indir": "Download the project as a zip",
    "Değişiklikler hazırlanıyor…": "Preparing the changes…",
    "Değişiklikleri tek tek seç": "Choose changes one by one",
    "Değişiklikleri kabul et ya da reddet": "Accept or reject the changes",
    "fark yok": "no diff",
    "değişiklikler ayrı ayrı birleştirilemedi": "the changes could not be merged one by one",
    "orijinal kod bu sekmede yok": "the original code is not in this tab",
    "fark okunamadı": "the diff could not be read",
    "Göster": "Show",
    "kodda göster": "show in the code",
    "✓ Kabul": "✓ Accept",
    "✗ Reddet": "✗ Reject",

    // preview.js
    "Ön sonuç · doğrulanmadı, testler sürüyor": "Preview · not verified, tests running",
    "Ön sonuç · imzalar değişti, kabul edilmeyecek": "Preview · signatures changed, will not be accepted",
    "Testlerden geçmedi, geri alındı": "Failed the tests, undone",
    "İmzalar değiştiği için geri alındı": "Undone because the signatures changed",
    "Bu tur kontrol edildi; tutulan tur sonuçta görünür": "This round was checked; the kept round appears in the result",
    "Modül kontrolden geçti; kod sonuç ekranında": "Module passed the checks; the code is on the result screen",
    "Kod değiştirilmedi": "Code unchanged",
    "Modül refactor edilemedi": "The module could not be refactored",
    "İş durdu; ön sonuç doğrulanmadı": "Job stopped; the preview was not verified",
    "deneme": "attempt",
    "Fark": "Diff",
    "Değişen imzalar:": "Changed signatures:",
    "Metrikler ölçülüyor…": "Measuring metrics…",
    "Metrikler (doğrulanmadı)": "Metrics (not verified)",
    "Metrikler (doğrulanmadı): bazı metrikler kötüleşti": "Metrics (not verified): some metrics got worse",

    // metrics.js: grades, the guide
    "Bu sayı ne demek?": "What does this number mean?",
    "Tekrar eden kod yok.": "No repeated code.",
    "basit": "simple",
    "orta": "moderate",
    "karmaşık": "complex",
    "çok karmaşık": "very complex",
    "kabul edilir": "acceptable",
    "sınırın üstünde": "over the limit",
    "düşük": "low",
    "yüksek": "high",
    "fazla": "too much",
    "Bir fonksiyonda kodun ayrılabildiği yol sayısı: başlangıçta 1; her if, elif, for, while, except, and, or ve koşullu ifade 1 ekler. Bu sayı, fonksiyonun bütün yollarını sınamak için gereken en az test sayısıdır. Kartta bütün fonksiyon ve metotların ortalaması var.":
      "The number of paths the code of a function can take: 1 to start; every if, elif, for, while, except, and, or and conditional expression adds 1. It is the least number of tests needed to try every path of the function. The card shows the mean over all functions and methods.",
    "Kodu okuyan birinin zorlanma puanı: her if, for, while, except ve mantık zinciri 1 ekler; iç içe her seviye 1 daha ekler. Düz sıralanmış koşullar az, iç içe geçmiş koşullar çok puan alır. Kartta bütün fonksiyonların ortalaması var.":
      "How hard the code is for a reader: every if, for, while, except and chain of logic adds 1; every level of nesting adds 1 more. Conditions in a row score little, nested ones a lot. The card shows the mean over all functions.",
    "0–100 arası tek bir puan: dosyanın hacmi (Halstead), toplam karmaşıklığı ve satır sayısı bir formülde birleşir; büyüdükçe puan düşer. Dosyaların puanı satır sayılarına göre ağırlıklı ortalanır (ADR 003, D6).":
      "One score from 0 to 100: the file's volume (Halstead), its total complexity and its line count go into one formula; the bigger the file, the lower the score. The files' scores are averaged weighted by their lines (ADR 003, D6).",
    "Kod satırlarının yüzde kaçı başka bir yerde aynen tekrar ediyor (jscpd; en az 5 satır ve 50 kelimelik kopyalar).":
      "What share of the code's lines is repeated word for word elsewhere (jscpd; copies of at least 5 lines and 50 words).",
    "Bulunan kod kokusu sayısı: uzun fonksiyon, uzun parametre listesi, derin iç içe yapı, sihirli sayı, ölü kod gibi 12 tür. Aynı türden bir koku bir fonksiyonda bir kez sayılır.":
      "The number of code smells found: long function, long parameter list, deep nesting, magic number, dead code and other kinds, 12 in all. A smell of one kind is counted once per function.",
    "Sınıflar: Radon'un McCabe sınıfları (A 1–5, B 6–10, C 11–20, D 21–30, E–F 31 ve üstü).":
      "Grades: Radon's McCabe ranks (A 1–5, B 6–10, C 11–20, D 21–30, E–F 31 and above).",
    "Sınır: SonarQube'un fonksiyon başına kabul ettiği en yüksek değer 15.":
      "Limit: the highest value SonarQube accepts per function is 15.",
    "Sınıflar: Radon'un MI sınıfları (C 0–9, B 10–19, A 20–100).":
      "Grades: Radon's MI ranks (C 0–9, B 10–19, A 20–100).",
    "Sınır: SonarQube'un kalite kapısı, yeni kodda en fazla %3 tekrar.":
      "Limit: SonarQube's quality gate, at most 3% duplication in new code.",
    "Türlerin listesi kod kokuları tablosunda.":
      "The kinds are listed in the code smells table.",
    "Puan 0: formül dosyanın tamamına uygulanır ve çok uzun bir dosyada 0'ın altına düşer, 0 yazılır. Dosya bölünmedikçe bu metrik iyileşmeyi göstermez; karmaşıklık metriklerine bakın.":
      "Score 0: the formula is applied to the whole file and falls below 0 for a very long file, so 0 is written. Unless the file is split, this metric does not show the improvement; look at the complexity metrics.",
    "Not: ortalama, uzun bir fonksiyon küçük parçalara bölündüğünde de düşer; en sorunlu fonksiyonlar değerlendirme ekranında tek tek listelenir.":
      "Note: a mean also falls when a long function is split into small parts; the most problematic functions are listed one by one on the evaluation screen.",
    // architecture.js (#297)
    "Mimari": "Architecture",
    "Mimari: önce → sonra": "Architecture: before → after",
    "Mimari diyagramı": "Architecture diagram",
    "Önce": "Before",
    "Sonra": "After",
    "Sınıflar ve fonksiyonlar": "Classes and functions",
    "Modül bağımlılıkları": "Module dependencies",
    "Görünüm": "View",
    "Yalnızca değişenler ve komşuları": "Only what changed and its neighbours",
    "Uzaklaştır": "Zoom out",
    "Yakınlaştır": "Zoom in",
    "Sığdır": "Fit",
    "modül fonksiyonları": "module functions",
    "eklendi": "added",
    "silindi": "removed",
    "değişti": "changed",
    "kalıtım": "inheritance",
    "kullanır": "uses",
    "kullanır / import eder": "uses / imports",
    "Mimaride değişiklik yok": "No change in the architecture",
    "önce:": "before:",
    // charts.js (#298)
    "Önce": "Before",
    "Sonra": "After",
    "Metrik": "Metric",
    "Grafikler": "Charts",
    "Grafik: yöntemler": "Chart: approaches",
    "Tablo olarak göster": "Show as a table",
    "5 ana metrik: önce → sonra": "5 primary metrics: before → after",
    "Her satır kendi ölçeğinde; bakım kolaylığı 0–100.": "Each row on its own scale; maintainability 0–100.",
    "Kod kokuları, türe göre": "Code smells by type",
    "Kod kokuları, türe göre (kabul edilen modüller)": "Code smells by type (accepted modules)",
    "Bütün satırlar aynı ölçekte.": "All rows on one scale.",
    "Düşük daha iyi; bütün modüller aynı ölçekte.": "Lower is better; all modules on one scale.",
    "Yüksek daha iyi; bütün modüller aynı ölçekte.": "Higher is better; all modules on one scale.",
    "Düşük daha iyi; üç yöntem aynı ölçekte, önce değeri aynı kod.": "Lower is better; the three approaches on one scale, the before value is the same code.",
    "Yüksek daha iyi; üç yöntem aynı ölçekte, önce değeri aynı kod.": "Higher is better; the three approaches on one scale, the before value is the same code.",

    // uml.js (#299)
    "UML'den kod": "Code from UML",
    "Bir sınıf diyagramından Python kodu": "Python code from a class diagram",
    "Mermaid classDiagram ya da PlantUML": "Mermaid classDiagram or PlantUML",
    "← Kod": "← Code",
    "Örnek diyagram": "Example diagram",
    "Örnek sonuç": "Sample result",
    "UML sınıf diyagramı, metin olarak": "UML class diagram as text",
    "classDiagram ile başlayan Mermaid ya da @startuml ile başlayan PlantUML metni":
      "Mermaid text starting with classDiagram, or PlantUML starting with @startuml",
    "Kodu üret": "Generate the code",
    "Gönderiliyor…": "Sending…",
    "Claude diyagramdaki sınıfları, alanları ve metotları yalnızca standart kütüphaneyle yazar. Kod diyagrama uymazsa ya da import edilemezse eksikler söylenerek yeniden denenir; en fazla 3 deneme.":
      "Claude writes the diagram's classes, fields and methods with the standard library only. If the code does not match the diagram or cannot be imported, it tries again with what is missing; at most 3 attempts.",
    "PlantUML algılandı": "PlantUML detected",
    "Mermaid classDiagram algılandı": "Mermaid classDiagram detected",
    "Biçim tanınmadı: ilk satır classDiagram ya da @startuml olmalı": "Format not recognised: the first line must be classDiagram or @startuml",
    "Önizleme": "Preview",
    "Diyagramda sınıf yok.": "The diagram has no classes.",
    "Servis UML'den kod üretmeyi henüz desteklemiyor (#291, #295).": "The service does not generate code from UML yet (#291, #295).",
    "Örnek sonucu göster": "Show the sample result",
    "Örnek sonuç yüklenemedi.": "The sample result could not be loaded.",
    "Örnek sonuç.": "Sample result.",
    "Servis UML'den kod üretmeyi henüz desteklemiyor (#291, #295); bu kod elle yazıldı ve ekranın nasıl görüneceğini gösterir.":
      "The service does not generate code from UML yet (#291, #295); this code was written by hand and shows what the screen will look like.",
    "Kod üretiliyor…": "Generating the code…",
    "Kod üretilemedi.": "The code could not be generated.",
    "Diyagrama uyum": "Match with the diagram",
    "Ekranın sayımı; servisin uyum skoru (#294) gelince onun yerine geçer.": "Counted by the screen; the service's conformance score (#294) will replace it.",
    "Sınıflar": "Classes",
    "Alanlar": "Fields",
    "Metotlar": "Methods",
    "Kalıtım": "Inheritance",
    "İlişkiler": "Relations",
    "Diyagramdaki her öğe kodda var.": "Every item of the diagram is in the code.",
    "sınıf": "class",
    "metot": "method",
    "alan": "field",
    "fonksiyon": "function",
    "Diyagram ve üretilen kod yan yana": "The diagram and the generated code side by side",
    "Diyagram": "Diagram",
    "Üretilen kod": "Generated code",
    "kodda fazla": "extra in the code",
    "kodda eksik": "missing in the code",
    "farklı": "different",
    "Kodu indir": "Download the code",
    "Değerlendir ve refactor et": "Evaluate and refactor",
    "Değerlendirme kodu ölçer; ardından her zamanki gibi refactor edilebilir.": "The evaluation measures the code; then it can be refactored as usual.",
    "Üretilen kod, satır numaralarıyla": "Generated code, with line numbers",

    // functions.js
    "Fonksiyonlar: önce → sonra": "Functions: before → after",
    "Ortalamaların arkasındaki fonksiyonlar tek tek": "The functions behind the means, one by one",
    "Analizci her fonksiyonu ayrı ölçer (#293). Karar yolu: fonksiyonun bütün yollarını sınamak için gereken en az test sayısı. Okuma zorluğu: koşullar iç içe geçtikçe artar. Bir fonksiyon parçalara bölününce parçaları da burada kendi değerleriyle görünür.":
      "The analyzer measures every function on its own (#293). Decision paths: the least number of tests needed to try every path of the function. Reading difficulty: grows as conditions are nested. When a function is split, its parts are shown here with their own values.",
    "En sorunlu fonksiyon": "Most problematic function",
    "Karar yolu": "Decision paths",
    "Okuma zorluğu": "Reading difficulty",
    "Satır": "Lines",
    "Fonksiyon sayısı": "Functions",
    "İyileşen": "Improved",
    "Kötüleşen": "Worse",
    "En yüksek karar yolu": "Highest decision paths",
    "Fonksiyon": "Function",
    "Bölündüğü parçalar": "Split into",
    "En çok iyileşen fonksiyonlar": "Most improved functions",
    "Kötüleşen fonksiyonlar": "Functions that got worse",
    "Karar yoluna göre fonksiyon sayısı": "Functions by decision paths",
    // uml.js: İlay's conformance score (#294) has a part of its own
    "Parametreler": "Parameters",
    // uml.js: a job of the service's fake runner (uml_jobs.py)
    "Deneme modu.": "Trial mode.",
    "Servis gerçek motorla çalışmıyor: kod Claude'un değil, diyagramın iskeleti; metotlar boş.": "The service is not running the real engine: the code is a skeleton of the diagram, not Claude's; the methods are empty.",
    // project.js: a module's code under its facts (#290)
    "Modülün bilgileri ve kodu": "The module's facts and code",

    // project.js
    "Dosya geçerli bir zip değil.": "The file is not a valid zip.",
    "Zip'te refactor edilecek modül yok (yalnızca .py dosyaları açılır; test dosyaları ve __init__.py modül değildir).":
      "The zip has no module to refactor (only .py files are read; test files and __init__.py are not modules).",
    "Zip çok büyük: en fazla 2.000 Python dosyası ve açılmış hâlde 50 MB.": "The zip is too large: at most 2,000 Python files and 50 MB unpacked.",
    "Sözdizimi hatası": "Syntax error",
    "Adı import edilemez": "Name cannot be imported",
    "Standart kütüphane dışı import": "Import outside the standard library",
    "UTF-8 metin değil": "Not UTF-8 text",
    "Boş dosya": "Empty file",
    "Python dosyası değil": "Not a Python file",
    "Çok uzun": "Too long",
    "Bilişsel": "Cognitive",
    "Tekrar": "Duplication",
    "Koku": "Smells",
    "Yalnızca .zip dosyası yüklenebilir.": "Only a .zip file can be uploaded.",
    "Önerilen modül yok.": "No suggested modules.",
    "Modül ekleyip çıkarabilirsiniz.": "You can add and remove modules.",
    "Seçilemez": "Cannot be selected",
    "önerilen": "suggested",
    "Puan": "Score",
    "Import ettikleri": "Imports",
    "Seç": "Select",
    "Projedeki modüllerden import ettikleri": "The project's modules it imports",
    "bilinmiyor": "unknown",
    "seçilebilir": "selectable",
    "seçilemez": "not selectable",
    "Seçilebilir": "Selectable",
    "Yol": "Path",
    "bilinmiyor (kod okunamadı)": "unknown (the code could not be read)",
    "projeden import yok": "no imports from the project",
    "Onu import edenler": "Imported by",
    "yok": "none",
    "Metrikler": "Metrics",
    "Modülün bilgileri": "Module details",
    "Projenin kodu servisten gelmiyor; burada modülün bilgileri var. Sonuç ekranında yalnızca değişikliklerin farkı görünür.":
      "The service does not send the project's code; this shows the module's details. The result screen shows only the diff of the changes.",
    "Modül seçilmedi.": "No module selected.",
    "En az bir modül seçin.": "Select at least one module.",
    "Seçilen": "Selected",
    "aynı anda": "at the same time",
    "Bu modüller birbirini import ediyor; en az import edilen önce alınır.": "These modules import each other; the least imported one goes first.",
    "import döngüsü": "import cycle",
    "Test üretilemedi · sırada": "Tests could not be generated · queued",
    "Davranış testlerle kontrol edilmedi; yalnızca imzalar karşılaştırıldı.": "The behaviour was not checked with tests; only the signatures were compared.",
    "test koşulmadı": "no tests ran",
    "Deneme": "Attempts",
    "Maliyet": "Cost",
    "Bir modül seçin; sonucu aşağıda açılır.": "Choose a module; its result opens below.",
    "üç yöntemin kartları": "cards of the three methods",
    "Bu yöntem bitmeden durdu.": "This method stopped before finishing.",
    "Aynı kod, aynı model, aynı testler. Bir modül seçin: üç yöntemin kartları açılır; en iyi değerler kartlarda işaretli.":
      "Same code, same model, same tests. Choose a module to open the cards of the three methods; the best values are marked on the cards.",
    "Yalnızca .py ya da .zip dosyası bırakılabilir.": "Only a .py or .zip file can be dropped.",
  };

  // the same Turkish word, another English one in a given place
  const CONTEXT = [
    ["table.smells", {"Kod": "ID", "Satır": "Line"}],
  ];

  const MONTHS = {Ocak: "January", Şubat: "February", Mart: "March", Nisan: "April", Mayıs: "May", Haziran: "June",
                  Temmuz: "July", Ağustos: "August", Eylül: "September", Ekim: "October", Kasım: "November", Aralık: "December"};
  const TOKEN_KIND = {"girdi": "input", "çıktı": "output", "önbellekten okunan": "cache read", "önbelleğe yazılan": "cache write"};

  // ---------------------------------------------------------------- numbers and patterns

  /** A number as the screens format it (tr-TR: "1.234,5", "%91", "$1.234,50") in English form; anything else as it is. */
  function num(text) {
    const match = /^([+\-−±]?)([$%]?)(\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?)$/.exec(text);
    if (!match) return text;
    const [, sign, unit, digits] = match;
    const value = digits.replace(/[.,]/g, (c) => (c === "." ? "," : "."));
    return unit === "%" ? `${sign}${value}%` : `${sign}${unit}${value}`;
  }

  /** "1 module", "3 modules"; `count` as shown (tr-TR digits). */
  const plural = (count, one, many) => `${num(count)} ${count === "1" ? one : many}`;
  const N = "(\\d[\\d.]*)"; // an integer as INTEGER (tr-TR) writes it
  const re = (source) => new RegExp(`^${source}$`);

  const PATTERNS = [
    // numbers alone, also signed, percent and dollars
    [/^[+\-−±]?[$%]?\d[\d.,]*$/, (m) => num(m[0])],
    // durations (app.js duration, clock)
    [/^(\d[\d.,]*) sn$/, (m) => `${num(m[1])} s`],
    [/^(\d+) dk (\d+) sn$/, (m) => `${m[1]} min ${m[2]} s`],
    [/^(\d+) sa (\d+) dk$/, (m) => `${m[1]} h ${m[2]} min`],
    [/^süre (.+)$/, (m) => `time ${T(m[1])}`],
    [/^değerlendirme (.+)$/, (m) => `evaluation ${T(m[1])}`],
    [/^ayrıca (.+) test üretimi bekledi$/, (m) => `plus ${T(m[1])} waiting for test generation`],
    [/^Testler için (.+) beklendi\.$/, (m) => `Waited ${T(m[1])} for the tests.`],
    // lines, modules, counts
    [re(`${N} / ${N} satır`), (m) => `${num(m[1])} / ${num(m[2])} lines`],
    [re(`${N} satır`), (m) => plural(m[1], "line", "lines")],
    [re(`${N} SLOC`), (m) => `${num(m[1])} SLOC`],
    [/^satır (\d+)$/, (m) => `line ${m[1]}`],
    [/^satır (\d+)[–-](\d+)$/, (m) => `lines ${m[1]}–${m[2]}`],
    [/^satır (\d+): ([\s\S]*)$/, (m) => `line ${m[1]}: ${m[2]}`],
    [/^orijinalde satır (\S+) silindi$/, (m) => `${T(`satır ${m[1]}`)} deleted in the original`],
    [re(`${N} modül`), (m) => plural(m[1], "module", "modules")],
    [re(`${N} / ${N} modül bitti`), (m) => `${num(m[1])} / ${num(m[2])} modules done`],
    [re(`${N} / ${N} modül hazır`), (m) => `${num(m[1])} / ${num(m[2])} modules ready`],
    [re(`${N} / ${N} modül kontrolden geçti`), (m) => `${num(m[1])} / ${num(m[2])} modules passed the checks`],
    [re(`${N} / ${N} geçti`), (m) => `${num(m[1])} / ${num(m[2])} passed`],
    [re(`${N} / ${N} bitti`), (m) => `${num(m[1])} / ${num(m[2])} done`],
    [re(`${N} değişiklik`), (m) => plural(m[1], "change", "changes")],
    [re(`${N} kabul`), (m) => `${num(m[1])} accepted`],
    [re(`${N} red`), (m) => `${num(m[1])} rejected`],
    [re(`${N} karar bekliyor`), (m) => `${num(m[1])} undecided`],
    [re(`${N} değişikliğin hepsi kabul edildi.`), (m) => `All ${plural(m[1], "change", "changes")} accepted.`],
    [re(`${N} değişikliğin hepsi reddedildi; dosya orijinal haliyle kalır.`),
      (m) => `All ${plural(m[1], "change", "changes")} rejected; the file stays as the original.`],
    [re(`${N} başarısız`), (m) => `${num(m[1])} failed`],
    [re(`${N} testsiz`), (m) => `${num(m[1])} without tests`],
    [re(`${N} geçti`), (m) => `${num(m[1])} passed`],
    [re(`${N} kaldı`), (m) => `${num(m[1])} failed`],
    [re(`${N} (girdi|çıktı|önbellekten okunan|önbelleğe yazılan)( token)?`),
      (m) => `${num(m[1])} ${TOKEN_KIND[m[2]]}${m[3] ? " tokens" : ""}`],
    [re(`${N} koku`), (m) => plural(m[1], "smell", "smells")],
    [re(`Pynguin ${N} \\+ Claude ${N} test üretildi`), (m) => `Pynguin ${num(m[1])} + Claude ${num(m[2])} tests generated`],
    [/^satır kapsamı (\S+?)–(\S+)$/, (m) => `line coverage ${num(m[1])}–${num(m[2])}`],
    [/^satır kapsamı (.+)$/, (m) => `line coverage ${T(m[1])}`],
    [re(`orijinal kodda geçmeyen ${N} test atıldı`), (m) => `${plural(m[1], "test", "tests")} that failed on the original code dropped`],
    [re(`${N} / ${N} modül`), (m) => `${num(m[1])} / ${num(m[2])} modules`],
    [re(`${N} / ${N} kabul edildi`), (m) => `${num(m[1])} / ${num(m[2])} accepted`],
    [re(`${N} test`), (m) => plural(m[1], "test", "tests")],
    [re(`${N} modülde imza değişti`), (m) => `signatures changed in ${plural(m[1], "module", "modules")}`],
    [re(`\\+${N} / −${N} satır`), (m) => `+${num(m[1])} / −${num(m[2])} lines`],
    [re(`${N} iş sürüyor`), (m) => `${plural(m[1], "job", "jobs")} running`],
    [/^liste (\d+) sn'de bir yenilenir$/, (m) => `the list refreshes every ${m[1]} s`],
    [/^Geçmiş, (\d+) iş sürüyor ya da bekliyor$/, (m) => `History, ${plural(m[1], "job", "jobs")} running or waiting`],
    [/^(\d+) kez geri gönderdi$/, (m) => `sent it back ${m[1] === "1" ? "once" : `${m[1]} times`}`],
    [/^tutulan tur (\d+)$/, (m) => `kept round ${m[1]}`],
    [/^deneme (\d+)$/, (m) => `attempt ${m[1]}`],
    [/^tur (\d+)$/, (m) => `round ${m[1]}`],
    [/^Deneme (\d+)( ?)\/( ?)(\d+)$/, (m) => `Attempt ${m[1]}${m[2]}/${m[3]}${m[4]}`],
    [/^Deneme (\d+)\/(\d+); önceki deneme geri alındı$/, (m) => `Attempt ${m[1]}/${m[2]}; the previous attempt was undone`],
    [/^Değişiklik (\d+)$/, (m) => `Change ${m[1]}`],
    [/^(\d+)\. adım$/, (m) => `step ${m[1]}`],
    [/^değişti \((\d+)\)$/, (m) => `changed (${m[1]})`],
    [/^atılan (\d+)$/, (m) => `dropped ${m[1]}`],
    [/^puan (\S+)$/, (m) => `score ${num(m[1])}`],
    [/^bilişsel (\S+)$/, (m) => `cognitive ${num(m[1])}`],
    [/^kapsam (.+)$/, (m) => `coverage ${T(m[1])}`],
    [/^Satır kapsamı (.+)$/, (m) => `Line coverage ${T(m[1])}`],
    [/^konteyner (\d+)\/(\d+)$/, (m) => `containers ${m[1]}/${m[2]}`],
    [/^şema sürümü (.+) \(arayüz 1 bekliyor\)$/, (m) => `schema version ${m[1]} (the UI expects 1)`],
    [/^en fazla (\d+)'ü aynı anda$/, (m) => `at most ${m[1]} at the same time`],
    [re(`bir modül en fazla ${N} satır`), (m) => `a module can have at most ${num(m[1])} lines`],
    [/^Önerilen ad: (.+)$/, (m) => `Suggested name: ${m[1]}`],
    [/^tahmini maliyet (.+)$/, (m) => `estimated cost ${T(m[1])}`],
    // functions.js
    [/^\(karar yolu (\d+)\)$/, (m) => `(decision paths ${m[1]})`],
    [/^Bu fonksiyonun bütün yollarını sınamak için en az (\S+) test gerekiyordu; şimdi (\S+)\.$/,
      (m) => `Trying every path of this function took at least ${num(m[1])} tests; now ${num(m[2])}.`],
    [re(`${N} yardımcı fonksiyona bölündü:`), (m) => `Split into ${plural(m[1], "helper function", "helper functions")}:`],
    [re(`${N} yeni fonksiyon var: uzun fonksiyonlar parçalara bölündü\\. Ortalama bu yüzden de düşer; asıl değişim en sorunlu fonksiyonlarda ve aşağıdaki dağılımda görünür\\.`),
      (m) => `${plural(m[1], "new function", "new functions")}: long functions were split into parts. That alone lowers the mean; the real change shows in the most problematic functions and in the distribution below.`],
    // uml.js (#299)
    [re(`Anlaşılmayan ${N} satır \\(önizlemede yok\\):`), (m) => `${plural(m[1], "line", "lines")} not understood (not in the preview):`],
    [/^satır (\d+):$/, (m) => `line ${m[1]}:`],
    [/^Kod üretiliyor… deneme (\d) \/ 3$/, (m) => `Generating the code… attempt ${m[1]} / 3`],
    [re(`Diyagramdaki ${N} öğenin ${N} tanesi kodda var\\.`), (m) => `${num(m[2])} of the diagram's ${plural(m[1], "item is", "items are")} in the code.`],
    [re(`Kodda eksik \\(${N}\\)`), (m) => `Missing in the code (${num(m[1])})`],
    [re(`Diyagramda olmayan \\(${N}\\)`), (m) => `Not in the diagram (${num(m[1])})`],
    [/^(sınıf|alan|metot|fonksiyon|bağımlılık) (kodda fazla|kodda eksik|farklı):$/,
      (m) => `${{"sınıf": "class", "alan": "field", "metot": "method", "fonksiyon": "function", "bağımlılık": "dependency"}[m[1]]} ${T(m[2])}:`],
    [/^(.+), (kodda fazla|kodda eksik|farklı)$/, (m) => `${m[1]}, ${T(m[2])}`],
    [/^(.+) \((kalıtım|kullanır|import eder), (kodda fazla|kodda eksik)\)$/,
      (m) => `${m[1]} (${({"kalıtım": "inheritance", "kullanır": "uses", "import eder": "imports"})[m[2]]}, ${T(m[3])})`],
    // metrics.js: the change, the sentences, the ruler
    [/^%(\d[\d.,]*) (azaldı|arttı)$/, (m) => `${m[2] === "azaldı" ? "down" : "up"} ${num(m[1])}%`],
    [/^(\d[\d.,]*) puan (azaldı|arttı)$/, (m) => `${m[2] === "azaldı" ? "down" : "up"} ${num(m[1])} points`],
    [/^(\d[\d.,]*) (azaldı|arttı)(?: \(%(\d+)\))?$/, (m) => `${m[2] === "azaldı" ? "down" : "up"} ${num(m[1])}${m[3] ? ` (${m[3]}%)` : ""}`],
    [/^fark (.+)$/, (m) => `change ${T(m[1])}`],
    [/^%(\d+)–(\d+)$/, (m) => `${m[1]}–${m[2]}%`],
    [/^>%(\d+)$/, (m) => `>${m[1]}%`],
    [/^Fonksiyon başına ortalama (\S+) karar yolu\.$/, (m) => `On average ${num(m[1])} decision paths per function.`],
    [/^Fonksiyon başına ortalama (\S+) karar yolu vardı; şimdi (\S+)\.$/,
      (m) => `On average ${num(m[1])} decision paths per function before; now ${num(m[2])}.`],
    [/^Fonksiyon başına ortalama (\S+) okuma zorluğu puanı\.$/, (m) => `On average ${num(m[1])} points of reading difficulty per function.`],
    [/^Fonksiyon başına okuma zorluğu ortalama (\S+) puandı; şimdi (\S+)\.$/,
      (m) => `Reading difficulty was ${num(m[1])} points per function on average; now ${num(m[2])}.`],
    [/^0–100 ölçeğinde (\S+)\.$/, (m) => `${num(m[1])} on a scale of 0–100.`],
    [/^0–100 ölçeğinde (\S+) idi; şimdi (\S+)\.$/, (m) => `${num(m[1])} on a scale of 0–100 before; now ${num(m[2])}.`],
    [/^Satırların %(\S+) kadarı başka yerde aynen tekrar ediyor\.$/, (m) => `${num(m[1])}% of the lines are repeated word for word elsewhere.`],
    [/^Tekrar eden satırların payı %(\S+) idi; şimdi %(\S+)\.$/, (m) => `The share of repeated lines was ${num(m[1])}%; now ${num(m[2])}%.`],
    [/^(\S+) kod kokusu bulundu\.$/, (m) => `${plural(m[1], "code smell", "code smells")} found.`],
    [/^(\S+) kod kokusu vardı; (\S+) tanesi giderildi, (\S+) kaldı\.$/,
      (m) => `There were ${plural(m[1], "code smell", "code smells")}; ${num(m[2])} removed, ${num(m[3])} left.`],
    [/^(\S+) kod kokusu vardı; (\S+) yeni koku çıktı, şimdi (\S+)\.$/,
      (m) => `There were ${plural(m[1], "code smell", "code smells")}; ${num(m[2])} new, now ${num(m[3])}.`],
    [/^(\S+) kod kokusu vardı; sayı değişmedi\.$/, (m) => `There were ${plural(m[1], "code smell", "code smells")}; the number did not change.`],
    // architecture.js (#297)
    [re(`sınıf ${N}`), (m) => `classes ${num(m[1])}`],
    [re(`${N} sınıf`), (m) => plural(m[1], "class", "classes")],
    [re(`fonksiyon ve metot ${N}`), (m) => `functions and methods ${num(m[1])}`],
    [re(`${N} fonksiyon ve metot`), (m) => `${num(m[1])} functions and methods`],
    [re(`modül bağımlılığı ${N}`), (m) => `module dependencies ${num(m[1])}`],
    [re(`${N} modül bağımlılığı`), (m) => plural(m[1], "module dependency", "module dependencies")],
    [re(`${N} fonksiyon`), (m) => plural(m[1], "function", "functions")],
    [re(`gösterilen ${N} / ${N} kutu`), (m) => `showing ${num(m[1])} / ${num(m[2])} boxes`],
    [re(`\\+${N} daha`), (m) => `+${num(m[1])} more`],
    [re(`Değişiklikler listesi \\(${N}\\)`), (m) => `List of changes (${num(m[1])})`],
    [/^(sınıf|alan|metot|fonksiyon|bağımlılık) (eklendi|silindi|değişti):$/,
      (m) => `${{"sınıf": "class", "alan": "field", "metot": "method", "fonksiyon": "function", "bağımlılık": "dependency"}[m[1]]} ${T(m[2])}:`],
    [/^(.+), (eklendi|silindi|değişti)$/, (m) => `${m[1]}, ${T(m[2])}`],
    [/^(.+) \((kalıtım|kullanır|import eder)(?:, (eklendi|silindi))?\)$/,
      (m) => `${m[1]} (${({"kalıtım": "inheritance", "kullanır": "uses", "import eder": "imports"})[m[2]]}${m[3] ? `, ${T(m[3])}` : ""})`],
    // charts.js (#298)
    [/^(.+), modül başına$/, (m) => `${T(m[1])} per module`],
    [/^(.+), yönteme göre$/, (m) => `${T(m[1])} by approach`],
    [/^fark (.+)$/, (m) => `change ${T(m[1])}`],
    [/^(.+): önce (\S+), sonra (\S+)(?:, (.+))?$/, (m) => `${T(m[1])}: before ${num(m[2])}, after ${num(m[3])}${m[4] ? `, ${T(m[4])}` : ""}`],
    [/^(Ortalama karmaşıklık|Bilişsel karmaşıklık|Bakım kolaylığı|Tekrarlanan kod|Kod kokusu) (\S+)$/, (m) => `${T(m[1])} ${num(m[2])}`],
    [/^([+\-−±]\d[\d.,]*) puan$/, (m) => `${num(m[1])} points`],
    [/^(\d[\d.,]*) (B|KB|MB)$/, (m) => `${num(m[1])} ${m[2]}`],
    [/^(\d[\d.,]*) (B|KB|MB) \/ 20 MB$/, (m) => `${num(m[1])} ${m[2]} / 20 MB`],
    // suggestions and selection (project.js)
    [/^Önerilen: sorun puanı en yüksek (\d+) modül\.$/,
      (m) => `Suggested: the ${m[1] === "1" ? "module" : `${m[1]} modules`} with the highest problem score.`],
    [/^Önerilen: şimdilik en uzun (\d+) modül; sorun puanı gelince en sorunlular önerilecek\.$/,
      (m) => `Suggested: for now the ${m[1] === "1" ? "longest module" : `${m[1]} longest modules`}; once problem scores arrive, the most problematic ones will be suggested.`],
    [/^(\d+) önerilen modül seçilemez; nedeni listede\.$/,
      (m) => `${plural(m[1], "suggested module", "suggested modules")} cannot be selected; the reason is in the list.`],
    [re(`(\\d+) önerilen modül ${N} satır sınırı yüzünden seçilmedi\\.`),
      (m) => `${plural(m[1], "suggested module was", "suggested modules were")} not selected because of the ${num(m[2])}-line limit.`],
    [re(`Seçilen modüller ${N} satır; sınır ${N}\\. Modül çıkarın\\.`),
      (m) => `The selected modules have ${num(m[1])} lines; the limit is ${num(m[2])}. Remove some modules.`],
    [re(`Seçilen modüller (.+); sınır ${N} satır\\.`),
      (m) => (m[1] === "çok uzun" ? "The selected modules are too long" : `The selected modules have ${T(m[1])}`) + `; the limit is ${num(m[2])} lines.`],
    [/^Bu modül projede yok ya da seçilemez(?:: (.*))?\.$/,
      (m) => `This module is not in the project or cannot be selected${m[1] ? `: ${m[1]}` : ""}.`],
    [/^Zip en fazla 20 MB olabilir; bu dosya (\d[\d.,]* (?:B|KB|MB))\.$/, (m) => `A zip can be at most 20 MB; this file is ${T(m[1])}.`],
    [/^Önceki zip seçili kaldı: (.+)\.$/, (m) => `The previous zip is still selected: ${m[1]}.`],
    [re(`Proje ${N} satır sınırını aşıyor\\.`), (m) => `The project is over the ${num(m[1])}-line limit.`],
    [/^(.+) seç$/, (m) => `Select ${m[1]}`],
    // errors and notices
    [/^Serviste beklenmeyen bir hata oluştu \((\d+)\)\.$/, (m) => `An unexpected error occurred in the service (${m[1]}).`],
    [/^Servis hatası \((\d+)\)\.$/, (m) => `Service error (${m[1]}).`],
    [/^Servis hatası \((\d+)\): ([\s\S]*)$/, (m) => `Service error (${m[1]}): ${m[2]}`],
    [/^Bazı metrikler kötüleşti(?:: (.+?))?\. Ret sebebi değil; değişiklik (testlerden ve imza kontrolünden|imza kontrolünden) geçti\.$/,
      (m) => `Some metrics got worse${m[1] ? `: ${T(m[1])}` : ""}. Not a reason to reject; the change passed ${
        m[2] === "imza kontrolünden" ? "the signature check" : "the tests and the signature check"}.`],
    [/^(.+): birleşik fark gösteriliyor, değişiklikler tek tek seçilemez\.$/,
      (m) => `${T(m[1])}: showing the unified diff; the changes cannot be chosen one by one.`],
    [/^Değişiklikler tek tek seçilemiyor: (.+)\.$/, (m) => `The changes cannot be chosen one by one: ${T(m[1])}.`],
    [/^Kota doldu; açılınca kaldığı yerden devam eder(?: \(tahmini saat (.+)\))?\.$/,
      (m) => `Quota used up; the job resumes where it left off when the quota opens${m[1] ? ` (about ${m[1]})` : ""}.`],
    [/^(?:(.+): )?Ön sonuç \((.+)\), doğrulanmadı$/, (m) => `${m[1] ? `${T(m[1])}: ` : ""}Preview (${T(m[2])}), not verified`],
    // a date of the history list: "16 Aralık 2026 09:05"
    [/^(\d{1,2}) (Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık) (\d{4}) (\d{1,2}:\d{2})$/,
      (m) => `${m[1]} ${MONTHS[m[2]]} ${m[3]}, ${m[4]}`],
  ];

  // ---------------------------------------------------------------- the translator

  const TURKISH_UPPER = (text) => text.slice(0, 1).toLocaleUpperCase("tr-TR") + text.slice(1);
  const lowerFirst = (text) => text.slice(0, 1).toLowerCase() + text.slice(1);

  function lookup(text, context) {
    if (context) {
      for (const [selector, map] of CONTEXT) {
        if (Object.prototype.hasOwnProperty.call(map, text) && context.closest(selector)) return map[text];
      }
    }
    return Object.prototype.hasOwnProperty.call(DICT, text) ? DICT[text] : null;
  }

  /** Splits at `separator`, translates the parts; null if no part changed. */
  function splitAt(text, separator, context, depth) {
    const parts = text.split(separator);
    if (parts.length < 2 || parts.some((part) => !part.trim())) return null;
    const done = parts.map((part) => translateCore(part, context, depth + 1));
    return done.some((part, i) => part !== parts[i]) ? done.join(separator) : null;
  }

  /** The English of one trimmed text; the text itself if no rule knows it. */
  function translateCore(text, context, depth = 0) {
    if (!text || depth > 8) return text;
    const found = lookup(text, context);
    if (found !== null) return found;
    for (const [pattern, replace] of PATTERNS) {
      const match = pattern.exec(text);
      if (match) return replace(match);
    }
    // a status written in lower case (app.js lower()): the dictionary has it with a capital
    const upper = TURKISH_UPPER(text);
    if (upper !== text) {
      const capital = lookup(upper, context);
      if (capital !== null) return lowerFirst(capital);
    }
    let match = /^· ([\s\S]+)$/.exec(text); // " · zip · 3 modül" after a file name
    if (match) {
      const rest = translateCore(match[1], context, depth + 1);
      return rest === match[1] ? text : `· ${rest}`;
    }
    match = /^\(([^()]+)\)$/.exec(text);
    if (match) {
      const inner = translateCore(match[1], context, depth + 1);
      return inner === match[1] ? text : `(${inner})`;
    }
    // sentences one by one, then the separators the screens join their parts with
    const sentences = text.split(/(?<=[.!?…])\s+(?=[A-ZÇĞİÖŞÜ0-9])/);
    if (sentences.length > 1) {
      const done = sentences.map((s) => translateCore(s, context, depth + 1));
      if (done.some((s, i) => s !== sentences[i])) return done.join(" ");
    }
    for (const separator of [" · ", ": ", " → "]) {
      const done = splitAt(text, separator, context, depth);
      if (done !== null) return done;
    }
    match = /^([\s\S]*\S) \(([^()]+)\)$/.exec(text); // "Dengeli (Sonnet)", "Claude düzenliyor (deneme 2)"
    if (match) {
      const head = translateCore(match[1], context, depth + 1), inner = translateCore(match[2], context, depth + 1);
      if (head !== match[1] || inner !== match[2]) return `${head} (${inner})`;
    }
    for (const separator of [", ", "; "]) {
      const done = splitAt(text, separator, context, depth);
      if (done !== null) return done;
    }
    match = /^([\s\S]+?)([.:])$/.exec(text); // "Başarısız:", "Test üretimi: sürüyor."
    if (match) {
      const head = translateCore(match[1], context, depth + 1);
      if (head !== match[1]) return head + match[2];
    }
    return text;
  }

  // for recursive use inside the patterns
  const T = (text) => translateCore(text);

  const cache = new Map();

  /** The English of a text as it is on the page: its outer white space is kept, inner runs of it count as one space. */
  function translate(text, context) {
    if (typeof text !== "string" || !/[^\s\d:–—\-+/→·.,()%$]/.test(text) && !/\d[.,]\d|%\d|\$\d/.test(text)) return text;
    const match = /^(\s*)([\s\S]*?)(\s*)$/.exec(text);
    const core = match[2].replace(/\s+/g, " ");
    const contextual = context && CONTEXT.some(([, map]) => Object.prototype.hasOwnProperty.call(map, core));
    let done;
    if (!contextual && cache.has(core)) {
      done = cache.get(core);
    } else {
      done = translateCore(core, contextual ? context : null);
      if (!contextual) {
        if (cache.size > 5000) cache.clear();
        cache.set(core, done);
      }
    }
    return done === core ? text : match[1] + done + match[3];
  }

  // ---------------------------------------------------------------- the language

  function readStored() {
    try {
      return localStorage.getItem(STORAGE_KEY);
    } catch {
      return null;
    }
  }

  function initialLang() {
    let fromUrl = null;
    try {
      fromUrl = new URLSearchParams(location.search).get("lang");
    } catch { /* no location (tests) */ }
    if (LANGS.includes(fromUrl)) return fromUrl;
    const stored = readStored();
    return LANGS.includes(stored) ? stored : "tr";
  }

  let lang = typeof location === "undefined" ? "tr" : initialLang();

  const i18n = {
    get lang() { return lang; },
    /** The English of a Turkish text while the page is in English; else the text. */
    t: (text) => (lang === "en" ? translate(text) : text),
    /** The English of a Turkish text, whatever the language (checks). */
    translate: (text) => translate(text),
    setLang: (next) => setLang(next),
  };
  if (typeof window !== "undefined") window.i18n = i18n;
  if (typeof document === "undefined" || typeof MutationObserver === "undefined") return; // no page (tests)

  // ---------------------------------------------------------------- the page

  // never translated: code, diffs, Monaco, names of files, modules and functions. ALLOW inside them is translated
  // (the accept and reject buttons that hunks.js puts into the plain diff and into Monaco).
  const SKIP = "script, style, textarea, pre, code:not(.detail), .code-lines, .ud-row, [class*='monaco-'], .hotspot-name, " +
               ".module-name, .module-path, .history-file, #zip-name, [data-no-i18n]";
  const SKIP_ATTRIBUTES = "[class*='monaco-'], [data-no-i18n]";
  const ALLOW = ".ud-buttons, .hunk-zone";
  const ATTRIBUTES = ["placeholder", "title", "aria-label", "data-label", "value"];
  const BUTTON_TYPES = ["button", "submit", "reset"];

  const texts = new WeakMap(); // text node -> {tr, en}
  const attributes = new WeakMap(); // element -> {name: {tr, en}}

  /** Whether `element` is outside SKIP, or inside an ALLOW that is nearer than the SKIP around it. */
  function open(element, skip = SKIP) {
    if (!element) return false;
    const skipped = element.closest(skip);
    if (!skipped) return true;
    const allowed = element.closest(ALLOW);
    return Boolean(allowed) && allowed !== skipped && skipped.contains(allowed);
  }

  function englishOf(node, value) {
    const parent = node.parentElement;
    // a text the screens also have in English (the smells' names): data-en on its only parent
    if (parent && parent.dataset.en && parent.childNodes.length === 1) return parent.dataset.en;
    return translate(value, parent);
  }

  function doText(node) {
    const value = node.data;
    let known = texts.get(node);
    if (lang === "en") {
      if (known && value === known.en) return;
      if (!known || value !== known.tr) { // a text the screens wrote
        if (!open(node.parentElement)) return;
        const en = englishOf(node, value);
        if (en === value) {
          texts.delete(node);
          return;
        }
        known = {tr: value, en};
        texts.set(node, known);
      }
      node.data = known.en;
    } else if (known && value === known.en) {
      node.data = known.tr;
    }
  }

  function doAttribute(element, name) {
    if (name === "value" && !(element.tagName === "INPUT" && BUTTON_TYPES.includes(element.type))) return;
    const value = element.getAttribute(name);
    let all = attributes.get(element);
    let known = all && all[name];
    if (lang === "en") {
      if (value === null || (known && value === known.en)) return;
      if (!known || value !== known.tr) {
        if (!open(element, SKIP_ATTRIBUTES)) return;
        const en = translate(value);
        if (en === value) {
          if (known) delete all[name];
          return;
        }
        if (!all) attributes.set(element, all = {});
        known = all[name] = {tr: value, en};
      }
      element.setAttribute(name, known.en);
    } else if (known && value === known.en) {
      element.setAttribute(name, known.tr);
    }
  }

  function doElementAttributes(element) {
    for (const name of ATTRIBUTES) if (element.hasAttribute(name)) doAttribute(element, name);
  }

  /** Translates (English) or restores (Turkish) a node and everything in it. */
  function walk(root) {
    if (root.nodeType === Node.TEXT_NODE) {
      doText(root);
      return;
    }
    if (root.nodeType !== Node.ELEMENT_NODE) return;
    // inside a skipped part (Monaco renders its lines all the time): only an ALLOW in it is looked at
    if (!open(root) && !root.matches(ALLOW) && !root.querySelector(ALLOW)) {
      doElementAttributes(root); // a textarea's placeholder; doAttribute checks SKIP_ATTRIBUTES
      return;
    }
    walkElement(root);
  }

  function walkElement(element) {
    doElementAttributes(element);
    for (let child = element.firstChild; child; child = child.nextSibling) {
      if (child.nodeType === Node.TEXT_NODE) {
        doText(child); // doText checks SKIP itself
      } else if (child.nodeType === Node.ELEMENT_NODE) {
        if (child.matches(SKIP) && !child.querySelector(ALLOW)) doElementAttributes(child); // not its code
        else walkElement(child);
      }
    }
  }

  const observer = new MutationObserver((records) => {
    for (const record of records) {
      if (record.type === "childList") {
        for (const node of record.addedNodes) walk(node);
      } else if (record.type === "characterData") {
        doText(record.target);
      } else if (record.type === "attributes" && record.target.nodeType === Node.ELEMENT_NODE) {
        doAttribute(record.target, record.attributeName);
      }
    }
    observer.takeRecords(); // the records of this callback's own writes
  });
  let observing = false;

  function observe() {
    if (observing) return;
    observing = true;
    observer.observe(document.body, {childList: true, subtree: true, characterData: true, attributes: true,
                                     attributeFilter: ATTRIBUTES});
  }

  const toggle = () => document.getElementById("lang-toggle");

  function paintToggle() {
    const button = toggle();
    if (!button) return;
    // the button names the other language, in that language
    button.textContent = lang === "en" ? "TR" : "EN";
    button.setAttribute("lang", lang === "en" ? "tr" : "en");
    button.title = lang === "en" ? "Türkçe" : "English";
    button.setAttribute("aria-label", lang === "en" ? "Türkçeye geç" : "Switch to English");
  }

  function apply() {
    document.documentElement.lang = lang;
    paintToggle();
    if (lang === "en") observe(); // in Turkish from the start nothing is watched; after English, restores
    walk(document.body);
    observer.takeRecords();
  }

  function setLang(next) {
    if (!LANGS.includes(next) || next === lang) return;
    lang = next;
    try {
      localStorage.setItem(STORAGE_KEY, lang);
    } catch { /* blocked: this page only */ }
    try { // an address with ?lang= keeps saying the language on a reload
      const url = new URL(location.href);
      if (url.searchParams.has("lang")) {
        url.searchParams.set("lang", lang);
        history.replaceState(history.state, "", url);
      }
    } catch { /* the address stays */ }
    apply();
  }

  let started = false;

  function start() {
    if (started) return;
    started = true;
    const button = toggle();
    if (button) button.addEventListener("click", () => setLang(lang === "en" ? "tr" : "en"));
    apply();
  }

  // deferred, so the page is parsed; this runs before the other scripts' DOMContentLoaded handlers
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
