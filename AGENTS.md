# AGENTS.md — AUTODEFENSE (Senaryo 1: Arka Hat)

Bu dosya, `autodefense` reposunda çalışan tüm geliştiriciler (Kişi A — HSD, Kişi B — YBS) ve yapay zekâ ajanları için bağlayıcı mimari, teknoloji, kod standardı, çalıştırma/test ve Git kurallarını tanımlar.

---

## 1. Mimari ve Sorumluluk Dağılımı

**Kapsam:** AUTODEFENSE (HSD × YBST 24 saatlik hackathon) **Senaryo 1 — Arka Hat: Kriz Anında Otonom Tedarik ve Alternatif Rota Karar Sistemi**.

**Mimari Desen:** Tek süreçli **Streamlit** arayüzü (`app.py`, `ui/`) + arayüzden tamamen bağımsız saf Python karar ve yönetişim motoru (`engine/`).

- **Tek Yönlü Akış:** `data/senaryo-1-tedarik-verisi.json` (+ What-If parametreleri) → `rules/rules.json` → stok ömrü ve darboğaz analizi → çok kriterli tedarikçi skorlama ve bölünmüş atama (split-order) → 3 karşılaştırmalı plan (`En Hızlı`, `En Ekonomik`, `Dengeli (önerilen)`) → iki katmanlı yetki değerlendirmesi (satır bazlı `S-00..S-08` + plan kapısı `P-00..P-05`) → KPI ve denetim izi (`AuditLog`) → canlı Streamlit ekranı.
- **Durumsuz Motor + Oturum İçi Denetim İzi:** Parametre veya eşik değiştiğinde tüm planlar anlık yeniden hesaplanır; onay/override/geri alma geçmişi `st.session_state` içindeki `AuditLog` nesnesinde tutulur.
- **Tek Doğruluk Kaynağı (`rules/rules.json` + `governance_rules`):** YBS kuralları `rules/rules.json` dosyasından yönetilir; canlı What-If değişiklikleri (ör. `TEST-1C`) çalışma anında bu sözlüğü günceller. Kod içine sabit eşik gömülmez.

### Klasör Yapısı ve Sahiplik

