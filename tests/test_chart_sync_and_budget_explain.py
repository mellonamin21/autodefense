"""tests/test_chart_sync_and_budget_explain.py - Grafik datarevision senkronu, tedarikçi kaydırıcısı ve bütçe sade açıklaması testleri."""

from __future__ import annotations

import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from engine.insights import component_alternatives, stock_projection
from engine.loader import ORIGINAL_DATA_PATH, clone, load_rules, load_state
from engine.plans import build_all_plans
from engine.tradeoff import run_budget_scenarios
from engine.ybs_rules import resolve_ybs_rules
from ui.charts import (
    budget_tradeoff_chart,
    stock_projection_chart,
    supplier_alternatives_chart,
    total_loss_comparison_chart,
)
from ui.decision_views import (
    _budget_all_crisis_plain_summary,
    _budget_point_rule_codes,
    _plain_budget_authority_reason,
)

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")


def _find_chart_spec(at: AppTest, title_needle: str) -> dict:
    for el in at.get("plotly_chart"):
        spec = json.loads(el.proto.spec)
        title = spec.get("layout", {}).get("title", {}).get("text", "")
        if title_needle in title:
            return spec
    raise AssertionError(f"Grafik bulunamadı: {title_needle!r}")


def test_supplier_alternatives_datarevision_updates_on_lead_cap_status_and_risk():
    """En Ekonomik (use_penalty=False) planda süre, kapasite, durum ve risk değişimleri datarevision'ı değiştirmeli."""
    base = load_state(ORIGINAL_DATA_PATH)
    weights = (0.70, 0.10, 0.20)
    chosen = {"SUP-06", "SUP-03"}

    base_alts = component_alternatives(base, "CMP-101", weights, use_penalty=False)
    base_rev = supplier_alternatives_chart(
        base_alts, chosen, 4.0, plan_label="En Ekonomik", component_id="CMP-101"
    ).layout.datarevision

    # 1) Teslim süresi değişimi (SUP-02: 2 -> 6 gün)
    s_lead = clone(base)
    next(s for s in s_lead["suppliers"] if s["id"] == "SUP-02")["lead_time_days"] = 6
    alts_lead = component_alternatives(s_lead, "CMP-101", weights, use_penalty=False)
    rev_lead = supplier_alternatives_chart(
        alts_lead, chosen, 4.0, plan_label="En Ekonomik", component_id="CMP-101"
    ).layout.datarevision
    assert rev_lead != base_rev

    # 2) Kapasite değişimi (SUP-02: 45 -> 60 adet)
    s_cap = clone(base)
    next(s for s in s_cap["suppliers"] if s["id"] == "SUP-02")["capabilities"]["CMP-101"]["max_capacity"] = 60
    alts_cap = component_alternatives(s_cap, "CMP-101", weights, use_penalty=False)
    rev_cap = supplier_alternatives_chart(
        alts_cap, chosen, 4.0, plan_label="En Ekonomik", component_id="CMP-101"
    ).layout.datarevision
    assert rev_cap != base_rev

    # 3) Durum değişimi (SUP-01: DISRUPTED -> ACTIVE)
    s_stat = clone(base)
    next(s for s in s_stat["suppliers"] if s["id"] == "SUP-01")["status"] = "ACTIVE"
    alts_stat = component_alternatives(s_stat, "CMP-101", weights, use_penalty=False)
    rev_stat = supplier_alternatives_chart(
        alts_stat, chosen, 4.0, plan_label="En Ekonomik", component_id="CMP-101"
    ).layout.datarevision
    assert rev_stat != base_rev

    # 4) Rota riski değişimi (SUP-02: 0.12 -> 0.40)
    s_risk = clone(base)
    next(s for s in s_risk["suppliers"] if s["id"] == "SUP-02")["route_disruption_risk"] = 0.40
    alts_risk = component_alternatives(s_risk, "CMP-101", weights, use_penalty=False)
    rev_risk = supplier_alternatives_chart(
        alts_risk, chosen, 4.0, plan_label="En Ekonomik", component_id="CMP-101"
    ).layout.datarevision
    assert rev_risk != base_rev


def test_other_charts_datarevision_tracks_spend_penalty_unmet_and_no_action():
    # total_loss_comparison_chart: toplam eşit kalsa bile harcama/ceza dağılımı değişince datarevision değişmeli
    p1 = [{"name": "En Ekonomik", "spend": 100_000.0, "penalty_total": 50_000.0, "total_loss": 150_000.0}]
    p2 = [{"name": "En Ekonomik", "spend": 120_000.0, "penalty_total": 30_000.0, "total_loss": 150_000.0}]
    rev1 = total_loss_comparison_chart(p1, 350_000.0).layout.datarevision
    rev2 = total_loss_comparison_chart(p2, 350_000.0).layout.datarevision
    assert rev1 != rev2

    # stock_projection_chart: müdahalesiz eğri veya güvenlik stoğu değişince datarevision değişmeli
    state = load_state(ORIGINAL_DATA_PATH)
    rules = load_rules(state)
    plan = build_all_plans(clone(state), dict(rules), False)[1]
    proj1 = stock_projection(state, plan, "CMP-101", include_transit=False)
    proj2 = {**proj1, "safety_stock": int(proj1["safety_stock"]) + 10}
    assert (
        stock_projection_chart(proj1, target_days=14, plan_label="En Ekonomik", component_id="CMP-101").layout.datarevision
        != stock_projection_chart(proj2, target_days=14, plan_label="En Ekonomik", component_id="CMP-101").layout.datarevision
    )

    # budget_tradeoff_chart: budget_usd değişince datarevision değişmeli
    td1 = run_budget_scenarios(state, rules, profile_name="En Ekonomik")
    td2 = run_budget_scenarios(state, {**rules, "total_budget": 360_000}, profile_name="En Ekonomik")
    assert budget_tradeoff_chart(td1).layout.datarevision != budget_tradeoff_chart(td2).layout.datarevision


