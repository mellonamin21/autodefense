"""tests/test_new_ui_and_charts.py - 6 sekmeli yeni arayüz ve ui/charts.py grafikleri testleri."""

from __future__ import annotations

from pathlib import Path

import plotly.graph_objects as go
from streamlit.testing.v1 import AppTest

from engine.insights import component_alternatives, process_gain, stock_projection
from engine.loader import (
    ORIGINAL_DATA_PATH,
    SYNTHETIC_DATA_PATH,
    SYNTHETIC_SCENARIOS_PATH,
    clone,
    load_rules,
    load_scenarios,
    load_state,
)
from engine.plans import build_all_plans
from engine.tradeoff import decompose_stockout_root_causes, run_budget_scenarios
from engine.whatif import apply_scenario_changes
from engine.ybs_rules import resolve_ybs_rules
from ui.charts import (
    PENALTY_COLOR,
    SPEND_COLOR,
    budget_tradeoff_chart,
    budget_utilization_chart,
    process_flow_chart,
    root_cause_chart,
    stock_life_chart,
    stock_projection_chart,
    supplier_alternatives_chart,
    total_loss_comparison_chart,
)

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")

EXPECTED_TABS = [
    "Genel Bakış",
    "Planlar",
    "Karar ve Tahsis",
    "Analiz",
    "Yönetişim (YBS)",
    "Karar Destek",
]


def test_app_has_six_tabs_no_st_title_and_plan_card_picker_sets_manual_selection():
    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception

    # st.title kaldırıldı
    assert len(at.title) == 0

    # 6 ana sekme beklenen sırada mevcut (at.tabs derinlik-öncelikli olduğu için alt sekmeleri süzeriz)
    tab_labels = [t.label for t in at.tabs]
    main_tabs = [lbl for lbl in tab_labels if lbl in EXPECTED_TABS]
    assert main_tabs == EXPECTED_TABS, f"Ana sekmeler eşleşmiyor: {main_tabs} (tümü: {tab_labels})"

    # Üst özet şeridi engine.governance.usd() biçimli para değeri içerir
    strip_html = " ".join(m.value for m in at.markdown if "ad-strip" in m.value)
    assert "ad-strip" in strip_html
    assert " $" in strip_html

    # Plan kartı "Bu planı seç" butonu selected_plan_name'i günceller ve manuel seçimi işaretler
    pick_btn = next(b for b in at.button if b.label == "Bu planı seç")
    pick_btn.click().run()
    assert not at.exception
    assert at.session_state["plan_selection_manual"] is True


def test_new_and_existing_charts_original_data_zero_budget_and_override_title():
    state = load_state(ORIGINAL_DATA_PATH)
    rules = load_rules(state)
    r_obj = resolve_ybs_rules(rules, state)
    plans = build_all_plans(clone(state), dict(rules), False)
    plan = plans[0]

    # a) Toplam kayıp karşılaştırması
    fig_loss = total_loss_comparison_chart(plans, r_obj.total_budget)
    assert isinstance(fig_loss, go.Figure)
    assert len(fig_loss.data) == 2
    assert fig_loss.data[0].marker.color == SPEND_COLOR
    assert fig_loss.data[1].marker.color == PENALTY_COLOR
    assert fig_loss.layout.paper_bgcolor == "#ffffff"

    fig_loss_ov = total_loss_comparison_chart(plans, r_obj.total_budget, has_override=True)
    assert "baz motor planları" in fig_loss_ov.layout.title.text.lower()

    # b) Bütçe kullanımı (normal + bütçe 0)
    fig_util = budget_utilization_chart(plans, r_obj.total_budget)
    assert isinstance(fig_util, go.Figure)
    assert len(fig_util.data) == 1

    fig_util_zero = budget_utilization_chart(plans, 0.0, has_override=True)
    assert isinstance(fig_util_zero, go.Figure)
    assert "baz motor planları" in fig_util_zero.layout.title.text.lower()
    assert not any("%inf" in str(t).lower() for t in fig_util_zero.data[0].text)

    # c) Kök neden (dolu ve boş)
    rcs = decompose_stockout_root_causes(plan, state, rules, profile_name=plan["name"])
    fig_rc = root_cause_chart(rcs)
    if rcs:
        assert isinstance(fig_rc, go.Figure)
        assert len(fig_rc.data) >= 1
    assert root_cause_chart(()) is None

    # d-h) Mevcut grafikler aynı temayla hatasız üretilir
    comp = state["components"][0]
    proj = stock_projection(state, plan, comp["id"], include_transit=False)
    assert isinstance(stock_projection_chart(proj, target_days=int(comp["target_coverage_days"])), go.Figure)

    alts = component_alternatives(state, comp["id"], plan["weights"], False)
    assert isinstance(supplier_alternatives_chart(alts, set(), 4.0), go.Figure)
    assert isinstance(stock_life_chart(state, r_obj, top_n=10), go.Figure)

    td = run_budget_scenarios(state, rules, profile_name=plan["name"])
    assert isinstance(budget_tradeoff_chart(td), go.Figure)

    pg = process_gain(rules, 1)
    assert isinstance(process_flow_chart("As-Is", list(pg["as_is"].items()), tone="error"), go.Figure)
    assert isinstance(process_flow_chart("To-Be", list(pg["to_be"].items()), tone="warn"), go.Figure)