```text
autodefense/
├── .streamlit/
│   └── config.toml                     # Kurumsal açık tema temel yapılandırması
├── AGENTS.md                           # Ajan ve geliştirici kuralları (bu dosya)
├── README.md                           # Kurulum ve çalıştırma kılavuzu
├── pyproject.toml                      # Proje ve pytest yapılandırması
├── baslat.bat                          # Windows tek tık başlatıcı betik
├── summary.py                          # Terminalden stres testi sayısal özet betiği
├── data/
│   ├── senaryo-1-tedarik-verisi.json   # Senaryo 1 başlangıç verisi ve TEST-1A/1B/1C presetleri
│   ├── kriz-hafizasi-temsili.json      # Temsili geçmiş teslimat kayıtları (salt okunur bilgi paneli)
│   └── synthetic/                      # Sentetik stres testi veri seti (40 bileşen, 20 tedarikçi, 60 senaryo)
├── rules/
│   └── rules.json                      # [Kişi B] Tek kural dosyası (HSD okur, YBS sahiplenir)
├── scripts/
│   └── generate_synthetic_data.py      # Deterministik sentetik veri ve senaryo üreteci (SEED = 42)
├── engine/                             # Arayüzden bağımsız saf Python motor (Streamlit import ETMEZ)
│   ├── loader.py                       # [Kişi A] JSON ve kural yükleme, doğrulama
│   ├── inventory.py                    # [Kişi A] Stok ömrü ve darboğaz tablosu
│   ├── allocate.py                     # [Kişi A] Skorlama, split-order, stok simülasyonu, bütçe kısma
│   ├── authority.py                    # [Kişi A] Plan düzeyi yetki kontrolü
│   ├── plans.py                        # [Kişi A] 3 profil plan üretimi, 14G toplam kayıp ve dinamik öneri
│   ├── whatif.py                       # [Kişi A] Stres testi presetleri ve senaryo yamaları
│   ├── insights.py                     # Senaryo ek analizleri (darboğaz, rota değişimi, projeksiyon)
│   ├── ybs_rules.py                    # [Kişi B] YBS kural dosyası (rules/rules.json) ve senaryo eşiklerini birleştirir
│   ├── governance.py                   # [Kişi B] İki katmanlı YBS yetki matrisi (Satır S-00..S-08 + Plan Kapısı P-00..P-05)
│   ├── audit.py                        # [Kişi B] Denetim izi (Audit Log), rol/tekrar kontrolü, gerekçeli override ve 30 dk geri alma
│   ├── kpi.py                          # [Kişi B] Plan çıktısı ve denetim izinden 5 ölçülebilir KPI üretir
│   ├── override.py                     # Kapalı döngü insan override önizleme, canlı plan fark motoru ve atomik onay
│   ├── replan.py                       # Satır bazında kısmi onay, ret, bekletme ve kalan ihtiyacın yeniden planlanması
│   ├── tradeoff.py                     # Bütçe-tükenme eğrisi, karşı-olgusal kök neden ayrıştırması ve eylemsizlik maliyeti
│   ├── workflow.py                     # 8 durumlu onay yaşam döngüsü, deterministik SLA, eskalasyon ve 30 dk geri alma
│   ├── deadline.py                     # Karar son saati (en geç güvenli sipariş günü) ve erteleme maliyeti analizi
│   ├── supplier_impact.py              # Tekil tedarikçi kesinti (What-If) etki analizi
│   ├── crisis_memory.py                # Temsili kriz hafızası için salt okunur istatistik modülü
│   ├── backup_plan.py                  # Aktif plandaki CRITICAL sipariş satırları için salt okunur hazır B planı
│   └── help_engine.py                  # İstemle çalışan Karar Yardımcısı motoru (saf Python, deterministik)
├── ui/
│   ├── theme.py                        # Kurumsal açık tema renk paleti, CSS kuralları ve rozet yardımcıları
│   ├── summary.py                      # Tüm sekmelerde görünen sabit üst özet şeridi
│   ├── charts.py                       # Ortak kurumsal temalı tüm Plotly grafikleri
│   ├── hsd_views.py                    # Darboğaz uyarıları, alternatif kıyası, stok projeksiyonu, canlı etki paneli
│   ├── ybs_views.py                    # [Kişi B] YBS KPI, onay kuyruğu, jüri özeti ve denetim izi paneli
│   ├── process_views.py                # As-Is → To-Be şeması, canlı yetki matrisi ve KPI tanımları
│   ├── decision_views.py               # Kapalı döngü override, bütçe eğrisi, kök neden, SLA, kısmi onay ve karar son saati ekranı
│   ├── crisis_memory_view.py           # Salt okunur Kriz Hafızası bilgi paneli
│   ├── backup_plan_view.py             # Aktif plandaki CRITICAL satırlar için salt okunur Hazır B Planı paneli
│   └── help_views.py                   # İstemle çalışan salt okunur Karar Yardımcısı arayüz paneli
├── app.py                              # [Kişi A] 6 sekmeli kurumsal Streamlit ana uygulama
├── tests/                              # pytest test paketi (16 test modülü: motor, YBS, karar destek, B planı, kriz hafızası, yardımcı, yeni UI/grafikler)
└── docs/                               # As-Is → To-Be, yetki matrisi, KPI eşlemesi, el hesabı, uyum/denetim raporu ve sunum akışı
```

---

## 2. Teknolojiler

- **Dil:** Python **3.14.7** (`requires-python = ">=3.13"`; standart yorumlayıcı kullanılır, deneysel JIT/free-threaded kullanılmaz).
- **Motor Bağımlılıkları:** Saf Python standart kütüphanesi (`dataclasses`, `enum`, `json`, `math`, `pathlib`, `datetime`, `copy`).
- **Arayüz & Görselleştirme:** `streamlit`, `pandas`, `plotly`.
- **Paket ve Ortam Yönetimi:** `uv` + yerel `.venv`.
- **Test Çatısı:** `pytest >= 8.3` (`pyproject.toml` içinde `testpaths = ["tests"]`, `pythonpath = ["."]`).
- **Kapsam Dışı (Over-Engineering Yasağı):** Login/Auth, veritabanı (PostgreSQL/SQLite), Docker, ücretli dış API'ler.

