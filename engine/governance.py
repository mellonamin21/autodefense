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

import math
from enum import IntEnum
from typing import Any

from .ybs_rules import YbsRules, resolve_ybs_rules

_EPS = 1e-9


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
        ship_part = max(0.0, amount - goods_amount)
    else:
        ship_part = float(line.get("shipping_share", shipping_share))
        if ship_part < 0:
            raise ValueError(f"Nakliye payı negatif olamaz: {ship_part}")
        amount = goods_amount + ship_part

    sup_map = {s["id"]: s for s in state.get("suppliers", [])}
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
        res = evaluate_order_line(line_input, state, r, stockout_days=sod)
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
                f"P-01: bütçe 0 $, plan maliyeti {usd(spend)} "
                f"(izin verilen aşım %{r.max_overrun_pct:g})"
            )
        else:
            msg = (
                f"P-01: bütçe aşımı %{over:.1f} > %{r.max_overrun_pct:g} "
                f"({usd(spend)} / {usd(r.total_budget)})"
            )
        hits.append((Level.CRISIS, msg))
    elif over > _EPS:
        hits.append(
            (Level.MANAGER, f"P-03: bütçe aşımı %{over:.1f} (0 - %{r.max_overrun_pct:g} bandı)")
        )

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
    auto_total_allowed = auto_lines_total <= r.auto_limit + _EPS

    return {
        "plan_level": plan_level,
        "plan_label": LEVEL_LABELS[plan_level],
        "plan_owner": LEVEL_OWNERS[plan_level],
        "plan_sla_min": r.sla_for(plan_level),
        "plan_reasons": plan_reasons,
        "effective_level": effective,
        "effective_label": LEVEL_LABELS[effective],
        "budget_overrun_pct": over,
        "critical_stockout_ids": critical_stockout_ids,
        "trimmed_critical_ids": trimmed_critical_ids,
        "auto_lines_total": auto_lines_total,
        "auto_total_allowed": auto_total_allowed,
        "lines": evaluated_lines,
        "queue": queue,
    }