def test_app_supplier_sliders_sync_charts_without_extra_rerun_and_show_disrupted_notice():
    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception

    # Varsayılan seçili tedarikçi SUP-01 (DISRUPTED): kenar çubuğunda açıklayıcı bilgi görünmeli
    assert at.sidebar.selectbox(key="selected_edit_sup").value == "SUP-01"
    assert any("SUP-01" in info.value and "DISRUPTED" in info.value for info in at.sidebar.info)

    # Aktif tedarikçi SUP-02 seçilince DISRUPTED uyarısı kalkmalı
    at.sidebar.selectbox(key="selected_edit_sup").set_value("SUP-02").run()
    assert not at.exception
    assert not any("DISRUPTED" in info.value for info in at.sidebar.info)

    alt_before = _find_chart_spec(at, "Alternatif Tedarikçiler")
    sup02_before = next(tr for tr in alt_before["data"] if tr.get("name") == "SUP-02")

    # 1) Teslim süresi değişince En Ekonomik planda bile grafik ve datarevision anında değişmeli
    at.sidebar.slider(key="edit_sup_lead_SUP-02").set_value(7).run()
    assert not at.exception
    alt_lead = _find_chart_spec(at, "Alternatif Tedarikçiler")
    sup02_lead = next(tr for tr in alt_lead["data"] if tr.get("name") == "SUP-02")
    assert alt_lead["layout"]["datarevision"] != alt_before["layout"]["datarevision"]
    assert sup02_lead["x"] == [7]

    # 2) Kapasite (%) değişince grafik ve balon boyutu tek turda güncellenmeli ve ikinci turda aynı kalmalı
    at.sidebar.slider(key="edit_sup_cap_SUP-02").set_value(150).run()
    assert not at.exception
    alt_cap_first = _find_chart_spec(at, "Alternatif Tedarikçiler")
    sup02_cap_first = next(tr for tr in alt_cap_first["data"] if tr.get("name") == "SUP-02")
    assert alt_cap_first["layout"]["datarevision"] != alt_lead["layout"]["datarevision"]
    assert sup02_cap_first["marker"]["size"] > sup02_before["marker"]["size"]

    at.run()
    alt_cap_second = _find_chart_spec(at, "Alternatif Tedarikçiler")
    assert alt_cap_second["layout"]["datarevision"] == alt_cap_first["layout"]["datarevision"]

    # 3) Birim maliyet (%) değişince Y değeri (eff_cost) tek turda güncellenmeli
    at.sidebar.slider(key="edit_sup_cost_SUP-02").set_value(150).run()
    assert not at.exception
    alt_cost = _find_chart_spec(at, "Alternatif Tedarikçiler")
    sup02_cost = next(tr for tr in alt_cost["data"] if tr.get("name") == "SUP-02")
    assert alt_cost["layout"]["datarevision"] != alt_cap_first["layout"]["datarevision"]
    assert sup02_cost["y"][0] > sup02_before["y"][0]


def test_budget_table_shows_triggered_rules_and_plain_turkish_explanation():
    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception

    # Tüm adımlar Kriz Masası iken basit Türkçe özet cümlesi grafik altında görünmeli
    assert any(
        "hata değil" in c.value and "yönetici onay limitini" in c.value and "250.000 $" in c.value
        for c in at.caption
    )

    # Bütçe karşılaştırma tablosunda teknik kural kodları ve basit özet sütunları bulunmalı
    budget_df = next(
        df_el.value
        for df_el in at.dataframe
        if "Bütçe Artışı" in df_el.value.columns and "Tetiklenen Kurallar" in df_el.value.columns
    )
    assert "Neden Bu Yetki? (Özet)" in budget_df.columns
    row_0 = budget_df[budget_df["Bütçe Artışı"] == "+%0"].iloc[0]
    row_30 = budget_df[budget_df["Bütçe Artışı"] == "+%30"].iloc[0]
    assert "P-05" in row_0["Tetiklenen Kurallar"]
    assert "P-02" in row_0["Tetiklenen Kurallar"]
    assert "yönetici onay limitini" in row_0["Neden Bu Yetki? (Özet)"].lower()
    assert "stok açığı" in row_0["Neden Bu Yetki? (Özet)"].lower()
    assert "P-05" in row_30["Tetiklenen Kurallar"]
    assert "P-01" in row_30["Tetiklenen Kurallar"]
    assert "aşım sınırını geçiyor" in row_30["Neden Bu Yetki? (Özet)"].lower()

    # Yönetici limiti canlı olarak artırıldığında sade özet metni de canlı eşiği göstermeli
    at.sidebar.number_input(key="rule_manager_limit").set_value(300000).run()
    assert not at.exception
    assert any("300.000 $" in c.value and "hata değil" in c.value for c in at.caption)


def test_budget_plain_helpers_when_not_all_crisis():
    state = load_state(ORIGINAL_DATA_PATH)
    rules = {
        **load_rules(state),
        "total_budget": 700_000,
        "manager_limit": 700_000,
        "auto_limit": 500_000,
        "max_risk_auto": 0.50,
        "max_risk_manager": 0.80,
    }
    r = resolve_ybs_rules(rules, state)
    td = run_budget_scenarios(state, rules, profile_name="En Ekonomik", steps_pct=(0.0, 5.0))
    assert _budget_all_crisis_plain_summary(td, r) is None
    assert _budget_point_rule_codes(td.points[0]) == ()
    assert "otonom yürütülebilir" in _plain_budget_authority_reason(td.points[0], r).lower()
