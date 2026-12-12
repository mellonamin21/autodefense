"""tests/test_decision_support.py - Bütünleşik Karar Destek ve Yönetişim Testleri (Test A–H)."""

from __future__ import annotations

import ast
import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from engine.audit import APPROVE, ESCALATE, OVERRIDE, REJECT, SLA_BREACH, AuditLog
from engine.deadline import analyze_decision_deadlines
from engine.governance import Level, evaluate_plan_governance
from engine.kpi import compute_kpis, get_kpi
from engine.loader import clone, load_rules, load_state
from engine.override import OverrideRequest, PlanSession, commit_override, preview_override
from engine.plans import build_all_plans
from engine.replan import LineAction, LineDecision, commit_partial_replan, preview_partial_replan
from engine.tradeoff import (
    CAUSE_BUDGET,
    CAUSE_CAPACITY,
    CAUSE_LEAD_TIME,
    compute_inaction_analysis,
    decompose_stockout_root_causes,
    run_budget_scenarios,
)
from engine.workflow import ApprovalWorkflow, DecisionStatus

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "engine"


@pytest.fixture
def scenario_bundle():
    state = load_state()
    rules = load_rules(state)
    plans = {p["name"]: p for p in build_all_plans(clone(state), dict(rules), False)}
    return state, rules, plans["Dengeli (önerilen)"]


def test_engine_purity_no_ui_or_lp_solvers():
    forbidden = {"streamlit", "pandas", "plotly", "pulp", "ortools", "scipy"}
    for py_file in ENGINE_DIR.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, f"{py_file.name}: {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden, f"{py_file.name}: {node.module}"


# ---------------------------------------------------------------------------
# TEST A — Bölünmüş Sipariş ve Kümülatif Yetki Kontrolü (S-06, S-07, S-08)
# ---------------------------------------------------------------------------

def test_a_split_orders_cumulative_authority_and_single_shipping(scenario_bundle):
    state, rules, _ = scenario_bundle
    # İki satırın her biri 40.000 $ (< 50.000 $), aynı tedarikçi (SUP-04) -> toplam > 50k -> S-06
    plan_same_sup = {
        "name": "Test",
        "lines": [
            {"component": "CMP-103", "supplier": "SUP-04", "qty": 400, "unit_cost": 100},
            {"component": "CMP-104", "supplier": "SUP-04", "qty": 400, "unit_cost": 100},
        ],
        "orders": [
            {"component": "CMP-103", "supplier": "SUP-04", "spend": 41200.0},
            {"component": "CMP-104", "supplier": "SUP-04", "spend": 41200.0},
        ],
        "components": [],
        "spend": 82400.0,
        "shipping": 2400.0,
    }
    gov = evaluate_plan_governance(plan_same_sup, state, rules)
    assert all(x["cumulative_level"] == Level.MANAGER for x in gov["lines"])
    assert any(v["code"] == "S-06" for v in gov["cumulative_violations"])
    # Sabit nakliye mükerrer sayılmamalı: 2.400 $ tek kez (80.000 + 2.400 = 82.400 $)
    sup04 = gov["concentration"].suppliers[0]
    assert sup04.fixed_shipping == pytest.approx(2400.0)
    assert sup04.total_commitment == pytest.approx(82400.0)

    # Aynı bileşen iki farklı tedarikçiye bölünmüş (40k + 40k = 80k) -> S-07
    plan_same_comp = {
        "name": "Test",
        "lines": [
            {"component": "CMP-103", "supplier": "SUP-03", "qty": 400, "unit_cost": 100},
            {"component": "CMP-103", "supplier": "SUP-04", "qty": 400, "unit_cost": 100},
        ],
        "components": [],
        "spend": 80000.0,
    }
    gov_c = evaluate_plan_governance(plan_same_comp, state, rules)
    assert all(x["cumulative_level"] == Level.MANAGER for x in gov_c["lines"])
    assert any(v["code"] == "S-07" for v in gov_c["cumulative_violations"])


# ---------------------------------------------------------------------------
# TEST B — Kapalı Döngü Override ve Plan Fark Motoru
# ---------------------------------------------------------------------------

