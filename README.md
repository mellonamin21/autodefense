# AUTODEFENSE — Senaryo 1 (Arka Hat): Kriz Anında Otonom Tedarik ve Alternatif Rota Karar Sistemi

HSD × YBST 24 saatlik AUTODEFENSE hackathonu için geliştirilmiş, **Python 3.14.7 + Streamlit** tabanlı canlı What-If simülasyonu, çok kriterli tedarikçi optimizasyonu ve iki katmanlı YBS yönetişim sistemi.

---

## 1. Hızlı Kurulum ve Çalıştırma

Windows PowerShell üzerinden proje kök dizininde çalıştırın:

```powershell
# 1. Python 3.14.7 sanal ortamı oluştur ve bağımlılıkları kur
uv venv --python 3.14.7
uv pip install pytest streamlit pandas plotly

# 2. Tüm otomatik testleri çalıştır (HSD + YBS)
.\.venv\Scripts\python.exe -m pytest -v

# 3. Canlı simülasyon uygulamasını başlat
.\.venv\Scripts\streamlit.exe run app.py
```

Terminalden tüm stres testlerinin hızlı sayısal özetini görmek için:

```powershell
.\.venv\Scripts\python.exe summary.py
```

---

## 2. Mimari ve Veri Sözleşmesi

- **Tek Süreçli Mimari:** 6 sekmeli kurumsal Streamlit arayüzü (`app.py`, `.streamlit/config.toml`, `ui/theme.py`, `ui/summary.py`, `ui/charts.py`, `ui/hsd_views.py`, `ui/ybs_views.py`, `ui/process_views.py`, `ui/decision_views.py`, `ui/crisis_memory_view.py`, `ui/backup_plan_view.py`, `ui/help_views.py`) ile saf Python karar/yönetişim motoru (`engine/`) kesin olarak ayrılmıştır; `engine/` altında hiçbir UI kütüphanesi import edilmez.
- **Veri Kaynağı:** [data/senaryo-1-tedarik-verisi.json](data/senaryo-1-tedarik-verisi.json) (5 kritik/orta bileşen, 6 tedarikçi, `DIS-PORT-01` liman kesintisi, `TEST-1A/1B/1C` presetleri) ve salt okunur bilgi paneli için [data/kriz-hafizasi-temsili.json](data/kriz-hafizasi-temsili.json).
- **Tek Kural Kaynağı:** [rules/rules.json](rules/rules.json) — bütçe, risk, stok ömrü, aşım yüzdesi, SLA ve KPI hedeflerinin tamamı buradan okunur; kodda sabit eşik tutulmaz.
- **Canlı Görselleştirme ve Karar Destek Modülleri:** Ortak açık kurumsal tema (`ui/theme.py`), tüm sekmelerde görünen sabit özet şeridi (`ui/summary.py`), ortak Plotly grafik modülü (`ui/charts.py`), darboğaz uyarıları ve stok tükenme riski (`engine/insights.py`, `ui/hsd_views.py`), bileşen bazlı alternatif kıyası ve canlı stok projeksiyonu, aktif plandaki CRITICAL satırlar için salt okunur Hazır B Planı (`engine/backup_plan.py`, `ui/backup_plan_view.py`), temsili kriz hafızası bilgi paneli (`engine/crisis_memory.py`, `ui/crisis_memory_view.py`), istemle çalışan deterministik Karar Yardımcısı (`engine/help_engine.py`, `ui/help_views.py`), tekil tedarikçi kesinti (What-If) etki analizi (`engine/supplier_impact.py`), As-Is → To-Be süreç dönüşüm şeması ve canlı yetki matrisi (`ui/process_views.py`), kapalı döngü override/fark motoru (`engine/override.py`), kısmi onay/yeniden planlama (`engine/replan.py`), bütçe-tükenme eğrisi ve karşı-olgusal kök neden ayrıştırması (`engine/tradeoff.py`), deterministik SLA/eskalasyon (`engine/workflow.py`) ve karar son saati analizi (`engine/deadline.py`).

### Skorlama ve Tahsis Mantığı (HSD)
1. **Stok Ömrü (`R-06`):** `stok / günlük tüketim` (`<= 5 gün` KRİTİK, `< 8 gün` UYARI, `>= 8 gün` NORMAL).
2. **Etkin Maliyet:** Geç gelen tedarikçiler için `birim maliyet + max(0, varış - stok_ömrü) × günlük_ceza / ihtiyaç` (`En Ekonomik` profilinde saf birim maliyet).
3. **Çok Kriterli Skor (düşük iyi):** `w_maliyet × norm(maliyet) + w_süre × norm(süre) + w_risk × norm(risk)` — 3 profil: `En Hızlı`, `En Ekonomik`, `Dengeli` (profil anahtarı `Dengeli (önerilen)` geriye dönük uyumluluk için korunur).
4. **Bölünmüş Sipariş & Bütçe Tavanı:** Kapasite dolunca sıradaki tedarikçiye bölünür; toplam harcama `350.000 $` bütçe tavanını aşarsa önce düşük kritiklik ve düşük günlük cezalı bileşenin kapsama günü kısılır. Sabit nakliye tedarikçi başına bir kez sayılır.
5. **14G Tahmini Toplam Kayıp ve Dinamik Öneri:** Her plan için 14 günlük model tahmini `toplam kayıp = bütçe içi harcama + 14G tükenme cezası` hesaplanır. Bütçe içinde kalan planlar öncelikli olmak üzere en düşük toplam kayıplı plan (eşitlikte en düşük rota riski) otomatik önerilir ve varsayılan seçili gelir; orijinal senaryoda **`En Ekonomik`** (`339.180 $ + 501.000 $ = 840.180 $`), `Dengeli` (`927.570 $`) ve `En Hızlı` (`931.620 $`) planlarının önünde önerilir. *(Not: `engine/tradeoff.py` içindeki eylemsizlik net faydası, toplam kayıptan farklı olarak baz mal bedelini düşerek ek acil maliyet üzerinden hesaplanır.)*

