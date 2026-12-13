"""tests/test_backup_plan.py - Hazır B Planı motoru ve salt okunur arayüz paneli testleri."""

from __future__ import annotations

import ast
import copy
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from engine.backup_plan import (
    PANEL_NOTES,
    STATUS_FULL,
    STATUS_NONE,
    STATUS_PARTIAL,
    build_backup_plan,
)
from engine.governance import evaluate_plan_governance
from engine.loader import ORIGINAL_DATA_PATH, clone, load_rules, load_state
from engine.plans import build_all_plans
from engine.ybs_rules import resolve_ybs_rules

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")


def _en_ekonomik_plan():
    state = load_state(ORIGINAL_DATA_PATH)
    rules = load_rules(state)
    plans = {p["name"]: p for p in build_all_plans(state, rules, include_transit=False)}
    return state, rules, plans["En Ekonomik"]


def _find_backup_df(at: AppTest):
    for df_el in at.dataframe:
        df = df_el.value
        if "Kritik Satır" in df.columns and "Karşılanamayan (adet)" in df.columns:
            return df
    raise AssertionError("Hazır B Planı tablosu bulunamadı.")


def test_en_ekonomik_original_expected_backups_and_costs():
    state, rules, plan = _en_ekonomik_plan()
    report = build_backup_plan(plan, state, rules)
    by_key = {ln.line_key: ln for ln in report.lines}

    # CMP-101/SUP-03 70 -> En Ekonomik (use_penalty=False) altında SUP-06 70, ek mal -6300 $
    c101_s03 = by_key["CMP-101/SUP-03"]
    assert c101_s03.ordered_qty == 70
    assert c101_s03.status == STATUS_FULL
    assert [(b.supplier_id, b.qty) for b in c101_s03.backups] == [("SUP-06", 70)]
    assert c101_s03.covered_qty == 70
    assert c101_s03.unmet_qty == 0
    assert c101_s03.extra_goods_cost_usd == pytest.approx(-6300.0)
    assert c101_s03.added_fixed_shipping_usd == pytest.approx(0.0)
    assert c101_s03.min_arrival_days == 5
    assert c101_s03.arrival_days == 5
    # CMP-101 stok ömrü = 36/9 = 4.0 gün; en geç gelen yedek SUP-06 (5 gün) -> max(0, 5 - 4) = 1.0 gün
    assert c101_s03.days_of_supply == pytest.approx(4.0)
    assert c101_s03.stockout_gap_days == pytest.approx(1.0)
    assert c101_s03.budget_exceeded is False
    assert c101_s03.budget_overrun_usd == pytest.approx(0.0)

    # CMP-105/SUP-02 40 -> SUP-06 40
    c105_s02 = by_key["CMP-105/SUP-02"]
    assert c105_s02.ordered_qty == 40
    assert c105_s02.status == STATUS_FULL
    assert [(b.supplier_id, b.qty) for b in c105_s02.backups] == [("SUP-06", 40)]
    assert c105_s02.unmet_qty == 0
    assert c105_s02.arrival_days == 5
    # CMP-105 stok ömrü = 21/7 = 3.0 gün; en geç gelen yedek SUP-06 (5 gün) -> max(0, 5 - 3) = 2.0 gün
    assert c105_s02.days_of_supply == pytest.approx(3.0)
    assert c105_s02.stockout_gap_days == pytest.approx(2.0)

    # CMP-105/SUP-06 12 -> Yok
    c105_s06 = by_key["CMP-105/SUP-06"]
    assert c105_s06.ordered_qty == 12
    assert c105_s06.status == STATUS_NONE
    assert c105_s06.backups == ()
    assert c105_s06.covered_qty == 0
    assert c105_s06.unmet_qty == 12
    assert c105_s06.arrival_days is None
    assert c105_s06.stockout_gap_days is None