def test_b_closed_loop_override_preview_and_atomic_commit(scenario_bundle):
    state, rules, bal_plan = scenario_bundle
    session = PlanSession(active_plan=copy.deepcopy(bal_plan))
    before_spend = session.active_plan["spend"]

    # CMP-105/SUP-06 yerine SUP-04 veya SUP-02 seç
    target = next(l for l in session.active_plan["lines"] if l["component"] == "CMP-105" and l["supplier"] == "SUP-06")
    req = OverrideRequest(
        component_id="CMP-105",
        old_supplier_id="SUP-06",
        new_supplier_id="SUP-04",
        new_quantity=min(target["qty"], 25),
        actor="Kriz Masası",
        reason="SUP-06 transit riski nedeniyle yerli koridor SUP-04 tercih edildi",
        reoptimize_remaining=False,
    )

    log = AuditLog(requires_reason=True, revert_window_min=30)
    log.detect("DIS-PORT-01")

    # CMP-105/SUP-04 zaten 25 adet doluysa kapasite hatası fırlatmalı (güvenlik doğrulaması)
    # CMP-101/SUP-03 -> SUP-06 (kapasite 100, aktif planda CMP-101/SUP-06 yok!) ile temiz geçişi test et
    target_101 = next(l for l in session.active_plan["lines"] if l["component"] == "CMP-101" and l["supplier"] == "SUP-03")
    req_ok = OverrideRequest(
        component_id="CMP-101",
        old_supplier_id="SUP-03",
        new_supplier_id="SUP-06",
        new_quantity=target_101["qty"],
        actor="Kriz Masası",
        reason="SUP-03 kara koridorunda gümrük yoğunluğu var, SUP-06 seçildi",
        reoptimize_remaining=False,
    )
    prev = preview_override(session.active_plan, state, rules, req_ok, audit_log=log)

    # Önizleme aktif planı DEĞİŞTİRMEMELİ
    assert prev.committed is False
    assert session.active_plan["spend"] == pytest.approx(before_spend)
    assert prev.diff.total_cost_after != before_spend or prev.diff.route_risk_delta != 0

    # Atomik onay planı ve denetim izini günceller
    committed, entry, kpis = commit_override(session, prev, state, rules, log)
    assert committed.committed is True
    assert entry.action == OVERRIDE
    assert session.active_plan["spend"] == pytest.approx(prev.after_plan["spend"])
    assert len(session.history) == 1
    assert len(kpis) == 5

    # Bayat önizleme tekrar uygulanamamalı
    with pytest.raises(ValueError, match="değişti"):
        commit_override(session, prev, state, rules, log)


# ---------------------------------------------------------------------------
# TEST C — Bütçe ve Kritik Tükenme Eğrisi
# ---------------------------------------------------------------------------

def test_c_budget_curve_recomputes_plans_and_no_fake_savings(scenario_bundle):
    state, rules, _ = scenario_bundle
    curve = run_budget_scenarios(
        state,
        rules,
        profile_name="Dengeli (önerilen)",
        steps_pct=(0.0, 5.0, 10.0, 15.0, 20.0, 30.0),
    )
    assert curve.points[0].step_pct == pytest.approx(0.0)
    assert curve.points[0].budget_usd == pytest.approx(rules["total_budget"])
    # Gerçek Senaryo 1'de bütçe artınca CMP-101/CMP-102 kritik stoksuz günleri azalır!
    assert curve.points[-1].critical_stockout_days < curve.points[0].critical_stockout_days
    assert curve.points[-1].saved_critical_stockout_days > 0

    # Saf teslimat süresi kısıtı olan bir senaryoda uydurma fayda yazılmamalı
    s_lt = copy.deepcopy(state)
    s_lt["components"] = [
        {
            "id": "CMP-X",
            "name": "Test",
            "category": "Test",
            "current_stock": 10,
            "daily_consumption": 10,
            "safety_stock": 5,
            "target_coverage_days": 14,
            "criticality_level": "CRITICAL",
            "daily_stockout_penalty_usd": 10000,
            "in_transit_delayed": None,
        }
    ]
    s_lt["suppliers"] = [
        {
            "id": "SUP-SLOW",
            "name": "Slow",
            "region": "TR",
            "route_mode": "ROAD",
            "status": "ACTIVE",
            "lead_time_days": 5,
            "reliability_score": 0.95,
            "route_disruption_risk": 0.1,
            "fixed_shipping_cost_usd": 500,
            "capabilities": {"CMP-X": {"unit_cost": 100, "max_capacity": 500}},
        }
    ]
    r_lt = {**rules, "total_budget": 500000}
    c_lt = run_budget_scenarios(s_lt, r_lt, steps_pct=(0.0, 10.0, 20.0))
    assert all(p.saved_critical_stockout_days == pytest.approx(0.0) for p in c_lt.points)
    assert all(p.marginal_cost_per_saved_day is None for p in c_lt.points)


