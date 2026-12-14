# Refactor aracı – kullanım notu ve demo akışı

Hafta 8, Aşama 4 · Nisa. Aracın kendisi: [`tool-api.md`](tool-api.md) (servis sözleşmesi), [`../tool/refactor/README.md`](../tool/refactor/README.md) (motor), [`../tool/testgen/README.md`](../tool/testgen/README.md) (test üretimi), [`../tool/samples/README.md`](../tool/samples/README.md) (deneme kodları).

Araç yerel çalışır: servis ve sayfa yalnızca bu bilgisayardan açılır (`127.0.0.1`), sunucuya açılmaz. Demo, Max hesabının token dosyasının durduğu bilgisayardan yapılır.

## 1. Gerekenler (bir kez)

| Ne | Nasıl kontrol edilir |
|---|---|
| Docker Desktop, çalışır durumda | `docker --version`, Docker Desktop'ta *Engine running* |
| İmaj `refactoring-env` | `docker build -t refactoring-env .` ([`environment.md`](environment.md)) |
| İmaj `refactoring-pynguin` | `docker build -t refactoring-pynguin tool/testgen` |
| Git for Windows (`sh`, `xargs`) | `C:\Program Files\Git\usr\bin` var; servis motorun PATH'ine kendisi ekler |
| Bilgisayarda Python 3.12+, `fastapi`, `uvicorn` ve `python-multipart` | `python -m pip install --user fastapi==0.162.0 uvicorn==0.54.0 python-multipart` (ilk ikisi imajdaki sürümler; `python-multipart` dosya ve zip yüklemek için) |
| Token dosyası `.env` (repo kökünde, commit edilmez) | `Test-Path .env` |

Gerçek motor kendi içinde `docker run` çalıştırdığı için **gerçek motorla servis Docker içinde değil, bilgisayarda çalışır** (`refactoring-env` içinde `docker` komutu yok).

## 2. Servisi başlatma

**Gerçek motorla** (PowerShell, repo kökünde):

```powershell
$env:TOOL_ENGINE = "real"
$env:TOOL_ENV_FILE = "$PWD\.env"
python -m uvicorn tool.server.app:app --host 127.0.0.1 --port 8000
```

Sonra tarayıcıda `http://localhost:8000`. İşler ve önbellek `.work/tool` altında durur (commit edilmez).

**Sahte motorla** (Claude çağrısı yok, kota harcamaz; ekranları denemek için):

```powershell
docker run --rm -p 127.0.0.1:8000:8000 -v "${PWD}:/work" -w /work -e TOOL_FAKE_STEP_S=1 refactoring-env uvicorn tool.server.app:app --host 0.0.0.0 --port 8000
```

`-p 127.0.0.1:8000:8000` portu yalnızca bu bilgisayara açar; `0.0.0.0` konteynerin içindir.

Bilinen küçük durum: gerçek motorla servis bilgisayarda çalışırken altbilgide "token dosyası yok" görünebilir; sağlık ucu `.env`'i çalışma klasöründe arıyor, motor ise `TOOL_ENV_FILE`'ı kullanıyor (#251 incelemesi, madde 4). İşleri etkilemez.

## 3. Ölçülen süre (13 Aralık, bu bilgisayar, Windows)

Uçtan uca ilk gerçek koşu: arayüz → servis → gerçek motor, `tool/samples/single/order_pricing.py` (306 satır), Single, Sonnet.

| | |
|---|---|
| Toplam (arayüzde "süre") | **3 dk 30 sn** |
| Claude refactor çağrısı | 58 sn |
| Stopper'ın üretilen testleri beklemesi | 135 sn (test üretimi toplam 199 sn) |
| Stopper (test koşusu) | 2,6 sn |
| Sonuç | kabul edildi, 1. deneme; 61 test geçti, 0 kaldı; kapsam %97,4; imzalar korundu |
| Metrikler | CC 7,75 → 4,21; bilişsel 11,17 → 3,84; MI 19,6 → 26,6; tekrar %4,6 → %0; smell 13 → 4 |
| Tahmini maliyet | 0,17 USD (API liste fiyatıyla; Max hesabında gerçek ödeme değil) |

Sürenin çoğu test üretimi. Bu bilgisayarda Pynguin süre sınırına takılıp test vermiyor, plan "yalnızca Claude testleri" oluyor (`gradebook.py`'de de aynı: Claude 124 test, kapsam %99,8, Pynguin 0). Şevval'in hız PR'ı test üretimini kısaltıyor; birleşince bu tablo yeniden ölçülür.

Tek ölçüm; sunumda "yaklaşık" diye verilir.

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
