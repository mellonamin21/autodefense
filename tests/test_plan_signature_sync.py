"""tests/test_plan_signature_sync.py - Plan/workflow imza senkronu ve teslim süresi değişikliği testleri."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from engine.loader import clone, load_rules, load_state
from engine.plans import build_all_plans
from engine.workflow import DecisionStatus
from engine.ybs_rules import resolve_ybs_rules
from ui.decision_views import compute_plan_signature

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")


def _find_alloc_df(at: AppTest):
    for df_el in at.dataframe:
        df = df_el.value
        if "Bileşen" in df.columns and "Tedarikçi" in df.columns and "Varış (gün)" in df.columns:
            return df
    raise AssertionError("Tedarik tahsis tablosu (df_alloc) bulunamadı.")


def _find_comp_df(at: AppTest):
    for df_el in at.dataframe:
        df = df_el.value
        if "Bileşen" in df.columns and "14G ceza ($)" in df.columns and "14G tükenme (gün)" in df.columns:
            return df
    raise AssertionError("Bileşen sonuç tablosu (comp_df) bulunamadı.")


def _plan_card_metrics(at: AppTest, plan_idx: int) -> dict[str, str]:
    """Plan karşılaştırması bölümündeki plan_idx (0: En Hızlı, 1: En Ekonomik, 2: Dengeli) kart metriklerini döndürür."""
    card_labels = [
        "14G tahmini toplam kayıp ($)",
        "Bütçe içi harcama ($)",
        "14G tükenme cezası ($)",
        "En geç varış (gün)",
        "Ağırlıklı rota riski",
        "14G karşılanamayan (adet)",
    ]
    first_card_start = next(
        i for i, m in enumerate(at.metric) if m.label == "14G tahmini toplam kayıp ($)"
    )
    start = first_card_start + plan_idx * len(card_labels)
    slice_metrics = at.metric[start : start + len(card_labels)]
    out = {m.label: m.value for m in slice_metrics}
    assert list(out.keys()) == card_labels, f"Beklenen kart metrik sırası değişti: {list(out.keys())}"
    return out


@pytest.mark.parametrize(
    ("sid", "delta"),
    [
        ("SUP-02", 1),
        ("SUP-02", 2),
        ("SUP-03", 1),
        ("SUP-03", 2),
        ("SUP-04", 1),
        ("SUP-04", 2),
        ("SUP-06", 1),
        ("SUP-06", 2),
    ],
)
def test_lead_time_changes_keep_card_and_detail_in_sync(sid: str, delta: int):
    base = load_state()
    base_lead = next(int(s["lead_time_days"]) for s in base["suppliers"] if s["id"] == sid)
    new_lead = base_lead + delta

    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception
    assert at.selectbox(key="selected_plan_name").value == "En Ekonomik"

    at.sidebar.selectbox(key="selected_edit_sup").set_value(sid).run()
    assert not at.exception
    at.sidebar.slider(key=f"edit_sup_lead_{sid}").set_value(new_lead).run()
    assert not at.exception

    # Motorun beklenen En Ekonomik planı
    mod_state = clone(base)
    for s in mod_state["suppliers"]:
        if s["id"] == sid:
            s["lead_time_days"] = new_lead
    plans = build_all_plans(mod_state, load_rules(mod_state), False)
    econ_idx = next(i for i, pl in enumerate(plans) if pl["name"] == "En Ekonomik")
    expected = plans[econ_idx]

    # Kart metrikleri
    card = _plan_card_metrics(at, econ_idx)
    card_arrival = int(card["En geç varış (gün)"])
    card_penalty = float(card["14G tükenme cezası ($)"].replace(".", "").replace(",", ""))
    card_total_loss = float(card["14G tahmini toplam kayıp ($)"].replace(".", "").replace(",", ""))

    assert card_arrival == int(expected["max_arrival"])
    assert card_penalty == pytest.approx(float(expected["penalty_total"]))
    assert card_total_loss == pytest.approx(float(expected["total_loss"]))

    # Detay tabloları ve aktif oturum planı kartla birebir aynı olmalı
    active_plan = at.session_state["ds_session"].active_plan
    df_alloc = _find_alloc_df(at)
    comp_df = _find_comp_df(at)

    detail_max_arrival = int(df_alloc["Varış (gün)"].max())
    detail_penalty_sum = float(comp_df["14G ceza ($)"].sum())

    assert int(active_plan["max_arrival"]) == card_arrival
    assert detail_max_arrival == card_arrival
    assert float(active_plan["penalty_total"]) == pytest.approx(card_penalty)
    assert detail_penalty_sum == pytest.approx(card_penalty)
    assert float(active_plan["total_loss"]) == pytest.approx(card_total_loss)

    expected_lines = [
        (ln["component"], ln["supplier"], int(ln["qty"]), int(ln["arrival"]))
        for ln in expected["lines"]
    ]
    detail_lines = [
        (str(row["Bileşen"]), str(row["Tedarikçi"]), int(row["Adet"]), int(row["Varış (gün)"]))
        for _, row in df_alloc.iterrows()
    ]
    assert detail_lines == expected_lines

    # Raporlanan somut örnekleri ayrıca doğrula
    if sid == "SUP-03" and delta == 2:
        assert card_arrival == 6 and detail_max_arrival == 6
        assert card_penalty == pytest.approx(536_000.0) and detail_penalty_sum == pytest.approx(536_000.0)
    elif sid == "SUP-06" and delta == 1:
        assert card_arrival == 6 and detail_max_arrival == 6
    elif sid == "SUP-06" and delta == 2:
        assert card_arrival == 7 and detail_max_arrival == 7

    # Override yokken wf_sig ile base_plan_sig aynı olmalı
    assert at.session_state["ds_wf_sig"] == at.session_state["ds_base_plan_sig"]


def test_page_refresh_without_changes_preserves_approvals_and_overrides():
    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception

    # Dengeli planı seç, kısmi onay ve ardından kapalı döngü override uygula
    at.selectbox(key="selected_plan_name").set_value("Dengeli (önerilen)").run()
    assert not at.exception

    # 1) Kısmi onay: CMP-101/SUP-03 satırını onayla
    at.selectbox(key="ds_rp_act_CMP-101/SUP-03").set_value("ONAYLA").run()
    at.button(key="ds_rp_prev_btn").click().run()
    assert not at.exception
    at.selectbox(key="ds_rp_actor").set_value("Kriz Masası").run()
    at.button(key="ds_rp_commit_btn").click().run()
    assert not at.exception
    assert "CMP-101/SUP-03" in at.session_state["ds_approved_keys"]

    # 2) Kapalı döngü override: CMP-105/SUP-04 -> SUP-06
    at.selectbox(key="ds_ov_line").set_value("CMP-105/SUP-04").run()
    at.selectbox(key="ds_ov_sup_CMP-105/SUP-04").set_value("SUP-06").run()
    at.text_input(key="ds_ov_reason").set_value("Alternatif rota testi").run()
    at.button(key="ds_ov_preview_btn").click().run()
    assert not at.exception
    at.button(key="ds_ov_commit_btn").click().run()
    assert not at.exception

    approved_before = set(at.session_state["ds_approved_keys"])
    history_len_before = len(at.session_state["ds_session"].history)
    active_plan_before = clone(at.session_state["ds_session"].active_plan)
    wf_before = at.session_state["ds_workflow"]
    audit_len_before = len(at.session_state["ybs_audit_log"].entries)

    assert approved_before == {"CMP-101/SUP-03"}
    assert history_len_before == 2
    assert audit_len_before > 1

    # Hiçbir parametre değişmeden sayfayı yenile
    at.run()
    assert not at.exception

    assert at.session_state["ds_approved_keys"] == approved_before
    assert len(at.session_state["ds_session"].history) == history_len_before
    assert at.session_state["ds_session"].active_plan == active_plan_before
    assert at.session_state["ds_workflow"] is wf_before
    assert len(at.session_state["ybs_audit_log"].entries) == audit_len_before
    assert not any("sıfırland" in w.value.lower() for w in at.warning)


def test_lead_time_change_resets_approvals_shows_notice_and_keeps_audit_log():
    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception
    assert at.selectbox(key="selected_plan_name").value == "En Ekonomik"

    # Orijinal En Ekonomik planında CMP-101/SUP-03 satırını kısmi onay ile onayla
    at.selectbox(key="ds_rp_act_CMP-101/SUP-03").set_value("ONAYLA").run()
    at.button(key="ds_rp_prev_btn").click().run()
    assert not at.exception
    at.selectbox(key="ds_rp_actor").set_value("Kriz Masası").run()
    at.button(key="ds_rp_commit_btn").click().run()
    assert not at.exception

    assert "CMP-101/SUP-03" in at.session_state["ds_approved_keys"]
    assert len(at.session_state["ds_session"].history) == 1
    assert at.session_state["ds_workflow"].items["CMP-101/SUP-03"].status == DecisionStatus.ONAYLANDI
    audit_entries_before = list(at.session_state["ybs_audit_log"].entries)
    assert len(audit_entries_before) >= 2

    # SUP-03 teslim süresini +2 gün artır (4 -> 6): satır adet/fiyat aynı, varış/ceza değişir
    at.sidebar.selectbox(key="selected_edit_sup").set_value("SUP-03").run()
    at.sidebar.slider(key="edit_sup_lead_SUP-03").set_value(6).run()
    assert not at.exception

    # Eski oturum onayları ve geçmişi sıfırlanmış, yeni plan detaylara yansımış olmalı
    assert at.session_state["ds_approved_keys"] == set()
    assert at.session_state["ds_session"].history == []
    assert int(at.session_state["ds_session"].active_plan["max_arrival"]) == 6
    assert float(at.session_state["ds_session"].active_plan["penalty_total"]) == pytest.approx(536_000.0)
    assert at.session_state["ds_workflow"].items["CMP-101/SUP-03"].status != DecisionStatus.ONAYLANDI

    # Ekranda eski onayların sıfırlandığı açıkça belirtilmeli
    notices = [w.value for w in at.warning] + [i.value for i in at.info]
    assert any(
        "onay" in msg.lower() and "sıfırland" in msg.lower()
        for msg in notices
    ), f"Eski onayların sıfırlandığı ekranda belirtilmedi. Mevcut mesajlar: {notices}"

    # Denetim izi kesinlikle silinmemeli
    assert list(at.session_state["ybs_audit_log"].entries) == audit_entries_before


def test_compute_plan_signature_deterministic_and_full_plan_sensitive():
    state = load_state()
    rules = load_rules(state)
    r_obj = resolve_ybs_rules(rules, state)
    econ = next(p for p in build_all_plans(clone(state), dict(rules), False) if p["name"] == "En Ekonomik")

    # Sözlük anahtar sırası tersine çevrilse bile aynı imza üretilmeli
    reversed_econ = {k: econ[k] for k in reversed(list(econ.keys()))}
    sig1 = compute_plan_signature(econ, state.get("scenario_id"), r_obj, False)
    sig2 = compute_plan_signature(reversed_econ, state.get("scenario_id"), r_obj, False)
    assert sig1 == sig2

    # Toplam değerler ve (bileşen, tedarikçi, adet, birim fiyat) aynı kalsa bile satır varışı değişince imza değişmeli
    mutated_arrival = clone(econ)
    mutated_arrival["lines"][0]["arrival"] = int(mutated_arrival["lines"][0]["arrival"]) + 1
    sig_arrival = compute_plan_signature(mutated_arrival, state.get("scenario_id"), r_obj, False)
    assert sig_arrival != sig1

    # Bileşen alt alanı değişince de imza değişmeli
    mutated_comp = clone(econ)
    mutated_comp["components"][0]["coverage_stockout_days"] = (
        float(mutated_comp["components"][0]["coverage_stockout_days"]) + 0.5
    )
    sig_comp = compute_plan_signature(mutated_comp, state.get("scenario_id"), r_obj, False)
    assert sig_comp != sig1


def test_plan_change_resets_ybs_queue_and_kpis_allows_reapproval_and_preserves_audit_history():
    """Plan değişince YBS kuyruğu ve KPI sıfırlanır, aynı satır yeni planda tekrar onaylanabilir, tam geçmiş korunur."""
    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    assert not at.exception

    # Dengeli planında otonom satırları (CMP-101/SUP-03, CMP-102/SUP-04) onayla
    at.selectbox(key="selected_plan_name").set_value("Dengeli (önerilen)").run()
    assert not at.exception
    assert any(b.key == "ybs_batch_auto" for b in at.button)
    at.button(key="ybs_batch_auto").click().run()
    assert not at.exception

    acc_after_approve = next(
        m.value for m in at.metric if "Otonom Öneri Kabul Oranı" in m.label
    )
    assert acc_after_approve == "%100.0"
    history_len_after_dengeli = len(at.session_state["ybs_audit_log"].entries)
    assert history_len_after_dengeli == 3  # 1 TESPIT + 2 OTONOM

    # En Ekonomik planına geç: CMP-102/SUP-04 yeni planda tekrar "Bekliyor" olmalı ve KPI sıfırlanmalı
    at.selectbox(key="selected_plan_name").set_value("En Ekonomik").run()
    assert not at.exception

    acc_after_switch = next(
        m.value for m in at.metric if "Otonom Öneri Kabul Oranı" in m.label
    )
    assert acc_after_switch == "—", f"Plan değişince KPI sıfırlanmalıydı: {acc_after_switch}"

    queue_df = next(
        df_el.value
        for df_el in at.dataframe
        if "Sipariş" in df_el.value.columns and "Durum" in df_el.value.columns
    )
    row_c102 = queue_df[queue_df["Sipariş"] == "CMP-102/SUP-04"]
    assert not row_c102.empty
    assert row_c102["Durum"].iloc[0] == "⏳ Bekliyor"
    assert any(b.key == "ybs_batch_auto" for b in at.button)

    # Aynı satır (CMP-102/SUP-04) yeni planda kilitlenmeden yeniden onaylanabilmeli
    at.button(key="ybs_batch_auto").click().run()
    assert not at.exception
    assert not any("zaten mevcut" in e.value or "tekrar" in e.value for e in at.error)
    assert any("denetim izine işlendi" in s.value for s in at.success)

    # Tam denetim izi tablosu eski + yeni tüm geçmişi korumalı
    full_log = at.session_state["ybs_audit_log"]
    assert len(full_log.entries) > history_len_after_dengeli
    c102_auto_entries = [
        e for e in full_log.entries if e.target == "CMP-102/SUP-04" and e.action == "OTONOM"
    ]
    assert len(c102_auto_entries) == 2


def test_audit_log_epoch_isolation_and_zero_budget_governance_texts():
    """AuditLog epok izolasyonu ve bütçe 0 durumunda P-01/P-03 metinleri doğrulanır."""
    from engine.audit import AuditLog
    from engine.governance import Level, evaluate_plan_governance

    log = AuditLog()
    log.detect("Kriz")
    log.auto_execute("CMP-102/SUP-04", "Plan 1", level=Level.AUTO)
    with pytest.raises(ValueError, match="zaten mevcut"):
        log.auto_execute("CMP-102/SUP-04", "Aynı epok tekrar", level=Level.AUTO)

    # Yeni epok başladığında aynı satır yeniden yürütülebilir veya onaylanabilir, geçmiş korunur
    new_epoch = len(log.entries)
    log.epoch_idx = new_epoch
    log.approve("CMP-102/SUP-04", "Tedarik Yöneticisi", Level.MANAGER, "Plan 2 onayı")
    assert len(log.entries) == 3

    # Bütçe 0 iken governance.py P-01/P-03 metinlerinde '%inf' yerine 'bütçe 0 $ (tavan aşımı)' yazmalı
    state = load_state()
    rules = {**load_rules(state), "total_budget": 0.0}
    plan = next(p for p in build_all_plans(clone(state), dict(rules), False) if p["name"] == "En Ekonomik")
    gov = evaluate_plan_governance(plan, state, rules)
    p01_reasons = [txt for txt in gov["plan_reasons"] if txt.startswith("P-01:")]
    assert p01_reasons
    assert "bütçe 0 $ (tavan aşımı)" in p01_reasons[0]
    assert "%inf" not in p01_reasons[0].lower()
