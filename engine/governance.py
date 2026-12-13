"""engine/governance.py - İki katmanlı YBS yetki matrisi (Satır + Plan Kapısı).

HSD motorunun ürettiği plan sözlüğüyle doğrudan uyumludur; arayüzden bağımsızdır.

Satır Kuralları:
- S-00: Tutar <= otonom limit, rota riski <= otonom risk ve kritik tükenme yok (Seviye 0)
- S-03: otonom limit < tutar <= yönetici limiti (Seviye 1 - Yönetici)
- S-04: otonom risk < rota riski <= yönetici riski (Seviye 1 - Yönetici)
- S-05: CRITICAL bileşende stok tükenmesi > 0 (Seviye 1 - Yönetici)
- S-01: tutar > yönetici limiti (Seviye 2 - Kriz Masası)
- S-02: rota riski > yönetici risk eşiği 0.55 (Seviye 2 - Kriz Masası)

Plan Kapısı Kuralları:
- P-00: Toplam maliyet bütçe içinde ve kritik sorun yok (Seviye 0)
- P-03: Bütçe aşımı %0 - %max_overrun_pct bandında (Seviye 1 - Yönetici)
- P-04: Bütçe tavanı nedeniyle CRITICAL bileşenin kapsaması kısıldı (Seviye 1 - Yönetici)
- P-01: Bütçe aşımı > %max_overrun_pct (Seviye 2 - Kriz Masası)
- P-02: CRITICAL bileşende 14 günlük hedefte tükenme veya karşılanamayan miktar (Seviye 2 - Kriz Masası)
- P-05: Plan toplamı > yönetici limiti (Seviye 2 - Kriz Masası)

Alarm Kuralı:
- R-06: Stok ömrü <= critical_dos (KRİTİK), < warning_dos (UYARI), aksi (NORMAL)
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
from enum import IntEnum
from typing import Any

from .ybs_rules import YbsRules, resolve_ybs_rules

_EPS = 1e-9


@dataclass(frozen=True, slots=True)
class SupplierConcentration:
    supplier_id: str
    line_count: int
    goods_total: float
    fixed_shipping: float
    total_commitment: float
    share_pct: float
    is_split: bool


@dataclass(frozen=True, slots=True)
class ComponentConcentration:
    component_id: str
    line_count: int
    goods_total: float
    total_commitment: float
    share_pct: float
    is_split: bool


@dataclass(frozen=True, slots=True)
class ConcentrationReport:
    suppliers: tuple[SupplierConcentration, ...]
    components: tuple[ComponentConcentration, ...]
    max_supplier_share_pct: float
    supplier_hhi: float
    max_component_share_pct: float
    split_supplier_ids: tuple[str, ...]
    split_component_ids: tuple[str, ...]
    warnings: tuple[str, ...]


class Level(IntEnum):
    AUTO = 0
    MANAGER = 1
    CRISIS = 2


LEVEL_LABELS: dict[Level, str] = {
    Level.AUTO: "Seviye 0 — Otonom",
    Level.MANAGER: "Seviye 1 — Yönetici Onayı",
    Level.CRISIS: "Seviye 2 — Kriz Masası",
}

LEVEL_OWNERS: dict[Level, str] = {
    Level.AUTO: "Sistem (otonom, denetim izi ile)",
    Level.MANAGER: "Tedarik / Operasyon Yöneticisi",
    Level.CRISIS: "Kriz Masası / Üst Komuta",
}


def usd(amount: float) -> str:
    """Tutarı Türkçe binlik ayıracıyla biçimlendirir (ör. 41.300 $)."""
    return f"{amount:,.0f}".replace(",", ".") + " $"


def component_status(days_of_supply: float, rules: YbsRules | dict[str, Any] | None = None) -> str:
    """R-06: Stok ömrüne göre bileşen alarm durumunu döndürür."""
    if math.isnan(days_of_supply):
        raise ValueError("Stok ömrü geçerli bir sayı olmalıdır (NaN).")
    if days_of_supply < 0:
        raise ValueError(f"Stok ömrü negatif olamaz: {days_of_supply}")
    r = resolve_ybs_rules(rules)
    if days_of_supply <= r.critical_dos + _EPS:
        return "KRİTİK"
    if days_of_supply < r.warning_dos - _EPS:
        return "UYARI"
    return "NORMAL"


def budget_overrun_pct(spend: float, total_budget: float) -> float:
    """Plan harcamasının acil bütçe tavanını aşma yüzdesini döndürür (aşım yoksa 0.0)."""
    if spend <= total_budget + _EPS:
        return 0.0
    if total_budget <= _EPS:
        return float("inf")
    return (spend - total_budget) / total_budget * 100.0


def evaluate_order_line(
    line: dict[str, Any],
    state: dict[str, Any],
    rules: YbsRules | dict[str, Any] | None = None,
    stockout_days: float | None = None,
    shipping_share: float = 0.0,
    *,
    sup_map: dict[str, dict[str, Any]] | None = None,
    comp_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Tek bir sipariş satırını S-00..S-05 kurallarına göre değerlendirir.

    Not: HSD motorundan gelen orantılı sabit nakliye payı (`spend` veya `shipping_share`)
    varsa satır toplam tutarına dahil edilir; böylece üst tablo ile YBS tablosu birebir
    aynı tutarı gösterir.
    """
    r = resolve_ybs_rules(rules, state)

    comp_id = str(line["component"])
    sup_id = str(line["supplier"])
    qty = int(line["qty"])
    unit_cost = float(line["unit_cost"])
    if qty < 0 or unit_cost < 0:
        raise ValueError(f"Miktar veya birim maliyet negatif olamaz: {comp_id}/{sup_id}")
    goods_amount = qty * unit_cost
    if "spend" in line:
        amount = float(line["spend"])
        if not math.isfinite(amount) or amount < 0:
            raise ValueError(f"Satır tutarı negatif veya geçersiz olamaz: {comp_id}/{sup_id} ({amount})")
        ship_part = max(0.0, amount - goods_amount)
    else:
        ship_part = float(line.get("shipping_share", shipping_share))
        if not math.isfinite(ship_part) or ship_part < 0:
            raise ValueError(f"Nakliye payı negatif olamaz: {ship_part}")
        amount = goods_amount + ship_part

    if sup_map is None:
        sup_map = {s["id"]: s for s in state.get("suppliers", [])}
    if comp_map is None:
        comp_map = {c["id"]: c for c in state.get("components", [])}

    if "route_risk" in line:
        route_risk = float(line["route_risk"])
    elif sup_id in sup_map:
        route_risk = float(sup_map[sup_id]["route_disruption_risk"])
    else:
        raise KeyError(f"Tedarikçi bulunamadı: {sup_id}")

    if not 0.0 <= route_risk <= 1.0:
        raise ValueError(f"Rota riski 0..1 aralığında olmalı: {route_risk}")

    if "criticality" in line:
        criticality = str(line["criticality"]).strip().upper()
    elif comp_id in comp_map:
        criticality = str(comp_map[comp_id]["criticality_level"]).strip().upper()
    else:
        criticality = "MEDIUM"

    sod = float(line.get("stockout_days", 0.0) if stockout_days is None else stockout_days)
    if sod < 0:
        raise ValueError(f"Stoksuz gün sayısı negatif olamaz: {sod}")

    hits: list[tuple[Level, str]] = []
    if amount > r.manager_limit + _EPS:
        hits.append(
            (Level.CRISIS, f"S-01: tutar {usd(amount)} > yönetici limiti {usd(r.manager_limit)}")
        )
    elif amount > r.auto_limit + _EPS:
        hits.append(
            (Level.MANAGER, f"S-03: tutar {usd(amount)} > otonom limit {usd(r.auto_limit)}")
        )

    if route_risk > r.max_risk_manager + _EPS:
        hits.append(
            (
                Level.CRISIS,
                f"S-02: rota riski {route_risk:.2f} > yüksek risk eşiği {r.max_risk_manager:.2f}",
            )
        )
    elif route_risk > r.max_risk_auto + _EPS:
        hits.append(
            (
                Level.MANAGER,
                f"S-04: rota riski {route_risk:.2f} > otonom risk eşiği {r.max_risk_auto:.2f}",
            )
        )

    if criticality == "CRITICAL" and sod > _EPS:
        hits.append(
            (Level.MANAGER, f"S-05: kritik bileşen {sod:.1f} gün stoksuz kalıyor")
        )

    sup_status = str(line.get("status") or (sup_map.get(sup_id) or {}).get("status", "ACTIVE")).strip().upper()
    if sup_status == "DISRUPTED":
        hits.append(
            (Level.MANAGER, f"S-04: kesintideki (DISRUPTED) tedarikçi ({sup_id}) manuel yönlendirme gerektirir")
        )

    if hits:
        level = max(h[0] for h in hits)
        reasons = [h[1] for h in hits]
    else:
        level = Level.AUTO
        reasons = [
            f"S-00: tutar {usd(amount)} <= {usd(r.auto_limit)} ve "
            f"risk {route_risk:.2f} <= {r.max_risk_auto:.2f}"
        ]

    return {
        "key": f"{comp_id}/{sup_id}",
        "component": comp_id,
        "supplier": sup_id,
        "qty": qty,
        "unit_cost": unit_cost,
        "goods_amount": goods_amount,
        "shipping_share": ship_part,
        "amount": amount,
        "route_risk": route_risk,
        "criticality": criticality,
        "stockout_days": sod,
        "level": level,
        "label": LEVEL_LABELS[level],
        "owner": LEVEL_OWNERS[level],
        "sla_min": r.sla_for(level),
        "reasons": reasons,
    }


