# Hafta 7 — Iterative modül modu pilotu (pilot-im01)

Hazırlayan: Fatima · Tarih: 29 Kasım 2026 · Kaynak: `run.json`, `runs.csv` ve her turun `compare/compare.json` dosyası

**Kod:** `ce03f54` (pilot kodu, modül 1–14, 6.449 SLOC). Taban ölçümü: `results/baseline/trial/pilot-ce03f54-v2`.
**Ayarlar:** `claude-sonnet-5-5`, effort `high`, Claude Code 2.1.308, hesap exp-1. Motor: main `ab39f55` (#169–#173 dahil, çalışma dosyaları LF).

## 1. Koşu

| | pilot-im01 (modül modu) | pilot-i01 (tek parça, Hafta 5) |
|---|---|---|
| Sonuç | **success**, geçerli | success, geçerli |
| Modüller | 9 geçti, 5 değişmedi, 0 atlandı | — |
| Claude çağrısı | 28 (modül başına 2) | 2 |
| Claude süresi | 1.341 s (22,3 dk) | 497 s |
| Toplam süre | 7.207 s (2 sa 0 dk) | 1.754 s (29 dk) |
| Pencere (başlangıç → bitiş) | %0 → %42 | %8 → %30 |
| Haftalık kullanım (son çağrı) | %19 | — |
| Çıktı tokenı | 218.113 | 86.215 |
| Maliyet (liste fiyatı) | 5,31 $ | 3,01 $ |
| Gerileme (feedback / held-out) | 0 / 0 | 0 / 0 |
| API değişikliği | yok | yok |

İşlenme sırası (en az bağımlı olandan): 9, 14, 10, 12, 7, 8, 3, 6, 11, 5, 4, 2, 13, 1. Hiçbir modülde stopper yeniden denemesi olmadı, 3. tur hiç kullanılmadı.

## 2. Metrikler (başlangıç → son kod)

| Metrik | Başlangıç | pilot-im01 | pilot-i01 (en iyi tur) |
|---|---|---|---|
| Ortalama CC | 2,6795 | 2,4113 ✅ | 2,4634 ✅ |
| Ortalama Cognitive | 1,8578 | 1,5285 ✅ | 1,6524 ✅ |
| MI (ağırlıklı) | 45,8653 | 52,2346 ✅ | 49,4185 ✅ |
| Tekrar (%) | 0,809 | 0,2199 ✅ | 0,7377 ✅ |
| Koku sayısı | 83 | 78 ✅ | 82 ✅ |

Modül modu bu pilotta beş metrikte de tek parça koşudan daha fazla iyileştirdi. Ama karşılığında 2,5 kat çıktı tokenı, 1,9 kat pencere puanı ve 4 kat süre harcadı. Her iki taraf da tek koşu olduğu için bu bir eğilim, istatistiksel sonuç değil (K5: yaklaşım başına 5 koşu).

## 3. Başarısızlık analizi: değişmeden kalan 5 modül

Modül 9, 12, 3, 5 ve 13'te iki tur da reddedildi ve modül başlangıç haline döndü (`no_change`). Ayrıca modül 2'nin 2. turu reddedildi (1. tur kaldı). Reddedilen 11 turun **hepsinde tek gerekçe** şu: "primary metrics not worse than the previous best: worse: smell_count". Hiçbirinde test gerilemesi, API değişikliği ya da ölçüm sorunu yok. Diğer dört ana metrik reddedilen turların hepsinde iyileşti; yalnızca modül 9'da tekrar ve MI "aynı" kaldı.

Koku artışının kaynağı **S03 (Uzun Parametre Listesi, Ruff PLR0913, 5+ parametre)**. Model uzun fonksiyonları (S01) yardımcı fonksiyonlara bölüyor ve yeni yardımcılar çok parametre alıyor:

| Modül | Koku (önceki en iyi → tur) | Değişen kokular | Yeni S03 örnekleri |
|---|---|---|---|
| 9 Search | 83 → 84 | S03 +1 | — |
| 12 Purchasing | 82 → 83 | S03 +2, S01 −1 | `_audit`, `_create_copies` |
| 3 Members | 82 → 85 | S03 +3 | `_record_member_event`, `_record_user_event`, `_sync_user_account` |
| 5 Loans and returns | 82 → 85 | S03 +4/−1 | `_audit`, `_charge`, `_ensure_copy_lendable`, `loan_list_stmt` |
| 2 Identity (2. tur) | 80 → 81 | S03 +3/−2, S07 +1, S01 −2 | `change_password`, `record_user_event`, `create_user` |
| 13 Audit, import, export | 80 → 81 | S03 +1/−1, S23 +7/−4, S01 −2 | `_check_unique` |

Modül 9 için önceki en iyi ölçüm yok (ilk modül), değerler başlangıca göre. Geçen modüllerde de S03 arttı (modül başına +1 ile +5). Orada S01'deki düşüş artışı dengelediği için turlar kabul edildi.

**2. tur 1. turu tekrarlıyor:** Modül 3'te 2. turun kodu 1. turla birebir aynı (`exp/iterative/pilot-im01/m03-a1-r1` ile `-r2` arasında diff boş). Diğer dört modülde fark 4–35 satır. Reddedilen turda test hatası olmadığı için `feedback.txt` boş, model yalnızca "değişikliğin geri alındı" cümlesini görüyor. Kurallara göre analizci çıktısı modele gösterilmiyor ve prompta kalite ipucu konmuyor, bu yüzden model nedenini bilmeden aynı değişikliği yeniden deniyor. Bu bir hata değil, kuralın sonucu.

**Daha önce de görüldü:** Hafta 5'te pilot-s01b aynı sebepten (S03 39 → 43, koku 83 → 84) `no_improvement` oldu (bkz. `../../pilot-ozeti.md`, bölüm 2).

**Karşılaştırmaya etkisi (ekip kararı gerekiyor):** Tur kabul kuralı yalnızca Iterative'de (ve Multi-Agent'ın Reviewer döngüsünde) işliyor. Modül modunda stopper metrikle durdurmuyor. Bu yüzden aynı değişiklikleri Single yapsa modül kodda kalırdı, Iterative'de ise geri alındı. Bu pilotta 5 modülün 1. tur değişiklikleri (20 dosya, +1.227 / −836 satır; önceki geçen etikete göre) yalnızca bu kural yüzünden kodda kalmadı. Asıl koşulardan önce iki seçenek var:
1. Kural aynen kalır. O zaman bu durum ADR'ye geçerliliğe tehdit olarak yazılır ve Iterative başarısızlık analizinin ana maddesi olur.
2. Kural değişir (örneğin tur kabulünde koku eşiği). Bu ADR 003'ü değiştirdiği için ekip kararı gerekir ve değişiklik motora asıl koşulardan önce girmelidir.

