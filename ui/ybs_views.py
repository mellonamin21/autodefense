"""ui/ybs_views.py - app.py içine tek çağrıyla bağlanan YBS KPI, onay kuyruğu, jüri özeti ve denetim paneli."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from engine.audit import UI_HUMAN_ROLES, AuditLog
from engine.governance import LEVEL_LABELS, Level, component_status, evaluate_plan_governance, usd
from engine.kpi import baseline_unit_costs, compute_kpis, no_action_penalty_usd
from engine.loader import SYNTHETIC_NOTICE, is_synthetic_dataset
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


def select_most_critical_components(state: dict[str, Any], top_n: int = 10) -> list[dict[str, Any]]:
    """En düşük stok ömrüne (eşitlikte en yüksek günlük cezaya) sahip ilk N bileşeni seçer."""
    comps = state.get("components", [])
    ranked = sorted(
        comps,
        key=lambda c: (
            c["current_stock"] / max(c["daily_consumption"], 1e-9),
            -float(c.get("daily_stockout_penalty_usd", 0.0)),
            c["id"],
        ),
    )
    return ranked[:top_n] if top_n > 0 else ranked


def _stock_life_chart(state: dict[str, Any], r: YbsRules, top_n: int = 10) -> go.Figure:
    total_count = len(state.get("components", []))
    comps = select_most_critical_components(state, top_n=top_n)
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
    title = (
        f"En Kritik İlk {len(comps)} Bileşen (Toplam {total_count}) — Stok Ömrü ve R-06 Eşikleri"
        if total_count > len(comps)
        else "Bileşen Stok Ömrü ve R-06 Alarm Eşikleri (Gün)"
    )
    fig.update_layout(
        title=title,
        xaxis_title="Stok Ömrü (Gün)",
        yaxis={"autorange": "reversed"},
        height=max(300, 32 * len(comps) + 90),
        margin={"l": 20, "r": 45, "t": 45, "b": 35},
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
        if old != new and old is not None and new is not None:
            if key in ("auto_limit", "manager_limit", "total_budget"):
                changes.append(f"{label}: {usd(float(old))} → {usd(float(new))}")
            else:
                changes.append(f"{label}: {old} → {new}")

    base_delay = base_state.get("disruption_event", {}).get("expected_delay_days")
    cur_delay = state.get("disruption_event", {}).get("expected_delay_days")
    if base_delay != cur_delay:
        changes.append(f"Liman gecikmesi: {base_delay} → {cur_delay} gün")

    base_comps = {c["id"]: c for c in base_state.get("components", [])}
    for cc in state.get("components", []):
        bc = base_comps.get(cc["id"])
        if not bc:
            continue
        if bc["daily_consumption"] != cc["daily_consumption"]:
            changes.append(f"{cc['id']} günlük tüketim: {bc['daily_consumption']} → {cc['daily_consumption']}")
        if bc["current_stock"] != cc["current_stock"]:
            changes.append(f"{cc['id']} mevcut stok: {bc['current_stock']} → {cc['current_stock']}")

    base_sups = {s["id"]: s for s in base_state.get("suppliers", [])}
    for cs in state.get("suppliers", []):
        bs = base_sups.get(cs["id"])
        if not bs:
            continue
        if bs["lead_time_days"] != cs["lead_time_days"]:
            changes.append(f"{cs['id']} teslim süresi: {bs['lead_time_days']} → {cs['lead_time_days']} gün")
        if bs["status"] != cs["status"]:
            changes.append(f"{cs['id']} durum: {bs['status']} → {cs['status']}")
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
            preview = " · ".join(changes[:8])
            if len(changes) > 8:
                preview += f" · (+{len(changes) - 8} değişiklik daha)"
            st.markdown("**Aktif Canlı Değişiklikler:** " + preview)
        else:
            st.markdown(
                "**Aktif Durum:** Başlangıç krizi (kenar çubuğundan senaryo, bileşen, tedarikçi "
                "veya yetki eşiği değiştirildiğinde bu özet anında güncellenir)."
            )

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

        shift_txt = (
            ", ".join(route_shifts[:8]) + (f" (+{len(route_shifts) - 8} satır)" if len(route_shifts) > 8 else "")
            if route_shifts
            else "Sipariş dağılımı başlangıçla aynı."
        )
        st.markdown(f"- **Alternatif / Tedarikçi Değişimi:** {shift_txt}")
        st.markdown(
            f"- **Onay Mercii & Yetki Geçişi:** Plan Kapısı **{_ICON[gov['plan_level']]} {gov['plan_label']}** "
            f"({gov['plan_owner']}, SLA `<= {gov['plan_sla_min']} dk`). "
            + (
                "Satır geçişleri: " + "; ".join(auth_shifts[:6]) + (f" (+{len(auth_shifts) - 6})" if len(auth_shifts) > 6 else "")
                if auth_shifts
                else "Satır yetki seviyeleri değişmedi."
            )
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
    is_synthetic: bool | None = None,
) -> None:
    """YBS stok ömrü grafiği (ilk 10 kritik), canlı jüri özeti, 5 KPI, yetki kuyruğu ve denetim izi."""
    st.divider()
    st.subheader("YBS Yönetişim, Canlı Jüri Özeti, KPI Kartı ve Denetim İzi")

    synth_flag = is_synthetic_dataset(state) if is_synthetic is None else bool(is_synthetic)
    if synth_flag:
        st.caption(f"⚠️ {SYNTHETIC_NOTICE}")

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

    # 2. R-06 Stok Ömrü Grafiği (varsayılan: en kritik 10 bileşen)
    st.plotly_chart(_stock_life_chart(state, r, top_n=10), width="stretch")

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

    # Acil Maliyet Sapması takas açıklaması (etkilenen tedarikçiler dinamik okunur)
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
    affected_sups = state.get("disruption_event", {}).get("affected_supplier_ids") or []
    affected_txt = " / ".join(affected_sups) if affected_sups else "birincil tedarikçiler"
    st.info(
        f"**Acil Maliyet Sapması Açıklaması:** Baz maliyet, kesintiye uğrayan birincil "
        f"tedarikçilerin ({affected_txt}) normal birim fiyatıdır ({usd(base_total)}). "
        f"Alternatif rotalara geçiş +{usd(premium)} acil tedarik primi oluşturur; "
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
        qf1, qf2 = st.columns([2, 1.5])
        q_line = qf1.text_input("Onay kuyruğunda ara (Bileşen / Tedarikçi)", "", key="ybs_queue_q")
        lvl_filter = qf2.multiselect(
            "Yetki seviyesi filtresi",
            [0, 1, 2],
            default=[0, 1, 2],
            format_func=lambda x: f"{_ICON[Level(x)]} Seviye {x}",
            key="ybs_queue_lvl",
        )
        filtered_lines = [
            item
            for item in gov["lines"]
            if int(item["level"]) in lvl_filter
            and (not q_line.strip() or q_line.strip().lower() in item["key"].lower())
        ]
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
            for item in filtered_lines
        ]
        st.dataframe(pd.DataFrame(line_rows), width="stretch")
        st.caption(
            "Not: Satır yetki tutarı üstteki tablo ile birebir aynı olacak şekilde "
            "`Mal Bedeli + Orantılı Sabit Nakliye Payı = Toplam Tutar` olarak hesaplanır."
        )

    # 5. İnsan-Döngüde Onay, Gerekçeli Override ve 30 dk Otonom Geri Alma
    st.markdown("**İnsan-Döngüde Onay, Gerekçeli Override ve Denetim İzi**")
    st.caption(
        f"Güvenlik kuralı: Yalnızca **Seviye 0** satırlar ve bu satırların toplamı otonom limiti "
        f"({usd(gov['auto_lines_total'])} / {usd(r.auto_limit)}) aşmıyorsa otonom yürütülebilir; "
        f"aksi hâlde insan onayı zorunludur."
    )

    auto_lines = gov["queue"][Level.AUTO]
    if auto_lines and not gov["auto_total_allowed"]:
        st.warning(
            f"Plandaki Seviye 0 otonom satırların toplamı ({usd(gov['auto_lines_total'])}) "
            f"otonom limiti ({usd(r.auto_limit)}) aştığı için otonom yürütme kilitlidir; insan onayı gerekir."
        )
    elif auto_lines and st.button(
        f"Tüm Seviye 0 Otonom Satırları Yürüt ve Logla ({len(auto_lines)} satır · {usd(gov['auto_lines_total'])})",
        key="ybs_batch_auto",
    ):
        for item in auto_lines:
            log.auto_execute(
                item["key"],
                f"{plan.get('name', 'Plan')} — {usd(item['amount'])}",
                level=item["level"],
                auto_total=gov["auto_lines_total"],
                auto_limit=r.auto_limit,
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
        actor = f3.selectbox("Karar Veren Rol", list(UI_HUMAN_ROLES))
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
                log.auto_execute(
                    target,
                    detail,
                    level=line_lvl,
                    auto_total=gov["auto_lines_total"],
                    auto_limit=r.auto_limit,
                )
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
        data=log.to_csv(notice=SYNTHETIC_NOTICE if synth_flag else None),
        file_name="autodefense_denetim_izi.csv",
        mime="text/csv",
    )
