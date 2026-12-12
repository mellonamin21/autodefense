"""tests/test_supplier_impact.py - Tekil tedarikçi kesinti analizi (What-If) testleri."""

from __future__ import annotations

import copy

import pytest

from engine.audit import AuditLog
from engine.governance import analyze_concentration, evaluate_plan_governance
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
from engine.supplier_impact import (
    NEGATIVE_DELTA_EXPLANATION,
    WORST_CASE_IN_TRANSIT_LABEL,
    simulate_supplier_outage,
    summarize_supplier_outages,
)
from engine.whatif import apply_scenario_changes


def _load_orig():
    st = load_state(ORIGINAL_DATA_PATH)
    return st, load_rules(st)


def test_zero_order_supplier_has_zero_delta_and_explicit_message():
    """Hiç siparişi olmayan aktif tedarikçide fark 0 olmalı ve bu durum açıkça belirtilmeli."""
    state, rules = _load_orig()
    # Yüksek fiyatlı ve yavaş yedek bir aktif tedarikçi ekle -> aktif planda siparişi olmayacak
    state["suppliers"].append(
        {
            "id": "SUP-IDLE",
            "name": "Yedek Pasif Tedarikçi",
            "region": "Yurt İçi",
            "route_mode": "ROAD",
            "status": "ACTIVE",
            "lead_time_days": 12,
            "reliability_score": 0.70,
            "route_disruption_risk": 0.45,
            "fixed_shipping_cost_usd": 8000,
            "capabilities": {
                "CMP-104": {"unit_cost": 900, "max_capacity": 50},
            },
        }
    )

    for include_transit in (False, True):
        res = simulate_supplier_outage(
            state,
            rules,
            "SUP-IDLE",
            profile_name="En Ekonomik",
            include_transit=include_transit,
        )
        assert res.already_disrupted is False
        assert res.has_orders is False
        assert res.order_line_count_before == 0
        assert res.unmet_delta == 0
        assert res.penalty_delta == pytest.approx(0.0)
        assert res.total_loss_delta == pytest.approx(0.0)
        assert res.has_negative_delta is False
        assert res.negative_delta_note is None
        assert "siparişi yok" in res.status_note.lower()
        assert "0" in res.status_note


def test_single_source_component_full_unmet_without_crash():
    """Bir parçanın tek aktif tedarikçisi devre dışı kalınca çökmeden tamamı açık görünmeli."""
    state, rules = _load_orig()
    # CMP-104 için yalnızca SUP-04 aktif tedarikçi olsun, bütçeyi rahat bırak
    rules["total_budget"] = 1_000_000
    for s in state["suppliers"]:
        if s["id"] != "SUP-04":
            s["capabilities"].pop("CMP-104", None)

    res = simulate_supplier_outage(
        state,
        rules,
        "SUP-04",
        profile_name="Dengeli (önerilen)",
        include_transit=False,
    )
    assert "CMP-104" in res.no_active_alternative_components
    comp104 = next(c for c in res.affected_components if c.component_id == "CMP-104")
    # CMP-104: 14*8 - 96 = 16 adet ihtiyacın tamamı açık kalmalı
    assert comp104.unmet_before == 0
    assert comp104.unmet_after == 16
    assert comp104.has_no_active_alternative is True
    assert comp104.remaining_active_suppliers == ()
    assert res.unmet_delta >= 16


def test_all_suppliers_disrupted_no_zero_division():
    """Tüm tedarikçiler devre dışı olduğunda sıfıra bölme hatası oluşmamalı."""
    state, rules = _load_orig()
    for s in state["suppliers"]:
        s["status"] = "DISRUPTED"

    for include_transit in (False, True):
        summary = summarize_supplier_outages(
            state,
            rules,
            profile_name="Dengeli (önerilen)",
            include_transit=include_transit,
        )
        assert summary.all_suppliers_disrupted is True
        assert summary.active_supplier_count == 0
        assert summary.highest_impact is None
        assert "devre dışı" in summary.summary_sentence.lower()
        for imp in summary.impacts:
            assert imp.already_disrupted is True
            assert imp.supplier_hhi_before == 0.0
            assert imp.supplier_hhi_after == 0.0
            assert imp.total_loss_delta == pytest.approx(0.0)
            assert imp.unmet_delta == 0


def test_analysis_does_not_mutate_state_rules_active_plan_or_audit_log():
    """Analizden önce ve sonra state, rules, aktif plan ve denetim izi birebir aynı kalmalı."""
    state, rules = _load_orig()
    plans = build_all_plans(clone(state), dict(rules), include_transit=False)
    active_plan = next(p for p in plans if p["is_recommended"])
    audit_log = AuditLog(requires_reason=True, revert_window_min=30)
    audit_log.detect("Kesinti tespiti: DIS-PORT-01")

    state_before = copy.deepcopy(state)
    rules_before = copy.deepcopy(rules)
    plan_before = copy.deepcopy(active_plan)
    entries_before = list(audit_log.entries)

    simulate_supplier_outage(
        state,
        rules,
        "SUP-02",
        profile_name=active_plan["name"],
        include_transit=False,
    )
    summarize_supplier_outages(
        state,
        rules,
        profile_name=active_plan["name"],
        include_transit=True,
    )

    assert state == state_before
    assert rules == rules_before
    assert active_plan == plan_before
    assert audit_log.entries == entries_before


