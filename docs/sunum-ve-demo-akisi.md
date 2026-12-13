# Sunum İskeleti (9 Slayt · 7 Dakika) ve Canlı Demo Akışı

> **Rubrik Dağılımı:** `00:00–01:30` (YBS) · `01:30–02:30` (HSD+YBS) · `02:30–06:00` (Canlı Demo — en az 3 dk) · `06:00–07:00` (YBS KPI & Kapanış) · `+ 3 dk Q&A`.
> **Süre Bütçesi Notu:** Karar Yardımcısı'nı 7 dk sunum / 3 dk demo bütçesi içinde tutmak için yeni slayt eklenmedi; Slayt 2'den `5 sn` kısaltılıp Slayt 5'e aktarıldı (`25 → 30 sn`). Canlı demo akışında ise 1–4. adımlar `5–10 sn` sıkıştırılarak (`35/35/35/40/35` → `30/25/25/35/35 sn`) Karar Yardımcısı için `30 sn` ayrıldı (toplam `180 sn = 3 dk`).

---

## 1. Slayt Planı (9 Slayt · Toplam 7 dk 00 sn)

| Slayt | Süre | Konuşmacı | İçerik |
| --- | --- | --- | --- |
| **1. Kapak** | 15 sn | B | AUTODEFENSE — Senaryo 1 (Arka Hat): Kriz Anında Otonom Tedarik ve Alternatif Rota Karar Sistemi |
| **2. Kriz & As-Is Darboğazları** | 35 sn | B | `DIS-PORT-01` (12 gün liman kesintisi), `CMP-105` (3,0 gün, `60.000 $/gün` ceza) & `CMP-101` (4,0 gün, `45.000 $/gün` ceza). Manuel akışın 3 darboğazı (`36–48 saat` varsayım). |
| **3. To-Be Süreç & İki Katmanlı Yetki** | 35 sn | B | Mermaid To-Be akışı + Seviye 0/1/2 tablosu (`<= 50.000 $` & `risk <= 0,25` Otonom, `30 dk` geri alma, gerekçesiz override yasağı). |
| **4. Karar Motoru & Takas Mantığı** | 35 sn | A | Stok ömrü (`R-06`) → gecikme cezası dahil etkin maliyet + süre + risk normalizasyonu → split-order → 3 profil (`En Hızlı` / `En Ekonomik` / `Dengeli`) → `350.000 $` bütçe tavanında öncelikli kapsama kısma. |
| **5. Kural–Kod Bütünlüğü & Karar Yardımcısı** | 30 sn | A + B | Tek doğruluk kaynağı `rules/rules.json` → kod değişmeden YBS eşiği değişir, her kararda `S-00..S-08` / `P-00..P-05` / `R-06` kural kodu görünür. Deterministik **Karar Yardımcısı** (LLM değil, salt okunur danışman) Türkçe soruları doğrudan motor ve canlı eşiklerle yanıtlar; karar vermez, denetim izine yazmaz. |
| **6–7. CANLI DEMO (3 dk 30 sn)** | 3 dk 30 sn | A sürer, B anlatır | Başlangıç krizi + `TEST-1A` + `TEST-1B` + `TEST-1C` + Override/Denetim İzi + Karar Yardımcısı (`~30 sn`) (aşağıdaki senaryo). |
| **8. KPI Kartı ve İş Etkisi** | 40 sn | B | 5 canlı KPI (Kritik Tükenme hedef `<= %0` [350.000 $ bütçede `%66,7` → bütçe eğrisiyle takas], Karar Süresi `<= 15 dk`, Acil Maliyet Sapması `<= %18` [nakliye dahil] takas yorumu, Otonom Öneri Kabul Oranı `>= %85`, Otonom Sipariş Payı). |
| **9. Kapanış & Özet** | 20 sn | B | Neden çalışır & ölçeklenebilir: saf Python motor, tam açıklanabilirlik, sıfır gizli eşik, insan-döngüde güvenlik, deterministik Karar Yardımcısı. |

---

## 2. 3 Dakikalık Canlı Demo Akışı (Toplam 180 sn · Elle Parametre Girmeden)