# ---------------------------------------------------------------------------
# TEST D — Tükenme Kök Neden Ayrıştırması & Eylemsizlik Maliyeti
# ---------------------------------------------------------------------------

def test_d_root_causes_and_inaction_cost(scenario_bundle):
    state, rules, bal_plan = scenario_bundle

    # Gerçek Senaryo 1'de CMP-101 ve CMP-102 tükenmesi bütçe kısıtlıdır!
    rcs = {rc.component_id: rc for rc in decompose_stockout_root_causes(bal_plan, state, rules)}
    assert "CMP-101" in rcs and rcs["CMP-101"].solvable_by_budget is True
    assert "CMP-102" in rcs and rcs["CMP-102"].solvable_by_budget is True

    # 1) Saf BÜTÇE KISITI, 2) Saf KAPASİTE KISITI, 3) Saf FİZİKSEL TESLİMAT SÜRESİ KISITI
    def _single_sc(stock, cap, lt, budget):
        sc = copy.deepcopy(state)
        sc["components"] = [
            {
                "id": "CMP-T",
                "name": "T",
                "category": "T",
                "current_stock": stock,
                "daily_consumption": 10,
                "safety_stock": 0,
                "target_coverage_days": 14,
                "criticality_level": "CRITICAL",
                "daily_stockout_penalty_usd": 20000,
                "in_transit_delayed": None,
            }
        ]
        sc["suppliers"] = [
            {
                "id": "SUP-T",
                "name": "S",
                "region": "TR",
                "route_mode": "ROAD",
                "status": "ACTIVE",
                "lead_time_days": lt,
                "reliability_score": 0.95,
                "route_disruption_risk": 0.1,
                "fixed_shipping_cost_usd": 500,
                "capabilities": {"CMP-T": {"unit_cost": 1000, "max_capacity": cap}},
            }
        ]
        ru = {**rules, "total_budget": budget}
        p = build_all_plans(sc, ru, False)[2]  # Dengeli
        return decompose_stockout_root_causes(p, sc, ru)

    assert _single_sc(stock=40, cap=200, lt=3, budget=50000)[0].primary_cause == CAUSE_BUDGET
    assert _single_sc(stock=40, cap=30, lt=3, budget=500000)[0].primary_cause == CAUSE_CAPACITY
    assert _single_sc(stock=20, cap=200, lt=5, budget=500000)[0].primary_cause == CAUSE_LEAD_TIME

    # Eylemsizlik maliyeti: gerçek Senaryo 1'de daily_stockout_penalty_usd mevcuttur -> real_net_benefit > 0
    inact = compute_inaction_analysis(bal_plan, state)
    assert inact.real_penalty_available is True
    assert inact.real_inaction_penalty_usd == pytest.approx(1_578_000.0)
    assert inact.real_net_benefit_usd is not None and inact.real_net_benefit_usd > 0


# ---------------------------------------------------------------------------
# TEST E — SLA, Eskalasyon ve 30 dk Geri Alma Penceresi
# ---------------------------------------------------------------------------

