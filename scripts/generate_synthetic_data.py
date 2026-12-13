"""scripts/generate_synthetic_data.py - Sabit seed ile deterministik sentetik veri üretici.

Orijinal dosyalara (data/senaryo-1-tedarik-verisi.json ve rules/rules.json) DOKUNMAZ.
Tüm çıktıları data/synthetic/ klasörüne yazar:
  - data/synthetic/senaryo-1-genisletilmis.json (40 bileşen, 20 tedarikçi)
  - data/synthetic/senaryolar.json              (60 zorlayıcı senaryo)

Çalıştırma:
    python scripts/generate_synthetic_data.py
"""

from __future__ import annotations

import copy
import json
import random
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.loader import SYNTHETIC_NOTICE

SEED = 42
ORIG_DATA_PATH = ROOT / "data" / "senaryo-1-tedarik-verisi.json"
OUT_DIR = ROOT / "data" / "synthetic"
OUT_DATASET_PATH = OUT_DIR / "senaryo-1-genisletilmis.json"
OUT_SCENARIOS_PATH = OUT_DIR / "senaryolar.json"

SYNTHETIC_SUPPLIERS_SPEC = [
    # id, name, region, route_mode, status, lead_time, reliability, risk, fixed_shipping
    ("SUP-07", "Doğu Akdeniz Konteyner Hattı", "Doğu Akdeniz", "SEA", "DISRUPTED", 16, 0.59, 0.81, 5200),
    ("SUP-08", "Hint Okyanusu Deniz Taşımacılık", "Güney Asya", "SEA", "DISRUPTED", 17, 0.55, 0.85, 6400),
    ("SUP-09", "Kuzey Atlantik Deniz Koridoru", "Kuzey Avrupa", "SEA", "ACTIVE", 9, 0.83, 0.27, 5600),
    ("SUP-10", "Trakya Hızlı Hava Lojistik", "Yurt İçi / Batı", "AIR", "ACTIVE", 2, 0.96, 0.09, 9800),
    ("SUP-11", "Orta Avrupa Ekspres Hava Kargo", "Orta Avrupa", "AIR", "ACTIVE", 3, 0.94, 0.13, 11400),
    ("SUP-12", "Ege Acil Savunma Hava Köprüsü", "Yurt İçi / Ege", "AIR", "ACTIVE", 1, 0.97, 0.07, 12800),
    ("SUP-13", "Körfez Hava Kargo Konsorsiyumu", "Orta Doğu", "AIR", "ACTIVE", 3, 0.92, 0.16, 10500),
    ("SUP-14", "İç Anadolu Savunma Kara Lojistik", "Yurt İçi", "ROAD", "ACTIVE", 3, 0.93, 0.10, 2600),
    ("SUP-15", "Marmara Endüstriyel Tedarik A.Ş.", "Yurt İçi", "ROAD", "ACTIVE", 3, 0.91, 0.11, 2900),
    ("SUP-16", "Tuna Kara Koridoru Nakliyat", "Orta Avrupa", "ROAD", "ACTIVE", 4, 0.88, 0.19, 4600),
    ("SUP-17", "Kafkasya Transit Kara Lojistik", "Doğu Komşu", "ROAD", "ACTIVE", 5, 0.86, 0.23, 5200),
    ("SUP-18", "Baltık Demiryolu + Kara Hattı", "Kuzey Avrupa", "MULTIMODAL", "ACTIVE", 6, 0.85, 0.28, 6600),
    ("SUP-19", "İpek Yolu Çoklu-Mod Koridoru", "Orta Asya", "MULTIMODAL", "ACTIVE", 7, 0.81, 0.35, 7400),
    ("SUP-20", "Alpler Kombine Taşımacılık", "Batı Avrupa", "MULTIMODAL", "ACTIVE", 5, 0.87, 0.24, 6200),
]

