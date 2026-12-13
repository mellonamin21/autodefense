"""İstemle çalışan Karar Yardımcısı motoru testleri (engine/help_engine.py)."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from engine.help_engine import (
    _rule_templates,
    answer,
    detect_intent,
    extract_entities,
    normalize,
)
from engine.loader import (
    ORIGINAL_DATA_PATH,
    SYNTHETIC_DATA_PATH,
    load_rules,
    load_scenarios,
    load_state,
)
from engine.plans import build_all_plans
from engine.tradeoff import run_budget_scenarios
from engine.whatif import apply_scenario_changes
from engine.ybs_rules import resolve_ybs_rules

ROOT = Path(__file__).resolve().parent.parent
ALL_CODES = [f"P-{i:02d}" for i in range(6)] + [f"S-{i:02d}" for i in range(9)] + ["R-06"]


@pytest.fixture(scope="module")
def ctx():
    s = load_state()
    r = load_rules(s)
    plans = build_all_plans(s, dict(r), False)
    rec = next(p for p in plans if p["is_recommended"])
    return s, dict(r), plans, rec


def _ask(q, ctx):
    s, r, plans, rec = ctx
    return answer(q, state=s, rules=r, plan=rec, plans=plans)


def test_normalize_turkish_characters():
    assert normalize("  BÜTÇEYİ   ARTIRIRSAM ŞÖYLE  ") == "butceyi artirirsam soyle"
    assert normalize("Kriz Masası") == "kriz masasi"


def test_entity_extraction():
    e = extract_entities(normalize("CMP-101 ve sup-02 icin p-05 ile %30 butce, dengeli"))
    assert e.components == ("CMP-101",) and e.suppliers == ("SUP-02",)
    assert e.rule_codes == ("P-05",) and e.pct == 30.0 and e.profile == "Dengeli (önerilen)"
    for txt in ("yüzde 12,5 artır", "12,5 yüzde artır", "bütçe %12.5", "bütçe 12.5%"):
        assert extract_entities(normalize(txt)).pct == 12.5, txt
    assert extract_entities(normalize("bütçeyi artır")).pct is None


@pytest.mark.parametrize("code", ALL_CODES)
def test_every_rule_code_has_template_and_answer(code, ctx):
    s, r, _, _ = ctx
    assert code in _rule_templates(resolve_ybs_rules(r, s))
    a = _ask(f"{code} nedir?", ctx)
    assert a.intent == "rule" and code in a.text


def test_unknown_rule_code_is_reported_not_invented(ctx):
    a = _ask("P-99 nedir", ctx)
    # P-99 kalıbı kural kodu olarak yakalanır ve geçersiz olduğu açıkça söylenir
    assert "geçerli bir kural kodu değil" in a.text


def test_thresholds_come_from_rules_not_hardcoded(ctx):
    s, r, plans, rec = ctx
    r2 = dict(r, auto_limit=31_337)
    a = answer("S-03 nedir", state=s, rules=r2, plan=rec, plans=plans)
    assert "31.337" in a.text


def test_budget_answer_matches_engine_numbers(ctx):
    s, r, plans, rec = ctx
    a = _ask("bütçeyi %30 artırırsam ne olur", ctx)
    ref = run_budget_scenarios(s, r, profile_name=rec["name"], steps_pct=[0.0, 30.0]).points[-1]
    assert a.intent == "budget"
    assert abs(a.evidence["target_cost"] - ref.total_cost) < 1e-6
    assert int(a.evidence["target_level"]) == int(ref.plan_level)


def test_does_not_claim_level_drop_without_recompute(ctx):
    a = _ask("ne yapmalıyım?", ctx)
    assert a.intent == "next_step"
    assert "karar" in a.text.lower()
    assert "seviye 0" not in a.text.lower().split("önerilen adımlar")[-1]


def test_intent_routing_samples():
    cases = {
        "neden kriz masasina dustu": "why_level",
        "CMP-101 ne zaman biter": "stock",
        "SUP-02 neden secildi": "supplier",
        "planlari karsilastir": "compare",
        "ne yapmaliyim": "next_step",
        "genel durum ozeti": "summary",
    }
    for q, want in cases.items():
        n = normalize(q)
        assert detect_intent(n, extract_entities(n))[0] == want, q


def test_unknown_query_falls_back_without_hallucination(ctx):
    a = _ask("bugün hava nasıl olacak", ctx)
    assert a.intent == "unknown" and a.confidence == 0.0 and "anlayamadım" in a.text


def test_empty_query_raises_turkish_value_error(ctx):
    s, r, plans, rec = ctx
    with pytest.raises(ValueError, match="boş"):
        answer("   ", state=s, rules=r, plan=rec, plans=plans)


def test_deterministic(ctx):
    assert _ask("neden kriz masasi", ctx) == _ask("neden kriz masasi", ctx)


def test_unknown_ids_reported(ctx):
    assert "yok" in _ask("CMP-999 stok", ctx).text
    assert "yok" in _ask("SUP-999 neden", ctx).text


def test_engine_module_imports_no_ui_library():
    tree = ast.parse((ROOT / "engine" / "help_engine.py").read_text(encoding="utf-8"))
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any(m.split(".")[0] in {"streamlit", "plotly", "pandas"} for m in mods)


@pytest.fixture(scope="module")
def all_scenario_bundles():
    bundles = []
    for sc in load_scenarios():
        path = SYNTHETIC_DATA_PATH if sc.get("is_synthetic") else ORIGINAL_DATA_PATH
        s = load_state(path)
        r = load_rules(s)
        apply_scenario_changes(s, r, sc["changes"])
        plans = build_all_plans(s, dict(r), False)
        rec = next((p for p in plans if p.get("is_recommended")), plans[0])
        bundles.append((sc["id"], s, dict(r), plans, rec))
    return bundles


@pytest.mark.parametrize("q", ["neden kriz masasi", "ne yapmaliyim", "planlari karsilastir", "stok durumu", "genel durum"])
def test_all_scenarios_run_without_error(q, all_scenario_bundles):
    for sc_id, s, r, plans, rec in all_scenario_bundles:
        a = answer(q, state=s, rules=r, plan=rec, plans=plans)
        assert a.text.strip(), sc_id


def test_empty_plan_supplier_and_missing_display_name_do_not_crash():
    s = load_state(ORIGINAL_DATA_PATH)
    r = load_rules(s)
    for c in s["components"]:
        c["current_stock"] = 500
    plans = build_all_plans(s, dict(r), False)
    rec = dict(plans[0])
    rec.pop("display_name", None)

    sup_ans = answer("tedarikçi listesi", state=s, rules=r, plan=rec, plans=[rec])
    assert sup_ans.intent == "supplier"
    assert sup_ans.evidence["used"] == []
    assert "sipariş verilen tedarikçi bulunmuyor" in sup_ans.text

    sum_ans = answer("genel durum", state=s, rules=r, plan=rec, plans=[rec])
    assert sum_ans.intent == "summary" and sum_ans.text.strip()


def test_r06_rule_reports_active_critical_and_warning_counts(ctx):
    a = _ask("R-06 nedir?", ctx)
    assert a.intent == "rule"
    assert "KRİTİK" in a.text and "UYARI" in a.text
    assert "tetiklenmiyor" not in a.text.lower()


def test_budget_answer_respects_include_transit_flag(ctx):
    s, r, plans, rec = ctx
    a_off = answer("bütçeyi %30 artırırsam", state=s, rules=r, plan=rec, plans=plans, include_transit=False)
    a_on = answer("bütçeyi %30 artırırsam", state=s, rules=r, plan=rec, plans=plans, include_transit=True)
    ref_on = run_budget_scenarios(
        s, r, profile_name=rec["name"], steps_pct=[0.0, 30.0], include_transit=True
    ).points[-1]
    assert abs(a_on.evidence["target_cost"] - ref_on.total_cost) < 1e-6
    assert a_off.intent == "budget" and a_on.intent == "budget"


def test_app_help_assistant_submit_followup_presets_synthetic_and_no_audit_mutation():
    from streamlit.testing.v1 import AppTest

    app_path = str(ROOT / "app.py")
    at = AppTest.from_file(app_path, default_timeout=25).run()
    assert not at.exception, f"Başlangıç hatası: {at.exception}"

    # Karar Yardımcısı "Karar ve Tahsis" sekmesinde, YBS paneli "Yönetişim (YBS)" sekmesinde olmalı
    tab_by_label = {t.label: t for t in at.tabs}
    assert any("Karar Yardımcısı" in s.value for s in tab_by_label["Karar ve Tahsis"].subheader)
    assert any("YBS Yönetişim" in s.value for s in tab_by_label["Yönetişim (YBS)"].subheader)

    spend_before = [m.value for m in at.metric if m.label == "Bütçe içi harcama ($)"]
    audit_before = list(at.session_state["ybs_audit_log"].entries)

    # İstem gönder (st.form içinde input + submit tek rerun ile gönderilir)
    at.text_input(key="help_query_input").set_value("neden Kriz Masası?")
    at.button(key="help_submit_btn").click().run()
    assert not at.exception
    hist = at.session_state["help_history"]
    assert len(hist) == 1
    assert hist[0]["intent"] == "why_level"
    assert hist[0]["follow_ups"]

    # Follow-up butonuna tıkla -> istem olarak çalışsın
    fu_btn = next(b for b in at.button if b.key == "help_followup_0_0")
    fu_btn.click().run()
    assert not at.exception
    assert len(at.session_state["help_history"]) == 2

    # Plan rakamları ve AuditLog değişmemiş olmalı
    assert [m.value for m in at.metric if m.label == "Bütçe içi harcama ($)"] == spend_before
    assert list(at.session_state["ybs_audit_log"].entries) == audit_before

    # Hazır senaryo seçicisini (TEST-1A, TEST-1B, TEST-1C) dene ve güncel eşiği sor
    for preset_code in ("TEST-1A", "TEST-1B", "TEST-1C"):
        p_opt = next(o for o in at.selectbox(key="scenario_selector").options if preset_code in o)
        at.selectbox(key="scenario_selector").set_value(p_opt).run()
        assert not at.exception, f"{preset_code} hatası: {at.exception}"
    at.text_input(key="help_query_input").set_value("S-03 nedir?")
    at.button(key="help_submit_btn").click().run()
    assert not at.exception
    assert "30.000" in at.session_state["help_history"][-1]["text"]

    # Sentetik moda geç ve istem gönder
    synth_label = next(o for o in at.sidebar.radio(key="dataset_mode").options if "Sentetik" in o)
    at.sidebar.radio(key="dataset_mode").set_value(synth_label).run()
    assert not at.exception
    at.text_input(key="help_query_input").set_value("CMP-106 ne zaman biter?")
    at.button(key="help_submit_btn").click().run()
    assert not at.exception
    assert at.session_state["help_history"][-1]["intent"] == "stock"
    assert "CMP-106" in at.session_state["help_history"][-1]["text"]


def test_negative_and_large_budget_percentages_not_silently_corrupted(ctx):
    for q in ("bütçeyi -20% azaltırsam", "bütçeyi %-20 artırırsam"):
        ent = extract_entities(normalize(q))
        assert ent.pct == -20.0, q
        a = _ask(q, ctx)
        assert a.intent == "budget"
        assert "negatif" in a.text.lower()
        assert a.evidence.get("invalid_pct") == -20.0

    # 4+ basamaklı yüzde 3 haneye kırpılmamalı
    ent_big = extract_entities(normalize("bütçeyi %100000 artırırsam"))
    assert ent_big.pct == 100000.0
    a_big = _ask("bütçeyi %100000 artırırsam", ctx)
    assert a_big.intent == "budget" and a_big.evidence["target_step"] == 100000.0


def test_tukendi_inflection_and_rule_code_like_invalid_strings(ctx):
    a_stock = _ask("hangi bileşen tükendi", ctx)
    assert a_stock.intent == "stock" and "CMP-" in a_stock.text

    for code in ("P-0", "S-100", "R-07", "R-99"):
        a = _ask(f"{code} nedir", ctx)
        assert a.intent == "rule", code
        assert code in a.text and "geçerli bir kural kodu değil" in a.text


def test_ui_dynamic_help_captions_reflect_live_rules_without_hardcoding():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=25).run()
    assert not at.exception

    captions = " ".join(c.value for c in at.caption)
    assert "Stok ömrü (R-06)" in captions
    assert "İnsan-Döngüde (HITL)" in captions
    assert "30 dk" in captions

    # TEST-1C sonrası dinamik help ve açıklama metinleri 30.000 $ eşiğini yansıtmalı
    test1c_opt = next(o for o in at.selectbox(key="scenario_selector").options if "TEST-1C" in o)
    at.selectbox(key="scenario_selector").set_value(test1c_opt).run()
    assert not at.exception
    captions_1c = " ".join(c.value for c in at.caption)
    assert "30.000 $" in captions_1c

    w_auto = at.sidebar.number_input(key="rule_auto_limit")
    assert w_auto.value == 30000
    assert "30.000 $" in w_auto.help and "50.000 $" not in w_auto.help
    assert "S-00 (≤ 30.000 $)" in w_auto.help
    assert "S-00 / S-03" not in w_auto.help

    # Yönetici limiti, risk eşikleri, aşım % ve bütçe değişince tooltip sayıları canlı güncellenmeli
    at.sidebar.number_input(key="rule_manager_limit").set_value(400000).run()
    at.sidebar.slider(key="rule_max_risk_manager").set_value(0.65).run()
    at.sidebar.slider(key="rule_max_risk_auto").set_value(0.20).run()
    at.sidebar.slider(key="rule_max_overrun_pct").set_value(25).run()
    at.sidebar.number_input(key="rule_total_budget").set_value(500000).run()
    assert not at.exception

    w_mgr = at.sidebar.number_input(key="rule_manager_limit")
    assert w_mgr.value == 400000 and "400.000 $" in w_mgr.help and "250.000 $" not in w_mgr.help

    w_ra = at.sidebar.slider(key="rule_max_risk_auto")
    assert w_ra.value == 0.20 and "0.20" in w_ra.help and "0.25" not in w_ra.help
    assert "S-00 (≤ 0.20)" in w_ra.help and "S-00 / S-04" not in w_ra.help

    w_rm = at.sidebar.slider(key="rule_max_risk_manager")
    assert w_rm.value == 0.65 and "0.65" in w_rm.help and "0.55" not in w_rm.help

    w_ov = at.sidebar.slider(key="rule_max_overrun_pct")
    assert w_ov.value == 25 and "%25" in w_ov.help and "%15" not in w_ov.help

    w_tb = at.sidebar.number_input(key="rule_total_budget")
    assert w_tb.value == 500000 and "500.000 $" in w_tb.help and "350.000 $" not in w_tb.help
