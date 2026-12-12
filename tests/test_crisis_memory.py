"""tests/test_crisis_memory.py - Kriz Hafızası motoru ve salt okunur bilgi paneli testleri."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import engine.crisis_memory as cm
from engine.crisis_memory import (
    DEFAULT_MEMORY_PATH,
    assess,
    compare_sentence,
    crisis_types,
    history,
    load_memory,
)
from engine.governance import evaluate_plan_governance
from engine.loader import ORIGINAL_DATA_PATH, clone, load_rules, load_state
from engine.plans import build_all_plans

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")
RULES_PATH = ROOT / "rules" / "rules.json"


def test_load_memory_reads_data_copy_and_has_96_deliveries():
    assert DEFAULT_MEMORY_PATH == ROOT / "data" / "kriz-hafizasi-temsili.json"
    memory = load_memory()
    assert len(memory["teslimatlar"]) == 96
    assert "uydurma" in memory["uyari"].lower() or "temsili" in memory["uyari"].lower()


def test_rules_json_crisis_memory_block_has_exact_keys():
    raw = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    cfg = raw["crisis_memory"]
    assert set(cfg.keys()) == {"min_samples", "confidence_z", "crisis_type_map"}
    assert cfg["min_samples"] == 10
    assert cfg["confidence_z"] == pytest.approx(1.96)


def test_crisis_types_returns_expected_options():
    memory = load_memory()
    rules = load_rules(load_state(ORIGINAL_DATA_PATH))
    assert crisis_types(memory, rules=rules) == [
        "Tümü",
        "Deniz",
        "Kara",
        "Hava",
        "Hammadde",
        "Hava koşulu",
    ]


def test_assess_all_suppliers_counts_ci_and_sup05_unit_rate():
    memory = load_memory()
    rules = load_rules(load_state(ORIGINAL_DATA_PATH))

    expected_all = {
        "SUP-01": (8, 13),
        "SUP-02": (19, 20),
        "SUP-03": (15, 17),
        "SUP-04": (14, 15),
        "SUP-05": (7, 12),
        "SUP-06": (16, 19),
    }

    for sid, (exp_on_time, exp_total) in expected_all.items():
        stat = assess(memory, sid, crisis_type="Tümü", rules=rules)
        assert (stat["on_time"], stat["total"]) == (exp_on_time, exp_total)
        assert stat["on_time_rate"] == pytest.approx(exp_on_time / exp_total)
        assert 0.0 <= stat["ci_low"] <= stat["on_time_rate"] <= stat["ci_high"] <= 1.0
        assert stat["limited_data"] is False
        assert "effective" not in stat

    sup05 = assess(memory, "SUP-05", crisis_type="Tümü", rules=rules)
    assert round(sup05["unit_on_time_rate"] * 100.0, 1) == 34.3


def test_assess_deniz_counts_and_limited_data_label():
    memory = load_memory()
    rules = load_rules(load_state(ORIGINAL_DATA_PATH))

    sup04_deniz = assess(memory, "SUP-04", crisis_type="Deniz", rules=rules)
    sup05_deniz = assess(memory, "SUP-05", crisis_type="Deniz", rules=rules)

    assert (sup04_deniz["on_time"], sup04_deniz["total"]) == (6, 6)
    assert sup04_deniz["limited_data"] is True
    assert sup04_deniz["data_label"] == "veri sınırlı"

    assert (sup05_deniz["on_time"], sup05_deniz["total"]) == (2, 4)
    assert sup05_deniz["limited_data"] is True
    assert sup05_deniz["data_label"] == "veri sınırlı"


def test_compare_sentence_cmp103_short_lines_both_scopes_prices_and_single_limited_warning():
    memory = load_memory()
    state = load_state(ORIGINAL_DATA_PATH)
    rules = load_rules(state)

    sentence = compare_sentence(
        memory,
        "CMP-103",
        "SUP-05",
        "SUP-04",
        crisis_type="Tümü",
        rules=rules,
        state=state,
    )

    lines = [line for line in sentence.splitlines() if line.strip()]
    assert len(lines) >= 5, "Örnek özet tek uzun cümle yerine kısa satırlar olmalıdır"

    assert "$210" in sentence
    assert "$295" in sentence
    assert "CMP-103 kayıtları: 3/6" in sentence
    assert "Tüm parçalar: 7/12" in sentence
    assert "CMP-103 kayıtları: 4/4" in sentence
    assert "Tüm parçalar: 14/15" in sentence
    assert "örtüş" in sentence.lower()
    assert "CMP-103 kayıtlarındaki örneklem < 10 olduğundan veri sınırlı" in sentence
    assert sentence.lower().count("veri sınırlı") == 1
    assert "DISRUPTED" in sentence
    assert "kesintide" in sentence.lower()

    lowered = sentence.lower()
    for forbidden in ("sistem öğrendi", "gecikecek", "effective", "önerilir", "tercih edilmeli"):
        assert forbidden not in lowered


def test_compare_sentence_missing_side_skips_rate_comparison_and_warns_once():
    memory = load_memory()
    state = load_state(ORIGINAL_DATA_PATH)
    rules = load_rules(state)

    sentence = compare_sentence(
        memory,
        "CMP-103",
        "SUP-05",
        "SUP-04",
        crisis_type="Deniz",
        rules=rules,
        state=state,
    )

    assert "$210" in sentence
    assert "$295" in sentence
    assert "CMP-103 kayıtları: 2/4" in sentence
    assert "Tüm parçalar: 2/4" in sentence
    assert "CMP-103 kayıtları: 0/0" in sentence
    assert "Tüm parçalar: 6/6" in sentence
    assert "Bu filtrede karşılaştırma için yeterli kayıt yok" in sentence
    assert "%" not in sentence, "Eksik tarafta oran karşılaştırması yapılmamalı"
    assert "örtüş" not in sentence.lower()
    assert "CMP-103 kayıtlarındaki örneklem < 10 olduğundan veri sınırlı" in sentence
    assert sentence.lower().count("veri sınırlı") == 1
    assert "DISRUPTED" in sentence


def test_crisis_memory_functions_do_not_mutate_state_or_rules_and_have_no_scoring():
    memory = load_memory()
    state = load_state(ORIGINAL_DATA_PATH)
    rules = load_rules(state)
    state_before = copy.deepcopy(state)
    rules_before = copy.deepcopy(rules)

    _ = history(memory, "SUP-05", crisis_type="Deniz", rules=rules)
    _ = assess(memory, "SUP-05", crisis_type="Deniz", rules=rules)
    _ = compare_sentence(memory, "CMP-103", "SUP-05", "SUP-04", rules=rules, state=state)

    assert state == state_before
    assert rules == rules_before

    source_text = (ROOT / "engine" / "crisis_memory.py").read_text(encoding="utf-8")
    assert not hasattr(cm, "apply_crisis_memory")
    assert "apply_crisis_memory" not in source_text
    assert "prior_weight" not in source_text
    assert "effective" not in source_text
    assert "import streamlit" not in source_text


def test_load_memory_errors_on_missing_or_corrupt_file(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        load_memory(tmp_path / "yok.json")

    bad_file = tmp_path / "bozuk.json"
    bad_file.write_text("{bozuk json", encoding="utf-8")
    with pytest.raises(ValueError):
        load_memory(bad_file)


def _extract_plan_metrics(at: AppTest) -> list[tuple[str, str]]:
    labels = {
        "14G tahmini toplam kayıp ($)",
        "Bütçe içi harcama ($)",
        "14G tükenme cezası ($)",
        "En geç varış (gün)",
        "Ağırlıklı rota riski",
        "14G karşılanamayan (adet)",
    }
    return [(m.label, m.value) for m in at.metric if m.label in labels]


def _extract_plan_authority_headers(at: AppTest) -> list[str]:
    return [
        m.value
        for m in at.markdown
        if any(icon in m.value for icon in ("🟢", "🟡", "🔴"))
    ]


def test_app_original_mode_panel_does_not_alter_plans_or_authority_across_crisis_types():
    state = load_state(ORIGINAL_DATA_PATH)
    rules = load_rules(state)
    expected_plans = build_all_plans(clone(state), dict(rules), False)
    expected_gov_levels = [
        int(evaluate_plan_governance(p, state, rules)["plan_level"])
        for p in expected_plans
    ]

    at = AppTest.from_file(APP_PATH, default_timeout=20).run()
    assert not at.exception, f"Beklenmeyen istisna: {at.exception}"

    # Panel başlığı, uyarılar ve örnek cümle görünür olmalı
    assert any("Kriz Hafızası" in s.value for s in at.subheader)
    assert any(
        "Bu panel planları ve onayları etkilemez" in w.value
        and "uydurma" in w.value.lower()
        for w in at.warning
    )
    assert any(
        "CMP-103 kayıtları: 3/6" in i.value
        and "Tüm parçalar: 7/12" in i.value
        and "CMP-103 kayıtları: 4/4" in i.value
        and "Tüm parçalar: 14/15" in i.value
        and "$210" in i.value
        and "$295" in i.value
        and "DISRUPTED" in i.value
        and i.value.lower().count("veri sınırlı") == 1
        for i in at.info
    )

    # Plan harcaması, 14G cezası ve yetki seviyesi motorla birebir aynı kalmalı
    spend_vals = [m.value for m in at.metric if m.label == "Bütçe içi harcama ($)"]
    penalty_vals = [m.value for m in at.metric if m.label == "14G tükenme cezası ($)"]
    assert spend_vals == [f"{p['spend']:,.0f}" for p in expected_plans]
    assert penalty_vals == [f"{p['penalty_total']:,.0f}" for p in expected_plans]
    assert [int(p["authority"]["level"]) for p in expected_plans] == [
        int(p["authority"]["level"]) for p in build_all_plans(clone(state), dict(rules), False)
    ]
    assert len(expected_gov_levels) == 3

    metrics_before = _extract_plan_metrics(at)
    auth_before = _extract_plan_authority_headers(at)

    # Kriz türü değiştirildiğinde plan rakamları ve yetki seviyesi sabit kalmalı
    for ctype in ("Deniz", "Hava koşulu", "Tümü"):
        at.selectbox(key="crisis_memory_type").set_value(ctype).run()
        assert not at.exception, f"{ctype} seçilince istisna oluştu: {at.exception}"
        assert _extract_plan_metrics(at) == metrics_before
        assert _extract_plan_authority_headers(at) == auth_before
        if ctype == "Deniz":
            assert any(
                "Bu filtrede karşılaştırma için yeterli kayıt yok" in i.value
                and i.value.lower().count("veri sınırlı") == 1
                and "DISRUPTED" in i.value
                for i in at.info
            )


def test_app_synthetic_mode_hides_crisis_memory_panel():
    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception

    synth_label = next(o for o in at.sidebar.radio(key="dataset_mode").options if "Sentetik" in o)
    at.sidebar.radio(key="dataset_mode").set_value(synth_label).run()

    assert not at.exception, f"Sentetik modda beklenmeyen istisna: {at.exception}"
    assert not any("Kriz Hafızası" in s.value for s in at.subheader)
    assert not any(
        "Bu panel planları ve onayları etkilemez" in w.value for w in at.warning
    )
    assert "crisis_memory_type" not in [sb.key for sb in at.selectbox]


def test_app_unreadable_memory_file_shows_warning_without_crashing(monkeypatch, tmp_path: Path):
    import ui.crisis_memory_view as cmv

    missing = tmp_path / "eksik-kriz-hafizasi.json"
    monkeypatch.setattr(cmv, "DEFAULT_MEMORY_PATH", missing)

    at = AppTest.from_file(APP_PATH, default_timeout=20).run()
    assert not at.exception, f"Eksik veri dosyasında uygulama çökmemeli: {at.exception}"
    assert any(
        "okunamadı" in w.value.lower() and "Bu panel planları ve onayları etkilemez" in w.value
        for w in at.warning
    )
