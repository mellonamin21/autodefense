"""tests/test_scenario_compliance_and_fixes.py - Senaryo 1 uyumu ve denetim düzeltmeleri regresyon testleri."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from engine.allocate import CRIT_RANK, MIN_COVER_DAYS, compute_needs, evaluate, fit_budget
from engine.audit import ESCALATE, SLA_BREACH, AuditLog
from engine.governance import Level, evaluate_plan_governance
from engine.insights import _DEFAULT_CRIT_WEIGHTS, route_shifts
from engine.inventory import analyze_components
from engine.kpi import compute_kpis, get_kpi
from engine.loader import (
    SYNTHETIC_DATA_PATH,
    clone,
    load_rules,
    load_state,
    validate_state,
)
from engine.override import OverrideRequest, PlanSession, commit_override, preview_override
from engine.plans import build_all_plans
from engine.replan import LineAction, LineDecision, commit_partial_replan, preview_partial_replan
from engine.tradeoff import CAUSE_BUDGET, CAUSE_CAPACITY, CAUSE_PROFILE, decompose_stockout_root_causes
from engine.whatif import apply_scenario_changes
from engine.workflow import ApprovalWorkflow, DecisionStatus

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")


def _naive_fit_budget(state, weights, budget, include_transit=False, use_penalty=True):
    coverage = {c["id"]: c["target_coverage_days"] for c in state["components"]}
    rank = {c["id"]: CRIT_RANK.get(c["criticality_level"], 1) for c in state["components"]}
    pen_of = {c["id"]: c["daily_stockout_penalty_usd"] for c in state["components"]}
    full_plan = evaluate(state, weights, coverage, include_transit, use_penalty)
    plan = full_plan
    while plan["spend"] > budget:
        needs = compute_needs(state, coverage, include_transit)
        cand = [k for k in coverage if coverage[k] > MIN_COVER_DAYS and needs[k] > 0]
        if not cand:
            break
        k = min(cand, key=lambda x: (rank[x], pen_of[x]))
        coverage[k] -= 1
        plan = evaluate(state, weights, coverage, include_transit, use_penalty)
    plan["budget_exceeded"] = plan["spend"] > budget
    plan["unconstrained_spend"] = full_plan["spend"]
    plan["unconstrained_penalty"] = full_plan["penalty_total"]
    plan["coverage"] = coverage
    plan["reductions"] = [
        f'{c["id"]}: {c["target_coverage_days"]} → {coverage[c["id"]]} gün'
        for c in state["components"] if coverage[c["id"]] < c["target_coverage_days"]
    ]
    return plan


def test_incremental_fit_budget_exact_equivalence():
    for path in (None, ROOT / SYNTHETIC_DATA_PATH):
        state = load_state() if path is None else load_state(path)
        rules = load_rules(state)
        for include_transit in (False, True):
            for weights, use_pen in (((0.40, 0.30, 0.30), True), ((0.70, 0.10, 0.20), False)):
                fast = fit_budget(state, weights, rules["total_budget"], include_transit, use_pen)
                naive = _naive_fit_budget(state, weights, rules["total_budget"], include_transit, use_pen)
                assert fast == naive


def test_kpi_decision_time_no_deadlock_and_test1c_auto_share():
    state = load_state()
    rules = load_rules(state)
    bal = {p["name"]: p for p in build_all_plans(clone(state), dict(rules), False)}["Dengeli (önerilen)"]
    gov = evaluate_plan_governance(bal, state, rules)

    now = [datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)]
    log = AuditLog(clock=lambda: now[0])
    log.detect("DIS-PORT-01")

    # 1) Otonom satırlar yürütülür
    now[0] += timedelta(minutes=1)
    for item in gov["queue"][Level.AUTO]:
        log.auto_execute(
            item["key"],
            level=item["level"],
            auto_total=gov["auto_lines_total"],
            auto_limit=rules["auto_limit"],
        )

    # 2) Yönetici/Kriz satırları + PLAN_KAPISI onaylanır
    now[0] += timedelta(minutes=6)
    for item in gov["queue"][Level.MANAGER] + gov["queue"][Level.CRISIS]:
        log.approve(item["key"], "Kriz Masası", item["level"])
    log.approve("PLAN_KAPISI", "Kriz Masası", gov["plan_level"])

    kpis = compute_kpis(bal, state, log, rules, gov_result=gov)
    decision_kpi = get_kpi(kpis, "Kriz Karar Süresi")
    auto_share_kpi = get_kpi(kpis, "Otonom Sipariş Payı")
    assert decision_kpi.value == pytest.approx(7.0)
    assert decision_kpi.ok is True
    assert auto_share_kpi.value == pytest.approx(2 / 6 * 100.0)

    # TEST-1C (30.000 $): S-08 otonomu kilitleyince Otonom Sipariş Payı %0'a düşer
    rules_1c = {**rules, "auto_limit": 30000}
    kpis_1c = compute_kpis(bal, state, log, rules_1c)
    assert get_kpi(kpis_1c, "Otonom Sipariş Payı").value == pytest.approx(0.0)


def test_root_cause_profile_vs_budget_no_false_positive():
    orig = load_state()
    r_big = {**load_rules(orig), "total_budget": 2_000_000}
    s1a = clone(orig)
    apply_scenario_changes(s1a, dict(r_big), orig["stress_test_presets"][0]["changes"])
    econ_big = {p["name"]: p for p in build_all_plans(s1a, r_big, False)}["En Ekonomik"]

    rcs = {rc.component_id: rc for rc in decompose_stockout_root_causes(econ_big, s1a, r_big)}
    assert "CMP-101" in rcs
    assert rcs["CMP-101"].primary_cause == CAUSE_PROFILE
    assert rcs["CMP-101"].solvable_by_budget is False
    assert CAUSE_BUDGET not in rcs["CMP-101"].contributing_causes

    # Tüm aktif tedarikçilerin kapasitesi 0 ise CAUSE_CAPACITY dönmeli
    s_zero = clone(orig)
    for sup in s_zero["suppliers"]:
        for cap in sup["capabilities"].values():
            cap["max_capacity"] = 0
    zero_plan = {p["name"]: p for p in build_all_plans(s_zero, load_rules(s_zero), False)}["Dengeli (önerilen)"]
    rcs_zero = decompose_stockout_root_causes(zero_plan, s_zero, load_rules(s_zero))
    assert rcs_zero and all(rc.primary_cause == CAUSE_CAPACITY for rc in rcs_zero)


def test_override_role_escalation_protection_and_unconstrained_preserved():
    state = load_state()
    rules = load_rules(state)
    bal = {p["name"]: p for p in build_all_plans(clone(state), dict(rules), False)}["Dengeli (önerilen)"]
    orig_unconstrained = bal["unconstrained_spend"]
    session = PlanSession(active_plan=copy.deepcopy(bal))
    log = AuditLog(requires_reason=True)
    log.detect("DIS-PORT-01")

    target_101 = next(l for l in bal["lines"] if l["component"] == "CMP-101" and l["supplier"] == "SUP-03")
    req_mgr = OverrideRequest(
        component_id="CMP-101",
        old_supplier_id="SUP-03",
        new_supplier_id="SUP-06",
        new_quantity=target_101["qty"],
        actor="Tedarik Yöneticisi",  # Plan seviyesi CRISIS olduğu için reddedilmeli
        reason="Alternatif rota denemesi",
        reoptimize_remaining=False,
    )
    prev = preview_override(session.active_plan, state, rules, req_mgr, audit_log=log)
    assert prev.after_plan["unconstrained_spend"] == pytest.approx(orig_unconstrained)
    with pytest.raises(ValueError, match="yetkili değil"):
        commit_override(session, prev, state, rules, log)


def test_partial_replan_round2_and_stale_snapshot_guard():
    state = load_state()
    rules = load_rules(state)
    bal = {p["name"]: p for p in build_all_plans(clone(state), dict(rules), False)}["Dengeli (önerilen)"]
    session = PlanSession(active_plan=copy.deepcopy(bal))
    log = AuditLog(requires_reason=True)
    log.detect("DIS-PORT-01")

    lines = session.active_plan["lines"]
    k0 = f"{lines[0]['component']}/{lines[0]['supplier']}"
    k1 = f"{lines[1]['component']}/{lines[1]['supplier']}"
    k2 = f"{lines[2]['component']}/{lines[2]['supplier']}"

    prev1 = preview_partial_replan(
        session.active_plan,
        [LineDecision(k0, LineAction.ONAYLA), LineDecision(k1, LineAction.REDDET, reason="Rota değişimi")],
        state,
        rules,
    )
    commit_partial_replan(session, prev1, state, rules, log, actor="Kriz Masası")

    # Bayat önizleme tekrar uygulanamamalı
    with pytest.raises(ValueError, match="değişti"):
        commit_partial_replan(session, prev1, state, rules, log, actor="Kriz Masası")

    # 2. tur: k0 zaten onaylıyken k0=ONAYLA + k2=ONAYLA tekrar çökmemeli
    prev2 = preview_partial_replan(
        session.active_plan,
        [LineDecision(k0, LineAction.ONAYLA), LineDecision(k2, LineAction.ONAYLA)],
        state,
        rules,
        previously_approved_keys={k0},
    )
    committed2, _ = commit_partial_replan(session, prev2, state, rules, log, actor="Kriz Masası")
    assert committed2.committed is True


def test_workflow_sync_from_audit_log_prevents_false_sla_breach():
    state = load_state()
    rules = load_rules(state)
    bal = {p["name"]: p for p in build_all_plans(clone(state), dict(rules), False)}["Dengeli (önerilen)"]
    now = [datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)]
    clock = lambda: now[0]

    log = AuditLog(clock=clock)
    log.detect("DIS-PORT-01")
    wf = ApprovalWorkflow(bal, state, rules, clock=clock)

    # Başka panelden (ybs_views) tüm satırları ve PLAN_KAPISI'nı onayla
    for key, item in wf.items.items():
        log.approve(key, "Kriz Masası", item.current_level)

    wf.sync_from_audit_log(log)
    assert all(item.status == DecisionStatus.ONAYLANDI for item in wf.items.values())

    # 45 dk ilerlet -> hiçbir onaylı kalem için sahte SLA ihlali veya eskalasyon yazılmamalı
    now[0] += timedelta(minutes=45)
    snaps = wf.check_slas(log)
    assert snaps == []
    assert not any(e.action in (SLA_BREACH, ESCALATE) for e in log.entries)


def test_inventory_minimal_pdf_json_and_loader_validations():
    minimal = clone(load_state())
    minimal["governance_rules"] = {
        "auto_approve_budget_limit": 50000,
        "manager_approve_budget_limit": 250000,
        "max_acceptable_risk_for_auto": 0.25,
    }
    rows = analyze_components(minimal)
    assert len(rows) == 5

    # Yinelenen ID ve negatif safety_stock reddedilmeli
    dup = clone(load_state())
    dup["components"].append(copy.deepcopy(dup["components"][0]))
    with pytest.raises(ValueError, match="Yinelenen"):
        validate_state(dup)

    neg_ss = clone(load_state())
    neg_ss["components"][0]["safety_stock"] = -5
    with pytest.raises(ValueError, match="safety_stock"):
        validate_state(neg_ss)


def test_insights_route_shifts_no_redundant_arrival_and_low_weight():
    assert _DEFAULT_CRIT_WEIGHTS["LOW"] == pytest.approx(0.5)
    orig = load_state()
    rules = load_rules(orig)
    base_bal = {p["name"]: p for p in build_all_plans(clone(orig), dict(rules), False)}["Dengeli (önerilen)"]
    s1a = clone(orig)
    apply_scenario_changes(s1a, dict(rules), orig["stress_test_presets"][0]["changes"])
    p1a = {p["name"]: p for p in build_all_plans(s1a, dict(rules), False)}["Dengeli (önerilen)"]
    shifts = route_shifts(base_bal, p1a)
    assert not any("2.8 → 2.8" in msg for msg in shifts)


def test_app_renders_all_scenario_views_and_zero_capacity_safe():
    at = AppTest.from_file(APP_PATH, default_timeout=25)
    at.run()
    assert not at.exception

    # Yeni bağlanan tüm senaryo görünümleri ekranda olmalı
    subheaders = [s.value for s in at.subheader]
    assert any("Darboğaz tespiti" in s for s in subheaders)
    assert any("alternatif tedarikçi" in s.lower() for s in subheaders)
    assert any("stok projeksiyonu" in s.lower() for s in subheaders)
    assert any("Canlı etki paneli" in s for s in subheaders)
    assert any("As-Is → To-Be" in s for s in subheaders)
    assert any("Akıllı Kriz Karar Destek" in s for s in subheaders)

    # Toplu otonom yürütme butonu hatasız çalışır ve ikinci turda çift yürütmeye düşmez
    at.button(key="ybs_batch_auto").click().run()
    assert not at.exception
    assert not any(b.key == "ybs_batch_auto" for b in at.button)

    # TEST-1A, TEST-1B, TEST-1C hatasız çalışır
    for preset_code in ("TEST-1A", "TEST-1B", "TEST-1C"):
        opt = next(o for o in at.selectbox(key="scenario_selector").options if preset_code in o)
        at.selectbox(key="scenario_selector").set_value(opt).run()
        assert not at.exception

    # Sentetik veri + tam tedarik kesintisi (sıfır kapasite -> boş gov["lines"]) process_views'ı çökertmemeli
    at.sidebar.radio(key="dataset_mode").set_value("Sentetik Veri (40 bileşen, 20 tedarikçi, 60 senaryo)").run()
    assert not at.exception
    at.selectbox(key="syn_scen_cat").set_value("Alternatif Tedarikçi Kalmaması").run()
    at.text_input(key="syn_scen_q").set_value("SYN-SCEN-057").run()
    at.button(key="btn_apply_syn_scen").click().run()
    assert not at.exception


def test_ux_audit_regressions_fixed():
    from engine.tradeoff import run_budget_scenarios

    # 1) Bütçe eğrisi +%30'da hâlâ 2 kritik gün varken yanlış plato iddiası yazmamalı
    orig = load_state()
    rules = load_rules(orig)
    td = run_budget_scenarios(orig, rules, profile_name="Dengeli (önerilen)")
    assert td.points[-1].critical_stockout_days > 0
    assert "ek kritik gün kazandırmaz" not in td.recommendation_note

    # 2) Sıfır kapasite durumunda route_shifts "sipariş ihtiyacı kalmadı" dememeli
    base_bal = {p["name"]: p for p in build_all_plans(clone(orig), dict(rules), False)}["Dengeli (önerilen)"]
    s_zero = clone(orig)
    for sup in s_zero["suppliers"]:
        for cap in sup["capabilities"].values():
            cap["max_capacity"] = 0
    zero_bal = {p["name"]: p for p in build_all_plans(s_zero, dict(rules), False)}["Dengeli (önerilen)"]
    shifts_zero = route_shifts(base_bal, zero_bal)
    assert shifts_zero
    assert not any("sipariş ihtiyacı kalmadı" in m for m in shifts_zero)
    assert any("karşılanamıyor" in m for m in shifts_zero)

    # 3) Başlangıç yüklemesinde: kriz özet şeridi görünür (önerilen En Ekonomik: 1.077.000 $ ceza önlenir), otonom yürütülmeden yeşil "karara bağlandı" çıkmaz
    at = AppTest.from_file(APP_PATH, default_timeout=25)
    at.run()
    assert not at.exception
    assert any("DIS-PORT-01" in info.value and "1.077.000 $" in info.value for info in at.info)
    assert not any("Tüm Seviye 0 otonom satırlar denetim izinde karara bağlandı." in s.value for s in at.success)

    # 4) +35 dk SLA ihlali/eskalasyonu aynı rerun'da AuditLog'a yansımalı; Saati Sıfırla gelecek kayıtları temizlemeli
    at.button(key="ds_clk_35").click().run()
    assert not at.exception
    log_after_35 = at.session_state["ybs_audit_log"]
    assert any(e.action == SLA_BREACH for e in log_after_35.entries)
    assert any(e.action == ESCALATE for e in log_after_35.entries)
    at.button(key="ds_clk_reset").click().run()
    assert not at.exception
    log_after_reset = at.session_state["ybs_audit_log"]
    assert not any(e.action in (SLA_BREACH, ESCALATE) for e in log_after_reset.entries)

    # 5) TEST-1C -> Sıfırla sonrası rule_auto_limit açıkça 50000'e döner; Sentetik Veri'de rule_total_budget 2600000 olur
    test1c = next(o for o in at.selectbox(key="scenario_selector").options if "TEST-1C" in o)
    at.selectbox(key="scenario_selector").set_value(test1c).run()  # TEST-1C
    assert at.session_state["rule_auto_limit"] == 30000
    default_opt = next(o for o in at.selectbox(key="scenario_selector").options if "Başlangıç" in o)
    at.selectbox(key="scenario_selector").set_value(default_opt).run()  # Sıfırla (başlangıç krizi)
    assert at.session_state["rule_auto_limit"] == 50000
    at.sidebar.radio(key="dataset_mode").set_value("Sentetik Veri (40 bileşen, 20 tedarikçi, 60 senaryo)").run()
    assert at.session_state["rule_total_budget"] == 2600000
