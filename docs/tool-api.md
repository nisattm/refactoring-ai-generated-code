# Refactor aracı – servis uçları ve sonuç şeması (taslak)

Taslak · Hafta 8, Aşama 0 · Işıl (İlay ile birlikte gözden geçirilecek)

Bu belge arayüz (Nisa), arka uç servisi (Işıl), motorun genel giriş noktası (Fatima), test üretimi (Şevval) ve analizör (İlay) arasındaki sözleşmedir. Arayüz bu şemaya göre sahte veriyle başlar; diğer parçalar çıktılarını bu alanlara yazar. Alan adları İngilizce, metrik adları analizörün `summary.json` → `primary` alanlarıyla aynıdır.

Sürüm: `schema_version: 1`. İlay'ın 13 Aralık incelemesiyle güncellendi (smell kaydı, `hotspots`, `lines`, `problem_score`). Alan eklemek sürümü değiştirmez; alan silmek ya da anlamını değiştirmek sürümü artırır.

## 1. Akış

```
POST /api/submissions        kod gelir → değerlendirme hemen döner (saniyeler)
POST /api/jobs               hızlı refactor ya da karşılaştırma işi kuyruğa girer
GET  /api/jobs/{id}/events   ilerleme canlı gelir (SSE)
GET  /api/jobs/{id}          iş bitince sonuç (ya da her an anlık durum)
GET  /api/jobs               "Geçmiş" listesi
```

## 2. Servis uçları

Tüm uçlar `http://localhost:<port>/api` altında; yalnızca yerel bilgisayarda açılır. Gövdeler JSON (dosya/zip yüklemesi hariç).

| Uç | Ne yapar | Cevap |
|---|---|---|
| `POST /api/submissions` | Kodu alır, değerlendirir | `201` + `Submission` |
| `GET /api/submissions/{submission_id}` | Kayıtlı değerlendirmeyi tekrar verir; gönderilen kodla birlikte (3.1) | `200` + `Submission` |
| `POST /api/jobs` | Refactor işini başlatır | `202` + `Job` (önbellekte varsa `200` + bitmiş `Job`) |
| `GET /api/jobs` | Geçmiş: son işler, yeniden eskiye | `200` + `JobSummary[]` |
| `GET /api/jobs/{job_id}` | İşin anlık durumu; bittiyse sonucu | `200` + `Job` |
| `GET /api/jobs/{job_id}/events` | İlerleme olayları (server-sent events) | `text/event-stream` |
| `POST /api/jobs/{job_id}/cancel` | Çalışan ya da bekleyen işi durdurur | `200` + `Job` |
| `GET /api/health` | Docker, token dosyası, kota durumu | `200` + `Health` |
| `POST /api/uml-jobs` | UML'den kod üretir (2.3) | `202` + `UmlJob` |
| `GET /api/uml-jobs/{job_id}` | Üretimin durumu ve sonucu | `200` + `UmlJob` |
| `GET /api/uml-jobs/{job_id}/events` | Üretimin ilerleme olayları (server-sent events) | `text/event-stream` |
| `POST /api/uml-jobs/{job_id}/cancel` | Bekleyen ya da çalışan üretimi durdurur | `200` + `UmlJob` |

### 2.1 `POST /api/submissions`

Üç giriş biçimi:

- Yapıştırma: `Content-Type: application/json`, gövde `{"code": "...", "filename": "main.py"}` (`filename` isteğe bağlı, yoksa `main.py`).
- `.py` dosyası: `multipart/form-data`, alan adı `file`.
- Zip: `multipart/form-data`, alan adı `file`, uzantı `.zip`.

Dosya yüklemek için serviste `python-multipart` kurulu olmalı; yoksa yapıştırma çalışır, yükleme `503 multipart_unavailable` döner. Yüklenen dosya en fazla 20 MB.

**Zip** (`kind: "project"`): yalnızca `.py` dosyaları açılır; klasör dışına çıkan yollar, bağlantılar, gizli klasörler, `__pycache__` ve sanal ortamlar atlanır; en fazla 2.000 `.py` dosyası ve açılmış hâlde 50 MB. Her şeyi saran tek bir klasör (ör. `clinic_project/`) paket değilse (içinde `__init__.py` yoksa) atılır. Modüller motorun kuralıyla bulunur (`tool/refactor/codemap.py`): her `.py` dosyası bir modül, adı kökten noktalı yol (`clinic/billing.py` → `clinic.billing`); test dosyaları ve `__init__.py` modül değildir. Sorunu olan modül listede kalır ama `supported: false` olur ve seçilemez; proje, en az bir modülü seçilebiliyorsa ve toplam satır 10.000'i geçmiyorsa desteklenir. Tek `.py` dosyası (yüklenen ya da yapıştırılan) `kind: "file"`'dır.

