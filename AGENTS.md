# AGENTS.md — AUTODEFENSE (Senaryo 1: Arka Hat)

Bu dosya, `autodefense` reposunda çalışan tüm geliştiriciler (Kişi A — HSD, Kişi B — YBS) ve yapay zekâ ajanları için bağlayıcı mimari, teknoloji, kod standardı, çalıştırma/test ve Git kurallarını tanımlar.

---

## 1. Mimari ve Sorumluluk Dağılımı

**Kapsam:** AUTODEFENSE (HSD × YBST 24 saatlik hackathon) **Senaryo 1 — Arka Hat: Kriz Anında Otonom Tedarik ve Alternatif Rota Karar Sistemi**.

**Mimari Desen:** Tek süreçli **Streamlit** arayüzü (`app.py`, `ui/`) + arayüzden tamamen bağımsız saf Python karar ve yönetişim motoru (`engine/`).

- **Tek Yönlü Akış:** `data/senaryo-1-tedarik-verisi.json` (+ What-If parametreleri) → `rules/rules.json` → stok ömrü ve darboğaz analizi → çok kriterli tedarikçi skorlama ve bölünmüş atama (split-order) → 3 karşılaştırmalı plan (`En Hızlı`, `En Ekonomik`, `Dengeli (önerilen)`) → iki katmanlı yetki değerlendirmesi (satır bazlı `S-00..S-05` + plan kapısı `P-00..P-04`) → KPI ve denetim izi (`AuditLog`) → canlı Streamlit ekranı.
- **Durumsuz Motor + Oturum İçi Denetim İzi:** Parametre veya eşik değiştiğinde tüm planlar anlık yeniden hesaplanır; onay/override/geri alma geçmişi `st.session_state` içindeki `AuditLog` nesnesinde tutulur.
- **Tek Doğruluk Kaynağı (`rules/rules.json` + `governance_rules`):** YBS kuralları `rules/rules.json` dosyasından yönetilir; canlı What-If değişiklikleri (ör. `TEST-1C`) çalışma anında bu sözlüğü günceller. Kod içine sabit eşik gömülmez.

### Klasör Yapısı ve Sahiplik

```text
autodefense/
├── AGENTS.md                           # Ajan ve geliştirici kuralları (bu dosya)
├── README.md                           # Kurulum ve çalıştırma kılavuzu
├── pyproject.toml                      # Proje ve pytest yapılandırması
├── data/
│   └── senaryo-1-tedarik-verisi.json   # Senaryo 1 başlangıç verisi ve TEST-1A/1B/1C presetleri
├── rules/
│   └── rules.json                      # [Kişi B] Tek kural dosyası (HSD okur, YBS sahiplenir)
├── engine/                             # Arayüzden bağımsız saf Python motor (Streamlit import ETMEZ)
│   ├── loader.py                       # [Kişi A] JSON ve kural yükleme
│   ├── inventory.py                    # [Kişi A] Stok ömrü ve darboğaz tablosu
│   ├── allocate.py                     # [Kişi A] Skorlama, split-order, stok simülasyonu, bütçe kısma
│   ├── authority.py                    # [Kişi A] Plan düzeyi yetki kontrolü
│   ├── plans.py                        # [Kişi A] 3 profil plan üretimi
│   ├── whatif.py                       # [Kişi A] Stres testi presetleri
│   ├── ybs_rules.py                    # [Kişi B] Kural doğrulama ve tek doğruluk kaynağı yükleyici
│   ├── governance.py                   # [Kişi B] İki katmanlı yetki matrisi (S-00..S-05, P-00..P-04, R-06)
│   ├── audit.py                        # [Kişi B] Denetim izi, gerekçeli override, 30 dk geri alma
│   └── kpi.py                          # [Kişi B] 5 ölçülebilir KPI hesaplayıcısı
├── ui/
│   └── ybs_views.py                    # [Kişi B] app.py'ye tek çağrıyla bağlanan YBS KPI, onay kuyruğu ve denetim paneli
├── app.py                              # [Kişi A] Streamlit ana uygulama
├── tests/
│   ├── test_engine.py                  # [Kişi A] Motor ve plan testleri
│   └── test_ybs.py                     # [Kişi B] Kural, yetki, TEST-1C, denetim izi ve KPI testleri
└── docs/                               # [Kişi B] As-Is → To-Be, yetki matrisi, KPI eşlemesi, el hesabı, sunum akışı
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
   - Ekranda her yetki kararının yanında tetiklenen kural kodu (`S-00..S-05`, `P-00..P-04`) ve somut sayısal gerekçesi gösterilir.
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
