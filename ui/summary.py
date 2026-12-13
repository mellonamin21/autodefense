"""Tüm sekmelerde görünen üst özet şeridi."""
import html

import streamlit as st

ICON = {0: "🟢", 1: "🟡", 2: "🔴"}


def render_summary_strip(*, plan_name: str, gov: dict, plan: dict, critical_count: int) -> None:
    items = [
        ("Seçili plan", plan_name),
        ("Yetki seviyesi", f"{ICON[int(gov['plan_level'])]} {gov['plan_label']}"),
        ("Harcama", f"{plan['spend']:,.0f} $"),
        ("14G tükenme cezası", f"{plan['penalty_total']:,.0f} $"),
        ("En geç varış", f"{plan['max_arrival']} gün"),
        ("Kritik bileşen", str(critical_count)),
    ]
    body = "".join(f"<div><span>{html.escape(k)}</span><b>{html.escape(v)}</b></div>" for k, v in items)
    with st.container(key="ad_strip"):
        st.markdown(f'<div class="ad-strip">{body}</div>', unsafe_allow_html=True)