SYNTHETIC_COMPONENTS_SPEC = [
    # (name, category, criticality, base_sea_cost)
    ("Kızılötesi Hedef Takip Sensörü", "Elektronik / Algılama", "CRITICAL", 1450),
    ("Atalet Ölçüm Birimi (IMU)", "Optik / Seyrüsefer", "CRITICAL", 1620),
    ("Yüksek Akım Anahtarlama Modülü", "Güç Sistemleri", "CRITICAL", 980),
    ("Frekans Atlamalı RF Alıcı-Verici", "Haberleşme", "CRITICAL", 1850),
    ("Lazer Mesafe Ölçer Diyot Grubu", "Optik / Seyrüsefer", "CRITICAL", 1380),
    ("Uçuş Kontrol Mikroişlemci Kartı", "Elektronik / Algılama", "CRITICAL", 1920),
    ("Yedekli Güç Yönetimi Ünitesi", "Güç Sistemleri", "CRITICAL", 1120),
    ("Uydu Haberleşme Modem Modülü", "Haberleşme", "CRITICAL", 1740),
    ("Sıvı Soğutmalı Radyatör Pompası", "Mekanik / Termal", "CRITICAL", 890),
    ("EMI Korumalı Ana Veri Kablosu", "Bağlantı Elemanları", "HIGH", 260),
    ("Mil-Spec Dairesel Konnektör Seti", "Bağlantı Elemanları", "HIGH", 230),
    ("Termal Arayüz Bakır Isı Borusu", "Mekanik / Termal", "HIGH", 420),
    ("Yüksek Voltaj DC-DC Dönüştürücü", "Güç Sistemleri", "HIGH", 760),
    ("Geniş Bant Anten Besleme Ünitesi", "Haberleşme", "HIGH", 640),
    ("Radar Sinyal İşleme Alt Kartı", "Elektronik / Algılama", "HIGH", 1290),
    ("Anti-Jamming GNSS Anten Modülü", "Optik / Seyrüsefer", "HIGH", 1040),
    ("Yüksek Sıcaklık Seramik Yalıtkan", "Mekanik / Termal", "HIGH", 340),
    ("Zırhlı Fiber Optik Patch Demeti", "Bağlantı Elemanları", "HIGH", 310),
    ("Akıllı Lityum Batarya Yönetim Kartı", "Güç Sistemleri", "HIGH", 820),
    ("Çok Kanallı Telemetri Kodlayıcı", "Haberleşme", "HIGH", 710),
    ("Basınç ve Nem Sensör Dizisi", "Elektronik / Algılama", "MEDIUM", 390),
    ("Alüminyum CNC Muhafaza Kapağı", "Mekanik / Termal", "MEDIUM", 480),
    ("Titreşim Sönümleyici Montaj Kiti", "Mekanik / Termal", "MEDIUM", 275),
    ("Saha Tipi Güç Dağıtım Kutusu", "Güç Sistemleri", "MEDIUM", 540),
    ("Koaksiyel RF Bağlantı Adaptörü", "Bağlantı Elemanları", "MEDIUM", 195),
    ("Gündüz Görüş Geniş Açı Lens", "Optik / Seyrüsefer", "MEDIUM", 680),
    ("Yardımcı Soğutma Fanı Grubu", "Mekanik / Termal", "MEDIUM", 310),
    ("Şifreli Veri Depolama Bellek Kartı", "Elektronik / Algılama", "MEDIUM", 590),
    ("Yüksek Esnekliğe Sahip Sensör Kablosu", "Bağlantı Elemanları", "MEDIUM", 220),
    ("Kısa Mesafe Telsiz Röle Kartı", "Haberleşme", "MEDIUM", 520),
    ("Optik Kalibrasyon Filtre Camı", "Optik / Seyrüsefer", "MEDIUM", 450),
    ("Kablo Kanalı Sabitleme Kelepçesi", "Bağlantı Elemanları", "LOW", 140),
    ("Koruyucu Sızdırmazlık Conta Takımı", "Mekanik / Termal", "LOW", 165),
    ("Standart Bakım Test Soketi", "Bağlantı Elemanları", "LOW", 180),
    ("Pasif Alüminyum Isı Dağıtıcı Plaka", "Mekanik / Termal", "LOW", 240),
]

