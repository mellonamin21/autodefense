# YBS Süreç Dönüşümü, Yetki Matrisi, KPI Kartı ve El Hesabı Doğrulama Paketi

> **Senaryo:** Senaryo 1 — Arka Hat: Kriz Anında Otonom Tedarik ve Alternatif Rota Karar Sistemi  
> **Tek Doğruluk Kaynağı:** Bu belgedeki tüm sayısal eşikler `rules/rules.json` ve `engine/governance.py` ile **%100 birebir eşleşir**.

---

## 1. As-Is → To-Be Süreç Dönüşümü

### 1.1 Mevcut Durum (As-Is) — Manuel ve Yavaş Satın Alma / Onay Akışı

```mermaid
flowchart LR
    A["Stok Düşüşü / Liman Kesintisi Bildirimi"] --> B["Manuel E-posta ve Telefon ile Teyit"]
    B --> C["Excel Üzerinde Teklif ve Kapasite Toplama"]
    C --> D["Çok Katmanlı Islak / Manuel Yönetici İmzası"]
    D --> E["Satın Alma Emri ve Sevkiyat"]
```

- **Mevcut Ortalama Karar Süresi (Varsayım):** `36 – 48 saat` *(senaryo başlangıç kıyas varsayımı)*.
- **Tespit Edilen 3 Temel Darboğaz:**
  1. **Geç Darboğaz Tespiti:** `CMP-105` (3,0 gün) ve `CMP-101` (4,0 gün) gibi kritik bileşenlerin stok tükenme tarihi dinamik olarak izlenmediği için müdahale geç başlar; günlük `45.000–60.000 $` tükenme cezası doğar.
  2. **Tek Tip Üst Onay Yükü:** Düşük tutarlı ve düşük riskli acil siparişlerde (ör. `CMP-103/SUP-04`, `41.300 $` mal bedeli / tekil nakliye dahil `43.700 $`, risk `0,08`) bile çok katmanlı manuel onay beklenir; kritik zaman kaybedilir.
  3. **Çok Kriterli Kıyas Eksikliği:** Alternatif tedarikçilerin birim maliyet, teslim süresi, kapasite limiti (`split-order` ihtiyacı) ve rota riski anlık kıyaslanamadığı için ya pahalı tek kaynak seçilir ya da kapasite açığı geç fark edilir.

### 1.2 Hedef Durum (To-Be) — Otonom Tetiklenen & İnsan-Döngüde (HITL) Akış

```mermaid
flowchart LR
    A["Anlık Veri & Darboğaz Tespiti (R-06)"] --> B["Karar Motoru: 3 Alternatif Plan & Split-Order"]
    B --> C{"İki Katmanlı Yetki Kontrolü (Satır + Plan Kapısı)"}
    C -- "Seviye 0: Tutar <= 50.000 $ & Risk <= 0,25" --> D["Otonom Sipariş + Denetim İzi (30 dk Geri Alma)"]
    C -- "Seviye 1: 50.001–250.000 $ veya Risk 0,26–0,55" --> E["Tedarik Yöneticisi Tek-Tık Onay / Gerekçeli Override (SLA <= 30 dk)"]
    C -- "Seviye 2: > 250.000 $ veya Risk > 0,55 veya Kritik Tükenme" --> F["Kriz Masası Eskalasyonu + 3 Plan Takası (SLA <= 10 dk)"]
```