def test_already_disrupted_supplier_reports_zero_delta_and_in_transit_info():
    """Zaten DISRUPTED olan tedarikçi için fark 0 dönmeli ve açık bilgilendirme yapılmalı."""
    state, rules = _load_orig()

    res_off = simulate_supplier_outage(
        state, rules, "SUP-05", profile_name="En Ekonomik", include_transit=False
    )
    assert res_off.already_disrupted is True
    assert res_off.unmet_delta == 0
    assert res_off.penalty_delta == pytest.approx(0.0)
    assert res_off.total_loss_delta == pytest.approx(0.0)
    assert "zaten" in res_off.status_note.lower()

    res_on = simulate_supplier_outage(
        state, rules, "SUP-05", profile_name="En Ekonomik", include_transit=True
    )
    assert res_on.already_disrupted is True
    assert res_on.unmet_delta == 0
    assert res_on.total_loss_delta == pytest.approx(0.0)
    assert set(res_on.existing_in_transit_components) == {"CMP-103", "CMP-105"}


def test_in_transit_cancelled_durum_a_for_include_transit_on_and_off():
    """Durum A: include_transit açıkken yoldaki sevkiyat iptal edilir; kapalıyken etkisizdir."""
    state, rules = _load_orig()
    apply_scenario_changes(
        state,
        rules,
        {"SUP-05.status": "ACTIVE", "disruption_event.expected_delay_days": 4},
    )

    res_on = simulate_supplier_outage(
        state,
        rules,
        "SUP-05",
        profile_name="Dengeli (önerilen)",
        include_transit=True,
    )
    assert res_on.in_transit_mode_label == WORST_CASE_IN_TRANSIT_LABEL
    assert set(res_on.cancelled_in_transit_components) == {"CMP-103", "CMP-105"}
    # Önceki simülasyondan doğrulanan Durum A sonucu: 199.660 -> 370.410 (+170.750 $)
    assert res_on.total_loss_before == pytest.approx(199660.0)
    assert res_on.total_loss_after == pytest.approx(370410.0)
    assert res_on.total_loss_delta == pytest.approx(170750.0)
    assert res_on.worsens_plan is True

    res_off = simulate_supplier_outage(
        state,
        rules,
        "SUP-05",
        profile_name="Dengeli (önerilen)",
        include_transit=False,
    )
    assert res_off.in_transit_mode_label == WORST_CASE_IN_TRANSIT_LABEL
    assert res_off.include_transit is False
    # include_transit=False iken yoldaki sevkiyat zaten baz planda sayılmadığı için sonuç farklı olmalı
    assert res_off.total_loss_before != res_on.total_loss_before


def test_negative_delta_not_hidden_and_explains_heuristic():
    """SUP-02 kesintisinde Dengeli plandaki negatif fark gizlenmemeli, birebir açıklama verilmeli."""
    state, rules = _load_orig()
    res = simulate_supplier_outage(
        state,
        rules,
        "SUP-02",
        profile_name="Dengeli (önerilen)",
        include_transit=False,
    )
    assert res.unmet_before == 262
    assert res.unmet_after == 216
    assert res.unmet_delta == -46
    assert res.penalty_before == pytest.approx(591000.0)
    assert res.penalty_after == pytest.approx(373000.0)
    assert res.penalty_delta == pytest.approx(-218000.0)
    assert res.total_loss_delta < 0
    assert res.has_negative_delta is True
    assert res.negative_delta_note == NEGATIVE_DELTA_EXPLANATION
    assert res.worsens_plan is False


def test_highest_impact_none_when_no_active_supplier_worsens():
    """Hiçbir aktif tedarikçi kötüleştirmiyorsa en yüksek etkili seçilmemeli ve açıkça yazılmalı."""
    state, rules = _load_orig()
    summary = summarize_supplier_outages(
        state,
        rules,
        profile_name="Dengeli (önerilen)",
        include_transit=False,
    )
    assert summary.all_suppliers_disrupted is False
    assert summary.highest_impact is None
    assert "kötüleştir" in summary.summary_sentence.lower()
    assert "en iyi" not in summary.summary_sentence.lower()
    assert "optimum" not in summary.summary_sentence.lower()


