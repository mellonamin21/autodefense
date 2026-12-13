# Senaryo 1 Uyum Analizi, Teknik/Mantık Denetimi ve Çözüm Raporu

> **Proje:** AUTODEFENSE — Senaryo 1 (Arka Hat): Kriz Anında Otonom Tedarik ve Alternatif Rota Karar Sistemi  
> **Denetlenen Repo:** `https://github.com/mellonamin21/autodefense`  
> **Anlık Görüntü Dalı:** `fix/denetim-ve-senaryo-tam-uyum` (`feat/karar-destek-motoru` üzerine — tarihsel denetim raporu; güncel arayüz 6 sekmeli açık kurumsal temaya geçmiştir)  
> **O Dönemki Doğrulama:** `pytest -v` → **61/61 test geçti (10,27 sn)**

---

## 1. Senaryo 1 Uyum Değerlendirmesi (Madde Madde)

| Senaryo Bölümü | İstenen Gereksinim | Denetim Öncesi | Düzeltme Sonrası | Açıklama |
| --- | --- | :---: | :---: | --- |
| **1–2. Kriz & Darboğaz Tespiti** | Stok ömrü (DoS), kritik eşik uyarısı, tükenme riski | %75 | **%100** | `engine/insights.py` (tükenme tarihi, güvenlik stoğu, 0–100 tükenme riski) ve `ui/hsd_views.py` (`render_bottleneck_alerts`) `app.py`'ye bağlandı. |
| **2. Alternatif Senaryo & Split-Order** | Tekli/bölünmüş sipariş, 3 karşılaştırmalı plan | %85 | **%100** | 3 profil (`En Hızlı`, `En Ekonomik`, `Dengeli`), otomatik split-order + bileşen bazlı alternatif kıyas tablosu ve balon grafiği (`render_alternatives`) canlı arayüze eklendi. |
| **3. Operasyonel Kısıtlar & Parametreler** | 3–5 bileşen, 4–6 tedarikçi, çoklu mod, 50k/250k eşikleri | %100 | **%100** | 5 orijinal + 40 sentetik bileşen, 6 orijinal + 20 sentetik tedarikçi (SEA/ROAD/AIR/MULTIMODAL), `rules/rules.json` tek doğruluk kaynağı. |
| **4. Girdi Veri Sözleşmesi (JSON)** | Minimal alanlarla çalışma ve tip güvenliği | %85 | **%100** | `engine/inventory.py` minimal `governance_rules` ile uyumlu hâle getirildi; `engine/loader.py` yinelenen ID, `safety_stock`, `criticality_level` ve `in_transit_delayed` doğrulamaları eklendi. |
| **5. HSD — Canlı Simülasyon & Projeksiyon** | Anlık güncelleme, stok grafiği, neden/yetki gösterimi | %70 | **%100** | `render_projection` (müdahalesiz vs. plan + güvenlik stoğu) ve `render_live_impact` (rota/yetki değişimi, hızlı rota doygunluğu, karar paketleri) `app.py`'ye bağlandı; `fit_budget` artımlı optimizasyonla **~10x** hızlandı. |
| **5. YBS — As-Is → To-Be & Yetki Matrisi** | Süreç dönüşüm şeması, canlı tetiklenen yetki matrisi | %50 (yalnızca `docs/`) | **%100** | `ui/process_views.py` `app.py`'ye bağlandı; boş planda çökme hatası giderildi, Plan Kapısı canlı vurgusu ve koyu tema kontrastı eklendi. |
| **5. YBS — İstisna, Override, Audit & KPI** | Gerekçeli override, 30 dk geri alma, 5 KPI, CSV log | %80 | **%100** | `PLAN_KAPISI` onay akışı eklenerek `Kriz Karar Süresi` KPI kilitlenmesi çözüldü; kapalı döngü override/kısmi yeniden planlama tüm panellerle senkronize edildi. |
| **6. Zorunlu 3 Canlı Demo Stres Testi** | `TEST-1A` (+%40), `TEST-1B` (kapasite), `TEST-1C` (eşik) | %85 | **%100** | `TEST-1A` uyarı öne çekme + hava doygunluk açıklaması, `TEST-1B` split-order, `TEST-1C` (`S-08`) canlı yetki geçişi ve `Otonom Sipariş Payı %33,3 → %0,0` düşüşü görünür kılındı. |
| **7. Bonus Kapsam (10–20. Saat)** | Split-order, 350k$ portföy, override, audit log + fazlası | %95 | **%100** | Ek olarak bütçe-tükenme eğrisi, karşı-olgusal kök neden ayrıştırması, deterministik SLA/eskalasyon ve karar son saati analizi bütünleştirildi. |