> **Demo Öncesi Kontrol (sahneye çıkmadan 15 sn önce):**
> 1. Veri kaynağı: **Orijinal Veri** (`data/senaryo-1-tedarik-verisi.json`, 5 bileşen, 6 tedarikçi), **`Yoldaki sevkiyatı hesaba kat`: Kapalı**, seçili profil: **`En Ekonomik` (⭐ Önerilen)**.
> 2. Üst lacivert çubuktaki **`Senaryo`** seçicisinden **`TEST-1C: Otonomi eşiği 30.000 $`** seçeneğini seç:
>    - Sol kenar çubuğundaki `Otonom limit ($)` aracının `?` tooltip'inin güncel `30.000 $` eşiğini gösterdiğini doğrula (`S-00 (≤ 30.000 $)... S-03 / S-06 / S-07 / S-08 (> 30.000 $)...`).
>    - **Karar ve Tahsis** sekmesindeki Karar Yardımcısı'na `"S-03 nedir?"` yaz → yanıtın aynı canlı eşiği (`otonom limiti (30.000 $) aşıyor ama yönetici limitini (250.000 $) aşmıyor; Seviye 1 (Yönetici onayı)`) gösterdiğini doğrula.
> 3. Üst çubuktaki **`Senaryo`** seçicisinden **`Başlangıç krizi (varsayılan)`** seçerek demoya temiz başlangıç durumuyla başla.

1. **Başlangıç Krizi (30 sn):**
   - **Genel Bakış** sekmesinde 5 canlı KPI, R-06 stok ömrü grafiği ve darboğaz tablosunda `CMP-105` (**3,0 gün**, KRİTİK) ve `CMP-101` (**4,0 gün**, KRİTİK) kırmızı görünür.
   - **Planlar** sekmesinde 3 plan yan yana (`En Hızlı`, `En Ekonomik`, `Dengeli`) ve her kartta **14G tahmini toplam kayıp (`harcama + 14G ceza`)** gösterilir: **`En Ekonomik`** (`339.180 $ + 501.000 $ = 840.180 $`), `Dengeli` (`927.570 $`) ve `En Hızlı` (`931.620 $`) planlarından daha düşük toplam kayıpla otomatik **⭐ Önerilen** seçilir ve varsayılan açılır (müdahalesiz `1.578.000 $` cezanın `1.077.000 $` kısmı önlenir).
   - **Yönetişim (YBS)** sekmesinde As-Is → To-Be dönüşümü, canlı yetki matrisi ve satır bazlı onay kuyruğu (`S-00` Otonom `CMP-102/SUP-04 = 17.813 $` + `S-03`/`S-04` Yönetici satırları) gösterilir.
2. **TEST-1A — Tüketim +%40 (25 sn):**
   - Üst çubuktaki **`Senaryo`** seçicisinden **`TEST-1A: Tüketim +%40`** seç: `CMP-101` ömrü `2,8 gün`, `CMP-105` `2,1 gün` olur; `En Ekonomik` **`1.253.485 $`** 14G tahmini toplam kayıpla (`337.100 $ + 916.385 $`) `Dengeli` (`1.308.250 $`) ve `En Hızlı` (`1.312.300 $`) önünde önerilen plan kalır.
   - Varsayılan `En Ekonomik` planda `CMP-105` için hızlı hava kargo (`SUP-02`, `40/40`) tam doygunluğa ulaştığından artan ihtiyaç `SUP-06`'ya (`12 → 24` adet) kayar; `Dengeli` seçilirse **Analiz** sekmesinde hem `CMP-101` (`45/45`) hem `CMP-105` (`40/40`) hava doygunluğu ve öne çekilen stok tükenme uyarısı görünür.
3. **TEST-1B — Kapasite & Rota Şoku (25 sn):**
   - Üst çubuktaki **`Senaryo`** seçicisinden **`TEST-1B: Kapasite şoku`** seç: `SUP-02/CMP-101` kapasitesi `20`'ye iner, `SUP-03` süresi `7` güne çıkar.
   - `En Ekonomik` **`797.190 $`** 14G tahmini toplam kayıpla (`341.190 $ + 456.000 $`) `Dengeli`/`En Hızlı` (`846.030 $`) önünde önerilir; `CMP-101` `SUP-06`'ya kayarken `CMP-105` 3 tedarikçiye (`SUP-04`, `SUP-02`, `SUP-06`) bölünür. *(İstenirse `Dengeli` seçilerek **Karar ve Tahsis** sekmesinde `CMP-101`'in doğrudan `SUP-02` [20] + `SUP-06` [52] split-order bölünmesi de gösterilebilir.)*
