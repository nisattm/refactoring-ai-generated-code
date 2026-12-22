# RefactorIt – arayüz denetimi (UI/UX)

#301 · Nisa · 22 Aralık 2026. Hocanın 21 Aralık geri bildirimi: arayüz, hocanın beğeneceği hale gelsin. Bütün ekranlar geniş (1280 px) ve dar ekranda açıldı, sorunlar aşağıda. Dar ekran tarayıcı bölmesinde 375 ve 390 px'te denendi; dosyadaki dar görüntüler 500 px, çünkü başsız Edge daha dar pencere açmıyor.

Görüntüler `main`'deki demo işlerinden alındı (`library_system.py`, `clinic.zip`, `inventory_project.zip`), bu PR'ın düzeltmeleriyle.

## Bulgular

| # | Ekran | Sorun | Durum |
|---|---|---|---|
| 1 | Sonuç, dar ekran | Diff satır içi görünüme geçince (yaklaşık 900 px altı) "Değişiklik n · Kabul · Reddet" kutusu silinen son satırın üstüne biniyordu (P4). Sebep: butonlar için açılan boş alan, Monaco'nun silinen satırlar alanından önce mi sonra mı geleceği belirsizdi; butonlar ise ilk yeni satırın hemen üstüne konuyordu. | Düzeltildi (`hunks.js`): boş alan aynı satırdaki silinen satırlardan önce gelir (`ordinal: 0`), butonlar bu alana, değişmeyen son satırın hemen altına konur. `library_system.py`'de 149 buton ölçüldü, hiçbiri silinen bir satıra binmiyor (düzeltmeden önce 47'nin 36'sı biniyordu). Yan yana görünümde iki taraf hâlâ hizalı. Kabul et / geri al çalışıyor. |
| 2 | Sonuç | Metrikler, testler, imza kontrolü ve süre, yaklaşık 670 px'lik diff'in altında kalıyordu; ilk ekranda iyileşme görünmüyordu. | Düzeltildi: modül kartında sıra metrikler → testler/imza/süre/maliyet → kod kokuları → diff. Karşılaştırmada "Ayrıntıyı göster" ve zip'te modül ayrıntısı aynı kartı kullanır. |
| 3 | Değerlendirme | Kod kokuları tablosunda kod ve kural sütunları bölünüyordu ("S1 / 1", "PLR200 / 4"). | Düzeltildi: bu iki sütun bölünmez. |
| 4 | Sonuç, zip | Değişiklikler tek tek kabul / ret edilemiyor: servis projenin modüllerinin orijinal kodunu göndermiyor, ekran yalnızca birleşik farkı gösteriyor. | Servis tarafı Işıl'da (#290). Alan gelince arayüz tek dosyadaki seçiciyi (`hunks.js`) modüller için de kullanacak. |
| 5 | Bütün ekranlar | Türkçe / İngilizce tutarlılığı. | İngilizcede 8 ekran (Kod, iki Değerlendirme, dört Sonuç, Geçmiş) tarandı; çevrilmeden kalan Türkçe metin bulunmadı. İlerleme ekranının metinleri #306'da İngilizce olarak denendi. |
| 6 | Geçmiş | Durum sütunu yalnızca işin durumunu ("bitti") gösteriyor; işin sonucu (kaç modül kabul edildi, metrikler) görünmüyor. | Öneri; servisin geçmiş listesinde sonuç özeti yok, ayrı iş. |
| 7 | Sonuç | Sistemin arka planda yaptıkları görünmüyordu. | #306: "Bu işte neler yapıldı" kartı, ilerleme adımlarının açıklamaları, metriklerin "i" notları. |

Kontrol edilen ve sorun olmayanlar:
- Her ekranda aynı başlık düzeni var: başlık, altında bilgi satırı, sağda eylemler.
- Adım çubuğu (Kod → Değerlendirme → İlerleme → Sonuç) bütün ekranlarda aynı.
- Boş durumlar yazıyla anlatılıyor ("Desteklenmeyen kod ölçülmez.", "Sonuçta modül yok.").
- Yükleniyor durumları da yazıyla anlatılıyor ("Değişiklikler hazırlanıyor…").
- 390 px'te sayfa yatay taşmıyor (ölçüldü: sayfa genişliği = pencere genişliği).

## Ekranlar

| Ekran | Geniş (1280 px) | Dar (500 px) |
|---|---|---|
| 1. Kod | ![](img/ui-audit/1-kod-wide.png) | ![](img/ui-audit/1-kod-narrow.png) |
| 2. Değerlendirme, tek dosya | ![](img/ui-audit/2-degerlendirme-wide.png) | ![](img/ui-audit/2-degerlendirme-narrow.png) |
| 2. Değerlendirme, zip | ![](img/ui-audit/2-degerlendirme-zip-wide.png) | ![](img/ui-audit/2-degerlendirme-zip-narrow.png) |
| 4. Sonuç, tek dosya | ![](img/ui-audit/4-sonuc-wide.png) | ![](img/ui-audit/4-sonuc-narrow.png) |
| 4. Sonuç, karşılaştırma | ![](img/ui-audit/4-sonuc-karsilastirma-wide.png) | ![](img/ui-audit/4-sonuc-karsilastirma-narrow.png) |
| 4. Sonuç, zip | ![](img/ui-audit/4-sonuc-zip-wide.png) | ![](img/ui-audit/4-sonuc-zip-narrow.png) |
| Geçmiş | ![](img/ui-audit/5-gecmis-wide.png) | ![](img/ui-audit/5-gecmis-narrow.png) |

İlerleme ekranı bir iş sürerken görünür; adresle açılmadığı için burada görüntüsü yok. Adım açıklamalarıyla hali #306'da.

Görüntüler yeniden alınabilir:

```powershell
& "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --headless=new --hide-scrollbars --window-size=1280,900 --virtual-time-budget=8000 --screenshot="$PWD\shot.png" "http://127.0.0.1:8000/?lang=tr#job=<job_id>"
```