def test_e_sla_breach_escalation_and_revert_window(scenario_bundle):
    state, rules, _ = scenario_bundle
    now = [datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)]
    clock = lambda: now[0]

    plan = {
        "name": "Test",
        "lines": [
            {"component": "CMP-103", "supplier": "SUP-04", "qty": 100, "unit_cost": 295},   # AUTO
            {"component": "CMP-101", "supplier": "SUP-06", "qty": 40, "unit_cost": 1490},   # MANAGER (SLA 30 dk)
            {"component": "CMP-105", "supplier": "SUP-02", "qty": 100, "unit_cost": 2600},  # CRISIS (SLA 10 dk)
        ],
        "components": [],
        "spend": 349100.0,
    }
    log = AuditLog(requires_reason=True, revert_window_min=30, clock=clock)
    log.detect("DIS-PORT-01")
    wf = ApprovalWorkflow(plan, state, rules, clock=clock)
    wf.sync_auto_executions(log)

    # +5 dk: ikisi de SLA içinde
    now[0] += timedelta(minutes=5)
    snaps5 = {s.target_id: s for s in wf.check_slas(log)}
    assert snaps5["CMP-101/SUP-06"].is_breached is False
    assert snaps5["CMP-101/SUP-06"].remaining_minutes == pytest.approx(25.0)
    assert snaps5["CMP-105/SUP-02"].remaining_minutes == pytest.approx(5.0)

    # +12 dk: CRISIS kararı SURESI_DOLDU, MANAGER hâlâ BEKLIYOR
    now[0] += timedelta(minutes=7)
    wf.check_slas(log)
    assert wf.items["CMP-105/SUP-02"].status == DecisionStatus.SURESI_DOLDU
    assert wf.items["CMP-101/SUP-06"].status == DecisionStatus.BEKLIYOR

    # +32 dk: MANAGER kararı Kriz Masasına ESKALE_EDILDI (otomatik onay/ret yapılmaz!)
    now[0] += timedelta(minutes=20)
    snaps32 = {s.target_id: s for s in wf.check_slas(log)}
    assert snaps32["CMP-101/SUP-06"].escalated_to == Level.CRISIS
    assert wf.items["CMP-101/SUP-06"].status == DecisionStatus.ESKALE_EDILDI
    assert wf.items["CMP-101/SUP-06"].current_level == Level.CRISIS
    assert any(e.action == ESCALATE and e.target == "CMP-101/SUP-06" for e in log.entries)
    assert any(e.action == SLA_BREACH for e in log.entries)

    # 30 dk geri alma penceresi doldu
    rev32 = wf.revert_status("CMP-103/SUP-04")
    assert rev32.can_revert is False and rev32.is_expired is True


# ---------------------------------------------------------------------------
# TEST F — Kısmi Onay, Ret ve Yeniden Planlama
# ---------------------------------------------------------------------------

def test_f_partial_approval_rejection_and_replan(scenario_bundle):
    state, rules, bal_plan = scenario_bundle
    session = PlanSession(active_plan=copy.deepcopy(bal_plan))
    lines = session.active_plan["lines"]
    k_app = f"{lines[0]['component']}/{lines[0]['supplier']}"
    k_rej = f"{lines[1]['component']}/{lines[1]['supplier']}"
    k_hld = f"{lines[2]['component']}/{lines[2]['supplier']}"

    prev = preview_partial_replan(
        session.active_plan,
        [
            LineDecision(k_app, LineAction.ONAYLA),
            LineDecision(k_rej, LineAction.REDDET, reason="Alternatif tedarikçi isteniyor"),
            LineDecision(k_hld, LineAction.BEKLET),
        ],
        state,
        rules,
    )
    after_keys = {f"{l['component']}/{l['supplier']}" for l in prev.after_plan["lines"]}
    assert k_app in after_keys
    assert k_rej not in after_keys
    assert k_hld in after_keys

    # Onaylanmış satır sessizce reddedilemez
    with pytest.raises(ValueError, match="sessizce reddedilemez"):
        preview_partial_replan(
            prev.after_plan,
            [LineDecision(k_app, LineAction.REDDET, reason="Vazgeçildi")],
            state,
            rules,
            previously_approved_keys={k_app},
        )

    log = AuditLog(requires_reason=True)
    log.detect("DIS-PORT-01")
    committed, _ = commit_partial_replan(session, prev, state, rules, log, actor="Kriz Masası")
    assert committed.committed is True
    assert any(e.action == APPROVE and e.target == k_app for e in log.entries)
    assert any(e.action == REJECT and e.target == k_rej for e in log.entries)


# ---------------------------------------------------------------------------
# TEST G — KPI Doğrulukları (Sabit Nakliye, Eksik Onay, Tekilleştirme, İsim)
# ---------------------------------------------------------------------------