4. **TEST-1C — Otonomi Eşiği Daraltma (35 sn):**
   - **Önce üst çubuktaki `Seçili plan` seçicisinden `Dengeli` planını seç** *(varsayılan `En Ekonomik` planında tek otonom satır `CMP-102/SUP-04 = 17.813 $ <= 30.000 $` olduğu için `S-08` kümülatif kilidi `Dengeli` planında net görünür)*; ardından üst çubuktaki **`Senaryo`** seçicisinden **`TEST-1C: Otonomi eşiği 30.000 $`** seç.
   - Canlı `Dengeli` planında 2 otonom satırın (`CMP-101/SUP-03` = `19.320 $` ve `CMP-102/SUP-04` = `17.813 $`) toplamı `37.133 $ > 30.000 $` olduğundan `S-08` kuralıyla toplu otonom yürütme anında kilitlenir; **Analiz** sekmesindeki Canlı Etki Paneli ve **Yönetişim (YBS)** sekmesindeki Onay Kuyruğunda her iki satır **🟢 Seviye 0 — Otonom** durumundan **🟡 Seviye 1 — Yönetici Onayı** durumuna geçer ve **Genel Bakış** sekmesinde `Otonom Sipariş Payı` `%33,3 → %0,0` düşer.
5. **İnsan-Döngüde Override, Plan Kapısı & Denetim İzi (35 sn):**
   - **Yönetişim (YBS)** veya **Karar Destek** sekmesinde önce gerekçe boş bırakılarak "Manuel Override" denenir → sistem kural gereği reddeder (`override_requires_reason: true`).
   - Ardından gerekçe girilerek onay/override uygulanır (kapalı döngü önizleme + atomik onay veya `PLAN_KAPISI` + satır onayları) → `AuditLog` tablosuna işlenir, `Kriz Karar Süresi` ve `Otonom Öneri Kabul Oranı` KPI'ları anlık güncellenir.
6. **Karar Yardımcısı — Salt Okunur İstem Akışı (30 sn):**
   - **Bağlam:** Üst çubuktaki **`Senaryo`** seçicisinden **`Başlangıç krizi (varsayılan)`** sonrası **Orijinal Veri**, seçili profil **`En Ekonomik` (⭐ Önerilen)**, **`Yoldaki sevkiyatı hesaba kat`: Kapalı**; **Karar ve Tahsis** sekmesi.
   - **a) `"neden Kriz Masası?"`** → Plan kapısı `Seviye 2 — Kriz Masası` (`SLA 10 dk`): `P-05` (`339.180 $ > 250.000 $`), `P-02` (`CMP-101, CMP-102`), `P-04` (`CMP-101, CMP-102`) ve kümülatif `S-06` (`SUP-04: 75.900 $`), `S-07` (`CMP-101: 119.415 $`, `CMP-105: 201.952 $`) + `S-03`/`S-04` gruplanarak gösterilir.
   - **b) `"bütçeyi %50 artırırsam ne olur?"`** → Mevcut (`350.000 $` bütçe, `339.180 $` harcama, `9` kritik stoksuz gün, `501.000 $` 14G ceza, `Seviye 2`) ile +%50 senaryosu (`525.000 $` bütçe, `492.710 $` harcama, `0` kritik stoksuz gün, `0 $` 14G ceza) karşılaştırılır; kritik tükenme sıfırlansa bile `492.710 $ > 250.000 $` (`P-05`) ve bütçe aşımı (`P-01`) nedeniyle plan düzeyi **hâlâ `Seviye 2 — Kriz Masası`** kalır.
   - **c) `"ne yapmalıyım?"`** → Bütçe eğrisine göre **+%30 artış** (bütçe `455.000 $`, harcama `449.950 $`) kritik stoksuz günü **`0` güne** indirir; plan düzeyi yine **`Seviye 2 — Kriz Masası`** olur ve kararın insanda olduğu vurgulanır.

