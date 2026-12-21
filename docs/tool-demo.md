# RefactorIt – kullanım notu ve demo akışı

Hafta 8, Aşama 4 · Nisa. Aracın kendisi: [`tool-api.md`](tool-api.md) (servis sözleşmesi), [`../tool/refactor/README.md`](../tool/refactor/README.md) (motor), [`../tool/testgen/README.md`](../tool/testgen/README.md) (test üretimi), [`../tool/samples/README.md`](../tool/samples/README.md) (deneme kodları).

Araç yerel çalışır: servis ve sayfa yalnızca bu bilgisayardan açılır (`127.0.0.1`), sunucuya açılmaz. Demo, Max hesabının token dosyasının durduğu bilgisayardan yapılır.

## 1. Gerekenler (bir kez)

| Ne | Nasıl kontrol edilir |
|---|---|
| Docker Desktop, çalışır durumda | `docker --version`, Docker Desktop'ta *Engine running* |
| İmaj `refactoring-env` | `docker build -t refactoring-env .` ([`environment.md`](environment.md)) |
| İmaj `refactoring-pynguin` | `docker build -t refactoring-pynguin tool/testgen` |
| Git for Windows (`sh`, `xargs`) | `C:\Program Files\Git\usr\bin` var; servis motorun PATH'ine kendisi ekler |
| Bilgisayarda Python 3.12+ | `py -3 --version` ya da `python --version`; servisin paketlerini (`tool/server/requirements.txt`) başlatma betiği ilk açılışta repodaki kendi sanal ortamına (`.venv-tool`, commit edilmez) kurar, bunun için o ilk seferde internet gerekir |
| Token dosyası `.env` (repo kökünde, commit edilmez) | `Test-Path .env` |

Gerçek motor kendi içinde `docker run` çalıştırdığı için **gerçek motorla servis Docker içinde değil, bilgisayarda çalışır** (`refactoring-env` içinde `docker` komutu yok).

## 2. Servisi başlatma