---

## 2. Güçlü Yönler

1. **Temiz Katman Ayrımı (`engine/` ↔ `ui/`):** Karar ve yönetişim motoru tamamen saf Python standart kütüphanesiyle yazılmış; `test_engine_purity_no_ui_or_lp_solvers` ile AST düzeyinde doğrulanıyor.
2. **Tek Doğruluk Kaynağı (`rules/rules.json`):** Bütçe, risk, stok ömrü, aşım yüzdesi, profil ağırlıkları, SLA ve KPI hedefleri tek dosyadan yönetiliyor.
3. **İki Katmanlı + Kümülatif Yetki Yönetişimi (`P-00..P-05`, `S-00..S-08`):** Satır bazlı sınırların yanı sıra aynı tedarikçi (`S-06`), aynı bileşen bölünmüş sipariş (`S-07`) ve plan geneli otonom taahhüt (`S-08`) korumaları ile bölünerek eşik aşımı (threshold evasion) engelleniyor.
4. **Senaryo Ötesi İleri Karar Destek Yetkinlikleri:** Kapalı döngü override önizleme/atomik onay, satır bazlı kısmi onay/ret ve yeniden planlama, bütçe-tükenme ödünleşim eğrisi, karşı-olgusal kök neden ayrıştırması, eylemsizlik maliyeti, deterministik SLA/eskalasyon ve karar son saati analizi.
5. **Ölçeklenebilirlik ve Test Disiplini:** 40 bileşen / 20 tedarikçi / 60 senaryoluk deterministik sentetik test seti (`SEED=42`) ve 61 otomatik birim/arayüz (`AppTest`) testi.

---

## 3. Tespit Edilen Eksiklikler, Teknik/Mantık Hataları ve Uygulanan Çözümler

### A. Kritik Arayüz ve Entegrasyon Hataları
1. **Bağlanmamış Senaryo Görünümleri (`app.py`):** `engine/insights.py`, `ui/hsd_views.py` ve `ui/process_views.py` PR #8 ile eklenmiş ancak `app.py`'ye hiç bağlanmamıştı (As-Is → To-Be şeması, canlı yetki matrisi, stok tükenme riski, alternatif kıyası, stok projeksiyonu ekranda görünmüyordu). → **Çözüm:** Tüm görünümler `app.py`'ye bağlandı; darboğaz tablosu `enrich_components` ile zenginleştirildi.
2. **`Kriz Karar Süresi` KPI Kilitlenmesi (`engine/kpi.py`, `ui/ybs_views.py`):** (a) `kpi.py` tüm zorunlu onaylarda `PLAN_KAPISI` onayı ararken arayüzde `PLAN_KAPISI` seçeneği yoktu. (b) `kpi.py` `cumulative_level` kullanırken `ybs_views.py` `level` ile `OTONOM` yürütüyordu; bu da `Kriz Karar Süresi` KPI'ını kalıcı `None` bırakıyordu. → **Çözüm:** `ybs_views.py`'ye `PLAN_KAPISI` hedefi eklendi; `kpi.py`'de `auto_targets`, `human_targets` ve `Otonom Sipariş Payı` `auto_total_allowed` (`S-08`) ile tek tanıma hizalandı.
3. **Boş Planda Çökme (`ui/process_views.py:113`):** `float(gov['lines'] and sum(...))` ifadesi `gov['lines'] == []` (sıfır kapasite senaryosu `SYN-SCEN-057`) durumunda `float([])` ile `TypeError` fırlatıyordu. → **Çözüm:** `sum((float(i["amount"]) for i in gov.get("lines", [])), 0.0)` ile güvenli hâle getirildi; koyu tema kontrastı (`color: #111111`) ve `Plan Kapısı` canlı vurgusu eklendi.
4. **Kapalı Döngü Override/Replan Panel Kopukluğu (`app.py`, `ui/decision_views.py`):** `decision_views.py`'de uygulanan override veya kısmi yeniden planlama üstteki plan tablolarına ve YBS KPI'larına yansımıyordu; ayrıca `ds_*` anahtarları `reset_all()` içinde temizlenmiyordu ve `plan_sig` yetki eşiklerini içermiyordu. → **Çözüm:** `PlanSession` `app.py` düzeyine taşındı, tam imza (`lines` + kurallar + `include_transit`) kullanıldı ve `"Motor Planına Dön"` butonu eklendi.
5. **Toplu Otonom Butonu Çift Tıklama Çökmesi (`ui/ybs_views.py`):** `ybs_batch_auto` butonu `try/except` koruması ve önceden yürütülen satır filtresi olmadan `log.auto_execute` çağırıyordu. → **Çözüm:** Yalnızca bekleyen Seviye 0 satırlar hedeflendi ve `ValueError` koruması eklendi.
6. **Canlı Jüri Özeti ve Etiket Tutarsızlıkları (`app.py`, `ui/ybs_views.py`, `ui/process_views.py`, `ui/hsd_views.py`):**
   - `app.py` kaydırıcı etiketi `"Maks. bütçe aşımı % (otonom)"` yerine `"Maks. bütçe aşımı % (Yönetici → Kriz eşiği)"` yapıldı.
   - `app.py` alt notu `En Ekonomik` seçildiğinde artık dinamik olarak `"gecikme cezası hariç saf birim maliyettir"` gösteriyor.
   - `ybs_views.py` Canlı Jüri Özeti `effective_lines` kullanarak `TEST-1C` (`S-08`) yetki geçişlerini raporluyor; Acil Maliyet Sapması açıklaması sabit nakliye dahil olarak `kpi.py` ve `tradeoff.py` ile hizalandı.
   - `hsd_views.py` Plotly `marker.color` liste formatına (`[a["route_risk"]]`) çevrildi, aynı gün varış etiketleri gruplandı, `inf` koruması eklendi.
   - `app.py` kenar çubuğu kaydırıcı üst sınırları dinamik yapıldı; `decision_views.py` override widget anahtarları seçili satıra (`sel_key`) bağlandı.