### Anlatım İlkeleri ve Bilinen Sınırlar (Karar Yardımcısı)
- **Salt okunur danışman:** Yardımcı karar vermez; plan rakamlarını, onay kuyruğunu, `ApprovalWorkflow` durumunu ve `AuditLog`'u değiştirmez. Yardım sorguları `AuditLog`'a **yazılmaz**; gerçek kararlar yalnızca onay/override akışıyla kaydedilir.
- **LLM değil, deterministik yönlendirici:** `engine/help_engine.py` Türkçe metni normalleştirir, anahtar kelime ve varlık (`CMP-xxx`, `SUP-xxx`, kural kodu, yüzde, profil) çıkarıp mevcut saf Python motor fonksiyonlarını çağırır. Aynı girdi + aynı durum her zaman aynı yanıtı verir.
- **Yetki seviyesini düşürmez:** Seçeneklerin sayısal etkisini gösterir; bütçe artırımı kritik tükenmeyi sıfırlasa bile plan düzeyi `P-05`/`P-01` kuralları gereği `Seviye 2` kalabilir.
- **Bilinen sınırlar (gerçek istemlerle doğrulandı):**
  1. Anlaşılmayan istemde (`"hava nasıl"`) uydurma yapmaz; açık geri dönüş mesajı ve örnek sorular döner (`"İstemi anlayamadım. Şunları sorabilirsiniz: ..."`).
  2. Negatif yüzde (`"%-20"`, `"bütçeyi %-20 artırırsam"`) bütçe artış simülasyonunda açıklayıcı mesajla reddedilir.
  3. Aralık ifadesi (`"12-15% bütçe"`) regex tarafından `-15` olarak yakalanıp negatif yüzde uyarısına düşer.
  4. Çoklu niyetli cümlede (`"SUP-02 neden seçildi ve bütçe artarsa ne olur"`) öncelik/skor sırasına göre tek baskın niyeti yanıtlar (`SUP-02`).
  5. Anahtar kelime tabanlı olduğu için Türkçe ek/çekim ve eşanlamlı kapsamı sınırlıdır (ör. `"darboğazlar neler"`, `"maliyetler yüksek mi"`, `"kısıtlananlar hangileri"` geri dönüş mesajına düşer).

---

## 3. Jüri Soru-Cevap Hazırlığı (Doğrulanmış Yanıtlar ve Dayanaklar)

- **Canlı Jüri Sorusu ("Otonomi eşiğini %20 düşürüp 50.000 → 40.000 $ yapın, birincil alternatifin teslim süresini +3 gün uzatın"):**
  - Üst lacivert çubuktaki **`Senaryo`** seçicisinden `JÜRİ: Otonomi 40.000 $ + SUP-02 +3 gün` seçilir (veya kenar çubuğundan `Otonom limit ($) = 40000` ve `SUP-02` teslim süresi `2 → 5 gün` yapılır).
  - Canlı ekranda: varsayılan **`En Ekonomik`** planda 14G tahmini toplam kayıp `719.300 $` (`346.300 $ + 373.000 $`) ile önerilen plan olur ve `CMP-105` yükü `SUP-02`'den (`40 → 0`) `SUP-06`'ya (`12 → 52`) kayar; `Dengeli` plan seçildiğinde ise (1) süresi uzayan `SUP-02`'nin gecikme cezası arttığı için `CMP-101` yükü `SUP-02`'den (`45 → 2` adet) `SUP-03`'e (`9 → 70` adet) kayar; (2) `CMP-101/SUP-03` (`19.320 $ → 115.700 $`) `S-03` ile **Otonom → Yönetici Onayı**'na yükselirken, `CMP-101/SUP-02` (`101.184 $ → 4.665 $`) **Yönetici → Otonom**'a iner; `CMP-103` ise `350.000 $` bütçe tavanında 7 güne kısıldığı için sipariş edilmez (tekil birim satır doğrulamasında `CMP-103/SUP-04 = 41.300 $` mal bedeli + nakliye payı `40.000 $` eşiğinde `S-03` ile Yönetici Onayı'na düşer). *(Dayanak: `engine/whatif.py`, `tests/test_ybs.py`)*

- **"Bu bir LLM mi? Neden kullanmadınız?"**
  - Hayır, LLM değildir. Türkçe serbest metni normalleştirip anahtar kelime ve varlık (`CMP-xxx`, `SUP-xxx`, kural kodu, yüzde, profil) çıkararak mevcut motor fonksiyonlarını çağıran deterministik bir yönlendiricidir. `AGENTS.md §2` ücretli dış API'leri kapsam dışı bırakır; bu mimari sıfır halüsinasyon, tam tekrarlanabilirlik, çevrimdışı çalışma ve milisaniye tepki süresi sağlar. *(Dayanak: `engine/help_engine.py` import listesi — yalnızca Python standart kütüphanesi + `engine.*`; `AGENTS.md §2`; `tests/test_help_engine.py::test_deterministic`)*