- **Hedeflenen Ortalama Karar Süresi (Varsayım):** `< 15 dakika` *(sistem hesaplaması anlık; insan onayı SLA'sı Seviye 2 için `10 dk`, Seviye 1 için `<= 30 dk`)*.
- **Beklenen Operasyonel Kazanım:** Kritik bileşenlerde stok tükenme riskinin minimuma indirilmesi, düşük riskli/tutarlı kalemlerin anında otonom yürütülmesi ve tüm insan müdahalelerinin tam denetim iziyle (Audit Log) kayıt altına alınması.

---

## 2. Yetki ve Onay Matrisi (`rules/rules.json` ile Birebir)

Yetki iki katmanda (artı kümülatif koruma katmanında) değerlendirilir:
1. **Sipariş Satırı Katmanı (`S-00..S-05` + Kümülatif `S-06..S-08`):** Her tedarikçi-bileşen siparişi kendi tutarı, doğrudan `route_disruption_risk` değeri ve kritik tükenme durumuna göre değerlendirilir; ayrıca aynı tedarikçi (`S-06`), aynı bileşen bölünmüş sipariş (`S-07`) ve plan geneli kümülatif otonom taahhüt (`S-08`) sınırları denetlenir (`TEST-1C` burada anlık görünür).
2. **Plan Kapısı Katmanı (`P-00..P-05`):** Tüm plan toplamının `350.000 $` acil bütçe tavanına göre aşım yüzdesi, yönetici limiti (`250.000 $`) kontrolü (`P-05`), önlenemeyen kritik tükenme (`P-02`) ve kritik kapsama kısılması (`P-04`) değerlendirilir.

### 2.1 Yetki Seviyeleri ve SLA Tablosu

| Karar Seviyesi | Tutar Eşiği (`rules.json`) | Risk / Kritiklik Koşulu (`rules.json`) | Sistem Yetkisi | Onay Mercii | SLA | Denetim / İstisna Kuralı |
| --- | --- | --- | --- | --- | --- | --- |
| **Seviye 0 — Otonom** | `<= 50.000 $` (`auto_limit`) | `route_disruption_risk <= 0.25` (`max_risk_auto`) ve kritik tükenme yok | Otomatik aksiyon alır & `AuditLog`'a yazar | Sistem (Otonom) | `0 dk` (Anlık) | Yönetici **`30 dk`** içinde gerekçeli olarak geri alabilir (`revert_auto`) |
| **Seviye 1 — Yönetici Onayı** | `50.001 $ – 250.000 $` (`manager_limit`) | Risk `0.26 – 0.55` (`max_risk_manager`), kritik bileşende tükenme (`S-05`), bütçe aşımı `%0–%15` (`P-03`) veya kritik kapsama kısılması (`P-04`) | Öneri paketi sunar, onay bekler | Tedarik / Operasyon Yöneticisi | `<= 30 dk` | Onay / manuel override için **gerekçe zorunlu** (`override_requires_reason: true`) |
| **Seviye 2 — Kriz Masası** | `> 250.000 $` | Risk `> 0.55` (`S-02`), bütçe aşımı `> %15` (`P-01`) veya kritik bileşende önlenemeyen tükenme/eksik (`P-02`) | Acil eskalasyon + 3 karşılaştırmalı plan | Kriz Masası / Üst Komuta | `<= 10 dk` | Zorunlu gerekçe + kriz kayıt defteri (`AuditLog` CSV dışa aktarımı) |

### 2.2 Kodda Tetiklenen Kural Kimlikleri

| Kod | Katman | Koşul | Seviye |
| --- | --- | --- | --- |
| `R-06` | Darboğaz Alarmı | Stok ömrü `<= 5` gün → `KRİTİK`; `< 8` gün → `UYARI`; `>= 8` gün → `NORMAL` | Alarm |
| `S-00` | Sipariş Satırı | Tutar `<= 50.000 $`, risk `<= 0,25` ve kritik tükenme yok | 0 (Otonom) |
| `S-03` | Sipariş Satırı | `50.000 $ < tutar <= 250.000 $` | 1 (Yönetici) |
| `S-04` | Sipariş Satırı | `0,25 < route_disruption_risk <= 0,55` (ör. `SUP-06` = `0,31`) | 1 (Yönetici) |
| `S-05` | Sipariş Satırı | `CRITICAL` bileşende teslimat gecikmesi kaynaklı kapsama içi tükenme (`coverage_stockout_days > 0`) | 1 (Yönetici) |
| `S-01` | Sipariş Satırı | `tutar > 250.000 $` | 2 (Kriz Masası) |
| `S-02` | Sipariş Satırı | `route_disruption_risk > 0,55` (ör. kesintili tedarikçi manuel seçimi) | 2 (Kriz Masası) |
| `S-06` | Kümülatif Satır | Aynı tedarikçide >= 2 satırın kümülatif toplamı (sabit nakliye tek kez) `> 50.000 $` / `> 250.000 $` | 1 / 2 |
| `S-07` | Kümülatif Satır | Aynı bileşenin bölünmüş sipariş toplamı (`>= 2` satır) `> 50.000 $` / `> 250.000 $` | 1 / 2 |
| `S-08` | Kümülatif Otonom | Plandaki Seviye 0 otonom satırların toplamı `> auto_limit` (otonom yürütme kilitlenir) | 1 / 2 |
| `P-00` | Plan Kapısı | Toplam harcama `<= 350.000 $` ve `<= yönetici limiti (250.000 $)`, kritik tükenme ve kritik kısma yok | 0 (Otonom) |
| `P-03` | Plan Kapısı | Acil bütçe aşımı `%0 – %15` bandında | 1 (Yönetici) |
| `P-04` | Plan Kapısı | Bütçe kısıtı nedeniyle `CRITICAL` bileşen kapsama günü düşürüldü | 1 (Yönetici) |
| `P-01` | Plan Kapısı | Acil bütçe aşımı `> %15` | 2 (Kriz Masası) |
| `P-02` | Plan Kapısı | `CRITICAL` bileşende önlenemeyen tükenme veya karşılanamayan miktar | 2 (Kriz Masası) |
| `P-05` | Plan Kapısı | Plan toplam harcaması `> yönetici limiti (250.000 $)` | 2 (Kriz Masası) |

### 2.3 İstisna Yönetimi ve Denetim İzi (`engine/audit.py`)
- **Gerekçesiz Override Yasağı:** `override_requires_reason: true` kuralı gereği boş gerekçe ile sistem önerisi değiştirilemez (`ValueError`).
- **Otonom Geri Alma Penceresi:** Seviye 0 otonom siparişler yürütüldükten sonra **`30 dakika`** içinde gerekçe girilerek durdurulabilir (`revert_auto`); süre dolunca veya aynı sipariş ikinci kez geri alınmak istenirse sistem reddeder.
- **Denetim İzi Alanları:** Zaman damgası (UTC), İşlem (`TESPIT` / `OTONOM` / `ONAY` / `OVERRIDE` / `GERI_ALMA` / `RET` / `BEKLEME` / `ESKALASYON` / `SLA_IHLALI`), Aktör, Hedef (`CMP-xxx/SUP-yy` veya `PLAN_KAPISI`), Seviye, Detay ve Gerekçe.
- **Salt Okunur Karar Yardımcısı Ayrımı (`engine/help_engine.py`, `ui/help_views.py`):** İstemle çalışan deterministik Karar Yardımcısı yalnızca bilgi/açıklama üretir; karar vermez, yetki seviyesi düşürmez ve yardım sorguları `AuditLog`'a yazılmaz (`audit.py` yalnızca yukarıdaki operasyonel eylem türlerini kabul eder).

---

## 3. Operasyonel ve Yönetsel KPI Kartı (`engine/kpi.py`)

| # | KPI Adı | Kategori | Hesaplama Formülü | Hedef (`rules.json`) | Ekran Veri Kaynağı |
| --- | --- | --- | --- | --- | --- |
| 1 | **Kritik Stok Tükenme Oranı** | Operasyonel | `(Tükenme/eksik yaşayan CRITICAL bileşen / Toplam CRITICAL bileşen) × 100` | `<= %0` | Bileşen sonuç tablosu |
| 2 | **Kriz Karar Süresi** | Süreç | `Tüm zorunlu onaylar (satırlar + Plan Kapısı) tamamlandığında: Son onay zamanı − İlk kesinti tespit zamanı (dk)` | `<= 15 dk` | Denetim izi (`AuditLog`) |
| 3 | **Acil Maliyet Sapması** | Finansal | `((Acil plan toplam maliyeti [mal + sabit nakliye] − Baz mal bedeli) / Baz mal bedeli) × 100` | `<= %18` | Plan karşılaştırma & baz fiyat |
| 4 | **Otonom Öneri Kabul Oranı** | Yönetişim | `(Değiştirilmeden kabul edilen tekil öneri / Toplam tekil öneri) × 100` *(saha doğrulaması değil, öneri kabul oranıdır)* | `>= %85` | Denetim izi (`AuditLog`, tekilleştirilmiş) |
| 5 | **Otonom Sipariş Payı** | Yönetişim (Bilgi) | `(Seviye 0 satır sayısı / Toplam sipariş satırı) × 100` | Bilgi | Satır bazlı onay kuyruğu |

> **Acil Maliyet Sapması Takas Notu (Jüri İçin Şeffaflık):** Alternatif acil tedarikçiler (hava/kara/çoklu-mod), kesintiye uğrayan deniz yolu birincil tedarikçilerine göre `%25–%80` daha pahalıdır. Bu KPI kırmızı (`> %18`) çıktığında sistem bunu gizlemez; *"acil tedarik prim maliyeti vs. önlenen günlük 45.000–60.000 $ stok tükenme cezası"* takasını görünür kılar.

---

## 4. El Hesabı Doğrulama Tablosu (`data/senaryo-1-tedarik-verisi.json`)

### 4.1 Başlangıç Stok Ömrü, 14 Günlük Açık ve Baz Birim Maliyet

| Bileşen | Ad | Kritiklik | Stok | Günlük Tüketim | Stok Ömrü (Stok ÷ Tüketim) | R-06 Durumu | 14 Günlük Açık (`14 × tüketim − stok`) | Baz Birim Maliyet (Birincil / En Ucuz) | Günlük Tükenme Cezası |
| --- | --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: |
| `CMP-105` | Kriptolu Haberleşme Çipi | `CRITICAL` | 21 | 7 | **3,0 gün** | KRİTİK (`<= 5`) | **77 adet** | `1.700 $` (`SUP-05`) | `60.000 $` |
| `CMP-101` | Yüksek Hassasiyetli Optik Sensör Modülü | `CRITICAL` | 36 | 9 | **4,0 gün** | KRİTİK (`<= 5`) | **90 adet** | `1.200 $` (`SUP-01`) | `45.000 $` |
| `CMP-102` | Güç Kontrol ve Dağıtım Kartı | `CRITICAL` | 55 | 10 | **5,5 gün** | UYARI (`< 8`) | **85 adet** | `850 $` (`SUP-01`) | `38.000 $` |
| `CMP-103` | Zırhlı Konnektör ve Kablo Demeti | `HIGH` | 140 | 20 | **7,0 gün** | UYARI (`< 8`) | **140 adet** | `210 $` (`SUP-05`) | `18.000 $` |
| `CMP-104` | Termal Soğutma Bloğu | `MEDIUM` | 96 | 8 | **12,0 gün** | NORMAL (`>= 8`) | **16 adet** | `460 $` (`SUP-04`) | `9.500 $` |

### 4.2 Kritik Sipariş, 14G Tahmini Toplam Kayıp ve Stres Testi Doğrulamaları

1. **Bütçe Darboğazı (`350.000 $`) ve 14G Tahmini Toplam Kayıp (`harcama + 14G ceza`):** 5 bileşenin tamamını 14 güne çıkarmak aktif tedarikçilerle `492.710 $` (`En Ekonomik`), `532.060 $` (`Dengeli`) ve `538.810 $` (`En Hızlı`) tutar. `350.000 $` bütçe tavanı altında kapsama kısma (`P-04`) sonrası oluşan 14 günlük model tahmini toplam kayıplar:
   - **`En Ekonomik` (⭐ Önerilen):** `339.180 $` harcama + `501.000 $` 14G ceza = **`840.180 $`** (açık `244` adet, risk `0,16`)
   - **`Dengeli`:** `336.570 $` harcama + `591.000 $` 14G ceza = **`927.570 $`** (açık `262` adet, risk `0,13`)
   - **`En Hızlı`:** `340.620 $` harcama + `591.000 $` 14G ceza = **`931.620 $`** (açık `262` adet, risk `0,14`)
   - Öneri kuralı bütçe içinde kalan planları önceliklendirir; en düşük 14G tahmini toplam kayıplı (eşitlikte en düşük rota riskli) plan otomatik önerilir. *(Not: `engine/tradeoff.py` eylemsizlik net faydası, toplam kayıptan farklı olarak baz mal bedelini düşerek ek acil maliyet üzerinden hesaplanır.)*
2. **Bölünmüş Sipariş (Split-Order) Örneği:**
   - `CMP-101` (90 adet, 4 gün ömür): `SUP-02` (2 gün, kapasite 45, `2.150 $`) + `SUP-03` (4 gün, kapasite 70, `1.580 $`) bölünmesi gerekir.
   - `CMP-105` (77 adet, 3 gün ömür): 3 günden önce yetişen tek tedarikçi `SUP-02` (2 gün, kapasite 40); kalan miktar `SUP-04` (3 gün, kapasite 25) / `SUP-06` (5 gün, kapasite 70, risk `0,31` → `S-04` ile her zaman Yönetici Onayı) ile tamamlanır.
3. **Stres Testleri Beklenen Çıktılar:**
   - **TEST-1A (`CMP-101` tüketim `9 → 13`, `CMP-105` `7 → 10`):** Stok ömürleri `CMP-101 = 2,8 gün` (`36/13`), `CMP-105 = 2,1 gün` (`21/10`) olur; 2 günde yetişen tek kaynak `SUP-02` (hava kargo) öne çıkar.
   - **TEST-1B (`SUP-02/CMP-101` kapasite `45 → 20`, `SUP-03` süre `4 → 7` gün):** `CMP-101` için `SUP-02` tek başına yetmez; sistem otomatik bölünmüş siparişe geçer.
   - **TEST-1C (`auto_limit`: `50.000 → 30.000 $` veya jüri sorusu `40.000 $`):** Canlı `Dengeli (önerilen)` planında 2 otonom satırın (`CMP-101/SUP-03` = `19.320 $` ve `CMP-102/SUP-04` = `17.813 $`) toplamı `37.133 $ > 30.000 $` olduğu için `S-08` kuralıyla toplu otonom yürütme anında kilitlenir ve iki satır **Seviye 1 — Yönetici Onayı** statüsüne yükselir (`Otonom Sipariş Payı %33,3 → %0,0`). Birim satır doğrulamasında (`S-03`, sabit nakliye hariç mal bedeli örneği) ise `CMP-103/SUP-04` (`140 × 295 = 41.300 $`, tekil sabit nakliye dahil `43.700 $`, risk `0,08`) satırı `50.000 $`'da **Seviye 0 — Otonom (`S-00`)**, `40.000 $` ve `30.000 $`'da **Seviye 1 — Yönetici Onayı (`S-03`)** olur.
