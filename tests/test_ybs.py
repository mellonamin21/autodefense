"""tests/test_ybs.py - Gerçek Senaryo 1 verisi ve rules/rules.json üzerinde YBS testleri.

Çalıştırma:
    python -m pytest -v
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from engine.audit import APPROVE, AUTO, DETECT, OVERRIDE, REVERT, AuditLog
from engine.governance import (
    Level,
    budget_overrun_pct,
    component_status,
    evaluate_order_line,
    evaluate_plan_governance,
    usd,
)
from engine.kpi import baseline_unit_costs, compute_kpis, no_action_penalty_usd
from engine.ybs_rules import DEFAULT_RULES_PATH, resolve_ybs_rules

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "senaryo-1-tedarik-verisi.json"


@pytest.fixture
def scenario() -> dict:
    assert DATA_PATH.is_file(), f"Senaryo veri dosyası bulunamadı: {DATA_PATH}"
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def rules(scenario: dict):
    return resolve_ybs_rules(state=scenario)


# ---------------------------------------------------------------------------
# 1. Kural dosyası ve öncelik sırası (ybs_rules.py)
# ---------------------------------------------------------------------------

def test_rules_load_and_precedence(scenario, rules):
    assert rules.total_budget == 350000
    assert rules.auto_limit == 50000
    assert rules.manager_limit == 250000
    assert rules.max_risk_auto == 0.25
    assert rules.max_risk_manager == 0.55
    assert rules.max_overrun_pct == 15
    assert rules.critical_dos == 5
    assert rules.warning_dos == 8
    assert rules.revert_window_min == 30
    assert rules.sla_for(Level.AUTO) == 0
    assert rules.sla_for(Level.MANAGER) == 30
    assert rules.sla_for(Level.CRISIS) == 10

    # UI'dan gelen canlı dict, state ve rules.json üzerine yazılır
    live = resolve_ybs_rules(rules={"auto_limit": 40000}, state=scenario)
    assert live.auto_limit == 40000
    assert live.manager_limit == 250000

    # state['governance_rules'] What-If yaması (TEST-1C) rules.json'ı geçersiz kılar
    patched_state = json.loads(json.dumps(scenario))
    patched_state["governance_rules"]["auto_approve_budget_limit"] = 30000
    r_1c = resolve_ybs_rules(state=patched_state)
    assert r_1c.auto_limit == 30000


def test_rules_validation_errors(scenario, tmp_path):
    with pytest.raises(ValueError, match="Otonom limit"):
        resolve_ybs_rules(rules={"auto_limit": 300000}, state=scenario)

    with pytest.raises(ValueError, match="Risk eşikleri"):
        resolve_ybs_rules(rules={"max_risk_auto": 0.60}, state=scenario)

    raw = json.loads(DEFAULT_RULES_PATH.read_text(encoding="utf-8"))
    raw["profiles"]["En Hızlı"] = {"cost": 0.5, "time": 0.5, "risk": 0.5}
    bad_file = tmp_path / "bad_rules.json"
    bad_file.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="ağırlık toplamı"):
        resolve_ybs_rules(state=scenario, rules_path=bad_file)


# ---------------------------------------------------------------------------
# 2. Gerçek Senaryo 1 verisi el hesabı doğrulaması
# ---------------------------------------------------------------------------

def test_gercek_veri_stok_omru_ve_14_gunluk_acik(scenario, rules):
    beklenen_dos = {"CMP-101": 4.0, "CMP-102": 5.5, "CMP-103": 7.0, "CMP-104": 12.0, "CMP-105": 3.0}
    beklenen_acik = {"CMP-101": 90, "CMP-102": 85, "CMP-103": 140, "CMP-104": 16, "CMP-105": 77}
    beklenen_durum = {
        "CMP-101": "KRİTİK",
        "CMP-102": "UYARI",
        "CMP-103": "UYARI",
        "CMP-104": "NORMAL",
        "CMP-105": "KRİTİK",
    }
    for c in scenario["components"]:
        cid = c["id"]
        dos = c["current_stock"] / c["daily_consumption"]
        acik = c["target_coverage_days"] * c["daily_consumption"] - c["current_stock"]
        assert dos == pytest.approx(beklenen_dos[cid])
        assert acik == beklenen_acik[cid]
        assert component_status(dos, rules) == beklenen_durum[cid]


def test_component_status_boundaries(rules):
    assert component_status(5.0, rules) == "KRİTİK"
    assert component_status(5.01, rules) == "UYARI"
    assert component_status(7.99, rules) == "UYARI"
    assert component_status(8.0, rules) == "NORMAL"
    with pytest.raises(ValueError):
        component_status(-0.1, rules)


# ---------------------------------------------------------------------------
# 3. Satır yetki kuralları (S-00..S-05), TEST-1C ve Jüri Sorusu
# ---------------------------------------------------------------------------

def test_otonom_satir_ve_test_1c_ve_juri_sorusu(scenario, rules):
    # CMP-103 / SUP-04: 140 x 295 = 41.300 $, risk = 0.08 -> Otonom (S-00)
    raw_line = {"component": "CMP-103", "supplier": "SUP-04", "qty": 140, "unit_cost": 295}
    r0 = evaluate_order_line(raw_line, scenario, rules)
    assert r0["amount"] == 41300
    assert usd(r0["amount"]) == "41.300 $"
    assert r0["level"] == Level.AUTO
    assert r0["reasons"][0].startswith("S-00")

    # TEST-1C: auto_limit = 30.000 $ -> Yönetici Onayı (S-03)
    r_1c = evaluate_order_line(raw_line, scenario, {"auto_limit": 30000})
    assert r_1c["level"] == Level.MANAGER
    assert r_1c["reasons"][0].startswith("S-03")

    # Jüri sorusu (%20 düşüş: 50.000 -> 40.000 $) -> yine Yönetici Onayı (S-03)
    r_juri = evaluate_order_line(raw_line, scenario, {"auto_limit": 40000})
    assert r_juri["level"] == Level.MANAGER
    assert "40.000 $" in r_juri["reasons"][0]


def test_risk_tutar_ve_kritik_tukenme_kurallari(scenario, rules):
    # SUP-06 rota riski 0.31 > 0.25 -> Yönetici Onayı (S-04)
    sup06 = evaluate_order_line(
        {"component": "CMP-101", "supplier": "SUP-06", "qty": 20, "unit_cost": 1490},
        scenario,
        rules,
    )
    assert sup06["level"] == Level.MANAGER
    assert any(r.startswith("S-04") for r in sup06["reasons"])

    # SUP-01 (DISRUPTED) rota riski 0.78 > 0.55 -> Kriz Masası (S-02)
    sup01 = evaluate_order_line(
        {"component": "CMP-101", "supplier": "SUP-01", "qty": 10, "unit_cost": 1200},
        scenario,
        rules,
    )
    assert sup01["level"] == Level.CRISIS
    assert any(r.startswith("S-02") for r in sup01["reasons"])

    # Tutar > 250.000 $ -> Kriz Masası (S-01)
    big = evaluate_order_line(
        {"component": "CMP-105", "supplier": "SUP-02", "qty": 100, "unit_cost": 2600},
        scenario,
        rules,
    )
    assert big["level"] == Level.CRISIS
    assert any(r.startswith("S-01") for r in big["reasons"])

    # CRITICAL bileşende stockout_days > 0 -> S-05 ile otonom engellenir
    crit_so = evaluate_order_line(
        {"component": "CMP-105", "supplier": "SUP-04", "qty": 10, "unit_cost": 2250},
        scenario,
        rules,
        stockout_days=0.9,
    )
    assert crit_so["level"] == Level.MANAGER
    assert any(r.startswith("S-05") for r in crit_so["reasons"])


# ---------------------------------------------------------------------------
# 4. Plan kapısı (P-00..P-04), HSD plan sözlüğü uyumu ve onay kuyruğu
# ---------------------------------------------------------------------------

def test_plan_kapisi_ve_hsd_uyumu(scenario, rules):
    # HSD'nin build_all_plans çıktısıyla aynı sözlük şeması
    sample_plan = {
        "name": "Dengeli (önerilen)",
        "lines": [
            {"component": "CMP-103", "supplier": "SUP-04", "qty": 140, "unit_cost": 295},   # 41.300 $ -> AUTO
            {"component": "CMP-101", "supplier": "SUP-06", "qty": 30, "unit_cost": 1490},   # 44.700 $, risk 0.31 -> MANAGER
            {"component": "CMP-105", "supplier": "SUP-02", "qty": 40, "unit_cost": 2600},   # 104.000 $ -> MANAGER
        ],
        "components": [
            {"id": "CMP-101", "criticality": "CRITICAL", "stockout_days": 0.0, "unmet": 0},
            {"id": "CMP-102", "criticality": "CRITICAL", "stockout_days": 0.0, "unmet": 0},
            {"id": "CMP-103", "criticality": "HIGH", "stockout_days": 0.0, "unmet": 0},
            {"id": "CMP-104", "criticality": "MEDIUM", "stockout_days": 0.0, "unmet": 0},
            {"id": "CMP-105", "criticality": "CRITICAL", "stockout_days": 0.0, "unmet": 0},
        ],
        "spend": 208400,
        "coverage": {"CMP-101": 14, "CMP-102": 14, "CMP-103": 14, "CMP-104": 14, "CMP-105": 14},
    }
    gov = evaluate_plan_governance(sample_plan, scenario, rules)
    assert gov["plan_level"] == Level.AUTO
    assert gov["effective_level"] == Level.MANAGER
    assert len(gov["queue"][Level.AUTO]) == 1
    assert len(gov["queue"][Level.MANAGER]) == 2
    assert len(gov["queue"][Level.CRISIS]) == 0

    # 3A: Plan toplamı bütçe içinde (300k <= 350k) ama > manager_limit (250k) -> P-05 (Kriz Masası)
    p_mgr = {**sample_plan, "spend": 300000}
    gov_mgr = evaluate_plan_governance(p_mgr, scenario, rules)
    assert gov_mgr["plan_level"] == Level.CRISIS
    assert any(r.startswith("P-05") for r in gov_mgr["plan_reasons"])

    # Saf P-03: Tam %15 bütçe aşımı (230.000 / 200.000) ve <= manager_limit (250.000) -> Yönetici (P-03)
    p15 = {**sample_plan, "spend": 230000}
    assert budget_overrun_pct(230000, 200000) == pytest.approx(15.0)
    gov15 = evaluate_plan_governance(p15, scenario, {"total_budget": 200000})
    assert gov15["plan_level"] == Level.MANAGER
    assert gov15["plan_reasons"][0].startswith("P-03")

    # > %15 bütçe aşımı -> P-01 (Kriz Masası)
    p20 = {**sample_plan, "spend": 420000}
    gov20 = evaluate_plan_governance(p20, scenario, rules)
    assert gov20["plan_level"] == Level.CRISIS
    assert any(r.startswith("P-01") for r in gov20["plan_reasons"])

    # CRITICAL bileşen kapsaması kısılırsa -> P-04 (Yönetici)
    trimmed = {**sample_plan, "coverage": {**sample_plan["coverage"], "CMP-101": 11}}
    gov_trim = evaluate_plan_governance(trimmed, scenario, rules)
    assert gov_trim["plan_level"] == Level.MANAGER
    assert gov_trim["trimmed_critical_ids"] == ["CMP-101"]
    assert gov_trim["plan_reasons"][0].startswith("P-04")

    # CRITICAL bileşende tükenme/eksik -> P-02 (Kriz Masası)
    stockout_plan = {
        **sample_plan,
        "components": [
            {"id": "CMP-105", "criticality": "CRITICAL", "stockout_days": 1.2, "unmet": 0},
        ],
    }
    gov_so = evaluate_plan_governance(stockout_plan, scenario, rules)
    assert gov_so["plan_level"] == Level.CRISIS
    assert gov_so["critical_stockout_ids"] == ["CMP-105"]
    assert any(r.startswith("P-02") for r in gov_so["plan_reasons"])

    # Sıfır bütçe -> P-01 temiz Türkçe mesaj
    gov_zero = evaluate_plan_governance(sample_plan, scenario, {"total_budget": 0})
    assert gov_zero["plan_level"] == Level.CRISIS
    assert "bütçe 0 $" in gov_zero["plan_reasons"][0]


# ---------------------------------------------------------------------------
# 5. Denetim izi (audit.py)
# ---------------------------------------------------------------------------

def test_audit_override_revert_ve_metrikler(rules):
    now = [datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)]
    log = AuditLog(rules.override_requires_reason, rules.revert_window_min, clock=lambda: now[0])

    assert log.decision_minutes() is None
    assert log.accuracy_pct() is None

    log.detect("DIS-PORT-01")
    now[0] += timedelta(minutes=5)
    log.auto_execute("CMP-103/SUP-04", "41.300 $")

    # Seviye 1 ve Seviye 2 siparişlerin otonom yürütülmesi kesin olarak engellenir
    with pytest.raises(ValueError, match="otonom yürütülemez"):
        log.auto_execute("CMP-101/SUP-02", "Yönetici satırı", level=Level.MANAGER)
    with pytest.raises(ValueError, match="otonom yürütülemez"):
        log.auto_execute("CMP-105/SUP-05", "Kriz satırı", level=Level.CRISIS)

    # Gerekçesiz override reddedilir
    with pytest.raises(ValueError, match="gerekçe"):
        log.override("CMP-101/SUP-06", "Yönetici", Level.MANAGER, "SUP-03 seçildi", "  ")

    now[0] += timedelta(minutes=4)
    log.approve("CMP-105/SUP-02", "Yönetici", Level.MANAGER, "Onaylandı")
    now[0] += timedelta(minutes=3)
    log.override("CMP-101/SUP-06", "Yönetici", Level.MANAGER, "SUP-03 seçildi", "Rota riski azaltıldı")

    assert log.decision_minutes() == pytest.approx(12.0)
    assert log.accuracy_pct() == pytest.approx(2 / 3 * 100.0)
    assert [e.action for e in log.entries] == [DETECT, AUTO, APPROVE, OVERRIDE]

    # 30 dk içinde geri alma çalışır, ikinci kez geri alma engellenir
    now[0] += timedelta(minutes=10)
    rev = log.revert_auto("CMP-103/SUP-04", "Yönetici", "Fiyat revizyonu")
    assert rev.action == REVERT
    with pytest.raises(ValueError, match="zaten geri alındı"):
        log.revert_auto("CMP-103/SUP-04", "Yönetici", "İkinci deneme")

    # 30 dk penceresi geçince reddedilir
    log.auto_execute("CMP-104/SUP-04")
    now[0] += timedelta(minutes=31)
    with pytest.raises(ValueError, match="penceresi doldu"):
        log.revert_auto("CMP-104/SUP-04", "Yönetici", "Geç kaldı")

    assert "Zaman (UTC)" in log.to_csv()
    assert len(log.to_records()) == len(log.entries)


# ---------------------------------------------------------------------------
# 6. KPI hesaplama (kpi.py)
# ---------------------------------------------------------------------------

def test_kpi_gercek_veri(scenario, rules):
    assert baseline_unit_costs(scenario) == {
        "CMP-101": 1200.0,
        "CMP-102": 850.0,
        "CMP-103": 210.0,
        "CMP-104": 460.0,
        "CMP-105": 1700.0,
    }

    now = [datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)]
    log = AuditLog(clock=lambda: now[0])
    log.detect("DIS-PORT-01")
    now[0] += timedelta(minutes=6)
    log.auto_execute("CMP-103/SUP-04")

    plan = {
        "name": "Dengeli (önerilen)",
        "lines": [{"component": "CMP-103", "supplier": "SUP-04", "qty": 140, "unit_cost": 295}],
        "components": [
            {"id": "CMP-101", "criticality": "CRITICAL", "stockout_days": 0.0, "unmet": 0},
            {"id": "CMP-102", "criticality": "CRITICAL", "stockout_days": 0.0, "unmet": 0},
            {"id": "CMP-105", "criticality": "CRITICAL", "stockout_days": 0.0, "unmet": 0},
        ],
        "spend": 43700,
    }
    kpis = {k.name: k for k in compute_kpis(plan, scenario, log, rules)}

    assert kpis["Kritik Stok Tükenme Oranı"].value == pytest.approx(0.0)
    assert kpis["Kritik Stok Tükenme Oranı"].ok is True
    assert kpis["Kriz Karar Süresi"].value == pytest.approx(6.0)
    assert kpis["Kriz Karar Süresi"].ok is True
    assert kpis["Acil Maliyet Sapması"].value == pytest.approx((295 - 210) / 210 * 100.0)
    assert kpis["Acil Maliyet Sapması"].ok is False
    assert kpis["Otonom Karar İsabeti"].value == pytest.approx(100.0)
    assert kpis["Otonom Karar İsabeti"].ok is True
    assert kpis["Otonom Sipariş Payı"].value == pytest.approx(100.0)
    assert kpis["Otonom Sipariş Payı"].ok is None


def test_kpi_bos_plan(scenario, rules):
    log = AuditLog()
    kpis = {k.name: k for k in compute_kpis({"lines": [], "components": [], "spend": 0}, scenario, log, rules)}
    assert kpis["Acil Maliyet Sapması"].value is None
    assert kpis["Otonom Sipariş Payı"].value is None
    assert kpis["Kriz Karar Süresi"].value is None
    assert kpis["Otonom Karar İsabeti"].value is None


# ---------------------------------------------------------------------------
# 7. Uçtan uca HSD + YBS entegrasyon testi
# ---------------------------------------------------------------------------

def test_uctan_uca_hsd_ybs_entegrasyon_ve_test_1c():
    from engine.loader import clone, load_rules, load_state
    from engine.plans import build_all_plans

    state = load_state()
    rules = load_rules(state)
    plans = {p["name"]: p for p in build_all_plans(clone(state), dict(rules), False)}

    # Dengeli planda YBS satır tutarları HSD üst tablosu (plan["orders"]) ile kuruşu kuruşuna aynı olmalı
    bal = plans["Dengeli (önerilen)"]
    gov = evaluate_plan_governance(bal, state, rules)
    assert gov["lines"]
    # 14 günlük kısıtlanmamış hedefe göre CMP-101 ve CMP-102 stoksuz -> 2/3 kritik bileşen (%66.7)
    assert gov["critical_stockout_ids"] == ["CMP-101", "CMP-102"]
    assert gov["plan_level"] == Level.CRISIS
    assert any(r.startswith("P-05") for r in gov["plan_reasons"])
    assert any(r.startswith("P-02") for r in gov["plan_reasons"])

    hsd_spend = {(o["component"], o["supplier"]): o["spend"] for o in bal["orders"]}
    for item in gov["lines"]:
        expected = hsd_spend[(item["component"], item["supplier"])]
        assert item["amount"] == pytest.approx(expected)
        assert item["goods_amount"] + item["shipping_share"] == pytest.approx(expected)

    # Müdahalesiz 14 günlük toplam stok tükenme cezası: 660k + 450k + 323k + 126k + 19k = 1.578.000 $
    assert no_action_penalty_usd(state, include_transit=False) == pytest.approx(1_578_000.0)

    log = AuditLog()
    log.detect("DIS-PORT-01")
    for item in gov["queue"][Level.AUTO]:
        log.auto_execute(item["key"], level=item["level"])
    # Seviye 1 satırı otonom yürütmeye çalışınca reddedilir
    mgr_item = gov["queue"][Level.MANAGER][0]
    with pytest.raises(ValueError, match="otonom yürütülemez"):
        log.auto_execute(mgr_item["key"], level=mgr_item["level"])

    kpis = {k.name: k for k in compute_kpis(bal, state, log, rules, gov_result=gov)}
    assert kpis["Kritik Stok Tükenme Oranı"].value == pytest.approx(2 / 3 * 100.0)
    assert kpis["Kritik Stok Tükenme Oranı"].ok is False

    # En Ekonomik planda yalnızca CMP-102 14G stoksuz (%33.3) ve CMP-102/SUP-03 (42.900 $)
    # hem TEST-1C (30.000 $) hem jüri sorusunda (40.000 $) Otonom -> Yönetici geçişini canlı gösterir
    econ = plans["En Ekonomik"]
    gov_base = evaluate_plan_governance(econ, state, rules)
    assert gov_base["critical_stockout_ids"] == ["CMP-102"]
    gov_1c = evaluate_plan_governance(econ, state, {**rules, "auto_limit": 30000})
    gov_juri = evaluate_plan_governance(econ, state, {**rules, "auto_limit": 40000})
    lvl_base = {x["key"]: x["level"] for x in gov_base["lines"]}
    lvl_1c = {x["key"]: x["level"] for x in gov_1c["lines"]}
    lvl_juri = {x["key"]: x["level"] for x in gov_juri["lines"]}
    assert lvl_base["CMP-102/SUP-03"] == Level.AUTO
    assert lvl_1c["CMP-102/SUP-03"] == Level.MANAGER
    assert lvl_juri["CMP-102/SUP-03"] == Level.MANAGER
