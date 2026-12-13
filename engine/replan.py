"""engine/replan.py - Satır bazında kısmi onay, ret, bekletme ve kalan ihtiyacın yeniden planlanması."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .allocate import allocate_component, compute_needs
from .audit import APPROVE, AUTO, OVERRIDE, PLAN_GATE_TARGET, AuditLog
from .authority import decide
from .governance import Level, evaluate_plan_governance
from .kpi import Kpi, compute_kpis
from .override import PlanDiff, PlanSession, _plan_sig, diff_plans, rebuild_plan_from_lines
from .plans import _resolve_profiles
from .ybs_rules import resolve_ybs_rules


class LineAction(str, Enum):
    ONAYLA = "ONAYLA"
    REDDET = "REDDET"
    BEKLET = "BEKLET"


@dataclass(frozen=True, slots=True)
class LineDecision:
    line_key: str
    action: LineAction
    reason: str = ""


@dataclass(frozen=True, slots=True)
class ReplanPreview:
    before_snapshot: dict[str, Any]
    after_plan: dict[str, Any]
    after_gov: dict[str, Any]
    diff: PlanDiff
    decisions: tuple[LineDecision, ...]
    approved_keys: tuple[str, ...]
    rejected_keys: tuple[str, ...]
    pending_keys: tuple[str, ...]
    newly_created_keys: tuple[str, ...]
    required_approvals: tuple[tuple[str, Level], ...]
    approved_line_warnings: tuple[str, ...]
    committed: bool = False


def preview_partial_replan(
    active_plan: dict[str, Any],
    decisions: list[LineDecision] | tuple[LineDecision, ...],
    state: dict[str, Any],
    rules: dict[str, Any],
    *,
    previously_approved_keys: frozenset[str] | set[str] = frozenset(),
    allow_approved_change: bool = False,
    existing_excluded_pairs: frozenset[tuple[str, str]] = frozenset(),
    include_transit: bool = False,
) -> ReplanPreview:
    """Satır bazında ONAYLA/REDDET/BEKLET kararlarını önizleyip kalan talebi yeniden planlar."""
    snapshot = copy.deepcopy(active_plan)
    r = resolve_ybs_rules(rules, state)
    before_gov = evaluate_plan_governance(snapshot, state, r)
    before_lvl_map = {x["key"]: x["cumulative_level"] for x in before_gov["lines"]}

    by_key = {f"{l['component']}/{l['supplier']}": l for l in snapshot.get("lines", [])}
    dec_map: dict[str, LineDecision] = {}
    for dec in decisions:
        if dec.line_key not in by_key:
            raise ValueError(f"Karar verilen satır aktif planda bulunamadı: {dec.line_key}")
        dec_map[dec.line_key] = dec

    kept_lines: list[dict[str, Any]] = []
    excluded_pairs: set[tuple[str, str]] = set(existing_excluded_pairs)
    newly_rejected_components: set[str] = set()
    approved_keys: list[str] = []
    rejected_keys: list[str] = []
    pending_keys: list[str] = []
    normalized_decisions: list[LineDecision] = []

    for ln in snapshot.get("lines", []):
        key = f"{ln['component']}/{ln['supplier']}"
        dec = dec_map.get(key, LineDecision(key, LineAction.BEKLET))
        if key in previously_approved_keys and dec.action == LineAction.REDDET and not allow_approved_change:
            raise ValueError(
                f"Onaylanmış sipariş ({key}) sessizce reddedilemez; açık override veya değişiklik onayı gerekir."
            )
        if dec.action == LineAction.REDDET and r.override_requires_reason and not dec.reason.strip():
            raise ValueError(f"Satır reddi için gerekçe zorunludur: {key}")

        normalized_decisions.append(dec)
        if dec.action == LineAction.ONAYLA:
            kept_lines.append(copy.deepcopy(ln))
            approved_keys.append(key)
        elif dec.action == LineAction.REDDET:
            excluded_pairs.add((ln["component"], ln["supplier"]))
            newly_rejected_components.add(ln["component"])
            rejected_keys.append(key)
        else:
            kept_lines.append(copy.deepcopy(ln))
            pending_keys.append(key)

    # Reddedilen satırlardan doğan kalan talebi alternatif aktif tedarikçilere yeniden ata
    cov_map = snapshot.get("coverage") or {c["id"]: c["target_coverage_days"] for c in state["components"]}
    needs = compute_needs(state, cov_map, include_transit)
    profiles = _resolve_profiles(rules)
    plan_name = snapshot.get("name", "Dengeli (önerilen)")
    prof_w, use_penalty = profiles.get(
        plan_name, (tuple(snapshot.get("weights", (0.40, 0.30, 0.30))), plan_name != "En Ekonomik")
    )
    weights = tuple(snapshot.get("weights", prof_w))

    rebuilt_lines = list(kept_lines)

    for c in state["components"]:
        cid = c["id"]
        if cid not in newly_rejected_components:
            continue
        existing_qty = sum(int(l["qty"]) for l in rebuilt_lines if l["component"] == cid)
        remaining_need = max(0, needs[cid] - existing_qty)
        if remaining_need <= 0:
            continue
        used_qty_by_sup: dict[str, int] = {}
        for ln in rebuilt_lines:
            if ln["component"] == cid:
                used_qty_by_sup[ln["supplier"]] = used_qty_by_sup.get(ln["supplier"], 0) + int(ln["qty"])
        blocked_sups = {sid for (ecid, sid) in excluded_pairs if ecid == cid}
        avail_sups = []
        for s in state["suppliers"]:
            sid = s["id"]
            if sid in blocked_sups:
                continue
            cap_c = (s.get("capabilities") or {}).get(cid)
            if not cap_c:
                continue
            rem_cap = max(0, int(cap_c.get("max_capacity", 0)) - used_qty_by_sup.get(sid, 0))
            if rem_cap <= 0:
                continue
            s_copy = copy.deepcopy(s)
            s_copy["capabilities"][cid]["max_capacity"] = rem_cap
            avail_sups.append(s_copy)
        extra_allocs, _ = allocate_component(c, remaining_need, avail_sups, weights, use_penalty=use_penalty)
        for a in extra_allocs:
            existing = next(
                (ln for ln in rebuilt_lines if ln["component"] == cid and ln["supplier"] == a["supplier"]),
                None,
            )
            if existing is not None:
                existing["qty"] = int(existing["qty"]) + int(a["qty"])
            else:
                rebuilt_lines.append({"component": cid, **a})

    after_plan = rebuild_plan_from_lines(
        rebuilt_lines,
        state,
        rules,
        coverage=cov_map,
        include_transit=include_transit,
        plan_name=plan_name,
        weights=weights,
        unconstrained_spend=snapshot.get("unconstrained_spend"),
        unconstrained_penalty=snapshot.get("unconstrained_penalty"),
    )
    after_gov = evaluate_plan_governance(after_plan, state, r)
    plan_diff = diff_plans(snapshot, after_plan, state, rules, before_gov=before_gov, after_gov=after_gov)

    existing_keys = set(approved_keys) | set(pending_keys)
    newly_created = tuple(
        item["key"] for item in after_gov["lines"] if item["key"] not in existing_keys
    )

    approved_set = set(approved_keys) | set(previously_approved_keys)
    approved_warnings: list[str] = []
    required_approvals: list[tuple[str, Level]] = []
    for item in after_gov["lines"]:
        key = item["key"]
        lvl = item["cumulative_level"]
        if key in approved_set:
            prev_lvl = before_lvl_map.get(key, Level.AUTO)
            if lvl > prev_lvl:
                approved_warnings.append(
                    f"Onaylanmış satır {key} yeniden planlama sonrası {prev_lvl.name} -> {lvl.name} "
                    "seviyesine yükseldi; değişiklik onayı gerekir."
                )
                required_approvals.append((key, lvl))
            continue
        if lvl > Level.AUTO:
            required_approvals.append((key, lvl))

    if after_gov["plan_level"] > Level.AUTO:
        required_approvals.append((PLAN_GATE_TARGET, after_gov["plan_level"]))

    return ReplanPreview(
        before_snapshot=snapshot,
        after_plan=after_plan,
        after_gov=after_gov,
        diff=plan_diff,
        decisions=tuple(normalized_decisions),
        approved_keys=tuple(approved_keys),
        rejected_keys=tuple(rejected_keys),
        pending_keys=tuple(pending_keys),
        newly_created_keys=newly_created,
        required_approvals=tuple(required_approvals),
        approved_line_warnings=tuple(approved_warnings),
        committed=False,
    )


def commit_partial_replan(
    session: PlanSession,
    preview: ReplanPreview,
    state: dict[str, Any],
    rules: dict[str, Any],
    audit_log: AuditLog,
    *,
    actor: str,
) -> tuple[ReplanPreview, list[Kpi]]:
    """Kısmi onay/ret/bekletme planını atomik uygular ve yetki/denetim kayıtlarını işler."""
    if _plan_sig(session.active_plan) != _plan_sig(preview.before_snapshot):
        raise ValueError("Aktif plan önizlemeden sonra değişti; lütfen kısmi plan önizlemesini yenileyin.")
    r = resolve_ybs_rules(rules, state)
    before_gov = evaluate_plan_governance(preview.before_snapshot, state, r)
    before_map = {x["key"]: x for x in before_gov["lines"]}
    candidate_plan = copy.deepcopy(preview.after_plan)
    candidate_plan["authority"] = decide(candidate_plan, r.to_decide_rules())
    after_gov = evaluate_plan_governance(candidate_plan, state, r)
    after_map = {x["key"]: x for x in after_gov["lines"]}
    latest_decisions = audit_log.latest_decision_by_target()

    backup_plan = copy.deepcopy(session.active_plan)
    backup_hist_len = len(session.history)
    backup_entries_len = len(audit_log.entries)

    try:
        for dec in preview.decisions:
            item = before_map[dec.line_key]
            after_item = after_map.get(dec.line_key)
            lvl = (
                max(item["cumulative_level"], after_item["cumulative_level"])
                if after_item is not None
                else item["cumulative_level"]
            )
            if dec.action == LineAction.ONAYLA:
                prev_entry = latest_decisions.get(dec.line_key)
                if prev_entry is not None and prev_entry.action in (AUTO, APPROVE, OVERRIDE):
                    continue
                audit_log.approve(
                    dec.line_key,
                    actor,
                    lvl,
                    detail=f"Kısmi onay ile sabitlendi ({item['qty']} adet)",
                )
            elif dec.action == LineAction.REDDET:
                audit_log.reject(
                    dec.line_key,
                    actor,
                    item["cumulative_level"],
                    detail="Satır reddedildi; kalan talep yeniden planlandı",
                    reason=dec.reason,
                )
            elif dec.action == LineAction.BEKLET and dec.reason.strip():
                audit_log.hold(
                    dec.line_key,
                    actor,
                    lvl,
                    detail="Satır beklemeye alındı",
                    reason=dec.reason,
                )

        session.history.append(backup_plan)
        session.active_plan = candidate_plan
        kpis = compute_kpis(session.active_plan, state, audit_log, r, gov_result=after_gov)
    except Exception:
        session.active_plan = backup_plan
        del session.history[backup_hist_len:]
        del audit_log.entries[backup_entries_len:]
        raise

    committed = ReplanPreview(
        before_snapshot=preview.before_snapshot,
        after_plan=session.active_plan,
        after_gov=after_gov,
        diff=preview.diff,
        decisions=preview.decisions,
        approved_keys=preview.approved_keys,
        rejected_keys=preview.rejected_keys,
        pending_keys=preview.pending_keys,
        newly_created_keys=preview.newly_created_keys,
        required_approvals=preview.required_approvals,
        approved_line_warnings=preview.approved_line_warnings,
        committed=True,
    )
    return committed, kpis
