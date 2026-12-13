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

    # Plan kartı "Bu planı seç" butonu selected_plan_name'i günceller, butonu devre dışı bırakır ve özet şeridini yeniler
    prev_plan = at.session_state["selected_plan_name"]
    pick_btn = next(b for b in at.button if b.label == "Bu planı seç")
    pick_btn.click().run()
    assert not at.exception
    assert at.session_state["plan_selection_manual"] is True
    assert at.session_state["selected_plan_name"] != prev_plan
    assert any(b.label == "Seçili" and b.disabled for b in at.button)

    # Sekme yerleşimi doğrulanır
    tab_by_label = {t.label: t for t in at.tabs}
    assert any("Darboğaz" in s.value for s in tab_by_label["Genel Bakış"].subheader)
    assert any("Plan karşılaştırması" in s.value for s in tab_by_label["Planlar"].subheader)
    assert any("Hazır B Planı" in s.value for s in tab_by_label["Karar ve Tahsis"].subheader)
    assert any("Canlı stok projeksiyonu" in s.value for s in tab_by_label["Analiz"].subheader)
    assert any("Süreç Dönüşümü" in s.value for s in tab_by_label["Yönetişim (YBS)"].subheader)
    assert any("Akıllı Kriz Karar Destek" in s.value for s in tab_by_label["Karar Destek"].subheader)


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


def test_theme_config_parity_summary_strip_and_chart_edge_cases():
    import math
    import tomllib

    from ui.summary import render_summary_strip
    from ui.theme import PALETTE, tag_html

    cfg = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    theme = cfg["theme"]
    assert theme["primaryColor"].lower() == PALETTE["accent"].lower()
    assert theme["backgroundColor"].lower() == PALETTE["bg"].lower()
    assert theme["secondaryBackgroundColor"].lower() == PALETTE["surface"].lower()
    assert theme["textColor"].lower() == PALETTE["ink"].lower()

    # tag_html XSS kaçışı
    escaped = tag_html("<script>alert(1)</script>", "er")
    assert "<script>" not in escaped
    assert "&lt;script&gt;" in escaped

    # render_summary_strip tüm seviyelerde, 0 siparişte ("—") ve HTML kaçışıyla çalışır
    captured: list[str] = []

    class _FakeSlot:
        def markdown(self, body: str, unsafe_allow_html: bool = False):
            captured.append(body)

    for lvl, tone in ((0, "ad-ok"), (1, "ad-wa"), (2, "ad-er")):
        captured.clear()
        render_summary_strip(
            plan_name="Plan <Test>",
            gov={"plan_level": lvl, "plan_label": f"Seviye {lvl}"},
            plan={"spend": 12500.0, "penalty_total": 0.0, "max_arrival": 0, "lines": []},
            critical_count=2,
            slot=_FakeSlot(),
        )
        assert len(captured) == 1
        assert tone in captured[0]
        assert "Plan &lt;Test&gt;" in captured[0]
        assert "<b>—</b>" in captured[0]
        assert "Kritik stok (R-06)" in captured[0]

    # Grafik kenar durumları: budget=0 tradeoff eğrisi, daily_consumption=0 stok ömrü, root_cause top_n
    state = load_state(ORIGINAL_DATA_PATH)
    rules = load_rules(state)
    r_obj = resolve_ybs_rules(rules, state)

    td_zero = run_budget_scenarios(state, {**rules, "total_budget": 0.0}, profile_name="Dengeli (önerilen)")
    fig_td_zero = budget_tradeoff_chart(td_zero)
    assert len(set(fig_td_zero.data[0].x)) == len(td_zero.points)

    s_zero_cons = clone(state)
    s_zero_cons["components"][0]["daily_consumption"] = 0
    fig_life = stock_life_chart(s_zero_cons, r_obj, top_n=10)
    assert all(math.isfinite(x) and x < 1000 for x in fig_life.data[0].x)
    assert any("∞" in str(t) for t in fig_life.data[0].text)

    # Sentetik SYN-SCEN-057: 40 bileşenli kök neden grafiği varsayılan top_n=15 ile sınırlanır
    syn = load_state(SYNTHETIC_DATA_PATH)
    syn_rules = load_rules(syn)
    scen_057 = next(sc for sc in load_scenarios(SYNTHETIC_SCENARIOS_PATH) if sc["id"] == "SYN-SCEN-057")
    apply_scenario_changes(syn, syn_rules, scen_057["changes"])
    p57 = build_all_plans(syn, syn_rules, False)[0]
    rcs_57 = decompose_stockout_root_causes(p57, syn, syn_rules, profile_name=p57["name"])
    fig_rc = root_cause_chart(rcs_57)
    assert fig_rc is not None
    assert sum(len(tr.y) for tr in fig_rc.data) == 15
    assert fig_rc.layout.height <= 650


