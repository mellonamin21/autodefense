"""engine/deadline.py - Karar son saati (en geç güvenli sipariş günü) ve erteleme maliyeti analizi."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from .allocate import fit_budget
from .authority import decide
from .governance import Level, budget_overrun_pct, evaluate_plan_governance
from .plans import _resolve_profiles
from .ybs_rules import resolve_ybs_rules

_EPS = 1e-9


@dataclass(frozen=True, slots=True)
class ComponentDeadline:
    component_id: str
    name: str
    criticality: str
    current_stock: float
    daily_consumption: float
    days_of_supply: float
    fastest_supplier_id: str | None
    fastest_lead_time_days: int | None
    safety_buffer_days: float
    latest_safe_order_day: float | None
    urgency_label: str
    viable_suppliers_today: tuple[str, ...]
    options_lost_if_delayed_1d: tuple[str, ...]
    options_lost_if_delayed_2d: tuple[str, ...]
    formula_note: str


@dataclass(frozen=True, slots=True)
class DelayScenarioPoint:
    delay_days: int
    label: str
    total_cost: float
    cost_delta_vs_today: float
    critical_stockout_days: float
    critical_stockout_delta_vs_today: float
    penalty_total: float
    penalty_delta_vs_today: float
    total_unmet_qty: int
    plan_level: Level
    effective_level: Level
    lost_safe_options_count: int
    plan: dict[str, Any]


@dataclass(frozen=True, slots=True)
class DecisionDeadlineAnalysis:
    data_sufficient: bool
    data_note: str
    safety_buffer_days: float
    assumptions: tuple[str, ...]
    component_deadlines: tuple[ComponentDeadline, ...]
    delay_scenarios: tuple[DelayScenarioPoint, ...]


def analyze_decision_deadlines(
    state: dict[str, Any],
    rules: dict[str, Any],
    *,
    profile_name: str = "Dengeli (önerilen)",
    delay_days_options: tuple[int, ...] = (0, 1, 2),
    include_transit: bool = False,
) -> DecisionDeadlineAnalysis:
    """Her bileşen için en geç güvenli sipariş gününü ve 0/1/2 gün erteleme etkilerini hesaplar."""
    r = resolve_ybs_rules(rules, state)
    safety_buffer = r.deadline_safety_buffer_days

    components = state.get("components", [])
    suppliers = state.get("suppliers", [])

    active_sups_with_lt = [
        s
        for s in suppliers
        if s.get("status") != "DISRUPTED"
        and isinstance(s.get("lead_time_days"), (int, float))
        and not isinstance(s.get("lead_time_days"), bool)
    ]

    if not components or not active_sups_with_lt:
        return DecisionDeadlineAnalysis(
            data_sufficient=False,
            data_note=(
                "VERİ EKSİK: Aktif tedarikçilerde teslim süresi (lead_time_days) "
                "doğrulanamadığı için kesin karar son saati hesaplanamaz."
            ),
            safety_buffer_days=safety_buffer,
            assumptions=("Eksik teslimat süresi verisi nedeniyle tarih üretilmedi.",),
            component_deadlines=(),
            delay_scenarios=(),
        )

    comp_deadlines: list[ComponentDeadline] = []
    lost_counts: dict[int, int] = {d: 0 for d in delay_days_options}

    for c in components:
        cid = c["id"]
        name = str(c.get("name", cid))
        crit = str(c.get("criticality_level", "MEDIUM")).upper()
        stock = float(c["current_stock"])
        cons = float(c["daily_consumption"])
        dos = stock / cons if cons > _EPS else float("inf")

        offers: list[tuple[str, int]] = []
        for s in active_sups_with_lt:
            cap = (s.get("capabilities") or {}).get(cid)
            if cap and int(cap.get("max_capacity", 0)) > 0:
                offers.append((s["id"], int(s["lead_time_days"])))

        if not offers:
            comp_deadlines.append(
                ComponentDeadline(
                    cid, name, crit, stock, cons, round(dos, 2), None, None,
                    safety_buffer, None, "VERİ EKSİK", (), (), (),
                    "Aktif ve kapasiteli tedarikçi teklifi yok.",
                )
            )
            continue

        offers.sort(key=lambda x: (x[1], x[0]))
        fastest_sid, fastest_lt = offers[0]
        latest_safe = round(dos - float(fastest_lt) - safety_buffer, 2)

        viable_today = tuple(sid for sid, lt in offers if float(lt) <= dos - safety_buffer + _EPS)
        lost_1d = tuple(sid for sid, lt in offers if sid in viable_today and float(lt + 1) > dos - safety_buffer + _EPS)
        lost_2d = tuple(sid for sid, lt in offers if sid in viable_today and float(lt + 2) > dos - safety_buffer + _EPS)

        for d in delay_days_options:
            if d == 0:
                continue
            lost_counts[d] += sum(
                1 for sid, lt in offers if sid in viable_today and float(lt + d) > dos - safety_buffer + _EPS
            )

        if latest_safe < -_EPS:
            urgency = "ACİL / GECİKMİŞ"
        elif latest_safe <= 0.5 + _EPS:
            urgency = "BUGÜN KARAR VERİLMELİ"
        elif latest_safe <= 1.5 + _EPS:
            urgency = "KRİTİK PENCERE (<= 1.5 gün)"
        else:
            urgency = f"PLANLANABİLİR ({latest_safe:.1f} gün pay)"

        formula = (
            f"Stok ömrü ({dos:.2f}g) - en hızlı teslimat ({fastest_sid}: {fastest_lt}g) "
            f"- güvenlik tamponu ({safety_buffer:.2f}g) = {latest_safe:+.2f} gün"
        )
        comp_deadlines.append(
            ComponentDeadline(
                cid, name, crit, stock, cons, round(dos, 2),
                fastest_sid, fastest_lt, safety_buffer, latest_safe,
                urgency, viable_today, lost_1d, lost_2d, formula,
            )
        )

    profiles = _resolve_profiles(rules)
    weights, use_pen = profiles.get(profile_name, next(iter(profiles.values())))
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    delay_points: list[DelayScenarioPoint] = []
    base_cost: float | None = None
    base_crit_days: float | None = None
    base_pen: float | None = None

    decide_rules = {
        "auto_limit": r.auto_limit,
        "manager_limit": r.manager_limit,
        "max_risk_auto": r.max_risk_auto,
        "max_risk_manager": r.max_risk_manager,
        "max_overrun_pct": r.max_overrun_pct,
        "total_budget": r.total_budget,
    }
    for idx, d in enumerate(sorted(set(delay_days_options))):
        if d < 0:
            raise ValueError("Erteleme günü negatif olamaz.")
        delayed_state = copy.deepcopy(state)
        for s in delayed_state["suppliers"]:
            if s.get("status") != "DISRUPTED":
                s["lead_time_days"] = int(s["lead_time_days"]) + d

        plan = fit_budget(delayed_state, weights, r.total_budget, include_transit=include_transit, use_penalty=use_pen)
        plan["name"] = profile_name
        plan["weights"] = weights
        plan["overrun_pct"] = budget_overrun_pct(plan["spend"], r.total_budget)
        plan["authority"] = decide(plan, decide_rules)
        gov = evaluate_plan_governance(plan, delayed_state, r)

        crit_days = round(
            sum(float(c["stockout_days"]) for c in plan["components"] if str(c["criticality"]).upper() == "CRITICAL"),
            2,
        )
        spend = round(float(plan["spend"]), 2)
        pen = round(float(plan["penalty_total"]), 2)
        if base_cost is None:
            base_cost = spend
            base_crit_days = crit_days
            base_pen = pen

        letter = letters[idx] if idx < len(letters) else str(idx + 1)
        label = f"Bugün Karar Ver (Plan {letter})" if d == 0 else f"{d} Gün Ertele (Plan {letter})"
        delay_points.append(
            DelayScenarioPoint(
                delay_days=d,
                label=label,
                total_cost=spend,
                cost_delta_vs_today=round(spend - base_cost, 2),
                critical_stockout_days=crit_days,
                critical_stockout_delta_vs_today=round(crit_days - (base_crit_days or 0.0), 2),
                penalty_total=pen,
                penalty_delta_vs_today=round(pen - (base_pen or 0.0), 2),
                total_unmet_qty=int(plan["unmet_total"]),
                plan_level=gov["plan_level"],
                effective_level=gov["cumulative_effective_level"],
                lost_safe_options_count=lost_counts.get(d, 0),
                plan=plan,
            )
        )

    return DecisionDeadlineAnalysis(
        data_sufficient=True,
        data_note=f"DOĞRULANDI: {len(active_sups_with_lt)} aktif tedarikçinin teslim süresi verisi kullanıldı.",
        safety_buffer_days=safety_buffer,
        assumptions=(
            "Günlük tüketim mevcut hızda sabit kabul edilir (current_stock / daily_consumption).",
            f"Güvenlik tamponu rules/rules.json üzerinden {safety_buffer:.2f} gün uygulanır.",
            "Karar d gün ertelendiğinde aktif tedarikçi teslimatları +d gün ötelenerek atama motoru yeniden çalıştırılır.",
        ),
        component_deadlines=tuple(comp_deadlines),
        delay_scenarios=tuple(delay_points),
    )
