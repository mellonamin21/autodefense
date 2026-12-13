"""Tüm sekmelerde görünen sabit üst özet şeridi."""

from __future__ import annotations

import html
from typing import Any

import streamlit as st

from engine.governance import usd
from ui.theme import tag_html

ICON = {0: "🟢", 1: "🟡", 2: "🔴"}
_LEVEL_TONE = {0: "ok", 1: "wa", 2: "er"}


def render_summary_strip(
    *,
    plan_name: str,
    gov: dict[str, Any],
    plan: dict[str, Any],
    critical_count: int,
    slot: Any | None = None,
) -> None:
    """Seçili plan, yetki seviyesi, harcama, 14G ceza, en geç varış ve kritik bileşen özetini çizer."""
    lvl = int(gov["plan_level"])
    lvl_badge = tag_html(f"{ICON[lvl]} {gov['plan_label']}", _LEVEL_TONE.get(lvl, "in"))
    has_orders = bool(plan.get("lines"))
    arrival_txt = f"{plan.get('max_arrival', 0)} gün" if has_orders else "—"

    items: list[tuple[str, str, bool]] = [
        ("Seçili plan", plan_name, False),
        ("Yetki seviyesi", lvl_badge, True),
        ("Harcama", usd(float(plan.get("spend", 0.0))), False),
        ("14G tükenme cezası", usd(float(plan.get("penalty_total", 0.0))), False),
        ("En geç varış", arrival_txt, False),
        ("Kritik stok (R-06)", str(critical_count), False),
    ]
    cells = []
    for label, value, is_raw_html in items:
        val_html = value if is_raw_html else html.escape(value)
        cells.append(f"<div><span>{html.escape(label)}</span><b>{val_html}</b></div>")
    markup = f'<div class="ad-strip">{"".join(cells)}</div>'

    if slot is not None:
        slot.markdown(markup, unsafe_allow_html=True)
    else:
        with st.container(key="ad_strip"):
            st.markdown(markup, unsafe_allow_html=True)
