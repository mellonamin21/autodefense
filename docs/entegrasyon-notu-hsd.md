# Kişi A (HSD) ↔ Kişi B (YBS) Entegrasyon Notu

Bu not, `feat/ybs-kurallar` dalındaki YBS modüllerinin `hsd/iskelet` (`4f0c31b`) üzerindeki `app.py` ve karar motoruna **çakışmasız ve en hızlı şekilde** nasıl bağlanacağını özetler.

---

## 1. `rules/rules.json` Tam Uyumlu

Kişi B'nin güncellediği `rules/rules.json` dosyası, `engine/loader.py:load_rules()` fonksiyonunun beklediği 6 anahtarın tamamını (`auto_limit`, `manager_limit`, `max_risk_auto`, `max_risk_manager`, `max_overrun_pct`, `total_budget`) birebir korur ve üzerine YBS alanlarını (`critical_dos`, `warning_dos`, `override_requires_reason`, `auto_order_revert_window_minutes`, `criticality_weights`, `profiles`, `sla_minutes`, `kpi_targets`) ekler.

Mevcut `engine/loader.py` ve `tests/test_engine.py` değişiklik gerekmeden çalışır.

---

## 2. `app.py`'ye 2 Satırlık YBS Paneli Bağlantısı

`hsd/iskelet` ve `feat/ybs-kurallar` dalları `main` üzerinde birleştirildiğinde, `app.py` dosyasının en altına şu 2 satırı eklemek yeterlidir:

```python
from ui.ybs_views import render_ybs_dashboard

render_ybs_dashboard(p, state, rules)
```

Bu çağrı ekrana şu 3 eksik YBS bileşenini doğrudan ekler:
1. **Plan Kapısı (`P-00..P-04`) ve Kural Kodlu Satır Onay Kuyruğu (`S-00..S-05`):** Otonom / Yönetici / Kriz Masası sayaçları, SLA süreleri (`0 / 30 / 10 dk`) ve satır bazlı gerekçe tablosu.
2. **5 Canlı KPI Kartı:** Kritik Stok Tükenme Oranı, Kriz Karar Süresi, Acil Maliyet Sapması, Otonom Karar İsabeti ve Otonom Sipariş Payı.
3. **İnsan-Döngüde Onay, Gerekçeli Override ve 30 dk Otonom Geri Alma + CSV Denetim İzi (`AuditLog`).**

---

## 3. `4f0c31b` Sonrası Hizalama Notları

- **Harika hizalama:** `4f0c31b` ile HSD tarafı da **satır bazlı (`tedarikçi × bileşen`)** sipariş yetkisine ve ayrışan `En Ekonomik` planına geçti; bu YBS modeliyle birebir örtüşüyor.
- **Satır tutarı hizalandı:** Hem HSD üst tablosu (`plan["orders"]`) hem YBS onay kuyruğu (`engine/governance.py`, `ui/ybs_views.py`) satır tutarını **`Mal Bedeli + Orantılı Sabit Nakliye Payı = Toplam Tutar`** olarak birebir aynı hesaplar (ör. `CMP-101/SUP-02 = 100.759 $`, `CMP-102/SUP-03 = 42.900 $`). Böylece jüri sorusundaki `40.000 $` eşiğinde de `CMP-102/SUP-03` anında `Otonom → Yönetici Onayı` geçişi yapar.
- **Acil Maliyet Sapması açıklaması eklendi:** KPI kartının altında baz maliyetin kesintiye uğrayan deniz yolu fiyatı (`SUP-01`/`SUP-05`) olduğu ve ek prim karşılığında önlenen müdahalesiz stok tükenme cezası (`1.578.000 $ → 0 $`) canlı gösterilir.
- **2 küçük sağlamlaştırma önerisi (`hsd/iskelet` için):**
  1. `engine/allocate.py` içinde `if s.get("status") == "DISRUPTED": continue` filtresi eklenerek kesintili tedarikçilerin (`SUP-01`, `SUP-05`) olağan otomatik aday havuzuna girmesi engellenebilir.
  2. `app.py` kenar çubuğunda `rule_auto_limit` üst sınırının `rules["manager_limit"]` değerine bağlanması `auto_limit > manager_limit` tutarsızlığını önler.
