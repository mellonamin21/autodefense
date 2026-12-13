"""ui/decision_views.py - Kapalı döngü override, bütçe eğrisi, kök neden, SLA, kısmi onay ve karar son saati ekranı."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from engine.audit import APPROVE, DETECT, ESCALATE, SLA_BREACH, UI_HUMAN_ROLES, AuditLog
from engine.deadline import DecisionDeadlineAnalysis, analyze_decision_deadlines
from engine.governance import LEVEL_LABELS, Level, evaluate_plan_governance, usd
from engine.override import (
    OverridePreview,
    OverrideRequest,
    PlanDiff,
    PlanSession,
    commit_override,
    preview_override,
)
from engine.plans import plan_display_name
from engine.replan import (
    LineAction,
    LineDecision,
    ReplanPreview,
    commit_partial_replan,
    preview_partial_replan,
)
from engine.supplier_impact import (
    WORST_CASE_IN_TRANSIT_LABEL,
    SupplierOutageSummary,
    summarize_supplier_outages,
)
from engine.tradeoff import (
    BudgetScenarioPoint,
    BudgetTradeoffAnalysis,
    StockoutRootCause,
    compute_inaction_analysis,
    decompose_stockout_root_causes,
    run_budget_scenarios,
)
from engine.workflow import ApprovalWorkflow
from engine.ybs_rules import YbsRules, resolve_ybs_rules
from ui.charts import PLOTLY_CONFIG, budget_tradeoff_chart, root_cause_chart


def _sim_now() -> datetime:
    offset = int(st.session_state.get("ds_clock_offset_min", 0))
    return datetime.now(timezone.utc) + timedelta(minutes=offset)


def _delta_usd(val: float) -> str:
    return f"{val:+,.0f}".replace(",", ".") + " $"


def _canonicalize_for_sig(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return _canonicalize_for_sig(asdict(value))
    if isinstance(value, dict):
        return {
            str(k): _canonicalize_for_sig(v)
            for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_canonicalize_for_sig(v) for v in value]
    if isinstance(value, (set, frozenset)):
        items = [_canonicalize_for_sig(v) for v in value]
        return sorted(
            items,
            key=lambda x: json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        )
    if isinstance(value, float):
        return 0.0 if value == 0.0 else value
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def compute_plan_signature(
    plan: dict[str, Any],
    scenario_id: Any,
    r_obj: Any,
    include_transit: bool,
) -> str:
    """Plan sözlüğünün tamamı ile senaryo/yönetişim bağlamından deterministik SHA-256 imzası üretir."""
    payload = {
        "plan": _canonicalize_for_sig(plan),
        "scenario_id": scenario_id,
        "rules": {
            "auto_limit": float(r_obj.auto_limit),
            "manager_limit": float(r_obj.manager_limit),
            "max_risk_auto": float(r_obj.max_risk_auto),
            "max_risk_manager": float(r_obj.max_risk_manager),
            "max_overrun_pct": float(r_obj.max_overrun_pct),
            "total_budget": float(r_obj.total_budget),
        },
        "include_transit": bool(include_transit),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def active_audit_log_view(audit_log: AuditLog, epoch_idx: int) -> AuditLog:
    """Denetim izini silmeden yalnızca son plan sıfırlamasından sonraki kararları görünür kılar."""
    if epoch_idx <= 0:
        return audit_log
    view = AuditLog(
        requires_reason=audit_log.requires_reason,
        revert_window_min=int(audit_log.revert_window.total_seconds() // 60),
        clock=audit_log._clock,
    )
    scoped = list(audit_log.entries[epoch_idx:])
    if not any(e.action == DETECT for e in scoped):
        first_detect = next((e for e in audit_log.entries[:epoch_idx] if e.action == DETECT), None)
        if first_detect is not None:
            scoped = [first_detect, *scoped]
    view.entries = scoped
    return view


@st.cache_data(show_spinner=False)
def _cached_supplier_outage_summary(
    state_json: str,
    rules_json: str,
    profile_name: str,
    include_transit: bool,
) -> SupplierOutageSummary:
    """Saf JSON anlık görüntüsü üzerinde önbellekli tedarikçi kesinti analizi (oturumu değiştirmez)."""
    return summarize_supplier_outages(
        json.loads(state_json),
        json.loads(rules_json),
        profile_name=profile_name,
        include_transit=include_transit,
    )


@st.cache_data(show_spinner=False)
def _cached_decision_deadlines(
    state_json: str,
    rules_json: str,
    profile_name: str,
    include_transit: bool,
) -> DecisionDeadlineAnalysis:
    return analyze_decision_deadlines(
        json.loads(state_json),
        json.loads(rules_json),
        profile_name=profile_name,
        include_transit=include_transit,
    )


@st.cache_data(show_spinner=False)
def _cached_budget_scenarios(
    state_json: str,
    rules_json: str,
    profile_name: str,
    include_transit: bool,
) -> BudgetTradeoffAnalysis:
    return run_budget_scenarios(
        json.loads(state_json),
        json.loads(rules_json),
        profile_name=profile_name,
        include_transit=include_transit,
    )


@st.cache_data(show_spinner=False)
def _cached_root_causes(
    plan_json: str,
    state_json: str,
    rules_json: str,
    profile_name: str | None,
    include_transit: bool,
) -> tuple[StockoutRootCause, ...]:
    return decompose_stockout_root_causes(
        json.loads(plan_json),
        json.loads(state_json),
        json.loads(rules_json),
        profile_name=profile_name,
        include_transit=include_transit,
    )


def _clear_keys_with_prefixes(prefixes: tuple[str, ...]) -> None:
    for key in list(st.session_state.keys()):
        if key.startswith(prefixes):
            del st.session_state[key]


def _render_plan_diff(diff: PlanDiff, title: str) -> None:
    st.markdown(f"#### {title}")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Toplam Maliyet", usd(diff.total_cost_after), _delta_usd(diff.total_cost_delta), delta_color="inverse")
    c2.metric("Sabit Nakliye", usd(diff.fixed_shipping_after), _delta_usd(diff.fixed_shipping_delta), delta_color="inverse")
    c3.metric("Kritik Stoksuz Gün", f"{diff.critical_stockout_days_after:.1f} gün", f"{diff.critical_stockout_days_delta:+.1f} gün", delta_color="inverse")
    c4.metric("Karşılanamayan Talep", f"{diff.unmet_total_after} adet", f"{diff.unmet_delta:+d} adet", delta_color="inverse")

    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Malzeme Maliyeti", usd(diff.goods_cost_after), _delta_usd(diff.goods_cost_delta), delta_color="inverse")
    c6.metric("Rota Riski", f"{diff.avg_route_risk_after:.2f}", f"{diff.route_risk_delta:+.2f}", delta_color="inverse")
    over_after_txt = "Bütçe 0 $" if math.isinf(diff.budget_overrun_pct_after) else f"%{diff.budget_overrun_pct_after:.1f}"
    over_delta_txt = (
        None
        if (math.isnan(diff.budget_overrun_delta) or math.isinf(diff.budget_overrun_delta))
        else f"{diff.budget_overrun_delta:+.1f}"
    )
    c7.metric("Bütçe Aşımı (%)", over_after_txt, over_delta_txt, delta_color="inverse")
    c8.markdown(
        f"**Yetki Değişimi**  \n{LEVEL_LABELS[diff.effective_level_before]} → **{LEVEL_LABELS[diff.effective_level_after]}**"
    )

    if diff.newly_triggered_rules:
        st.warning("**Yeni Tetiklenen Kurallar:**\n" + "\n".join(f"- {x}" for x in diff.newly_triggered_rules))
    if diff.resolved_rules:
        st.success("**Çözülen Kurallar:**\n" + "\n".join(f"- {x}" for x in diff.resolved_rules))


def _budget_curve_figure(analysis: BudgetTradeoffAnalysis) -> go.Figure:
    return budget_tradeoff_chart(analysis)


def _budget_point_rule_codes(pt: BudgetScenarioPoint) -> tuple[str, ...]:
    """Bütçe adımında tetiklenen plan (ve gerekirse kümülatif/satır) kural kodlarını sırayla döndürür."""
    codes: list[str] = []
    for txt in pt.triggered_rules:
        code = txt.split(":", 1)[0].strip()
        if code and code not in codes:
            codes.append(code)
    if pt.effective_level > pt.plan_level:
        for v in pt.gov.get("cumulative_violations", []):
            code = str(v.get("code", "")).strip()
            if code and code not in codes:
                codes.append(code)
        for item in pt.gov.get("lines", []):
            if item.get("cumulative_level", item.get("level")) == pt.effective_level:
                for msg in item.get("cumulative_reasons", item.get("reasons", [])):
                    code = str(msg).split(":", 1)[0].strip()
                    if code and code != "S-00" and code not in codes:
                        codes.append(code)
    return tuple(codes)


def _join_tr_clauses(parts: list[str]) -> str:
    if not parts:
        return ""
    if len(parts) == 1:
        text = parts[0]
    elif len(parts) == 2:
        text = f"{parts[0]} ve {parts[1]}"
    else:
        text = ", ".join(parts[:-1]) + f" ve {parts[-1]}"
    return text[0].upper() + text[1:] + "."


def _plain_budget_authority_reason(pt: BudgetScenarioPoint, r: YbsRules) -> str:
    """Tek bir bütçe noktası için teknik kodların yanında sade Türkçe açıklama üretir."""
    if pt.effective_level == Level.AUTO:
        return "Bütçe ve yetki sınırları içinde, kritik stok açığı yok; otonom yürütülebilir."
    codes = set(_budget_point_rule_codes(pt))
    parts: list[str] = []
    if "P-05" in codes:
        parts.append(f"toplam harcama yönetici onay limitini ({usd(r.manager_limit)}) aşıyor")
    if "P-02" in codes:
        parts.append("kritik parçalarda stok açığı sürüyor")
    if "P-01" in codes:
        if r.total_budget <= 1e-9:
            parts.append("acil bütçe 0 $ olduğu için bütçe tavanı aşılıyor")
        else:
            parts.append(f"ek bütçe %{r.max_overrun_pct:g} aşım sınırını geçiyor")
    elif "P-03" in codes:
        parts.append(f"bütçe %{r.max_overrun_pct:g} sınırına kadar aşılıyor")
    if "P-04" in codes and "P-02" not in codes:
        parts.append("bütçe nedeniyle kritik stok kapsaması kısıldı")
    if not parts:
        parts.append("sipariş tutarı veya rota riski üst onay eşiklerini aşıyor")
    return _join_tr_clauses(parts)


def _budget_all_crisis_plain_summary(tradeoff: BudgetTradeoffAnalysis, r: YbsRules) -> str | None:
    """Tüm bütçe adımları Seviye 2 ise bunun nedenini tek basit cümleyle özetler."""
    pts = tradeoff.points
    if not pts or not all(pt.effective_level == Level.CRISIS for pt in pts):
        return None
    code_sets = [set(_budget_point_rule_codes(pt)) for pt in pts]
    all_p05 = all("P-05" in cs for cs in code_sets)
    any_p02 = any("P-02" in cs for cs in code_sets)
    any_p01 = any("P-01" in cs for cs in code_sets)

    if all_p05:
        extras: list[str] = []
        if any_p02:
            extras.append("düşük bütçede kritik stok açığı")
        if any_p01:
            if r.total_budget <= 1e-9:
                extras.append("acil bütçe tavanının 0 $ olması")
            else:
                extras.append(f"yüksek bütçede %{r.max_overrun_pct:g} üstü ek bütçe aşımı")
        extra_txt = f"; ayrıca {' ve '.join(extras)} da Kriz Masası gerektiriyor" if extras else ""
        return (
            f"Tüm bütçe senaryolarında Kriz Masası'nın açılması bir hata değil: "
            f"plan maliyeti her adımda yönetici onay limitini ({usd(r.manager_limit)}) aşıyor{extra_txt}."
        )

    causes: list[str] = []
    if any("P-05" in cs for cs in code_sets):
        causes.append(f"plan maliyetinin yönetici limitini ({usd(r.manager_limit)}) aşması")
    if any_p02:
        causes.append("kritik parçalarda stok açığının sürmesi")
    if any_p01:
        causes.append(f"ek bütçenin %{r.max_overrun_pct:g} aşım sınırını geçmesi")
    if not causes:
        causes.append("sipariş tutarı veya rota riskinin Kriz Masası eşiğini aşması")
    return (
        "Tüm bütçe senaryolarında Kriz Masası'nın açılması bir hata değil: "
        f"{' ve '.join(causes)} nedeniyle üst onay gerekiyor."
    )


def render_decision_support_suite(
    plan: dict[str, Any],
    state: dict[str, Any],
    rules: dict[str, Any],
    *,
    include_transit: bool = False,
    session: PlanSession | None = None,
    audit_log: AuditLog | None = None,
    workflow: ApprovalWorkflow | None = None,
    sla_snaps: list[Any] | None = None,
    gov_result: dict[str, Any] | None = None,
    resolved_rules: YbsRules | None = None,
) -> None:
    """Bütünleşik Karar Destek Paneli: Override Fark, Bütçe Eğrisi, Kök Neden, SLA, Kısmi Onay, Karar Son Saati."""
    st.subheader("Akıllı Kriz Karar Destek ve Yönetişim Merkezi")
    ds_flash = st.session_state.pop("ds_flash_success", None)
    if ds_flash:
        st.success(ds_flash)

    r = resolved_rules if resolved_rules is not None else resolve_ybs_rules(rules, state)
    if session is None:
        plan_sig = compute_plan_signature(plan, state.get("scenario_id"), r, include_transit)
        if st.session_state.get("ds_plan_sig") != plan_sig or "ds_session" not in st.session_state:
            st.session_state["ds_plan_sig"] = plan_sig
            st.session_state["ds_session"] = PlanSession(active_plan=plan)
            st.session_state["ds_override_preview"] = None
            st.session_state["ds_replan_preview"] = None
            st.session_state["ds_approved_keys"] = set()
            st.session_state["ds_excluded_pairs"] = set()
            st.session_state["ds_clock_offset_min"] = 0
            st.session_state["ds_workflow"] = ApprovalWorkflow(plan, state, r, clock=_sim_now)
            st.session_state["ds_wf_sig"] = plan_sig
        session = st.session_state["ds_session"]
    else:
        st.session_state.setdefault("ds_approved_keys", set())
        st.session_state.setdefault("ds_excluded_pairs", set())
        st.session_state.setdefault("ds_clock_offset_min", 0)

    active_plan = session.active_plan
    if workflow is None:
        wf_sig = compute_plan_signature(active_plan, state.get("scenario_id"), r, include_transit)
        if st.session_state.get("ds_wf_sig") != wf_sig or "ds_workflow" not in st.session_state:
            st.session_state["ds_wf_sig"] = wf_sig
            st.session_state["ds_workflow"] = ApprovalWorkflow(active_plan, state, r, clock=_sim_now)
        wf: ApprovalWorkflow = st.session_state["ds_workflow"]
    else:
        wf = workflow

    log: AuditLog = (
        audit_log
        if audit_log is not None
        else st.session_state.get("ybs_audit_log")
        or AuditLog(
            requires_reason=r.override_requires_reason,
            revert_window_min=r.revert_window_min,
            clock=_sim_now,
        )
    )
    epoch_idx = int(st.session_state.get("ds_audit_epoch_idx", 0))
    if sla_snaps is None:
        wf.sync_from_audit_log(active_audit_log_view(log, epoch_idx))
        sla_snaps = wf.check_slas(audit_log=log)
    gov = (
        gov_result
        if gov_result is not None and active_plan is plan
        else evaluate_plan_governance(active_plan, state, r)
    )
    prio_order = {item.target_id: idx for idx, item in enumerate(wf.prioritized_queue())}
    sla_snaps = sorted(sla_snaps, key=lambda s: prio_order.get(s.target_id, 999))

    state_json = json.dumps(state, sort_keys=True, ensure_ascii=False)
    rules_json = json.dumps(rules, sort_keys=True, ensure_ascii=False)
    active_profile = str(active_plan.get("name", "Dengeli (önerilen)"))
    active_disp = str(active_plan.get("display_name") or plan_display_name(active_profile))

    t_mgr, t_crisis, t_jury = st.tabs(
        [
            "Tedarik Yöneticisi",
            "Kriz Masası",
            "Jüri & Teknik Analiz",
        ]
    )

    # ------------------------------------------------------------------
    # 1. TEDARİK YÖNETİCİSİ
    # ------------------------------------------------------------------
    with t_mgr:
        lines = active_plan.get("lines", [])
        with st.container(border=True, key="ad_card_ds_override"):
            st.markdown("### 1) Kapalı Döngü Override ve Canlı Plan Fark Önizlemesi")
            if lines:
                line_keys = [f"{l['component']}/{l['supplier']}" for l in lines]
                oc1, oc2, oc3, oc4 = st.columns(4)
                sel_key = oc1.selectbox("Override Edilecek Satır", line_keys, key="ds_ov_line")
                sel_line = next(l for l in lines if f"{l['component']}/{l['supplier']}" == sel_key)
                alt_sups = [
                    s["id"]
                    for s in state.get("suppliers", [])
                    if sel_line["component"] in (s.get("capabilities") or {})
                ]
                new_sup = oc2.selectbox(
                    "Yeni Tedarikçi",
                    alt_sups,
                    index=alt_sups.index(sel_line["supplier"]) if sel_line["supplier"] in alt_sups else 0,
                    key=f"ds_ov_sup_{sel_key}",
                )
                max_ov_qty = max(1000, int(sel_line["qty"]) * 2)
                new_qty = oc3.number_input(
                    "Yeni Miktar", 0, max_ov_qty, int(sel_line["qty"]), step=5, key=f"ds_ov_qty_{sel_key}"
                )
                reopt = oc4.checkbox("Kalanı Yeniden Optimize Et", value=True, key="ds_ov_reopt")

                oa1, oa2 = st.columns([1, 2])
                default_ov_actor_idx = (
                    list(UI_HUMAN_ROLES).index("Kriz Masası")
                    if gov["cumulative_effective_level"] == Level.CRISIS and "Kriz Masası" in UI_HUMAN_ROLES
                    else 0
                )
                ov_actor = oa1.selectbox(
                    "Karar Veren Rol",
                    list(UI_HUMAN_ROLES),
                    index=default_ov_actor_idx,
                    key="ds_ov_actor",
                )
                ov_reason = oa2.text_input(
                    "Override Gerekçesi (onay için zorunlu)",
                    placeholder="Örn. Rota riskini düşürmek için SUP-02 hava kargo seçildi",
                    key="ds_ov_reason",
                )
                if gov["cumulative_effective_level"] == Level.CRISIS and ov_actor not in ("Kriz Masası", "Üst Komuta"):
                    lvl2_src = (
                        "Plan Kapısı"
                        if gov["plan_level"] == Level.CRISIS
                        else "Satır / kümülatif yetki düzeyi"
                    )
                    st.caption(
                        f"Not: {lvl2_src} Seviye 2 (Kriz Masası) olduğu için override onayı yalnızca "
                        "`Kriz Masası` veya `Üst Komuta` rolüyle kaydedilebilir."
                    )

                if st.button("Override Etkisini Hesapla (Önizle)", key="ds_ov_preview_btn"):
                    try:
                        req = OverrideRequest(
                            component_id=sel_line["component"],
                            old_supplier_id=sel_line["supplier"],
                            new_supplier_id=new_sup,
                            new_quantity=int(new_qty),
                            actor=ov_actor,
                            reason=ov_reason,
                            reoptimize_remaining=reopt,
                            include_transit=include_transit,
                        )
                        st.session_state["ds_override_preview"] = preview_override(
                            active_plan, state, rules, req, audit_log=log
                        )
                    except ValueError as err:
                        st.error(str(err))

                ov_prev: OverridePreview | None = st.session_state.get("ds_override_preview")
                if ov_prev is not None and not ov_prev.committed:
                    inputs_changed = (
                        ov_prev.request.component_id != sel_line["component"]
                        or ov_prev.request.old_supplier_id != sel_line["supplier"]
                        or ov_prev.request.new_supplier_id != new_sup
                        or ov_prev.request.new_quantity != int(new_qty)
                        or ov_prev.request.reoptimize_remaining != reopt
                    )
                    if inputs_changed:
                        st.warning("Parametreler önizlemeden sonra değişti; onaylamadan önce 'Override Etkisini Hesapla (Önizle)' ile yenileyin.")
                    _render_plan_diff(ov_prev.diff, "Override Fark Önizlemesi (Henüz Kaydedilmedi)")
                    b1, b2 = st.columns(2)
                    if b1.button("Override Değişikliğini Onayla ve Uygula", key="ds_ov_commit_btn", type="primary", disabled=inputs_changed):
                        try:
                            refreshed_req = OverrideRequest(
                                component_id=ov_prev.request.component_id,
                                old_supplier_id=ov_prev.request.old_supplier_id,
                                new_supplier_id=ov_prev.request.new_supplier_id,
                                new_quantity=ov_prev.request.new_quantity,
                                actor=ov_actor,
                                reason=ov_reason,
                                reoptimize_remaining=ov_prev.request.reoptimize_remaining,
                                include_transit=include_transit,
                            )
                            refreshed = preview_override(active_plan, state, rules, refreshed_req, audit_log=log)
                            commit_override(session, refreshed, state, rules, log)
                            st.session_state["ds_workflow"] = ApprovalWorkflow(session.active_plan, state, r, clock=_sim_now)
                            st.session_state["ds_wf_sig"] = compute_plan_signature(
                                session.active_plan, state.get("scenario_id"), r, include_transit
                            )
                            st.session_state["ds_override_preview"] = None
                            _clear_keys_with_prefixes(("ds_ov_qty_", "ds_ov_sup_"))
                            st.session_state["ds_flash_success"] = "Override atomik olarak uygulandı ve denetim izine kaydedildi."
                            st.rerun()
                        except ValueError as err:
                            st.error(str(err))
                    if b2.button("Önizlemeyi İptal Et", key="ds_ov_cancel_btn"):
                        st.session_state["ds_override_preview"] = None
                        st.rerun()
            else:
                st.info("Aktif planda override edilecek sipariş satırı bulunmuyor.")

        with st.container(border=True, key="ad_card_ds_replan"):
            st.markdown("### 2) Satır Bazında Kısmi Onay, Ret ve Yeniden Planlama")
            if lines:
                q_rp = st.text_input("Kısmi onay satırı ara (Bileşen / Tedarikçi)", "", key="ds_rp_search") if len(lines) > 12 else ""
                visible_lines = [
                    ln for ln in lines
                    if not q_rp.strip() or q_rp.strip().lower() in f"{ln['component']}/{ln['supplier']}".lower()
                ]
                if len(visible_lines) > 12:
                    st.caption(f"İlk 12 satır gösteriliyor (eşleşen: {len(visible_lines)} / toplam {len(lines)} satır). Arama kutusuyla diğer satırlara erişebilirsiniz; gizli satırlardaki seçimleriniz korunur.")
                log_approved = {
                    k for k, e in active_audit_log_view(log, epoch_idx).latest_decision_by_target().items() if e.action == APPROVE
                }
                approved_set = set(st.session_state.get("ds_approved_keys", set())) | log_approved
                gov_amount_map = {item["key"]: float(item["amount"]) for item in gov.get("lines", [])}
                rp_dec_by_key: dict[str, LineDecision] = {}
                for ln in visible_lines[:12]:
                    k = f"{ln['component']}/{ln['supplier']}"
                    is_app = k in approved_set
                    act_key = f"ds_rp_act_{k}"
                    rsn_key = f"ds_rp_rsn_{k}"
                    if is_app and st.session_state.get(act_key) in (None, LineAction.BEKLET.value):
                        st.session_state[act_key] = LineAction.ONAYLA.value
                    rc1, rc2, rc3 = st.columns([2, 1, 2])
                    badge = " ✅" if is_app else ""
                    line_total = gov_amount_map.get(k, float(ln["qty"]) * float(ln["unit_cost"]))
                    rc1.write(f"**{k}**{badge} ({ln['qty']} adet · {usd(line_total)})")
                    default_idx = 0 if is_app else 2
                    act_s = rc2.selectbox(
                        "Karar", [a.value for a in LineAction], index=default_idx, key=act_key, label_visibility="collapsed"
                    )
                    r_txt = rc3.text_input("Gerekçe", placeholder="Ret gerekçesi", key=rsn_key, label_visibility="collapsed")
                    rp_dec_by_key[k] = LineDecision(k, LineAction(act_s), r_txt)

                # Filtre dışında kalan satırların önceden seçilen kararlarını koru
                rp_decs: list[LineDecision] = []
                for ln in lines:
                    k = f"{ln['component']}/{ln['supplier']}"
                    if k in rp_dec_by_key:
                        rp_decs.append(rp_dec_by_key[k])
                    else:
                        default_act = LineAction.ONAYLA.value if k in approved_set else LineAction.BEKLET.value
                        saved_act = st.session_state.get(f"ds_rp_act_{k}", default_act)
                        saved_rsn = st.session_state.get(f"ds_rp_rsn_{k}", "")
                        rp_decs.append(LineDecision(k, LineAction(saved_act), saved_rsn))

                cur_rp_sig = tuple((d.line_key, d.action.value, d.reason.strip()) for d in rp_decs)
                if st.button("Kısmi Kararı Önizle ve Kalanı Yeniden Planla", key="ds_rp_prev_btn"):
                    try:
                        st.session_state["ds_replan_preview"] = preview_partial_replan(
                            active_plan,
                            rp_decs,
                            state,
                            rules,
                            previously_approved_keys=approved_set,
                            existing_excluded_pairs=frozenset(st.session_state["ds_excluded_pairs"]),
                            include_transit=include_transit,
                        )
                        st.session_state["ds_replan_sig"] = cur_rp_sig
                    except ValueError as err:
                        st.error(str(err))

                rp_prev: ReplanPreview | None = st.session_state.get("ds_replan_preview")
                if rp_prev is not None and not rp_prev.committed:
                    rp_inputs_changed = st.session_state.get("ds_replan_sig") != cur_rp_sig
                    if rp_inputs_changed:
                        st.warning(
                            "Satır kararları önizlemeden sonra değişti; uygulamadan önce "
                            "'Kısmi Kararı Önizle ve Kalanı Yeniden Planla' ile yenileyin."
                        )
                    _render_plan_diff(rp_prev.diff, "Kısmi Yeniden Planlama Önizlemesi")
                    st.info(
                        f"Onaylanıp Korunan: {len(rp_prev.approved_keys)} | Reddedilen: {len(rp_prev.rejected_keys)} | "
                        f"Bekleyen: {len(rp_prev.pending_keys)} | Yeni Alternatif: {len(rp_prev.newly_created_keys)}"
                    )
                    if rp_prev.approved_line_warnings:
                        st.warning("**Onaylı Satır Uyarıları:**\n" + "\n".join(f"- {w}" for w in rp_prev.approved_line_warnings))
                    if rp_prev.required_approvals:
                        req_txt = ", ".join(f"`{k}` ({LEVEL_LABELS[lvl]})" for k, lvl in rp_prev.required_approvals[:8])
                        st.caption(f"Yeniden planlama sonrası gereken onaylar: {req_txt}")
                    needs_crisis_actor = (
                        any(lvl == Level.CRISIS for _, lvl in rp_prev.required_approvals)
                        or rp_prev.after_gov.get("cumulative_effective_level") == Level.CRISIS
                    )
                    default_rp_actor_idx = (
                        list(UI_HUMAN_ROLES).index("Kriz Masası")
                        if needs_crisis_actor and "Kriz Masası" in UI_HUMAN_ROLES
                        else 0
                    )
                    rp_actor = st.selectbox(
                        "Onay Veren Rol",
                        list(UI_HUMAN_ROLES),
                        index=default_rp_actor_idx,
                        key="ds_rp_actor",
                    )
                    rc_b1, rc_b2 = st.columns(2)
                    if rc_b1.button("Kısmi Planı Uygula", key="ds_rp_commit_btn", type="primary", disabled=rp_inputs_changed):
                        try:
                            commit_partial_replan(session, rp_prev, state, rules, log, actor=rp_actor)
                            st.session_state["ds_approved_keys"].update(rp_prev.approved_keys)
                            for rk in rp_prev.rejected_keys:
                                cid, sid = rk.split("/", 1)
                                st.session_state["ds_excluded_pairs"].add((cid, sid))
                            st.session_state["ds_workflow"] = ApprovalWorkflow(session.active_plan, state, r, clock=_sim_now)
                            st.session_state["ds_wf_sig"] = compute_plan_signature(
                                session.active_plan, state.get("scenario_id"), r, include_transit
                            )
                            st.session_state["ds_replan_preview"] = None
                            st.session_state.pop("ds_replan_sig", None)
                            _clear_keys_with_prefixes(("ds_rp_act_", "ds_rp_rsn_"))
                            st.session_state["ds_flash_success"] = "Kısmi onay/ret uygulandı ve kalan talep yeniden planlandı."
                            st.rerun()
                        except ValueError as err:
                            st.error(str(err))
                    if rc_b2.button("Önizlemeyi İptal Et", key="ds_rp_cancel_btn"):
                        st.session_state["ds_replan_preview"] = None
                        st.session_state.pop("ds_replan_sig", None)
                        st.rerun()
            else:
                st.info("Aktif planda kısmi onay verilecek sipariş satırı bulunmuyor.")

        with st.container(border=True, key="ad_card_ds_deadline"):
            st.markdown("### 3) Karar Son Saati ve Erteleme Maliyeti (Plan A / B / C)")
            dl = _cached_decision_deadlines(state_json, rules_json, active_profile, bool(include_transit))
            if not dl.data_sufficient:
                st.warning(dl.data_note)
            else:
                st.caption(f"{dl.data_note} · Güvenlik tamponu: **{dl.safety_buffer_days} gün** (en acil olandan sıralı)")
                sorted_deadlines = sorted(
                    dl.component_deadlines,
                    key=lambda d: (
                        d.latest_safe_order_day is None,
                        d.latest_safe_order_day if d.latest_safe_order_day is not None else float("inf"),
                        d.component_id,
                    ),
                )
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Bileşen": d.component_id,
                                "Kritiklik": d.criticality,
                                "Stok Ömrü (gün)": d.days_of_supply,
                                "En Hızlı Tedarikçi": f"{d.fastest_supplier_id} ({d.fastest_lead_time_days}g)" if d.fastest_supplier_id else "-",
                                "En Geç Güvenli Gün": d.latest_safe_order_day,
                                "Aciliyet": d.urgency_label,
                                "1 Gün Ertelenirse Kaybedilen": ", ".join(d.options_lost_if_delayed_1d) or "-",
                            }
                            for d in sorted_deadlines
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Karar Zamanlaması": p.label,
                                "Toplam Maliyet ($)": p.total_cost,
                                "Maliyet Farkı ($)": p.cost_delta_vs_today,
                                "Kritik Stoksuz Gün": p.critical_stockout_days,
                                "14G Duruş Cezası ($)": p.penalty_total,
                                "Kaybedilen Güvenli Seçenek": p.lost_safe_options_count,
                                "Yetki": LEVEL_LABELS[p.effective_level],
                            }
                            for p in dl.delay_scenarios
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )
                st.caption(
                    f"Not: `Kaybedilen Güvenli Seçenek` sütunu {dl.safety_buffer_days} günlük güvenlik tamponunu aşan "
                    "tedarikçileri sayar; gün sonu ayrık stok simülasyonu teslimat gün içi tüketimden önce işlendiği için "
                    "14G ceza artışı tampon ihlalinden daha geç yansıyabilir."
                )

    # ------------------------------------------------------------------
    # 2. KRİZ MASASI SORUMLUSU
    # ------------------------------------------------------------------
    with t_crisis:
        with st.container(border=True, key="ad_card_ds_budget"):
            st.markdown(f"### 1) Bütçe – Kritik Tükenme Ödünleşim Eğrisi ({active_disp})")
            tradeoff = _cached_budget_scenarios(state_json, rules_json, active_profile, bool(include_transit))
            st.info(tradeoff.recommendation_note)
            st.plotly_chart(
                _budget_curve_figure(tradeoff),
                width="stretch",
                theme=None,
                config=PLOTLY_CONFIG,
                key=f"ds_budget_tradeoff_chart_{active_disp}",
            )
            all_crisis_note = _budget_all_crisis_plain_summary(tradeoff, r)
            if all_crisis_note:
                st.caption(all_crisis_note)

            with st.expander("Bütçe adımları karşılaştırma tablosu ve nokta detayı", expanded=False):
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Bütçe Artışı": f"+%{p.step_pct:g}",
                                "Bütçe ($)": p.budget_usd,
                                "Plan Maliyeti ($)": p.total_cost,
                                "Sabit Nakliye ($)": p.fixed_shipping_total,
                                "Kritik Stoksuz Gün": p.critical_stockout_days,
                                "Kurtarılan Kritik Gün": p.saved_critical_stockout_days,
                                "Karşılanamayan": p.total_unmet_qty,
                                "14G Ceza ($)": p.penalty_total,
                                "Yetki": LEVEL_LABELS[p.effective_level],
                                "Tetiklenen Kurallar": ", ".join(_budget_point_rule_codes(p)) or "P-00",
                                "Neden Bu Yetki? (Özet)": _plain_budget_authority_reason(p, r),
                            }
                            for p in tradeoff.points
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )

                sel_step = st.selectbox(
                    "Detayını Görmek İçin Bütçe Noktası Seçin",
                    [p.step_pct for p in tradeoff.points],
                    format_func=lambda s: f"Mevcut Bütçe +%{s:g} ({usd(r.total_budget * (1 + s / 100.0))})",
                    key="ds_budget_pt_sel",
                )
                sel_pt = next(p for p in tradeoff.points if p.step_pct == sel_step)
                st.write(
                    f"**Seçili Bütçe Noktası (+%{sel_pt.step_pct:g}) — Basit Özet:** "
                    f"{_plain_budget_authority_reason(sel_pt, r)}"
                )
                st.write(f"**Tetiklenen Plan Kuralları (Teknik):**", " | ".join(sel_pt.triggered_rules) or "P-00")
                if sel_pt.plan.get("lines"):
                    pt_df = pd.DataFrame(sel_pt.plan["lines"]).rename(
                        columns={
                            "component": "Bileşen",
                            "supplier": "Tedarikçi",
                            "status": "Durum",
                            "mode": "Mod",
                            "qty": "Adet",
                            "unit_cost": "Birim maliyet ($)",
                            "arrival": "Varış (gün)",
                            "score": "Skor (düşük iyi)",
                            "p_cost": "Maliyet payı",
                            "p_time": "Süre payı",
                            "p_risk": "Risk payı",
                        }
                    )
                    st.dataframe(pt_df, width="stretch", hide_index=True)
                else:
                    st.info("Bu bütçe noktasında aktif sipariş satırı bulunmuyor.")

        with st.container(border=True, key="ad_card_ds_root"):
            st.markdown(f"### 2) Karşı-Olgusal Tükenme Kök Neden Ayrıştırması ({active_disp})")
            plan_for_rc = {
                "name": active_plan.get("name"),
                "components": active_plan.get("components", []),
                "coverage": active_plan.get("coverage", {}),
            }
            rcs = _cached_root_causes(
                json.dumps(plan_for_rc, sort_keys=True, ensure_ascii=False),
                state_json,
                rules_json,
                active_plan.get("name"),
                bool(include_transit),
            )
            if not rcs:
                st.success("Aktif planda stok tükenmesi veya karşılanamayan talep yok.")
            else:
                rc_fig = root_cause_chart(rcs, plan_label=active_disp)
                if rc_fig is not None:
                    st.plotly_chart(
                        rc_fig,
                        width="stretch",
                        theme=None,
                        config=PLOTLY_CONFIG,
                        key=f"ds_root_cause_chart_{active_disp}",
                    )
                with st.expander("Kök neden detay tablosu", expanded=False):
                    st.dataframe(
                        pd.DataFrame(
                            [
                                {
                                    "Bileşen": rc.component_id,
                                    "Kritiklik": rc.criticality,
                                    "Stoksuz Gün": rc.base_stockout_days,
                                    "Karşılanamayan": rc.base_unmet_qty,
                                    "Kök Neden": rc.primary_cause,
                                    "Bütçe Çözebilir mi?": "Belirsiz" if rc.solvable_by_budget is None else ("Evet" if rc.solvable_by_budget else "Hayır"),
                                    "Açıklama": rc.explanation,
                                }
                                for rc in rcs
                            ]
                        ),
                        width="stretch",
                        hide_index=True,
                    )

        with st.container(border=True, key="ad_card_ds_inaction"):
            st.markdown("### 3) Eylemsizlik Maliyeti ve Net Ekonomik Fayda")
            inact = compute_inaction_analysis(active_plan, state, include_transit=include_transit)
            ic1, ic2, ic3, ic4 = st.columns(4)
            ic1.metric("Eylemsizlik Kritik Gün", f"{inact.inaction_critical_stockout_days:.1f} gün")
            ic2.metric("Önlenen Kritik Gün", f"{inact.avoided_critical_stockout_days:.1f} gün")
            ic3.metric("Ek Acil Maliyet", usd(inact.additional_emergency_cost_usd))
            ic4.metric(
                "Net Ekonomik Fayda",
                usd(inact.real_net_benefit_usd) if inact.real_net_benefit_usd is not None else "Tanımsız",
            )
            st.caption(inact.penalty_data_note)

        with st.container(border=True, key="ad_card_ds_sla"):
            st.markdown("### 4) Onay Yaşam Döngüsü, Deterministik SLA ve Eskalasyon")
            cur_offset = int(st.session_state.get("ds_clock_offset_min", 0))
            sc1, sc2, sc3, sc4, sc5 = st.columns([2, 1, 1, 1, 1])
            sc1.write(f"Simülasyon SLA saati: **+{cur_offset} dk**")
            if sc2.button("+5 dk", key="ds_clk_5"):
                st.session_state["ds_clock_offset_min"] += 5
                st.rerun()
            if sc3.button("+15 dk", key="ds_clk_15"):
                st.session_state["ds_clock_offset_min"] += 15
                st.rerun()
            if sc4.button("+35 dk", key="ds_clk_35"):
                st.session_state["ds_clock_offset_min"] += 35
                st.rerun()
            if sc5.button("Saati Sıfırla", key="ds_clk_reset", disabled=(cur_offset == 0)):
                st.session_state["ds_clock_offset_min"] = 0
                now_utc = datetime.now(timezone.utc)
                log.entries[:] = [
                    e for e in log.entries
                    if not (e.ts > now_utc and e.action in (SLA_BREACH, ESCALATE))
                ]
                st.session_state["ds_workflow"] = ApprovalWorkflow(active_plan, state, r, clock=_sim_now)
                st.rerun()

            if sla_snaps:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Hedef": s.target_id,
                                "Durum": s.status.value,
                                "Aktif Yetki": LEVEL_LABELS[s.current_level],
                                "SLA (dk)": s.sla_minutes,
                                "Kalan (dk)": s.remaining_minutes,
                                "İhlal": "EVET" if s.is_breached else "Hayır",
                                "Not": s.message,
                            }
                            for s in sla_snaps
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )
            else:
                st.success("Bekleyen SLA kalemi yok — tüm zorunlu onaylar tamamlandı veya otonom yürütüldü.")

    # ------------------------------------------------------------------
    # 3. JÜRİ & TEKNİK DEĞERLENDİRMESİ
    # ------------------------------------------------------------------
    with t_jury:
        with st.container(border=True, key="ad_card_ds_cum"):
            st.markdown("### Kümülatif Yetki (S-06 / S-07 / S-08) ve Tedarikçi Yoğunlaşması")
            conc = gov["concentration"]
            jc1, jc2, jc3 = st.columns(3)
            jc1.metric("En Yüksek Tedarikçi Payı", f"%{conc.max_supplier_share_pct:.1f}")
            hhi_band = "Yüksek (>2500)" if conc.supplier_hhi > 2500 else ("Orta (1500–2500)" if conc.supplier_hhi >= 1500 else "Düşük (<1500)")
            jc2.metric("Tedarikçi HHI", f"{conc.supplier_hhi:.0f}", hhi_band, delta_color="off")
            jc3.metric("Kümülatif Yetki İhlali", f"{len(gov['cumulative_violations'])} kural")

            if gov["cumulative_violations"]:
                st.warning(
                    "**Tetiklenen Kümülatif Yetki Kuralları:**\n"
                    + "\n".join(f"- {v['message']}" for v in gov["cumulative_violations"])
                )
            if conc.warnings:
                st.info("\n".join(f"- {w}" for w in conc.warnings))
            if conc.suppliers:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Tedarikçi": s.supplier_id,
                                "Satır Sayısı": s.line_count,
                                "Mal Bedeli ($)": s.goods_total,
                                "Sabit Nakliye (Tek Kez $)": s.fixed_shipping,
                                "Toplam Taahhüt ($)": s.total_commitment,
                                "Pay (%)": s.share_pct,
                            }
                            for s in conc.suppliers
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )

        with st.container(border=True, key="ad_card_ds_outage"):
            st.markdown("### Bu Tedarikçi Devre Dışı Kalırsa Ne Olur?")
            transit_state_lbl = "açık" if include_transit else "kapalı"
            st.caption(
                f"**{WORST_CASE_IN_TRANSIT_LABEL}** · Yoldaki sevkiyat ayarı şu an **{transit_state_lbl}**. "
                "Analiz verinin derin kopyası üzerinde çalışır; aktif planı, onayları ve denetim izini değiştirmez."
            )
            sup_list = state.get("suppliers", [])
            if sup_list:
                sup_by_id = {str(s["id"]): s for s in sup_list}
                sup_ids = list(sup_by_id.keys())
                with st.form("ds_supplier_outage_form"):
                    sel_outage_sup = st.selectbox(
                        "Kesintisi test edilecek tedarikçi",
                        sup_ids,
                        format_func=lambda sid: (
                            f"{sid} — {sup_by_id[sid].get('name', sid)} "
                            f"[{'ZATEN DEVRE DIŞI' if str(sup_by_id[sid].get('status', '')).upper() == 'DISRUPTED' else 'AKTİF'}]"
                        ),
                        key="ds_outage_sup_sel",
                    )
                    run_outage = st.form_submit_button("Kesinti Analizini Çalıştır", key="ds_outage_submit_btn")

                outage_ctx_sig = hashlib.sha256(
                    f"{state_json}|{rules_json}|{active_profile}|{bool(include_transit)}".encode("utf-8")
                ).hexdigest()
                if run_outage:
                    st.session_state["ds_outage_last_sig"] = outage_ctx_sig
                    st.session_state["ds_outage_last_sup"] = sel_outage_sup

                show_outage = (
                    st.session_state.get("ds_outage_last_sig") == outage_ctx_sig
                    and st.session_state.get("ds_outage_last_sup") in sup_by_id
                )
                if show_outage:
                    target_outage_sup = st.session_state["ds_outage_last_sup"]
                    summary = _cached_supplier_outage_summary(
                        state_json,
                        rules_json,
                        active_profile,
                        bool(include_transit),
                    )
                    if summary.highest_impact is not None:
                        st.warning(summary.summary_sentence)
                    else:
                        st.info(summary.summary_sentence)

                    imp = next(x for x in summary.impacts if x.supplier_id == target_outage_sup)
                    if imp.already_disrupted or not imp.has_orders:
                        st.info(imp.status_note)
                    else:
                        st.caption(imp.status_note)

                    oc1, oc2, oc3, oc4 = st.columns(4)
                    oc1.metric(
                        "14G Karşılanamayan Açık",
                        f"{imp.unmet_before} → {imp.unmet_after} adet",
                        f"{imp.unmet_delta:+d} adet",
                        delta_color="inverse",
                    )
                    oc2.metric(
                        "14G Tükenme Cezası",
                        f"{usd(imp.penalty_before)} → {usd(imp.penalty_after)}",
                        _delta_usd(imp.penalty_delta),
                        delta_color="inverse",
                    )
                    oc3.metric(
                        "14G Tahmini Toplam Kayıp",
                        f"{usd(imp.total_loss_before)} → {usd(imp.total_loss_after)}",
                        _delta_usd(imp.total_loss_delta),
                        delta_color="inverse",
                    )
                    oc4.metric(
                        "Tedarikçi HHI",
                        f"{imp.supplier_hhi_before:.0f} → {imp.supplier_hhi_after:.0f}",
                        f"{imp.supplier_hhi_delta:+.1f}",
                        delta_color="off",
                    )
                    st.caption(
                        f"Seçilen tedarikçi baz plan payı: **%{imp.share_pct_before:.1f}** "
                        f"({usd(imp.commitment_before)}, {imp.order_line_count_before} satır) · "
                        f"Üç plan arasında en düşük toplam kayıp: **{imp.recommended_plan_before}** → **{imp.recommended_plan_after}**."
                    )

                    if imp.has_negative_delta and imp.negative_delta_note:
                        st.warning(imp.negative_delta_note)
                    if imp.divergent_loss_and_unmet:
                        st.info(
                            "Not: Bu tedarikçinin kesintisinde 14G tahmini toplam kayıp ile "
                            "14G karşılanamayan açık farklı yönde değişmektedir."
                        )

                    if imp.no_active_alternative_components:
                        st.error(
                            "**Aktif alternatifi kalmayan parçalar:** "
                            + ", ".join(imp.no_active_alternative_components)
                        )
                    else:
                        st.success("Aktif alternatifi kalmayan parça yok.")

                    if imp.affected_components:
                        st.markdown("**Etkilenen Parçalar**")
                        st.dataframe(
                            pd.DataFrame(
                                [
                                    {
                                        "Bileşen": ac.component_id,
                                        "Kritiklik": ac.criticality,
                                        "Önceki Sipariş (adet)": ac.allocated_from_supplier_before,
                                        "Açık (Önce → Sonra)": f"{ac.unmet_before} → {ac.unmet_after}",
                                        "Açık Farkı": ac.unmet_delta,
                                        "14G Ceza Farkı ($)": ac.penalty_delta,
                                        "Yoldaki Sevkiyat İptali": "Evet" if ac.had_cancelled_in_transit else "Hayır",
                                        "Kalan Aktif Alternatifler": ", ".join(ac.remaining_active_suppliers) or "YOK",
                                    }
                                    for ac in imp.affected_components
                                ]
                            ),
                            width="stretch",
                            hide_index=True,
                        )
                    else:
                        st.caption("Bu tedarikçinin devre dışı kalmasından etkilenen parça yok (fark 0).")
            else:
                st.info("Analiz edilecek tedarikçi kaydı bulunmuyor.")