assert len(SYNTHETIC_COMPONENTS_SPEC) == 35
assert len(SYNTHETIC_SUPPLIERS_SPEC) == 14


def build_synthetic_dataset(orig: dict[str, Any], seed: int = SEED) -> dict[str, Any]:
    rng = random.Random(seed)
    delay_days = int(orig["disruption_event"]["expected_delay_days"])

    components: list[dict[str, Any]] = []
    for comp in orig["components"]:
        c_copy = copy.deepcopy(comp)
        c_copy["is_synthetic"] = False
        components.append(c_copy)

    suppliers: list[dict[str, Any]] = []
    for sup in orig["suppliers"]:
        s_copy = copy.deepcopy(sup)
        s_copy["is_synthetic"] = False
        suppliers.append(s_copy)

    # 14 yeni sentetik tedarikçi (SUP-07 .. SUP-20)
    for sid, name, region, mode, status, lead, rel, risk, ship in SYNTHETIC_SUPPLIERS_SPEC:
        suppliers.append(
            {
                "id": sid,
                "name": name,
                "region": region,
                "route_mode": mode,
                "status": status,
                "lead_time_days": lead,
                "reliability_score": rel,
                "route_disruption_risk": risk,
                "fixed_shipping_cost_usd": ship,
                "capabilities": {},
                "is_synthetic": True,
            }
        )

    sup_by_id = {s["id"]: s for s in suppliers}
    syn_sea = [s["id"] for s in suppliers if s["is_synthetic"] and s["route_mode"] == "SEA"]
    syn_sea_disrupted = [sid for sid in syn_sea if sup_by_id[sid]["status"] == "DISRUPTED"]
    syn_air = [s["id"] for s in suppliers if s["is_synthetic"] and s["route_mode"] == "AIR"]
    syn_road = [s["id"] for s in suppliers if s["is_synthetic"] and s["route_mode"] == "ROAD"]
    syn_multi = [s["id"] for s in suppliers if s["is_synthetic"] and s["route_mode"] == "MULTIMODAL"]

    dos_ranges = {
        "CRITICAL": (2.5, 6.2),
        "HIGH": (4.8, 9.2),
        "MEDIUM": (7.2, 12.8),
        "LOW": (9.5, 14.5),
    }
    penalty_ranges = {
        "CRITICAL": (34000, 62000),
        "HIGH": (15000, 28000),
        "MEDIUM": (7000, 14000),
        "LOW": (3000, 6500),
    }

    # 35 yeni sentetik bileşen (CMP-106 .. CMP-140)
    for idx, (name, category, crit, base_sea_cost) in enumerate(SYNTHETIC_COMPONENTS_SPEC, start=106):
        cid = f"CMP-{idx}"
        daily_cons = rng.randint(5, 22)
        dos_lo, dos_hi = dos_ranges[crit]
        target_dos = rng.uniform(dos_lo, dos_hi)
        current_stock = max(daily_cons * 2, int(round(target_dos * daily_cons)))
        safety_stock = 2 * daily_cons
        pen_lo, pen_hi = penalty_ranges[crit]
        daily_penalty = int(round(rng.randint(pen_lo, pen_hi) / 500.0) * 500)

        # Her sentetik bileşene gerçekçi çoklu mod tedarikçi ata:
        # 1-2 SEA, 1-2 AIR, 1-2 ROAD, 1 MULTIMODAL
        chosen_sea = [syn_sea_disrupted[idx % len(syn_sea_disrupted)]]
        if rng.random() < 0.45:
            chosen_sea.append("SUP-09")
        chosen_air = rng.sample(syn_air, k=2 if crit in ("CRITICAL", "HIGH") else 1)
        chosen_road = rng.sample(syn_road, k=2 if rng.random() < 0.6 else 1)
        chosen_multi = rng.sample(syn_multi, k=1)

        # Mod fiziğini garanti eden fiyat ve kapasite üretimi
        for sid in chosen_sea:
            cost = int(round(base_sea_cost * rng.uniform(0.96, 1.04)))
            cap = rng.randint(120, 280)
            sup_by_id[sid]["capabilities"][cid] = {"unit_cost": cost, "max_capacity": cap}

        max_sea_cost = max(sup_by_id[sid]["capabilities"][cid]["unit_cost"] for sid in chosen_sea)

        for sid in chosen_multi:
            cost = max(max_sea_cost + 20, int(round(base_sea_cost * rng.uniform(1.12, 1.26))))
            cap = rng.randint(75, 190)
            sup_by_id[sid]["capabilities"][cid] = {"unit_cost": cost, "max_capacity": cap}

        for sid in chosen_road:
            cost = max(max_sea_cost + 35, int(round(base_sea_cost * rng.uniform(1.22, 1.38))))
            cap = rng.randint(55, 150)
            sup_by_id[sid]["capabilities"][cid] = {"unit_cost": cost, "max_capacity": cap}

        max_non_air_cost = max(
            sup_by_id[sid]["capabilities"][cid]["unit_cost"]
            for sid in (chosen_sea + chosen_multi + chosen_road)
        )
        for sid in chosen_air:
            cost = max(max_non_air_cost + 50, int(round(base_sea_cost * rng.uniform(1.58, 1.92))))
            cap = rng.randint(25, 65)
            sup_by_id[sid]["capabilities"][cid] = {"unit_cost": cost, "max_capacity": cap}

        # Yaklaşık %70 bileşende kesintiye uğrayan deniz tedarikçisinden yolda geciken sevkiyat
        in_transit = None
        if crit in ("CRITICAL", "HIGH") or rng.random() < 0.45:
            primary_sea = chosen_sea[0]
            orig_eta = rng.randint(2, 5)
            in_transit = {
                "supplier_id": primary_sea,
                "quantity": int(round(rng.randint(5, 10) * daily_cons / 10.0) * 10),
                "original_eta_days": orig_eta,
                "revised_eta_days": orig_eta + delay_days,
            }

        components.append(
            {
                "id": cid,
                "name": name,
                "category": category,
                "current_stock": current_stock,
                "daily_consumption": daily_cons,
                "safety_stock": safety_stock,
                "target_coverage_days": 14,
                "criticality_level": crit,
                "daily_stockout_penalty_usd": daily_penalty,
                "in_transit_delayed": in_transit,
                "is_synthetic": True,
            }
        )

    # 40 bileşene uygun acil bütçe tavanı (kısıtlanmamış ihtiyacın ~%75'i -> gerçekçi bütçe takası)
    est_need_spend = 0.0
    for c in components:
        need = max(0, c["target_coverage_days"] * c["daily_consumption"] - c["current_stock"])
        active_costs = [
            s["capabilities"][c["id"]]["unit_cost"]
            for s in suppliers
            if s["status"] == "ACTIVE" and c["id"] in s["capabilities"]
        ]
        if active_costs and need > 0:
            est_need_spend += need * min(active_costs)
    scaled_budget = int(round((est_need_spend * 0.78) / 50000.0) * 50000)

    disruption = copy.deepcopy(orig["disruption_event"])
    disruption["affected_supplier_ids"] = sorted(
        {s["id"] for s in suppliers if s["status"] == "DISRUPTED"}
    )
    affected_txt = ", ".join(disruption["affected_supplier_ids"])
    disruption["description"] = (
        "Genişletilmiş sentetik kriz: Ana deniz koridorlarında 12 günlük liman kesintisi "
        f"({affected_txt} etkilendi)"
    )

    orig_budget = float(orig["governance_rules"]["total_emergency_budget_usd"])
    orig_mgr_limit = float(orig["governance_rules"]["manager_approve_budget_limit"])
    scaled_mgr_limit = int(round((scaled_budget * (orig_mgr_limit / orig_budget)) / 10000.0) * 10000)

    gov_rules = copy.deepcopy(orig["governance_rules"])
    gov_rules["total_emergency_budget_usd"] = scaled_budget
    gov_rules["manager_approve_budget_limit"] = scaled_mgr_limit

    presets = []
    for pr in orig["stress_test_presets"]:
        p_copy = copy.deepcopy(pr)
        p_copy["is_synthetic"] = False
        presets.append(p_copy)

    dataset = {
        "scenario_id": "SCENARIO-1-SYNTHETIC",
        "title": "AUTODEFENSE Genişletilmiş Sentetik Tedarik Ağı (40 Bileşen / 20 Tedarikçi)",
        "simulation_date": orig["simulation_date"],
        "currency": orig["currency"],
        "metadata": {
            "is_synthetic": True,
            "seed": seed,
            "generator": "scripts/generate_synthetic_data.py",
            "notice": SYNTHETIC_NOTICE,
            "original_components": len(orig["components"]),
            "synthetic_components": len(components) - len(orig["components"]),
            "original_suppliers": len(orig["suppliers"]),
            "synthetic_suppliers": len(suppliers) - len(orig["suppliers"]),
        },
        "disruption_event": disruption,
        "governance_rules": gov_rules,
        "components": components,
        "suppliers": suppliers,
        "stress_test_presets": presets,
    }
    return dataset