### İki Katmanlı Yetki, Kümülatif Korumalar, KPI ve Denetim İzi (YBS)
- **Seviye 0 (Otonom):** Satır tutarı `<= 50.000 $` ve `route_disruption_risk <= 0.25`, kritik tükenme yok (`S-00`) ve plan genelindeki otonom satır toplamı `<= 50.000 $` (`S-08`). 30 dakika içinde gerekçeli geri alınabilir (`revert_auto`).
- **Seviye 1 (Yönetici Onayı — SLA `<= 30 dk`):** `50.001–250.000 $` (`S-03`), risk `0.26–0.55` (`S-04`), kritik bileşende tükenme (`S-05`), kümülatif tedarikçi/bileşen/otonom aşımı (`S-06/S-07/S-08`), bütçe aşımı `%0–%15` (`P-03`) veya kritik kapsama kısılması (`P-04`).
- **Seviye 2 (Kriz Masası — SLA `<= 10 dk`):** `> 250.000 $` (`S-01` veya plan toplamı `P-05`), risk `> 0.55` (`S-02`), bütçe aşımı `> %15` (`P-01`) veya kritik bileşende önlenemeyen tükenme/eksik (`P-02`).
- **İnsan-Döngüde (HITL):** `override_requires_reason: true` kuralıyla gerekçesiz manuel değişiklik reddedilir; kapalı döngü override/kısmi yeniden planlama ve `PLAN_KAPISI` dahil tüm aksiyonlar CSV olarak indirilebilen `AuditLog` içine yazılır.
- **5 Canlı KPI:** Kritik Stok Tükenme Oranı (`<= %0`), Kriz Karar Süresi (`<= 15 dk`), Acil Maliyet Sapması (`<= %18`), Otonom Öneri Kabul Oranı (`>= %85`), Otonom Sipariş Payı.

---

## 3. Genişletilmiş Sentetik Veri Seti (Stres & Ölçek Testi)

> **Uyarı:** `Sentetik veri: test amaçlıdır, gerçek dünya doğruluğunu kanıtlamaz.`

Orijinal yarışma verisine ([data/senaryo-1-tedarik-verisi.json](data/senaryo-1-tedarik-verisi.json)) dokunmadan, karar motorunu ve arayüzü daha büyük ve zorlayıcı koşullarda test etmek için `data/synthetic/` altında deterministik sentetik veri üretilir:

- **Üretim komutu (sabit `SEED = 42`):**
  ```powershell
  .\.venv\Scripts\python.exe scripts\generate_synthetic_data.py
  ```
- **Üretilen dosyalar:**
  - `data/synthetic/senaryo-1-genisletilmis.json`: **40 bileşen** (5 orijinal `is_synthetic: false` + 35 sentetik `is_synthetic: true`), **20 tedarikçi** (6 orijinal + 14 sentetik), **219 yetkinlik çifti** (`AIR` her zaman `SEA`'dan daha hızlı ve pahalıdır; tüm referanslar doğrulamalıdır).
  - `data/synthetic/senaryolar.json`: **60 senaryo** (3 orijinal `TEST-1A/1B/1C` + 57 sentetik senaryo: *Normal Durum, Liman Kapanması, Talep Artışı, Kapasite Düşüşü, Çoklu Kriz, Yetersiz Bütçe, Alternatif Tedarikçi Kalmaması*).
- **Arayüzde kullanım:** Uygulama varsayılan olarak **Orijinal Veri** ile açılır; kenar çubuğunun üstündeki **Veri Kaynağı** seçicisinden **Sentetik Veri** moduna geçilebilir. Sentetik modda ekranda ve indirilen CSV raporlarında zorunlu uyarı notu otomatik yer alır.

---

## 4. Dokümantasyon

- [docs/ybs-surec-ve-yetki-paketi.md](docs/ybs-surec-ve-yetki-paketi.md) — As-Is → To-Be Mermaid akışları, Yetki Matrisi, KPI Kartı ve El Hesabı Doğrulama Tablosu
- [docs/sunum-ve-demo-akisi.md](docs/sunum-ve-demo-akisi.md) — 9 slaytlık 7 dk sunum iskeleti, 3 dk canlı demo akışı ve jüri Q&A hazırlığı
- [docs/entegrasyon-notu-hsd.md](docs/entegrasyon-notu-hsd.md) — HSD ↔ YBS entegrasyon notları
- [docs/senaryo-1-uyum-ve-denetim-raporu.md](docs/senaryo-1-uyum-ve-denetim-raporu.md) — Senaryo 1 uyum ve denetim raporu
- [AGENTS.md](AGENTS.md) — Mimari, kod standartları ve Git/güvenlik kuralları
