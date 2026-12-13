"""ui/ybs_views.py - app.py içine tek çağrıyla bağlanan YBS KPI, onay kuyruğu, jüri özeti ve denetim paneli."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from engine.audit import PLAN_GATE_TARGET, UI_HUMAN_ROLES, AuditLog
from engine.governance import LEVEL_LABELS, LEVEL_OWNERS, Level, evaluate_plan_governance, usd
from engine.insights import effective_lines
from engine.kpi import baseline_unit_costs, compute_kpis, no_action_penalty_usd
from engine.loader import SYNTHETIC_NOTICE, is_synthetic_dataset
from engine.plans import plan_display_name
from engine.ybs_rules import YbsRules, resolve_ybs_rules
from ui.charts import PLOTLY_CONFIG, stock_life_chart
from ui.decision_views import active_audit_log_view
from ui.theme import tag_html

_ICON = {Level.AUTO: "🟢", Level.MANAGER: "🟡", Level.CRISIS: "🔴"}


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
    return stock_life_chart(state, r, top_n=top_n)


def render_kpi_cards(
    plan: dict[str, Any],
    state: dict[str, Any],
    r: YbsRules,
    gov: dict[str, Any],
    active_log: AuditLog,
    *,
    include_transit: bool = False,
) -> None:
    """5 ölçülebilir KPI kartını (hedef rozeti yeşil/kırmızı/mavi) ve acil maliyet sapması açıklamasını çizer."""
    kpis = compute_kpis(plan, state, active_log, r, gov_result=gov)
    k_cols = st.columns(len(kpis))
    for idx, (col, k) in enumerate(zip(k_cols, kpis)):
        val_txt = "—" if k.value is None else (
            f"%{k.value:.1f}" if k.unit == "%" else f"{k.value:.1f} {k.unit}"
        )
        target_disp = k.target.replace("<=", "≤").replace(">=", "≥")
        tone = "in" if k.ok is None else ("ok" if k.ok else "er")
        if k.ok is not None:
            badge_txt = f"Hedef {target_disp}"
        elif k.value is None and k.target not in ("Gösterge", "bilgi"):
            badge_txt = f"Hedef {target_disp} · ölçülmedi"
        else:
            badge_txt = target_disp
        with col:
            with st.container(border=True, key=f"ad_kpi_{idx}"):
                st.metric(
                    k.name,
                    val_txt,
                    help=f"Formül: {k.formula} · Kaynak: {k.source}",
                )
                st.markdown(tag_html(badge_txt, tone), unsafe_allow_html=True)

    # Acil Maliyet Sapması takas açıklaması (açılır kutuda — üst görünüm sade kalır)
    raw_penalty = no_action_penalty_usd(state, include_transit=include_transit)
    plan_penalty = float(plan.get("penalty_total", 0.0))
    prevented = max(0.0, raw_penalty - plan_penalty)
    with st.expander("Acil Maliyet Sapması ve KPI Açıklaması", expanded=False):
        if not gov["lines"]:
            st.info(
                f"**Acil Maliyet Sapması Açıklaması:** Seçili planda acil sipariş satırı bulunmadığı için "
                f"acil tedarik harcaması **0 $**'dır; müdahalesiz 14 günlük stok tükenme cezası **{usd(raw_penalty)}**, "
                f"seçili plan cezası **{usd(plan_penalty)}** seviyesindedir."
            )
        else:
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
            diff_cost = plan_total_cost - base_total
            diff_txt = f"+{usd(diff_cost)} ek acil tedarik maliyeti" if diff_cost >= -1e-9 else f"-{usd(abs(diff_cost))} daha düşük tedarik maliyeti"
            affected_sups = state.get("disruption_event", {}).get("affected_supplier_ids") or []
            affected_txt = " / ".join(affected_sups) if affected_sups else "birincil tedarikçiler"
            st.info(
                f"**Acil Maliyet Sapması Açıklaması:** Baz maliyet, kesintiye uğrayan birincil "
                f"tedarikçilerin ({affected_txt}) normal birim fiyatıdır ({usd(base_total)}). "
                f"Alternatif rotalara geçiş (mal {usd(goods_total)} + sabit nakliye {usd(shipping_total)} = {usd(plan_total_cost)}) "
                f"{diff_txt} oluşturur; "
                f"bunun karşılığında müdahalesiz senaryodaki **{usd(raw_penalty)}** 14 günlük stok tükenme cezası "
                f"**{usd(plan_penalty)}** seviyesine indirilir (**{usd(prevented)}** ceza önlendi)."
            )


def render_stock_life_section(state: dict[str, Any], r: YbsRules, *, top_n: int = 10) -> None:
    """R-06 stok ömrü grafiğini doğrudan (expander dışında) çizer."""
    st.plotly_chart(
        _stock_life_chart(state, r, top_n=top_n),
        width="stretch",
        theme=None,
        config=PLOTLY_CONFIG,
        key="stock_life_r06",
    )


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
    *,
    base_gov: dict[str, Any] | None = None,
) -> None:
    """Canlı jüri Q&A sırasında anlık parametre değişikliğinin karar özetini üretir."""
    changes = (
        _detect_param_changes(state, rules, base_state, base_rules)
        if baseline_plan is not None and base_state is not None and base_rules is not None
        else []
    )
    has_changes = bool(changes)
    with st.expander("Canlı Jüri Soru / Karar Özeti (Anlık Yanıt Paneli)", expanded=has_changes):
        if baseline_plan is None or base_state is None or base_rules is None:
            st.write("Başlangıç senaryosu aktif. Üst çubuktan senaryo veya kenar çubuğundan kısıt değiştirerek canlı yanıt alın.")
            return

        if changes:
            preview = " · ".join(changes[:8])
            if len(changes) > 8:
                preview += f" · (+{len(changes) - 8} değişiklik daha)"
            st.markdown("**Aktif Canlı Değişiklikler:** " + preview)
        else:
            st.markdown(
                "**Aktif Durum:** Başlangıç krizi (üst çubuktan senaryo veya kenar çubuğundan "
                "bileşen, tedarikçi ve yetki eşiği değiştirildiğinde bu özet anında güncellenir)."
            )

        resolved_base_gov = (
            base_gov
            if base_gov is not None
            else evaluate_plan_governance(baseline_plan, base_state, base_rules)
        )
        base_qty = {x["key"]: x["qty"] for x in resolved_base_gov["lines"]}
        cur_qty = {x["key"]: x["qty"] for x in gov["lines"]}
        route_shifts: list[str] = []
        for key in sorted(set(base_qty) | set(cur_qty)):
            bq, cq = base_qty.get(key, 0), cur_qty.get(key, 0)
            if bq != cq:
                route_shifts.append(f"`{key}`: {bq} → {cq} adet")

        base_auto_lim = float(base_rules.get("auto_limit", 0.0))
        cur_auto_lim = float(rules.get("auto_limit", base_auto_lim))
        base_eff = {x["key"]: x["effective_level"] for x in effective_lines(resolved_base_gov, base_auto_lim)}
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
    *,
    gov_result: dict[str, Any] | None = None,
    base_gov_result: dict[str, Any] | None = None,
    resolved_rules: YbsRules | None = None,
) -> None:
    """YBS canlı jüri özeti, iki katmanlı yetki kuyruğu, HITL aksiyonları ve denetim izi."""
    synth_flag = is_synthetic_dataset(state) if is_synthetic is None else bool(is_synthetic)
    if resolved_rules is not None:
        r = resolved_rules
    else:
        try:
            r = resolve_ybs_rules(rules, state)
        except ValueError as err:
            st.error(f"YBS yetki eşiklerinde tutarsızlık var — lütfen kenar çubuğundan düzeltin: {err}")
            return

    gov = gov_result if gov_result is not None else evaluate_plan_governance(plan, state, r)
    log = _get_audit_log(state, r)
    epoch_idx = int(st.session_state.get("ds_audit_epoch_idx", 0))
    log.epoch_idx = epoch_idx
    active_log = active_audit_log_view(log, epoch_idx)
    plan_disp = plan.get("display_name", plan_display_name(str(plan.get("name", "Plan"))))

    with st.container(border=True, key="ad_card_yb_queue"):
        st.subheader("YBS Yönetişim, Canlı Jüri Özeti ve Onay Kuyruğu")
        if synth_flag:
            st.caption(f"⚠️ {SYNTHETIC_NOTICE}")

        # 1. Canlı Jüri Q&A Yanıt Paneli
        _render_live_jury_summary(
            plan, gov, state, rules, baseline_plan, base_state, base_rules, base_gov=base_gov_result
        )

        # 2. İki Katmanlı Yetki Özeti (Plan Kapısı P-00..P-05 + Kümülatif Satır Kuyruğu S-00..S-08)
        st.markdown("**İki Katmanlı Yetki Özeti (`P-00..P-05`, Satır `S-00..S-05` ve Kümülatif `S-06..S-08`)**")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(
            "Plan Kapısı",
            f"{_ICON[gov['plan_level']]} Seviye {int(gov['plan_level'])}",
            f"SLA ≤ {gov['plan_sla_min']} dk",
            delta_color="off",
            help=(
                f"P-00..P-05 plan kapısı düzeyi (otonom ≤ {usd(r.auto_limit)}, "
                f"yönetici ≤ {usd(r.manager_limit)}, maks. aşım %{r.max_overrun_pct:g})."
            ),
        )
        auto_ok = bool(gov.get("auto_total_allowed", True))
        op_auto_cnt = len(gov["queue"][Level.AUTO]) if auto_ok else 0
        op_mgr_cnt = len(gov["queue"][Level.MANAGER]) + (0 if auto_ok else len(gov["queue"][Level.AUTO]))
        op_crisis_cnt = len(gov["queue"][Level.CRISIS])
        c2.metric("🟢 Otonom Satır", op_auto_cnt)
        c3.metric("🟡 Yönetici Satır", op_mgr_cnt)
        c4.metric("🔴 Kriz Masası Satır", op_crisis_cnt)

        with st.expander("Plan Kapısı Kural Gerekçeleri (P-00..P-05)", expanded=False):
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
                        "Adet": int(item["qty"]),
                        "Mal Bedeli ($)": round(float(item["goods_amount"]), 2),
                        "Nakliye Payı ($)": round(float(item["shipping_share"]), 2),
                        "Toplam Tutar ($)": round(float(item["amount"]), 2),
                        "Rota Riski": round(float(item["route_risk"]), 2),
                        "Satır Yetkisi": f"{_ICON[item['level']]} {item['label']}",
                        "Kümülatif Yetki": f"{_ICON[item['cumulative_level']]} {item['cumulative_label']}",
                        "Onay Mercii": (
                            LEVEL_OWNERS[Level.MANAGER]
                            if item["level"] == Level.AUTO and not auto_ok
                            else item["owner"]
                        ),
                        "SLA (dk)": (
                            r.sla_for(Level.MANAGER)
                            if item["level"] == Level.AUTO and not auto_ok
                            else item["sla_min"]
                        ),
                        "Tetiklenen Kural": " | ".join(item["cumulative_reasons"]),
                    }
                    for item in filtered_lines
                ]
                st.dataframe(
                    pd.DataFrame(line_rows),
                    width="stretch",
                    hide_index=True,
                    column_config={
                        "Mal Bedeli ($)": st.column_config.NumberColumn(format="%,.0f $"),
                        "Nakliye Payı ($)": st.column_config.NumberColumn(format="%,.0f $"),
                        "Toplam Tutar ($)": st.column_config.NumberColumn(format="%,.0f $"),
                        "Rota Riski": st.column_config.NumberColumn(format="%.2f"),
                    },
                )
            else:
                st.info("Seçili filtreye uygun sipariş satırı bulunamadı.")
            st.caption(
                "Not: Satır toplam tutarı `Mal Bedeli + Orantılı Sabit Nakliye Payı` olarak hesaplanır; "
                "kümülatif uyarılar (`S-06`/`S-07`/`S-08`) `Kümülatif Yetki` sütununda ayrıca raporlanır."
            )

    # 3. İnsan-Döngüde Onay, Gerekçeli Override ve Otonom Geri Alma + Denetim İzi
    with st.container(border=True, key="ad_card_yb_hitl"):
        st.markdown("**İnsan-Döngüde Onay, Gerekçeli Override ve Denetim İzi**")
        flash_msg = st.session_state.pop("ybs_flash_success", None)
        if flash_msg:
            st.success(flash_msg)
        st.caption(
            f"İnsan-Döngüde (HITL) güvenlik kuralı: Yalnızca **Seviye 0** satırlar ve toplamı otonom limiti "
            f"({usd(gov['auto_lines_total'])} / {usd(r.auto_limit)}) aşmıyorsa (`S-08`) otonom yürütülebilir "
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
            auto_pending_total = sum(float(item["amount"]) for item in pending_auto)
            if st.button(
                f"Tüm Seviye 0 Otonom Satırları Yürüt ve Kaydet ({len(pending_auto)} satır · {usd(auto_pending_total)})",
                key="ybs_batch_auto",
            ):
                executed = 0
                errors: list[str] = []
                for item in pending_auto:
                    try:
                        log.auto_execute(
                            item["key"],
                            f"{plan_disp} — {usd(item['amount'])}",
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
                    "tüm zorunlu satırlar + Plan Kapısı tamamlandığında **Kriz Karar Süresi** KPI'sı ölçülür."
                )

        line_keys = [item["key"] for item in gov["lines"]]
        if gov["plan_level"] > Level.AUTO:
            line_keys = [PLAN_GATE_TARGET, *line_keys]
        elif not line_keys:
            line_keys = ["PLAN"]
        revert_opt = f"Otonom Siparişi Geri Al ({r.revert_window_min} dk)"
        with st.form("ybs_action_form", clear_on_submit=False):
            f1, f2, f3 = st.columns(3)
            action = f1.selectbox(
                "Aksiyon",
                [
                    "Otonom Yürüt (Seviye 0)",
                    "Yönetici / Kriz Onayı",
                    "Manuel Override",
                    revert_opt,
                ],
                key="ybs_act_action",
            )
            target = f2.selectbox(
                "Hedef Sipariş / Plan Kapısı",
                line_keys,
                format_func=lambda k: f"{k} (✅ {latest_decisions[k].action})" if k in latest_decisions else k,
                key="ybs_act_target",
            )
            actor = f3.selectbox("Karar Veren Rol", list(UI_HUMAN_ROLES), key="ybs_act_actor")
            detail = st.text_input(
                "İşlem Detayı",
                value=f"{plan_disp} üzerinden işlem",
                key="ybs_act_detail",
            )
            reason = st.text_input(
                "Gerekçe (Override ve Geri Alma için zorunlu)",
                placeholder="Örn. Hava sahası kısıtı nedeniyle alternatif rota tercih edildi",
                key="ybs_act_reason",
            )
            submitted = st.form_submit_button("Kararı Denetim İzine Kaydet", key="ybs_act_submit")

        if submitted:
            if target in (PLAN_GATE_TARGET, "PLAN"):
                eff_lvl = gov["plan_level"]
            else:
                line_obj = next((x for x in gov["lines"] if x["key"] == target), None)
                if line_obj is not None:
                    eff_lvl = line_obj["level"]
                    if eff_lvl == Level.AUTO and not gov["auto_total_allowed"]:
                        eff_lvl = Level.MANAGER
                else:
                    eff_lvl = gov["plan_level"]
            try:
                if action.startswith("Otonom Yürüt"):
                    log.auto_execute(
                        target,
                        detail,
                        level=eff_lvl,
                        auto_total=gov["auto_lines_total"],
                        auto_limit=r.auto_limit,
                        epoch_idx=epoch_idx,
                    )
                elif action.startswith("Yönetici"):
                    log.approve(target, actor, eff_lvl, detail, epoch_idx=epoch_idx)
                elif action.startswith("Manuel Override"):
                    log.override(target, actor, eff_lvl, detail, reason)
                else:
                    log.revert_auto(target, actor, reason, epoch_idx=epoch_idx)
                st.session_state["ybs_flash_success"] = f"Kayıt eklendi: {action} ({target})"
                st.rerun()
            except ValueError as err:
                st.error(str(err))

        st.dataframe(pd.DataFrame(log.to_records()), width="stretch", hide_index=True)
        st.download_button(
            "Denetim İzini CSV İndir",
            data=log.to_csv(notice=SYNTHETIC_NOTICE if synth_flag else None),
            file_name="autodefense_denetim_izi.csv",
            mime="text/csv",
            key="ybs_audit_csv_dl",
        )
