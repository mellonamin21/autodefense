"""engine/backup_plan.py - Aktif plandaki CRITICAL sipariş satırları için salt okunur hazır B planı.

Mevcut allocate_component fonksiyonunu derin kopya üzerinde, aktif planın ağırlıklarıyla
yeniden kullanır. state, active_plan, rules ve denetim izi üzerinde hiçbir değişiklik yapmaz;
preview_partial_replan kullanmaz ve kural dosyalarını diskten yeniden okumaz.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .allocate import allocate_component
from .governance import usd

_EPS = 1e-9

STATUS_FULL = "Tam"
STATUS_PARTIAL = "Kısmi"
STATUS_NONE = "Yok"

PANEL_NOTES: tuple[str, ...] = (
    "Diğer siparişler sabit tutulur",
    "Tek tedarikçi kesintisi varsayılır",
    "Devreye alma yeni onay gerektirir",
)


@dataclass(frozen=True, slots=True)
class BackupAllocation:
    supplier_id: str
    supplier_name: str
    mode: str
    qty: int
    unit_cost: float
    arrival_days: int
    is_new_to_plan: bool
    fixed_shipping_usd: float
    extra_goods_cost_usd: float
    score: float


@dataclass(frozen=True, slots=True)
class SupplierBudgetImpact:
    dropped_supplier_id: str
    dropped_supplier_name: str
    critical_line_keys: tuple[str, ...]
    total_extra_goods_cost_usd: float
    new_backup_suppliers: tuple[str, ...]
    added_fixed_shipping_usd: float
    projected_spend_usd: float
    total_budget_usd: float
    budget_exceeded: bool
    budget_overrun_usd: float
    budget_overrun_pct: float
    budget_warning: str | None


@dataclass(frozen=True, slots=True)
class BackupLineResult:
    line_key: str
    component_id: str
    component_name: str
    dropped_supplier_id: str
    dropped_supplier_name: str
    ordered_qty: int
    dropped_unit_cost: float
    status: str
    backups: tuple[BackupAllocation, ...]
    covered_qty: int
    unmet_qty: int
    extra_goods_cost_usd: float
    new_backup_suppliers: tuple[str, ...]
    added_fixed_shipping_usd: float
    arrival_days: int | None
    min_arrival_days: int | None
    days_of_supply: float
    stockout_gap_days: float | None
    excluded_rejected_suppliers: tuple[str, ...]
    budget_exceeded: bool
    budget_overrun_usd: float
    budget_warning: str | None


@dataclass(frozen=True, slots=True)
class BackupPlanReport:
    plan_name: str
    weights: tuple[float, float, float]
    active_spend_usd: float
    total_budget_usd: float
    lines: tuple[BackupLineResult, ...]
    supplier_budget_impacts: tuple[SupplierBudgetImpact, ...]
    budget_warnings: tuple[str, ...]
    notes: tuple[str, ...]
    full_count: int
    partial_count: int
    none_count: int


def _resolve_total_budget(
    rules: Mapping[str, Any] | Any,
    state: Mapping[str, Any],
) -> float:
    """Bütçe tavanını diskten yeniden okumadan canlı rules / r_obj veya state üzerinden okur."""
    raw: Any = None
    if rules is not None:
        if hasattr(rules, "total_budget"):
            raw = getattr(rules, "total_budget")
        elif isinstance(rules, Mapping):
            if "total_budget" in rules:
                raw = rules["total_budget"]
            elif "total_emergency_budget_usd" in rules:
                raw = rules["total_emergency_budget_usd"]
        else:
            raise TypeError("rules parametresi Mapping veya total_budget özelliğine sahip bir nesne olmalıdır.")

    if raw is None:
        gov = state.get("governance_rules")
        if isinstance(gov, Mapping) and "total_emergency_budget_usd" in gov:
            raw = gov["total_emergency_budget_usd"]

    if raw is None:
        raise ValueError("Toplam acil bütçe (total_budget) rules veya state içinde bulunamadı.")

    budget = float(raw)
    if not math.isfinite(budget) or budget < 0.0:
        raise ValueError(f"Toplam acil bütçe negatif veya geçersiz olamaz: {raw}")
    return budget


def _resolve_weights(
    active_plan: Mapping[str, Any],
    rules: Mapping[str, Any] | Any,
) -> tuple[float, float, float]:
    """Aktif planın skor ağırlıklarını doğrular ve 3'lü demet olarak döndürür."""
    raw_weights = active_plan.get("weights")
    if raw_weights is None and rules is not None:
        plan_name = str(active_plan.get("name", ""))
        profiles = getattr(rules, "profiles", None)
        if profiles is None and isinstance(rules, Mapping):
            profiles = rules.get("profiles")
        if isinstance(profiles, Mapping) and plan_name in profiles:
            cfg = profiles[plan_name]
            if isinstance(cfg, Mapping):
                raw_weights = (cfg["cost"], cfg["time"], cfg["risk"])
            elif isinstance(cfg, (tuple, list)) and len(cfg) >= 1 and isinstance(cfg[0], (tuple, list)):
                raw_weights = cfg[0]

    if raw_weights is None:
        raise ValueError("Aktif plan ağırlıkları (weights) bulunamadı.")

    weights = tuple(float(w) for w in raw_weights)
    if len(weights) != 3:
        raise ValueError(f"Plan ağırlıkları 3 bileşenli olmalıdır (bulunan: {len(weights)}).")
    if any(not math.isfinite(w) or w < -_EPS for w in weights):
        raise ValueError(f"Plan ağırlıkları negatif veya geçersiz olamaz: {weights}")
    total_w = sum(weights)
    if not math.isclose(total_w, 1.0, abs_tol=1e-6):
        raise ValueError(f"Plan ağırlıklarının toplamı 1.0 olmalıdır (bulunan: {total_w:.4f}).")
    return (weights[0], weights[1], weights[2])