---

## 3. Kod Standartları

1. **Katman Ayrımı:** `engine/` altındaki hiçbir modül `streamlit` veya başka bir UI kütüphanesi import edemez.
2. **Sabit Eşik Yasağı:** Bütçe, risk, stok ömrü, aşım yüzdesi ve KPI hedefleri koda gömülmez; `rules/rules.json` ve `state["governance_rules"]` üzerinden okunur.
3. **Kural–Kod Bütünlüğü:** `docs/` altındaki yetki matrisi ve KPI hedeflerindeki tüm sayılar `rules/rules.json` ile birebir aynı olmalıdır.
4. **Tip Güvenliği ve Doğrulama:** Yeni modüllerde `from __future__ import annotations`, açık tip belirteçleri ve `slots=True` (değişmez yapılarda `frozen=True`) kullanılır; geçersiz eşikler (`auto_limit > manager_limit`, `[0, 1]` dışı risk, toplamı `1.0` olmayan profil ağırlıkları, gerekçesiz override) açık Türkçe `ValueError` ile reddedilir.
5. **Kayan Nokta Sınır Koruması:** Eşik karşılaştırmalarında `_EPS = 1e-9` toleransı kullanılır.
6. **Alan Kuralları:**
   - Sabit nakliye ücreti tedarikçi başına **bir kez** sayılır; satır birim maliyetine katılmaz.
   - Satır risk eşiği karşılaştırmasında doğrudan `route_disruption_risk` kullanılır.
   - `DISRUPTED` durumundaki tedarikçiler olağan otomatik aday listesine alınmaz (yalnızca açık manuel override ile seçilebilir).
   - Ekranda her yetki kararının yanında tetiklenen kural kodu (`S-00..S-08`, `P-00..P-05`) ve somut sayısal gerekçesi gösterilir.
7. **Test Disiplini:** Her kural değişikliği, yeni özellik veya hata düzeltmesi için `tests/` altında test eklenir ve çalıştırılır.

---

## 4. Çalıştırma ve Test Komutları

Windows PowerShell üzerinden repo kök dizininde (`autodefense/`) çalıştırılır:

### Ortam Kurulumu
```powershell
uv venv --python 3.14.7
uv pip install pytest streamlit pandas plotly
```

### Testleri Çalıştırma
```powershell
# Tüm testler (ayrıntılı)
.\.venv\Scripts\python.exe -m pytest -v

# Hızlı özet
.\.venv\Scripts\python.exe -m pytest -q
```

### Uygulamayı Çalıştırma
```powershell
.\.venv\Scripts\streamlit.exe run app.py
```

---

## 5. Git ve Güvenlik Kuralları (Zorunlu)

1. **`main`'e Doğrudan Commit veya Push Yapma:** Tüm geliştirmeler ayrı dallarda yapılır; `main` dalına doğrudan commit veya push yasaktır.
2. **Force Push Kullanma:** Hiçbir dalda `git push --force`, `git push -f` veya `--force-with-lease` kullanma.
3. **Her İş İçin Güncel `main`'den Yeni Dal Aç:**
   ```powershell
   git checkout main
   git pull origin main
   git checkout -b feat/<is-adi>
   ```
4. **Push Öncesi Güncel `main`'i Dala Al ve Testleri Çalıştır:**
   ```powershell
   git fetch origin
   git merge origin/main
   .\.venv\Scripts\python.exe -m pytest -v
   ```
5. **Gizli Bilgileri Asla Commit Etme:** Şifre, token, API anahtarı, kimlik bilgisi ve `.env` dosyaları asla commit edilmez; push öncesi `git status` ve `git diff --cached` kontrol edilir.
6. **İş Bitince Pull Request (PR) Aç:** Değişiklikler dala push edildikten ve testler geçtikten sonra `main` dalına hedefleyen PR açılır.
