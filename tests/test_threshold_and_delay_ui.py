"""test_threshold_and_delay_ui.py - Yetki eşiği on_change senkronu ve liman gecikme kaydırıcısı AppTest doğrulamaları."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from engine.loader import load_rules, load_state
from engine.ybs_rules import resolve_ybs_rules

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")


def _assert_page_healthy_with_tables(at: AppTest) -> None:
    assert not at.exception, f"Beklenmeyen istisna: {at.exception}"
    assert not any(
        "tutarsızlık" in e.value for e in at.error
    ), f"YBS eşik tutarsızlığı hatası çıkmamalı: {[e.value for e in at.error]}"
    assert any("Plan karşılaştırması" in s.value for s in at.subheader), "Plan karşılaştırması görünmeli"
    assert len(at.dataframe) >= 1, "Darboğaz ve sonuç tabloları görünmeli"


def test_auto_risk_above_manager_clamps_auto_and_keeps_tables():
    at = AppTest.from_file(APP_PATH, default_timeout=20).run()
    at.sidebar.slider(key="rule_max_risk_auto").set_value(0.70).run()

    _assert_page_healthy_with_tables(at)
    assert at.session_state["rule_max_risk_auto"] == pytest.approx(0.55)
    assert at.session_state["rule_max_risk_manager"] == pytest.approx(0.55)
    assert any("0.55" in w.value and "indirildi" in w.value for w in at.sidebar.warning)


def test_manager_risk_below_auto_clamps_auto_without_raising_manager():
    at = AppTest.from_file(APP_PATH, default_timeout=20).run()
    at.sidebar.slider(key="rule_max_risk_manager").set_value(0.15).run()

    _assert_page_healthy_with_tables(at)
    assert at.session_state["rule_max_risk_manager"] == pytest.approx(0.15)
    assert at.session_state["rule_max_risk_auto"] == pytest.approx(0.15)
    assert any("0.15" in w.value and "indirildi" in w.value for w in at.sidebar.warning)


def test_auto_limit_above_manager_and_manager_below_auto_both_clamp_auto():
    at = AppTest.from_file(APP_PATH, default_timeout=20).run()
    at.sidebar.number_input(key="rule_auto_limit").set_value(300000).run()

    _assert_page_healthy_with_tables(at)
    assert at.session_state["rule_auto_limit"] == 250000
    assert at.session_state["rule_manager_limit"] == 250000
    assert any("indirildi" in w.value for w in at.sidebar.warning)

    # Yönetici limiti otonomun altına çekilince de yalnızca otonom düşer
    at.sidebar.number_input(key="rule_manager_limit").set_value(40000).run()

    _assert_page_healthy_with_tables(at)
    assert at.session_state["rule_manager_limit"] == 40000
    assert at.session_state["rule_auto_limit"] == 40000
    assert any("indirildi" in w.value for w in at.sidebar.warning)


def test_delay_slider_guidance_toggle_and_5_vs_20_days():
    at = AppTest.from_file(APP_PATH, default_timeout=20).run()

    # Başlangıçta kutu kapalı, kaydırıcı devre dışı ve yanında nasıl açılacağı yazıyor
    assert at.session_state["include_transit"] is False
    assert at.sidebar.slider(key="delay_days").disabled is True
    assert any(
        "Yoldaki sevkiyatı hesaba kat" in c.value for c in at.sidebar.caption
    ), "Kaydırıcının nasıl açılacağı görünür metinle belirtilmeli"

    # Kutu işaretlenince kaydırıcı açılıyor
    at.sidebar.checkbox(key="include_transit").set_value(True).run()
    _assert_page_healthy_with_tables(at)
    assert at.sidebar.slider(key="delay_days").disabled is False

    # 5 gün gecikme: hata yok, sevkiyatlar hedef gün içinde
    at.sidebar.slider(key="delay_days").set_value(5).run()
    _assert_page_healthy_with_tables(at)
    assert at.session_state["delay_days"] == 5
    assert not any("sonucu değiştirmiyor" in i.value for i in at.sidebar.info)

    # 20 gün gecikme: hata yok, tüm sevkiyatlar hedef günü aştığı için etkisizlik mesajı görünür
    at.sidebar.slider(key="delay_days").set_value(20).run()
    _assert_page_healthy_with_tables(at)
    assert at.session_state["delay_days"] == 20
    assert any(
        "sonucu değiştirmiyor" in i.value and "hedef günü" in i.value
        for i in at.sidebar.info
    ), "Sevkiyat varışı hedef günü aştığında kullanıcı bilgilendirilmeli"


def test_presets_test1a_1b_1c_and_reset_keep_exact_thresholds():
    at = AppTest.from_file(APP_PATH, default_timeout=20).run()

    # Önce eşikleri bozup kırpmayı tetikle
    at.sidebar.slider(key="rule_max_risk_auto").set_value(0.70).run()
    assert at.session_state["rule_max_risk_auto"] == pytest.approx(0.55)

    def _select_scenario(prefix: str) -> None:
        sb = at.selectbox(key="scenario_selector")
        opt = next(o for o in sb.options if o.startswith(prefix))
        sb.set_value(opt).run()

    # TEST-1A
    _select_scenario("TEST-1A")
    _assert_page_healthy_with_tables(at)
    assert at.session_state["rule_auto_limit"] == 50000
    assert at.session_state["rule_manager_limit"] == 250000
    assert at.session_state["rule_max_risk_auto"] == pytest.approx(0.25)
    assert at.session_state["rule_max_risk_manager"] == pytest.approx(0.55)
    assert not any("indirildi" in w.value for w in at.sidebar.warning)

    # TEST-1B
    _select_scenario("TEST-1B")
    _assert_page_healthy_with_tables(at)
    assert at.session_state["rule_auto_limit"] == 50000
    assert at.session_state["rule_manager_limit"] == 250000
    assert at.session_state["rule_max_risk_auto"] == pytest.approx(0.25)
    assert at.session_state["rule_max_risk_manager"] == pytest.approx(0.55)

    # TEST-1C
    _select_scenario("TEST-1C")
    _assert_page_healthy_with_tables(at)
    assert at.session_state["rule_auto_limit"] == 30000
    assert at.session_state["rule_manager_limit"] == 250000
    assert at.session_state["rule_max_risk_auto"] == pytest.approx(0.25)
    assert at.session_state["rule_max_risk_manager"] == pytest.approx(0.55)

    # Sıfırla
    _select_scenario("Başlangıç")
    _assert_page_healthy_with_tables(at)
    assert at.session_state["rule_auto_limit"] == 50000
    assert at.session_state["rule_manager_limit"] == 250000
    assert at.session_state["rule_max_risk_auto"] == pytest.approx(0.25)
    assert at.session_state["rule_max_risk_manager"] == pytest.approx(0.55)
    assert at.session_state["include_transit"] is False


def test_resolve_ybs_rules_validation_remains_strict():
    state = load_state()
    base_rules = load_rules(state)

    bad_limit = dict(base_rules, auto_limit=300000, manager_limit=250000)
    with pytest.raises(ValueError, match="Otonom limit"):
        resolve_ybs_rules(bad_limit, state)

    bad_risk = dict(base_rules, max_risk_auto=0.70, max_risk_manager=0.55)
    with pytest.raises(ValueError, match="Risk eşikleri"):
        resolve_ybs_rules(bad_risk, state)
