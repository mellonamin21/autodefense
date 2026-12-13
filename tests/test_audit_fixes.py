"""tests/test_audit_fixes.py - 12 bağımsız denetim bulgusu için TDD testleri."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from engine.audit import AuditLog
from engine.governance import Level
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
from engine.whatif import apply_scenario_changes
from engine.ybs_rules import resolve_ybs_rules

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")


def test_01_disrupted_supplier_excluded_from_allocation():
    s = clone(load_state())
    for sup in s["suppliers"]:
        if sup["id"] == "SUP-02":
            sup["capabilities"]["CMP-101"]["max_capacity"] = 0
    plans = {p["name"]: p for p in build_all_plans(s, load_rules(s), False)}
    for pname, plan in plans.items():
        disrupted = [l for l in plan["lines"] if l["status"] == "DISRUPTED"]
        assert disrupted == [], f"{pname} DISRUPTED tedarikçiye sipariş verdi: {disrupted}"


def test_02_auto_lines_total_gt_auto_limit_blocks_autonomous_execution():
    log = AuditLog()
    log.detect("DIS-PORT-01")
    # Karar 2: plandaki otonom satır toplamı otonom limiti aşıyorsa engellenir
    with pytest.raises(ValueError, match="toplam"):
        log.auto_execute("CMP-101/SUP-03", "Otonom satır", level=Level.AUTO, auto_total=55000, auto_limit=50000)

    # Arayüzde başlangıç Dengeli (toplam 37.133 $ <= 50k $) izinlidir; TEST-1C (30k $)'da kilitlenir
    at = AppTest.from_file(APP_PATH, default_timeout=20)
    at.run()
    assert not at.exception
    at.selectbox(key="selected_plan_name").set_value("Dengeli (önerilen)").run()
    assert any(b.key == "ybs_batch_auto" for b in at.button)
    test1c = next(o for o in at.selectbox(key="scenario_selector").options if "TEST-1C" in o)
    at.selectbox(key="scenario_selector").set_value(test1c).run()  # TEST-1C: 30.000 $
    assert not any(b.key == "ybs_batch_auto" for b in at.button)


def test_03_supplier_slider_uses_scenario_state_not_base():
    at = AppTest.from_file(APP_PATH, default_timeout=20)
    at.run()
    at.sidebar.radio(key="dataset_mode").set_value("Sentetik Veri (40 bileşen, 20 tedarikçi, 60 senaryo)").run()
    at.selectbox(key="syn_scen_cat").set_value("Kapasite Düşüşü").run()
    at.button(key="btn_apply_syn_scen").click().run()  # SYN-SCEN-027

    def sup12_qty(app_obj) -> int:
        for df_el in app_obj.dataframe:
            df = df_el.value
            if "Tedarikçi" in df.columns and "Adet" in df.columns:
                return int(df[df["Tedarikçi"] == "SUP-12"]["Adet"].sum())
        return -1

    q_before = sup12_qty(at)
    at.sidebar.selectbox(key="selected_edit_sup").set_value("SUP-12").run()
    at.sidebar.slider(key="edit_sup_cap_SUP-12").set_value(95).run()
    q_first = sup12_qty(at)
    at.run()
    q_second = sup12_qty(at)

    assert q_first <= q_before, f"%95 kapasite siparişi artıramaz: önce={q_before}, sonra={q_first}"
    assert q_first == q_second, f"İlk çalıştırma ({q_first}) ile sonraki yenileme ({q_second}) uyuşmalı"


def test_04_plans_reads_profile_weights_from_rules():
    rjson = json.loads((ROOT / "rules" / "rules.json").read_text(encoding="utf-8"))
    s = load_state()
    r = load_rules(s)
    plans_default = {p["name"]: p for p in build_all_plans(clone(s), dict(r), False)}
    econ_rjson = rjson["profiles"]["En Ekonomik"]
    assert plans_default["En Ekonomik"]["weights"] == (
        econ_rjson["cost"],
        econ_rjson["time"],
        econ_rjson["risk"],
    )

    # rules["profiles"] değiştirildiğinde build_all_plans yeni ağırlıkları kullanmalı
    custom_rules = json.loads(json.dumps(r))
    custom_rules["profiles"]["En Ekonomik"] = {"cost": 0.60, "time": 0.25, "risk": 0.15, "use_penalty": False}
    plans_custom = {p["name"]: p for p in build_all_plans(clone(s), custom_rules, False)}
    assert plans_custom["En Ekonomik"]["weights"] == (0.60, 0.25, 0.15)


def test_05_economic_caption_is_conditional_not_hardcoded():
    # En Ekonomik cezasının Dengeli'den yüksek olduğu bir sentetik senaryo bul
    syn = load_state(ROOT / SYNTHETIC_DATA_PATH)
    syn_r = load_rules(syn)
    target_scen = None
    for sc in load_scenarios(ROOT / SYNTHETIC_SCENARIOS_PATH):
        st = clone(syn)
        ru = dict(syn_r)
        apply_scenario_changes(st, ru, sc["changes"])
        pls = {p["name"]: p for p in build_all_plans(st, ru, False)}
        if pls["En Ekonomik"]["penalty_total"] > pls["Dengeli (önerilen)"]["penalty_total"]:
            target_scen = sc
            break
    assert target_scen is not None

    at = AppTest.from_file(APP_PATH, default_timeout=20)
    at.run()
    at.sidebar.radio(key="dataset_mode").set_value("Sentetik Veri (40 bileşen, 20 tedarikçi, 60 senaryo)").run()
    at.selectbox(key="syn_scen_cat").set_value(target_scen["category"]).run()
    at.text_input(key="syn_scen_q").set_value(target_scen["id"]).run()
    at.button(key="btn_apply_syn_scen").click().run()
    assert not at.exception
    assert not any(
        "aynı bütçe tavanında daha fazla gün/adet kapsar" in c.value for c in at.caption
    ), "Ceza yüksekken yanlış açıklama dalı gösterilmemeli"
    assert any(
        ("yüksek olsa da" in c.value or "sıralamada gecikme cezasını hariç tuttuğu için" in c.value)
        for c in at.caption
    ), "Ceza yüksekken ilgili koşullu açıklama görünmeli"


def test_06_search_inputs_handle_regex_characters_safely():
    at = AppTest.from_file(APP_PATH, default_timeout=20)
    at.run()
    for key in ("filter_comp_q", "filter_sup_q", "filter_alloc_q"):
        at.text_input(key=key).set_value("(").run()
        assert not at.exception, f"{key}='(' regex hatasıyla çöktü: {at.exception}"
        at.text_input(key=key).set_value("").run()


def test_07_load_state_validates_types_and_non_negative(tmp_path):
    orig = load_state(ROOT / ORIGINAL_DATA_PATH)
    for bad_val in (None, "36", -10):
        bad = clone(orig)
        bad["components"][0]["current_stock"] = bad_val
        p = tmp_path / f"bad_{type(bad_val).__name__}.json"
        p.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises((ValueError, TypeError)):
            load_state(p)


def test_08_app_prevents_inconsistent_rules_and_keeps_strict_validation():
    # Motor doğrulaması gevşetilmez: geçersiz kombinasyon doğrudan reddedilir
    state = load_state()
    bad_rules = dict(load_rules(state), auto_limit=300000, manager_limit=250000)
    with pytest.raises(ValueError, match="Otonom limit"):
        resolve_ybs_rules(bad_rules, state)

    # Arayüz on_change ile otonom limiti yönetici limitine indirir; sayfa durmaz
    at = AppTest.from_file(APP_PATH, default_timeout=20)
    at.run()
    at.sidebar.number_input(key="rule_auto_limit").set_value(300000).run()
    assert not at.exception
    assert not any("tutarsızlık" in e.value for e in at.error)
    assert at.session_state["rule_auto_limit"] == 250000
    assert at.session_state["rule_manager_limit"] == 250000
    assert any("indirildi" in w.value for w in at.sidebar.warning)
    assert any("Plan karşılaştırması" in s.value for s in at.subheader)


def test_09_audit_blocks_duplicate_decision_and_unauthorized_roles():
    log = AuditLog()
    log.detect("DIS-PORT-01")
    log.auto_execute("CMP-102/SUP-02", "ilk", level=Level.AUTO)
    with pytest.raises(ValueError, match="zaten"):
        log.auto_execute("CMP-102/SUP-02", "ikinci", level=Level.AUTO)

    # Yetkisiz rol (Stajyer) ve düşük seviye rol (Tedarik Yöneticisi) Seviye 2 onayı veremez
    with pytest.raises(ValueError, match="yetkili değil"):
        log.approve("CMP-101/SUP-02", "Stajyer", Level.CRISIS, "onay")
    with pytest.raises(ValueError, match="yetkili değil"):
        log.approve("CMP-101/SUP-02", "Tedarik Yöneticisi", Level.CRISIS, "onay")

    # Yetkili rol (Kriz Masası) onaylar, ikinci kez aynı siparişi onaylayamaz
    log.approve("CMP-101/SUP-02", "Kriz Masası", Level.CRISIS, "onay")
    with pytest.raises(ValueError, match="zaten"):
        log.approve("CMP-101/SUP-02", "Kriz Masası", Level.CRISIS, "tekrar")

    # Geri alınan otonom sipariş tekrar otonom yürütülemez ama insan onayı alabilir
    log.revert_auto("CMP-102/SUP-02", "Tedarik Yöneticisi", "Fiyat revizyonu")
    with pytest.raises(ValueError, match="geri alınd"):
        log.auto_execute("CMP-102/SUP-02", "tekrar otonom", level=Level.AUTO)
    log.approve("CMP-102/SUP-02", "Tedarik Yöneticisi", Level.MANAGER, "Revize sonrası onay")


def test_10_whatif_unknown_id_raises_error():
    st = clone(load_state())
    ru = load_rules(st)
    with pytest.raises(KeyError):
        apply_scenario_changes(st, ru, {"CMP-999.daily_consumption": 99})
    with pytest.raises(KeyError):
        apply_scenario_changes(st, ru, {"SUP-99.lead_time_days": 1})
    with pytest.raises(ValueError):
        apply_scenario_changes(st, ru, {"no_dot": 5})


def test_11_load_scenarios_handles_json_list(tmp_path):
    p = tmp_path / "list_scenarios.json"
    p.write_text(json.dumps([{"id": "S1", "name": "Test"}]), encoding="utf-8")
    res = load_scenarios(p)
    assert res == [{"id": "S1", "name": "Test"}]


def test_12_pyproject_declares_app_dependencies():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = " ".join(data.get("project", {}).get("dependencies", [])).lower()
    for pkg in ("streamlit", "pandas", "plotly"):
        assert pkg in deps, f"pyproject.toml dependencies içinde {pkg} eksik"


def test_13_dataset_switch_clears_search_filters_and_zero_budget_avoids_inf_text():
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=25).run()
    assert not at.exception

    # Sentetik modda arama filtresi yazıp Orijinal moda dönünce filtre temizlenmeli
    synth_label = next(o for o in at.sidebar.radio(key="dataset_mode").options if "Sentetik" in o)
    orig_label = next(o for o in at.sidebar.radio(key="dataset_mode").options if "Orijinal" in o)
    at.sidebar.radio(key="dataset_mode").set_value(synth_label).run()
    assert not at.exception
    at.text_input(key="filter_comp_q").set_value("CMP-135").run()
    at.sidebar.radio(key="dataset_mode").set_value(orig_label).run()
    assert not at.exception
    assert at.session_state.get("filter_comp_q", "") == ""

    # Toplam acil bütçe 0 yapıldığında ekranda ham '%inf' görünmemeli
    at.sidebar.number_input(key="rule_total_budget").set_value(0).run()
    assert not at.exception
    all_texts = [
        str(x.value)
        for x in (*at.warning, *at.error, *at.info, *at.markdown, *at.caption, *at.success)
    ]
    assert not any("%inf" in txt.lower() for txt in all_texts), f"Ham '%inf' göründü: {all_texts}"
    assert any("bütçe 0 $" in txt.lower() or "bütçe tavanı 0 $" in txt.lower() for txt in all_texts)
