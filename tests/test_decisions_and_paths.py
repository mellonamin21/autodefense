"""tests/test_decisions_and_paths.py - Karar 2, 3, 4 ve ek sorunlar (yollar, cap_over) TDD testleri."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from engine.audit import ALLOWED_ROLES, AuditLog
from engine.governance import Level, evaluate_plan_governance
from engine.loader import clone, load_rules, load_scenarios, load_state
from engine.plans import build_all_plans

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")


def test_decision_2_auto_total_rule_engine_and_ui():
    s = load_state()
    r = load_rules(s)
    bal = [p for p in build_all_plans(clone(s), dict(r), False) if "Dengeli" in p["name"]][0]
    gov = evaluate_plan_governance(bal, s, r)

    # Başlangıç Dengeli: 2 otonom satır toplamı ~37.133 $ <= 50.000 $ -> otonom yürütmeye izin var
    assert "auto_lines_total" in gov and "auto_total_allowed" in gov
    assert gov["auto_lines_total"] <= r["auto_limit"]
    assert gov["auto_total_allowed"] is True

    log = AuditLog()
    log.detect("DIS-PORT-01")
    first_auto = gov["queue"][Level.AUTO][0]
    log.auto_execute(
        first_auto["key"],
        "Otonom yürütme",
        level=Level.AUTO,
        auto_total=gov["auto_lines_total"],
        auto_limit=r["auto_limit"],
    )

    # TEST-1C (30.000 $): otonom satır toplamı 37.133 $ > 30.000 $ -> kilitli, insan onayı gerekir
    gov_1c = evaluate_plan_governance(bal, s, {**r, "auto_limit": 30000})
    assert gov_1c["auto_total_allowed"] is False
    with pytest.raises(ValueError, match="toplam"):
        log.auto_execute(
            gov["queue"][Level.AUTO][1]["key"],
            "Aşım testi",
            level=Level.AUTO,
            auto_total=gov_1c["auto_lines_total"],
            auto_limit=30000,
        )

    # UI: Dengeli planda başlangıçta toplu otonom butonu görünür, TEST-1C'de kilitlenir
    at = AppTest.from_file(APP_PATH, default_timeout=20)
    at.run()
    at.selectbox(key="selected_plan_name").set_value("Dengeli (önerilen)").run()
    assert any(b.key == "ybs_batch_auto" for b in at.button), "Toplam <= 50k $ iken toplu otonom butonu görünmeli"
    test1c = next(o for o in at.selectbox(key="scenario_selector").options if "TEST-1C" in o)
    at.selectbox(key="scenario_selector").set_value(test1c).run()  # TEST-1C: 30.000 $
    assert not any(b.key == "ybs_batch_auto" for b in at.button), "Toplam > 30k $ iken toplu otonom butonu kilitlenmeli"


def test_decision_3_rules_json_economic_weights_070_010_020():
    rjson = json.loads((ROOT / "rules" / "rules.json").read_text(encoding="utf-8"))
    econ_cfg = rjson["profiles"]["En Ekonomik"]
    assert econ_cfg == {"cost": 0.70, "time": 0.10, "risk": 0.20, "use_penalty": False}

    s = load_state()
    r = load_rules(s)
    plans = {p["name"]: p for p in build_all_plans(clone(s), dict(r), False)}
    assert plans["En Ekonomik"]["weights"] == (0.70, 0.10, 0.20)


def test_decision_4_strict_roles_and_reverted_human_only():
    assert ALLOWED_ROLES[Level.MANAGER] == frozenset(
        {"Tedarik Yöneticisi", "Operasyon Yöneticisi", "Kriz Masası", "Üst Komuta"}
    )
    assert ALLOWED_ROLES[Level.CRISIS] == frozenset({"Kriz Masası", "Üst Komuta"})

    log = AuditLog()
    log.detect("DIS-PORT-01")
    with pytest.raises(ValueError, match="yetkili değil"):
        log.approve("CMP-101/SUP-02", "Yönetici", Level.MANAGER)
    with pytest.raises(ValueError, match="yetkili değil"):
        log.approve("CMP-101/SUP-02", "Stajyer", Level.MANAGER)
    log.approve("CMP-101/SUP-02", "Tedarik Yöneticisi", Level.MANAGER)

    log.auto_execute("CMP-102/SUP-04", level=Level.AUTO)
    log.revert_auto("CMP-102/SUP-04", "Operasyon Yöneticisi", "Revizyon")
    with pytest.raises(ValueError, match="geri alınd"):
        log.auto_execute("CMP-102/SUP-04", level=Level.AUTO)
    log.approve("CMP-102/SUP-04", "Operasyon Yöneticisi", Level.MANAGER)


def test_extra_loader_paths_work_from_any_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    state = load_state()
    assert len(state["components"]) == 5
    rules = load_rules(state)
    assert rules["total_budget"] == 350000
    scens = load_scenarios()
    assert len(scens) == 60


def test_extra_cap_over_applied_before_supplier_slider():
    at = AppTest.from_file(APP_PATH, default_timeout=20)
    at.run()
    test1b = next(o for o in at.selectbox(key="scenario_selector").options if "TEST-1B" in o)
    at.selectbox(key="scenario_selector").set_value(test1b).run()  # TEST-1B: SUP-02/CMP-101 max_capacity = 20
    at.sidebar.selectbox(key="selected_edit_sup").set_value("SUP-02").run()
    at.sidebar.slider(key="edit_sup_cap_SUP-02").set_value(50).run()

    sup02_cmp101_qty = 0
    for df_el in at.dataframe:
        df = df_el.value
        if "Bileşen" in df.columns and "Tedarikçi" in df.columns and "Adet" in df.columns:
            sub = df[(df["Bileşen"] == "CMP-101") & (df["Tedarikçi"] == "SUP-02")]
            sup02_cmp101_qty = int(sub["Adet"].sum())
            break
    assert sup02_cmp101_qty <= 10, f"cap_over (20) x %50 = 10 olmalı, bulunan: {sup02_cmp101_qty}"


def test_extra_max_overrun_pct_unified_definition_b():
    from engine.authority import decide

    s = load_state()
    r = load_rules(s)
    # Başlangıçta tüm planlar 350.000 $ bütçe tavanı içinde -> overrun_pct her iki katmanda da 0.0
    for p in build_all_plans(clone(s), dict(r), False):
        gov = evaluate_plan_governance(p, s, r)
        assert p["overrun_pct"] == pytest.approx(0.0)
        assert p["overrun_pct"] == pytest.approx(gov["budget_overrun_pct"])

    # %10 bütçe aşımı (220k / 200k, <= 250k manager_limit) -> hem authority hem governance Seviye 1
    rules_200k = {**r, "total_budget": 200000}
    p_band = {
        "spend": 220000,
        "risk": 0.10,
        "critical_issue": False,
        "budget_exceeded": True,
        "overrun_pct": 10.0,
        "lines": [],
        "components": [],
        "orders": [{"supplier": "SUP-04", "component": "CMP-103", "spend": 40000, "risk": 0.08}],
    }
    assert decide(p_band, rules_200k)["level"] == 1
    assert evaluate_plan_governance(p_band, s, rules_200k)["plan_level"] == Level.MANAGER

    # %20 bütçe aşımı (240k / 200k, > %15 max_overrun_pct) -> hem authority hem governance Seviye 2
    p_over = {**p_band, "spend": 240000, "overrun_pct": 20.0}
    assert decide(p_over, rules_200k)["level"] == 2
    assert evaluate_plan_governance(p_over, s, rules_200k)["plan_level"] == Level.CRISIS
