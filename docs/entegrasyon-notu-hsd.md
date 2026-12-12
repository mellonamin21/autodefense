# Kişi A (HSD) ↔ Kişi B (YBS) Entegrasyon Notu

Bu not, `feat/ybs-kurallar` dalındaki YBS modüllerinin `hsd/iskelet` üzerindeki `app.py` ve karar motoruna **çakışmasız ve en hızlı şekilde** nasıl bağlanacağını özetler.

---

## 1. `rules/rules.json` Tam Uyumlu

Kişi B'nin güncellediği `rules/rules.json` dosyası, `engine/loader.py:load_rules()` fonksiyonunun beklediği 6 anahtarın tamamını (`auto_limit`, `manager_limit`, `max_risk_auto`, `max_risk_manager`, `max_overrun_pct`, `total_budget`) birebir korur ve üzerine YBS alanlarını (`critical_dos`, `warning_dos`, `override_requires_reason`, `auto_order_revert_window_minutes`, `criticality_weights`, `profiles`, `sla_minutes`, `kpi_targets`) ekler.

Dolayısıyla mevcut `engine/loader.py` ve `tests/test_engine.py` değişiklik gerekmeden çalışmaya devam eder.

---

## 2. `app.py`'ye 2 Satırlık YBS Paneli Bağlantısı

`hsd/iskelet` ve `feat/ybs-kurallar` dalları `main` üzerinde birleştirildiğinde, `app.py` dosyasının en altına şu 2 satırı eklemek yeterlidir:

```python
from ui.ybs_views import render_ybs_dashboard

render_ybs_dashboard(p, state, rules)
```

Bu tek çağrı ekrana şunları ekler:
1. **Plan Kapısı (`P-00..P-04`) ve Satır Bazlı Onay Kuyruğu (`S-00..S-05`):** Otonom / Yönetici / Kriz Masası sayaçları ve satır bazlı gerekçe tablosu.
2. **5 Canlı KPI Kartı:** Kritik Stok Tükenme Oranı, Kriz Karar Süresi, Acil Maliyet Sapması, Otonom Karar İsabeti ve Otonom Sipariş Payı.
3. **İnsan-Döngüde Onay / Gerekçeli Override / 30 dk Geri Alma Formu + CSV İndirilebilir Denetim İzi.**

---

## 3. `hsd/iskelet` İncelemesinde Tespit Edilen 2 Küçük İyileştirme (Jüri Puanı İçin Önemli)

1. **`DISRUPTED` tedarikçi filtresi (`engine/allocate.py`):**
   - `allocate_component()` içinde şu an `status == "DISRUPTED"` filtresi yok (`SUP-01` ve `SUP-05` aday havuzuna girebiliyor).
   - Öneri: Döngü başına `if s.get("status") == "DISRUPTED": continue` eklenirse kesintili deniz yolu tedarikçileri asla otomatik plana sızmaz.
2. **`TEST-1C` ekran görünürlüğü (canlı entegrasyon bulgusu):**
   - `hsd/iskelet` üzerindeki `Dengeli (önerilen)` planı gerçek veriyle çalıştırıldığında `340.100 $` harcama ve 6 satır üretir: `CMP-102/SUP-02` (`21.300 $`, risk `0,12` → **🟢 Otonom**), `CMP-105/SUP-06` (`24.600 $`, risk `0,31` → **🟡 Yönetici `S-04`**) ve 4 adet `> 50.000 $` satır (`56.250–104.000 $` → **🟡 Yönetici `S-03`**).
   - `CMP-103` bütçe kısıtı nedeniyle `7` güne kısıldığı için (`need = 0`), `30.000–50.000 $` bandında düşük riskli satır kalmamıştır; bu nedenle `TEST-1C`'de (`30.000 $`) satır geçişi göstermek için ya bütçe kısıtında `CMP-103` kısmi korunmalı (ör. `41.300 $` satırı) ya da `En Ekonomik` / `20.000 $` eşiği demo provasında test edilmelidir.
   - `render_ybs_dashboard(p, state, rules)` eklendiğinde satır bazlı onay kuyruğu ve `S-00..S-05` gerekçeleri anlık olarak ekranda görünür.
3. **Kaydırıcı güvenliği (`app.py`):**
   - `auto_limit > manager_limit` durumunu önlemek için `rule_auto_limit` üst sınırının `rules["manager_limit"]` değerine bağlanması önerilir.
