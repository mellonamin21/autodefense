"""ui/ybs_views.py - app.py içine tek çağrıyla bağlanan YBS KPI, onay kuyruğu, jüri özeti ve denetim paneli.

Kullanım (app.py içinde seçilen plan `p`, `state` ve `rules` hazır olduktan sonra):
    from ui.ybs_views import render_ybs_dashboard
    render_ybs_dashboard(p, state, rules, include_transit=include_transit,
                         baseline_plan=b, base_state=base, base_rules=base_rules)
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from engine.audit import AuditLog
from engine.governance import LEVEL_LABELS, Level, component_status, evaluate_plan_governance, usd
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


def _detect_param_changes(
    state: dict[str, Any],
    rules: dict[str, Any],
    base_state: dict[str, Any],
    base_rules: dict[str, Any],
) -> list[str]:
    changes: list[str] = []
    rule_labels = {
        "auto_limit": "Otonom limit",
        "manager_limit": "Yönetici limiti",
        "max_risk_auto": "Otonom risk eşiği",
        "max_risk_manager": "Yönetici risk eşiği",
        "max_overrun_pct": "Maks. bütçe aşımı %",
        "total_budget": "Toplam acil bütçe",
    }
    for key, label in rule_labels.items():
        old, new = base_rules.get(key), rules.get(key)
        if old != new:
            if key in ("auto_limit", "manager_limit", "total_budget"):
                changes.append(f"{label}: {usd(float(old))} → {usd(float(new))}")
            else:
                changes.append(f"{label}: {old} → {new}")

    base_delay = base_state.get("disruption_event", {}).get("expected_delay_days")
    cur_delay = state.get("disruption_event", {}).get("expected_delay_days")
    if base_delay != cur_delay:
        changes.append(f"Liman gecikmesi: {base_delay} → {cur_delay} gün")

    for bc, cc in zip(base_state.get("components", []), state.get("components", [])):
        if bc["daily_consumption"] != cc["daily_consumption"]:
            changes.append(f"{cc['id']} günlük tüketim: {bc['daily_consumption']} → {cc['daily_consumption']}")
        if bc["current_stock"] != cc["current_stock"]:
            changes.append(f"{cc['id']} mevcut stok: {bc['current_stock']} → {cc['current_stock']}")

    for bs, cs in zip(base_state.get("suppliers", []), state.get("suppliers", [])):
        if bs["lead_time_days"] != cs["lead_time_days"]:
            changes.append(f"{cs['id']} teslim süresi: {bs['lead_time_days']} → {cs['lead_time_days']} gün")
        for cid, bcap in bs.get("capabilities", {}).items():
            ccap = cs.get("capabilities", {}).get(cid, {})
            if bcap.get("max_capacity") != ccap.get("max_capacity"):
                changes.append(f"{cs['id']}/{cid} kapasite: {bcap.get('max_capacity')} → {ccap.get('max_capacity')}")
            if bcap.get("unit_cost") != ccap.get("unit_cost"):
                changes.append(f"{cs['id']}/{cid} birim maliyet: {bcap.get('unit_cost')} → {ccap.get('unit_cost')} $")
    return changes


def _render_live_jury_summary(
    plan: dict[str, Any],
    gov: dict[str, Any],
    state: dict[str, Any],
    rules: dict[str, Any],
    baseline_plan: dict[str, Any] | None,
    base_state: dict[str, Any] | None,
    base_rules: dict[str, Any] | None,
) -> None:
    """Canlı jüri Q&A sırasında anlık parametre değişikliğinin karar özetini üretir."""
    with st.expander("Canlı Jüri Soru / Karar Özeti (Anlık Yanıt Paneli)", expanded=True):
        if baseline_plan is None or base_state is None or base_rules is None:
            st.write("Başlangıç senaryosu aktif. Kenar çubuğundan herhangi bir kısıtı değiştirerek canlı yanıt alın.")
            return

        changes = _detect_param_changes(state, rules, base_state, base_rules)
        if changes:
            st.markdown("**Aktif Canlı Değişiklikler:** " + " · ".join(changes))
        else:
            st.markdown("**Aktif Durum:** Başlangıç krizi (kenar çubuğundan tüketim, stok, gecikme, maliyet veya yetki eşiği değiştirildiğinde bu özet anında güncellenir).")

        base_gov = evaluate_plan_governance(baseline_plan, base_state, base_rules)
        base_qty = {x["key"]: x["qty"] for x in base_gov["lines"]}
        cur_qty = {x["key"]: x["qty"] for x in gov["lines"]}
        route_shifts: list[str] = []
        for key in sorted(set(base_qty) | set(cur_qty)):
            bq, cq = base_qty.get(key, 0), cur_qty.get(key, 0)
            if bq != cq:
                route_shifts.append(f"`{key}`: {bq} → {cq} adet")

        base_lvl = {x["key"]: x["level"] for x in base_gov["lines"]}
        cur_lvl = {x["key"]: x["level"] for x in gov["lines"]}
        auth_shifts: list[str] = []
        for key in sorted(set(base_lvl) & set(cur_lvl)):
            if base_lvl[key] != cur_lvl[key]:
                auth_shifts.append(
                    f"`{key}`: {LEVEL_LABELS[base_lvl[key]]} → **{LEVEL_LABELS[cur_lvl[key]]}**"
                )

        st.markdown(
            f"- **Alternatif / Tedarikçi Değişimi:** "
            + (", ".join(route_shifts) if route_shifts else "Sipariş dağılımı başlangıçla aynı.")
        )
        st.markdown(
            f"- **Onay Mercii & Yetki Geçişi:** Plan Kapısı **{_ICON[gov['plan_level']]} {gov['plan_label']}** "
            f"({gov['plan_owner']}, SLA `<= {gov['plan_sla_min']} dk`). "
            + ("Satır geçişleri: " + "; ".join(auth_shifts) if auth_shifts else "Satır yetki seviyeleri değişmedi.")
        )
        d_spend = float(plan.get("spend", 0)) - float(baseline_plan.get("spend", 0))
        d_pen = float(plan.get("penalty_total", 0)) - float(baseline_plan.get("penalty_total", 0))
        d_unmet = int(plan.get("unmet_total", 0)) - int(baseline_plan.get("unmet_total", 0))
        st.markdown(
            f"- **14 Günlük Etki Farkı:** Harcama `{d_spend:+,.0f} $`, "
            f"14G ceza `{d_pen:+,.0f} $`, 14G karşılanamayan `{d_unmet:+d} adet`."
        )


def render_ybs_dashboard(
    plan: dict[str, Any],
    state: dict[str, Any],
    rules: dict[str, Any],
    include_transit: bool = False,
    baseline_plan: dict[str, Any] | None = None,
    base_state: dict[str, Any] | None = None,
    base_rules: dict[str, Any] | None = None,
) -> None:
    """YBS stok ömrü grafiği, canlı jüri özeti, 5 KPI, yetki kuyruğu ve denetim izi panelini çizer."""
    st.divider()
    st.subheader("YBS Yönetişim, Canlı Jüri Özeti, KPI Kartı ve Denetim İzi")

    try:
        r = resolve_ybs_rules(rules, state)
    except ValueError as err:
        st.error(f"YBS yetki eşiklerinde tutarsızlık var — lütfen kenar çubuğundan düzeltin: {err}")
        return

    gov = evaluate_plan_governance(plan, state, r)
    log = _get_audit_log(state, r)
    kpis = compute_kpis(plan, state, log, r, gov_result=gov)

    # 1. Canlı Jüri Q&A Yanıt Paneli
    _render_live_jury_summary(plan, gov, state, rules, baseline_plan, base_state, base_rules)

    # 2. R-06 Stok Ömrü Grafiği
    st.plotly_chart(_stock_life_chart(state, r), width="stretch")

    # 3. 5 Ölçülebilir KPI Kartı
    st.markdown("**Operasyonel ve Yönetsel KPI Kartı (14 Günlük Kısıtlanmamış Hedefe Göre)**")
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
        f"bunun karşılığında müdahalesiz senaryodaki **{usd(raw_penalty)}** 14 günlük stok tükenme cezası "
        f"**{usd(plan_penalty)}** seviyesine indirilir (**{usd(prevented)}** ceza önlendi)."
    )

    # 4. İki Katmanlı Yetki Özeti (Plan Kapısı P-00..P-05 + Satır Kuyruğu S-00..S-05)
    st.markdown("**İki Katmanlı Yetki Özeti (`P-00..P-05` ve `S-00..S-05`)**")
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

    with st.expander("Plan Kapısı Kural Gerekçeleri (P-00..P-05)", expanded=True):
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
            "Not: Satır yetki tutarı üstteki tablo ile birebir aynı olacak şekilde "
            "`Mal Bedeli + Orantılı Sabit Nakliye Payı = Toplam Tutar` olarak hesaplanır."
        )

    # 5. İnsan-Döngüde Onay, Gerekçeli Override ve 30 dk Otonom Geri Alma
    st.markdown("**İnsan-Döngüde Onay, Gerekçeli Override ve Denetim İzi**")
    st.caption(
        "Güvenlik kuralı: Yalnızca **Seviye 0 (Otonom)** siparişler otonom yürütülebilir; "
        "Seviye 1 ve Seviye 2 siparişlerde otonom yürütme hem motor hem arayüz tarafından engellenir."
    )

    auto_lines = gov["queue"][Level.AUTO]
    if auto_lines and st.button(
        f"Tüm Seviye 0 Otonom Satırları Yürüt ve Logla ({len(auto_lines)} satır)",
        key="ybs_batch_auto",
    ):
        for item in auto_lines:
            log.auto_execute(
                item["key"],
                f"{plan.get('name', 'Plan')} — {usd(item['amount'])}",
                level=item["level"],
            )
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
                log.auto_execute(target, detail, level=line_lvl)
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
