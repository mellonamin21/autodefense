"""ui/ybs_views.py - app.py içine tek çağrıyla bağlanan YBS KPI, onay kuyruğu, jüri özeti ve denetim paneli."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from engine.audit import UI_HUMAN_ROLES, AuditLog
from engine.governance import LEVEL_LABELS, LEVEL_OWNERS, Level, component_status, evaluate_plan_governance, usd
from engine.insights import effective_lines
from engine.kpi import baseline_unit_costs, compute_kpis, no_action_penalty_usd
from engine.loader import SYNTHETIC_NOTICE, is_synthetic_dataset
from engine.ybs_rules import YbsRules, resolve_ybs_rules
from ui.decision_views import active_audit_log_view

_ICON = {Level.AUTO: "🟢", Level.MANAGER: "🟡", Level.CRISIS: "🔴"}
_STATUS_COLOR = {"KRİTİK": "#d62728", "UYARI": "#ff7f0e", "NORMAL": "#2ca02c"}
PLAN_GATE_TARGET = "PLAN_KAPISI"


def _sim_now() -> datetime:
    offset = int(st.session_state.get("ds_clock_offset_min", 0))
    return datetime.now(timezone.utc) + timedelta(minutes=offset)


def _get_audit_log(state: dict[str, Any], r: YbsRules) -> AuditLog:
    if "ybs_audit_log" not in st.session_state:
        log = AuditLog(
            requires_reason=r.override_requires_reason,
            revert_window_min=r.revert_window_min,
            clock=_sim_now,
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
    has_changes = bool(
        baseline_plan is not None
        and base_state is not None
        and base_rules is not None
        and _detect_param_changes(state, rules, base_state, base_rules)
    )
    with st.expander("Canlı Jüri Soru / Karar Özeti (Anlık Yanıt Paneli)", expanded=has_changes):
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

        base_auto_lim = float(base_rules.get("auto_limit", 50000))
        cur_auto_lim = float(rules.get("auto_limit", base_auto_lim))
        base_eff = {x["key"]: x["effective_level"] for x in effective_lines(base_gov, base_auto_lim)}
        cur_eff = {x["key"]: x["effective_level"] for x in effective_lines(gov, cur_auto_lim)}
        auth_shifts: list[str] = []
        for key in sorted(set(base_eff) & set(cur_eff)):
            if base_eff[key] != cur_eff[key]:
                auth_shifts.append(
                    f"`{key}`: {LEVEL_LABELS[base_eff[key]]} → **{LEVEL_LABELS[cur_eff[key]]}**"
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
    epoch_idx = int(st.session_state.get("ds_audit_epoch_idx", 0))
    log.epoch_idx = epoch_idx
    active_log = active_audit_log_view(log, epoch_idx)
    kpis = compute_kpis(plan, state, active_log, r, gov_result=gov)

    # 1. Canlı Jüri Q&A Yanıt Paneli
    _render_live_jury_summary(plan, gov, state, rules, baseline_plan, base_state, base_rules)

    # 2. R-06 Stok Ömrü Grafiği (darboğaz tablosuyla dikey tekrarı azaltmak için açılır blokta)
    with st.expander("R-06 Stok Ömrü Grafiği (En Kritik İlk 10 Bileşen)", expanded=False):
        st.plotly_chart(_stock_life_chart(state, r, top_n=10), width="stretch")

    # 3. 5 Ölçülebilir KPI Kartı (formüller araç ipucu olarak gömülü)
    st.markdown("**Operasyonel ve Yönetsel KPI Kartı (14 Günlük Kısıtlanmamış Hedefe Göre)**")
    k_cols = st.columns(len(kpis))
    for col, k in zip(k_cols, kpis):
        val_txt = "—" if k.value is None else (
            f"%{k.value:.1f}" if k.unit == "%" else f"{k.value:.1f} {k.unit}"
        )
        status = "ℹ️" if k.ok is None else ("✅" if k.ok else "⚠️")
        with col:
            st.metric(
                f"{status} {k.name}",
                val_txt,
                f"Hedef: {k.target}",
                delta_color="off",
                help=f"Formül: {k.formula}",
            )
            st.caption(f"Kaynak: {k.source}")

    # Acil Maliyet Sapması takas açıklaması (KPI ve tradeoff ile tutarlı: mal + sabit nakliye)
    base_costs = baseline_unit_costs(state)
    goods_total = sum(item.get("goods_amount", item["amount"]) for item in gov["lines"])
    shipping_total = sum(item.get("shipping_share", 0.0) for item in gov["lines"])
    if shipping_total <= 1e-9 and "shipping" in plan:
        shipping_total = float(plan["shipping"])
    plan_total_cost = goods_total + shipping_total
    base_total = sum(
        item["qty"] * base_costs.get(item["component"], item["unit_cost"])
        for item in gov["lines"]
    )
    premium = max(0.0, plan_total_cost - base_total)
    raw_penalty = no_action_penalty_usd(state, include_transit=include_transit)
    plan_penalty = float(plan.get("penalty_total", 0.0))
    prevented = max(0.0, raw_penalty - plan_penalty)
    affected_sups = state.get("disruption_event", {}).get("affected_supplier_ids") or []
    affected_txt = " / ".join(affected_sups) if affected_sups else "birincil tedarikçiler"
    st.info(
        f"**Acil Maliyet Sapması Açıklaması:** Baz maliyet, kesintiye uğrayan birincil "
        f"tedarikçilerin ({affected_txt}) normal birim fiyatıdır ({usd(base_total)}). "
        f"Alternatif rotalara geçiş (mal {usd(goods_total)} + sabit nakliye {usd(shipping_total)} = {usd(plan_total_cost)}) "
        f"+{usd(premium)} ek acil tedarik maliyeti oluşturur; "
        f"bunun karşılığında müdahalesiz senaryodaki **{usd(raw_penalty)}** 14 günlük stok tükenme cezası "
        f"**{usd(plan_penalty)}** seviyesine indirilir (**{usd(prevented)}** ceza önlendi)."
    )

    # 4. İki Katmanlı Yetki Özeti (Plan Kapısı P-00..P-05 + Satır Kuyruğu S-00..S-08)
    st.markdown("**İki Katmanlı Yetki Özeti (`P-00..P-05`, Satır `S-00..S-05` ve Kümülatif `S-06..S-08`)**")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(
        "Plan Kapısı",
        f"{_ICON[gov['plan_level']]} Seviye {int(gov['plan_level'])}",
        f"SLA <= {gov['plan_sla_min']} dk",
        delta_color="off",
        help=(
            f"P-00..P-05 plan kapısı düzeyi (otonom ≤ {usd(r.auto_limit)}, "
            f"yönetici ≤ {usd(r.manager_limit)}, maks. aşım %{r.max_overrun_pct:g})."
        ),
    )
    eff_auto_cnt = len(gov["queue"][Level.AUTO]) if gov["auto_total_allowed"] else 0
    eff_mgr_cnt = len(gov["queue"][Level.MANAGER]) + (0 if gov["auto_total_allowed"] else len(gov["queue"][Level.AUTO]))
    c2.metric("🟢 Otonom Satır", eff_auto_cnt)
    c3.metric("🟡 Yönetici Satır", eff_mgr_cnt)
    c4.metric("🔴 Kriz Masası Satır", len(gov["queue"][Level.CRISIS]))

    with st.expander("Plan Kapısı Kural Gerekçeleri (P-00..P-05)", expanded=True):
        for reason in gov["plan_reasons"]:
            st.write("• " + reason)

    latest_decisions = active_log.latest_decision_by_target()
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
            if (int(item["level"]) in lvl_filter or int(item["cumulative_level"]) in lvl_filter)
            and (not q_line.strip() or q_line.strip().lower() in item["key"].lower())
        ]
        if filtered_lines:
            line_rows = [
                {
                    "Sipariş": item["key"],
                    "Durum": f"✅ {latest_decisions[item['key']].action}" if item["key"] in latest_decisions else "⏳ Bekliyor",
                    "Kritiklik": item["criticality"],
                    "Adet": item["qty"],
                    "Mal Bedeli": usd(item["goods_amount"]),
                    "Nakliye Payı": usd(item["shipping_share"]),
                    "Toplam Tutar": usd(item["amount"]),
                    "Rota Riski": f"{item['route_risk']:.2f}",
                    "Satır Yetkisi": f"{_ICON[item['level']]} {item['label']}",
                    "Kümülatif Yetki": f"{_ICON[item['cumulative_level']]} {item['cumulative_label']}",
                    "Onay Mercii": LEVEL_OWNERS[item["cumulative_level"]],
                    "SLA (dk)": r.sla_for(item["cumulative_level"]),
                    "Tetiklenen Kural": " | ".join(item["cumulative_reasons"]),
                }
                for item in filtered_lines
            ]
            st.dataframe(pd.DataFrame(line_rows), width="stretch", hide_index=True)
        else:
            st.info("Seçili filtreye uygun sipariş satırı bulunamadı.")
        st.caption(
            "Not: Satır toplam tutarı `Mal Bedeli + Orantılı Sabit Nakliye Payı` olarak hesaplanır; "
            "`Onay Mercii` ve `SLA (dk)` kümülatif yetki (`S-06..S-08`) ile uyumludur."
        )

    # 5. İnsan-Döngüde Onay, Gerekçeli Override ve 30 dk Otonom Geri Alma
    st.markdown("**İnsan-Döngüde Onay, Gerekçeli Override ve Denetim İzi**")
    flash_msg = st.session_state.pop("ybs_flash_success", None)
    if flash_msg:
        st.success(flash_msg)
    st.caption(
        f"İnsan-Döngüde (HITL) güvenlik kuralı: Yalnızca **Seviye 0** satırlar ve bu satırların toplamı otonom limiti "
        f"({usd(gov['auto_lines_total'])} / {usd(r.auto_limit)}) aşmıyorsa otonom yürütülebilir "
        f"(otonom işlemler {r.revert_window_min} dk içinde gerekçeli geri alınabilir; "
        f"override gerekçe zorunluluğu: {'açık' if r.override_requires_reason else 'kapalı'})."
    )

    auto_lines = gov["queue"][Level.AUTO]
    pending_auto = [item for item in auto_lines if item["key"] not in latest_decisions]
    if auto_lines and not gov["auto_total_allowed"]:
        st.warning(
            f"Plandaki Seviye 0 otonom satırların toplamı ({usd(gov['auto_lines_total'])}) "
            f"otonom limiti ({usd(r.auto_limit)}) aştığı için otonom yürütme kilitlidir (`S-08`); insan onayı gerekir."
        )
    elif pending_auto:
        if st.button(
            f"Tüm Seviye 0 Otonom Satırları Yürüt ve Logla ({len(pending_auto)} satır · {usd(gov['auto_lines_total'])})",
            key="ybs_batch_auto",
        ):
            executed = 0
            errors: list[str] = []
            for item in pending_auto:
                try:
                    log.auto_execute(
                        item["key"],
                        f"{plan.get('name', 'Plan')} — {usd(item['amount'])}",
                        level=item["level"],
                        auto_total=gov["auto_lines_total"],
                        auto_limit=r.auto_limit,
                        epoch_idx=epoch_idx,
                    )
                    executed += 1
                except ValueError as err:
                    errors.append(str(err))
            if errors:
                st.error(" · ".join(errors))
            if executed:
                st.session_state["ybs_flash_success"] = f"{executed} otonom sipariş denetim izine işlendi."
                st.rerun()
    elif auto_lines:
        st.success("Tüm Seviye 0 otonom satırlar denetim izinde karara bağlandı.")

    # Plan Kapısı + eksik onay durumu özeti (Kriz Karar Süresi KPI'ının ölçülmesi için)
    if gov["plan_level"] > Level.AUTO:
        gate_done = PLAN_GATE_TARGET in latest_decisions or "PLAN" in latest_decisions
        if not gate_done:
            st.info(
                f"Plan Kapısı ({_ICON[gov['plan_level']]} {gov['plan_label']}) henüz onaylanmadı. "
                f"Aşağıdaki formdan `{PLAN_GATE_TARGET}` hedefini **{gov['plan_owner']}** rolüyle onaylayabilirsiniz; "
                "tüm zorunlu satırlar + Plan Kapısı tamamlandığında **Kriz Karar Süresi** KPI'ı ölçülür."
            )

    line_keys = [item["key"] for item in gov["lines"]]
    if gov["plan_level"] > Level.AUTO:
        line_keys = [PLAN_GATE_TARGET, *line_keys]
    elif not line_keys:
        line_keys = ["PLAN"]
    with st.form("ybs_action_form", clear_on_submit=False):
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
        target = f2.selectbox(
            "Hedef Sipariş / Plan Kapısı",
            line_keys,
            format_func=lambda k: f"{k} (✅ {latest_decisions[k].action})" if k in latest_decisions else k,
        )
        actor = f3.selectbox("Karar Veren Rol", list(UI_HUMAN_ROLES))
        detail = st.text_input("İşlem Detayı", value=f"{plan.get('name', 'Plan')} üzerinden işlem")
        reason = st.text_input(
            "Gerekçe (Override ve Geri Alma için zorunlu)",
            placeholder="Örn. Hava sahası kısıtı nedeniyle alternatif rota tercih edildi",
        )
        submitted = st.form_submit_button("Kararı Denetim İzine Kaydet")

    if submitted:
        if target in (PLAN_GATE_TARGET, "PLAN"):
            line_lvl = gov["plan_level"]
            human_lvl = gov["plan_level"]
        else:
            line_obj = next((x for x in gov["lines"] if x["key"] == target), None)
            line_lvl = line_obj["level"] if line_obj else gov["plan_level"]
            human_lvl = (
                max(line_obj["level"], Level.CRISIS if line_obj["cumulative_level"] == Level.CRISIS else Level.AUTO)
                if line_obj
                else gov["plan_level"]
            )
        try:
            if action.startswith("Otonom Yürüt"):
                log.auto_execute(
                    target,
                    detail,
                    level=line_lvl,
                    auto_total=gov["auto_lines_total"],
                    auto_limit=r.auto_limit,
                    epoch_idx=epoch_idx,
                )
            elif action.startswith("Yönetici"):
                log.approve(target, actor, human_lvl, detail, epoch_idx=epoch_idx)
            elif action.startswith("Manuel Override"):
                log.override(target, actor, human_lvl, detail, reason)
            else:
                log.revert_auto(target, actor, reason, epoch_idx=epoch_idx)
            st.session_state["ybs_flash_success"] = f"Kayıt eklendi: {action} ({target})"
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