def test_audit_phase1_engine_regressions():
    from datetime import datetime, timedelta, timezone
    import math
    import pytest

    from engine.allocate import fit_budget, stockout_days
    from engine.audit import AuditLog
    from engine.deadline import analyze_decision_deadlines
    from engine.governance import Level, evaluate_plan_governance
    from engine.insights import effective_lines
    from engine.kpi import compute_kpis, get_kpi
    from engine.override import OverrideRequest, PlanSession, commit_override, diff_plans, preview_override
    from engine.tradeoff import CAUSE_BUDGET
    from engine.workflow import ApprovalWorkflow

    # 1. fit_budget + include_transit=True: bütçeyi düşürmek harcamayı artırmamalı
    s = load_state(ORIGINAL_DATA_PATH)
    p150 = fit_budget(s, (0.4, 0.3, 0.3), 150000, True, True)
    p100 = fit_budget(s, (0.4, 0.3, 0.3), 100000, True, True)
    assert p100["spend"] <= p150["spend"] + 1e-9

    # 2. daily_consumption == 0 güvenli çalışmalı
    c_zero = {**s["components"][0], "daily_consumption": 0}
    assert stockout_days(c_zero, [], 14, False) == 0.0

    # 3. Kümülatif yetki (S-07) effective_lines çıktısında korunmalı; S-08 ve enforce_total_auto=False dikkate alınmalı
    s_cum = clone(s)
    for sup in s_cum["suppliers"]:
        if sup["id"] in ("SUP-02", "SUP-03"):
            sup["route_disruption_risk"] = 0.30
    r_cum = load_rules(s_cum)
    r_cum["total_budget"] = 600000
    r_cum["manager_limit"] = 600000
    r_cum["auto_limit"] = 170000
    p_cum = next(p for p in build_all_plans(s_cum, r_cum, False) if p["name"] == "Dengeli (önerilen)")
    gov_cum = evaluate_plan_governance(p_cum, s_cum, r_cum)
    s7_lines = [ln for ln in gov_cum["lines"] if ln["level"] == Level.AUTO and ln["cumulative_level"] > Level.AUTO]
    assert s7_lines
    eff_items = {x["key"]: x for x in effective_lines(gov_cum, r_cum["auto_limit"])}
    for ln in s7_lines:
        assert eff_items[ln["key"]]["cumulative_level"] == ln["cumulative_level"]

    r_no_s8 = {**load_rules(s), "auto_limit": 30000, "cumulative_authority": {"enforce_same_supplier": True, "enforce_same_component": True, "enforce_total_auto_commitment": False}}
    p_bal = next(p for p in build_all_plans(s, r_no_s8, False) if p["name"] == "Dengeli (önerilen)")
    gov_no_s8 = evaluate_plan_governance(p_bal, s, r_no_s8)
    assert gov_no_s8["auto_total_allowed"] is True
    kpis_no_s8 = compute_kpis(p_bal, s, AuditLog(), r_no_s8, gov_result=gov_no_s8)
    assert get_kpi(kpis_no_s8, "Otonom Sipariş Payı").value == pytest.approx(2 / 6 * 100.0)

    # 4. AuditLog epoch_idx + REJECT + Workflow revert_deadline senkronu
    t_box = [datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)]
    log = AuditLog(revert_window_min=30, clock=lambda: t_box[0])
    log.detect("DIS-PORT-01")
    log.auto_execute("CMP-102/SUP-04")
    t_box[0] += timedelta(minutes=25)
    wf = ApprovalWorkflow(p_bal, s, load_rules(s), clock=lambda: t_box[0])
    wf.sync_from_audit_log(log)
    rev = wf.revert_status("CMP-102/SUP-04")
    assert rev.can_revert is True
    assert rev.remaining_minutes == pytest.approx(5.0, abs=0.05)

    # REJECT sonrası aynı satır otonom yürütülemez
    log.reject("CMP-101/SUP-03", "Tedarik Yöneticisi", Level.MANAGER, reason="Kapasite riski")
    with pytest.raises(ValueError):
        log.auto_execute("CMP-101/SUP-03")

    # Epoch ilerletilince eski kararlar latest_decision_by_target'ta görünmez
    log.epoch_idx = len(log.entries)
    assert log.latest_decision_by_target() == {}

    # 5. commit_override kurallar daraltıldığında bayat önizleme yetkisiyle atlatılamaz
    r_orig = load_rules(s)
    r_loose = {**r_orig, "auto_limit": 50000, "manager_limit": 600000, "total_budget": 600000}
    p_loose = next(p for p in build_all_plans(s, r_loose, False) if p["name"] == "Dengeli (önerilen)")
    sess = PlanSession(active_plan=clone(p_loose))
    ln0 = p_loose["lines"][0]
    req = OverrideRequest(
        component_id=ln0["component"],
        old_supplier_id=ln0["supplier"],
        new_supplier_id=ln0["supplier"],
        new_quantity=ln0["qty"],
        actor="Tedarik Yöneticisi",
        reason="Test kural daraltma",
    )
    prev = preview_override(sess.active_plan, s, r_loose, req)
    # Kurallar sıkılaştırılıyor (manager_limit düşüyor -> Seviye 2 gerekir)
    r_tight = {**r_loose, "manager_limit": 100000}
    with pytest.raises(ValueError, match="yetkili değil"):
        commit_override(sess, prev, s, r_tight, AuditLog())

    # 6. diff_plans total_budget=0 iken NaN üretmemeli
    r_zero = {**r_orig, "total_budget": 0.0}
    d_zero = diff_plans(p_loose, p_loose, s, r_zero)
    assert not math.isnan(d_zero.budget_overrun_delta)
    assert d_zero.budget_overrun_delta == 0.0

    # 7. deadline.py lead_time_days=None olan aktif tedarikçide çökmemeli
    s_lt = clone(s)
    s_lt["suppliers"][2]["lead_time_days"] = None
    dl_res = analyze_decision_deadlines(s_lt, r_orig)
    assert dl_res.data_sufficient is True

    # 8. ybs_rules NaN değerleri reddetmeli
    with pytest.raises(ValueError, match="sonlu"):
        resolve_ybs_rules({"total_budget": float("nan")})

    # 9. decompose_stockout_root_causes bütçe kısılmamış (manuel override) planda CAUSE_BUDGET dememeli
    s_high = clone(s)
    r_high = {**r_orig, "total_budget": 1_000_000}
    p_full = next(p for p in build_all_plans(s_high, r_high, False) if p["name"] == "Dengeli (önerilen)")
    # Manuel olarak CMP-103 satırını 0'a çekerek override kaynaklı tükenme simüle et (coverage hâlâ 14)
    p_ov = clone(p_full)
    p_ov["lines"] = [ln for ln in p_ov["lines"] if ln["component"] != "CMP-103"]
    for c in p_ov["components"]:
        if c["id"] == "CMP-103":
            c["stockout_days"] = 5.0
            c["unmet"] = 100
    rcs_ov = decompose_stockout_root_causes(p_ov, s_high, r_high, profile_name="Dengeli (önerilen)")
    c103_rc = next(rc for rc in rcs_ov if rc.component_id == "CMP-103")
    assert c103_rc.primary_cause != CAUSE_BUDGET
    assert c103_rc.solvable_by_budget is False