def _resolve_use_penalty(
    active_plan: Mapping[str, Any],
    rules: Mapping[str, Any] | Any,
) -> bool:
    """Aktif planın profil yapılandırmasına göre gecikme cezası kullanımını (use_penalty) çözer."""
    plan_name = str(active_plan.get("name", ""))
    default_pen = plan_name != "En Ekonomik"
    if rules is None:
        return default_pen
    prof_pen = getattr(rules, "profile_use_penalty", None)
    if isinstance(prof_pen, Mapping) and plan_name in prof_pen:
        return bool(prof_pen[plan_name])
    profiles = getattr(rules, "profiles", None)
    if profiles is None and isinstance(rules, Mapping):
        profiles = rules.get("profiles")
    if isinstance(profiles, Mapping) and plan_name in profiles:
        cfg = profiles[plan_name]
        if isinstance(cfg, Mapping) and "use_penalty" in cfg:
            return bool(cfg["use_penalty"])
        if isinstance(cfg, (tuple, list)) and len(cfg) >= 2 and isinstance(cfg[1], bool):
            return cfg[1]
    return default_pen


def _normalize_excluded_pairs(
    excluded_pairs: Iterable[tuple[str, str]] | None,
) -> frozenset[tuple[str, str]]:
    if not excluded_pairs:
        return frozenset()
    normalized: set[tuple[str, str]] = set()
    for pair in excluded_pairs:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ValueError(f"Reddedilen çift (bileşen, tedarikçi) 2 elemanlı olmalıdır: {pair!r}")
        normalized.add((str(pair[0]), str(pair[1])))
    return frozenset(normalized)


def _format_supplier_budget_warning(
    dropped_supplier_id: str,
    dropped_supplier_name: str,
    critical_line_keys: tuple[str, ...],
    total_extra_goods_cost_usd: float,
    new_backup_suppliers: tuple[str, ...],
    added_fixed_shipping_usd: float,
    projected_spend_usd: float,
    total_budget_usd: float,
    budget_overrun_usd: float,
    budget_overrun_pct: float,
) -> str:
    lines_txt = ", ".join(critical_line_keys)
    ship_part = (
        f"yeni sabit nakliye +{usd(added_fixed_shipping_usd)} ({', '.join(new_backup_suppliers)})"
        if new_backup_suppliers and added_fixed_shipping_usd > _EPS
        else "yeni sabit nakliye 0 $"
    )
    extra_sign = "+" if total_extra_goods_cost_usd >= -_EPS else "-"
    extra_part = f"ek mal bedeli {extra_sign}{usd(abs(total_extra_goods_cost_usd))}"
    overrun_txt = (
        f"+{usd(budget_overrun_usd)}"
        if total_budget_usd <= _EPS
        else f"+{usd(budget_overrun_usd)} (+%{budget_overrun_pct:.1f})"
    )
    return (
        f"{dropped_supplier_id} ({dropped_supplier_name}) düşerse [{lines_txt}] için "
        f"tahmini harcama {usd(projected_spend_usd)} olur ({extra_part}, {ship_part}); "
        f"güncel bütçe tavanını ({usd(total_budget_usd)}) "
        f"{overrun_txt} aşar."
    )