def test_charts_work_on_synthetic_data_and_empty_plan_syn_scen_057():
    syn = load_state(SYNTHETIC_DATA_PATH)
    syn_rules = load_rules(syn)
    syn_r = resolve_ybs_rules(syn_rules, syn)
    syn_plans = build_all_plans(clone(syn), dict(syn_rules), False)

    assert isinstance(total_loss_comparison_chart(syn_plans, syn_r.total_budget), go.Figure)
    assert isinstance(budget_utilization_chart(syn_plans, syn_r.total_budget), go.Figure)
    syn_rcs = decompose_stockout_root_causes(syn_plans[0], syn, syn_rules, profile_name=syn_plans[0]["name"])
    if syn_rcs:
        assert isinstance(root_cause_chart(syn_rcs), go.Figure)

    # Boş plan senaryosu: SYN-SCEN-057 (sıfır kapasite / tüm alternatifler kapalı)
    scens = load_scenarios(SYNTHETIC_SCENARIOS_PATH)
    scen_057 = next(sc for sc in scens if sc["id"] == "SYN-SCEN-057")
    s57 = clone(syn)
    r57 = dict(syn_rules)
    apply_scenario_changes(s57, r57, scen_057["changes"])
    r57_obj = resolve_ybs_rules(r57, s57)
    p57_list = build_all_plans(s57, r57, False)
    assert all(len(pl["lines"]) == 0 for pl in p57_list)

    assert isinstance(total_loss_comparison_chart(p57_list, r57_obj.total_budget), go.Figure)
    assert isinstance(budget_utilization_chart(p57_list, r57_obj.total_budget), go.Figure)
    assert isinstance(budget_utilization_chart(p57_list, 0.0), go.Figure)
    rcs_57 = decompose_stockout_root_causes(p57_list[0], s57, r57, profile_name=p57_list[0]["name"])
    assert len(rcs_57) > 0
    fig_rc_57 = root_cause_chart(rcs_57)
    assert isinstance(fig_rc_57, go.Figure)

    # Tam uygulama SYN-SCEN-057 ile hatasız çalışır
    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception
    synth_label = next(o for o in at.sidebar.radio(key="dataset_mode").options if "Sentetik" in o)
    at.sidebar.radio(key="dataset_mode").set_value(synth_label).run()
    assert not at.exception
    at.selectbox(key="syn_scen_cat").set_value(scen_057["category"]).run()
    at.text_input(key="syn_scen_q").set_value("SYN-SCEN-057").run()
    at.button(key="btn_apply_syn_scen").click().run()
    assert not at.exception
