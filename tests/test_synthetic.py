"""tests/test_synthetic.py - Sentetik veri bütünlüğü, fizik kuralları, 60 senaryo ve UI yardımcıları."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from engine.audit import AuditLog
from engine.governance import Level, evaluate_plan_governance
from engine.inventory import analyze_components
from engine.kpi import compute_kpis
from engine.loader import (
    ORIGINAL_DATA_PATH,
    SYNTHETIC_DATA_PATH,
    SYNTHETIC_NOTICE,
    SYNTHETIC_SCENARIOS_PATH,
    clone,
    is_synthetic_dataset,
    load_rules,
    load_scenarios,
    load_state,
)
from engine.plans import build_all_plans
from engine.whatif import apply_scenario_changes
from scripts.generate_synthetic_data import SEED, build_scenarios_catalog, build_synthetic_dataset
from ui.ybs_views import select_most_critical_components

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def orig_data() -> dict:
    return load_state(ROOT / ORIGINAL_DATA_PATH)


@pytest.fixture
def synth_data() -> dict:
    return load_state(ROOT / SYNTHETIC_DATA_PATH)


@pytest.fixture
def synth_scenarios() -> list[dict]:
    return load_scenarios(ROOT / SYNTHETIC_SCENARIOS_PATH)


def test_counts_unique_ids_and_synthetic_markers(orig_data, synth_data, synth_scenarios):
    comps = synth_data["components"]
    sups = synth_data["suppliers"]
    assert 30 <= len(comps) <= 50
    assert 15 <= len(sups) <= 25
    assert 50 <= len(synth_scenarios) <= 100

    comp_ids = [c["id"] for c in comps]
    sup_ids = [s["id"] for s in sups]
    scen_ids = [sc["id"] for sc in synth_scenarios]
    assert len(comp_ids) == len(set(comp_ids)), "Yinelenen bileşen ID'si var"
    assert len(sup_ids) == len(set(sup_ids)), "Yinelenen tedarikçi ID'si var"
    assert len(scen_ids) == len(set(scen_ids)), "Yinelenen senaryo ID'si var"

    assert not is_synthetic_dataset(orig_data)
    assert is_synthetic_dataset(synth_data)
    assert synth_data["metadata"]["notice"] == SYNTHETIC_NOTICE

    # Orijinal kayıtlar birebir korunmuş ve is_synthetic=False işaretli
    orig_cids = {c["id"] for c in orig_data["components"]}
    orig_sids = {s["id"] for s in orig_data["suppliers"]}
    synth_comp_map = {c["id"]: c for c in comps}
    synth_sup_map = {s["id"]: s for s in sups}

    for oc in orig_data["components"]:
        sc = synth_comp_map[oc["id"]]
        assert sc["is_synthetic"] is False
        for k, v in oc.items():
            assert sc[k] == v, f"Orijinal bileşen alanı değişmiş: {oc['id']}.{k}"

    for osup in orig_data["suppliers"]:
        ss = synth_sup_map[osup["id"]]
        assert ss["is_synthetic"] is False
        for k, v in osup.items():
            assert ss[k] == v, f"Orijinal tedarikçi alanı değişmiş: {osup['id']}.{k}"

    # Yeni kayıtların tamamı is_synthetic=True işaretli
    for c in comps:
        if c["id"] not in orig_cids:
            assert c["is_synthetic"] is True
    for s in sups:
        if s["id"] not in orig_sids:
            assert s["is_synthetic"] is True


def test_no_empty_or_negative_values_and_fk_integrity(synth_data, synth_scenarios):
    comps = synth_data["components"]
    sups = synth_data["suppliers"]
    comp_ids = {c["id"] for c in comps}
    sup_map = {s["id"]: s for s in sups}
    delay = synth_data["disruption_event"]["expected_delay_days"]

    for sid in synth_data["disruption_event"]["affected_supplier_ids"]:
        assert sid in sup_map

    for c in comps:
        assert c["id"].strip() and c["name"].strip() and c["category"].strip()
        assert c["current_stock"] >= 0
        assert c["daily_consumption"] > 0
        assert c["safety_stock"] == 2 * c["daily_consumption"]
        assert c["target_coverage_days"] > 0
        assert c["daily_stockout_penalty_usd"] > 0
        assert not math.isnan(c["current_stock"])
        t = c.get("in_transit_delayed")
        if t is not None:
            assert t["supplier_id"] in sup_map
            assert c["id"] in sup_map[t["supplier_id"]]["capabilities"]
            assert t["quantity"] > 0
            assert t["original_eta_days"] > 0
            assert t["revised_eta_days"] == t["original_eta_days"] + delay

    for s in sups:
        assert s["id"].strip() and s["name"].strip() and s["region"].strip()
        assert s["route_mode"] in {"AIR", "ROAD", "MULTIMODAL", "SEA"}
        assert s["status"] in {"ACTIVE", "DISRUPTED"}
        assert s["lead_time_days"] > 0
        assert 0.0 <= s["reliability_score"] <= 1.0
        assert 0.0 <= s["route_disruption_risk"] <= 1.0
        assert s["fixed_shipping_cost_usd"] >= 0
        assert s["capabilities"], f"Tedarikçinin yetkinliği boş: {s['id']}"
        for cid, cap in s["capabilities"].items():
            assert cid in comp_ids
            assert cap["unit_cost"] > 0
            assert cap["max_capacity"] >= 0

    # Senaryo referans bütünlüğü
    for sc in synth_scenarios:
        assert sc["id"].strip() and sc["name"].strip() and sc["category"].strip()
        assert sc["changes"], f"Senaryo changes boş: {sc['id']}"
        for path, val in sc["changes"].items():
            assert val is not None
            head, *rest = path.split(".")
            assert rest
            if head in ("governance_rules", "disruption_event"):
                continue
            if head.startswith("CMP-"):
                assert head in comp_ids
            elif head.startswith("SUP-"):
                assert head in sup_map
                if len(rest) >= 2 and rest[0] == "capabilities":
                    assert rest[1] in sup_map[head]["capabilities"]
            else:
                pytest.fail(f"Bilinmeyen yol öneki: {path}")


def test_realistic_air_vs_sea_physics(synth_data):
    sups = synth_data["suppliers"]
    checked_pairs = 0
    for c in synth_data["components"]:
        cid = c["id"]
        air_offers = [
            (s["lead_time_days"], s["capabilities"][cid]["unit_cost"])
            for s in sups
            if s["route_mode"] == "AIR" and cid in s["capabilities"]
        ]
        sea_offers = [
            (s["lead_time_days"], s["capabilities"][cid]["unit_cost"])
            for s in sups
            if s["route_mode"] == "SEA" and cid in s["capabilities"]
        ]
        if air_offers and sea_offers:
            checked_pairs += 1
            assert max(lt for lt, _ in air_offers) < min(lt for lt, _ in sea_offers)
            assert min(cost for _, cost in air_offers) > max(cost for _, cost in sea_offers)
    assert checked_pairs >= 35


def test_deterministic_regeneration(orig_data, synth_data, synth_scenarios):
    regen_dataset = build_synthetic_dataset(orig_data, seed=SEED)
    regen_catalog = build_scenarios_catalog(regen_dataset, seed=SEED)
    assert regen_dataset == synth_data
    assert regen_catalog["scenarios"] == synth_scenarios


def test_all_60_scenarios_run_without_crash(synth_data, synth_scenarios):
    required_categories = {
        "Normal Durum",
        "Liman Kapanması",
        "Talep Artışı",
        "Kapasite Düşüşü",
        "Çoklu Kriz",
        "Yetersiz Bütçe",
        "Alternatif Tedarikçi Kalmaması",
    }
    present_categories = {sc["category"] for sc in synth_scenarios}
    assert required_categories.issubset(present_categories)

    base_rules = load_rules(synth_data)
    for sc in synth_scenarios:
        s = clone(synth_data)
        r = dict(base_rules)
        apply_scenario_changes(s, r, sc["changes"])
        inv = analyze_components(s)
        assert len(inv) == len(synth_data["components"])
        plans = build_all_plans(s, r, include_transit=False)
        assert len(plans) == 3
        bal = plans[2]
        gov = evaluate_plan_governance(bal, s, r)
        log = AuditLog()
        log.detect(sc["id"])
        kpis = compute_kpis(bal, s, log, r, gov_result=gov)
        assert len(kpis) == 5


def test_top_10_chart_selection_and_csv_notice(synth_data):
    top10 = select_most_critical_components(synth_data, top_n=10)
    assert len(top10) == 10
    dos_values = [c["current_stock"] / c["daily_consumption"] for c in top10]
    assert dos_values == sorted(dos_values)

    log = AuditLog()
    log.detect("TEST")
    csv_text = log.to_csv(notice=SYNTHETIC_NOTICE)
    assert SYNTHETIC_NOTICE in csv_text


def test_synthetic_manager_limit_scaling_and_normal_durum_plan_gate(orig_data, synth_data, synth_scenarios):
    # Orijinal veri ve eşikleri değişmemiş olmalı
    assert orig_data["governance_rules"]["total_emergency_budget_usd"] == 350_000
    assert orig_data["governance_rules"]["manager_approve_budget_limit"] == 250_000

    # Sentetik taban veride yönetici limiti orijinal 250/350 oranıyla ölçekli olmalı
    assert synth_data["governance_rules"]["total_emergency_budget_usd"] == 2_600_000
    assert synth_data["governance_rules"]["manager_approve_budget_limit"] == 1_860_000

    base_rules = load_rules(synth_data)
    normal_auto = 0
    normal_crisis = 0
    normal_p05 = 0
    crisis_non_l2 = 0

    for sc in synth_scenarios:
        s = clone(synth_data)
        r = dict(base_rules)
        apply_scenario_changes(s, r, sc["changes"])
        plans = build_all_plans(s, r, include_transit=False)
        for p in plans:
            gov = evaluate_plan_governance(p, s, r)
            codes = {msg.split(":", 1)[0] for msg in gov["plan_reasons"]}
            if sc["category"] == "Normal Durum":
                if gov["plan_level"] == Level.AUTO:
                    normal_auto += 1
                    assert "P-00" in codes
                else:
                    normal_crisis += 1
                    assert "P-02" in codes
                if "P-05" in codes:
                    normal_p05 += 1
            else:
                if gov["plan_level"] != Level.CRISIS:
                    crisis_non_l2 += 1

    assert normal_auto == 23
    assert normal_crisis == 1
    assert normal_p05 == 0
    assert crisis_non_l2 == 0


def test_ui_synthetic_normal_durum_high_manager_limit_no_crash():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=25).run()
    assert not at.exception

    synth_label = next(o for o in at.sidebar.radio(key="dataset_mode").options if "Sentetik" in o)
    at.sidebar.radio(key="dataset_mode").set_value(synth_label).run()
    assert not at.exception

    at.sidebar.selectbox(key="syn_scen_cat").set_value("Normal Durum").run()
    assert not at.exception

    apply_btn = next(b for b in at.sidebar.button if b.label == "Senaryoyu Uygula")
    apply_btn.click().run()
    assert not at.exception, f"Normal Durum uygulaması hata verdi: {at.exception}"

    w_mgr = at.sidebar.number_input(key="rule_manager_limit")
    assert w_mgr.value > 2_000_000
    assert f"{int(w_mgr.value):,}".replace(",", ".") in w_mgr.help