def build_scenarios_catalog(dataset: dict[str, Any], seed: int = SEED) -> dict[str, Any]:
    rng = random.Random(seed + 1000)
    comps = dataset["components"]
    sups = dataset["suppliers"]
    base_budget = int(dataset["governance_rules"]["total_emergency_budget_usd"])
    base_mgr_limit = int(dataset["governance_rules"]["manager_approve_budget_limit"])

    crit_ids = [c["id"] for c in comps if c["criticality_level"] == "CRITICAL"]
    high_ids = [c["id"] for c in comps if c["criticality_level"] == "HIGH"]
    all_cids = [c["id"] for c in comps]
    active_sups = [s["id"] for s in sups if s["status"] == "ACTIVE"]
    air_sups = [s["id"] for s in sups if s["route_mode"] == "AIR"]
    road_sups = [s["id"] for s in sups if s["route_mode"] == "ROAD"]
    sea_sups = [s["id"] for s in sups if s["route_mode"] == "SEA"]
    multi_sups = [s["id"] for s in sups if s["route_mode"] == "MULTIMODAL"]
    categories = sorted({c["category"] for c in comps})
    comp_by_id = {c["id"]: c for c in comps}
    sup_by_id = {s["id"]: s for s in sups}

    scenarios: list[dict[str, Any]] = []

    # 1) Orijinal 3 stres testi preseti aynen korunur (is_synthetic: False)
    for pr in dataset["stress_test_presets"]:
        scenarios.append(
            {
                "id": pr["id"],
                "name": pr["name"],
                "category": "Orijinal Stres Testi",
                "is_synthetic": False,
                "changes": copy.deepcopy(pr["changes"]),
                "expected_behavior": pr["expected_behavior"],
            }
        )

    seq = 1

    def add_scenario(cat: str, name: str, changes: dict[str, Any], expected: str) -> None:
        nonlocal seq
        scenarios.append(
            {
                "id": f"SYN-SCEN-{seq:03d}",
                "name": name,
                "category": cat,
                "is_synthetic": True,
                "changes": changes,
                "expected_behavior": expected,
            }
        )
        seq += 1

    # 2) Normal Durum (8 senaryo)
    for i in range(8):
        delay = rng.choice([0, 2, 3, 4])
        budget_mult = round(rng.uniform(1.15, 1.45), 2)
        boost_cids = rng.sample(crit_ids, k=4)
        normal_budget = int(round(base_budget * budget_mult / 10000) * 10000)
        changes: dict[str, Any] = {
            "disruption_event.expected_delay_days": delay,
            "governance_rules.total_emergency_budget_usd": normal_budget,
            "governance_rules.auto_approve_budget_limit": rng.choice([50000, 60000, 75000]),
            "governance_rules.manager_approve_budget_limit": normal_budget,
        }
        for cid in boost_cids:
            changes[f"{cid}.current_stock"] = int(round(comp_by_id[cid]["current_stock"] * rng.uniform(1.4, 2.0)))
        if i % 2 == 0:
            changes[f"{sea_sups[i % len(sea_sups)]}.status"] = "ACTIVE"
            changes[f"{sea_sups[i % len(sea_sups)]}.lead_time_days"] = rng.randint(5, 7)
            changes[f"{sea_sups[i % len(sea_sups)]}.route_disruption_risk"] = round(rng.uniform(0.14, 0.22), 2)
        add_scenario(
            "Normal Durum",
            f"Normal Operasyon Varyasyonu #{i + 1} (Gecikme {delay} gün)",
            changes,
            "Düşük kesinti ve yeterli bütçe ile stok tükenmesi minimize edilir; otonom sipariş payı yükselir.",
        )

    # 3) Liman Kapanması (9 senaryo)
    for i in range(9):
        delay = rng.randint(15, 28)
        affected_extra = rng.sample(sea_sups, k=min(3, len(sea_sups)))
        changes = {
            "disruption_event.expected_delay_days": delay,
        }
        for sid in affected_extra:
            changes[f"{sid}.status"] = "DISRUPTED"
            changes[f"{sid}.lead_time_days"] = delay + rng.randint(2, 5)
            changes[f"{sid}.route_disruption_risk"] = round(rng.uniform(0.78, 0.94), 2)
        if i >= 5:
            # Liman kapanmasına bağlı kara/çoklu-mod tıkanıklığı
            m_sid = multi_sups[i % len(multi_sups)]
            changes[f"{m_sid}.lead_time_days"] = sup_by_id[m_sid]["lead_time_days"] + rng.randint(2, 5)
        add_scenario(
            "Liman Kapanması",
            f"Ağır Liman Kapanması #{i + 1} (+{delay} gün deniz gecikmesi)",
            changes,
            "Deniz yolu devre dışı kalır; sistem hava ve kara koridorlarına yönelir, sevkiyat öncesi stok boşluğu büyür.",
        )

    # 4) Talep Artışı (9 senaryo)
    for i in range(9):
        spike_pct = rng.choice([30, 40, 50, 65, 80, 100])
        if i < len(categories):
            cat_name = categories[i]
            targets = [c["id"] for c in comps if c["category"] == cat_name]
            label = f"{cat_name} Talep Artışı (+%{spike_pct})"
        else:
            targets = rng.sample(crit_ids + high_ids, k=8)
            label = f"Çoklu Kritik Bileşen Talep Şoku #{i + 1} (+%{spike_pct})"
        changes = {
            f"{cid}.daily_consumption": max(1, int(round(comp_by_id[cid]["daily_consumption"] * (1 + spike_pct / 100.0))))
            for cid in targets
        }
        add_scenario(
            "Talep Artışı",
            label,
            changes,
            "Stok ömürleri hızla düşer; kritik alarmlar artar ve hızlı hava kargo ile bölünmüş sipariş zorunlu hâle gelir.",
        )

    # 5) Kapasite Düşüşü (9 senaryo)
    for i in range(9):
        cut_pct = rng.choice([40, 50, 60, 70, 80])
        chosen_sups = rng.sample(active_sups, k=rng.randint(3, 5))
        changes = {}
        for sid in chosen_sups:
            caps = sup_by_id[sid]["capabilities"]
            for cid, cap_info in caps.items():
                changes[f"{sid}.capabilities.{cid}.max_capacity"] = max(
                    1, int(round(cap_info["max_capacity"] * (1 - cut_pct / 100.0)))
                )
        add_scenario(
            "Kapasite Düşüşü",
            f"Tedarikçi Kapasite Şoku #{i + 1} (-%{cut_pct}, {len(chosen_sups)} tedarikçi)",
            changes,
            "Tek tedarikçi kapasitesi yetmez; motor çoklu tedarikçiye bölünmüş sipariş (split-order) üretir.",
        )

    # 6) Çoklu Kriz (9 senaryo)
    for i in range(9):
        delay = rng.randint(16, 25)
        air_hit = air_sups[i % len(air_sups)]
        road_hit = road_sups[i % len(road_sups)]
        spike_cids = rng.sample(crit_ids, k=5)
        changes = {
            "disruption_event.expected_delay_days": delay,
            f"{air_hit}.lead_time_days": sup_by_id[air_hit]["lead_time_days"] + rng.randint(2, 4),
            f"{air_hit}.route_disruption_risk": round(rng.uniform(0.32, 0.58), 2),
            f"{road_hit}.lead_time_days": sup_by_id[road_hit]["lead_time_days"] + rng.randint(3, 6),
            "governance_rules.total_emergency_budget_usd": int(round(base_budget * rng.uniform(0.70, 0.88) / 10000) * 10000),
        }
        for cid in spike_cids:
            changes[f"{cid}.daily_consumption"] = int(round(comp_by_id[cid]["daily_consumption"] * rng.uniform(1.35, 1.70)))
        for cid, cap_info in sup_by_id[air_hit]["capabilities"].items():
            changes[f"{air_hit}.capabilities.{cid}.unit_cost"] = int(round(cap_info["unit_cost"] * rng.uniform(1.20, 1.40)))
        add_scenario(
            "Çoklu Kriz",
            f"Eşzamanlı Çoklu Kriz #{i + 1} (Liman +{delay}g + {air_hit}/{road_hit} + Talep)",
            changes,
            "Liman, hava/kara gecikmesi, maliyet artışı ve talep şoku aynı anda çalışır; Kriz Masası eskalasyonu tetiklenir.",
        )

    # 7) Yetersiz Bütçe (7 senaryo)
    budget_ratios = [0.25, 0.35, 0.45, 0.55, 0.65, 0.50, 0.40]
    auto_limits = [20000, 25000, 30000, 35000, 40000, 15000, 30000]
    for i, (ratio, auto_lim) in enumerate(zip(budget_ratios, auto_limits)):
        tight_budget = int(round(base_budget * ratio / 10000) * 10000)
        changes = {
            "governance_rules.total_emergency_budget_usd": tight_budget,
            "governance_rules.auto_approve_budget_limit": auto_lim,
            "governance_rules.manager_approve_budget_limit": min(base_mgr_limit, max(auto_lim + 50000, int(tight_budget * 0.5))),
        }
        add_scenario(
            "Yetersiz Bütçe",
            f"Sıkı Bütçe ve Eşik Daraltma #{i + 1} (Bütçe %{int(ratio * 100)}, Otonom {auto_lim:,} $)",
            changes,
            "Bütçe tavanı kritik olmayanlardan başlayarak kapsamayı kısar; otonom satırlar Yönetici/Kriz Masasına taşınır.",
        )

    # 8) Alternatif Tedarikçi Kalmaması (6 senaryo)
    for i in range(6):
        if i < 4:
            # 3-5 kritik bileşenin tüm aktif tedarikçilerinde kapasite sıfırlanır
            zero_cids = rng.sample(crit_ids, k=rng.randint(3, 5))
            label = f"Kritik Bileşenlerde Sıfır Aktif Kapasite #{i + 1} ({', '.join(zero_cids[:2])}...)"
            changes = {}
            for s in sups:
                for cid in zero_cids:
                    if cid in s["capabilities"]:
                        changes[f"{s['id']}.capabilities.{cid}.max_capacity"] = 0
        elif i == 4:
            # Tüm AIR ve ROAD tedarikçilerinin kapasitesi sıfır
            label = "Hava ve Kara Koridorları Tamamen Kapalı (Sıfır Kapasite)"
            changes = {}
            for sid in air_sups + road_sups:
                for cid in sup_by_id[sid]["capabilities"]:
                    changes[f"{sid}.capabilities.{cid}.max_capacity"] = 0
        else:
            # Tüm tedarikçilerde sıfır kapasite (en aşırı uç durum)
            label = "Tam Tedarik Kesintisi (Tüm Tedarikçilerde Sıfır Kapasite)"
            changes = {}
            for s in sups:
                for cid in s["capabilities"]:
                    changes[f"{s['id']}.capabilities.{cid}.max_capacity"] = 0
        add_scenario(
            "Alternatif Tedarikçi Kalmaması",
            label,
            changes,
            "Sistem çökmeden karşılanamayan miktarı ve 14 günlük cezayı raporlar; Kriz Masası (Seviye 2) tetiklenir.",
        )

    assert len(scenarios) == 60, f"Beklenen 60 senaryo, üretilen: {len(scenarios)}"

    return {
        "metadata": {
            "is_synthetic": True,
            "seed": seed,
            "generator": "scripts/generate_synthetic_data.py",
            "notice": SYNTHETIC_NOTICE,
            "dataset_file": "data/synthetic/senaryo-1-genisletilmis.json",
            "total_scenarios": len(scenarios),
            "original_scenarios": sum(1 for x in scenarios if not x["is_synthetic"]),
            "synthetic_scenarios": sum(1 for x in scenarios if x["is_synthetic"]),
        },
        "scenarios": scenarios,
    }