def test_plan_switch_updates_all_plan_sensitive_charts():
    """En Ekonomik -> Dengeli geçişinde tüm plana duyarlı grafiklerin (başlık, vurgu, veri, datarevision) güncellendiğini doğrular."""
    import json

    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception
    assert at.selectbox(key="selected_plan_name").value == "En Ekonomik"

    def _chart_specs(app_test: AppTest) -> list[dict]:
        return [json.loads(el.proto.spec) for el in app_test.get("plotly_chart")]

    specs_econ = _chart_specs(at)
    at.selectbox(key="selected_plan_name").set_value("Dengeli (önerilen)").run()
    assert not at.exception
    specs_bal = _chart_specs(at)

    assert len(specs_econ) == len(specs_bal) >= 9

    def _find_by_prefix(specs: list[dict], needle: str) -> dict:
        return next(s for s in specs if needle in (s.get("layout", {}).get("title", {}).get("text", "")))

    # 1) Toplam kayıp karşılaştırması: seçili plan vurgusu + başlık + datarevision değişmeli
    loss_e = _find_by_prefix(specs_econ, "Toplam kayıp karşılaştırması")
    loss_b = _find_by_prefix(specs_bal, "Toplam kayıp karşılaştırması")
    assert "En Ekonomik" in loss_e["layout"]["title"]["text"]
    assert "Dengeli" in loss_b["layout"]["title"]["text"]
    assert loss_e["layout"]["datarevision"] != loss_b["layout"]["datarevision"]
    assert loss_e["data"][0]["x"] != loss_b["data"][0]["x"]

    # 2) Bütçe kullanımı: seçili plan vurgusu + başlık değişmeli
    util_e = _find_by_prefix(specs_econ, "Bütçe kullanımı")
    util_b = _find_by_prefix(specs_bal, "Bütçe kullanımı")
    assert "En Ekonomik" in util_e["layout"]["title"]["text"]
    assert "Dengeli" in util_b["layout"]["title"]["text"]
    assert util_e["data"][0]["y"] != util_b["data"][0]["y"]

    # 3) Stok projeksiyonu (CMP-101): eğri verisi ve iz adı değişmeli
    proj_e = _find_by_prefix(specs_econ, "Stok Projeksiyonu")
    proj_b = _find_by_prefix(specs_bal, "Stok Projeksiyonu")
    assert proj_e["data"][1]["name"] == "En Ekonomik ile"
    assert proj_b["data"][1]["name"] == "Dengeli ile"
    assert proj_e["data"][1]["y"] != proj_b["data"][1]["y"]

    # 4) Alternatif tedarikçi grafiği: etkin maliyet verisi ve seçili çerçeve değişmeli
    alt_e = _find_by_prefix(specs_econ, "Alternatif Tedarikçiler")
    alt_b = _find_by_prefix(specs_bal, "Alternatif Tedarikçiler")
    assert "En Ekonomik" in alt_e["layout"]["title"]["text"]
    assert "Dengeli" in alt_b["layout"]["title"]["text"]
    assert [t["y"] for t in alt_e["data"]] != [t["y"] for t in alt_b["data"]]

    # 5) Bütçe-tükenme ödünleşim eğrisi: profil verisi değişmeli
    td_e = _find_by_prefix(specs_econ, "Ödünleşim Eğrisi")
    td_b = _find_by_prefix(specs_bal, "Ödünleşim Eğrisi")
    assert "En Ekonomik" in td_e["layout"]["title"]["text"]
    assert "Dengeli" in td_b["layout"]["title"]["text"]
    assert td_e["data"][0]["y"] != td_b["data"][0]["y"]

    # 6) Kök neden grafiği: CMP-101 stoksuz gün verisi değişmeli (2.0g vs 4.0g)
    rc_e = _find_by_prefix(specs_econ, "Kök Nedenleri")
    rc_b = _find_by_prefix(specs_bal, "Kök Nedenleri")
    assert "En Ekonomik" in rc_e["layout"]["title"]["text"]
    assert "Dengeli" in rc_b["layout"]["title"]["text"]
    assert rc_e["data"][0]["x"] != rc_b["data"][0]["x"]