def test_supplier_level_budget_warning_counts_new_fixed_shipping_once():
    """Düşen tedarikçinin birden fazla kritik satırı aynı yeni yedek tedarikçiyi kullanırsa
    sabit nakliye yalnızca bir kez sayılır ve ek mal bedelleri toplanır.
    """
    state = load_state(ORIGINAL_DATA_PATH)
    # SUP-02 planda yok olacak; SUP-04 hem CMP-102 hem CMP-105 kritik satırlarını taşıyacak.
    # SUP-03 ve SUP-06 kapasitesini sıfırlayalım ki her iki satır da yeni giren SUP-02'ye (sabit nakliye 9200 $) gitsin.
    for sup in state["suppliers"]:
        if sup["id"] in ("SUP-03", "SUP-06"):
            for cap in sup["capabilities"].values():
                cap["max_capacity"] = 0

    # Aktif plan yalnızca SUP-04'ü kullanıyor -> SUP-02 plana YENİ giriyor (fixed_shipping_cost_usd = 9200).
    # CMP-102: SUP-04 (1150) -> SUP-02 (1420), 20 adet => ek mal = 20 * 270 = +5400 $
    # CMP-105: SUP-04 (2250) -> SUP-02 (2600), 10 adet => ek mal = 10 * 350 = +3500 $
    # Toplam ek mal = 8900 $, yeni sabit nakliye (SUP-02 bir kez) = 9200 $, toplam artış = 18100 $.
    active_spend = 300000.0
    active_plan = {
        "name": "En Ekonomik",
        "weights": (0.70, 0.10, 0.20),
        "spend": active_spend,
        "lines": [
            {
                "component": "CMP-102",
                "supplier": "SUP-04",
                "status": "ACTIVE",
                "mode": "ROAD",
                "qty": 20,
                "unit_cost": 1150,
                "arrival": 3,
            },
            {
                "component": "CMP-105",
                "supplier": "SUP-04",
                "status": "ACTIVE",
                "mode": "ROAD",
                "qty": 10,
                "unit_cost": 2250,
                "arrival": 3,
            },
        ],
    }

    # Tavan 320.000 $: tek nakliye ile 318.100 $ <= 320.000 $ (bütçe içinde).
    # Nakliye satır başına 2 kez sayılsaydı 327.300 $ > 320.000 $ olup hatalı uyarı verirdi.
    rules_fits = {"total_budget": 320000.0}
    rep_fits = build_backup_plan(active_plan, state, rules_fits)
    assert len(rep_fits.supplier_budget_impacts) == 1
    imp_fits = rep_fits.supplier_budget_impacts[0]
    assert imp_fits.dropped_supplier_id == "SUP-04"
    assert imp_fits.critical_line_keys == ("CMP-102/SUP-04", "CMP-105/SUP-04")
    assert imp_fits.total_extra_goods_cost_usd == pytest.approx(8900.0)
    assert imp_fits.new_backup_suppliers == ("SUP-02",)
    assert imp_fits.added_fixed_shipping_usd == pytest.approx(9200.0)
    assert imp_fits.projected_spend_usd == pytest.approx(318100.0)
    assert imp_fits.budget_exceeded is False
    assert rep_fits.budget_warnings == ()
    assert all(not ln.budget_exceeded for ln in rep_fits.lines)

    # Tavan 315.000 $: tek nakliye ile 318.100 $ > 315.000 $ (+3.100 $ aşım, tek tedarikçi uyarısı)
    rules_over = {"total_budget": 315000.0}
    rep_over = build_backup_plan(active_plan, state, rules_over)
    imp_over = rep_over.supplier_budget_impacts[0]
    assert imp_over.added_fixed_shipping_usd == pytest.approx(9200.0)
    assert imp_over.projected_spend_usd == pytest.approx(318100.0)
    assert imp_over.budget_exceeded is True
    assert imp_over.budget_overrun_usd == pytest.approx(3100.0)
    assert len(rep_over.budget_warnings) == 1
    assert "SUP-04" in rep_over.budget_warnings[0]
    assert "SUP-02" in rep_over.budget_warnings[0]
    assert all(ln.budget_exceeded and ln.budget_overrun_usd == pytest.approx(3100.0) for ln in rep_over.lines)


