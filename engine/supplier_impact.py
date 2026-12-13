"""engine/supplier_impact.py - Tekil tedarikçi kesinti (What-If) etki analizi.

Mevcut motor bileşenlerini (whatif.apply_scenario_changes, allocate.py'nin DISRUPTED
atlama mantığı, plans.build_all_plans, governance.analyze_concentration) derin kopya
üzerinde yeniden kullanır; yeni hesap motoru yazmaz, aktif plan/oturum/denetim izini değiştirmez.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .governance import ConcentrationReport, evaluate_plan_governance, usd
from .loader import clone
from .plans import build_all_plans, plan_display_name
from .whatif import apply_scenario_changes
from .ybs_rules import YbsRules, resolve_ybs_rules

_EPS = 1e-9
_LOSS_EPS = 1e-6

WORST_CASE_IN_TRANSIT_LABEL = "En kötü durum: yoldaki sevkiyat da iptal"
NEGATIVE_DELTA_EXPLANATION = (
    "Bu iyileşme tedarikçiden vazgeçmenin faydalı olduğunu göstermez. "
    "Planlama motoru sezgisel çalışır: bütçe darken pahalı tedarikçiden ucuza "
    "geçmek yerine kapsama gününü kısıyor. Tedarikçi kapanınca ucuz seçeneklere "
    "mecbur kalıyor."
)


@dataclass(frozen=True, slots=True)
class AffectedComponentImpact:
    component_id: str
    criticality: str
    unmet_before: int
    unmet_after: int
    unmet_delta: int
    penalty_before: float
    penalty_after: float
    penalty_delta: float
    allocated_from_supplier_before: int
    had_cancelled_in_transit: bool
    has_no_active_alternative: bool
    remaining_active_suppliers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SupplierOutageImpact:
    supplier_id: str
    supplier_name: str
    initial_status: str
    already_disrupted: bool
    profile_name: str
    include_transit: bool
    in_transit_mode_label: str
    has_orders: bool
    order_line_count_before: int
    commitment_before: float
    share_pct_before: float
    supplier_hhi_before: float
    supplier_hhi_after: float
    supplier_hhi_delta: float
    unmet_before: int
    unmet_after: int
    unmet_delta: int
    penalty_before: float
    penalty_after: float
    penalty_delta: float
    spend_before: float
    spend_after: float
    spend_delta: float
    total_loss_before: float
    total_loss_after: float
    total_loss_delta: float
    recommended_plan_before: str
    recommended_plan_after: str
    affected_components: tuple[AffectedComponentImpact, ...]
    no_active_alternative_components: tuple[str, ...]
    cancelled_in_transit_components: tuple[str, ...]
    existing_in_transit_components: tuple[str, ...]
    worsens_plan: bool
    has_negative_delta: bool
    divergent_loss_and_unmet: bool
    status_note: str
    negative_delta_note: str | None


@dataclass(frozen=True, slots=True)
class SupplierOutageSummary:
    profile_name: str
    include_transit: bool
    in_transit_mode_label: str
    all_suppliers_disrupted: bool
    active_supplier_count: int
    impacts: tuple[SupplierOutageImpact, ...]
    highest_impact: SupplierOutageImpact | None
    summary_sentence: str


def _delta_usd(amount: float) -> str:
    sign = "+" if amount > _LOSS_EPS else ("-" if amount < -_LOSS_EPS else "+")
    return f"{sign}{usd(abs(amount))}"


def _pick_plan(plans: list[dict[str, Any]], profile_name: str | None) -> dict[str, Any]:
    if not plans:
        raise ValueError("Karşılaştırılacak plan üretilemedi.")
    if profile_name:
        for p in plans:
            if p.get("name") == profile_name:
                return p
    return next((p for p in plans if p.get("is_recommended")), plans[0])


def _recommended_label(plans: list[dict[str, Any]]) -> str:
    rec = next((p for p in plans if p.get("is_recommended")), plans[0] if plans else None)
    if rec is None:
        return "-"
    return str(rec.get("display_name", plan_display_name(str(rec.get("name", "")))))


def _in_transit_components_for(state: dict[str, Any], supplier_id: str) -> tuple[str, ...]:
    found: list[str] = []
    for c in state.get("components", []):
        t = c.get("in_transit_delayed")
        if isinstance(t, dict) and t.get("supplier_id") == supplier_id:
            found.append(str(c["id"]))
    return tuple(found)


def _remaining_active_suppliers_by_comp(state: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    active_sups = [s for s in state.get("suppliers", []) if s.get("status") != "DISRUPTED"]
    result: dict[str, tuple[str, ...]] = {}
    for c in state.get("components", []):
        cid = str(c["id"])
        capable = tuple(
            str(s["id"])
            for s in active_sups
            if cid in (s.get("capabilities") or {})
            and float(s["capabilities"][cid].get("max_capacity", 0)) > 0
        )
        result[cid] = capable
    return result


def _simulate_single_from_baseline(
    base_state: dict[str, Any],
    base_rules: dict[str, Any],
    before_plan: dict[str, Any],
    before_conc: ConcentrationReport,
    recommended_before: str,
    supplier_id: str,
    *,
    profile_name: str,
    include_transit: bool,
) -> SupplierOutageImpact:
    sup_map = {str(s["id"]): s for s in base_state.get("suppliers", [])}
    if supplier_id not in sup_map:
        raise KeyError(f"Tedarikçi bulunamadı: {supplier_id}")

    sup = sup_map[supplier_id]
    sup_name = str(sup.get("name", supplier_id))
    initial_status = str(sup.get("status", "ACTIVE")).upper()
    already_disrupted = initial_status == "DISRUPTED"

    sup_conc_map = {s.supplier_id: s for s in before_conc.suppliers}
    sup_conc = sup_conc_map.get(supplier_id)
    order_line_count_before = sup_conc.line_count if sup_conc else 0
    commitment_before = sup_conc.total_commitment if sup_conc else 0.0
    share_pct_before = sup_conc.share_pct if sup_conc else 0.0
    has_orders = order_line_count_before > 0

    sup_alloc_by_comp: dict[str, int] = {}
    for ln in before_plan.get("lines", []):
        if str(ln.get("supplier")) == supplier_id:
            cid = str(ln["component"])
            sup_alloc_by_comp[cid] = sup_alloc_by_comp.get(cid, 0) + int(ln.get("qty", 0))

    existing_in_transit = _in_transit_components_for(base_state, supplier_id)
    sup_capable_cids = {
        str(cid)
        for cid, cap in (sup.get("capabilities") or {}).items()
        if isinstance(cap, dict) and float(cap.get("max_capacity", 0)) > 0
    }

    if already_disrupted:
        sim_state = clone(base_state)
        after_plan = before_plan
        after_conc = before_conc
        recommended_after = recommended_before
        cancelled_in_transit: tuple[str, ...] = ()
    else:
        sim_state = clone(base_state)
        sim_rules = clone(base_rules)
        changes: dict[str, Any] = {f"{supplier_id}.status": "DISRUPTED"}
        # Durum A: devre dışı kalan tedarikçinin yoldaki sevkiyatı da iptal edilir (include_transit açıkken)
        cancelled_list: list[str] = []
        if include_transit:
            for cid in existing_in_transit:
                changes[f"{cid}.in_transit_delayed"] = None
                cancelled_list.append(cid)
        cancelled_in_transit = tuple(cancelled_list)
        apply_scenario_changes(sim_state, sim_rules, changes)

        after_plans = build_all_plans(sim_state, sim_rules, include_transit=include_transit)
        after_plan = _pick_plan(after_plans, profile_name)
        sim_r = resolve_ybs_rules(sim_rules, sim_state)
        after_gov = evaluate_plan_governance(after_plan, sim_state, sim_r)
        after_conc = after_gov["concentration"]
        recommended_after = _recommended_label(after_plans)

    remaining_active_map = _remaining_active_suppliers_by_comp(sim_state)
    before_comps = {str(c["id"]): c for c in before_plan.get("components", [])}
    after_comps = {str(c["id"]): c for c in after_plan.get("components", [])}
    cancelled_set = set(cancelled_in_transit)

    affected: list[AffectedComponentImpact] = []
    no_alt: list[str] = []
    for c_def in base_state.get("components", []):
        cid = str(c_def["id"])
        bc = before_comps.get(cid, {})
        ac = after_comps.get(cid, {})
        unmet_b = int(bc.get("unmet", 0))
        unmet_a = int(ac.get("unmet", 0))
        unmet_d = unmet_a - unmet_b
        pen_b = float(bc.get("penalty", 0.0))
        pen_a = float(ac.get("penalty", 0.0))
        pen_d = pen_a - pen_b
        alloc_from_sup = sup_alloc_by_comp.get(cid, 0)
        had_cancelled = include_transit and (cid in cancelled_set)
        rem_active = remaining_active_map.get(cid, ())
        is_relevant_for_sup = (
            cid in sup_capable_cids or alloc_from_sup > 0 or cid in cancelled_set
        )
        no_active_alt = is_relevant_for_sup and len(rem_active) == 0
        if no_active_alt:
            no_alt.append(cid)

        if (
            alloc_from_sup > 0
            or had_cancelled
            or unmet_d != 0
            or abs(pen_d) > _LOSS_EPS
            or (not already_disrupted and no_active_alt)
        ):
            affected.append(
                AffectedComponentImpact(
                    component_id=cid,
                    criticality=str(c_def.get("criticality_level", "")),
                    unmet_before=unmet_b,
                    unmet_after=unmet_a,
                    unmet_delta=unmet_d,
                    penalty_before=round(pen_b, 2),
                    penalty_after=round(pen_a, 2),
                    penalty_delta=round(pen_d, 2),
                    allocated_from_supplier_before=alloc_from_sup,
                    had_cancelled_in_transit=had_cancelled,
                    has_no_active_alternative=no_active_alt,
                    remaining_active_suppliers=rem_active,
                )
            )

    unmet_before = int(before_plan.get("unmet_total", 0))
    unmet_after = int(after_plan.get("unmet_total", 0))
    unmet_delta = unmet_after - unmet_before

    penalty_before = float(before_plan.get("penalty_total", 0.0))
    penalty_after = float(after_plan.get("penalty_total", 0.0))
    penalty_delta = penalty_after - penalty_before

    spend_before = float(before_plan.get("spend", 0.0))
    spend_after = float(after_plan.get("spend", 0.0))
    spend_delta = spend_after - spend_before

    total_loss_before = float(before_plan.get("total_loss", spend_before + penalty_before))
    total_loss_after = float(after_plan.get("total_loss", spend_after + penalty_after))
    total_loss_delta = total_loss_after - total_loss_before

    hhi_before = float(before_conc.supplier_hhi)
    hhi_after = float(after_conc.supplier_hhi)
    hhi_delta = round(hhi_after - hhi_before, 1)

    worsens_plan = (
        not already_disrupted
        and (
            total_loss_delta > _LOSS_EPS
            or unmet_delta > 0
            or penalty_delta > _LOSS_EPS
        )
    )
    has_negative_delta = (
        not already_disrupted
        and (
            total_loss_delta < -_LOSS_EPS
            or unmet_delta < 0
            or penalty_delta < -_LOSS_EPS
        )
    )
    divergent_loss_and_unmet = (
        (total_loss_delta > _LOSS_EPS and unmet_delta < 0)
        or (total_loss_delta < -_LOSS_EPS and unmet_delta > 0)
    )

    if already_disrupted:
        if include_transit and existing_in_transit:
            joined = ", ".join(existing_in_transit)
            status_note = (
                f"{supplier_id} mevcut senaryoda zaten DISRUPTED (devre dışı) durumunda; "
                f"ek kesinti farkı 0'dır. Not: bu tedarikçiye ait gecikmiş yoldaki sevkiyat "
                f"kayıtları mevcut planda takip edilmektedir ({joined})."
            )
        else:
            status_note = (
                f"{supplier_id} mevcut senaryoda zaten DISRUPTED (devre dışı) durumunda; "
                "yeni sipariş havuzunda yer almadığı için ek kesinti farkı 0'dır."
            )
    elif not has_orders and not (include_transit and cancelled_in_transit):
        if unmet_delta == 0 and abs(penalty_delta) <= _LOSS_EPS and abs(total_loss_delta) <= _LOSS_EPS:
            status_note = (
                f"{supplier_id} tedarikçisinin mevcut planda siparişi yok; "
                "devre dışı kalması mevcut planı etkilemiyor (fark 0)."
            )
        else:
            status_note = (
                f"{supplier_id} tedarikçisinin mevcut planda siparişi yok; "
                "ancak aday havuzundan çıkması skor normalizasyonunu değiştirdi."
            )
    elif not has_orders and include_transit and cancelled_in_transit:
        joined = ", ".join(cancelled_in_transit)
        status_note = (
            f"{supplier_id} tedarikçisinin yeni acil siparişi yoktu; ancak Durum A gereği "
            f"yoldaki sevkiyatları iptal edildi ({joined})."
        )
    elif include_transit and cancelled_in_transit:
        joined = ", ".join(cancelled_in_transit)
        status_note = (
            f"{supplier_id} devre dışı bırakıldı ve Durum A gereği yoldaki sevkiyatları "
            f"iptal edildi ({joined})."
        )
    else:
        status_note = f"{supplier_id} aktif havuzdan çıkarılarak plan yeniden hesaplandı."

    return SupplierOutageImpact(
        supplier_id=supplier_id,
        supplier_name=sup_name,
        initial_status=initial_status,
        already_disrupted=already_disrupted,
        profile_name=profile_name,
        include_transit=include_transit,
        in_transit_mode_label=WORST_CASE_IN_TRANSIT_LABEL,
        has_orders=has_orders,
        order_line_count_before=order_line_count_before,
        commitment_before=round(commitment_before, 2),
        share_pct_before=round(share_pct_before, 2),
        supplier_hhi_before=hhi_before,
        supplier_hhi_after=hhi_after,
        supplier_hhi_delta=hhi_delta,
        unmet_before=unmet_before,
        unmet_after=unmet_after,
        unmet_delta=unmet_delta,
        penalty_before=round(penalty_before, 2),
        penalty_after=round(penalty_after, 2),
        penalty_delta=round(penalty_delta, 2),
        spend_before=round(spend_before, 2),
        spend_after=round(spend_after, 2),
        spend_delta=round(spend_delta, 2),
        total_loss_before=round(total_loss_before, 2),
        total_loss_after=round(total_loss_after, 2),
        total_loss_delta=round(total_loss_delta, 2),
        recommended_plan_before=recommended_before,
        recommended_plan_after=recommended_after,
        affected_components=tuple(affected),
        no_active_alternative_components=tuple(no_alt),
        cancelled_in_transit_components=cancelled_in_transit,
        existing_in_transit_components=existing_in_transit,
        worsens_plan=worsens_plan,
        has_negative_delta=has_negative_delta,
        divergent_loss_and_unmet=divergent_loss_and_unmet,
        status_note=status_note,
        negative_delta_note=NEGATIVE_DELTA_EXPLANATION if has_negative_delta else None,
    )


def simulate_supplier_outage(
    state: dict[str, Any],
    rules: dict[str, Any],
    supplier_id: str,
    *,
    profile_name: str | None = None,
    include_transit: bool = False,
) -> SupplierOutageImpact:
    """Seçilen tek tedarikçi devre dışı kalırsa oluşacak etkiyi derin kopya üzerinde hesaplar."""
    base_state = clone(state)
    base_rules = clone(rules)
    before_plans = build_all_plans(base_state, base_rules, include_transit=include_transit)
    before_plan = _pick_plan(before_plans, profile_name)
    resolved_profile = str(before_plan["name"])
    before_r = resolve_ybs_rules(base_rules, base_state)
    before_gov = evaluate_plan_governance(before_plan, base_state, before_r)
    before_conc = before_gov["concentration"]
    recommended_before = _recommended_label(before_plans)

    return _simulate_single_from_baseline(
        base_state,
        base_rules,
        before_plan,
        before_conc,
        recommended_before,
        supplier_id,
        profile_name=resolved_profile,
        include_transit=include_transit,
    )


def summarize_supplier_outages(
    state: dict[str, Any],
    rules: dict[str, Any],
    *,
    profile_name: str | None = None,
    include_transit: bool = False,
) -> SupplierOutageSummary:
    """Tüm tedarikçiler için derin kopya üzerinde kesinti etkisini hesaplar ve en yüksek etkiliyi özetler.

    En yüksek etkili tedarikçi yalnızca kötüleşme yaratan aktif tedarikçiler arasından seçilir.
    """
    base_state = clone(state)
    base_rules = clone(rules)
    before_plans = build_all_plans(base_state, base_rules, include_transit=include_transit)
    before_plan = _pick_plan(before_plans, profile_name)
    resolved_profile = str(before_plan["name"])
    before_r = resolve_ybs_rules(base_rules, base_state)
    before_gov = evaluate_plan_governance(before_plan, base_state, before_r)
    before_conc = before_gov["concentration"]
    recommended_before = _recommended_label(before_plans)

    impacts = tuple(
        _simulate_single_from_baseline(
            base_state,
            base_rules,
            before_plan,
            before_conc,
            recommended_before,
            str(s["id"]),
            profile_name=resolved_profile,
            include_transit=include_transit,
        )
        for s in base_state.get("suppliers", [])
    )

    active_impacts = [imp for imp in impacts if not imp.already_disrupted]
    all_disrupted = len(active_impacts) == 0
    worsening = [imp for imp in active_impacts if imp.worsens_plan]

    if all_disrupted:
        highest = None
        summary_sentence = (
            "Tüm tedarikçiler zaten devre dışı durumda; ek kesinti etkisi ölçülecek "
            "aktif tedarikçi bulunmuyor."
        )
    elif not worsening:
        highest = None
        summary_sentence = (
            "Aktif tedarikçilerin hiçbiri tek başına devre dışı kaldığında toplam kaybı, "
            "14G cezayı veya karşılanamayan açığı kötüleştirmiyor."
        )
    else:
        worsening.sort(
            key=lambda imp: (
                -(1 if imp.total_loss_delta > _LOSS_EPS else 0),
                -imp.total_loss_delta,
                -imp.unmet_delta,
                -imp.penalty_delta,
                -len(imp.no_active_alternative_components),
                imp.supplier_id,
            )
        )
        highest = worsening[0]
        if highest.divergent_loss_and_unmet:
            summary_sentence = (
                f"En yüksek etkili tedarikçi {highest.supplier_id} ({highest.supplier_name}): "
                f"14G tahmini toplam kayıp {_delta_usd(highest.total_loss_delta)} değişirken "
                f"karşılanamayan açık {highest.unmet_delta:+d} adet değişiyor "
                "(toplam kayıp ve açık farklı yönde hareket ediyor)."
            )
        else:
            summary_sentence = (
                f"En yüksek etkili tedarikçi {highest.supplier_id} ({highest.supplier_name}): "
                f"devre dışı kalması 14G tahmini toplam kaybı {_delta_usd(highest.total_loss_delta)}, "
                f"14G cezayı {_delta_usd(highest.penalty_delta)} ve karşılanamayan açığı "
                f"{highest.unmet_delta:+d} adet değiştiriyor."
            )

    return SupplierOutageSummary(
        profile_name=resolved_profile,
        include_transit=include_transit,
        in_transit_mode_label=WORST_CASE_IN_TRANSIT_LABEL,
        all_suppliers_disrupted=all_disrupted,
        active_supplier_count=len(active_impacts),
        impacts=impacts,
        highest_impact=highest,
        summary_sentence=summary_sentence,
    )
