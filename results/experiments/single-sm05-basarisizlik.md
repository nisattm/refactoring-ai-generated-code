# Single başarısızlık analizi: sm05 (T-ILL-25-b)

Koşu: **sm05** (Single, repetition 4, yeni prompt, 6–7 Aralık 2026). Kayıtlar: `results/experiments/single/sm05/` (#209).
Sonuç: `outcome: failed — 1 test regression(s)`. Koşu **geçerli** (valid=true): altyapı hatası yok, tekrarlanmadı.

## Özet

29 modülün hepsi ilk denemede kabul edildi (feedback + modül testleri, regresyon 0). Final ölçümünde held-out testlerden **T-ILL-25-b** bozuldu.
Sebep, **m18 (Interlibrary loans)** adımında yapılan bir refactor'un yol açtığı **import gölgelemesi**: aynı adlı iki fonksiyondan yanlış olanı çağrıldı ve istek `TypeError` ile çöktü.

| Test kümesi | Sonuç |
|---|---|
| feedback | 905/905 geçti |
| held-out | 793/795 geçti; 2 başarısız (1 regresyon: T-ILL-25-b; diğeri `test_inventory`, başlangıç kodunda da başarısız olduğu için regresyon sayılmadı) |

## Ne oldu

`dataset/lms/generated/lms/ill/outgoing.py` (sm05 final):

```python
# satır 18 (değişmedi)
from lms.catalog.status import invalid_status, set_status
...
# satır 24 (m18'de eklendi)
from lms.ill.rules import OUTGOING_DAYS, invalid_status
```

Aynı ad iki kez import ediliyor. Python'da sonraki import öncekini ezer; dosyadaki her `invalid_status` artık `ill.rules`'taki fonksiyonu gösteriyor.

| | `catalog.status.invalid_status` | `ill.rules.invalid_status` (m18'de eklendi) |
|---|---|---|
| İmza | `(copy: Copy, action: str)` | `(status: str)` |
| Hata | `409 INVALID_COPY_STATUS` | `409 INVALID_ILL_STATUS` |

Ajan, dosyada dört kez tekrar eden `_invalid_status(outgoing)` yardımcısını `ill.rules.invalid_status(status)` olarak dışarı çıkardı (tekrarı azaltan, doğru yönde bir refactor). Dört çağrı yeni imzaya göre güncellendi. Ama `ship()` içindeki kopya durumu kontrolü **katalog** fonksiyonu için yazılmıştı ve değişmedi:

```python
# satır 94
raise invalid_status(copy, "shipping to a partner")
```

Bu çağrı iki argüman veriyor; gölgeleme yüzünden tek argüman bekleyen fonksiyona gidiyor.

## Kanıt

`results/experiments/single/sm05/final/tests/heldout.junit.xml`:

```
heldout.test_ill::test_t_ill_25_b
TypeError: invalid_status() takes 1 positional argument but 2 were given
```

Testin ilk adımı (başka kitaba ait kopyayı göndermek → `422`) geçti. Başarısız olan ikinci adım: ödünçteki kopyayı göndermek, beklenen `409 INVALID_COPY_STATUS`. İstek bunun yerine sunucu içinde `TypeError` ile çöktü.

## Neden modül aşamasında yakalanmadı

- T-ILL-25'in **a** (normal gönderim) ve **c** (`409 PARTNER_HAS_OVERDUE`) vakaları feedback testlerinde; **b** (hata vakası) yalnızca held-out'ta. Ajanın gördüğü hiçbir test, 94. satırdaki dala girmiyor.
- Modül testleri de bu dalı kapsamıyordu. Hata ancak final held-out ölçümünde ortaya çıktı.
- Değişiklik metrikleri iyileştirdi (tekrar azaldı); metrik tarafında hiçbir uyarı yoktu.

## Single aralığı içindeki yeri

sm02, sm03 ve sm04 aynı prompt ve aynı modül sırasıyla regresyonsuz bitti; bu hata yalnızca sm05'te görüldü. Yani bu belirli bir modülün her seferinde bozulduğunu değil, **koşudan koşuya değişen bir risk** olduğunu gösteriyor: aynı adımda ajan bazen güvenli, bazen güvensiz bir isim seçiyor.

## Çıkarımlar

1. **Testlerin kapsamadığı hata dalları, refactor'un en kırılgan yeri.** Davranışı koruma garantisi, ancak testlerin girdiği yollar için geçerli.
2. **Bu hata testsiz de yakalanabilirdi.** Statik bir kontrol, örneğin Ruff `F811` ("redefinition of unused name") ya da mypy'nin argüman sayısı uyarısı, modül aşamasında bunu bulurdu. Motor deney süresince dondurulduğu için eklenmedi; **gelecek çalışma** olarak önerilir (durdurucuya statik kontrol adımı).
3. **Held-out testlerin sona bırakılması işe yaradı.** Ajan bu testleri görmediği için onlara göre kod "uyduramadı"; hata gerçek bir genelleme başarısızlığı olarak ölçüldü.

## Yeniden üretme

```bash
cat results/experiments/single/sm05/final/failing.txt
git grep -n "invalid_status" exp/single/sm05/final -- dataset/lms/generated/lms/ill/outgoing.py
git grep -n -A3 "def invalid_status" exp/single/sm05/final -- dataset/lms/generated/lms/ill/rules.py dataset/lms/generated/lms/catalog/status.py
grep -o 'test_t_ill_25_b.\{0,200\}' results/experiments/single/sm05/final/tests/heldout.junit.xml
```