def test_partial_and_none_unmet_qty_and_latest_backup_gap_days():
    """Kısmi ve Yok durumlarında karşılanamayan adet ile en geç gelen yedeğe göre boşluk günü doğrulanır."""
    state, rules, plan = _en_ekonomik_plan()

    # CMP-101 için SUP-06 kapasitesini 12'ye düşürelim (planda 2 kullanıldığı için boş kapasite 10 kalır).
    # CMP-101/SUP-03 (70 adet) -> SUP-02: 45 (2. gün) + SUP-06: 10 (5. gün) = 55 adet; 15 adet karşılanamıyor (Kısmi).
    for sup in state["suppliers"]:
        if sup["id"] == "SUP-06":
            sup["capabilities"]["CMP-101"]["max_capacity"] = 12

    report = build_backup_plan(plan, state, rules)
    by_key = {ln.line_key: ln for ln in report.lines}

    partial_line = by_key["CMP-101/SUP-03"]
    assert partial_line.status == STATUS_PARTIAL
    assert [(b.supplier_id, b.qty, b.arrival_days) for b in partial_line.backups] == [
        ("SUP-06", 10, 5),
        ("SUP-02", 45, 2),
    ]
    assert partial_line.covered_qty == 55
    assert partial_line.unmet_qty == 15
    # Aynı adet (55) için ek mal bedeli: 45*(2150-1580) + 10*(1490-1580) = 25650 - 900 = 24750
    assert partial_line.extra_goods_cost_usd == pytest.approx(24750.0)
    # En geç gelen yedek SUP-06 (5 gün), stok ömrü 36/9 = 4.0 gün -> max(0, 5 - 4.0) = 1.0 gün
    assert partial_line.min_arrival_days == 2
    assert partial_line.arrival_days == 5
    assert partial_line.stockout_gap_days == pytest.approx(1.0)

    # En geç gelen yedek stok ömründen erken gelirse boşluk 0.0 gün olur (CMP-101/SUP-06 -> SUP-02, 2 <= 4.0)
    fast_line = by_key["CMP-101/SUP-06"]
    assert fast_line.status == STATUS_FULL
    assert fast_line.arrival_days == 2
    assert fast_line.stockout_gap_days == pytest.approx(0.0)

    # Yok durumu: CMP-105/SUP-06 -> 12 adet karşılanamıyor
    none_line = by_key["CMP-105/SUP-06"]
    assert none_line.status == STATUS_NONE
    assert none_line.covered_qty == 0
    assert none_line.unmet_qty == 12
    assert none_line.arrival_days is None
    assert none_line.stockout_gap_days is None


def test_excluded_rejected_pairs_are_not_suggested_as_backups():
    state, rules, plan = _en_ekonomik_plan()

    rep = build_backup_plan(
        plan,
        state,
        rules,
        excluded_pairs=[("CMP-101", "SUP-02"), ("CMP-105", "SUP-06")],
    )
    by_key = {ln.line_key: ln for ln in rep.lines}

    # SUP-02 reddedildiği için CMP-101/SUP-03 tüm 70 adedi SUP-06'dan alır
    c101_s03 = by_key["CMP-101/SUP-03"]
    assert [(b.supplier_id, b.qty) for b in c101_s03.backups] == [("SUP-06", 70)]
    assert c101_s03.excluded_rejected_suppliers == ("SUP-02",)

    # SUP-06 reddedildiği için CMP-105/SUP-02 yedeği kalmaz (Yok, 40 açık)
    c105_s02 = by_key["CMP-105/SUP-02"]
    assert c105_s02.status == STATUS_NONE
    assert c105_s02.unmet_qty == 40
    assert c105_s02.excluded_rejected_suppliers == ("SUP-06",)