def validate_generated(dataset: dict[str, Any], catalog: dict[str, Any]) -> None:
    comp_ids = [c["id"] for c in dataset["components"]]
    sup_ids = [s["id"] for s in dataset["suppliers"]]
    assert len(comp_ids) == len(set(comp_ids)) == 40
    assert len(sup_ids) == len(set(sup_ids)) == 20
    comp_set, sup_set = set(comp_ids), set(sup_ids)
    sup_by_id = {s["id"]: s for s in dataset["suppliers"]}

    for sid in dataset["disruption_event"]["affected_supplier_ids"]:
        assert sid in sup_set

    for c in dataset["components"]:
        assert c["daily_consumption"] > 0 and c["current_stock"] >= 0
        t = c.get("in_transit_delayed")
        if t:
            assert t["supplier_id"] in sup_set
            assert c["id"] in sup_by_id[t["supplier_id"]]["capabilities"]

    for s in dataset["suppliers"]:
        assert 0.0 <= s["reliability_score"] <= 1.0
        assert 0.0 <= s["route_disruption_risk"] <= 1.0
        for cid, cap in s["capabilities"].items():
            assert cid in comp_set
            assert cap["unit_cost"] > 0 and cap["max_capacity"] >= 0

    scen_ids = [sc["id"] for sc in catalog["scenarios"]]
    assert len(scen_ids) == len(set(scen_ids)) == 60
    for sc in catalog["scenarios"]:
        for path in sc["changes"]:
            head, *rest = path.split(".")
            if head in ("governance_rules", "disruption_event"):
                continue
            if head.startswith("CMP-"):
                assert head in comp_set, f"Geçersiz bileşen referansı: {path}"
            elif head.startswith("SUP-"):
                assert head in sup_set, f"Geçersiz tedarikçi referansı: {path}"
                if len(rest) >= 2 and rest[0] == "capabilities":
                    assert rest[1] in sup_by_id[head]["capabilities"], f"Eksik capability: {path}"


def main() -> None:
    orig = json.loads(ORIG_DATA_PATH.read_text(encoding="utf-8"))
    dataset = build_synthetic_dataset(orig, seed=SEED)
    catalog = build_scenarios_catalog(dataset, seed=SEED)
    validate_generated(dataset, catalog)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DATASET_PATH.write_text(json.dumps(dataset, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    OUT_SCENARIOS_PATH.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    cap_count = sum(len(s["capabilities"]) for s in dataset["suppliers"])
    print(
        f"Üretim tamamlandı (seed={SEED}): "
        f"{len(dataset['components'])} bileşen, {len(dataset['suppliers'])} tedarikçi, "
        f"{cap_count} yetkinlik çifti, {len(catalog['scenarios'])} senaryo. "
        f"Ölçekli bütçe: {dataset['governance_rules']['total_emergency_budget_usd']:,} $"
    )


if __name__ == "__main__":
    main()