def build_backup_plan(
    active_plan: Mapping[str, Any],
    state: Mapping[str, Any],
    rules: Mapping[str, Any] | Any,
    *,
    excluded_pairs: Iterable[tuple[str, str]] | None = None,
) -> BackupPlanReport:
    """Aktif plandaki her CRITICAL sipariş satırı için tek tedarikçi kesintisi yedeğini hesaplar."""
    plan_copy = copy.deepcopy(dict(active_plan))
    state_copy = copy.deepcopy(dict(state))

    total_budget = _resolve_total_budget(rules, state_copy)
    weights = _resolve_weights(plan_copy, rules)
    use_penalty = _resolve_use_penalty(plan_copy, rules)
    excluded_set = _normalize_excluded_pairs(excluded_pairs)

    plan_name = str(plan_copy.get("name", ""))
    active_spend = float(plan_copy.get("spend", 0.0))
    plan_lines: list[dict[str, Any]] = list(plan_copy.get("lines") or [])

    comp_map: dict[str, dict[str, Any]] = {
        str(c["id"]): c for c in state_copy.get("components", []) if isinstance(c, Mapping)
    }
    suppliers_list: list[dict[str, Any]] = [
        s for s in state_copy.get("suppliers", []) if isinstance(s, Mapping)
    ]
    sup_map: dict[str, dict[str, Any]] = {str(s["id"]): s for s in suppliers_list}

    # Aktif planda hali hazırda siparişi bulunan tedarikçiler ve bileşen bazlı kullanılan adetler
    active_plan_suppliers: set[str] = set()
    used_by_comp_sup: dict[str, dict[str, int]] = {}
    for ln in plan_lines:
        qty = int(ln.get("qty", 0))
        if qty <= 0:
            continue
        cid = str(ln["component"])
        sid = str(ln["supplier"])
        active_plan_suppliers.add(sid)
        comp_usage = used_by_comp_sup.setdefault(cid, {})
        comp_usage[sid] = comp_usage.get(sid, 0) + qty

    raw_results: list[dict[str, Any]] = []
    for ln in plan_lines:
        qty = int(ln.get("qty", 0))
        if qty <= 0:
            continue
        cid = str(ln["component"])
        comp = comp_map.get(cid)
        if comp is None:
            continue
        if str(comp.get("criticality_level", "")).strip().upper() != "CRITICAL":
            continue

        dropped_sid = str(ln["supplier"])
        dropped_sup = sup_map.get(dropped_sid, {})
        dropped_sup_name = str(dropped_sup.get("name", dropped_sid))
        dropped_unit_cost = float(ln.get("unit_cost", 0.0))

        comp_usage = used_by_comp_sup.get(cid, {})
        cand_suppliers: list[dict[str, Any]] = []
        skipped_rejected: list[str] = []

        for sp in suppliers_list:
            cand_sid = str(sp["id"])
            if cand_sid == dropped_sid:
                continue
            if str(sp.get("status", "")).strip().upper() == "DISRUPTED":
                continue
            raw_cap = (sp.get("capabilities") or {}).get(cid)
            if not isinstance(raw_cap, Mapping):
                continue
            if (cid, cand_sid) in excluded_set:
                skipped_rejected.append(cand_sid)
                continue

            max_cap = int(raw_cap.get("max_capacity", 0))
            used_qty = comp_usage.get(cand_sid, 0)
            remaining_cap = max(0, max_cap - used_qty)
            if remaining_cap <= 0:
                continue

            sp_copy = copy.deepcopy(sp)
            sp_copy["capabilities"][cid]["max_capacity"] = remaining_cap
            cand_suppliers.append(sp_copy)

        comp_copy = copy.deepcopy(comp)
        allocs, remaining = allocate_component(
            comp_copy, qty, cand_suppliers, weights, use_penalty=use_penalty
        )

        backup_allocs: list[BackupAllocation] = []
        line_new_sups: list[str] = []
        seen_line_new_sups: set[str] = set()
        for a in allocs:
            b_sid = str(a["supplier"])
            b_sup = sup_map.get(b_sid, {})
            b_qty = int(a["qty"])
            b_unit_cost = float(a["unit_cost"])
            b_arrival = int(a["arrival"])
            is_new = b_sid not in active_plan_suppliers
            fixed_ship = float(b_sup.get("fixed_shipping_cost_usd", 0.0)) if is_new else 0.0
            if is_new and b_sid not in seen_line_new_sups:
                seen_line_new_sups.add(b_sid)
                line_new_sups.append(b_sid)

            backup_allocs.append(
                BackupAllocation(
                    supplier_id=b_sid,
                    supplier_name=str(b_sup.get("name", b_sid)),
                    mode=str(a.get("mode", b_sup.get("route_mode", ""))),
                    qty=b_qty,
                    unit_cost=b_unit_cost,
                    arrival_days=b_arrival,
                    is_new_to_plan=is_new,
                    fixed_shipping_usd=round(fixed_ship, 2),
                    extra_goods_cost_usd=round(b_qty * (b_unit_cost - dropped_unit_cost), 2),
                    score=float(a.get("score", 0.0)),
                )
            )

        covered_qty = sum(b.qty for b in backup_allocs)
        unmet_qty = int(remaining)
        if covered_qty >= qty and unmet_qty == 0:
            status = STATUS_FULL
        elif covered_qty > 0:
            status = STATUS_PARTIAL
        else:
            status = STATUS_NONE

        # Aynı adet (karşılanan adet) için ek mal bedeli
        extra_goods_cost = round(
            sum(b.qty * (b.unit_cost - dropped_unit_cost) for b in backup_allocs),
            2,
        )
        line_added_shipping = round(
            sum(float(sup_map[sid].get("fixed_shipping_cost_usd", 0.0)) for sid in line_new_sups),
            2,
        )

        daily_cons = float(comp.get("daily_consumption", 0.0))
        cur_stock = float(comp.get("current_stock", 0.0))
        dos = (cur_stock / daily_cons) if daily_cons > _EPS else float("inf")

        if backup_allocs:
            max_arrival = max(b.arrival_days for b in backup_allocs)
            min_arrival = min(b.arrival_days for b in backup_allocs)
            gap_days: float | None = 0.0 if math.isinf(dos) else round(max(0.0, max_arrival - dos), 2)
        else:
            max_arrival = None
            min_arrival = None
            gap_days = None

        raw_results.append(
            {
                "line_key": f"{cid}/{dropped_sid}",
                "component_id": cid,
                "component_name": str(comp.get("name", cid)),
                "dropped_supplier_id": dropped_sid,
                "dropped_supplier_name": dropped_sup_name,
                "ordered_qty": qty,
                "dropped_unit_cost": dropped_unit_cost,
                "status": status,
                "backups": tuple(backup_allocs),
                "covered_qty": covered_qty,
                "unmet_qty": unmet_qty,
                "extra_goods_cost_usd": extra_goods_cost,
                "new_backup_suppliers": tuple(sorted(line_new_sups)),
                "added_fixed_shipping_usd": line_added_shipping,
                "arrival_days": max_arrival,
                "min_arrival_days": min_arrival,
                "days_of_supply": round(dos, 2) if math.isfinite(dos) else dos,
                "stockout_gap_days": gap_days,
                "excluded_rejected_suppliers": tuple(sorted(set(skipped_rejected))),
            }
        )

    # Düşen tedarikçi bazında bütçe uyarısı:
    # - O tedarikçinin tüm kritik satırlarının ek mal bedeli toplanır
    # - Plana yeni giren her tedarikçinin sabit nakliyesi yalnızca BİR kez sayılır
    grouped_by_dropped: dict[str, list[dict[str, Any]]] = {}
    for item in raw_results:
        grouped_by_dropped.setdefault(item["dropped_supplier_id"], []).append(item)

    supplier_impacts: list[SupplierBudgetImpact] = []
    impact_by_sup: dict[str, SupplierBudgetImpact] = {}
    for dropped_sid, items in grouped_by_dropped.items():
        dropped_sup_name = items[0]["dropped_supplier_name"]
        crit_keys = tuple(it["line_key"] for it in items)
        has_any_backup = any(len(it["backups"]) > 0 for it in items)
        total_extra_goods = round(sum(float(it["extra_goods_cost_usd"]) for it in items), 2)

        unique_new_sups = tuple(
            sorted(
                {
                    b.supplier_id
                    for it in items
                    for b in it["backups"]
                    if b.is_new_to_plan
                }
            )
        )
        added_fixed_ship = round(
            sum(float(sup_map[sid].get("fixed_shipping_cost_usd", 0.0)) for sid in unique_new_sups),
            2,
        )
        projected_spend = round(active_spend + total_extra_goods + added_fixed_ship, 2)
        budget_exceeded = bool(has_any_backup and (projected_spend > total_budget + _EPS))
        overrun_usd = round(max(0.0, projected_spend - total_budget), 2) if budget_exceeded else 0.0
        overrun_pct = (
            round(overrun_usd / total_budget * 100.0, 2)
            if (budget_exceeded and total_budget > _EPS)
            else (float("inf") if budget_exceeded else 0.0)
        )
        warning_text = (
            _format_supplier_budget_warning(
                dropped_sid,
                dropped_sup_name,
                crit_keys,
                total_extra_goods,
                unique_new_sups,
                added_fixed_ship,
                projected_spend,
                total_budget,
                overrun_usd,
                overrun_pct,
            )
            if budget_exceeded
            else None
        )

        impact = SupplierBudgetImpact(
            dropped_supplier_id=dropped_sid,
            dropped_supplier_name=dropped_sup_name,
            critical_line_keys=crit_keys,
            total_extra_goods_cost_usd=total_extra_goods,
            new_backup_suppliers=unique_new_sups,
            added_fixed_shipping_usd=added_fixed_ship,
            projected_spend_usd=projected_spend,
            total_budget_usd=round(total_budget, 2),
            budget_exceeded=budget_exceeded,
            budget_overrun_usd=overrun_usd,
            budget_overrun_pct=overrun_pct,
            budget_warning=warning_text,
        )
        supplier_impacts.append(impact)
        impact_by_sup[dropped_sid] = impact

    final_lines: list[BackupLineResult] = []
    for it in raw_results:
        sup_imp = impact_by_sup[it["dropped_supplier_id"]]
        final_lines.append(
            BackupLineResult(
                line_key=it["line_key"],
                component_id=it["component_id"],
                component_name=it["component_name"],
                dropped_supplier_id=it["dropped_supplier_id"],
                dropped_supplier_name=it["dropped_supplier_name"],
                ordered_qty=it["ordered_qty"],
                dropped_unit_cost=it["dropped_unit_cost"],
                status=it["status"],
                backups=it["backups"],
                covered_qty=it["covered_qty"],
                unmet_qty=it["unmet_qty"],
                extra_goods_cost_usd=it["extra_goods_cost_usd"],
                new_backup_suppliers=it["new_backup_suppliers"],
                added_fixed_shipping_usd=it["added_fixed_shipping_usd"],
                arrival_days=it["arrival_days"],
                min_arrival_days=it["min_arrival_days"],
                days_of_supply=it["days_of_supply"],
                stockout_gap_days=it["stockout_gap_days"],
                excluded_rejected_suppliers=it["excluded_rejected_suppliers"],
                budget_exceeded=sup_imp.budget_exceeded,
                budget_overrun_usd=sup_imp.budget_overrun_usd,
                budget_warning=sup_imp.budget_warning,
            )
        )

    full_count = sum(1 for x in final_lines if x.status == STATUS_FULL)
    partial_count = sum(1 for x in final_lines if x.status == STATUS_PARTIAL)
    none_count = sum(1 for x in final_lines if x.status == STATUS_NONE)
    budget_warnings = tuple(
        imp.budget_warning for imp in supplier_impacts if imp.budget_warning is not None
    )

    return BackupPlanReport(
        plan_name=plan_name,
        weights=weights,
        active_spend_usd=round(active_spend, 2),
        total_budget_usd=round(total_budget, 2),
        lines=tuple(final_lines),
        supplier_budget_impacts=tuple(supplier_impacts),
        budget_warnings=budget_warnings,
        notes=PANEL_NOTES,
        full_count=full_count,
        partial_count=partial_count,
        none_count=none_count,
    )
