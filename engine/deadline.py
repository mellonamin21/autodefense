"""engine/deadline.py - Karar son saati (en geç güvenli sipariş günü) ve erteleme maliyeti analizi."""

from __future__ import annotations

import copy
from dataclasses import dataclass
import math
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

        if math.isinf(latest_safe):
            urgency = "PLANLANABİLİR (sınırsız pay)"
        elif latest_safe < -_EPS:
            urgency = "ACİL / GECİKMİŞ"
        elif latest_safe <= 0.5 + _EPS:
            urgency = "BUGÜN KARAR VERİLMELİ"
        elif latest_safe <= 1.5 + _EPS:
            urgency = "KRİTİK PENCERE (<= 1.5 gün)"
        else:
            urgency = f"PLANLANABİLİR ({latest_safe:.1f} gün pay)"

        dos_txt = "∞" if math.isinf(dos) else f"{dos:.2f}g"
        safe_txt = "∞" if math.isinf(latest_safe) else f"{latest_safe:+.2f} gün"
        formula = (
            f"Stok ömrü ({dos_txt}) - en hızlı teslimat ({fastest_sid}: {fastest_lt}g) "
            f"- güvenlik tamponu ({safety_buffer:.2f}g) = {safe_txt}"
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

    decide_rules = r.to_decide_rules()
    sorted_delays = sorted(set(delay_days_options))
    if any(d < 0 for d in sorted_delays):
        raise ValueError("Erteleme günü negatif olamaz.")

    def _run_delay(d_val: int) -> tuple[dict[str, Any], dict[str, Any], float, float, float]:
        delayed_state = copy.deepcopy(state)
        for s in delayed_state["suppliers"]:
            lt = s.get("lead_time_days")
            if (
                str(s.get("status", "")).strip().upper() != "DISRUPTED"
                and isinstance(lt, (int, float))
                and not isinstance(lt, bool)
            ):
                shifted = float(lt) + d_val
                s["lead_time_days"] = int(shifted) if shifted.is_integer() else shifted
        pl = fit_budget(delayed_state, weights, r.total_budget, include_transit=include_transit, use_penalty=use_pen)
        pl["name"] = profile_name
        pl["weights"] = weights
        pl["overrun_pct"] = budget_overrun_pct(pl["spend"], r.total_budget)
        pl["authority"] = decide(pl, decide_rules)
        gv = evaluate_plan_governance(pl, delayed_state, r)
        cd = round(
            sum(float(c["stockout_days"]) for c in pl["components"] if str(c["criticality"]).upper() == "CRITICAL"),
            2,
        )
        sp = round(float(pl["spend"]), 2)
        pn = round(float(pl["penalty_total"]), 2)
        return pl, gv, cd, sp, pn

    if 0 not in sorted_delays:
        _, _, base_crit_days, base_cost, base_pen = _run_delay(0)

    for idx, d in enumerate(sorted_delays):
        plan, gov, crit_days, spend, pen = _run_delay(d)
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
