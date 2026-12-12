"""ui/ybs_views.py - app.py içine tek çağrıyla bağlanan YBS KPI, onay kuyruğu, grafik ve denetim paneli.

Kullanım (app.py içinde seçilen plan `p`, `state` ve `rules` hazır olduktan sonra):
    from ui.ybs_views import render_ybs_dashboard
    render_ybs_dashboard(p, state, rules)
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from engine.audit import AuditLog
from engine.governance import Level, component_status, evaluate_plan_governance, usd
from engine.kpi import baseline_unit_costs, compute_kpis, no_action_penalty_usd
from engine.ybs_rules import YbsRules, resolve_ybs_rules

_ICON = {Level.AUTO: "🟢", Level.MANAGER: "🟡", Level.CRISIS: "🔴"}
_STATUS_COLOR = {"KRİTİK": "#d62728", "UYARI": "#ff7f0e", "NORMAL": "#2ca02c"}


def _get_audit_log(state: dict[str, Any], r: YbsRules) -> AuditLog:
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


def _stock_life_chart(state: dict[str, Any], r: YbsRules) -> go.Figure:
    comps = state.get("components", [])
    labels = [f"{c['id']} ({c['criticality_level']})" for c in comps]
    values = [round(c["current_stock"] / max(c["daily_consumption"], 1e-9), 2) for c in comps]
    colors = [_STATUS_COLOR[component_status(v, r)] for v in values]

    fig = go.Figure(
        go.Bar(
            x=values,
            y=labels,
            orientation="h",
            marker_color=colors,
            text=[f"{v:.1f} gün" for v in values],
            textposition="outside",
        )
    )
    fig.add_vline(
        x=r.critical_dos,
        line_dash="dash",
        line_color="#d62728",
        annotation_text=f"Kritik <= {r.critical_dos:g} gün",
        annotation_position="top right",
    )
    fig.add_vline(
        x=r.warning_dos,
        line_dash="dot",
        line_color="#ff7f0e",
        annotation_text=f"Uyarı < {r.warning_dos:g} gün",
        annotation_position="bottom right",
    )
    fig.update_layout(
        title="Bileşen Stok Ömrü ve R-06 Alarm Eşikleri (Gün)",
        xaxis_title="Stok Ömrü (Gün)",
        yaxis={"autorange": "reversed"},
        height=300,
        margin={"l": 20, "r": 40, "t": 45, "b": 35},
    )
    return fig


def render_ybs_dashboard(
    plan: dict[str, Any],
    state: dict[str, Any],
    rules: dict[str, Any],
    include_transit: bool = False,
) -> None:
    """YBS stok ömrü grafiği, iki katmanlı yetki kuyruğu, 5 KPI ve denetim izi panelini çizer."""
    st.divider()
    st.subheader("YBS Yönetişim, KPI Kartı ve Denetim İzi (Audit Log)")

    try:
        r = resolve_ybs_rules(rules, state)
    except ValueError as err:
        st.error(f"YBS yetki eşiklerinde tutarsızlık var — lütfen kenar çubuğundan düzeltin: {err}")
        return

    gov = evaluate_plan_governance(plan, state, r)
    log = _get_audit_log(state, r)
    kpis = compute_kpis(plan, state, log, r, gov_result=gov)

    # 1. R-06 Stok Ömrü Grafiği
    st.plotly_chart(_stock_life_chart(state, r), width="stretch")

    # 2. 5 Ölçülebilir KPI Kartı
    st.markdown("**Operasyonel ve Yönetsel KPI Kartı (Sistem Çıktısına Bağlı)**")
    k_cols = st.columns(len(kpis))
    for col, k in zip(k_cols, kpis):
        val_txt = "—" if k.value is None else (
            f"%{k.value:.1f}" if k.unit == "%" else f"{k.value:.1f} {k.unit}"
        )
        status = "ℹ️" if k.ok is None else ("✅" if k.ok else "⚠️")
        with col:
            st.metric(f"{status} {k.name}", val_txt, f"Hedef: {k.target}", delta_color="off")
            st.caption(f"Kaynak: {k.source}")

    # Acil Maliyet Sapması takas açıklaması (jüri şeffaflık notu)
    base_costs = baseline_unit_costs(state)
    goods_total = sum(item.get("goods_amount", item["amount"]) for item in gov["lines"])
    base_total = sum(
        item["qty"] * base_costs.get(item["component"], item["unit_cost"])
        for item in gov["lines"]
    )
    premium = max(0.0, goods_total - base_total)
    raw_penalty = no_action_penalty_usd(state, include_transit=include_transit)
    plan_penalty = float(plan.get("penalty_total", 0.0))
    prevented = max(0.0, raw_penalty - plan_penalty)
    st.info(
        f"**Acil Maliyet Sapması Açıklaması:** Baz maliyet, kesintiye uğrayan birincil deniz yolu "
        f"tedarikçilerinin (SUP-01 / SUP-05) normal birim fiyatıdır ({usd(base_total)}). "
        f"Hava/kara alternatiflerine geçiş +{usd(premium)} acil tedarik primi oluşturur; "
        f"bunun karşılığında müdahalesiz senaryodaki **{usd(raw_penalty)}** stok tükenme cezası "
        f"**{usd(plan_penalty)}** seviyesine indirilir (**{usd(prevented)}** ceza önlendi)."
    )

    # 3. İki Katmanlı Yetki Özeti (Plan Kapısı + Satır Kuyruğu)
    st.markdown("**İki Katmanlı Yetki Özeti (`P-00..P-04` ve `S-00..S-05`)**")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(
        "Plan Kapısı",
        f"{_ICON[gov['plan_level']]} Seviye {int(gov['plan_level'])}",
        f"SLA <= {gov['plan_sla_min']} dk",
        delta_color="off",
    )
    c2.metric("🟢 Otonom Satır", len(gov["queue"][Level.AUTO]))
    c3.metric("🟡 Yönetici Satır", len(gov["queue"][Level.MANAGER]))
    c4.metric("🔴 Kriz Masası Satır", len(gov["queue"][Level.CRISIS]))

    with st.expander("Plan Kapısı Kural Gerekçeleri (P-00..P-04)", expanded=True):
        for reason in gov["plan_reasons"]:
            st.write("• " + reason)

    if gov["lines"]:
        line_rows = [
            {
                "Sipariş": item["key"],
                "Kritiklik": item["criticality"],
                "Adet": item["qty"],
                "Mal Bedeli": usd(item["goods_amount"]),
                "Nakliye Payı": usd(item["shipping_share"]),
                "Toplam Tutar": usd(item["amount"]),
                "Rota Riski": f"{item['route_risk']:.2f}",
                "Yetki Seviyesi": f"{_ICON[item['level']]} {item['label']}",
                "Onay Mercii": item["owner"],
                "SLA (dk)": item["sla_min"],
                "Tetiklenen Kural": " | ".join(item["reasons"]),
            }
            for item in gov["lines"]
        ]
        st.dataframe(pd.DataFrame(line_rows), width="stretch")
        st.caption(
            "Not: Satır yetki tutarı, üstteki tablo ile birebir aynı olacak şekilde "
            "`Mal Bedeli + Orantılı Sabit Nakliye Payı = Toplam Tutar` olarak hesaplanır."
        )

    # 4. İnsan-Döngüde Onay, Gerekçeli Override ve 30 dk Otonom Geri Alma
    st.markdown("**İnsan-Döngüde Onay, Gerekçeli Override ve Denetim İzi**")

    auto_lines = gov["queue"][Level.AUTO]
    if auto_lines and st.button(
        f"Tüm Seviye 0 Otonom Satırları Yürüt ve Logla ({len(auto_lines)} satır)",
        key="ybs_batch_auto",
    ):
        for item in auto_lines:
            log.auto_execute(item["key"], f"{plan.get('name', 'Plan')} — {usd(item['amount'])}")
        st.success(f"{len(auto_lines)} otonom sipariş denetim izine işlendi.")
        st.rerun()

    line_keys = [item["key"] for item in gov["lines"]] or ["PLAN"]
    with st.form("ybs_action_form", clear_on_submit=True):
        f1, f2, f3 = st.columns(3)
        action = f1.selectbox(
            "Aksiyon",
            [
                "Otonom Yürüt (Seviye 0)",
                "Yönetici / Kriz Onayı",
                "Manuel Override",
                "Otonom Siparişi Geri Al (30 dk)",
            ],
        )
        target = f2.selectbox("Hedef Sipariş", line_keys)
        actor = f3.text_input("Karar Veren Rol", value="Tedarik Yöneticisi")
        detail = st.text_input("İşlem Detayı", value=f"{plan.get('name', 'Plan')} üzerinden işlem")
        reason = st.text_input(
            "Gerekçe (Override ve Geri Alma için zorunlu)",
            placeholder="Örn. Hava sahası kısıtı nedeniyle alternatif rota tercih edildi",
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
