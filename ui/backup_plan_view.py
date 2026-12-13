"""ui/backup_plan_view.py - Aktif plandaki CRITICAL satırlar için salt okunur Hazır B Planı paneli.

Bu panel state, aktif plan, onay kuyruğu ve denetim izi üzerinde hiçbir değişiklik
yapmaz ve devreye alma düğmesi içermez.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import json
import math
from typing import Any

import pandas as pd
import streamlit as st

from engine.audit import APPROVE, AUTO, OVERRIDE, REJECT, REVERT
from engine.backup_plan import (
    PANEL_NOTES,
    STATUS_NONE,
    STATUS_PARTIAL,
    BackupLineResult,
    BackupPlanReport,
    build_backup_plan,
)
from engine.governance import usd

_EPS = 1e-9
_DECISION_ACTIONS = frozenset({AUTO, APPROVE, OVERRIDE, REVERT, REJECT})


def _fmt_signed_usd(amount: float) -> str:
    if abs(amount) <= _EPS:
        return "0 $"
    sign = "+" if amount > 0 else "-"
    return f"{sign}{usd(abs(amount))}"


def _fmt_days(val: float) -> str:
    if not math.isfinite(val):
        return "∞"
    return f"{val:.1f}".replace(".", ",")


def _format_backups_cell(line: BackupLineResult) -> str:
    if not line.backups:
        return f"Yedek yok ({line.unmet_qty} adet açık)"
    parts = [f"{b.supplier_id}: {b.qty} adet" for b in line.backups]
    joined = " + ".join(parts)
    if line.status == STATUS_PARTIAL:
        return f"{joined} ({line.unmet_qty} adet açık)"
    return joined


def _format_shipping_cell(line: BackupLineResult) -> str:
    if not line.backups:
        return "—"
    if not line.new_backup_suppliers or line.added_fixed_shipping_usd <= _EPS:
        return "0 $"
    joined = ", ".join(line.new_backup_suppliers)
    return f"+{usd(line.added_fixed_shipping_usd)} ({joined})"


def _format_arrival_cell(line: BackupLineResult) -> str:
    if line.arrival_days is None:
        return "—"
    if line.min_arrival_days is not None and line.min_arrival_days != line.arrival_days:
        return f"{line.arrival_days} gün (ilk {line.min_arrival_days})"
    return f"{line.arrival_days} gün"


def _format_gap_cell(line: BackupLineResult) -> str:
    dos_txt = _fmt_days(line.days_of_supply)
    if line.stockout_gap_days is None:
        return f"Stok {dos_txt} g / —"
    gap_txt = _fmt_days(line.stockout_gap_days)
    return f"{gap_txt} gün (stok {dos_txt} g)"


def _format_budget_cell(line: BackupLineResult) -> str:
    if line.budget_exceeded:
        return f"Bütçe aşımı (+{usd(line.budget_overrun_usd)})"
    if line.status == STATUS_NONE and not line.budget_exceeded:
        return "—"
    return "Bütçe içinde"


def _read_session_excluded_pairs() -> frozenset[tuple[str, str]]:
    """Oturumda reddedilmiş (bileşen, tedarikçi) çiftlerini salt okunur biçimde toplar."""
    pairs: set[tuple[str, str]] = set()

    raw_pairs = st.session_state.get("ds_excluded_pairs")
    if raw_pairs:
        for item in raw_pairs:
            if isinstance(item, (tuple, list)) and len(item) == 2:
                pairs.add((str(item[0]), str(item[1])))

    audit_log = st.session_state.get("ybs_audit_log")
    if audit_log is not None:
        epoch_idx = int(st.session_state.get("ds_audit_epoch_idx", 0))
        entries = getattr(audit_log, "entries", ())
        scoped = entries[epoch_idx:] if epoch_idx > 0 else entries
        latest_by_target: dict[str, str] = {}
        for entry in scoped:
            action = getattr(entry, "action", "")
            target = getattr(entry, "target", "")
            if action in _DECISION_ACTIONS and target:
                latest_by_target[str(target)] = str(action)
        for target, action in latest_by_target.items():
            if action == REJECT and "/" in target:
                cid, sid = target.split("/", 1)
                pairs.add((cid, sid))

    return frozenset(pairs)


@st.cache_data(show_spinner=False)
def _cached_backup_plan(
    plan_json: str,
    state_json: str,
    rules_json: str,
    excluded_sorted: tuple[tuple[str, str], ...],
) -> BackupPlanReport:
    return build_backup_plan(
        json.loads(plan_json),
        json.loads(state_json),
        json.loads(rules_json),
        excluded_pairs=excluded_sorted,
    )


def _rules_payload_for_cache(rules: Mapping[str, Any] | Any) -> dict[str, Any]:
    if hasattr(rules, "total_budget"):
        profiles_out: dict[str, Any] = {}
        raw_profs = getattr(rules, "profiles", {}) or {}
        raw_pen = getattr(rules, "profile_use_penalty", {}) or {}
        for name, w in raw_profs.items():
            entry = dict(w) if isinstance(w, Mapping) else w
            if isinstance(entry, dict) and name in raw_pen:
                entry["use_penalty"] = bool(raw_pen[name])
            profiles_out[str(name)] = entry
        return {
            "total_budget": float(getattr(rules, "total_budget")),
            "profiles": profiles_out,
        }
    if isinstance(rules, Mapping):
        out: dict[str, Any] = {}
        for k in ("total_budget", "total_emergency_budget_usd", "profiles"):
            if k in rules:
                out[k] = rules[k]
        return out
    return {}


def render_backup_plan_panel(
    active_plan: Mapping[str, Any],
    state: Mapping[str, Any],
    rules: Mapping[str, Any] | Any,
    *,
    excluded_pairs: Iterable[tuple[str, str]] | None = None,
) -> None:
    """Aktif planın CRITICAL sipariş satırları için salt okunur Hazır B Planı panelini çizer."""
    effective_excluded = (
        frozenset((str(cid), str(sid)) for cid, sid in excluded_pairs)
        if excluded_pairs is not None
        else _read_session_excluded_pairs()
    )

    with st.container(border=True, key="ad_card_backup"):
        st.subheader("Hazır B Planı — Kritik Sipariş Yedekleri (Salt Okunur)")
        st.caption(
            " · ".join(PANEL_NOTES)
            + ". Bu panel salt okunurdur; plan rakamlarını, onayları ve denetim izini değiştirmez."
        )

        try:
            plan_snap = {
                "name": active_plan.get("name", ""),
                "weights": list(active_plan["weights"]) if active_plan.get("weights") is not None else None,
                "spend": float(active_plan.get("spend", 0.0)),
                "lines": list(active_plan.get("lines") or []),
            }
            report = _cached_backup_plan(
                json.dumps(plan_snap, sort_keys=True, ensure_ascii=False),
                json.dumps(dict(state), sort_keys=True, ensure_ascii=False),
                json.dumps(_rules_payload_for_cache(rules), sort_keys=True, ensure_ascii=False),
                tuple(sorted(effective_excluded)),
            )
        except (TypeError, ValueError) as exc:
            st.warning(f"Hazır B Planı hesaplanamadı: {exc}")
            return

        if not report.lines:
            st.info("Aktif planda CRITICAL seviyede sipariş satırı bulunmuyor.")
            return

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Kritik Sipariş Satırı", len(report.lines))
        c2.metric("Tam Yedekli", report.full_count)
        c3.metric("Kısmi Yedekli", report.partial_count)
        c4.metric("Yedeksiz", report.none_count)

        rows = [
            {
                "Kritik Satır": ln.line_key,
                "Düşen Tedarikçi": f"{ln.dropped_supplier_id} — {ln.dropped_supplier_name}",
                "Sipariş (adet)": ln.ordered_qty,
                "Durum": ln.status,
                "Yedekler (adet)": _format_backups_cell(ln),
                "Karşılanamayan (adet)": ln.unmet_qty,
                "Ek Mal Bedeli ($)": None if ln.status == STATUS_NONE else round(float(ln.extra_goods_cost_usd), 2),
                "Yeni Sabit Nakliye ($)": _format_shipping_cell(ln),
                "Yedek Varış (gün)": _format_arrival_cell(ln),
                "Boşluk (en geç yedek)": _format_gap_cell(ln),
                "Bütçe Durumu (Tedarikçi)": _format_budget_cell(ln),
            }
            for ln in report.lines
        ]
        st.dataframe(
            pd.DataFrame(rows),
            width="stretch",
            hide_index=True,
            column_config={
                "Ek Mal Bedeli ($)": st.column_config.NumberColumn(format="%+,.0f $"),
            },
        )

        if any(ln.status != STATUS_NONE and ln.extra_goods_cost_usd < -_EPS for ln in report.lines):
            st.caption(
                "Not: Eksi tutar, yedeğin birim maliyetinin plandakinden düşük olduğunu gösterir; "
                "plan fiyatın yanında süre ve riske göre seçildiği için varış günü ve boşluk sütununa bakın."
            )

        unmet_lines = [ln for ln in report.lines if ln.unmet_qty > 0]
        if len(unmet_lines) > 3:
            total_unmet_units = sum(ln.unmet_qty for ln in unmet_lines)
            st.warning(
                f"Yedek kapasitesi yetersiz kalan {len(unmet_lines)} kritik satır var "
                f"(toplam {total_unmet_units} adet karşılanamıyor)."
            )
            with st.expander(
                f"Yedek kapasitesi yetersiz kalan satırlar ({len(unmet_lines)} satır)",
                expanded=False,
            ):
                for ln in unmet_lines:
                    st.write(f"• {ln.line_key} ({ln.status}): {ln.unmet_qty} adet karşılanamıyor")
        elif unmet_lines:
            unmet_summary = "; ".join(
                f"{ln.line_key} ({ln.status}): {ln.unmet_qty} adet karşılanamıyor"
                for ln in unmet_lines
            )
            st.warning(f"Yedek kapasitesi yetersiz kalan kritik satırlar: {unmet_summary}.")

        if len(report.budget_warnings) > 2:
            exceeded_imps = [imp for imp in report.supplier_budget_impacts if imp.budget_exceeded]
            top_imp = max(exceeded_imps, key=lambda imp: imp.budget_overrun_usd)
            st.warning(
                f"Bütçe aşımı uyarısı — {len(report.budget_warnings)} tedarikçinin tekil düşüşünde "
                f"güncel bütçe tavanı ({usd(report.total_budget_usd)}) aşılıyor "
                f"(en yüksek aşım: {top_imp.dropped_supplier_id}, +{usd(top_imp.budget_overrun_usd)})."
            )
            with st.expander(
                f"Tedarikçi bazlı bütçe aşımı detayları ({len(report.budget_warnings)} tedarikçi)",
                expanded=False,
            ):
                for warning_msg in report.budget_warnings:
                    st.write(f"• {warning_msg}")
        else:
            for warning_msg in report.budget_warnings:
                st.warning(f"Bütçe aşımı uyarısı — {warning_msg}")

        if effective_excluded:
            skipped_all = sorted(
                {
                    f"{ln.component_id}/{sid}"
                    for ln in report.lines
                    for sid in ln.excluded_rejected_suppliers
                }
            )
            if skipped_all:
                st.caption(
                    "Oturumda reddedildiği için yedek olarak önerilmeyen çiftler: "
                    + ", ".join(skipped_all)
                )

        st.caption(
            f"Bütçe kontrolü güncel tavan ({usd(report.total_budget_usd)}) ve düşen tedarikçi bazında yapılır: "
            "o tedarikçinin tüm kritik satırlarının ek mal bedeli toplanır, plana yeni giren her tedarikçinin "
            "sabit nakliyesi yalnızca bir kez sayılır."
        )