- **"Yardımcı yanlış anlarsa ne olur?"**
  - Güvenli geri dönüşe geçer, asla sayı veya kural uydurmaz: örneğin `"hava nasıl"` sorusunda `"İstemi anlayamadım. Şunları sorabilirsiniz: ..."` yanıtını (`confidence = 0.0`) döner; geçersiz kural kodunda (`"P-99"`, `"R-07"`) tanımlı kod listesini gösterir; negatif yüzdede (`"%-20"`) kenar çubuğuna yönlendirir. Bilinen sınırlar (aralık ifadeleri `"12-15%"`, çoklu niyetli tek-cevap, kısıtlı çekim/eşanlamlı sözlüğü) açıkça dokümante edilmiştir ve kullanıcı hiçbir zaman yanlış bir aksiyon tetiklemez çünkü yardımcı salt okunurdur. *(Dayanak: `engine/help_engine.py` `_FALLBACK`, `tests/test_help_engine.py`)*

- **"Neden planların çoğu Seviye 2 çıkıyor?"**
  - Orijinal senaryo + 60 senaryo × 3 profil ölçümünde **160/183 plan** Seviye 2, **23/183 plan** Seviye 0 (`P-00`) çıkar (tetiklenen plan kuralları: `P-02` 160, `P-05` 155, `P-04` 141, `P-00` 23, `P-01` 2, `P-03` 1). Kriz senaryolarının Seviye 2'ye çıkmasının ana kaynağı bizim keyfi eşiğimiz değil, yarışma verisi `data/senaryo-1-tedarik-verisi.json` içindeki `governance_rules` değerleridir: orijinal acil bütçe `350.000 $` iken yönetici limiti `250.000 $` olarak verilmiştir (`3/3` baz plan ve `9/9` `TEST-1A/1B/1C` planı `P-05`/`P-02` ile Seviye 2).
  - **Sentetik ölçekleme ve satır düzeyi otonomi:** Sentetik taban veride (`2.600.000 $` bütçe) `manager_limit` orijinal `250/350` oranıyla `1.860.000 $`'a, sentetik `"Normal Durum"` kategorisinde (8 senaryo, bütçeler `3.070.000–3.690.000 $`) ise senaryo bütçesine ölçeklenmiştir. Böylece kriz olmayan `"Normal Durum"` senaryolarında planların **23/24'ü Seviye 0 (`P-00`)** olarak plan kapısından geçerken (yalnızca kritik tükenmeli `1/24` plan `P-02` ile Seviye 2), tüm kriz kategorileri Seviye 2 kalır; satır düzeyinde otonomi de önerilen (`En Ekonomik`) planlarda **148/349 satır (%42,4)**, 3 profil toplamında **438/1.019 satır (%43,0)** Seviye 0 (`S-00`) olarak çalışır. *(Dayanak: `data/senaryo-1-tedarik-verisi.json`, `scripts/generate_synthetic_data.py`, `data/synthetic/senaryo-1-genisletilmis.json`, `rules/rules.json`, `engine/governance.py`, `tests/test_synthetic.py`)*

- **"Yardım sorguları neden denetim izinde (`AuditLog`) yok?"**
  - `engine/audit.py` yalnızca operasyonel karar ve eskalasyon eylem türlerine (`TESPIT`, `OTONOM`, `ONAY`, `OVERRIDE`, `GERI_ALMA`, `RET`, `BEKLEME`, `ESKALASYON`, `SLA_IHLALI`) izin verir ve bu kayıtlar doğrudan KPI'ları (`Kriz Karar Süresi`, `Otonom Öneri Kabul Oranı`) besler. Karar Yardımcısı salt okunur bir bilgi danışmanıdır; sorgu geçmişi `st.session_state["help_history"]` içinde tutulur, `AuditLog` ve `ApprovalWorkflow` bozulmaz. *(Dayanak: `engine/audit.py`, `ui/help_views.py`, `tests/test_help_engine.py`)*

- **"Sayılar nereden geliyor? Ekrandaki açıklamalar güncel mi?"**
  - Tüm eşikler tek doğruluk kaynağı `rules/rules.json` (ve senaryo `governance_rules` / canlı kenar çubuğu yamaları) üzerinden `resolve_ybs_rules` ile okunur; plan/bütçe/stok sayıları doğrudan `engine/` fonksiyonlarından (`governance.py`, `inventory.py`, `tradeoff.py`, `plans.py`) üretilir. Hem Karar Yardımcısı yanıtları hem kenar çubuğu `help=` tooltip'leri (ör. `TEST-1C` ile `50.000 $ → 30.000 $`) canlı `st.session_state`/kurallardan anlık hesaplanır. *(Dayanak: `rules/rules.json`, `engine/ybs_rules.py`, `app.py`, `tests/test_help_engine.py::test_ui_dynamic_help_captions_reflect_live_rules_without_hardcoding`)*

