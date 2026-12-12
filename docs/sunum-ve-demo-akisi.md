# Sunum İskeleti (9 Slayt · 7 Dakika) ve Canlı Demo Akışı

> **Rubrik Dağılımı:** `00:00–01:30` (YBS) · `01:30–02:30` (HSD+YBS) · `02:30–06:00` (Canlı Demo — en az 3 dk) · `06:00–07:00` (YBS KPI & Kapanış) · `+ 3 dk Q&A`.

---

## 1. Slayt Planı (9 Slayt)

| Slayt | Süre | Konuşmacı | İçerik |
| --- | --- | --- | --- |
| **1. Kapak** | 15 sn | B | AUTODEFENSE — Senaryo 1 (Arka Hat): Kriz Anında Otonom Tedarik ve Alternatif Rota Karar Sistemi |
| **2. Kriz & As-Is Darboğazları** | 40 sn | B | `DIS-PORT-01` (12 gün liman kesintisi), `CMP-105` (3 gün, `60.000 $/gün` ceza) & `CMP-101` (4 gün, `45.000 $/gün` ceza). Manuel akışın 3 darboğazı (`36–48 saat` varsayım). |
| **3. To-Be Süreç & İki Katmanlı Yetki** | 35 sn | B | Mermaid To-Be akışı + Seviye 0/1/2 tablosu (`<= 50k $` & `risk <= 0,25` Otonom, `30 dk` geri alma, gerekçesiz override yasağı). |
| **4. Karar Motoru & Takas Mantığı** | 35 sn | A | Stok ömrü → gecikme cezası dahil maliyet + süre + risk normalizasyonu → split-order → 3 profil (`En Hızlı` / `En Ekonomik` / `Dengeli`) → `350.000 $` bütçe tavanında öncelikli kapsama kısma. |
| **5. Kural–Kod Bütünlüğü** | 25 sn | A + B | Tek doğruluk kaynağı `rules/rules.json` → kod değişmeden YBS eşiği değişir, her kararda `S-00..S-08` / `P-00..P-05` kural kodu ekranda görünür. |
| **6–7. CANLI DEMO (3+ dk)** | 3 dk 30 sn | A sürer, B anlatır | Başlangıç krizi + `TEST-1A` + `TEST-1B` + `TEST-1C` + Override & Denetim İzi (aşağıdaki senaryo). |
| **8. KPI Kartı ve İş Etkisi** | 40 sn | B | 5 canlı KPI (Kritik Tükenme hedef `<= %0` [350k bütçede `%66,7` → bütçe eğrisiyle takas], Karar Süresi `<= 15 dk`, Acil Maliyet Sapması [nakliye dahil] takas yorumu, Otonom Öneri Kabul Oranı `>= %85`, Otonom Sipariş Payı). |
| **9. Kapanış & Özet** | 20 sn | B | Neden çalışır & ölçeklenebilir: saf Python motor, tam açıklanabilirlik, sıfır gizli eşik, insan-döngüde güvenlik. |

---

## 2. 3 Dakikalık Canlı Demo Akışı (Elle Parametre Girmeden)

1. **Başlangıç Krizi (35 sn):**
   - Darboğaz tablosunda `CMP-105` (**3,0 gün**, KRİTİK) ve `CMP-101` (**4,0 gün**, KRİTİK) kırmızı görünür.
   - 3 plan yan yana (`En Hızlı`, `En Ekonomik`, `Dengeli`) ve her kartta **14G tahmini toplam kayıp (`harcama + 14G ceza`)** gösterilir: **`En Ekonomik`** (`339.180 $ + 501.000 $ = 840.180 $`), `Dengeli` (`927.570 $`) ve `En Hızlı` (`931.620 $`) planlarından daha düşük toplam kayıpla otomatik **⭐ Önerilen** seçilir ve varsayılan açılır (müdahalesiz `1.578.000 $` cezanın `1.077.000 $` kısmı önlenir).
   - Alt bölümde satır bazlı onay kuyruğu (`S-00` Otonom `CMP-102/SUP-04 = 17.813 $` + `S-03`/`S-04` Yönetici satırları) ve 5 KPI gösterilir.
2. **TEST-1A — Tüketim +%40 (35 sn):**
   - Tek tık buton: `CMP-101` ömrü `2,8 gün`, `CMP-105` `2,1 gün` olur; `En Ekonomik` **`1.253.485 $`** 14G tahmini toplam kayıpla (`337.100 $ + 916.385 $`) `Dengeli` (`1.308.250 $`) ve `En Hızlı` (`1.312.300 $`) önünde önerilen plan kalır.
   - Varsayılan `En Ekonomik` planda `CMP-105` için hızlı hava kargo (`SUP-02`, `40/40`) tam doygunluğa ulaştığından artan ihtiyaç `SUP-06`'ya (`12 → 24` adet) kayar; `Dengeli` seçilirse hem `CMP-101` (`45/45`) hem `CMP-105` (`40/40`) hava doygunluğu ve öne çekilen stok tükenme uyarısı görünür.
3. **TEST-1B — Kapasite & Rota Şoku (35 sn):**
   - Tek tık buton: `SUP-02/CMP-101` kapasitesi `20`'ye iner, `SUP-03` süresi `7` güne çıkar.
   - `En Ekonomik` **`797.190 $`** 14G tahmini toplam kayıpla (`341.190 $ + 456.000 $`) `Dengeli`/`En Hızlı` (`846.030 $`) önünde önerilir; `CMP-101` `SUP-06`'ya kayarken `CMP-105` 3 tedarikçiye (`SUP-04`, `SUP-02`, `SUP-06`) bölünür. *(İstenirse `Dengeli` seçilerek `CMP-101`'in doğrudan `SUP-02` [20] + `SUP-06` [52] split-order bölünmesi de gösterilebilir.)*
