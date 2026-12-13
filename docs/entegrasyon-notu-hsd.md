# Kişi A (HSD) ↔ Kişi B (YBS) Entegrasyon Notu

> **Durum Notu:** Bu belge `hsd/iskelet` → `main` birleştirme sürecinin tarihsel entegrasyon notudur; 6 sekmeli kurumsal arayüzde YBS bileşenleri `Genel Bakış` (`render_kpi_cards`, `render_stock_life_section`) ve `Yönetişim (YBS)` (`render_process_transformation`, `render_ybs_dashboard`) sekmelerine bütünleştirilmiştir.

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
1. **Plan Kapısı (`P-00..P-05`) ve Kural Kodlu Satır Onay Kuyruğu (`S-00..S-08`):** Otonom / Yönetici / Kriz Masası sayaçları, SLA süreleri (`0 / 30 / 10 dk`) ve satır bazlı gerekçe tablosu.
2. **5 Canlı KPI Kartı:** Kritik Stok Tükenme Oranı, Kriz Karar Süresi, Acil Maliyet Sapması, Otonom Öneri Kabul Oranı ve Otonom Sipariş Payı.
3. **İnsan-Döngüde Onay, Gerekçeli Override ve 30 dk Otonom Geri Alma + CSV Denetim İzi (`AuditLog`).**

---

## 3. `4f0c31b` Sonrası Hizalama Notları

- **Harika hizalama:** `4f0c31b` ile HSD tarafı da **satır bazlı (`tedarikçi × bileşen`)** sipariş yetkisine ve ayrışan `En Ekonomik` planına geçti; bu YBS modeliyle birebir örtüşüyor.
- **Satır tutarı hizalandı:** Hem HSD üst tablosu (`plan["orders"]`) hem YBS onay kuyruğu (`engine/governance.py`, `ui/ybs_views.py`) satır tutarını **`Mal Bedeli + Orantılı Sabit Nakliye Payı = Toplam Tutar`** olarak birebir aynı hesaplar. Tekil satır kuralı (`S-03`) birim doğrulaması `CMP-103/SUP-04 = 41.300 $` örneğiyle (`40.000 $` ve `30.000 $` eşiklerinde `Otonom → Yönetici Onayı`), canlı `Dengeli (önerilen)` planında ise `TEST-1C (30.000 $)` kümülatif otonom satır toplamı (`37.133 $ > 30.000 $`) üzerinden toplu otonom yürütmeyi kilitleyerek gösterilir.
- **Acil Maliyet Sapması ve 14G Tahmini Toplam Kayıp hizalandı:** KPI kartının altında baz maliyetin kesintiye uğrayan deniz yolu fiyatı (`SUP-01`/`SUP-05`) olduğu gösterilir. Varsayılan önerilen **`En Ekonomik`** planında (`339.180 $` harcama + `501.000 $` 14G ceza = **`840.180 $`** 14G tahmini toplam kayıp) ek prim `+109.130 $` karşılığında müdahalesiz `1.578.000 $` stok tükenme cezasının **`1.077.000 $`** kısmı önlenir (`Dengeli` planında `+128.120 $` ek prim ile `591.000 $` ceza / **`987.000 $`** önlenen ceza / **`927.570 $`** 14G tahmini toplam kayıp).
- **Sağlamlaştırmalar (Tamamlandı):**
  1. `engine/allocate.py` içinde `if s.get("status") == "DISRUPTED": continue` filtresi eklendi (`test_01_disrupted_supplier_excluded_from_allocation` ile doğrulanır).
  2. `app.py` içinde kenar çubuğu eşik kelepçelemesi (`auto_limit <= manager_limit`, `max_risk_auto <= max_risk_manager`) + `resolve_ybs_rules()` / `st.stop()` savunma koruması eklendi (`test_08_app_prevents_inconsistent_rules_and_keeps_strict_validation` ile doğrulanır).