- **"Sentetik veri neyi kanıtlar?"**
  - Ekranda ve indirilen CSV raporlarında zorunlu uyarı olarak gösterildiği gibi: *"Sentetik veri: test amaçlıdır, gerçek dünya doğruluğunu kanıtlamaz."* Amaç 40 bileşen, 20 tedarikçi, 219 yetkinlik çifti ve 60 senaryo üzerinde karar motorunun ölçeklenebilirliğini, kararlılığını ve arayüz performansını stres testinden geçirmektir. *(Dayanak: `engine/loader.py` `SYNTHETIC_NOTICE`, `scripts/generate_synthetic_data.py`, `tests/test_synthetic.py`)*

- **"Yardımcıyı nasıl test ettiniz?"**
  - Repo genelinde `pytest -q` ile **178 test** geçmektedir; bunların **40 testi** doğrudan `tests/test_help_engine.py` içindedir (16 kural kodunun tamamı `P-00..P-05` / `S-00..S-08` / `R-06`, Türkçe normalizasyon, varlık çıkarma, bütçe motoru sayısal eşitliği, determinizm, 60 senaryonun tamamı, boş plan/negatif yüzde/büyük yüzde/geçersiz kural kodu kenar durumları ve `AppTest` ile `TEST-1A/1B/1C`, sentetik mod, follow-up butonları, salt-okunurluk ile canlı tooltip senkronu). Git geçmişinde PR #22 incelemesinde `engine/help_engine.py`'de 4 hata (boş plan `IndexError`, `display_name` `KeyError`, `R-06` aktiflik mesajı, `include_transit` aktarımı), PR #23 hata analizinde ise `engine/help_engine.py`'de 4 kenar-durum hatası (negatif yüzde, >3 haneli yüzde kırpılması, `"tükendi"` çekimi, kural kodu benzeri yazımlar) ve `app.py`'de canlı tooltip senkronu tespit edilip regresyon testleriyle kapatılmıştır. *(Dayanak: `pytest -q`, `tests/test_help_engine.py`, `git log` PR #22 & PR #23)*

- **"Acil Maliyet Sapması neden %18 hedefinin üstünde?"**
  - Deniz yolu kesintisinde hava/kara alternatifleri birim maliyette `%25–%80` daha pahalıdır; ancak önlenen günlük `45.000–60.000 $` stok tükenme cezası bu farkın katbekat üzerindedir. KPI bu takası şeffaf biçimde yöneticinin önüne koyar. *(Dayanak: `engine/kpi.py`, `rules/rules.json`)*

- **"Neden doğrusal programlama (PuLP/OR-Tools) yerine ağırlıklı skorlama + açgözlü bölme seçtiniz?"**
  - Jüriye ve operasyon yöneticisine her satırın skor kırılımını (`maliyet + süre + risk`) saniyeler içinde açıklayabilmek ve canlı What-If'te milisaniye tepki süresi almak için; kodda hiçbir kara kutu karar yoktur. *(Dayanak: `engine/allocate.py`)*

- **"Tedarikçi kesinti analizinde (ör. `SUP-02` devre dışı kaldığında) açık veya toplam kayıp neden azalabiliyor? Bu bir hata mı?"**
  - Hayır, bu iyileşme tedarikçiden vazgeçmenin faydalı olduğunu göstermez; sezgisel planlama motorunun bilinçli bir sınırlılığıdır. `allocate.py` her bileşeni kendi ağırlığına göre puanlar ve `350.000 $` bütçe tavanı aşıldığında `fit_budget` pahalı tedarikçiden ucuz tedarikçiye kaydırmak yerine düşük kritiklikten başlayarak kapsama gününü kısar. Örneğin `Dengeli` planda pahalı hava kargo (`SUP-02`, `+9.200 $` sabit nakliye) devre dışı kaldığında motor ucuz alternatiflere (`SUP-03`/`SUP-06`) mecbur kalır ve açılan bütçe boşluğuyla daha fazla gün kapsar (`262 → 216` adet). Sistem bu negatif farkı gizlemez, ekranda açıkça uyarır; öneri etiketinde de "üç plan arasında en düşük toplam kayıp" ölçütünü esas alır ve "en yüksek etkili tedarikçi" özetini yalnızca kötüleşme yaratan aktif tedarikçiler arasından seçer. *(Dayanak: `engine/supplier_impact.py`, `tests/test_supplier_impact.py`)*
