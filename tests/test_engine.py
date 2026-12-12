from engine.loader import load_state, clone, load_rules
from engine.inventory import analyze_components
from engine.plans import build_all_plans
from engine.authority import decide


def test_stock_life():
    rows = {r["Bileşen"]: r["Stok ömrü (gün)"] for r in analyze_components(load_state())}
    assert rows["CMP-105"] == 3.0
    assert rows["CMP-101"] == 4.0
    assert rows["CMP-102"] == 5.5
    assert rows["CMP-103"] == 7.0
    assert rows["CMP-104"] == 12.0


def test_test_1a_consumption_increase():
    s = clone(load_state())
    for c in s["components"]:
        if c["id"] == "CMP-101":
            c["daily_consumption"] = 13
        if c["id"] == "CMP-105":
            c["daily_consumption"] = 10
    rows = {r["Bileşen"]: r["Stok ömrü (gün)"] for r in analyze_components(s)}
    assert rows["CMP-101"] == 2.8
    assert rows["CMP-105"] == 2.1


def test_zero_capacity_does_not_crash():
    s = clone(load_state())
    for sup in s["suppliers"]:
        for cap in sup["capabilities"].values():
            cap["max_capacity"] = 0
    plans = build_all_plans(s, load_rules(s), False)
    assert len(plans) == 3
    for p in plans:
        assert p["unmet_total"] > 0
        assert p["authority"]["level"] == 2


def test_three_plans_exist():
    s = load_state()
    plans = build_all_plans(s, load_rules(s), False)
    assert [p["name"] for p in plans] == ["En Hızlı", "En Ekonomik", "Dengeli (önerilen)"]


def test_authority_thresholds():
    rules = {"auto_limit": 50000, "manager_limit": 250000, "max_risk_auto": 0.25,
             "max_risk_manager": 0.55, "max_overrun_pct": 15, "total_budget": 350000}
    plan = {"spend": 40000, "risk": 0.10, "critical_issue": False, "budget_exceeded": False, "overrun_pct": 0}
    assert decide(plan, rules)["level"] == 0
    rules["auto_limit"] = 30000  # TEST-1C
    assert decide(plan, rules)["level"] == 1
    plan["spend"] = 300000
    assert decide(plan, rules)["level"] == 2
    plan2 = {"spend": 40000, "risk": 0.10, "critical_issue": True, "budget_exceeded": False, "overrun_pct": 0}
    assert decide(plan2, {**rules, "auto_limit": 50000})["level"] == 2

    # 3A: orders dolu olsa bile plan toplamı > manager_limit -> Seviye 2 (Kriz Masası)
    plan3 = {
        "spend": 260000, "risk": 0.10, "critical_issue": False,
        "budget_exceeded": False, "overrun_pct": 0,
        "orders": [
            {"supplier": "SUP-04", "component": "CMP-103", "spend": 40000, "risk": 0.08},
            {"supplier": "SUP-02", "component": "CMP-101", "spend": 220000, "risk": 0.12},
        ],
    }
    res3 = decide(plan3, {**rules, "auto_limit": 50000})
    assert res3["level"] == 2
    assert any("Plan toplamı" in r for r in res3["reasons"])
    assert res3["counts"] == {0: 1, 1: 1, 2: 0}


def test_unconstrained_14d_metrics_and_economic_tradeoff():
    s = load_state()
    plans = {p["name"]: p for p in build_all_plans(s, load_rules(s), False)}
    bal = plans["Dengeli (önerilen)"]
    econ = plans["En Ekonomik"]
    fast = plans["En Hızlı"]

    # 14 günlük kısıtlanmamış maliyette En Ekonomik en ucuzdur
    assert econ["unconstrained_spend"] < bal["unconstrained_spend"] <= fast["unconstrained_spend"]
    # 350.000 $ bütçe tavanı altında En Ekonomik daha fazla gün kapsar ve daha az 14G ceza üretir
    assert econ["total_coverage_days"] > bal["total_coverage_days"]
    assert econ["penalty_total"] < bal["penalty_total"]
    # Kısıtlanmamış 14 günlük açık ve ceza sıfır gizlenmez
    assert bal["unmet_total"] == 262
    assert bal["penalty_total"] == 591000
    assert econ["unmet_total"] == 244
    assert econ["penalty_total"] == 501000


def test_pre_transit_stockout_gap_detected():
    s = load_state()
    plans = {p["name"]: p for p in build_all_plans(s, load_rules(s), True)}
    bal = plans["Dengeli (önerilen)"]
    comps = {c["id"]: c for c in bal["components"]}
    assert comps["CMP-105"]["pre_transit_stockout_days"] > 7.0
    assert bal["pre_transit_stockout_total"] > 7.0