def test_uses_live_rules_budget_without_reading_disk_and_handles_no_critical_orders(monkeypatch):
    state, rules, plan = _en_ekonomik_plan()
    r_high = resolve_ybs_rules({**rules, "total_budget": 370000.0}, state)

    # Diskten rules/rules.json okunmaya çalışılırsa hata fırlat
    orig_read_text = Path.read_text

    def _forbid_rules_json(self: Path, *args, **kwargs):
        if self.name == "rules.json":
            raise AssertionError("backup_plan.py rules/rules.json dosyasını diskten okumamalıdır!")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _forbid_rules_json)

    # Canlı YbsRules (r_obj) ile tavan yükseltilince uyarı kalkmalı
    rep_high = build_backup_plan(plan, state, r_high)
    assert rep_high.total_budget_usd == pytest.approx(370000.0)
    assert rep_high.budget_warnings == ()

    # Canlı dict ile tavan 340.000 $ yapılınca SUP-06 (340.500 $), 330.000 $ yapılınca SUP-03 ve SUP-06 uyarısı görünmeli
    rep_340 = build_backup_plan(plan, state, {**rules, "total_budget": 340000.0})
    assert rep_340.total_budget_usd == pytest.approx(340000.0)
    warn_sups_340 = {imp.dropped_supplier_id for imp in rep_340.supplier_budget_impacts if imp.budget_exceeded}
    assert "SUP-06" in warn_sups_340

    rep_low = build_backup_plan(plan, state, {**rules, "total_budget": 330000.0})
    assert rep_low.total_budget_usd == pytest.approx(330000.0)
    warn_sups = {imp.dropped_supplier_id for imp in rep_low.supplier_budget_impacts if imp.budget_exceeded}
    assert {"SUP-03", "SUP-06"}.issubset(warn_sups)

    # Aktif planda CRITICAL sipariş yoksa hata vermeden boş rapor dönmeli
    no_crit_plan = {
        "name": "En Ekonomik",
        "weights": (0.70, 0.10, 0.20),
        "spend": 10000.0,
        "lines": [
            {
                "component": "CMP-103",
                "supplier": "SUP-04",
                "status": "ACTIVE",
                "mode": "ROAD",
                "qty": 10,
                "unit_cost": 295,
                "arrival": 3,
            }
        ],
    }
    empty_rep = build_backup_plan(no_crit_plan, state, r_high)
    assert empty_rep.lines == ()
    assert empty_rep.supplier_budget_impacts == ()
    assert empty_rep.budget_warnings == ()
    assert empty_rep.full_count == empty_rep.partial_count == empty_rep.none_count == 0