Değerlendirme bu istekte, senkron olarak yapılır (tek dosyada saniyeler, zip'te en fazla 30 sn). Kod desteklenmiyorsa yine `201` döner, ama `supported: false` ve nedenleri `problems` içinde olur; böylece arayüz sorunu değerlendirme ekranında gösterir.

### 2.2 `POST /api/jobs`

```json
{
  "submission_id": "sub_7f3a…",
  "mode": "quick",
  "approach": "single",
  "model": "sonnet",
  "modules": ["inventory"]
}
```

| Alan | Değerler | Not |
|---|---|---|
| `mode` | `quick`, `compare` | `compare` üç yaklaşımı birden koşar; `approach` yok sayılır. İlk yaklaşım testleri üretir; kalan ikisi aynı testlerle yan yana çalışır (en fazla `TOOL_PARALLEL_APPROACHES`, varsayılan 2). |
| `approach` | `single`, `iterative`, `multiagent` | `quick` için zorunlu; varsayılan `single`. Motorun henüz çalıştıramadığı yaklaşım hızlı modda `400 approach_not_available` ile reddedilir; karşılaştırmada ise iş başlar ve o yaklaşım `failed` (`not_available`) olarak döner, iş önbelleğe girmez. |
| `model` | `sonnet`, `haiku`, `opus` | Varsayılan `sonnet` (Sonnet 5.5); `haiku` arayüzde "hızlı" |
| `modules` | modül adları | Tek dosyada tek modül; zip'te boşsa `suggested_modules` kullanılır |

Aynı kod + yaklaşım + model + motor sürümü daha önce koşulduysa iş kuyruğa girmez, önbellekteki sonuç `cached: true` ile döner.

### 2.3 `POST /api/uml-jobs` (UML'den kod; #291, #295, #294, #299)

Servis: `tool/server/uml_jobs.py`. `TOOL_ENGINE=real` ise Fatima'nın motoru (`tool/umlgen/generate.py`) alt süreç olarak çalışır (refactor motoru gibi: `--out <iş klasörü>/out`, iptal `out/cancel` dosyasıyla); değilse sahte motor diyagramın iskeletini yazar (Claude yok, Docker yok; `engine: "fake"`, ekran "Deneme modu" der). Aynı anda bir üretim; işler `<TOOL_DATA>/uml/<job_id>/` altında. Eski bir servis `404` verirse arayüz örnek sonucu (`tool/ui/samples/uml-library.json`) önerir.

İstek:

```json
{"uml": "classDiagram\n  class Book {…}", "format": "mermaid", "model": "sonnet"}
```

| Alan | Değerler | Not |
|---|---|---|
| `uml` | metin | Mermaid `classDiagram` ya da PlantUML (`@startuml … @enduml`); yalnızca sınıf diyagramı |
| `format` | `mermaid`, `plantuml` | Arayüz ilk satırdan bulur; servis yeniden bakabilir |
| `model` | `sonnet`, `haiku`, `opus` | `POST /api/jobs` ile aynı |
| `filename` | `library.py` (isteğe bağlı) | Üretilecek modülün adı; yoksa ilk sınıfın adından (`Book` → `book.py`). Import edilemeyen ad `400 bad_filename` |

Hatalar: sınıf yoksa `400 no_classes` (`details.problems`: anlaşılmayan satırlar), 50.000 karakterden uzunsa `413 too_large`.

Cevap `202` + `UmlJob`; durum `GET /api/uml-jobs/{job_id}` ile alınır (arayüz 2 sn'de bir sorar, hash `#uml=<job_id>`).

```json
{
  "job_id": "uml_3c1d…",
  "status": "done",
  "attempt": 2,
  "uml": "classDiagram …",
  "format": "mermaid",
  "model": "sonnet",
  "generated": {"filename": "library.py", "code": "…"},
  "architecture": {"schema_version": 1, "modules": […], "classes": […], "functions": […]},
  "conformance": {
    "score": 98, "found": 44, "expected": 45,
    "parts": [{"name": "Sınıflar", "found": 5, "expected": 5}, {"name": "Metotlar", "found": 10, "expected": 11}, "…"],
    "missing": ["Library.overdue_loans()"],
    "extra": [["metot", "Library._find_book()"]]
  },
  "error": null
}
```

- `status`: `queued`, `running`, `waiting_quota` (kota doldu; `resets_at` açılış saati, sonra kendiliğinden kuyruğa döner), `done`, `failed`, `cancelled`; `attempt` 1–3 (kod diyagrama uymazsa ya da import edilemezse eksikler söylenerek yeniden denenir; çalışırken motorun `step` olaylarından güncellenir).
- Ayrıca: `created_at`, `started_at`, `finished_at`, `engine` (`real`, `fake`), `filename`, `diagram` (diyagramın 3.4.1 biçimi), `diagram_problems`, `attempts` (motorun deneme deneme kontrolü), `cost`, `seconds`.
- Olaylar (`/events`, 4. bölümün biçimi): `status`, `step` (`module: "uml"`, `step`: `generate`, `check`, `retry`; `attempt`), `error`, `job_done`.
- `architecture`: üretilen kodun mimarisi, 3.4.1'deki biçim; arayüz diyagramla yan yana çizer.
- `conformance`: İlay'ın uyum skoru (#294, `tool/analyzer/uml.py`): `conformance(parse(uml)["architecture"], structure.extract({dosya: kod}))`; yalnızca standart kütüphane. Servis üretilen kodu kendisi ölçer; motorun kendi sayımı yalnızca `attempts[]` içinde kalır. `score` = diyagramdaki öğelerden kodda bulunanların yüzdesi; her sınıf, alan, metot, parametre listesi, kalıtım ve ilişki bir öğedir; eksik varken 100 olmaz. `extra` listelenir ama skoru düşürmez (kodun yardımcı metotlara ihtiyacı vardır). Adlar büyük/küçük harfe ve alt çizgiye bakmadan karşılaştırılır (`dueDate` = `due_date`, `balance` = `_balance`); türler karşılaştırılmaz. `parse` anlaşılmayan satırları `problems: [{line, text}]` ile verir. Yoksa arayüz kendisi sayar (sınıf, alan, metot, kalıtım, ilişki; adlara göre) ve bunun "ekranın sayımı" olduğunu yazar. `parts[].name` ekranda olduğu gibi gösterilir.
- `failed` ise `error: {code, message}` (5. bölüm).
- "Değerlendir ve refactor et" kodu her zamanki `POST /api/submissions`'a gönderir; ayrı bir uç gerekmez.

## 3. Nesneler

### 3.1 `Submission` (değerlendirme)

Doldurulan yer: analizör (İlay). Servis yalnızca saklar ve döner.

`GET /api/submissions/{id}` gönderilen kodu da verir (`POST` cevabında yoktur): tek dosyada `original_code` (metin), zip'te `original_modules` (modül adı → kod, #290). Sonuç ekranı değişiklikleri bunlarla tek tek kabul ya da ret ettirir; değerlendirme ekranı zip'te modülün kodunu bilgilerinin altında gösterir.

```json
{
  "schema_version": 1,
  "submission_id": "sub_7f3a…",
  "created_at": "2026-12-14T10:05:00+03:00",
  "source": "paste",
  "code_hash": "sha256:…",
  "lines": 512,
  "sloc": 431,
  "supported": true,
  "problems": [],
  "modules": [
    {
      "name": "inventory",
      "path": "inventory.py",
      "lines": 512,
      "sloc": 431,
      "imports": [],
      "metrics": {"mean_cc": 6.4, "mean_cognitive": 8.1, "mi_weighted": 38.2, "duplication_pct": 4.5, "smell_count": 23},
      "smells": [{"id": "S01", "name": "Long function", "rule": "59 lines", "path": "inventory.py", "unit": "Inventory.restock", "line": 88}],
      "problem_score": 53.5,
      "problem_score_parts": {"functions": 45.5, "duplication": 2.0, "module_smells": 6}
    }
  ],
  "metrics": {"mean_cc": 6.4, "mean_cognitive": 8.1, "mi_weighted": 38.2, "duplication_pct": 4.5, "smell_count": 23},
  "hotspots": [
    {"module": "inventory", "path": "inventory.py", "unit": "Inventory.restock", "line": 88, "end_line": 146,
     "cc": 14, "cognitive": 21, "smells": ["S01", "S03"],
     "problem_score": 30.5, "problem_score_parts": {"cc": 14, "cognitive": 10.5, "smells": 6, "duplication": 0}},
    {"module": "inventory", "path": "inventory.py", "unit": "Inventory.report", "line": 160, "end_line": 205,
     "cc": 9, "cognitive": 12, "smells": ["S01"],
     "problem_score": 20.0, "problem_score_parts": {"cc": 9, "cognitive": 6.0, "smells": 3, "duplication": 2.0}},
    {"module": "inventory", "path": "inventory.py", "unit": "parse_row", "line": 30, "end_line": 52,
     "cc": 6, "cognitive": 5, "smells": [],
     "problem_score": 10.0, "problem_score_parts": {"cc": 6, "cognitive": 2.5, "smells": 0, "duplication": 1.5}}
  ],
  "suggested_modules": ["inventory"],
  "problem_score_version": 1,
  "evaluation_s": 2.3
}
```

- `lines`: toplam fiziksel satır (satır sınırları buna göre). `sloc`: boş ve yorum satırları hariç; analizör ağırlıkları bununla hesaplar.
- `smells`: analizörün smell kaydı. `id` (S01…), `name` (İngilizce okunur ad; API, model ve belgeler için), `name_tr` (ekranın gösterdiği Türkçe ad; ikisi de `tool/analyzer/names.py` tablosundan), `rule` (kuralın bu örnekteki değeri, ör. `59 lines`), `path`, `unit` (sınıf adıyla birlikte fonksiyon, ör. `Inventory.restock`; dosya düzeyindeki smell'lerde dosya ya da modül adı, ör. S07 kullanılmayan import, S18 import döngüsü), `line`.
- **Araçtaki smell kümesi deneylerdekinden farklı:** LMS'e özgü S22 (izin verilen kütüphane listesi) sayılmaz, onun yerine `unsupported_import` problemi kullanılır; S03'ün FastAPI route handler'larına özel işaretlemesi yoktur. S10 (derin iç içe yapı) hız için Pylint yerine AST'den sayılır, ama Pylint'in R1702 kuralıyla aynı biçimde (`with` blok sayılmaz, `except` içi yeni grup başlatır); 2.827 rastgele fonksiyonda Pylint'le aynı sonucu verdi. Bu yüzden araçtaki `smell_count` deney sonuçlarıyla doğrudan karşılaştırılmaz.
- `problems`: `{"code": "...", "message": "...", "path": "..."}` listesi; zip'te bir modülün sorunuysa `module` de vardır. Kodlar: `not_python`, `syntax_error`, `unsupported_import`, `too_many_lines`, `empty`, `not_text` (UTF-8 olmayan dosya; yüklemede de zip'te de `201` ile döner), `bad_module_name` (tek dosyada modül adı dosya adından gelir; `car_rental 1.py`, `my-module.py`, `1st.py`, `class.py` gibi import edilemeyen bir ad test üretiminden ve motordan önce reddedilir, `suggestion` import edilebilir bir ad önerir: `car_rental_1.py`; #289); zip'te ayrıca `bad_zip` (okunamayan, bozuk ya da şifreli zip), `too_large`, `duplicate_name` (yalnızca büyük/küçük harfle ayrılan iki dosya: Windows'ta aynı dosya), `bad_module_name` (import edilemeyen ad: `my-pkg/a.py`, `1st.py`). Zip'te projenin kendi paket ve modül adlarından (her derinlikte; `src` düzeni ve yan yana betikler dahil) yapılan importlar `unsupported_import` sayılmaz. Zip'te de her modül en fazla 1.000 satır olabilir (motorun sınırı, `tool/refactor/engine.py`); daha uzun modül `too_many_lines` ile `supported: false` olur ve seçilemez. Ayrıca seçilen modüllerin toplamı en fazla 3.000 satırdır.
- `modules[]` zip'te ayrıca `supported` ve `problems` taşır.
- `hotspots`: en sorunlu 5 fonksiyon, `problem_score`'a göre azalan. `line` ve `end_line` ile arayüz fonksiyonu kodda işaretler; `problem_score_parts` "neden bu fonksiyon?" sorusunu cevaplar.
- `problem_score_version`: formül değişince artar; önbellek anahtarına girer.
- `problem_score_parts` iki biçimde gelir: fonksiyonda `cc`, `cognitive`, `smells`, `duplication`; modülde `functions` (fonksiyon puanlarının 5'i aşan kısımlarının toplamı), `duplication`, `module_smells` (bkz. bölüm 7).
- `suggested_modules`: zip'te `problem_score`'u 0'dan büyük en sorunlu 3 seçilebilir modül, toplamları seçim sınırını (3.000 satır) aşmayacak şekilde (sığmayan modül atlanır, sıradaki denenir); hiçbiri 0'dan büyük değilse ya da değerlendirme çalışmadıysa en uzun modüller. Tek dosyada o modül.
- Değerlendirme alanları (`metrics`, `sloc`, modül başına `metrics`, `smells`, `smell_counts`, `problem_score`, `problem_score_parts`, `hotspots`, `architecture`) `tool/analyzer` tarafından doldurulur (`TOOL_ANALYZER`: `auto` varsayılan, `docker`, `local`, `none`). Değerlendirme çalışmazsa başvuru yine `201` döner, alanlar boş kalır ve `evaluation_error` nedeni söyler. Modül adları ve satırları servisin (motorun `codemap` kuralları) listesinden gelir; `__init__.py` ölçülür ama modül değildir.
- `imports`: modülün import ettiği, aynı projedeki modüller (paralel çalıştırma kararı için).
- `original_code`: yalnızca tek dosyada ve yalnızca `GET /api/submissions/{submission_id}` yanıtında; dosyanın gönderildiği hali. Sonuç ekranı değişiklikleri tek tek seçmek için bunu kullanır, böylece başka bir sekmede ya da sayfa yenilendikten sonra da seçim yapılabilir.

### 3.2 `Job`

```json
{
  "schema_version": 1,
  "job_id": "job_c41e…",
  "submission_id": "sub_7f3a…",
  "mode": "quick",
  "model": "sonnet",
  "modules": ["inventory"],
  "status": "running",
  "cached": false,
  "created_at": "2026-12-14T10:06:10+03:00",
  "started_at": "2026-12-14T10:06:11+03:00",
  "finished_at": null,
  "engine_version": "…",
  "tests": null,
  "runs": [ { "...": "RunResult, 3.4" } ],
  "error": null
}
```

`status` değerleri:

| Durum | Anlamı |
|---|---|
| `queued` | Kuyrukta, konteyner bekliyor |
| `running` | Çalışıyor |
| `waiting_quota` | Kota doldu; `resets_at`'ten 1 dk sonra (yoksa 15 dk sonra) kendiliğinden kuyruğa döner ve baştan çalışır |
| `done` | Bitti (sonuç `runs` içinde; bazı modüller değişmeden kalmış olabilir) |
| `failed` | Sistem hatası (Docker, token, beklenmeyen hata) ya da süre aşımı; `error` dolu. Bir yaklaşımın motoru `TOOL_ENGINE_TIMEOUT_S`'den (varsayılan 60 dk) uzun sürerse iptal dosyası alır, 1 dk sonra hâlâ çalışıyorsa durdurulur ve iş `timeout` hatasıyla biter. |
| `cancelled` | Kullanıcı durdurdu |

`quick` işinde `runs` tek eleman, `compare` işinde üç eleman (`single`, `iterative`, `multiagent`).

### 3.3 `tests` (üretilen testler)

Doldurulan yer: test üretimi (Şevval), modül başına `summary.json`'dan. Testler bir kez üretilir ve aynı işteki bütün yaklaşımlar tarafından kullanılır. Üretilen testler kod ve motor sürümü başına saklanır (`TOOL_DATA/tests/`); aynı kodla gelen sonraki iş (başka bir yaklaşım ya da model) bu testleri yeniden kullanır, test üretimi atlanır (15 Aralık).

Gerçek motorda test üretimi kod değerlendirilirken başlar (önerilen modüller için; `TOOL_PREGENERATE_TESTS=0` kapatır): kullanıcı değerlendirme ekranını okurken testler hazırlanır. Bu sırada başlatılan iş refactor'a hemen başlar, stopper testleri bekler (motorun `--tests-wait` seçeneği). Kod hiç refactor edilmese de test üretiminin Claude çağrıları harcanmış olur (`gradebook.py` için yaklaşık 0,55 USD). Erken üretim yarıda biterse iş testsiz devam eder (modülün `status` alanı `failed`).

Test üretiminin servis ayarları: `TOOL_PYNGUIN_SECONDS` (Pynguin'in modül başına arama süresi, varsayılan 30), `TOOL_TESTGEN_BATCH` (bir Claude test çağrısındaki fonksiyon sayısı, varsayılan 3), `TOOL_TESTGEN_CLAUDE_MAX` (bir işin aynı anda en fazla Claude test çağrısı, varsayılan 6). Bu ayarlar önbellek anahtarına girmez.

```json
{
  "inventory": {
    "status": "done",
    "plan": "pynguin+claude",
    "kept": {"pynguin": 24, "claude": 9},
    "dropped": 6,
    "line_coverage": 91.0,
    "coverage_warning": false,
    "seconds": 98.4
  }
}
```

- `status`: `pending`, `running`, `done`, `failed`.
- `plan`: `pynguin+claude` ya da `claude-only` (B planı; arayüz bunu gösterir).
- `coverage_warning`: kapsam düşükse `true` → arayüzde "davranış kısmen kontrol edildi". Eşik: öneri %60.

### 3.4 `RunResult` (bir yaklaşımın sonucu)

Doldurulan yer: motorun genel giriş noktası (Fatima) ve hafif ölçüm.

```json
{
  "approach": "single",
  "status": "done",
  "modules": [
    {
      "module": "inventory",
      "outcome": "accepted",
      "attempts": 1,
      "reason": null,
      "warnings": [],
      "diff": "--- a/inventory.py\n+++ b/inventory.py\n@@ …",
      "before": {"mean_cc": 6.4, "mean_cognitive": 8.1, "mi_weighted": 38.2, "duplication_pct": 4.5, "smell_count": 23},
      "after":  {"mean_cc": 3.9, "mean_cognitive": 4.2, "mi_weighted": 51.0, "duplication_pct": 0.0, "smell_count": 9},
      "smells_before": {"S01": 4, "S03": 2},
      "smells_after": {"S01": 1, "S03": 3},
      "tests_run": {"passed": 33, "failed": 0},
      "signature_check": {"ok": true, "changed": []},
      "cost": {"usd": 0.41, "input_tokens": 512000, "output_tokens": 14200},
      "seconds": {"refactor": 71.2, "stopper": 6.0, "total": 77.2}
    }
  ],
  "cost": {"usd": 0.41, "input_tokens": 512000, "output_tokens": 14200},
  "seconds": 77.2
}
```

- `outcome`: `accepted` (değişiklik kabul edildi), `unchanged` (3 denemede de geçmedi, kod değiştirilmeden bırakıldı; `reason` dolu), `failed` (çalışmadı; `reason` dolu).
- `reason` örnekleri: `tests_failed`, `signature_changed`, `no_change`, `timeout`.
- `warnings`: değişikliği reddetmeyen, ama arayüzde gösterilen uyarılar. `metrics_worse`: 5 ana metrikten en az biri kötüleşti. Deneylerdeki kurala göre (ADR 003, D20) bir metrik ancak fark eşiği geçerse değişmiş sayılır: CC 0,01, bilişsel 0,01, MI 0,1, tekrar 0,05 puan, smell 1. MI'da yüksek değer iyidir (düşerse kötüleşme); diğer dördünde düşük değer iyidir. Araçta bu bir ret sebebi değil (Fatima, 13 Aralık): Hafta 7'de tur içi metrik kapısı bu yüzden kaldırıldı (#177); model fonksiyonları bölünce S03 artıyor ve sağlam değişiklikler reddediliyordu, model metrikleri görmediği için de düzeltemiyordu.
- `diff`: orijinal ile kabul edilen kod arasındaki birleşik fark (unified diff); arayüz Monaco'nun fark görünümünde gösterir. `unchanged` ise boş.
- `signature_check.changed`: değişen public fonksiyon/sınıf imzaları, ör. `["restock(item, qty) → restock(item, qty, *, force)"]`.
- `cost.usd`: Max hesabında gerçek ödeme değil, API fiyatıyla tahmin (deneylerdeki gibi).
- `waves` (üst düzey): modüllerin sırası, dalga dalga: `[["reports"], ["billing", "scheduling"], ["models"]]`; bir dalgadaki modüller aynı anda koşar, en fazla `parallel` (varsayılan 3) tanesi. Arayüz dalgaları kendisi hesaplamak yerine bunu okuyabilir (Nisa, 14 Aralık). `modules[].lines`: modülün satır sayısı.
- `multiagent` (yalnızca Multi-Agent'ta, modülün son denemesi için): `{"findings": "evaluation" | "measurement", "returns": 0 | 1, "verdicts": ["REJECT", "APPROVE"], "stopped_at_cap": false, "kept_round": 2}`. `findings`: yer listesinin kaynağı (değerlendirme ekranı ya da motorun kendi ölçümü); `returns`: Reviewer'dan sonra yapılan Refactoring çağrıları (en fazla 1); `verdicts`: Reviewer'ın cevapları sırayla (`?`: ikisiyle de başlamayan cevap); `kept_round`: `final`'e yazılan tur, yoksa `null`. Multi-Agent'ta `seconds.refactor` bütün orkestratör çağrısıdır (Reviewer dahil).

### 3.4.1 `architecture` (mimari; #292, #291, #297)

Ekranların önce/sonra mimari görünümü için; `tool/analyzer/structure.py` koddan çıkarır (sözdizimi ağacı, yalnızca standart kütüphane; kod çalıştırılmaz, LLM yok). `Submission.architecture` gönderilen kodun tamamı (önce): değerlendirmeyle birlikte gelir. `RunResult.architecture` o yaklaşımın koşusundan sonraki kodun tamamı (`final` klasörü, sonra): servis motorun `run_result.json`'una ekler (`tool/server/engine_runner.py`, `with_structure`; #291), motorun `measure-after/evaluation.json` dosyasındaki `architecture` alanından, o yoksa `final` klasöründen. Alan yoksa ekran mimari panelini göstermez.

```json
{"schema_version": 1,
 "modules": [{"name": "clinic.billing", "path": "clinic/billing.py", "imports": ["clinic.models"]}],
 "classes": [{"id": "clinic.scheduling.Schedule", "name": "Schedule", "module": "clinic.scheduling",
              "line": 11, "stereotype": null,
              "bases": [], "fields": ["patients", "doctors"], "field_types": {"patients": "dict[str, Patient]"},
              "methods": [{"name": "book", "signature": "(self, patient_id: str, day: int) -> str"}],
              "uses": ["clinic.models.Appointment"],
              "relations": [{"to": "clinic.models.Appointment", "kind": "association"}]}],
 "functions": [{"module": "clinic.billing", "name": "visit_fee", "signature": "(appointment: Appointment) -> float"}],
 "calls": {"clinic.billing.make_invoice": {"lines": 39, "calls": ["clinic.billing.visit_fee"]}},
 "cycles": [],
 "unparsable": []}
```

- `imports`: projenin kendi modüllerinden import edilenler (standart kütüphane ve dışarıdakiler yok). Yalnızca klasörü paket yapan boş `__init__.py` modül olarak gösterilmez.
- `bases`: projede tanımlı bir sınıfsa onun `id`'si, değilse yazıldığı gibi ad (`ValueError`).
- `uses`: sınıfın gövdesinde adı geçen, projede tanımlı başka sınıfların `id`'leri; üst sınıflar hariç.
- `relations`: `uses` ile aynı sınıflar, türüyle: `composition` (nesneyi kendi oluşturup alanında tutar), `association` (alanında tutar), `dependency` (yalnızca kullanır).
- `stereotype`: `enumeration`, `interface` (`Protocol`), `abstract`, `dataclass` ya da `null`.
- `fields`: sınıf düzeyinde atananlar ve `self.x = …` ile atananlar. Projedeki bir ata sınıfta zaten olan alan yalnızca o atada yazılır; alt sınıf onu yalnızca değiştiriyorsa (`self.balance += …`) kendi alanı sayılmaz. `field_types`: türü yazılmış olan ya da belli olan alanlar.
- `functions`: modül düzeyindeki fonksiyonlar. Metotlar `classes[].methods` içinde.
- `calls`: her fonksiyon ve metodun satır sayısı ve projeden adıyla çağırdıkları (bölünen fonksiyonları bulmak için).
- `cycles`: birbirini döngü halinde import eden modül grupları. `unparsable`: ayrıştırılamayan dosyalar; kalanı yine okunur.
- İmzalar `ast.unparse` ile yazılır; aynı kod her zaman aynı çıktıyı verir.

Mermaid `classDiagram` metni: `structure.mermaid(architecture)` ya da `python tool/analyzer/structure.py <kod> --mermaid`. Mermaid'in varsayılan metin sınırı 50.000 karakterdir; LMS'in tamamı bunu aşar.


### 3.4.2 `comparison` (önce/sonra farkı; #293, #292, #298)

`tool/analyzer/compare.py`, `compare(before, after)`: motorun zaten yazdığı iki `evaluation.json`'dan (`measure-before/`, `measure-after/`) hesaplar; yeni ölçüm yapmaz, yalnızca standart kütüphane kullanır. Yeri `RunResult.comparison`: servis her koşunun sonunda ekler (#291, `with_structure`); ölçümlerden biri yoksa alan yoktur ve ekran yalnızca ortalamaları gösterir. Önbellekten gelen iş ilk çalıştırmanın alanlarını taşır.

```json
{"schema_version": 1,
 "functions": {
   "counts": {"before": 12, "after": 17, "improved": 3, "worse": 0, "changed": 1, "same": 8, "added": 5, "removed": 0, "moved": 0},
   "worst_before": {"…": "changes[] öğesi: gönderilen kodun en sorunlu fonksiyonu ve son hali"},
   "most_improved": [{"module": "shop", "path": "shop.py", "unit": "validate", "line": 12, "status": "improved", "gain": 24.5,
                      "before": {"cc": 21, "cognitive": 30, "lines": 64, "params": 2, "nesting": 4, "problem_score": 39, "smells": ["S01"]},
                      "after":  {"cc": 6, "cognitive": 5, "lines": 18, "params": 2, "nesting": 1, "problem_score": 14.5, "smells": []},
                      "split_into": [{"module": "shop", "unit": "_check_items", "cc": 7, "cognitive": 6, "lines": 20}]}],
   "highest": {"before": {"cc": 21, "cognitive": 30, "lines": 64}, "after": {"cc": 7, "cognitive": 6, "lines": 20}},
   "distribution": {"cc": [{"from": 0, "to": 5, "before": 8, "after": 13}, {"from": 21, "to": null, "before": 1, "after": 0}],
                    "cognitive": []},
   "changes": []},
 "smells": [{"id": "S01", "name": "Long function", "name_tr": "Uzun fonksiyon", "before": 1, "after": 0}],
 "architecture": {
   "modules": {"added": [], "removed": []},
   "classes": {"added": [], "removed": [], "changed": [{"id": "shop.Cart", "methods_added": ["_total"]}],
               "split": [{"from": "shop.Report", "into": ["shop.Painter", "shop.Reader"], "moved": ["draw", "read"]}]},
   "functions": {"added": ["shop._check_items"], "removed": [], "changed": [], "split": [{"from": "shop.validate", "into": ["shop._check_items"]}]},
   "imports": {"added": [], "removed": [["shop", "db"]]},
   "uses": {"added": [], "removed": []},
   "cycles": {"before": 1, "after": 0, "broken": [["db", "shop"]], "new": []}}}
```

(Sayılar örnektir.)

- `status`: `improved` / `worse` (sorun puanı düştü / yükseldi), `changed` (puan aynı, değerlerden biri farklı), `added`, `removed`. Değişmeyen fonksiyonlar yalnızca `counts.same`'de sayılır, `changes`'te yoktur.
- Eşleştirme modül ve tam ada göredir. Adı bir yerde kaybolup tek bir başka yerde çıkan fonksiyon taşınmış sayılır (`moved_from`).
- `most_improved`: sorun puanı en çok düşen 5 fonksiyon. `gain`: düşüş.
- `split_into`: fonksiyon kısaldıysa ve yalnızca onun çağırdığı yeni fonksiyonlar varsa, bunlar ve kendi değerleri. **Ekranda birlikte gösterilmeli:** bir fonksiyon bölününce ortalama kendiliğinden düşer; parçaların değerleri karmaşıklığın nereye gittiğini gösterir. Birden çok eski fonksiyonun çağırdığı yeni fonksiyon ortak yardımcıdır, parça sayılmaz.
- `highest`: bütün koddaki en yüksek değerler. `distribution`: her gruptaki fonksiyon sayısı (`to: null`: üst sınır yok); 10 ve 15 analizörün eşikleridir (ADR 003).
- `classes.split`: bir sınıfın en az 2 metodu yeni sınıflara taşındıysa. Adı değişen sınıf bölünmüş sayılmaz.
- `cycles.broken` / `new`: kaybolan ve yeni oluşan import döngüleri. Büyüyen ya da küçülen bir döngü ikisinde de görünür.
- Bir ölçüm eksikse ilgili bölüm `null` olur.

**Deneme (22 Aralık):** LMS'in başlangıç kodu ile Hafta 7'nin Multi-Agent sonucu (`exp/multiagent/mm03/final`): 5 ana metrikteki değişim Hafta 7 özetiyle aynı; en sorunlu fonksiyon `lms.audit.importer._check_consistency` CC 36 → 4 (9 parçaya bölündü, parçaların en yükseği 10); en yüksek CC 36 → 17; 1 import döngüsü kırıldı.

### 3.5 `JobSummary` (geçmiş listesi)

```json
{"job_id": "job_c41e…", "created_at": "…", "filename": "inventory.py", "mode": "quick", "approaches": ["single"], "model": "sonnet", "status": "done", "cached": false, "outdated": false}
```

`outdated: true`: sonuç eski bir motor/prompt sürümüyle üretildi.

### 3.6 `Health`

```json
{"docker": true, "token_file": true, "engine": "real", "approaches": ["single", "iterative", "multiagent"],
 "quota": {"state": "ok", "resets_at": null}, "running_jobs": 1, "queued_jobs": 0, "max_jobs": 3, "schema_version": 1}
```

- `docker`: Docker motoru cevap veriyor mu (`docker info`; en fazla 30 sn'de bir sorulur), yalnızca kurulu olması yetmez.
- `token_file`: motorun token dosyası (`TOOL_ENV_FILE`, varsayılan `.env`) var mı.
- `engine`: `real` (motor) ya da `fake` (sahte sonuçlar); `approaches`: motorun şu an çalıştırabildiği yaklaşımlar.
- `quota.state`: `ok` ya da `exhausted` (kota bekleyen bir iş var; `resets_at` en erken açılış). `low` için kullanım bilgisi gerekir, şimdilik yok.
- `running_jobs`, `queued_jobs`, `max_jobs`: aynı anda en fazla `max_jobs` iş çalışır (`TOOL_MAX_CONTAINERS`, varsayılan 3).

## 4. İlerleme olayları (SSE)

`GET /api/jobs/{job_id}/events` bir `text/event-stream` akışıdır. Her olayın `id`'si artan bir sayıdır; bağlantı koparsa tarayıcı `Last-Event-ID` ile kaldığı yerden devam eder. İş zaten bittiyse akış bütün olayları verip `job_done` ile kapanır. Servis motorun yazdığı olayları adı ne olursa olsun olduğu gibi iletir. **Ön sonuç kuralı:** ön sonuç iki olaydır: `candidate` (diff, hemen) ve aynı `approach`, `module`, `attempt`, `round` ile gelen `candidate_metrics` (metrikler). Aynı yaklaşım ve modülün sonraki `candidate`'i ya da `module_done`'ı öncekinin yerine geçer (Nisa ve Fatima, 13 Aralık; tek olaylı ilk taslak 14 Aralık'ta kaldırıldı, Işıl onayladı).

Multi-Agent'ta bir deneme şöyle okunur: `refactor`, `review`, (Reviewer geri gönderirse `refactor`, `review`), (`waiting_tests`), `stopper`. İkinci `refactor` aynı çağrının içindedir; deneme numarası artmaz.

Motor (Fatima) olayları işin klasöründeki `events.jsonl` dosyasına satır satır yazar (`step`, `candidate`, `candidate_metrics`, `module_done`, `run_done`); servis bu dosyayı izleyip SSE olarak yayınlar ve kendi olaylarını (`status`, `tests`, `job_done`, `error`) ekler.

```
id: 7
event: step
data: {"approach": "single", "module": "inventory", "step": "stopper", "attempt": 1, "at": "2026-12-14T10:07:21+03:00"}
```

| `event` | `data` | Arayüzde |
|---|---|---|
| `status` | `{"status": "waiting_quota", "resets_at": "…"}` | İşin durumu değişti |
| `tests` | `{"module": "inventory", "status": "done", "line_coverage": 91.0}`; yeniden kullanılan testlerde ayrıca `"reused": true` (o zaman `running` gelmez) | "Testler üretiliyor / hazır" |
| `step` | `{"approach", "module", "step", "attempt"}`; `step`: `refactor`, `review` (yalnızca Multi-Agent), `waiting_tests`, `stopper`, `retry` | "refactor / inceleme / stopper / deneme 2" |
| `candidate` | `{"approach", "module", "attempt", "round", "diff", "lines_changed", "signature_check"}`; `round`: Single'da `null`, Iterative'de kod turu, Multi-Agent'ta stopper'ın denediği tur; `diff` orijinal modüle göre; `signature_check` hemen karşılaştırılır | Doğrulanmamış ön sonuç: refactor bitti, stopper henüz çalışmadı |
| `candidate_metrics` | `{"approach", "module", "attempt", "round", "before", "after", "smells_before", "smells_after", "warnings", "worse_metrics"}`; anahtarları aynı `candidate`'i tamamlar | Ön sonucun metrikleri: analizör stopper'la birlikte çalışır (~10 sn), modülün `module_done`'ından önce gelir |
| `module_done` | `{"approach", "module", "outcome"}` | Zip'te modül sonucu tek tek gelir |
| `run_done` | `{"approach", "status"}` | Karşılaştırmada bir yaklaşım bitti |
| `job_done` | `{"status"}` | Bitti; arayüz `GET /api/jobs/{id}` ile sonucu alır |
| `error` | `{"code", "message"}` | Hata mesajı |

## 5. Hatalar

Uçlar hata durumunda şu biçimi döner (FastAPI'nin kendi hataları da: bilinmeyen adres `404 not_found`, fazla form alanı ya da dosya `400 invalid_request`):

```json
{"error": {"code": "submission_not_found", "message": "No submission with this id", "details": {}}}
```

| HTTP | `code` örnekleri |
|---|---|
| `400` | `invalid_request`, `unknown_module`, `unsupported_submission`, `approach_not_available` (hızlı modda motorun henüz çalıştıramadığı yaklaşım) |
| `404` | `submission_not_found`, `job_not_found` |
| `409` | `job_finished` (bitmiş işi durdurmak) |
| `413` | `too_large` (yüklenen dosya 20 MB'den büyük, ya da seçilen modüllerin toplamı 3.000 satırı geçiyor) |
| `503` | `docker_unavailable`, `token_missing`, `multipart_unavailable` |

Docker çalışmıyorsa iş motoru başlatmadan `failed` olur, `error.code` = `docker_unavailable` (16 Aralık). Önbelleğe yalnızca tam sonuç girer: bir yaklaşımı `failed` olan ya da bir modülü çalışmamış (`outcome: failed`) iş önbelleğe alınmaz; `unchanged` bir sonuçtur, alınır.

## 6. Önbellek ve geçmiş

- Önbellek anahtarı: `sha256(kod içeriği) + approach + model + engine_version + prompt_version` (değerlendirme için ayrıca `problem_score_version`). Zip'te kod içeriği seçilen modüllerin içeriğidir.
- Yalnızca bütün yaklaşımları `done` olan iş önbelleğe girer; bir yaklaşımı başarısız olan ya da çalışmayan iş (ör. hafif modu gelmeden Multi-Agent) girmez. Servis kapanırken yarım kalan iş de girmez; bir sonraki açılışta baştan çalışır.
- `engine_version` ya da `prompt_version` değişince eski kayıtlar silinmez, `outdated: true` işaretlenir.
- İşler ve sonuçlar uygulamanın veri klasöründe JSON olarak saklanır (ör. `.work/tool/jobs/<job_id>.json`); repoya commit edilmez ve deney sonuçlarına (`runs.csv`) yazılmaz.

## 7. Sorun puanı (`problem_score`, sürüm 1, İlay)

Analizörün kendi eşiklerine (ADR 003) dayanan, açıklanabilir bir toplam. "Yüksek" sayılan değerler: CC 10'un, bilişsel karmaşıklık 15'in, fonksiyon uzunluğu 45 satırın üstü. Kod: `tool/analyzer/score.py`.

```
fonksiyon puanı = cc + cognitive / 2 + 3 × (fonksiyondaki smell sayısı) + (fonksiyondaki tekrarlanan satır) / 5
modül puanı     = Σ max(0, fonksiyon puanı − 5) + (fonksiyonların dışındaki tekrarlanan satır) / 5
                  + 3 × (fonksiyonların dışındaki smell sayısı)
```

`5`, basit ve kabul edilebilir bir fonksiyonun puanıdır (CC yaklaşık 3, bilişsel yaklaşık 4); temiz kod modül puanını artırmaz. Her tekrarlanan satır ve her smell bir kez sayılır: fonksiyonun içindeyse onu içeren en içteki fonksiyona, değilse modüle (sınıf düzeyindeki smell'ler, ör. S02, modüle) yazılır. `hotspots` yalnızca puanı 5'i aşan fonksiyonlardan seçilir; `suggested_modules` puanı 0'dan büyük modüllerden.

**Deneme (13 Aralık, `tool/samples`):** klinik projesinde sıra scheduling (70) > billing (41) > reports (35) > models (25), beklenen sırayla aynı; en sorunlu fonksiyon `Schedule.book` (CC 20). Katsayılar değiştirildiğinde (bilişsel ×1, smell ×1 ya da ×5, tekrar ÷2, taban 0 ya da 10) modül sırası ve ilk 3 fonksiyon değişmedi. Klinik projesinde tekrar olmadığı için tekrar katsayısı bu denemeyle sınanmış değil.

## 8. Sınırlar (öneri, Nisa'nın açık sorusu)

| | Sınır |
|---|---|
| Tek dosya | 1.000 satır |
| Zip toplamı | 10.000 satır |
| Seçilen modüller toplamı | 3.000 satır |
| Aynı anda çalışan konteyner | 3 |

## 9. Kim neyi doldurur

| Bölüm | Sahibi |
|---|---|
| `Submission` (metrikler, smell'ler ve ad tablosu, `hotspots`, `problem_score`, `suggested_modules`, `imports`, `architecture`), `comparison` (3.4.2), `conformance` (2.3) | İlay |
| `tests` | Şevval |
| `RunResult` (`outcome`, `attempts`, `diff`, `before/after`, `signature_check`, `cost`, `seconds`) | Fatima |
| Uçlar, `Job`, `UmlJob`, durumlar, SSE olayları, önbellek, geçmiş, `Health`; `RunResult.architecture` ve `comparison`'ı analizörün fonksiyonlarıyla ekler | Işıl |
| Ekranlar | Nisa |

## 10. Açık noktalar

1. `coverage_warning` eşiği (Şevval). (`problem_score` katsayıları denendi, bölüm 7; smell ad tablosu `tool/analyzer/names.py`.)
2. Zip'te değerlendirme 30 sn'yi aşarsa `POST /api/submissions` iş gibi arka plana alınabilir; şimdilik senkron. Ölçülen: tek dosya ve 4 modüllü deneme projesi Docker'ın açılışı dahil yaklaşık 3 sn; LMS'in tamamı (257 dosya, 30.000 SLOC) yaklaşık 20 sn, çoğu Windows'tan bağlanan klasörden dosya okuma.
3. Model adları (`sonnet`, `haiku`, `opus`) motorun beklediği tam model kimliklerine servis içinde çevrilir.
