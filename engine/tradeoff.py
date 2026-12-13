"""engine/tradeoff.py - Bütçe-tükenme eğrisi, karşı-olgusal kök neden ayrıştırması ve eylemsizlik maliyeti."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from .allocate import evaluate, fit_budget
from .authority import decide
from .governance import Level, budget_overrun_pct, evaluate_plan_governance
from .kpi import baseline_unit_costs, no_action_penalty_usd
from .plans import _resolve_profiles
from .ybs_rules import resolve_ybs_rules

_EPS = 1e-9

CAUSE_BUDGET = "BÜTÇE KISITI"
CAUSE_CAPACITY = "TEDARİKÇİ KAPASİTE KISITI"
CAUSE_LEAD_TIME = "FİZİKSEL TESLİMAT SÜRESİ KISITI"
CAUSE_PROFILE = "PROFİL / HIZ TERCİHİ"
CAUSE_MIXED = "KARMA NEDEN"
CAUSE_UNKNOWN = "BELİRLENEMEDİ"


@dataclass(frozen=True, slots=True)
class BudgetScenarioPoint:
    step_pct: float
    budget_usd: float
    total_cost: float
    goods_cost: float
    fixed_shipping_total: float
    critical_stockout_days: float
    critical_stockout_ids: tuple[str, ...]
    critical_unmet_qty: int
    total_unmet_qty: int
    penalty_total: float
    saved_critical_stockout_days: float
    incremental_days_saved: float
    additional_cost_vs_baseline: float
    marginal_cost_per_saved_day: float | None
    overrun_pct: float
    plan_level: Level
    effective_level: Level
    triggered_rules: tuple[str, ...]
    plan: dict[str, Any]
    gov: dict[str, Any]


@dataclass(frozen=True, slots=True)
class BudgetTradeoffAnalysis:
    profile: str
    base_budget_usd: float
    points: tuple[BudgetScenarioPoint, ...]
    recommended_step_pct: float
    recommendation_note: str
    persistent_critical_stockout_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StockoutRootCause:
    component_id: str
    criticality: str
    base_stockout_days: float
    base_unmet_qty: int
    primary_cause: str
    contributing_causes: tuple[str, ...]
    solvable_by_budget: bool | None
    counterfactual_budget_stockout_days: float | None
    counterfactual_capacity_stockout_days: float | None
    fastest_lead_time_days: int | None
    days_of_supply: float
    explanation: str


@dataclass(frozen=True, slots=True)
class InactionAnalysis:
    inaction_critical_stockout_days: float
    inaction_total_stockout_days: float
    active_critical_stockout_days: float
    avoided_critical_stockout_days: float
    additional_emergency_cost_usd: float
    real_penalty_available: bool
    real_inaction_penalty_usd: float | None
    real_active_penalty_usd: float | None
    real_avoided_penalty_usd: float | None
    real_net_benefit_usd: float | None
    penalty_data_note: str
    hypothetical_daily_penalty_usd: float | None = None
    hypothetical_avoided_penalty_usd: float | None = None
    hypothetical_net_benefit_usd: float | None = None


def _profile_params(rules: dict[str, Any], profile_name: str) -> tuple[tuple[float, float, float], bool]:
    profiles = _resolve_profiles(rules)
    if profile_name in profiles:
        return profiles[profile_name]
    first_key = next(iter(profiles))
    return profiles[first_key]


def _critical_stockout_days(plan: dict[str, Any]) -> float:
    return round(
        sum(
            float(c.get("stockout_days", 0.0))
            for c in plan.get("components", [])
            if str(c.get("criticality", "")).upper() == "CRITICAL"
        ),
        2,
    )


def run_budget_scenarios(
    state: dict[str, Any],
    rules: dict[str, Any],
    *,
    profile_name: str = "Dengeli (önerilen)",
    steps_pct: tuple[float, ...] | list[float] | None = None,
    include_transit: bool = False,
) -> BudgetTradeoffAnalysis:
    """Mevcut bütçe (%0) dahil farklı bütçe seviyelerinde planı yeniden hesaplar."""
    r = resolve_ybs_rules(rules, state)
    weights, use_pen = _profile_params(rules, profile_name)

    raw_steps = list(steps_pct) if steps_pct is not None else list(r.budget_scenario_steps_pct)
    if any(s < 0 for s in raw_steps):
        raise ValueError("Bütçe artış adımları negatif olamaz.")
    if not any(abs(s - 0.0) <= _EPS for s in raw_steps):
        raw_steps.append(0.0)
    unique_steps = sorted({round(float(s), 4) for s in raw_steps})

    points: list[BudgetScenarioPoint] = []
    base_crit_days: float | None = None
    base_cost: float | None = None
    prev_crit_days: float | None = None

    decide_rules = r.to_decide_rules()
    full_cov = {c["id"]: c["target_coverage_days"] for c in state["components"]}
    full_plan = evaluate(state, weights, full_cov, include_transit, use_penalty=use_pen)
    for step in unique_steps:
        budget_usd = round(r.total_budget * (1.0 + step / 100.0), 2)
        plan = fit_budget(
            state,
            weights,
            budget_usd,
            include_transit=include_transit,
            use_penalty=use_pen,
            precomputed_full_plan=full_plan,
        )
        plan["name"] = profile_name
        plan["weights"] = weights
        plan["overrun_pct"] = budget_overrun_pct(plan["spend"], r.total_budget)
        plan["authority"] = decide(plan, decide_rules)
        gov = evaluate_plan_governance(plan, state, r)

        crit_days = _critical_stockout_days(plan)
        if base_crit_days is None:
            base_crit_days = crit_days
            base_cost = float(plan["spend"])

        saved = round(base_crit_days - crit_days, 2)
        inc_saved = round(prev_crit_days - crit_days, 2) if prev_crit_days is not None else 0.0
        add_cost = round(float(plan["spend"]) - (base_cost or 0.0), 2)
        marginal = round(add_cost / saved, 2) if saved > _EPS and add_cost >= -_EPS else None

        crit_unmet = sum(
            int(c.get("unmet", 0))
            for c in plan.get("components", [])
            if str(c.get("criticality", "")).upper() == "CRITICAL"
        )
        triggered = tuple(x for x in gov["plan_reasons"] if not x.startswith("P-00:"))

        points.append(
            BudgetScenarioPoint(
                step_pct=step,
                budget_usd=budget_usd,
                total_cost=round(float(plan["spend"]), 2),
                goods_cost=round(float(plan["goods"]), 2),
                fixed_shipping_total=round(float(plan["shipping"]), 2),
                critical_stockout_days=crit_days,
                critical_stockout_ids=tuple(gov["critical_stockout_ids"]),
                critical_unmet_qty=crit_unmet,
                total_unmet_qty=int(plan["unmet_total"]),
                penalty_total=round(float(plan["penalty_total"]), 2),
                saved_critical_stockout_days=saved,
                incremental_days_saved=inc_saved,
                additional_cost_vs_baseline=add_cost,
                marginal_cost_per_saved_day=marginal,
                overrun_pct=round(float(gov["budget_overrun_pct"]), 2),
                plan_level=gov["plan_level"],
                effective_level=gov["cumulative_effective_level"],
                triggered_rules=triggered,
                plan=plan,
                gov=gov,
            )
        )
        prev_crit_days = crit_days

    max_saved = max(p.saved_critical_stockout_days for p in points)
    if max_saved <= _EPS:
        rec = points[0]
        rec_note = (
            "Test edilen bütçe artışları kritik stoksuz gün sayısını azaltmıyor; "
            "kalan tükenmeler bütçe dışı kısıtlardan (teslim süresi veya kapasite) kaynaklanıyor."
        )
    else:
        best = [p for p in points if abs(p.saved_critical_stockout_days - max_saved) <= _EPS]
        rec = best[0]
        if rec.critical_stockout_days > _EPS and rec == points[-1]:
            rec_note = (
                f"Test edilen en yüksek adım olan mevcut bütçe +%{rec.step_pct:g} ({rec.budget_usd:,.0f} $) "
                f"seviyesi {rec.saved_critical_stockout_days:.1f} kritik stoksuz günü önlüyor; "
                f"kalan {rec.critical_stockout_days:.1f} kritik gün için daha yüksek bütçe veya kök neden analizi incelenmelidir."
            )
        else:
            rec_note = (
                f"Mevcut bütçe +%{rec.step_pct:g} ({rec.budget_usd:,.0f} $) seviyesi "
                f"{rec.saved_critical_stockout_days:.1f} kritik stoksuz günü önleyerek en yüksek faydaya "
                f"ilk ulaşan noktadır; daha fazla bütçe artışı ek kritik gün kazandırmaz."
            )

    persistent = points[-1].critical_stockout_ids if points else ()
    return BudgetTradeoffAnalysis(
        profile=profile_name,
        base_budget_usd=r.total_budget,
        points=tuple(points),
        recommended_step_pct=rec.step_pct,
        recommendation_note=rec_note,
        persistent_critical_stockout_ids=persistent,
    )


def decompose_stockout_root_causes(
    plan: dict[str, Any],
    state: dict[str, Any],
    rules: dict[str, Any],
    *,
    profile_name: str | None = None,
    include_transit: bool = False,
) -> tuple[StockoutRootCause, ...]:
    """Her tükenme/karşılanamayan talep için karşı-olgusal senaryolarla kök neden ayrıştırması yapar."""
    prof = profile_name or plan.get("name", "Dengeli (önerilen)")
    weights, use_pen = _profile_params(rules, prof)
    fast_w, fast_pen = _profile_params(rules, "En Hızlı")

    comp_map = {c["id"]: c for c in state.get("components", [])}
    base_comp_res = {c["id"]: c for c in plan.get("components", [])}
    affected = sorted(
        cid
        for cid, cres in base_comp_res.items()
        if float(cres.get("stockout_days", 0.0)) > _EPS or int(cres.get("unmet", 0)) > 0
    )
    if not affected:
        return ()

    full_cov = {c["id"]: c["target_coverage_days"] for c in state["components"]}
    # CF1: Yalnızca bütçe kısıtını kaldır (14G tam kapsamayla değerlendir)
    cf_budget = evaluate(state, weights, full_cov, include_transit, use_penalty=use_pen)
    # CF2: Bütçe kısıtı yok + en hızlı profil
    cf_budget_fast = evaluate(state, fast_w, full_cov, include_transit, use_penalty=fast_pen)
    # CF3: Bütçe + kapasite kısıtlarını birlikte kaldır (aktif tedarikçi kapasitelerini sınırsız yap)
    max_need = max(
        (int(c["target_coverage_days"] * float(c["daily_consumption"])) for c in state["components"]),
        default=0,
    )
    inf_cap = max(100_000, max_need * 2)
    state_inf_cap = copy.deepcopy(state)
    for s in state_inf_cap["suppliers"]:
        if str(s.get("status", "")).strip().upper() == "DISRUPTED":
            continue
        for cap in (s.get("capabilities") or {}).values():
            cap["max_capacity"] = max(int(cap.get("max_capacity", 0)), inf_cap)
    cf_no_cap = evaluate(state_inf_cap, fast_w, full_cov, include_transit, use_penalty=fast_pen)

    cf_b_map = {c["id"]: c for c in cf_budget["components"]}
    cf_bf_map = {c["id"]: c for c in cf_budget_fast["components"]}
    cf_c_map = {c["id"]: c for c in cf_no_cap["components"]}

    out: list[StockoutRootCause] = []
    for cid in affected:
        c = comp_map[cid]
        crit = str(c.get("criticality_level", "MEDIUM")).upper()
        cons = float(c["daily_consumption"])
        dos = float(c["current_stock"]) / cons if cons > _EPS else float("inf")

        base_so = float(base_comp_res[cid].get("stockout_days", 0.0))
        base_unmet = int(base_comp_res[cid].get("unmet", 0))

        lead_times: list[int] = []
        zero_cap_lead_times: list[int] = []
        zero_cap_active = False
        for s in state.get("suppliers", []):
            if str(s.get("status", "")).strip().upper() == "DISRUPTED":
                continue
            cap = (s.get("capabilities") or {}).get(cid)
            if cap and s.get("lead_time_days") is not None:
                if int(cap.get("max_capacity", 0)) > 0:
                    lead_times.append(int(s["lead_time_days"]))
                else:
                    zero_cap_active = True
                    zero_cap_lead_times.append(int(s["lead_time_days"]))

        if not lead_times:
            if zero_cap_active:
                out.append(
                    StockoutRootCause(
                        component_id=cid,
                        criticality=crit,
                        base_stockout_days=base_so,
                        base_unmet_qty=base_unmet,
                        primary_cause=CAUSE_CAPACITY,
                        contributing_causes=(CAUSE_CAPACITY,),
                        solvable_by_budget=False,
                        counterfactual_budget_stockout_days=float(cf_b_map[cid]["stockout_days"]),
                        counterfactual_capacity_stockout_days=float(cf_c_map[cid]["stockout_days"]),
                        fastest_lead_time_days=None,
                        days_of_supply=round(dos, 2),
                        explanation=(
                            "Aktif tedarikçilerin bu bileşen için kullanılabilir kapasitesi 0 olduğundan "
                            "bütçe artışı tek başına tükenmeyi çözemez; kapasite kısıtı belirleyicidir."
                        ),
                    )
                )
                continue
            out.append(
                StockoutRootCause(
                    component_id=cid,
                    criticality=crit,
                    base_stockout_days=base_so,
                    base_unmet_qty=base_unmet,
                    primary_cause=CAUSE_UNKNOWN,
                    contributing_causes=(),
                    solvable_by_budget=None,
                    counterfactual_budget_stockout_days=None,
                    counterfactual_capacity_stockout_days=None,
                    fastest_lead_time_days=None,
                    days_of_supply=round(dos, 2),
                    explanation="Aktif tedarikçi teklifi veya teslim süresi verisi bulunmadığından kök neden belirlenemedi.",
                )
            )
            continue

        min_lt = min(lead_times)
        min_lt_with_expanded_cap = min(lead_times + zero_cap_lead_times)
        cb_so, cb_un = float(cf_b_map[cid]["stockout_days"]), int(cf_b_map[cid]["unmet"])
        cbf_so, cbf_un = float(cf_bf_map[cid]["stockout_days"]), int(cf_bf_map[cid]["unmet"])
        cc_so, cc_un = float(cf_c_map[cid]["stockout_days"]), int(cf_c_map[cid]["unmet"])

        causes: list[str] = []
        details: list[str] = []

        # Bütçe kısıtı yalnızca bileşenin kapsaması bütçe nedeniyle gerçekten kısıldıysa geçerlidir
        # (aksi halde manuel override/ret kaynaklı tükenmeler yanlışlıkla bütçeye bağlanmaz)
        was_budget_trimmed = (
            float(base_comp_res[cid].get("coverage", c["target_coverage_days"]))
            < float(c["target_coverage_days"]) - _EPS
        )
        budget_helped = was_budget_trimmed and (cb_so < base_so - _EPS or cb_un < base_unmet)
        if budget_helped:
            causes.append(CAUSE_BUDGET)
            details.append(
                f"Bütçe tavanı kaldırılınca tükenme {base_so:.2f} -> {cb_so:.2f} gün, "
                f"karşılanamayan talep {base_unmet} -> {cb_un} adet oldu."
            )

        profile_helped = cbf_so < cb_so - _EPS or cbf_un < cb_un
        if profile_helped:
            causes.append(CAUSE_PROFILE)
            details.append(
                f"Aynı sınırsız bütçede '{prof}' yerine 'En Hızlı' profile geçilince tükenme "
                f"{cb_so:.2f} -> {cbf_so:.2f} gün oldu (profilin hız/maliyet tercihi etkili)."
            )

        cap_helped = cc_so < cbf_so - _EPS or cc_un < cbf_un
        if cap_helped:
            causes.append(CAUSE_CAPACITY)
            details.append(
                f"Sınırsız bütçeye ek olarak tedarikçi kapasite sınırı kaldırılınca tükenme "
                f"{cbf_so:.2f} -> {cc_so:.2f} gün, açık {cbf_un} -> {cc_un} adet oldu."
            )

        if min_lt_with_expanded_cap > dos + _EPS and cc_so > _EPS:
            causes.append(CAUSE_LEAD_TIME)
            details.append(
                f"En hızlı aktif teslimat ({min_lt_with_expanded_cap} gün) > mevcut stok ömrü ({dos:.1f} gün); "
                f"sınırsız bütçe ve kapasite ile dahi {cc_so:.2f} gün tükenme önlenemiyor."
            )

        if len(causes) == 0:
            primary = CAUSE_UNKNOWN
            details.append("Karşı-olgusal testler tekil bir kısıtı izole edemedi.")
        elif len(causes) == 1:
            primary = causes[0]
        else:
            primary = CAUSE_MIXED

        out.append(
            StockoutRootCause(
                component_id=cid,
                criticality=crit,
                base_stockout_days=base_so,
                base_unmet_qty=base_unmet,
                primary_cause=primary,
                contributing_causes=tuple(causes),
                solvable_by_budget=budget_helped,
                counterfactual_budget_stockout_days=cb_so,
                counterfactual_capacity_stockout_days=cc_so,
                fastest_lead_time_days=min_lt,
                days_of_supply=round(dos, 2),
                explanation=" ".join(details),
            )
        )

    return tuple(out)


def compute_inaction_analysis(
    plan: dict[str, Any],
    state: dict[str, Any],
    *,
    include_transit: bool = False,
    hypothetical_daily_penalty_usd: float | None = None,
) -> InactionAnalysis:
    """Hiçbir şey yapmama durumunun operasyonel ve (veri varsa gerçek) ekonomik sonucunu hesaplar."""
    if hypothetical_daily_penalty_usd is not None and hypothetical_daily_penalty_usd < 0:
        raise ValueError("Varsayımsal günlük duruş cezası negatif olamaz.")

    components = state.get("components", [])
    real_penalty_available = bool(components) and all(
        isinstance(c.get("daily_stockout_penalty_usd"), (int, float))
        and not isinstance(c.get("daily_stockout_penalty_usd"), bool)
        for c in components
    )

    from .allocate import stockout_days as sim_so

    inaction_crit_days = 0.0
    inaction_total_days = 0.0
    for c in components:
        d = sim_so(c, [], c["target_coverage_days"], include_transit)
        inaction_total_days += d
        if str(c.get("criticality_level", "")).upper() == "CRITICAL":
            inaction_crit_days += d

    active_crit_days = _critical_stockout_days(plan)
    avoided_crit_days = round(max(0.0, inaction_crit_days - active_crit_days), 2)

    base_costs = baseline_unit_costs(state)
    base_goods = sum(
        int(l["qty"]) * base_costs.get(l["component"], float(l["unit_cost"]))
        for l in plan.get("lines", [])
    )
    additional_emergency_cost = round(max(0.0, float(plan.get("spend", 0.0)) - base_goods), 2)

    if real_penalty_available:
        r_inact = round(no_action_penalty_usd(state, include_transit=include_transit), 2)
        r_act = round(float(plan.get("penalty_total", 0.0)), 2)
        r_avoid = round(max(0.0, r_inact - r_act), 2)
        r_net = round(r_avoid - additional_emergency_cost, 2)
        note = "DOĞRULANDI: Senaryo verisindeki gerçek daily_stockout_penalty_usd değerleriyle hesaplandı."
    else:
        r_inact = r_act = r_avoid = r_net = None
        note = (
            "VERİ EKSİK: Gerçek daily_stockout_penalty_usd verisi tanımlı değil; "
            "uydurma ceza kullanılmamıştır."
        )

    hyp_avoid = hyp_net = None
    if hypothetical_daily_penalty_usd is not None:
        hyp_avoid = round(avoided_crit_days * hypothetical_daily_penalty_usd, 2)
        hyp_net = round(hyp_avoid - additional_emergency_cost, 2)

    return InactionAnalysis(
        inaction_critical_stockout_days=round(inaction_crit_days, 2),
        inaction_total_stockout_days=round(inaction_total_days, 2),
        active_critical_stockout_days=active_crit_days,
        avoided_critical_stockout_days=avoided_crit_days,
        additional_emergency_cost_usd=additional_emergency_cost,
        real_penalty_available=real_penalty_available,
        real_inaction_penalty_usd=r_inact,
        real_active_penalty_usd=r_act,
        real_avoided_penalty_usd=r_avoid,
        real_net_benefit_usd=r_net,
        penalty_data_note=note,
        hypothetical_daily_penalty_usd=hypothetical_daily_penalty_usd,
        hypothetical_avoided_penalty_usd=hyp_avoid,
        hypothetical_net_benefit_usd=hyp_net,
    )