Servis tek komutla açılır; hangi kabuktan ya da uygulamadan başlatılırsa başlatılsın aynı çalışır ve pencere açık kaldıkça açık kalır (#288). Durdurmak için `Ctrl+C` ya da pencereyi kapatmak yeter.

**Gerçek motorla** (PowerShell, repo kökünde):

```powershell
powershell -ExecutionPolicy Bypass -File tool\run.ps1
```

macOS ve Linux'ta: `sh tool/run.sh`.

Sonra tarayıcıda `http://127.0.0.1:8000`. Betik:

- servisi yalnızca `127.0.0.1`'de açar, `0.0.0.0`'a hiç açmaz;
- `TOOL_ENGINE`, `TOOL_ENV_FILE` (repo kökündeki `.env`, içeriği hiç yazdırılmaz) ve `TOOL_DATA` (`.work/tool`, commit edilmez) değişkenlerini kendisi kurar;
- token dosyası yoksa ya da Docker çalışmıyorsa uyarır (ekranlar yine açılır), port doluysa açmadan durur.

Seçenekler: `-Engine fake` (Claude çağrısı yok, kota harcamaz), `-Port 8001`, `-Data <klasör>`, `-EnvFile <dosya>`; `run.sh`'de aynıları `ENGINE=fake PORT=8001 sh tool/run.sh` biçiminde.

Neden betik: demoda servis, Claude uygulamasının tarayıcı bölmesine bağlı başlatılmıştı ve bölme kapanınca durdu; uygulamanın kendi terminalinden `python -m uvicorn` da paketleri (kullanıcı site-packages'ı) bulamadı. Betiğin sanal ortamı repo klasöründe olduğu için iki durum da olmaz.

**Sahte motorla** (Claude çağrısı yok, kota harcamaz; ekranları denemek için):

```powershell
docker run --rm -p 127.0.0.1:8000:8000 -v "${PWD}:/work" -w /work -e TOOL_FAKE_STEP_S=1 refactoring-env uvicorn tool.server.app:app --host 0.0.0.0 --port 8000
```

`-p 127.0.0.1:8000:8000` portu yalnızca bu bilgisayara açar; `0.0.0.0` konteynerin içindir.

Altbilgideki "token dosyası var/yok" bilgisi `TOOL_ENV_FILE`'a bakar; betik bu değişkeni repo kökündeki `.env`'e kurduğu için doğru görünür.

## 3. Ölçülen süre (14 Aralık, bu bilgisayar, Windows)

Arayüzün kullandığı servis uçları → gerçek motor, Single, Sonnet; test üretiminin hızlı hâliyle (#260). Süre, iş başlatıldığından sonuç gelene kadar.

| | `order_pricing.py` (306 satır) | `gradebook.py` (502 satır) |
|---|---|---|
| Toplam | **2 dk 55 sn** | **3 dk 10 sn** |
| Claude refactor çağrısı | 56 sn | 55 sn |
| Stopper'ın üretilen testleri beklemesi | 95 sn (test üretimi toplam 153 sn) | 115 sn (test üretimi toplam 171 sn) |
| Stopper (test koşusu) | 5,0 sn | 3,8 sn |
| Testler | Pynguin 26 + Claude 27; kapsam %99,6 | Pynguin 43 + Claude 63; kapsam %100 |
| Sonuç | kabul edildi, 1. deneme; 53 test geçti, 0 kaldı; imzalar korundu | kabul edildi, 1. deneme; 106 test geçti, 0 kaldı; imzalar korundu |
| Metrikler | CC 7,75 → 4,26; bilişsel 11,17 → 4,21; MI 19,6 → 24,8; tekrar %4,6 → %0; smell 13 → 3 | CC 8,57 → 4,27; bilişsel 10,67 → 4,03; MI 0 → 12,8; tekrar %6,4 → %0; smell 21 → 7 |
| Tahmini maliyet (refactor) | 0,13 USD | 0,15 USD |

Maliyet yalnızca refactor çağrılarıdır; test üretiminin Claude çağrıları ayrıca yaklaşık 0,45 USD tutar (`gradebook.py`, #260 incelemesi). Hepsi API liste fiyatıyla tahmin; Max hesabında gerçek ödeme değil.

Sürenin yarıdan fazlası test üretimi. 13 Aralık'taki ilk koşuda (`order_pricing.py`, #260'tan önce) toplam 3 dk 30 sn'ydi ve Pynguin süre sınırına takıldığı için yalnızca Claude testleri vardı.

### Hızlandırma (15 Aralık)

`gradebook.py`, Single, Sonnet; servis üzerinden, her satır tek ölçüm. "İş süresi": iş başlatıldığından sonuç gelene kadar.

| | Test üretimi | Testler, kapsam | İş süresi |
|---|---|---|---|
| Önceki ayarlar (14 Aralık; Pynguin 60 sn, 5 fonksiyonluk Claude çağrısı, aynı anda 3) | 171-176 sn | Pynguin 43 + Claude 63; %100 | 3 dk 10 sn |
| 3 fonksiyonluk Claude çağrısı, aynı anda 6 | 171 sn (Claude 83 sn) | 43 + 48; %99,5 | 3 dk 11 sn |
| + Pynguin 30 sn (yeni varsayılanlar) | 128 sn | 36 + 54; %100 | 2 dk 27 sn |
| + testler değerlendirme ekranında başlar; kullanıcı ekranda 30 sn kalır | 123 sn | 34 + 55; %98,8 | **1 dk 51 sn** |
| Aynı kod yeniden (başka yaklaşım ya da model): testler yeniden kullanılır | yok (0 sn bekleme) | önceki testler | yalnızca refactor + stopper |

Kazancın çoğu Pynguin'in kısa süresinden (Pynguin'in kapsamı %43 → %36, eksik kalan satırları Claude testleri kapatıyor) ve değerlendirme ekranındaki süreden geliyor; Claude çağrılarını küçültmek tek başına az kazandırdı. Test üretiminin Claude maliyeti 0,51-0,60 USD.

Her biri tek ölçüm; sunumda "yaklaşık 2 dakika" diye verilir. Iterative ve Multi-Agent bu bilgisayarda servis üzerinden henüz ölçülmedi (Multi-Agent'ın motor üzerinden ilk koşusunda Claude çağrısı 2 dk 27 sn; #256).

## 4. Demo akışı (yaklaşık 10 dakika)

Plan: örnek kodlar önbellekten açılır; canlı olarak bir değerlendirme ve bir hızlı refactor gösterilir.

1. **Giriş ekranı** (1 dk). `order_pricing.py`'yi ".py dosyası aç" ile aç: satır sayacı (306 / 1.000), yaklaşım ve model seçimi, zip'in Aşama 3 olduğu.
2. **Değerlendirme** (1 dk). "Değerlendir": metrik kartları, en sorunlu fonksiyonlar (tıklayınca koddaki satırlar işaretlenir ve "neden" açılır), smell listesi. Desteklenmeyen kod örneği: `import numpy` yazıp göster ("Refactor et" kapanır).
3. **Canlı hızlı refactor** (4 dk). Tek seferde (Single) + Dengeli (Sonnet) ile "Refactor et". İlerleme ekranı: testler ve refactor aynı anda; refactor bitince turuncu **ön sonuç** (doğrulanmamış fark) gelir, stopper testleri bitince sonuç açılır. Beklerken Geçmiş'i göster: iş "çalışıyor" görünür, sayfadan çıkıp geri gelinebilir.
4. **Sonuç** (2 dk). Yan yana fark (Monaco), metrikler önce → sonra (MI'da yüksek, diğerlerinde düşük iyi), testler ve kapsam, imza kontrolü, adım süreleri, tahmini maliyet. Değişiklikleri tek tek kabul/ret: birini reddet → "bu birleşim testlerden geçmedi" uyarısı.
5. **Karşılaştırma, önbellekten** (2 dk). Aynı dosyanın üç yaklaşımla sonucu yan yana (önceden koşulmuş, "önbellekten" etiketiyle anında açılır). İnceleme ile (Multi-Agent) kartında İnceleme satırı.
6. **Hafta 7 sonuçlarıyla bağlantı.** Deney dashboard'u (`experiments/dashboard.py`) ayrı kalır; araçla yapılan refactor'lar deney sonucu değildir (`runs.csv`'ye yazılmaz).

Canlı adım için yedek: aynı dosyanın önbellekteki sonucu (adım 5'teki gibi anında açılır).

## 5. Önbelleği demodan önce doldurma

Önbellek anahtarı kod + yaklaşım + model + motor ve prompt sürümüdür (`tool-api.md`, bölüm 6). Motorun kodu değişince sürüm değişir ve eski kayıtlar "eski sürüm" sayılır; bu yüzden önbellek **bütün PR'lar birleştikten sonra, demo bilgisayarında ve demo dalında** doldurulur.

Koşulacak işler (her biri bir kez; Max kotası harcar):

| Dosya | İş |
|---|---|
| `tool/samples/single/order_pricing.py` | Tek yöntem: Tek seferde (Single), Dengeli (Sonnet) |
| `tool/samples/single/order_pricing.py` | Karşılaştırma (Single, Iterative, Multi-Agent) |
| `tool/samples/single/gradebook.py` | Hızlı: Iterative, Standart |
| `tool/samples/single/gradebook.py` | Karşılaştırma |

Kontrol: aynı dosya ve aynı seçimle ikinci istek "önbellekten" etiketiyle hemen sonuç ekranını açmalı (`POST /api/jobs` → `200`, `cached: true`). Demo sabahı servis aynı `.work/tool` klasörüyle başlatılır.

## 6. Bir şey ters giderse

| Durum | Ne yapılır |
|---|---|
| Kota doldu (iş "bekliyor") | Önbellekteki sonuçlar gösterilir; iş pencere açılınca kendiliğinden devam eder (#258 birleşince) |
| İnternet yok | Claude çağrısı yapılamaz: önbellekten gösterilir. Monaco yüklenemezse sayfa farkı renkli satırlarla gösterir |
| Docker çalışmıyor | Docker Desktop'ı aç; olmazsa sahte motorla ekranlar gösterilir (bölüm 2) |
| Port 8000 dolu | `--port 8001`, tarayıcıda `http://localhost:8001` |
| Sayfa takıldı | Yenile: iş adres çubuğundaki `#job=...` ile kaldığı yerden izlenir |
