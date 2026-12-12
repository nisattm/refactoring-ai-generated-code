# Token, maliyet ve süre karşılaştırması (Hafta 7)

Kaynak: `metrics/cost-log.csv` (main, 11 Aralık 2026). Satırlar `run_id`'ye göre toplandı.
Ana koşular: Single **sm02**, Iterative **im01**, Multi-Agent **mm03**. sm03–sm05, Single'ın koşudan koşuya değişim aralığı olarak verildi.

## Tablo

| Koşu | Çağrı | Geçersiz çağrı | Toplam girdi (M token) | Önbellekten okunan (%) | Çıktı (bin token) | Düşünme (bin token) | Ajan adımı | Alt ajan | Maliyet (USD) | Model süresi, `api_duration_s` (dk) |
|---|---|---|---|---|---|---|---|---|---|---|
| **sm02** | 29 | 0 | 22,74 | 92,8 | 399 | 56 | 1237 | 0 | 12,60 | 43,5 |
| sm03 | 29 | 0 | 21,11 | 91,9 | 428 | 64 | 1284 | 0 | 13,04 | 43,1 |
| sm04 | 29 | 0 | 21,69 | 92,5 | 431 | 62 | 1247 | 0 | 12,83 | 44,0 |
| sm05 | 29 | 0 | 21,08 | 92,0 | 402 | 59 | 1198 | 0 | 12,64 | 42,2 |
| **im01** | 58 | 0 | 27,78 | 93,0 | 512 | 67 | 1609 | 0 | 15,43 | 52,4 |
| **mm03** | 32 | 2 | 44,15 | 87,8 | 1413 | 352 | 483 | 69 | 33,16 | 142,9 |

**Single aralığı (sm02–sm05):** maliyet 12,60–13,04 USD (%3,5 fark), toplam girdi 21,1–22,7 M token, çıktı 399–431 bin token, model süresi 42,2–44,0 dk.

## sm02'ye göre oranlar

| | Maliyet | Toplam girdi | Çıktı | Düşünme | Model süresi |
|---|---|---|---|---|---|
| im01 / sm02 | 1,22× | 1,22× | 1,28× | 1,20× | 1,20× |
| mm03 / sm02 | 2,63× | 1,94× | 3,54× | 6,29× | 3,29× |

## Bulgular

1. **Single kararlı.** Dört koşu arasında maliyet farkı %3,5. Bu, im01 ve mm03 ile aradaki farkın koşudan koşuya değişimle açıklanamayacak kadar büyük olduğunu gösterir.
2. **Iterative, Single'dan yaklaşık %22 pahalı.** Çağrı sayısı iki katı (58'e karşı 29), ama her tur küçük bir düzeltme olduğu için maliyet ancak %22 arttı.
3. **Multi-Agent en pahalısı (2,6×).** Farkın büyük kısmı çıktı (3,5×) ve düşünme token'larından (6,3×) geliyor: 69 alt ajan açıldı ve her biri kendi çıktısını üretti. Önbellek oranı da en düşük (%87,8), çünkü her alt ajan yeni bir bağlamla başlıyor.
4. **Doğrulama, üretimden uzun sürüyor.** Single'da model yaklaşık 44 dk çalıştı, ama bir koşu yaklaşık 4,5 saat sürdü (ör. sm02: 04.15–08.50). Geri kalan süre modül testlerine ve metrik ölçümlerine gitti.

## Yorumlarken dikkat

- **USD gerçek ödeme değildir.** Koşular Pro abonelikle yapıldı. `usd`, aynı token'ların API fiyatıyla (`price_date` 2026-10-29) ne tutacağının tahminidir.
- **mm03'te 2 geçersiz çağrı var** (`valid=false`, ağ ya da limit kesintisi sonrası yeniden başlatılan denemeler). Tabloya dahil edildi, çünkü kotadan harcandılar. Çıkarılırsa mm03 değerleri biraz düşer.
- **Ajan adımı (`num_turns`) yalnızca ana ajanı sayar.** mm03'ün 483 adımı, 69 alt ajanın adımlarını içermez. Bu yüzden adım sayısı yaklaşımlar arasında karşılaştırılmamalı.
- **Iterative'de `api_duration_s` oturum içinde birikimli kaydedilir; toplam, her oturumun son değeriyle hesaplandı.** Bir modülün iki çağrısı aynı oturumda çalışır ve Claude Code API süresini oturum toplamı olarak verir; 2. satır 1. çağrının süresini tekrar içerir. Satırları doğrudan toplamak im01 için 95,8 dk verir; `session_id` başına son değer 52,4 dk (duvar saati 54,0 dk). Single ve Multi-Agent etkilenmez (her çağrı ayrı oturum).
- `duration_s` (duvar saati) mm03'te 540 dk; bu, alt ajanları bekleme süresini de içerir. Model süresi için `api_duration_s` kullanıldı.

## Yeniden üretme

```bash
python - <<'EOF'
import csv
from collections import defaultdict
want = ["sm02","sm03","sm04","sm05","im01","mm03"]
f = lambda x: float(x or 0)
t = defaultdict(lambda: defaultdict(float))
for r in csv.DictReader(open("metrics/cost-log.csv", encoding="utf-8")):
    k = r["run_id"]
    if k not in want: continue
    d = t[k]; d["calls"] += 1
    if r["valid"].lower() != "true": d["invalid"] += 1
    for c in ["total_input_tokens","cache_read_tokens","output_tokens","thinking_tokens","num_turns","subagents_spawned","usd","api_duration_s"]:
        d[c] += f(r[c])
for k in want:
    d = t[k]; print(k, dict(d))
EOF
```
