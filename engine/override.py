"""engine/override.py - Kapalı döngü insan override önizleme, canlı plan fark motoru ve atomik onay."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any

from .allocate import (
    allocate_component,
    compute_needs,
    pre_transit_stockout_days,
    stockout_days,
)
from .audit import AuditEntry, AuditLog
from .authority import decide
from .governance import (
    LEVEL_LABELS,
    Level,
    budget_overrun_pct,
    evaluate_plan_governance,
    usd,
)
from .kpi import Kpi, compute_kpis
from .plans import _resolve_profiles, plan_display_name
from .ybs_rules import resolve_ybs_rules

_EPS = 1e-9


@dataclass(frozen=True, slots=True)
class LineDiff:
    component_id: str
    change_type: str  # EKLENDI | KALDIRILDI | GUNCELLENDI
    before_supplier: str | None
    after_supplier: str | None
    before_quantity: int
    after_quantity: int
    before_amount: float
    after_amount: float
    before_level: Level | None
    after_level: Level | None


@dataclass(frozen=True, slots=True)
class PlanDiff:
    total_cost_before: float
    total_cost_after: float
    total_cost_delta: float
    goods_cost_before: float
    goods_cost_after: float
    goods_cost_delta: float
    fixed_shipping_before: float
    fixed_shipping_after: float
    fixed_shipping_delta: float
    critical_stockout_days_before: float
    critical_stockout_days_after: float
    critical_stockout_days_delta: float
    critical_stockout_ids_before: tuple[str, ...]
    critical_stockout_ids_after: tuple[str, ...]
    unmet_total_before: int
    unmet_total_after: int
    unmet_delta: int
    unmet_by_component_delta: dict[str, int]
    supplier_distribution_before: dict[str, float]
    supplier_distribution_after: dict[str, float]
    supplier_changes: dict[str, float]
    avg_route_risk_before: float
    avg_route_risk_after: float
    route_risk_delta: float
    budget_overrun_pct_before: float
    budget_overrun_pct_after: float
    budget_overrun_delta: float
    plan_level_before: Level
    plan_level_after: Level
    effective_level_before: Level
    effective_level_after: Level
    level_changed: bool
    newly_triggered_rules: tuple[str, ...]
    resolved_rules: tuple[str, ...]
    line_changes: tuple[LineDiff, ...]


@dataclass(frozen=True, slots=True)
class OverrideRequest:
    component_id: str
    old_supplier_id: str
    new_supplier_id: str
    actor: str
    reason: str
    new_quantity: int | None = None
    reoptimize_remaining: bool = True
    include_transit: bool = False


@dataclass(frozen=True, slots=True)
class OverridePreview:
    request: OverrideRequest
    before_snapshot: dict[str, Any]
    after_plan: dict[str, Any]
    before_gov: dict[str, Any]
    after_gov: dict[str, Any]
    diff: PlanDiff
    before_kpis: tuple[Kpi, ...]
    after_kpis: tuple[Kpi, ...]
    committed: bool = False


@dataclass(slots=True)
class PlanSession:
    """Aktif planı ve önceki snapshot geçmişini atomik yöneten oturum kabı."""

    active_plan: dict[str, Any]
    history: list[dict[str, Any]] = field(default_factory=list)


def rebuild_plan_from_lines(
    lines: list[dict[str, Any]],
    state: dict[str, Any],
    rules: dict[str, Any],
    *,
    coverage: dict[str, float] | None = None,
    include_transit: bool = False,
    plan_name: str = "Dengeli (önerilen)",
    weights: tuple[float, float, float] = (0.40, 0.30, 0.30),
    unconstrained_spend: float | None = None,
    unconstrained_penalty: float | None = None,
) -> dict[str, Any]:
    """Verilen satır listesi için HSD plan sözlüğünü (stok simülasyonu, tekil nakliye, ceza, yetki) üretir."""
    sup = {s["id"]: s for s in state["suppliers"]}
    cov = dict(coverage) if coverage else {c["id"]: c["target_coverage_days"] for c in state["components"]}
    needs = compute_needs(state, cov, include_transit)

    clean_lines: list[dict[str, Any]] = []
    goods: dict[str, float] = {}
    by_comp: dict[str, list[dict[str, Any]]] = {}
    for ln in lines:
        qty = int(ln["qty"])
        if qty <= 0:
            continue
        cid = str(ln["component"])
        sid = str(ln["supplier"])
        s = sup[sid]
        unit_cost = float(ln["unit_cost"])
        raw_arrival = float(ln.get("arrival", s["lead_time_days"]))
        arrival: int | float = int(raw_arrival) if raw_arrival.is_integer() else raw_arrival
        entry = {
            "component": cid,
            "supplier": sid,
            "status": s["status"],
            "mode": s["route_mode"],
            "qty": qty,
            "unit_cost": unit_cost,
            "arrival": arrival,
            "score": ln.get("score", 0.0),
            "p_cost": ln.get("p_cost", 0.0),
            "p_time": ln.get("p_time", 0.0),
            "p_risk": ln.get("p_risk", 0.0),
        }
        clean_lines.append(entry)
        by_comp.setdefault(cid, []).append(entry)
        goods[sid] = goods.get(sid, 0.0) + qty * unit_cost

    comps: list[dict[str, Any]] = []
    for c in state["components"]:
        cid = c["id"]
        full_cov = c["target_coverage_days"]
        allocs = by_comp.get(cid, [])
        alloc_qty = sum(a["qty"] for a in allocs)
        full_need = max(0, math.ceil(full_cov * c["daily_consumption"] - c["current_stock"]))
        t = c.get("in_transit_delayed")
        transit_in_horizon = (
            t["quantity"] if (include_transit and t and t["revised_eta_days"] <= full_cov) else 0
        )
        unmet_14d = max(0, full_need - alloc_qty - transit_in_horizon)
        sod_cov = stockout_days(c, allocs, cov.get(cid, full_cov), include_transit)
        sod_14d = stockout_days(c, allocs, full_cov, include_transit)
        pre_sod = pre_transit_stockout_days(c, allocs, full_cov, include_transit)
        pen_14d = sod_14d * float(c.get("daily_stockout_penalty_usd", 0.0))
        comps.append(
            {
                "id": cid,
                "criticality": c["criticality_level"],
                "target_days": full_cov,
                "coverage": cov.get(cid, full_cov),
                "need_14d": full_need,
                "need": needs.get(cid, full_need),
                "allocated": alloc_qty,
                "unmet": unmet_14d,
                "stockout_days": round(sod_14d, 2),
                "coverage_stockout_days": round(sod_cov, 2),
                "pre_transit_stockout_days": round(pre_sod, 2),
                "penalty": pen_14d,
            }
        )

    ship = {sid: float(sup[sid]["fixed_shipping_cost_usd"]) for sid in goods}
    sup_spend = {sid: goods[sid] + ship[sid] for sid in goods}
    spend = sum(sup_spend.values())
    risk = (
        sum(sup_spend[sid] * sup[sid]["route_disruption_risk"] for sid in sup_spend) / spend
        if spend > _EPS
        else 0.0
    )
    critical_issue = any(
        x["criticality"] == "CRITICAL" and (x["stockout_days"] > _EPS or x["unmet"] > 0)
        for x in comps
    )

    orders = []
    for ln in clean_lines:
        sid = ln["supplier"]
        g = ln["qty"] * ln["unit_cost"]
        share = ship[sid] * g / goods[sid] if goods[sid] > _EPS else 0.0
        orders.append(
            {
                "supplier": sid,
                "component": ln["component"],
                "spend": g + share,
                "risk": sup[sid]["route_disruption_risk"],
                "status": sup[sid]["status"],
                "components": [ln["component"]],
            }
        )

    r_obj = resolve_ybs_rules(rules, state)
    total_budget = r_obj.total_budget
    penalty_total = sum(x["penalty"] for x in comps)
    plan = {
        "name": plan_name,
        "display_name": plan_display_name(plan_name),
        "weights": weights,
        "lines": clean_lines,
        "components": comps,
        "orders": orders,
        "goods": sum(goods.values()),
        "shipping": sum(ship.values()),
        "spend": spend,
        "penalty_total": penalty_total,
        "total_loss": spend + penalty_total,
        "pre_transit_stockout_total": round(sum(x["pre_transit_stockout_days"] for x in comps), 2),
        "risk": risk,
        "max_arrival": max((a["arrival"] for a in clean_lines), default=0),
        "unmet_total": sum(x["unmet"] for x in comps),
        "critical_issue": critical_issue,
        "total_coverage_days": sum(cov.values()),
        "total_target_days": sum(c["target_coverage_days"] for c in state["components"]),
        "budget_exceeded": spend > total_budget + _EPS,
        "unconstrained_spend": float(spend if unconstrained_spend is None else unconstrained_spend),
        "unconstrained_penalty": float(
            sum(x["penalty"] for x in comps) if unconstrained_penalty is None else unconstrained_penalty
        ),
        "coverage": cov,
        "reductions": [
            f'{c["id"]}: {c["target_coverage_days"]} → {cov[c["id"]]} gün'
            for c in state["components"]
            if cov.get(c["id"], c["target_coverage_days"]) < c["target_coverage_days"]
        ],
        "overrun_pct": budget_overrun_pct(spend, total_budget),
    }
    plan["authority"] = decide(plan, r_obj.to_decide_rules())
    return plan


def _collect_rules(gov: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for reason in gov.get("plan_reasons", []):
        if not reason.startswith("P-00:"):
            out.add(f"PLAN: {reason}")
    for item in gov.get("lines", []):
        for reason in item.get("cumulative_reasons", item.get("reasons", [])):
            if not reason.startswith("S-00:"):
                out.add(f"{item['key']}: {reason}")
    return out


def diff_plans(
    before_plan: dict[str, Any],
    after_plan: dict[str, Any],
    state: dict[str, Any],
    rules: dict[str, Any],
    *,
    before_gov: dict[str, Any] | None = None,
    after_gov: dict[str, Any] | None = None,
) -> PlanDiff:
    """Eski ve yeni plan arasındaki maliyet, nakliye, stok, risk, tedarikçi ve yetki farklarını hesaplar."""
    r = resolve_ybs_rules(rules, state)
    g_before = before_gov if before_gov is not None else evaluate_plan_governance(before_plan, state, r)
    g_after = after_gov if after_gov is not None else evaluate_plan_governance(after_plan, state, r)

    crit_days_before = round(
        sum(float(c.get("stockout_days", 0.0)) for c in before_plan.get("components", []) if str(c.get("criticality", "")).upper() == "CRITICAL"),
        2,
    )
    crit_days_after = round(
        sum(float(c.get("stockout_days", 0.0)) for c in after_plan.get("components", []) if str(c.get("criticality", "")).upper() == "CRITICAL"),
        2,
    )

    unmet_b_map = {c["id"]: int(c.get("unmet", 0)) for c in before_plan.get("components", [])}
    unmet_a_map = {c["id"]: int(c.get("unmet", 0)) for c in after_plan.get("components", [])}
    unmet_comp_delta = {
        cid: unmet_a_map.get(cid, 0) - unmet_b_map.get(cid, 0)
        for cid in sorted(set(unmet_b_map) | set(unmet_a_map))
        if unmet_a_map.get(cid, 0) != unmet_b_map.get(cid, 0)
    }

    dist_b: dict[str, float] = {}
    for item in g_before["lines"]:
        dist_b[item["supplier"]] = round(dist_b.get(item["supplier"], 0.0) + item["amount"], 2)
    dist_a: dict[str, float] = {}
    for item in g_after["lines"]:
        dist_a[item["supplier"]] = round(dist_a.get(item["supplier"], 0.0) + item["amount"], 2)
    sup_changes = {
        sid: round(dist_a.get(sid, 0.0) - dist_b.get(sid, 0.0), 2)
        for sid in sorted(set(dist_b) | set(dist_a))
        if abs(dist_a.get(sid, 0.0) - dist_b.get(sid, 0.0)) > _EPS
    }

    r_before = _collect_rules(g_before)
    r_after = _collect_rules(g_after)

    b_lines = {x["key"]: x for x in g_before["lines"]}
    a_lines = {x["key"]: x for x in g_after["lines"]}
    line_changes: list[LineDiff] = []
    for key in sorted(set(b_lines) | set(a_lines)):
        bl, al = b_lines.get(key), a_lines.get(key)
        if bl is None and al is not None:
            line_changes.append(
                LineDiff(al["component"], "EKLENDI", None, al["supplier"], 0, al["qty"], 0.0, al["amount"], None, al["cumulative_level"])
            )
        elif bl is not None and al is None:
            line_changes.append(
                LineDiff(bl["component"], "KALDIRILDI", bl["supplier"], None, bl["qty"], 0, bl["amount"], 0.0, bl["cumulative_level"], None)
            )
        elif bl is not None and al is not None:
            if bl["qty"] != al["qty"] or abs(bl["amount"] - al["amount"]) > _EPS or bl["cumulative_level"] != al["cumulative_level"]:
                line_changes.append(
                    LineDiff(
                        al["component"],
                        "GUNCELLENDI",
                        bl["supplier"],
                        al["supplier"],
                        bl["qty"],
                        al["qty"],
                        bl["amount"],
                        al["amount"],
                        bl["cumulative_level"],
                        al["cumulative_level"],
                    )
                )

    eff_b = g_before["cumulative_effective_level"]
    eff_a = g_after["cumulative_effective_level"]
    over_b = float(g_before["budget_overrun_pct"])
    over_a = float(g_after["budget_overrun_pct"])
    if math.isinf(over_a) and math.isinf(over_b):
        over_delta = 0.0
    else:
        over_delta = over_a - over_b

    return PlanDiff(
        total_cost_before=round(float(before_plan.get("spend", 0.0)), 2),
        total_cost_after=round(float(after_plan.get("spend", 0.0)), 2),
        total_cost_delta=round(float(after_plan.get("spend", 0.0)) - float(before_plan.get("spend", 0.0)), 2),
        goods_cost_before=round(float(before_plan.get("goods", 0.0)), 2),
        goods_cost_after=round(float(after_plan.get("goods", 0.0)), 2),
        goods_cost_delta=round(float(after_plan.get("goods", 0.0)) - float(before_plan.get("goods", 0.0)), 2),
        fixed_shipping_before=round(float(before_plan.get("shipping", 0.0)), 2),
        fixed_shipping_after=round(float(after_plan.get("shipping", 0.0)), 2),
        fixed_shipping_delta=round(float(after_plan.get("shipping", 0.0)) - float(before_plan.get("shipping", 0.0)), 2),
        critical_stockout_days_before=crit_days_before,
        critical_stockout_days_after=crit_days_after,
        critical_stockout_days_delta=round(crit_days_after - crit_days_before, 2),
        critical_stockout_ids_before=tuple(g_before["critical_stockout_ids"]),
        critical_stockout_ids_after=tuple(g_after["critical_stockout_ids"]),
        unmet_total_before=int(before_plan.get("unmet_total", 0)),
        unmet_total_after=int(after_plan.get("unmet_total", 0)),
        unmet_delta=int(after_plan.get("unmet_total", 0)) - int(before_plan.get("unmet_total", 0)),
        unmet_by_component_delta=unmet_comp_delta,
        supplier_distribution_before=dist_b,
        supplier_distribution_after=dist_a,
        supplier_changes=sup_changes,
        avg_route_risk_before=round(float(before_plan.get("risk", 0.0)), 4),
        avg_route_risk_after=round(float(after_plan.get("risk", 0.0)), 4),
        route_risk_delta=round(float(after_plan.get("risk", 0.0)) - float(before_plan.get("risk", 0.0)), 4),
        budget_overrun_pct_before=round(over_b, 2) if math.isfinite(over_b) else over_b,
        budget_overrun_pct_after=round(over_a, 2) if math.isfinite(over_a) else over_a,
        budget_overrun_delta=round(over_delta, 2) if math.isfinite(over_delta) else over_delta,
        plan_level_before=g_before["plan_level"],
        plan_level_after=g_after["plan_level"],
        effective_level_before=eff_b,
        effective_level_after=eff_a,
        level_changed=(eff_b != eff_a or g_before["plan_level"] != g_after["plan_level"]),
        newly_triggered_rules=tuple(sorted(r_after - r_before)),
        resolved_rules=tuple(sorted(r_before - r_after)),
        line_changes=tuple(line_changes),
    )


def preview_override(
    active_plan: dict[str, Any],
    state: dict[str, Any],
    rules: dict[str, Any],
    request: OverrideRequest,
    *,
    audit_log: AuditLog | None = None,
) -> OverridePreview:
    """Aktif planı DEĞİŞTİRMEDEN override etkisini geçici plan üzerinde hesaplar."""
    snapshot = copy.deepcopy(active_plan)
    r = resolve_ybs_rules(rules, state)

    target_line = next(
        (
            l
            for l in snapshot.get("lines", [])
            if l["component"] == request.component_id and l["supplier"] == request.old_supplier_id
        ),
        None,
    )
    if target_line is None:
        raise ValueError(
            f"Override edilecek satır aktif planda bulunamadı: {request.component_id}/{request.old_supplier_id}"
        )

    sup_map = {s["id"]: s for s in state.get("suppliers", [])}
    new_sup = sup_map.get(request.new_supplier_id)
    if new_sup is None:
        raise ValueError(f"Hedef tedarikçi bulunamadı: {request.new_supplier_id}")
    cap = (new_sup.get("capabilities") or {}).get(request.component_id)
    if not cap:
        raise ValueError(
            f"{request.new_supplier_id} tedarikçisi {request.component_id} bileşenini sağlamıyor."
        )

    desired_qty = int(target_line["qty"]) if request.new_quantity is None else int(request.new_quantity)
    if desired_qty < 0:
        raise ValueError(f"Override miktarı negatif olamaz: {desired_qty}")
    max_cap = int(cap.get("max_capacity", 0))
    if desired_qty > max_cap:
        raise ValueError(
            f"İstenen miktar ({desired_qty}), {request.new_supplier_id} kapasitesini ({max_cap}) aşıyor."
        )

    # Yeni satır listesini geçici kopya üzerinde oluştur
    new_lines: list[dict[str, Any]] = []
    merged_into_existing = False
    for ln in snapshot.get("lines", []):
        if ln["component"] == request.component_id and ln["supplier"] == request.old_supplier_id:
            continue
        if ln["component"] == request.component_id and ln["supplier"] == request.new_supplier_id:
            combined_qty = int(ln["qty"]) + desired_qty
            if combined_qty > max_cap:
                raise ValueError(
                    f"{request.new_supplier_id}/{request.component_id} toplam miktarı ({combined_qty}) "
                    f"kapasiteyi ({max_cap}) aşıyor."
                )
            updated = dict(ln)
            updated["qty"] = combined_qty
            new_lines.append(updated)
            merged_into_existing = True
        else:
            new_lines.append(dict(ln))

    if desired_qty > 0 and not merged_into_existing:
        new_lines.append(
            {
                "component": request.component_id,
                "supplier": request.new_supplier_id,
                "status": new_sup["status"],
                "mode": new_sup["route_mode"],
                "qty": desired_qty,
                "unit_cost": float(cap["unit_cost"]),
                "arrival": int(new_sup["lead_time_days"]) if float(new_sup["lead_time_days"]).is_integer() else float(new_sup["lead_time_days"]),
                "score": 0.0,
                "p_cost": 0.0,
                "p_time": 0.0,
                "p_risk": 0.0,
            }
        )

    # Kalan ihtiyaç varsa ve reoptimize_remaining=True ise, değiştirilen bileşenin açığını diğer aktif tedarikçilere dağıt
    if request.reoptimize_remaining:
        comp_obj = next(c for c in state["components"] if c["id"] == request.component_id)
        cov_map = snapshot.get("coverage") or {c["id"]: c["target_coverage_days"] for c in state["components"]}
        need_target = compute_needs(state, cov_map, request.include_transit)[request.component_id]
        already = sum(int(l["qty"]) for l in new_lines if l["component"] == request.component_id)
        shortfall = max(0, need_target - already)
        if shortfall > 0:
            used_qty_by_sup: dict[str, int] = {}
            for ln in new_lines:
                if ln["component"] == request.component_id:
                    used_qty_by_sup[ln["supplier"]] = used_qty_by_sup.get(ln["supplier"], 0) + int(ln["qty"])
            avail_sups = []
            for s in state["suppliers"]:
                sid = s["id"]
                if sid == request.old_supplier_id:
                    continue
                cap_c = (s.get("capabilities") or {}).get(request.component_id)
                if not cap_c:
                    continue
                rem_cap = max(0, int(cap_c.get("max_capacity", 0)) - used_qty_by_sup.get(sid, 0))
                if rem_cap <= 0:
                    continue
                s_copy = copy.deepcopy(s)
                s_copy["capabilities"][request.component_id]["max_capacity"] = rem_cap
                avail_sups.append(s_copy)
            profiles = _resolve_profiles(rules)
            plan_name = snapshot.get("name", "Dengeli (önerilen)")
            prof_w, use_pen = profiles.get(
                plan_name, (tuple(snapshot.get("weights", (0.40, 0.30, 0.30))), plan_name != "En Ekonomik")
            )
            weights = tuple(snapshot.get("weights", prof_w))
            extra_allocs, _ = allocate_component(comp_obj, shortfall, avail_sups, weights, use_penalty=use_pen)
            for a in extra_allocs:
                existing = next(
                    (ln for ln in new_lines if ln["component"] == request.component_id and ln["supplier"] == a["supplier"]),
                    None,
                )
                if existing is not None:
                    existing["qty"] = int(existing["qty"]) + int(a["qty"])
                else:
                    new_lines.append({"component": request.component_id, **a})

    after_plan = rebuild_plan_from_lines(
        new_lines,
        state,
        rules,
        coverage=snapshot.get("coverage"),
        include_transit=request.include_transit,
        plan_name=snapshot.get("name", "Dengeli (önerilen)"),
        weights=tuple(snapshot.get("weights", (0.40, 0.30, 0.30))),
        unconstrained_spend=snapshot.get("unconstrained_spend"),
        unconstrained_penalty=snapshot.get("unconstrained_penalty"),
    )

    before_gov = evaluate_plan_governance(snapshot, state, r)
    after_gov = evaluate_plan_governance(after_plan, state, r)
    plan_diff = diff_plans(snapshot, after_plan, state, rules, before_gov=before_gov, after_gov=after_gov)

    temp_log = copy.deepcopy(audit_log) if audit_log is not None else AuditLog(
        requires_reason=r.override_requires_reason,
        revert_window_min=r.revert_window_min,
    )
    before_kpis = tuple(compute_kpis(snapshot, state, temp_log, r, gov_result=before_gov))
    after_kpis = tuple(compute_kpis(after_plan, state, temp_log, r, gov_result=after_gov))

    return OverridePreview(
        request=request,
        before_snapshot=snapshot,
        after_plan=after_plan,
        before_gov=before_gov,
        after_gov=after_gov,
        diff=plan_diff,
        before_kpis=before_kpis,
        after_kpis=after_kpis,
        committed=False,
    )


def _plan_sig(plan: dict[str, Any]) -> tuple[Any, ...]:
    return (
        plan.get("name"),
        round(float(plan.get("spend", 0.0)), 2),
        tuple(
            sorted(
                (l["component"], l["supplier"], int(l["qty"]), round(float(l["unit_cost"]), 4))
                for l in plan.get("lines", [])
            )
        ),
    )


def commit_override(
    session: PlanSession,
    preview: OverridePreview,
    state: dict[str, Any],
    rules: dict[str, Any],
    audit_log: AuditLog,
) -> tuple[OverridePreview, AuditEntry, list[Kpi]]:
    """Önizlenen override'ı atomik olarak uygular, denetim izine yazar ve KPI'ları günceller."""
    r = resolve_ybs_rules(rules, state)
    req = preview.request
    if r.override_requires_reason and not req.reason.strip():
        raise ValueError("Override için gerekçe zorunludur.")
    if _plan_sig(session.active_plan) != _plan_sig(preview.before_snapshot):
        raise ValueError("Aktif plan önizlemeden sonra değişti; lütfen önizlemeyi yenileyin.")

    backup_plan = copy.deepcopy(session.active_plan)
    backup_hist_len = len(session.history)
    backup_entries_len = len(audit_log.entries)

    try:
        cur_before_gov = evaluate_plan_governance(preview.before_snapshot, state, r)
        candidate_plan = copy.deepcopy(preview.after_plan)
        candidate_plan["authority"] = decide(candidate_plan, r.to_decide_rules())
        updated_gov = evaluate_plan_governance(candidate_plan, state, r)
        d = diff_plans(
            preview.before_snapshot,
            candidate_plan,
            state,
            r,
            before_gov=cur_before_gov,
            after_gov=updated_gov,
        )
        detail = (
            f"{req.component_id}: {req.old_supplier_id} -> {req.new_supplier_id}"
            f"{f' (miktar: {req.new_quantity})' if req.new_quantity is not None else ''} | "
            f"Toplam: {usd(d.total_cost_before)} -> {usd(d.total_cost_after)} ({d.total_cost_delta:+,.0f} $) | "
            f"Nakliye: {usd(d.fixed_shipping_before)} -> {usd(d.fixed_shipping_after)} | "
            f"Kritik stoksuz gün: {d.critical_stockout_days_before:.1f} -> {d.critical_stockout_days_after:.1f} | "
            f"Yetki: {LEVEL_LABELS[d.effective_level_before]} -> {LEVEL_LABELS[d.effective_level_after]}"
        )
        required_level = max(d.effective_level_before, d.effective_level_after)
        entry = audit_log.override(
            target=f"{req.component_id}/{req.new_supplier_id}",
            actor=req.actor,
            level=required_level,
            detail=detail,
            reason=req.reason,
        )
        session.history.append(backup_plan)
        session.active_plan = candidate_plan
        updated_kpis = compute_kpis(session.active_plan, state, audit_log, r, gov_result=updated_gov)
    except Exception:
        session.active_plan = backup_plan
        del session.history[backup_hist_len:]
        del audit_log.entries[backup_entries_len:]
        raise

    committed = OverridePreview(
        request=preview.request,
        before_snapshot=preview.before_snapshot,
        after_plan=session.active_plan,
        before_gov=cur_before_gov,
        after_gov=updated_gov,
        diff=d,
        before_kpis=preview.before_kpis,
        after_kpis=tuple(updated_kpis),
        committed=True,
    )
    return committed, entry, updated_kpis