def test_highest_impact_notes_divergent_loss_and_unmet():
    """En Ekonomik planda SUP-06 toplam kaybı artırırken açığı azaltır; bu ayrışma belirtilmeli."""
    state, rules = _load_orig()
    summary = summarize_supplier_outages(
        state,
        rules,
        profile_name="En Ekonomik",
        include_transit=False,
    )
    assert summary.highest_impact is not None
    assert summary.highest_impact.supplier_id == "SUP-06"
    assert summary.highest_impact.total_loss_delta > 0
    assert summary.highest_impact.unmet_delta < 0
    assert summary.highest_impact.divergent_loss_and_unmet is True
    assert "SUP-06" in summary.summary_sentence
    assert "farklı yönde" in summary.summary_sentence.lower()


def test_concentration_hhi_reused_and_synthetic_dataset_works():
    """analyze_concentration (HHI/pay) değerleri tutarlı olmalı ve sentetik veri hatasız çalışmalı."""
    state, rules = _load_orig()
    plans = build_all_plans(clone(state), dict(rules), include_transit=False)
    econ = next(p for p in plans if p["name"] == "En Ekonomik")
    gov = evaluate_plan_governance(econ, state, rules)
    conc = analyze_concentration(gov["lines"], state, rules)

    res = simulate_supplier_outage(
        state, rules, "SUP-06", profile_name="En Ekonomik", include_transit=False
    )
    assert res.supplier_hhi_before == pytest.approx(conc.supplier_hhi)
    sup06_conc = next(s for s in conc.suppliers if s.supplier_id == "SUP-06")
    assert res.share_pct_before == pytest.approx(sup06_conc.share_pct)
    assert res.commitment_before == pytest.approx(sup06_conc.total_commitment)

    # Sentetik veri + SYN-SCEN-001 (include_transit=True ve False)
    syn = load_state(SYNTHETIC_DATA_PATH)
    srules = load_rules(syn)
    scens = load_scenarios(SYNTHETIC_SCENARIOS_PATH)
    sc1 = next(x for x in scens if x["id"] == "SYN-SCEN-001")
    apply_scenario_changes(syn, srules, sc1["changes"])

    syn_on = simulate_supplier_outage(
        syn, srules, "SUP-01", profile_name="Dengeli (önerilen)", include_transit=True
    )
    assert syn_on.total_loss_delta == pytest.approx(223270.0)
    assert len(syn_on.cancelled_in_transit_components) > 0

    syn_summary = summarize_supplier_outages(
        syn, srules, profile_name="Dengeli (önerilen)", include_transit=False
    )
    assert syn_summary.active_supplier_count > 0
    assert len(syn_summary.impacts) == len(syn["suppliers"])


def test_highest_impact_selects_worsening_supplier_in_both_transit_modes():
    """include_transit açık ve kapalı durumlarında kötüleşme yaratan en yüksek etkili tedarikçi doğru seçilmeli."""
    # 1) include_transit=True: SUP-05 aktif + delay=4g -> SUP-05 kesintisi yoldaki yükü iptal ederek en yüksek kötüleşmeyi yaratır
    st_t, r_t = _load_orig()
    apply_scenario_changes(
        st_t,
        r_t,
        {"SUP-05.status": "ACTIVE", "disruption_event.expected_delay_days": 4},
    )
    sum_on = summarize_supplier_outages(
        st_t, r_t, profile_name="Dengeli (önerilen)", include_transit=True
    )
    assert sum_on.highest_impact is not None
    assert sum_on.highest_impact.supplier_id == "SUP-05"
    assert sum_on.highest_impact.total_loss_delta == pytest.approx(170750.0)
    assert sum_on.highest_impact.divergent_loss_and_unmet is False

    # 2) include_transit=False + tek kaynaklı parça: toplam kayıp ve açık aynı yönde kötüleşir
    st_f, r_f = _load_orig()
    r_f["total_budget"] = 1_000_000
    for s in st_f["suppliers"]:
        if s["id"] != "SUP-04":
            s["capabilities"].pop("CMP-104", None)
    sum_off = summarize_supplier_outages(
        st_f, r_f, profile_name="Dengeli (önerilen)", include_transit=False
    )
    assert sum_off.highest_impact is not None
    assert sum_off.highest_impact.total_loss_delta > 0
    assert sum_off.highest_impact.unmet_delta >= 0
    assert sum_off.highest_impact.divergent_loss_and_unmet is False


def test_layer_separation_and_terminology_rules():
    """engine/supplier_impact.py streamlit import etmemeli; yeni metinlerde 'en iyi'/'optimum' geçmemeli."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    eng_src = (root / "engine" / "supplier_impact.py").read_text(encoding="utf-8")
    assert "import streamlit" not in eng_src
    assert "from streamlit" not in eng_src

    for rel in (
        "engine/supplier_impact.py",
        "ui/decision_views.py",
        "docs/sunum-ve-demo-akisi.md",
    ):
        txt = (root / rel).read_text(encoding="utf-8").lower()
        assert "en iyi" not in txt, f"{rel} içinde yasak ifade: 'en iyi'"
        assert "optimum" not in txt, f"{rel} içinde yasak ifade: 'optimum'"
