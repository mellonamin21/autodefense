"""tests/test_plan_recommendation.py - Toplam kayıp (14G) ve dinamik öneri seçimi TDD testleri."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from engine.loader import (
    SYNTHETIC_DATA_PATH,
    SYNTHETIC_SCENARIOS_PATH,
    clone,
    load_rules,
    load_scenarios,
    load_state,
)
from engine.override import OverrideRequest, PlanSession, commit_override, preview_override, rebuild_plan_from_lines
from engine.plans import apply_plan_recommendations, build_all_plans, plan_display_name, plan_report_csv
from engine.whatif import apply_scenario_changes

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")


def test_total_loss_equals_spend_plus_penalty_and_baseline_values_unchanged():
    state = load_state()
    rules = load_rules(state)
    plans = build_all_plans(clone(state), dict(rules), False)

    # Profil anahtarları kesinlikle korunur, görüntü etiketinde statik "(önerilen)" temizlenir
    assert [p["name"] for p in plans] == ["En Hızlı", "En Ekonomik", "Dengeli (önerilen)"]
    assert [p["display_name"] for p in plans] == ["En Hızlı", "En Ekonomik", "Dengeli"]
    assert plan_display_name("Dengeli (önerilen)") == "Dengeli"
    assert plan_display_name("En Ekonomik") == "En Ekonomik"

    by_name = {p["name"]: p for p in plans}
    expected = {
        "En Hızlı": (340620, 591000, 262, 931620),
        "En Ekonomik": (339180, 501000, 244, 840180),
        "Dengeli (önerilen)": (336570, 591000, 262, 927570),
    }
    for name, (spend, pen, unmet, loss) in expected.items():
        p = by_name[name]
        assert p["spend"] == pytest.approx(spend)
        assert p["penalty_total"] == pytest.approx(pen)
        assert p["unmet_total"] == unmet
        assert p["total_loss"] == pytest.approx(p["spend"] + p["penalty_total"])
        assert p["total_loss"] == pytest.approx(loss)


def test_recommendation_selection_original_presets_and_synthetic_flip():
    base = load_state()
    rules = load_rules(base)

    # Orijinal veri + TEST-1A / 1B / 1C -> tümünde En Ekonomik önerilir
    cases = [("BASLANGIC", clone(base), dict(rules))]
    for preset in base["stress_test_presets"]:
        s = clone(base)
        r = dict(rules)
        apply_scenario_changes(s, r, preset["changes"])
        cases.append((preset["id"], s, r))

    for label, s, r in cases:
        plans = build_all_plans(s, r, False)
        recs = [p for p in plans if p["is_recommended"]]
        assert len(recs) == 1, f"{label}: tam 1 önerilen plan olmalı"
        assert recs[0]["name"] == "En Ekonomik", f"{label}: En Ekonomik önerilmeli"
        assert recs[0]["recommendation_reason"].strip()
        assert "\n" not in recs[0]["recommendation_reason"]
        for p in plans:
            if not p["is_recommended"]:
                assert p["recommendation_reason"] == ""

    # Sentetik SYN-SCEN-038 (Çoklu Kriz): Dengeli toplam kayıpta daha düşük -> öneri Dengeli'ye döner
    syn = load_state(ROOT / SYNTHETIC_DATA_PATH)
    syn_r = load_rules(syn)
    sc38 = next(sc for sc in load_scenarios(ROOT / SYNTHETIC_SCENARIOS_PATH) if sc["id"] == "SYN-SCEN-038")
    s38 = clone(syn)
    r38 = dict(syn_r)
    apply_scenario_changes(s38, r38, sc38["changes"])
    plans38 = build_all_plans(s38, r38, False)
    rec38 = next(p for p in plans38 if p["is_recommended"])
    assert rec38["name"] == "Dengeli (önerilen)"
    assert rec38["display_name"] == "Dengeli"


def test_tie_breaking_prefers_lower_risk_then_penalty_then_balanced():
    # 1) Toplam kayıp eşit (kayan nokta toleransı dahil) -> daha düşük rota riski seçilir
    tied_risk = [
        {"name": "En Hızlı", "spend": 100000.0, "penalty_total": 50000.0, "risk": 0.20, "unmet_total": 10, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
        {"name": "En Ekonomik", "spend": 100000.0 + 1e-9, "penalty_total": 50000.0, "risk": 0.12, "unmet_total": 10, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
        {"name": "Dengeli (önerilen)", "spend": 110000.0, "penalty_total": 50000.0, "risk": 0.05, "unmet_total": 10, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
    ]
    apply_plan_recommendations(tied_risk)
    winner = next(p for p in tied_risk if p["is_recommended"])
    assert winner["name"] == "En Ekonomik"
    assert "risk" in winner["recommendation_reason"].lower()

    # 2) Toplam kayıp ve risk eşit -> daha düşük ceza tercih edilir
    tied_pen = [
        {"name": "En Hızlı", "spend": 90000.0, "penalty_total": 60000.0, "risk": 0.15, "unmet_total": 10, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
        {"name": "En Ekonomik", "spend": 110000.0, "penalty_total": 40000.0, "risk": 0.15, "unmet_total": 10, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
        {"name": "Dengeli (önerilen)", "spend": 95000.0, "penalty_total": 55000.0, "risk": 0.15, "unmet_total": 10, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
    ]
    apply_plan_recommendations(tied_pen)
    assert next(p for p in tied_pen if p["is_recommended"])["name"] == "En Ekonomik"

    # 3) Tüm metrikler birebir eşit -> nötr varsayılan olarak Dengeli seçilir
    full_tie = [
        {"name": "En Hızlı", "spend": 100000.0, "penalty_total": 50000.0, "risk": 0.15, "unmet_total": 10, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
        {"name": "En Ekonomik", "spend": 100000.0, "penalty_total": 50000.0, "risk": 0.15, "unmet_total": 10, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
        {"name": "Dengeli (önerilen)", "spend": 100000.0, "penalty_total": 50000.0, "risk": 0.15, "unmet_total": 10, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
    ]
    apply_plan_recommendations(full_tie)
    winner_tie = next(p for p in full_tie if p["is_recommended"])
    assert winner_tie["name"] == "Dengeli (önerilen)"
    assert "aynı" in winner_tie["recommendation_reason"].lower()


def test_zero_penalty_and_no_orders_edge_cases():
    # Ceza = 0 -> en düşük harcamalı plan seçilir
    zero_pen = [
        {"name": "En Hızlı", "spend": 120000.0, "penalty_total": 0.0, "risk": 0.10, "unmet_total": 0, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
        {"name": "En Ekonomik", "spend": 95000.0, "penalty_total": 0.0, "risk": 0.14, "unmet_total": 0, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
        {"name": "Dengeli (önerilen)", "spend": 105000.0, "penalty_total": 0.0, "risk": 0.11, "unmet_total": 0, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
    ]
    apply_plan_recommendations(zero_pen)
    w_zero = next(p for p in zero_pen if p["is_recommended"])
    assert w_zero["name"] == "En Ekonomik"
    assert w_zero["total_loss"] == pytest.approx(95000.0)
    assert "ceza" in w_zero["recommendation_reason"].lower()

    # Hiç sipariş gerekmiyor (harcama=0, ceza=0)
    no_need = [
        {"name": "En Hızlı", "spend": 0.0, "penalty_total": 0.0, "risk": 0.0, "unmet_total": 0, "budget_exceeded": False, "overrun_pct": 0.0, "lines": []},
        {"name": "En Ekonomik", "spend": 0.0, "penalty_total": 0.0, "risk": 0.0, "unmet_total": 0, "budget_exceeded": False, "overrun_pct": 0.0, "lines": []},
        {"name": "Dengeli (önerilen)", "spend": 0.0, "penalty_total": 0.0, "risk": 0.0, "unmet_total": 0, "budget_exceeded": False, "overrun_pct": 0.0, "lines": []},
    ]
    apply_plan_recommendations(no_need)
    w_none = next(p for p in no_need if p["is_recommended"])
    assert w_none["name"] == "Dengeli (önerilen)"
    assert w_none["total_loss"] == pytest.approx(0.0)
    assert "sipariş" in w_none["recommendation_reason"].lower()

    # Hiç sipariş oluşturulamadı (tüm kapasiteler 0, ceza > 0)
    s_zero = clone(load_state())
    for sup in s_zero["suppliers"]:
        for cap in sup["capabilities"].values():
            cap["max_capacity"] = 0
    plans_zero = build_all_plans(s_zero, load_rules(s_zero), False)
    w_cap = next(p for p in plans_zero if p["is_recommended"])
    assert w_cap["name"] == "Dengeli (önerilen)"
    assert w_cap["spend"] == pytest.approx(0.0)
    assert w_cap["total_loss"] == pytest.approx(w_cap["penalty_total"])
    assert "sipariş" in w_cap["recommendation_reason"].lower()


def test_budget_priority_and_all_over_budget_warning():
    # Karar 2: Bütçe içinde kalan plan önceliklidir (daha düşük kayıplı bütçe aşan plana göre)
    mixed = [
        {"name": "En Hızlı", "spend": 400000.0, "penalty_total": 100000.0, "risk": 0.10, "unmet_total": 20, "budget_exceeded": True, "overrun_pct": 14.29, "lines": [{"x": 1}]},
        {"name": "En Ekonomik", "spend": 340000.0, "penalty_total": 200000.0, "risk": 0.15, "unmet_total": 40, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
        {"name": "Dengeli (önerilen)", "spend": 345000.0, "penalty_total": 250000.0, "risk": 0.12, "unmet_total": 50, "budget_exceeded": False, "overrun_pct": 0.0, "lines": [{"x": 1}]},
    ]
    apply_plan_recommendations(mixed)
    w_mixed = next(p for p in mixed if p["is_recommended"])
    assert w_mixed["name"] == "En Ekonomik"
    assert "bütçe" in w_mixed["recommendation_reason"].lower()

    # Hiçbiri bütçe içinde değilse -> en düşük toplam kayıplı açık bütçe uyarısıyla önerilir
    all_over = [
        {"name": "En Hızlı", "spend": 450000.0, "penalty_total": 300000.0, "risk": 0.10, "unmet_total": 40, "budget_exceeded": True, "overrun_pct": 28.57, "lines": [{"x": 1}]},
        {"name": "En Ekonomik", "spend": 380000.0, "penalty_total": 280000.0, "risk": 0.15, "unmet_total": 35, "budget_exceeded": True, "overrun_pct": 8.57, "lines": [{"x": 1}]},
        {"name": "Dengeli (önerilen)", "spend": 410000.0, "penalty_total": 310000.0, "risk": 0.12, "unmet_total": 45, "budget_exceeded": True, "overrun_pct": 17.14, "lines": [{"x": 1}]},
    ]
    apply_plan_recommendations(all_over)
    w_over = next(p for p in all_over if p["is_recommended"])
    assert w_over["name"] == "En Ekonomik"
    assert "bütçe" in w_over["recommendation_reason"].lower()
    assert "uyarı" in w_over["recommendation_reason"].lower() or "aş" in w_over["recommendation_reason"].lower()

    # Gerçek sentetik SYN-SCEN-045 (tüm planlar bütçeyi aşıyor)
    syn = load_state(ROOT / SYNTHETIC_DATA_PATH)
    syn_r = load_rules(syn)
    sc45 = next(sc for sc in load_scenarios(ROOT / SYNTHETIC_SCENARIOS_PATH) if sc["id"] == "SYN-SCEN-045")
    s45 = clone(syn)
    r45 = dict(syn_r)
    apply_scenario_changes(s45, r45, sc45["changes"])
    plans45 = build_all_plans(s45, r45, False)
    assert all(p["budget_exceeded"] for p in plans45)
    w45 = next(p for p in plans45 if p["is_recommended"])
    assert w45["name"] == "En Ekonomik"
    assert "bütçe" in w45["recommendation_reason"].lower()


def test_rebuild_plan_from_lines_sets_total_loss():
    state = load_state()
    rules = load_rules(state)
    plan = build_all_plans(clone(state), dict(rules), False)[1]
    rebuilt = rebuild_plan_from_lines(
        plan["lines"],
        state,
        rules,
        coverage=plan["coverage"],
        plan_name=plan["name"],
        weights=plan["weights"],
    )
    assert rebuilt["total_loss"] == pytest.approx(rebuilt["spend"] + rebuilt["penalty_total"])


def test_ui_default_recommended_display_csv_and_manual_selection_preserved():
    # 1) İlk açılışta varsayılan seçili plan önerilen plan (En Ekonomik) olmalı
    at = AppTest.from_file(APP_PATH, default_timeout=25)
    at.run()
    assert not at.exception
    assert at.selectbox(key="selected_plan_name").value == "En Ekonomik"

    # Kart başlıklarında "Dengeli (önerilen)" çelişkisi olmamalı; 14G tahmini toplam kayıp görünmeli
    md_texts = [m.value for m in at.markdown]
    assert not any("### Dengeli (önerilen)" in t for t in md_texts)
    assert any("En Ekonomik" in t and "Önerilen" in t for t in md_texts)
    assert any("14G tahmini toplam kayıp ($)" == m.label for m in at.metric)

    # CSV çıktısında ekranla aynı harcama, ceza ve 14G tahmini toplam kayıp bulunmalı
    state = load_state()
    econ = {p["name"]: p for p in build_all_plans(clone(state), load_rules(state), False)}["En Ekonomik"]
    csv_text = plan_report_csv(econ)
    assert "339180" in csv_text or "339,180" in csv_text or "339.180" in csv_text
    assert "501000" in csv_text or "501,000" in csv_text or "501.000" in csv_text
    assert "840180" in csv_text or "840,180" in csv_text or "840.180" in csv_text

    # 2) Kullanıcı elle "Dengeli (önerilen)" seçip bir otonom yürütme yaptıktan sonra
    #    senaryo/parametre değişse bile elle seçilen plan beklenmedik şekilde sıfırlanmamalı
    at.selectbox(key="selected_plan_name").set_value("Dengeli (önerilen)").run()
    assert not at.exception
    assert at.selectbox(key="selected_plan_name").value == "Dengeli (önerilen)"

    # Otonom yürütme yap -> AuditLog'a yazılır
    at.button(key="ybs_batch_auto").click().run()
    assert not at.exception
    entries_before = len(at.session_state["ybs_audit_log"].entries)
    assert entries_before >= 3

    # TEST-1A uygula -> öneri En Ekonomik olsa da kullanıcının elle seçtiği Dengeli ve AuditLog korunmalı
    test1a = next(o for o in at.selectbox(key="scenario_selector").options if "TEST-1A" in o)
    at.selectbox(key="scenario_selector").set_value(test1a).run()
    assert not at.exception
    assert at.selectbox(key="selected_plan_name").value == "Dengeli (önerilen)"
    assert len(at.session_state["ybs_audit_log"].entries) == entries_before

    # 3) Sentetik veriye geçince otomatik varsayılan önerilen planı takip eder;
    #    SYN-SCEN-038'de öneri Dengeli'ye döner, ardından kullanıcı elle En Hızlı seçip
    #    başka senaryoya geçince elle seçimi korunur
    at.sidebar.radio(key="dataset_mode").set_value("Sentetik Veri (40 bileşen, 20 tedarikçi, 60 senaryo)").run()
    assert not at.exception
    assert at.selectbox(key="selected_plan_name").value == "En Ekonomik"

    at.selectbox(key="syn_scen_cat").set_value("Çoklu Kriz").run()
    at.text_input(key="syn_scen_q").set_value("SYN-SCEN-038").run()
    at.button(key="btn_apply_syn_scen").click().run()
    assert not at.exception
    assert at.selectbox(key="selected_plan_name").value == "Dengeli (önerilen)"

    # Şimdi kullanıcı elle "En Hızlı" seçsin ve ardından En Ekonomik öneren başka bir senaryoya geçsin
    at.selectbox(key="selected_plan_name").set_value("En Hızlı").run()
    assert not at.exception
    at.selectbox(key="syn_scen_cat").set_value("Yetersiz Bütçe").run()
    at.text_input(key="syn_scen_q").set_value("SYN-SCEN-045").run()
    at.button(key="btn_apply_syn_scen").click().run()
    assert not at.exception
    assert at.selectbox(key="selected_plan_name").value == "En Hızlı"


def test_ui_override_and_approvals_preserved_when_recommendation_does_not_alter_selected_plan():
    at = AppTest.from_file(APP_PATH, default_timeout=25)
    at.run()
    assert not at.exception

    # Kullanıcı elle Dengeli planı seçer ve kapalı döngü override uygular
    at.selectbox(key="selected_plan_name").set_value("Dengeli (önerilen)").run()
    assert not at.exception
    at.selectbox(key="ds_ov_line").set_value("CMP-101/SUP-03").run()
    at.selectbox(key="ds_ov_sup_CMP-101/SUP-03").set_value("SUP-06").run()
    at.text_input(key="ds_ov_reason").set_value("Rota çeşitlendirmesi için SUP-06 seçildi").run()
    at.button(key="ds_ov_preview_btn").click().run()
    assert not at.exception
    at.button(key="ds_ov_commit_btn").click().run()
    assert not at.exception

    assert len(at.session_state["ds_session"].history) == 1
    audit_count_after_override = len(at.session_state["ybs_audit_log"].entries)

    # Yeniden çalıştırma / filtre etkileşimi sonrası elle seçilen plan, override geçmişi ve denetim izi korunmalı
    at.text_input(key="filter_comp_q").set_value("CMP-101").run()
    assert not at.exception
    assert at.selectbox(key="selected_plan_name").value == "Dengeli (önerilen)"
    assert len(at.session_state["ds_session"].history) == 1
    assert len(at.session_state["ybs_audit_log"].entries) == audit_count_after_override

    # Sentetik veride aktif onay varken öneri değişse bile aktif plan ve AuditLog beklenmedik şekilde sıfırlanmaz
    at.sidebar.radio(key="dataset_mode").set_value("Sentetik Veri (40 bileşen, 20 tedarikçi, 60 senaryo)").run()
    assert not at.exception
    assert at.selectbox(key="selected_plan_name").value == "En Ekonomik"
    # Kullanıcı YBS formundan Plan Kapısı / Yönetici onayı kaydeder -> ardından öneriyi Dengeli'ye çeviren SYN-SCEN-038 uygular
    at.session_state["ybs_audit_log"].approve("PLAN_KAPISI", "Kriz Masası", 2, "Sentetik başlangıç onayı")
    at.run()
    assert not at.exception
    syn_audit_count = len(at.session_state["ybs_audit_log"].entries)
    assert syn_audit_count > 1

    at.selectbox(key="syn_scen_cat").set_value("Çoklu Kriz").run()
    at.text_input(key="syn_scen_q").set_value("SYN-SCEN-038").run()
    at.button(key="btn_apply_syn_scen").click().run()
    assert not at.exception
    # Onay/denetim geçmişi mevcutken öneri Dengeli'ye dönse dahi kullanıcının çalıştığı plan (En Ekonomik) ve onayları korunur
    assert at.selectbox(key="selected_plan_name").value == "En Ekonomik"
    assert len(at.session_state["ybs_audit_log"].entries) == syn_audit_count