def test_engine_purity_immutability_and_no_activation_button():
    state, rules, plan = _en_ekonomik_plan()
    state_before = copy.deepcopy(state)
    rules_before = copy.deepcopy(rules)
    plan_before = copy.deepcopy(plan)

    _ = build_backup_plan(plan, state, rules)
    assert state == state_before
    assert rules == rules_before
    assert plan == plan_before

    engine_src = (ROOT / "engine" / "backup_plan.py").read_text(encoding="utf-8")
    tree = ast.parse(engine_src)
    imported_names: set[str] = set()
    called_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported_names.add(node.module)
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called_names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                called_names.add(node.func.attr)
    assert all("streamlit" not in name.lower() for name in imported_names)
    assert "preview_partial_replan" not in imported_names
    assert "preview_partial_replan" not in called_names
    assert "rules.json" not in engine_src

    view_src = (ROOT / "ui" / "backup_plan_view.py").read_text(encoding="utf-8")
    view_tree = ast.parse(view_src)
    view_calls = {
        node.func.attr
        for node in ast.walk(view_tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert not ({"button", "form_submit_button", "download_button"} & view_calls)


def test_app_backup_panel_readonly_notes_live_budget_and_no_plan_or_approval_mutation():
    state = load_state(ORIGINAL_DATA_PATH)
    rules = load_rules(state)
    expected_plans = build_all_plans(clone(state), dict(rules), False)
    expected_gov_labels = [
        evaluate_plan_governance(p, state, rules)["cumulative_effective_label"] for p in expected_plans
    ]

    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception, f"Beklenmeyen istisna: {at.exception}"

    # Plan kartları ve yetki seviyeleri motorla birebir aynı kalmalı
    spend_vals = [m.value for m in at.metric if m.label == "Bütçe içi harcama ($)"]
    penalty_vals = [m.value for m in at.metric if m.label == "14G tükenme cezası ($)"]
    assert spend_vals == [f"{p['spend']:,.0f}".replace(",", ".") for p in expected_plans]
    assert penalty_vals == [f"{p['penalty_total']:,.0f}".replace(",", ".") for p in expected_plans]
    md_joined = " ".join(m.value for m in at.markdown)
    for lbl in expected_gov_labels:
        assert lbl in md_joined

    # Oturumdaki onaylar ve denetim izi panel tarafından kirletilmemeli
    assert len(at.session_state["ds_approved_keys"]) == 0
    audit_log = at.session_state["ybs_audit_log"]
    initial_audit_snapshot = [(e.action, e.target, e.actor) for e in audit_log.entries]
    assert len(initial_audit_snapshot) == 1
    assert audit_log.latest_decision_by_target() == {}

    # 3 zorunlu not görünür olmalı
    captions_joined = " ".join(c.value for c in at.caption)
    for note in PANEL_NOTES:
        assert note in captions_joined, f"Zorunlu not eksik: {note}"

    # En Ekonomik planını seç ve beklenen tablo satırlarını doğrula
    at.selectbox(key="selected_plan_name").set_value("En Ekonomik").run()
    assert not at.exception
    assert len(at.session_state["ds_approved_keys"]) == 0
    assert [(e.action, e.target, e.actor) for e in at.session_state["ybs_audit_log"].entries] == initial_audit_snapshot

    df = _find_backup_df(at)
    rows_by_key = {row["Kritik Satır"]: row for _, row in df.iterrows()}

    assert rows_by_key["CMP-101/SUP-03"]["Durum"] == "Tam"
    assert "SUP-06: 70 adet" in rows_by_key["CMP-101/SUP-03"]["Yedekler (adet)"]
    assert float(rows_by_key["CMP-101/SUP-03"]["Ek Mal Bedeli ($)"]) == pytest.approx(-6300.0)
    assert int(rows_by_key["CMP-101/SUP-03"]["Karşılanamayan (adet)"]) == 0

    assert rows_by_key["CMP-105/SUP-02"]["Durum"] == "Tam"
    assert "SUP-06: 40 adet" in rows_by_key["CMP-105/SUP-02"]["Yedekler (adet)"]
    assert int(rows_by_key["CMP-105/SUP-02"]["Karşılanamayan (adet)"]) == 0

    assert rows_by_key["CMP-105/SUP-06"]["Durum"] == "Yok"
    assert int(rows_by_key["CMP-105/SUP-06"]["Karşılanamayan (adet)"]) == 12
    assert "12 adet açık" in rows_by_key["CMP-105/SUP-06"]["Yedekler (adet)"]

    # Bütçe tavanı 340.000 $ yapılınca SUP-06 (+1.320 $) bütçe aşımı uyarısı görünmeli, 600.000 $ yapılınca kalkmalı
    assert any("350.000 $" in c.value for c in at.caption)
    at.sidebar.number_input(key="rule_total_budget").set_value(340000).run()
    assert not at.exception
    assert any("Bütçe aşımı uyarısı" in w.value and "SUP-06" in w.value for w in at.warning)
    at.sidebar.number_input(key="rule_total_budget").set_value(600000).run()
    assert not at.exception
    assert any("600.000 $" in c.value for c in at.caption)
    assert not any("Bütçe aşımı uyarısı" in w.value and "SUP-06" in w.value for w in at.warning)


def test_app_backup_panel_handles_no_critical_orders_gracefully():
    """Aktif planda CRITICAL sipariş yoksa panel hata vermeden açıklayıcı mesaj göstermeli."""
    at = AppTest.from_file(APP_PATH, default_timeout=25)
    # Kritik bileşenlerin (CMP-101, CMP-102, CMP-105) stoklarını 14 günlük ihtiyacı aşacak şekilde yükselt
    at.session_state["comp_edits"] = {
        "CMP-101": {"current_stock": 500},
        "CMP-102": {"current_stock": 500},
        "CMP-105": {"current_stock": 500},
    }
    at.run()
    assert not at.exception, f"Kritik sipariş yokken istisna oluştu: {at.exception}"
    assert any("Aktif planda CRITICAL seviyede sipariş satırı bulunmuyor." in i.value for i in at.info)


def test_app_backup_panel_uses_post_override_active_plan_and_session_excluded_pairs():
    """Panel override sonrası aktif planı ve oturumda reddedilen çiftleri yansıtmalı."""
    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception

    # En Ekonomik planına geç ve oturumda CMP-101/SUP-02 çiftini reddedilmiş olarak işaretle
    at.selectbox(key="selected_plan_name").set_value("En Ekonomik").run()
    assert not at.exception

    # Aktif plan üzerinde override sonrası satır miktarını değiştir ve oturumda reddedilen çift ekle
    session = at.session_state["ds_session"]
    for ln in session.active_plan["lines"]:
        if ln["component"] == "CMP-101" and ln["supplier"] == "SUP-03":
            ln["qty"] = 50
            break
    at.session_state["ds_excluded_pairs"] = {("CMP-101", "SUP-02")}
    at.run()
    assert not at.exception

    df = _find_backup_df(at)
    rows_by_key = {row["Kritik Satır"]: row for _, row in df.iterrows()}
    assert int(rows_by_key["CMP-101/SUP-03"]["Sipariş (adet)"]) == 50
    # SUP-02 oturumda reddedildiği için yalnızca SUP-06 önerilmeli
    assert "SUP-02" not in rows_by_key["CMP-101/SUP-03"]["Yedekler (adet)"]
    assert "SUP-06: 50 adet" in rows_by_key["CMP-101/SUP-03"]["Yedekler (adet)"]


def test_app_backup_panel_negative_cost_note_and_synthetic_summary_expander():
    """Orijinalde tek uyarı + eksi maliyet olgusal notu; sentetikte >2 uyarı özet + kapalı expander."""
    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception

    at.selectbox(key="selected_plan_name").set_value("En Ekonomik").run()
    assert not at.exception

    # Orijinal veride eksi ek mal bedeli olgusal notu görünmeli
    assert any(
        "Eksi tutar, yedeğin birim maliyetinin plandakinden düşük olduğunu gösterir" in c.value
        and "varış günü ve boşluk sütununa bakın" in c.value
        for c in at.caption
    )
    # Orijinal veride bütçe aşımı sayısı <= 2 olduğu için expander kullanılmamalı
    orig_budget_warns = [w.value for w in at.warning if "Bütçe aşımı uyarısı" in w.value]
    assert len(orig_budget_warns) <= 2
    assert not any("Tedarikçi bazlı bütçe aşımı detayları" in e.label for e in at.expander)

    # Sentetik modda >2 bütçe uyarısı tek özet warning + kapalı expander içinde olmalı
    synth_label = next(o for o in at.sidebar.radio(key="dataset_mode").options if "Sentetik" in o)
    at.sidebar.radio(key="dataset_mode").set_value(synth_label).run()
    assert not at.exception

    syn_budget_warns = [w.value for w in at.warning if "Bütçe aşımı uyarısı" in w.value]
    assert len(syn_budget_warns) == 1
    assert "tedarikçinin tekil düşüşünde" in syn_budget_warns[0]
    detail_expanders = [e for e in at.expander if "Tedarikçi bazlı bütçe aşımı detayları" in e.label]
    assert len(detail_expanders) == 1
    assert detail_expanders[0].proto.expanded is False


def test_backup_plan_zero_budget_omits_zero_percent_overrun():
    """Bütçe tavanı 0 $ iken bütçe aşımı uyarısında '+%0.0' / '+%0,0' yazmamalı."""
    state, rules, plan = _en_ekonomik_plan()
    rep = build_backup_plan(plan, state, {**rules, "total_budget": 0.0})
    assert rep.budget_warnings
    for warn in rep.budget_warnings:
        assert "+%0" not in warn
        assert "(0 $)" in warn
        assert "aşar." in warn
