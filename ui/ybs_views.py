"""ui/ybs_views.py - app.py içine 2 satırla eklenebilen YBS KPI, onay kuyruğu ve denetim paneli.

Kullanım (app.py içinde seçilen plan `p`, `state` ve `rules` hazır olduktan sonra):
    from ui.ybs_views import render_ybs_dashboard
    render_ybs_dashboard(p, state, rules)
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from engine.audit import AuditLog
from engine.governance import Level, evaluate_plan_governance, usd
from engine.kpi import compute_kpis
from engine.ybs_rules import resolve_ybs_rules

_ICON = {Level.AUTO: "🟢", Level.MANAGER: "🟡", Level.CRISIS: "🔴"}


def _get_audit_log(state: dict[str, Any], rules: dict[str, Any]) -> AuditLog:
    r = resolve_ybs_rules(rules, state)
    if "ybs_audit_log" not in st.session_state:
        log = AuditLog(
            requires_reason=r.override_requires_reason,
            revert_window_min=r.revert_window_min,
        )
        event_id = state.get("disruption_event", {}).get("event_id", "DIS-PORT-01")
        log.detect(f"Kesinti tespiti: {event_id}")
        st.session_state["ybs_audit_log"] = log
    else:
        log = st.session_state["ybs_audit_log"]
        log.requires_reason = r.override_requires_reason
    return log


def render_ybs_dashboard(
    plan: dict[str, Any],
    state: dict[str, Any],
    rules: dict[str, Any],
) -> None:
    """YBS iki katmanlı yetki kuyruğu, KPI kartları ve denetim izi panelini çizer."""
    r = resolve_ybs_rules(rules, state)
    gov = evaluate_plan_governance(plan, state, r)
    log = _get_audit_log(state, rules)
    kpis = compute_kpis(plan, state, log, r, gov_result=gov)

    st.divider()
    st.subheader("YBS Yönetişim, Satır Bazlı Onay Kuyruğu ve KPI Paneli")

    # 1. İki Katmanlı Yetki Özeti
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Plan Kapısı", f"{_ICON[gov['plan_level']]} Seviye {int(gov['plan_level'])}")
    c2.metric("🟢 Otonom Satır", len(gov["queue"][Level.AUTO]))
    c3.metric("🟡 Yönetici Onayı Satır", len(gov["queue"][Level.MANAGER]))
    c4.metric("🔴 Kriz Masası Satır", len(gov["queue"][Level.CRISIS]))

    with st.expander("Plan Kapısı Kural Gerekçeleri (P-00..P-04)", expanded=True):
        for reason in gov["plan_reasons"]:
            st.write("• " + reason)

    # 2. Satır Bazlı Yetki Tablosu (TEST-1C'de canlı geçişi gösterir)
    st.markdown("**Sipariş Satırı Yetki ve Onay Kuyruğu (`S-00..S-05`)**")
    if gov["lines"]:
        line_rows = [
            {
                "Sipariş": item["key"],
                "Kritiklik": item["criticality"],
                "Adet": item["qty"],
                "Tutar": usd(item["amount"]),
                "Rota Riski": f"{item['route_risk']:.2f}",
                "Yetki Seviyesi": f"{_ICON[item['level']]} {item['label']}",
                "Onay Mercii": item["owner"],
                "SLA (dk)": item["sla_min"],
                "Tetiklenen Kural": " | ".join(item["reasons"]),
            }
            for item in gov["lines"]
        ]
        st.dataframe(pd.DataFrame(line_rows), width="stretch")
    else:
        st.info("Değerlendirilecek sipariş satırı bulunmuyor.")

    # 3. 5 Ölçülebilir KPI Kartı
    st.markdown("**Operasyonel ve Yönetsel KPI Kartı**")
    k_cols = st.columns(len(kpis))
    for col, k in zip(k_cols, kpis):
        val_txt = "—" if k.value is None else (
            f"%{k.value:.1f}" if k.unit == "%" else f"{k.value:.1f} {k.unit}"
        )
        status = "ℹ️" if k.ok is None else ("✅" if k.ok else "⚠️")
        with col:
            st.metric(f"{status} {k.name}", val_txt, f"Hedef: {k.target}", delta_color="off")
            st.caption(f"Kaynak: {k.source}")

    # 4. Onay / Gerekçeli Override / 30 dk Otonom Geri Alma + Denetim İzi
    st.markdown("**İnsan-Döngüde Onay, Gerekçeli Override ve Denetim İzi**")
    line_keys = [item["key"] for item in gov["lines"]] or ["PLAN"]
    with st.form("ybs_action_form", clear_on_submit=True):
        f1, f2, f3 = st.columns(3)
        action = f1.selectbox(
            "Aksiyon",
            ["Otonom Yürüt (Seviye 0)", "Yönetici / Kriz Onayı", "Manuel Override", "Otonom Siparişi Geri Al (30 dk)"],
        )
        target = f2.selectbox("Hedef Sipariş", line_keys)
        actor = f3.text_input("Karar Veren Rol", value="Tedarik Yöneticisi")
        detail = st.text_input("İşlem Detayı", value=f"{plan.get('name', 'Plan')} üzerinden işlem")
        reason = st.text_input(
            "Gerekçe (Override ve Geri Alma için zorunlu)",
            placeholder="Örn. Hava sahası kısıtı nedeniyle SUP-03 tercih edildi",
        )
        submitted = st.form_submit_button("Kararı Denetim İzine Kaydet")

    if submitted:
        line_lvl = next((x["level"] for x in gov["lines"] if x["key"] == target), gov["plan_level"])
        try:
            if action.startswith("Otonom Yürüt"):
                log.auto_execute(target, detail)
            elif action.startswith("Yönetici"):
                log.approve(target, actor, line_lvl, detail)
            elif action.startswith("Manuel Override"):
                log.override(target, actor, line_lvl, detail, reason)
            else:
                log.revert_auto(target, actor, reason)
            st.success(f"Kayıt eklendi: {action} ({target})")
            st.rerun()
        except ValueError as err:
            st.error(str(err))

    st.dataframe(pd.DataFrame(log.to_records()), width="stretch")
    st.download_button(
        "Denetim İzini CSV İndir",
        data=log.to_csv(),
        file_name="autodefense_denetim_izi.csv",
        mime="text/csv",
    )