## 4. Kayıtla ilgili notlar

- `runs.csv`'deki `code_rounds`, `accepted_rounds`, `rejected_rounds` modül modunda yalnızca stopper ölçümlerini sayıyor (9 / 9 / 0). Modül içi turlar (26 tur, 11 red) `run.json` → `modules[].attempts[].rounds` altında. `measure_s` (1.735 s) de yalnızca stopper ve son ölçümü içeriyor, modül içi tur ölçümlerini içermiyor (toplam 7.207 s − Claude 1.341 s). İstatistik için tur sayıları `run.json`'dan alınmalı. Motorda düzeltilmesi gerekip gerekmediği doğrulanmadı.
- Pencere %0'dan başladı, 14 modül tek pencereye sığdı (%42). Son kodda 29 modül var. Kaç pencere gerekeceği bu pilottan doğrudan çıkmaz, doğrulanmadı. `--auto-resume` açık koşulmalı.

## 5. Asıl koşular için

- Başlangıç `v0-ai-baseline` (`3bd1412`), taban ölçümü `results/baseline/final/v0-ai-baseline-ct` (aynı kod SHA'sı, kontrol edildi).
- Asıl koşulardan önce kapanması gerekenler: koku kuralı kararı (bölüm 3) ve çökme sonrası devam düzeltmesi (`fix/resume-after-crash`; Iterative tur etiketleri silinmiyor).