### B. Motor Mimarisi, Mantık ve Performans Hataları
7. **Performans Darboğazı (`engine/allocate.py:fit_budget`):** Bütçe kısma döngüsü her `-1 gün` adımında tüm bileşenleri (sentetik veride 40 bileşen) baştan değerlendiriyordu; 52 test `91,45 sn` sürüyordu. → **Çözüm:** Her iterasyonda yalnızca kapsaması eksilen tek bileşeni güncelleyen artımlı `fit_budget` uygulandı (matematiksel olarak birebir eşdeğer, test süresi `91,45 sn → 10,27 sn`, **~10x hız artışı**).
8. **Kök Neden Yanlış Pozitifi (`engine/tradeoff.py`):** `En Ekonomik` profilinde sınırsız bütçeyle dahi `cf_budget_fast` kıyasının `budget_helped` içine karışması nedeniyle yanlışlıkla `"BÜTÇE KISITI"` etiketi ve `"0.23 -> 0.23 gün"` çelişkili mesajı üretiliyordu. → **Çözüm:** `CAUSE_PROFILE = "PROFİL / HIZ TERCİHİ"` ayrıldı; `budget_helped` yalnızca aynı profilde bütçe kaldırmayla sınırlandı; sıfır aktif kapasiteli bileşenler `CAUSE_CAPACITY` olarak sınıflandırıldı.
9. **SLA / AuditLog Senkronizasyon Eksikliği (`engine/workflow.py`, `ui/decision_views.py`):** `ybs_views.py` üzerinden onaylanan siparişler `ApprovalWorkflow`'a aktarılmadığı için saat ilerletildiğinde onaylı siparişlere sahte `SLA_IHLALI` / `ESKALASYON` yazılabiliyordu. → **Çözüm:** `ApprovalWorkflow.sync_from_audit_log(log)` eklendi, ortak `_sim_now()` saati kullanıldı ve `"Saati Sıfırla"` butonu eklendi.
10. **Override Yetki Düşürme Koruması & `En Ekonomik` Tutarlılığı (`engine/override.py`, `engine/replan.py`):** `commit_override` yetki kontrolü `max(effective_level_before, effective_level_after)` seviyesine çıkarıldı; `use_penalty` profil konfigürasyonundan okundu; `unconstrained_spend` korundu; `commit_partial_replan`'a bayat önizleme (`_plan_sig`) koruması ve 2. tur önceden onaylı satırların tekrar onay çökmesini önleme eklendi.
11. **Kural/Şema/Metin Tutarlılığı (`engine/authority.py`, `engine/inventory.py`, `engine/loader.py`, `engine/insights.py`, `engine/deadline.py`, `docs/`):** `_EPS = 1e-9` sınır koruması, minimal PDF JSON uyumu, yinelenen ID ve `safety_stock` doğrulaması, `route_shifts` `"2.8 → 2.8 gün"` yuvarlama gürültüsü giderimi ve `docs/` dokümanlarının `P-05`, `S-06..S-08` ve `TEST-1C` canlı akışıyla hizalanması tamamlandı.