def test_g_kpi_shipping_incomplete_approvals_and_deduplication(scenario_bundle):
    state, rules, _ = scenario_bundle
    now = [datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)]
    log = AuditLog(clock=lambda: now[0])
    log.detect("DIS-PORT-01")

    plan = {
        "name": "Test",
        "lines": [
            {"component": "CMP-103", "supplier": "SUP-04", "qty": 100, "unit_cost": 295},
            {"component": "CMP-101", "supplier": "SUP-06", "qty": 40, "unit_cost": 1490},
        ],
        "orders": [
            {"component": "CMP-103", "supplier": "SUP-04", "spend": 29500.0 + 2400.0},
            {"component": "CMP-101", "supplier": "SUP-06", "spend": 59600.0 + 6800.0},
        ],
        "components": [],
        "spend": 98300.0,
        "shipping": 9200.0,
    }

    # Sadece otonom satır yürütüldü; yönetici satırı eksik -> Kriz Karar Süresi None olmalı!
    now[0] += timedelta(minutes=3)
    log.auto_execute("CMP-103/SUP-04", level=Level.AUTO)
    kpis_inc = compute_kpis(plan, state, log, rules)
    assert get_kpi(kpis_inc, "Kriz Karar Süresi").value is None

    # Acil Maliyet Sapması sabit nakliye (9.200 $) dahil toplam maliyetle (98.300 $) hesaplanır
    base_total = 100 * 210 + 40 * 1200  # 69.000 $
    assert get_kpi(kpis_inc, "Acil Maliyet Sapması").value == pytest.approx(
        (98300.0 - base_total) / base_total * 100.0
    )

    # Yönetici satırı onaylanınca karar süresi tamamlanır (+10 dk)
    now[0] += timedelta(minutes=7)
    log.approve("CMP-101/SUP-06", "Tedarik Yöneticisi", Level.MANAGER)
    kpis_done = compute_kpis(plan, state, log, rules)
    assert get_kpi(kpis_done, "Kriz Karar Süresi").value == pytest.approx(10.0)
    assert get_kpi(kpis_done, "Otonom Öneri Kabul Oranı").value == pytest.approx(100.0)
    assert get_kpi(kpis_done, "Otonom Karar İsabeti").name == "Otonom Öneri Kabul Oranı"


# ---------------------------------------------------------------------------
# TEST H — Karar Son Saati ve Erteleme Maliyeti
# ---------------------------------------------------------------------------

def test_h_decision_deadline_and_delay_scenarios(scenario_bundle):
    state, rules, _ = scenario_bundle
    dl = analyze_decision_deadlines(state, rules, profile_name="Dengeli (önerilen)")
    assert dl.data_sufficient is True
    assert len(dl.delay_scenarios) == 3

    by_cid = {d.component_id: d for d in dl.component_deadlines}
    # CMP-105: stok 21, tüketim 7 (DOS=3.0), en hızlı SUP-02 (2 gün), tampon 0.5 -> 0.5 gün!
    assert by_cid["CMP-105"].latest_safe_order_day == pytest.approx(0.5)

    # Stok artışı ve teslimat kısalması son saati tutarlı artırır
    s_alt = copy.deepcopy(state)
    for c in s_alt["components"]:
        if c["id"] == "CMP-105":
            c["current_stock"] = 35  # DOS 3.0 -> 5.0 (+2.0 gün)
    dl_alt = analyze_decision_deadlines(s_alt, rules)
    by_cid_alt = {d.component_id: d for d in dl_alt.component_deadlines}
    assert by_cid_alt["CMP-105"].latest_safe_order_day == pytest.approx(2.5)

    # Erteleme arttıkça (0 -> 1 -> 2 gün) 14G duruş cezası veya kritik stoksuz gün kötüleşir
    p0, p1, p2 = dl.delay_scenarios
    assert p2.penalty_total >= p1.penalty_total >= p0.penalty_total


def test_whatif_preset_to_changes_and_low_criticality_weight(scenario_bundle):
    from engine.whatif import PRESETS, apply_scenario_changes, preset_to_changes
    from engine.ybs_rules import resolve_ybs_rules

    state, rules, _ = scenario_bundle
    r_obj = resolve_ybs_rules(rules, state)
    assert "LOW" in r_obj.criticality_weights and r_obj.criticality_weights["LOW"] > 0

    for name, preset in PRESETS.items():
        st_copy = clone(state)
        ru_copy = dict(rules)
        changes = preset_to_changes(preset)
        assert changes, f"Preset boş dönüştü: {name}"
        apply_scenario_changes(st_copy, ru_copy, changes)