4. **TEST-1C — Otonomi Eşiği Daraltma (40 sn):**
   - **Önce plan seçicisinden `Dengeli` planını seç** *(varsayılan `En Ekonomik` planında tek otonom satır `CMP-102/SUP-04 = 17.813 $ <= 30.000 $` olduğu için `S-08` kümülatif kilidi `Dengeli` planında net görünür)*; ardından tek tık **`TEST-1C` (`50.000 $ → 30.000 $`)** butonuna bas.
   - Canlı `Dengeli` planında 2 otonom satırın (`CMP-101/SUP-03` = `19.320 $` ve `CMP-102/SUP-04` = `17.813 $`) toplamı `37.133 $ > 30.000 $` olduğundan `S-08` kuralıyla toplu otonom yürütme anında kilitlenir; Canlı Etki Paneli ve Onay Kuyruğunda her iki satır **🟢 Seviye 0 — Otonom** durumundan **🟡 Seviye 1 — Yönetici Onayı** durumuna geçer ve `Otonom Sipariş Payı` `%33,3 → %0,0` düşer.
5. **İnsan-Döngüde Override, Plan Kapısı & Denetim İzi (35 sn):**
   - Önce gerekçe boş bırakılarak "Manuel Override" denenir → sistem kural gereği reddeder (`override_requires_reason: true`).
   - Ardından gerekçe girilerek onay/override uygulanır (kapalı döngü önizleme + atomik onay veya `PLAN_KAPISI` + satır onayları) → `AuditLog` tablosuna işlenir, `Kriz Karar Süresi` ve `Otonom Öneri Kabul Oranı` KPI'ları anlık güncellenir.

---

## 3. Örnek Jüri Soru-Cevap Hazırlığı

- **Canlı Jüri Sorusu ("Otonomi eşiğini %20 düşürüp 50.000 → 40.000 $ yapın, birincil alternatifin teslim süresini +3 gün uzatın"):**
  - Kenar çubuğundan `JÜRİ: Otonomi 40.000 $ + SUP-02 +3 gün` butonuna basılır (veya `Otonom limit ($) = 40000` ve `SUP-02` teslim süresi `2 → 5 gün` yapılır).
  - Canlı ekranda: varsayılan **`En Ekonomik`** planda 14G tahmini toplam kayıp `719.300 $` (`346.300 $ + 373.000 $`) ile önerilen plan olur ve `CMP-105` yükü `SUP-02`'den (`40 → 0`) `SUP-06`'ya (`12 → 52`) kayar; `Dengeli` plan seçildiğinde ise (1) süresi uzayan `SUP-02`'nin gecikme cezası arttığı için `CMP-101` yükü `SUP-02`'den (`45 → 2` adet) `SUP-03`'e (`9 → 70` adet) kayar; (2) `CMP-101/SUP-03` (`19.320 $ → 115.700 $`) `S-03` ile **Otonom → Yönetici Onayı**'na yükselirken, `CMP-101/SUP-02` (`101.184 $ → 4.665 $`) **Yönetici → Otonom**'a iner; `CMP-103` ise 350.000 $ bütçe tavanında 7 güne kısıldığı için sipariş edilmez (tekil birim satır doğrulamasında `CMP-103/SUP-04 = 41.300 $` mal bedeli + nakliye payı `40.000 $` eşiğinde `S-03` ile Yönetici Onayı'na düşer).
- **"Acil Maliyet Sapması neden %18 hedefinin üstünde?"**
  - Deniz yolu kesintisinde hava/kara alternatifleri birim maliyette `%25–%80` daha pahalıdır; ancak önlenen günlük `45.000–60.000 $` stok tükenme cezası bu farkın katbekat üzerindedir. KPI bu takası şeffaf biçimde yöneticinin önüne koyar.
- **"Neden doğrusal programlama (PuLP/OR-Tools) yerine ağırlıklı skorlama + açgözlü bölme seçtiniz?"**
  - Jüriye ve operasyon yöneticisine her satırın skor kırılımını (`maliyet + süre + risk`) saniyeler içinde açıklayabilmek ve canlı What-If'te milisaniye tepki süresi almak için; kodda hiçbir kara kutu karar yoktur.
- **"Tedarikçi kesinti analizinde (ör. `SUP-02` devre dışı kaldığında) açık veya toplam kayıp neden azalabiliyor? Bu bir hata mı?"**
  - Hayır, bu iyileşme tedarikçiden vazgeçmenin faydalı olduğunu göstermez; sezgisel planlama motorunun bilinçli bir sınırlılığıdır. `allocate.py` her bileşeni kendi ağırlığına göre puanlar ve `350.000 $` bütçe tavanı aşıldığında `fit_budget` pahalı tedarikçiden ucuz tedarikçiye kaydırmak yerine düşük kritiklikten başlayarak kapsama gününü kısar. Örneğin `Dengeli` planda pahalı hava kargo (`SUP-02`, `+9.200 $` sabit nakliye) devre dışı kaldığında motor ucuz alternatiflere (`SUP-03`/`SUP-06`) mecbur kalır ve açılan bütçe boşluğuyla daha fazla gün kapsar (`262 → 216` adet). Sistem bu negatif farkı gizlemez, ekranda açıkça uyarır; öneri etiketinde de "üç plan arasında en düşük toplam kayıp" ölçütünü esas alır ve "en yüksek etkili tedarikçi" özetini yalnızca kötüleşme yaratan aktif tedarikçiler arasından seçer.
