# Iterative im01 — tur analizi ve başarısızlık notu

Hazırlayan: Fatima · Tarih: 8 Aralık 2026 · Kaynak: `run.json`, her turun `compare/compare.json` dosyası, `runs.csv`, etiketler `exp/iterative/im01/*`

**Koşu:** Iterative, modül modu, son kod (`v0-ai-baseline`, 29 modül), hesap exp-2, 1. tekrar. ADR 006 ekine (8 Aralık) göre Iterative'in analizdeki tek koşusu. Prompt: #196 (OpenAPI paragrafı dahil), tur kabulü test + API (#177), yeniden deneme notu ve ağ yeniden denemesi (#193). Sonuç **success**, geçerli.

Bu not tek bir koşuya dayanır. ADR 006 ekine göre başka Iterative koşusu yapılmayacak, bu yüzden Iterative'in koşudan koşuya değişkenliği bilinmiyor (ek, tehdit 7).

## 1. Özet

| | Değer |
|---|---|
| Modüller | 29 / 29 ilk denemede geçti, 0 değişmedi, 0 atlandı |
| Claude çağrısı | 58 (her modülde 2) |
| Modül içi tur | 56 (27 modülde 2, modül 5 ve 11'de 1); **0 red** |
| Stopper yeniden denemesi | 0 · ağ yeniden denemesi 0 · limit kesintisi 0 · `start/` onarımı 0 |
| Gerileme (feedback / held-out) | 0 / 0 · API değişikliği yok |
| Süre | 17 sa 52 dk; Claude 57 dk, ölçüm 16,8 sa (tur ölçümleri 10,4 sa) |
| Maliyet | 15,43 USD (liste fiyatı) |
| 5 saatlik pencere | her çağrıda %2 civarı; haftalık %28 → %37 |

## 2. 1. tur ve 2. tur

Her modül iki çağrıda bitti: 2. çağrıda model REFACTORING_DONE yazdı ve gerileme yoktu, motor da bu durumda durur. 3. ve 4. çağrıya hiç gelinmedi, yani K10'daki "en fazla 3 tur" sınırı bu koşuda hiç bağlayıcı olmadı.

| | 1. tur (29) | 2. tur (27) |
|---|---|---|
| Ortalama CC | −0,2874 | −0,0378 |
| Ortalama Cognitive | −0,3545 | −0,0461 |
| MI (ağırlıklı) | +1,9207 | +0,0692 |
| Tekrar (%) | −1,3018 | −0,0103 |
| Koku sayısı | −19 | 0 |
| Değişen satır (eklenen / silinen) | +4.976 / −4.589 | +791 / −639 |
| Medyan değişiklik (satır) | 207 | 31 |

İyileşmenin neredeyse tamamı 1. turda geliyor. 2. tur CC ve Cognitive iyileşmesine yaklaşık %12 ekliyor, kokuyu değiştirmiyor. 2. turların 20'sinde koku sayısı aynı kaldı, 4'ünde azaldı, 3'ünde arttı. Modül 5 ve 11'de 2. çağrı modülde hiçbir şeyi değiştirmedi, bu yüzden o çağrı tur sayılmadı.

Toplam −0,3252 CC ve −19 koku, `runs.csv`'deki koşu farkıyla aynı.

## 3. Koku türleri

| Koku | Fark | |
|---|---|---|
| S01 Long Method | −36 | 1. turda −30, 2. turda −6 |
| S03 Long Parameter List | +33 | 1. turda +27, 2. turda +6 |
| S11 Magic Number | −16 | 13'ü modül 14'te (API layer) |
| S07 Dead Code | −4 | |
| S23 Bypassed type safety | +5 | |
| S18 Cyclic dependency | −1 | |

Pilotlarda ve Single'da görülen desen burada da var: uzun fonksiyonlar bölünüyor (S01 düşüyor), yeni yardımcılar 5+ parametre alıyor (S03 artıyor). Koku toplamının düşmesinin büyük kısmı tek bir modülden geliyor. Modül 14 (API layer) 1. turda kokuyu 14 düşürdü (13'ü sihirli sayı) ve tekrar oranındaki düşüşün %73'ünü (−0,95 puan) tek başına sağladı. Diğer 28 modülün kokuya toplam etkisi −5.

## 4. Hafta 5 tur kuralı olsaydı (karşı-olgusal)

Her turda eski metrik kuralının sonucu `metric_rule` olarak kaydediliyor (#177). Bu kural uygulansaydı 56 turdan **12'si reddedilirdi**: 1. turda 9, 2. turda 3. Gerekçenin hepsi aynı: "smell_count önceki en iyiden kötü".

- 1. turda reddedilecekler: modül 17, 12, 18, 22, 25, 16, 6, 5, 13.
- 2. turda reddedilecekler: modül 27, 15, 3.

Modül 5 tek turluydu. Kural uygulansaydı pilot-im01'deki gibi değişmeden kalırdı. Diğer 8 modülde 2. tur, reddedilmiş bir 1. turun yerine başlangıç kodundan devam ederdi. Bu yüzden kuralın son koda etkisi bu kayıttan kesin hesaplanamaz.

Bu sonuç 30 Kasım kararını destekliyor: pilot-im01'de turların reddedilmesinin tek sebebi koku kuralıydı, burada da öyle olurdu.

## 5. Başarısızlık notu

im01'de başarısız deneme, reddedilen tur, gerileme, API değişikliği, yeniden deneme, ağ hatası ya da limit kesintisi **yok**. #193'ün yeniden deneme notu bu koşuda hiç kullanılmadı. Bu yüzden notun Iterative'de işe yarayıp yaramadığı henüz görülmedi (doğrulanmadı).

Başarısızlık sayılmayan ama izlenmesi gereken noktalar:

1. **2. tur kokuyu artırabiliyor ve artık geri alınmıyor.** Modül 27, 15 ve 3'te 2. tur kokuyu artırdı (+2, +1, +1) ve kodda kaldı. Bu, tur kabul kuralının metrik içermemesinin beklenen sonucu (30 Kasım kararı). Etkisi koşu sonundaki başarı kuralında görünüyor.
2. **Süre:** Iterative bir koşu yaklaşık 18 saat sürdü. Single'ın 4 geçerli koşusu (sm02–sm05) ortalama 4,7 saat. Fark ölçümden geliyor: her modülde iki tur ve stopper ayrı ayrı ölçülüyor. Claude süresi yakın (57 dk'ya karşı 44–46 dk).
3. **Tek koşu:** Desenin (1. tur belirleyici, 2. tur küçük) tekrarlanan koşularda da görülüp görülmeyeceği bilinmiyor.

## 6. Single'ın aralığıyla ilk bakış

ADR 006 ekine göre karşılaştırma betimsel: her yaklaşımın koşusu, Single'ın dört geçerli asıl koşusunun aralığıyla (sm02–sm05) karşılaştırılıyor.

| | im01 | Single sm02–sm05 (aralık) |
|---|---|---|
| Koku (son) | 341 | 325–352 |
| Süre | 17,9 sa | 4,6–5,1 sa |
| Maliyet | 15,43 $ | 12,60–13,04 $ |

Karşılaştırmanın kendisi İlay'ın istatistiğinde (`scripts/stats.py`) yapılacak.
