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

## 4. Demo akışı (yaklaşık 10 dakika; #302)

Hocanın 21 Aralık geri bildirimine göre: "Yapın, gelin bana gösterin, sonra karar verelim." Gösterilecek olan, istenen dört şeydir: görselleştirme (önce/sonra mimari ve grafikler), sayıların ne demek olduğu, UML'den kod ve sistemin yaptığı işin görünmesi. Performans (hız, ölçek) bu turun konusu değildir; sorulursa bölüm 3'teki ölçümler söylenir.

Plan: uzun süren işler **önbellekten** açılır (bölüm 5). Canlı olarak yalnızca bir değerlendirme (saniyeler sürer) ve bir UML'den kod üretimi (1–3 dk) yapılır. Canlı refactor demo süresine sığmaz (tek dosyada 3–5 dk); başlatılır, ilerlemesi gösterilir, sonucu önbellekteki aynı işten açılır.

| # | Süre | Kim | Ne gösterilir | Dosya / adres |
|---|---|---|---|---|
| 1 | 1 dk | Nisa | Giriş: aracın ne yaptığı tek cümleyle; kod yapıştır, `.py` aç, zip yükle, "UML'den kod" düğmeleri; satır sayacı | `tool/samples/single/order_pricing.py` |
| 2 | 1,5 dk | İlay | **Değerlendirme**: metrik kartları ve her sayının altındaki cümle ("fonksiyon başına ortalama 12 karar yolu"), dereceler (basit / orta / karmaşık), "i" notları; en sorunlu fonksiyonlar (tıklayınca kodda işaretlenir); **mimari** paneli (sınıflar ve modül bağımlılıkları) | aynı dosya, "Değerlendir" |
| 3 | 1 dk | Şevval, Fatima | "Refactor et" (Tek seferde, Dengeli): ilerleme ekranında her adımın altındaki açıklama (testler Pynguin + Claude, Docker'da koşu, imza kontrolü); canlı iş arkada sürer | aynı dosya |
| 4 | 2 dk | Nisa, İlay | **Sonuç** (önbellekten, aynı dosya): "Bu işte neler yapıldı" kartı (Şevval: üretilen test sayısı ve kapsam; Fatima: deneme sayısı, imza kontrolü); 5 metriğin önce → sonra grafiği; **fonksiyon kartı** (en sorunlu fonksiyon, kaç parçaya bölündüğü, "en az X test gerekiyordu, şimdi Y" cümlesi, dağılım); değişiklikleri tek tek kabul/ret; **mimari önce → sonra** | Geçmiş → `order_pricing.py` |
| 5 | 1,5 dk | Işıl, Nisa | **Zip proje** (önbellekten): modül tablosu, çalışma sırası (dalgalar), modül başına sonuç, grafikler; bir modülü açıp değişiklikleri tek tek seçme (#290); zip olarak indirme | `tool/samples/project/clinic` (zip'lenmiş) |
| 6 | 1 dk | Fatima | **Üç yöntem karşılaştırması** (önbellekten): kartlar yan yana, yöntem seçerek fonksiyon kartı ve mimari | Geçmiş → `gradebook.py` karşılaştırma |
| 7 | 2 dk | Fatima, İlay, Şevval | **UML'den kod** (canlı): örnek diyagramı yükle, canlı önizleme; "Kodu üret"; sonuçta uyum skoru ve neyin eksik olduğu listesi (İlay), diyagram ve kod yan yana, üretilen kod; uygunluk testleri (Şevval, `tool/testgen/uml_tests.py`, terminalde); "Değerlendir ve refactor et" ile kodun normal akışa girişi | `tool/samples/uml/library.mmd`; yedek: önceden üretilmiş iş (`#uml=<id>`) |
| — | kalan | herkes | Sorular; hocanın kararı için açık noktalar (bölüm 7) | |

Konuşurken: sayıları birim ve anlamıyla söyleyin ("ortalama karmaşıklık 12'den 6'ya: fonksiyon başına karar yolu yarıya indi"), yüzde ya da "6 azaldı" gibi çıplak farkla değil (hoca 21 Aralık'ta tam bunu sordu).

Canlı adımın yedeği: aynı işin önbellekteki sonucu (anında açılır). UML'den kod önbelleğe girmez (her istek yeni bir üretimdir); bu yüzden demo sabahı bir kez üretilir ve adresi (`http://127.0.0.1:8000/#uml=uml_…`) bu belgenin yanına not edilir.

### Demo öncesi kontrol listesi (demo sabahı, demo bilgisayarında)

| | Kontrol | Nasıl |
|---|---|---|
| ☐ | Bütün PR'lar `main`'de, demo bilgisayarı `main`'in son halinde | `git pull`; `git log -1` |
| ☐ | Docker Desktop açık, imajlar var | *Engine running*; `docker image ls refactoring-env refactoring-pynguin` |
| ☐ | Servis gerçek motorla açık, yalnızca bu bilgisayarda | `tool\run.ps1`; altbilgide "Docker var" ve "token dosyası var"; `http://127.0.0.1:8000/api/health` içinde `"engine": "real"` |
| ☐ | Kota yeterli | Altbilgide "kota uygun"; son 5 saatte büyük iş koşulmadı. Doluysa: yalnızca önbellek + UML'nin önceden üretilmiş işi |
| ☐ | Önbellek dolu ve güncel | Bölüm 5'teki her iş Geçmiş'te "eski sürüm" etiketi olmadan; aynı seçimle ikinci istek anında "önbellekten" açılıyor |
| ☐ | UML yedek işi hazır | `#uml=<id>` adresi açılıyor, uyum skoru görünüyor |
| ☐ | Dosyalar elde | `tool/samples/single/*.py`, `clinic.zip`, `tool/samples/uml/library.mmd` masaüstünde bir klasörde |
| ☐ | Tarayıcı | Yeni pencere, %100 yakınlaştırma, açılır pencere ve eklenti uyarısı yok; dil Türkçe (İngilizce düğmesi gerekirse gösterilir) |
| ☐ | Bildirimler kapalı | Windows "Rahatsız etmeyin"; terminalde token görünmüyor (`.env` içeriği hiçbir zaman ekrana yazdırılmaz) |

### Prova (ekipçe, demodan en az bir gün önce)

1. Akış baştan sona, süre tutularak (hedef 10 dk; 12'yi geçerse 6. adım kısalır).
2. Her konuşmacı kendi adımını sayılarla anlatır; diğerleri "bu sayı ne demek?" diye sorar.
3. Yedek senaryo bir kez denenir: Docker kapalıyken sahte motor (`tool\run.ps1 -Engine fake`) ve önbellek.
4. Provada çıkan sorunlar #312'ye (ekran) ya da ilgili issue'ya yazılır.

## 5. Önbelleği demodan önce doldurma

Önbellek anahtarı kod + yaklaşım + model + motor ve prompt sürümüdür (`tool-api.md`, bölüm 6). Motorun kodu değişince sürüm değişir ve eski kayıtlar "eski sürüm" sayılır; bu yüzden önbellek **bütün PR'lar birleştikten sonra, demo bilgisayarında ve demo dalında** doldurulur.

Koşulacak işler (her biri bir kez; Max kotası harcar):

| Dosya | İş |
|---|---|
| `tool/samples/single/order_pricing.py` | Tek yöntem: Tek seferde (Single), Dengeli (Sonnet) |
| `tool/samples/single/order_pricing.py` | Karşılaştırma (Single, Iterative, Multi-Agent) |
| `tool/samples/single/gradebook.py` | Hızlı: Iterative, Standart |
| `tool/samples/single/gradebook.py` | Karşılaştırma |
| `tool/samples/project/clinic` (zip'lenmiş, bütün modüller seçili) | Tek yöntem: Tek seferde (Single), Dengeli |

Zip'i oluşturmak (PowerShell, repo kökünde): `Compress-Archive -Path tool\samples\project\clinic -DestinationPath $HOME\Desktop\clinic.zip`.

UML'den kod önbelleğe girmez: demo sabahı `tool/samples/uml/library.mmd` ile bir kez üretilir, adresi not edilir (bölüm 4).

Kontrol: aynı dosya ve aynı seçimle ikinci istek "önbellekten" etiketiyle hemen sonuç ekranını açmalı (`POST /api/jobs` → `200`, `cached: true`). Demo sabahı servis aynı `.work/tool` klasörüyle başlatılır.

## 6. Bir şey ters giderse

| Durum | Ne yapılır |
|---|---|
| Kota doldu (iş "bekliyor") | Önbellekteki sonuçlar gösterilir; iş pencere açılınca kendiliğinden devam eder (#258 birleşince) |
| İnternet yok | Claude çağrısı yapılamaz: önbellekten gösterilir. Monaco yüklenemezse sayfa farkı renkli satırlarla gösterir |
| Docker çalışmıyor | Docker Desktop'ı aç; olmazsa sahte motorla ekranlar gösterilir (bölüm 2) |
| Port 8000 dolu | `--port 8001`, tarayıcıda `http://localhost:8001` |
| Sayfa takıldı | Yenile: iş adres çubuğundaki `#job=...` ile kaldığı yerden izlenir |
| UML'den kod üretimi uzun sürüyor ya da kota doldu | Sabah üretilen işin adresi (`#uml=…`) açılır |
| Servis gerçek motor olmadan açıldı | UML sonucunda "Deneme modu" yazar (kod iskelettir): servisi `tool\run.ps1` ile yeniden açın |

## 7. Hocanın kararına bırakılacaklar

Demoda sorulursa ya da sonunda açıkça sorulacaklar:

1. UML'den kod: yalnızca sınıf diyagramı ve tek modül; paket ya da dizi diyagramı istenir mi?
2. Mimari görünüm: büyük projede (LMS, 257 dosya) modül bağımlılıkları yeterli mi, yoksa sınıf diyagramı da mı?
3. Üretilen kodun uygunluk testleri (#296) UML işinin içinde otomatik koşsun mu (üretilen kodu çalıştırmak demek)?