def evaluate_plan_governance(
    plan: dict[str, Any],
    state: dict[str, Any],
    rules: YbsRules | dict[str, Any] | None = None,
) -> dict[str, Any]:
    """HSD plan sözlüğünü hem satır bazında hem plan kapısı düzeyinde değerlendirir."""
    r = resolve_ybs_rules(rules, state)

    comp_results = {c["id"]: c for c in plan.get("components", [])}
    comp_defs = {c["id"]: c for c in state.get("components", [])}
    sup_map = {s["id"]: s for s in state.get("suppliers", [])}
    order_spend = {
        (o.get("component"), o.get("supplier")): float(o["spend"])
        for o in plan.get("orders", [])
        if o.get("component") and o.get("supplier") and "spend" in o
    }

    evaluated_lines: list[dict[str, Any]] = []
    queue: dict[Level, list[dict[str, Any]]] = {lvl: [] for lvl in Level}
    for raw_line in plan.get("lines", []):
        cid = raw_line["component"]
        sid = raw_line["supplier"]
        comp_info = comp_results.get(cid, {})
        # Satır kuralı S-05 teslimat gecikmesi kaynaklı tükenmeyi (kapsama içi) kullanır;
        # 14 günlük bütçe kısıntısı kaynaklı tükenme Plan Kapısı P-02 ve KPI'da raporlanır.
        sod = float(
            comp_info.get(
                "coverage_stockout_days",
                comp_info.get("stockout_days", raw_line.get("stockout_days", 0.0)),
            )
        )
        line_input = dict(raw_line)
        if "spend" not in line_input and (cid, sid) in order_spend:
            line_input["spend"] = order_spend[(cid, sid)]
        res = evaluate_order_line(
            line_input, state, r, stockout_days=sod, sup_map=sup_map, comp_map=comp_defs
        )
        evaluated_lines.append(res)
        queue[res["level"]].append(res)

    spend = float(plan.get("spend", sum(x["amount"] for x in evaluated_lines)))
    over = budget_overrun_pct(spend, r.total_budget)

    critical_stockout_ids: list[str] = []
    for c in plan.get("components", []):
        if str(c.get("criticality", "")).upper() == "CRITICAL" and (
            float(c.get("stockout_days", 0.0)) > _EPS or int(c.get("unmet", 0)) > 0
        ):
            critical_stockout_ids.append(c["id"])
    critical_stockout_ids = list(dict.fromkeys(critical_stockout_ids))

    coverage = plan.get("coverage") or {}
    trimmed_critical_ids: list[str] = []
    for cid, cdef in comp_defs.items():
        if str(cdef.get("criticality_level", "")).upper() == "CRITICAL":
            if cid in coverage and float(coverage[cid]) < float(cdef["target_coverage_days"]) - _EPS:
                trimmed_critical_ids.append(cid)
    trimmed_critical_ids = list(dict.fromkeys(trimmed_critical_ids))

    hits: list[tuple[Level, str]] = []
    if over > r.max_overrun_pct + _EPS:
        if math.isinf(over):
            msg = (
                f"P-01: bütçe 0 $ (tavan aşımı), plan maliyeti {usd(spend)} "
                f"(izin verilen aşım %{r.max_overrun_pct:g})"
            )
        else:
            msg = (
                f"P-01: bütçe aşımı %{over:.1f} > %{r.max_overrun_pct:g} "
                f"({usd(spend)} / {usd(r.total_budget)})"
            )
        hits.append((Level.CRISIS, msg))
    elif over > _EPS:
        msg = f"P-03: bütçe aşımı %{over:.1f} (0 - %{r.max_overrun_pct:g} bandı)"
        hits.append((Level.MANAGER, msg))

    if spend > r.manager_limit + _EPS:
        hits.append(
            (
                Level.CRISIS,
                f"P-05: plan toplamı {usd(spend)} > yönetici limiti {usd(r.manager_limit)}",
            )
        )

    if critical_stockout_ids:
        hits.append(
            (
                Level.CRISIS,
                f"P-02: kritik bileşende 14 günlük hedefte tükenme/eksik ({', '.join(critical_stockout_ids)})",
            )
        )

    if trimmed_critical_ids:
        hits.append(
            (
                Level.MANAGER,
                f"P-04: bütçe tavanı nedeniyle kritik kapsama kısıldı ({', '.join(trimmed_critical_ids)})",
            )
        )

    if hits:
        plan_level = max(h[0] for h in hits)
        plan_reasons = [h[1] for h in hits]
    else:
        plan_level = Level.AUTO
        plan_reasons = [f"P-00: toplam {usd(spend)} bütçe içinde, kritik tükenme yok"]

    effective = max((plan_level, *(item["level"] for item in evaluated_lines)))
    auto_lines_total = sum(item["amount"] for item in queue[Level.AUTO])
    auto_total_allowed = (not r.enforce_total_auto_cumulative) or (auto_lines_total <= r.auto_limit + _EPS)

    # Kümülatif yetki analizi (S-06 aynı tedarikçi, S-07 aynı bileşen, S-08 kümülatif otonom)
    by_supplier: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_component: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in evaluated_lines:
        item["cumulative_level"] = item["level"]
        item["cumulative_reasons"] = list(item["reasons"])
        by_supplier[item["supplier"]].append(item)
        by_component[item["component"]].append(item)

    cumulative_violations: list[dict[str, Any]] = []

    def _raise_cum(item: dict[str, Any], new_lvl: Level, msg: str) -> None:
        if new_lvl > Level.AUTO:
            item["cumulative_reasons"] = [
                x for x in item["cumulative_reasons"] if not x.startswith("S-00:")
            ]
        if msg not in item["cumulative_reasons"]:
            item["cumulative_reasons"].append(msg)
        if new_lvl > item["cumulative_level"]:
            item["cumulative_level"] = new_lvl

    if r.enforce_same_supplier_cumulative:
        for sid, group in by_supplier.items():
            if len(group) < 2:
                continue
            goods_sum = sum(x["goods_amount"] for x in group)
            # Sabit nakliye tedarikçi başına yalnızca bir kez sayılır
            ship_from_shares = sum(x["shipping_share"] for x in group)
            ship_once = (
                ship_from_shares
                if ship_from_shares > _EPS
                else float((sup_map.get(sid) or {}).get("fixed_shipping_cost_usd", 0.0))
            )
            sup_total = goods_sum + ship_once
            if sup_total > r.manager_limit + _EPS:
                msg = (
                    f"S-06: aynı tedarikçi ({sid}) kümülatif taahhüdü {usd(sup_total)} "
                    f"(sabit nakliye {usd(ship_once)} tek kez dahil, {len(group)} satır) > "
                    f"yönetici limiti {usd(r.manager_limit)}"
                )
                for x in group:
                    _raise_cum(x, Level.CRISIS, msg)
                cumulative_violations.append({"code": "S-06", "scope": sid, "level": Level.CRISIS, "message": msg})
            elif sup_total > r.auto_limit + _EPS:
                msg = (
                    f"S-06: aynı tedarikçi ({sid}) kümülatif taahhüdü {usd(sup_total)} "
                    f"(sabit nakliye {usd(ship_once)} tek kez dahil, {len(group)} satır) > "
                    f"otonom limit {usd(r.auto_limit)}"
                )
                for x in group:
                    _raise_cum(x, Level.MANAGER, msg)
                cumulative_violations.append({"code": "S-06", "scope": sid, "level": Level.MANAGER, "message": msg})

    if r.enforce_same_component_cumulative:
        for cid, group in by_component.items():
            if len(group) < 2:
                continue
            comp_total = sum(x["amount"] for x in group)
            if comp_total > r.manager_limit + _EPS:
                msg = (
                    f"S-07: aynı bileşen ({cid}) bölünmüş sipariş toplamı {usd(comp_total)} "
                    f"({len(group)} satır) > yönetici limiti {usd(r.manager_limit)}"
                )
                for x in group:
                    _raise_cum(x, Level.CRISIS, msg)
                cumulative_violations.append({"code": "S-07", "scope": cid, "level": Level.CRISIS, "message": msg})
            elif comp_total > r.auto_limit + _EPS:
                msg = (
                    f"S-07: aynı bileşen ({cid}) bölünmüş sipariş toplamı {usd(comp_total)} "
                    f"({len(group)} satır) > otonom limit {usd(r.auto_limit)}"
                )
                for x in group:
                    _raise_cum(x, Level.MANAGER, msg)
                cumulative_violations.append({"code": "S-07", "scope": cid, "level": Level.MANAGER, "message": msg})

    if r.enforce_total_auto_cumulative and not auto_total_allowed and len(queue[Level.AUTO]) >= 2:
        lvl_s8 = Level.CRISIS if auto_lines_total > r.manager_limit + _EPS else Level.MANAGER
        lim_lbl = (
            f"yönetici limiti {usd(r.manager_limit)}"
            if lvl_s8 == Level.CRISIS
            else f"otonom limit {usd(r.auto_limit)}"
        )
        msg = (
            f"S-08: plan genelinde kümülatif otonom taahhüt {usd(auto_lines_total)} "
            f"({len(queue[Level.AUTO])} satır) > {lim_lbl}"
        )
        for x in queue[Level.AUTO]:
            _raise_cum(x, lvl_s8, msg)
        cumulative_violations.append({"code": "S-08", "scope": "PLAN_OTONOM", "level": lvl_s8, "message": msg})

    for item in evaluated_lines:
        item["cumulative_label"] = LEVEL_LABELS[item["cumulative_level"]]

    cum_effective = max((plan_level, *(item["cumulative_level"] for item in evaluated_lines)))
    concentration = analyze_concentration(evaluated_lines, state, r)

    return {
        "plan_level": plan_level,
        "plan_label": LEVEL_LABELS[plan_level],
        "plan_owner": LEVEL_OWNERS[plan_level],
        "plan_sla_min": r.sla_for(plan_level),
        "plan_reasons": plan_reasons,
        "effective_level": effective,
        "effective_label": LEVEL_LABELS[effective],
        "cumulative_effective_level": cum_effective,
        "cumulative_effective_label": LEVEL_LABELS[cum_effective],
        "cumulative_violations": cumulative_violations,
        "concentration": concentration,
        "budget_overrun_pct": over,
        "critical_stockout_ids": critical_stockout_ids,
        "trimmed_critical_ids": trimmed_critical_ids,
        "auto_lines_total": auto_lines_total,
        "auto_total_allowed": auto_total_allowed,
        "lines": evaluated_lines,
        "queue": queue,
    }


def analyze_concentration(
    evaluated_lines: list[dict[str, Any]],
    state: dict[str, Any],
    rules: YbsRules | dict[str, Any] | None = None,
) -> ConcentrationReport:
    """Tedarikçi ve bileşen yoğunlaşması ile bölünmüş sipariş durumunu ölçer (nakliye tek sayılır)."""
    r = resolve_ybs_rules(rules, state)
    sup_map = {s["id"]: s for s in state.get("suppliers", [])}
    by_sup: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_comp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in evaluated_lines:
        by_sup[item["supplier"]].append(item)
        by_comp[item["component"]].append(item)

    raw_sup: list[tuple[str, int, float, float]] = []
    total_commit = 0.0
    for sid, group in sorted(by_sup.items()):
        goods = sum(float(x["goods_amount"]) for x in group)
        ship_shares = sum(float(x["shipping_share"]) for x in group)
        ship_once = (
            ship_shares
            if ship_shares > _EPS
            else float((sup_map.get(sid) or {}).get("fixed_shipping_cost_usd", 0.0))
        )
        raw_sup.append((sid, len(group), goods, ship_once))
        total_commit += goods + ship_once

    sup_rows: list[SupplierConcentration] = []
    split_sups: list[str] = []
    warnings: list[str] = []
    hhi = 0.0
    for sid, cnt, goods, ship_once in raw_sup:
        commit = goods + ship_once
        share = (commit / total_commit * 100.0) if total_commit > _EPS else 0.0
        hhi += share * share
        is_split = cnt >= 2
        if is_split:
            split_sups.append(sid)
        if share > r.supplier_concentration_warning_pct + _EPS and len(raw_sup) >= 2:
            warnings.append(
                f"Tedarikçi yoğunlaşması: {sid} toplam taahhüdün %{share:.1f}'ini oluşturuyor "
                f"(eşik %{r.supplier_concentration_warning_pct:g})."
            )
        sup_rows.append(
            SupplierConcentration(
                supplier_id=sid,
                line_count=cnt,
                goods_total=round(goods, 2),
                fixed_shipping=round(ship_once, 2),
                total_commitment=round(commit, 2),
                share_pct=round(share, 2),
                is_split=is_split,
            )
        )

    comp_rows: list[ComponentConcentration] = []
    split_comps: list[str] = []
    total_comp_amount = sum(float(x["amount"]) for x in evaluated_lines)
    for cid, group in sorted(by_comp.items()):
        goods = sum(float(x["goods_amount"]) for x in group)
        commit = sum(float(x["amount"]) for x in group)
        share = (commit / total_comp_amount * 100.0) if total_comp_amount > _EPS else 0.0
        is_split = len(group) >= 2
        if is_split:
            split_comps.append(cid)
        if share > r.component_concentration_warning_pct + _EPS and len(by_comp) >= 2:
            warnings.append(
                f"Bileşen bütçe yoğunlaşması: {cid} toplam harcamanın %{share:.1f}'ini oluşturuyor "
                f"(eşik %{r.component_concentration_warning_pct:g})."
            )
        comp_rows.append(
            ComponentConcentration(
                component_id=cid,
                line_count=len(group),
                goods_total=round(goods, 2),
                total_commitment=round(commit, 2),
                share_pct=round(share, 2),
                is_split=is_split,
            )
        )

    sup_rows.sort(key=lambda x: x.total_commitment, reverse=True)
    comp_rows.sort(key=lambda x: x.total_commitment, reverse=True)

    return ConcentrationReport(
        suppliers=tuple(sup_rows),
        components=tuple(comp_rows),
        max_supplier_share_pct=max((s.share_pct for s in sup_rows), default=0.0),
        supplier_hhi=round(hhi, 1),
        max_component_share_pct=max((c.share_pct for c in comp_rows), default=0.0),
        split_supplier_ids=tuple(split_sups),
        split_component_ids=tuple(split_comps),
        warnings=tuple(warnings),
    )
