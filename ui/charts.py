"""ui/charts.py - Tüm AUTODEFENSE Plotly grafikleri ve ortak kurumsal tema yardımcısı."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
import math
from typing import Any

import plotly.graph_objects as go

from engine.governance import LEVEL_LABELS, component_status, usd
from engine.plans import plan_display_name
from engine.tradeoff import (
    CAUSE_BUDGET,
    CAUSE_CAPACITY,
    CAUSE_LEAD_TIME,
    CAUSE_MIXED,
    CAUSE_PROFILE,
    CAUSE_UNKNOWN,
    BudgetTradeoffAnalysis,
    StockoutRootCause,
)
from engine.ybs_rules import YbsRules
from ui.theme import FONT_STACK, PALETTE

SPEND_COLOR = PALETTE["accent"]       # #1f5fa8
PENALTY_COLOR = PALETTE["error"]      # #b42318
BUDGET_LINE_COLOR = PALETTE["warn"]   # #a8620a
OK_COLOR = PALETTE["ok"]              # #1b7f4b
MUTED_COLOR = PALETTE["muted"]        # #5b6678
GRID_COLOR = PALETTE["line"]          # #d9dfe7
INK_COLOR = PALETTE["ink"]            # #12213a

STATUS_COLORS: dict[str, str] = {
    "KRİTİK": PALETTE["error"],
    "UYARI": PALETTE["warn"],
    "NORMAL": PALETTE["ok"],
}

CAUSE_COLORS: dict[str, str] = {
    CAUSE_BUDGET: PALETTE["accent"],
    CAUSE_CAPACITY: PALETTE["error"],
    CAUSE_LEAD_TIME: PALETTE["warn"],
    CAUSE_PROFILE: "#635bff",
    CAUSE_MIXED: "#8f3b76",
    CAUSE_UNKNOWN: PALETTE["muted"],
}

_MODE_TR: dict[str, str] = {
    "AIR": "Hava",
    "ROAD": "Kara",
    "SEA": "Deniz",
    "MULTIMODAL": "Çoklu-mod",
}

PLOTLY_CONFIG: dict[str, Any] = {
    "displaylogo": False,
    "displayModeBar": "hover",
    "modeBarButtonsToRemove": ["lasso2d", "select2d", "autoScale2d"],
}

PLOTLY_STATIC_CONFIG: dict[str, Any] = {
    "displayModeBar": False,
}


def apply_theme(
    fig: go.Figure,
    *,
    title: str | None = None,
    height: int | None = None,
    xaxis_title: str | None = None,
    yaxis_title: str | None = None,
    margin: dict[str, int] | None = None,
    **extra_layout: Any,
) -> go.Figure:
    """Tüm Plotly grafiklerine ortak kurumsal açık tema uygular."""
    layout: dict[str, Any] = {
        "autosize": True,
        "separators": ",.",
        "paper_bgcolor": PALETTE["surface"],
        "plot_bgcolor": PALETTE["surface"],
        "font": {"family": FONT_STACK, "size": 12, "color": INK_COLOR},
        "hoverlabel": {
            "bgcolor": PALETTE["surface"],
            "bordercolor": GRID_COLOR,
            "font": {"family": FONT_STACK, "size": 12, "color": INK_COLOR},
        },
        "margin": margin or {"l": 24, "r": 24, "t": 54, "b": 40},
        "legend": {
            "orientation": "h",
            "yanchor": "bottom",
            "y": 1.02,
            "xanchor": "left",
            "x": 0.0,
            "font": {"size": 12, "color": MUTED_COLOR},
        },
    }
    if title is not None:
        layout["title"] = {
            "text": title,
            "font": {"family": FONT_STACK, "size": 14, "color": INK_COLOR},
            "x": 0.0,
            "xanchor": "left",
        }
    if height is not None:
        layout["height"] = height
    layout.update(extra_layout)
    fig.update_layout(**layout)

    fig.update_xaxes(
        showgrid=True,
        gridcolor="#edf1f6",
        gridwidth=1,
        zerolinecolor=GRID_COLOR,
        linecolor=GRID_COLOR,
        tickfont={"color": MUTED_COLOR, "size": 11},
        title_font={"color": MUTED_COLOR, "size": 12},
    )
    fig.update_yaxes(
        showgrid=True,
        gridcolor="#edf1f6",
        gridwidth=1,
        zerolinecolor=GRID_COLOR,
        linecolor=GRID_COLOR,
        tickfont={"color": MUTED_COLOR, "size": 11},
        title_font={"color": MUTED_COLOR, "size": 12},
    )
    if xaxis_title is not None:
        fig.update_xaxes(title_text=xaxis_title)
    if yaxis_title is not None:
        fig.update_yaxes(title_text=yaxis_title)
    return fig


def _plan_label(plan: Mapping[str, Any]) -> str:
    return str(plan.get("display_name") or plan_display_name(str(plan.get("name", "Plan"))))


# ---------------------------------------------------------------------------
# YENİ GRAFİKLER (a, b, c)
# ---------------------------------------------------------------------------


def total_loss_comparison_chart(
    plans: Sequence[Mapping[str, Any]],
    total_budget: float,
    *,
    has_override: bool = False,
    selected_plan_name: str | None = None,
) -> go.Figure:
    """a) 3 plan için yığılmış sütun: harcama + 14G tükenme cezası, üstte total_loss, bütçe tavanı çizgisi."""
    raw_labels = [_plan_label(p) for p in plans]
    sel_norm = (
        plan_display_name(selected_plan_name) if selected_plan_name else None
    )
    sel_flags = [
        bool(sel_norm and (lbl == sel_norm or str(p.get("name", "")) == selected_plan_name))
        for p, lbl in zip(plans, raw_labels)
    ]
    has_sel = any(sel_flags)
    labels = [f"★ {lbl}" if is_sel else lbl for lbl, is_sel in zip(raw_labels, sel_flags)]
    spends = [float(p.get("spend", 0.0)) for p in plans]
    penalties = [float(p.get("penalty_total", 0.0)) for p in plans]
    totals = [
        float(p.get("total_loss", float(p.get("spend", 0.0)) + float(p.get("penalty_total", 0.0))))
        for p in plans
    ]

    spend_opacity = [1.0 if is_sel else 0.42 for is_sel in sel_flags] if has_sel else 1.0
    pen_opacity = [0.92 if is_sel else 0.36 for is_sel in sel_flags] if has_sel else 0.85
    border_width = [2.4 if is_sel else 0.0 for is_sel in sel_flags] if has_sel else 0.0
    border_color = [INK_COLOR if is_sel else "rgba(0,0,0,0)" for is_sel in sel_flags] if has_sel else "rgba(0,0,0,0)"

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name="Bütçe içi harcama",
            x=labels,
            y=spends,
            marker={
                "color": SPEND_COLOR,
                "opacity": spend_opacity,
                "line": {"color": border_color, "width": border_width},
            },
            hovertemplate="<b>%{x}</b><br>Harcama: %{y:,.0f} $<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            name="14G tükenme cezası",
            x=labels,
            y=penalties,
            marker={
                "color": PENALTY_COLOR,
                "opacity": pen_opacity,
                "line": {"color": border_color, "width": border_width},
            },
            hovertemplate="<b>%{x}</b><br>14G tükenme cezası: %{y:,.0f} $<extra></extra>",
        )
    )

    max_y = max([float(total_budget), *totals, 1.0])
    for lbl, tot, is_sel in zip(labels, totals, sel_flags):
        fig.add_annotation(
            x=lbl,
            y=tot,
            text=f"<b>{usd(tot)}</b>",
            showarrow=False,
            yshift=12,
            font={
                "family": FONT_STACK,
                "size": 12.5 if is_sel else 11.5,
                "color": INK_COLOR if (is_sel or not has_sel) else MUTED_COLOR,
            },
        )

    if float(total_budget) > 1e-9:
        fig.add_hline(
            y=float(total_budget),
            line_dash="dash",
            line_color=BUDGET_LINE_COLOR,
            line_width=2,
            annotation_text=f"Bütçe tavanı ({usd(float(total_budget))})",
            annotation_position="top left",
            annotation_font={"family": FONT_STACK, "size": 11, "color": BUDGET_LINE_COLOR},
        )

    title = "Toplam kayıp karşılaştırması"
    if has_sel and sel_norm:
        title += f" — Seçili: {sel_norm}"
    if has_override:
        title += " (baz motor planları)"

    rev = (
        f"loss|{sel_norm}|{has_override}|{round(float(total_budget), 2)}|"
        f"{tuple((round(s, 2), round(p, 2), round(t, 2)) for s, p, t in zip(spends, penalties, totals))}"
    )
    apply_theme(
        fig,
        title=title,
        height=340,
        yaxis_title="Tutar ($)",
        barmode="stack",
        datarevision=rev,
        margin={"l": 24, "r": 24, "t": 54, "b": 60},
        legend={
            "orientation": "h",
            "yanchor": "top",
            "y": -0.18,
            "xanchor": "center",
            "x": 0.5,
            "font": {"size": 11, "color": MUTED_COLOR},
        },
    )
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(rangemode="tozero", range=[0, max_y * 1.26], tickformat=",.0f")
    return fig


def budget_utilization_chart(
    plans: Sequence[Mapping[str, Any]],
    total_budget: float,
    *,
    has_override: bool = False,
    selected_plan_name: str | None = None,
) -> go.Figure:
    """b) Plan başına yatay çubuk: harcama / bütçe (bütçe 0 ise hatasız çalışır)."""
    budget = float(total_budget)
    raw_labels = [_plan_label(p) for p in plans]
    sel_norm = (
        plan_display_name(selected_plan_name) if selected_plan_name else None
    )
    sel_flags = [
        bool(sel_norm and (lbl == sel_norm or str(p.get("name", "")) == selected_plan_name))
        for p, lbl in zip(plans, raw_labels)
    ]
    has_sel = any(sel_flags)
    labels = [f"★ {lbl}" if is_sel else lbl for lbl, is_sel in zip(raw_labels, sel_flags)]
    spends = [float(p.get("spend", 0.0)) for p in plans]

    texts: list[str] = []
    hover_texts: list[str] = []
    colors: list[str] = []
    for lbl, sp in zip(labels, spends):
        if budget > 1e-9:
            pct = (sp / budget) * 100.0
            texts.append(f"{usd(sp)} / {usd(budget)}")
            hover_texts.append(f"<b>{lbl}</b><br>Harcama: {usd(sp)} / {usd(budget)} (%{pct:.1f})")
            colors.append(PENALTY_COLOR if sp > budget + 1e-9 else SPEND_COLOR)
        else:
            texts.append(f"{usd(sp)} / {usd(0.0)}")
            hover_texts.append(f"<b>{lbl}</b><br>Harcama: {usd(sp)} / {usd(0.0)}")
            colors.append(PENALTY_COLOR if sp > 1e-9 else MUTED_COLOR)

    bar_opacity = [1.0 if is_sel else 0.42 for is_sel in sel_flags] if has_sel else 1.0
    border_width = [2.4 if is_sel else 0.0 for is_sel in sel_flags] if has_sel else 0.0
    border_color = [INK_COLOR if is_sel else "rgba(0,0,0,0)" for is_sel in sel_flags] if has_sel else "rgba(0,0,0,0)"

    fig = go.Figure(
        go.Bar(
            y=labels,
            x=spends,
            orientation="h",
            marker={
                "color": colors,
                "opacity": bar_opacity,
                "line": {"color": border_color, "width": border_width},
            },
            text=texts,
            textposition="auto",
            cliponaxis=False,
            insidetextanchor="start",
            insidetextfont={"family": FONT_STACK, "size": 11, "color": "#ffffff"},
            outsidetextfont={"family": FONT_STACK, "size": 11, "color": INK_COLOR},
            hovertext=hover_texts,
            hoverinfo="text",
            showlegend=False,
        )
    )

    max_x = max([budget, *spends, 1.0])
    if budget > 1e-9:
        fig.add_vline(
            x=budget,
            line_dash="dash",
            line_color=BUDGET_LINE_COLOR,
            line_width=2,
            annotation_text="Bütçe tavanı",
            annotation_position="bottom right" if budget < max_x * 0.92 else "bottom left",
            annotation_font={"family": FONT_STACK, "size": 11, "color": BUDGET_LINE_COLOR},
        )

    title = "Bütçe kullanımı"
    if has_sel and sel_norm:
        title += f" — Seçili: {sel_norm}"
    if has_override:
        title += " (baz motor planları)"

    rev = (
        f"util|{sel_norm}|{has_override}|{round(budget, 2)}|"
        f"{tuple((lbl, round(s, 2)) for lbl, s in zip(labels, spends))}"
    )
    apply_theme(
        fig,
        title=title,
        height=340,
        xaxis_title="Harcama ($)",
        datarevision=rev,
        margin={"l": 16, "r": 28, "t": 54, "b": 44},
    )
    fig.update_yaxes(showgrid=False, autorange="reversed")
    fig.update_xaxes(rangemode="tozero", range=[0, max_x * 1.25], tickformat=",.0f")
    return fig


def root_cause_chart(
    root_causes: Sequence[StockoutRootCause],
    *,
    top_n: int = 15,
    plan_label: str | None = None,
) -> go.Figure | None:
    """c) decompose_stockout_root_causes sonucundan yatay çubuk; boşsa None döndürür."""
    if not root_causes:
        return None

    ordered_all = sorted(
        root_causes,
        key=lambda rc: (-float(rc.base_stockout_days), -int(rc.base_unmet_qty), rc.component_id),
    )
    total_count = len(ordered_all)
    ordered = ordered_all[:top_n] if top_n > 0 else ordered_all
    y_order = [rc.component_id for rc in ordered]
    causes_seen: list[str] = []
    for rc in ordered:
        if rc.primary_cause not in causes_seen:
            causes_seen.append(rc.primary_cause)

    fig = go.Figure()
    for cause in causes_seen:
        subset = [rc for rc in ordered if rc.primary_cause == cause]
        fig.add_trace(
            go.Bar(
                name=cause,
                y=[rc.component_id for rc in subset],
                x=[float(rc.base_stockout_days) for rc in subset],
                orientation="h",
                marker_color=CAUSE_COLORS.get(cause, MUTED_COLOR),
                text=[f"{rc.base_stockout_days:.1f} gün" for rc in subset],
                textposition="outside",
                cliponaxis=False,
                textfont={"family": FONT_STACK, "size": 11, "color": INK_COLOR},
                customdata=[
                    [rc.criticality, rc.base_unmet_qty, rc.primary_cause]
                    for rc in subset
                ],
                hovertemplate=(
                    "<b>%{y}</b> (%{customdata[0]})<br>"
                    "Stoksuz gün: %{x:.2f} gün<br>"
                    "Karşılanamayan: %{customdata[1]} adet<br>"
                    "Kök neden: %{customdata[2]}<extra></extra>"
                ),
            )
        )

    max_days = max([float(rc.base_stockout_days) for rc in ordered] + [1.0])
    title = (
        f"İlk {len(ordered)} / {total_count} Bileşen — Stok Tükenme Kök Nedenleri (Gün)"
        if total_count > len(ordered)
        else "Bileşen Bazlı Stok Tükenme Kök Nedenleri (Gün)"
    )
    if plan_label:
        title += f" — {plan_label}"
    rev = f"rc|{plan_label}|{tuple((rc.component_id, round(float(rc.base_stockout_days), 2), int(rc.base_unmet_qty), rc.primary_cause) for rc in ordered)}"
    apply_theme(
        fig,
        title=title,
        height=max(260, 32 * len(ordered) + 125),
        xaxis_title="14G Stoksuz Gün",
        barmode="stack",
        datarevision=rev,
        margin={"l": 24, "r": 64, "t": 54, "b": 68},
        legend={
            "orientation": "h",
            "yanchor": "top",
            "y": -0.18,
            "xanchor": "left",
            "x": 0.0,
            "font": {"size": 11, "color": MUTED_COLOR},
        },
    )
    fig.update_yaxes(
        showgrid=False,
        categoryorder="array",
        categoryarray=y_order,
        autorange="reversed",
    )
    fig.update_xaxes(rangemode="tozero", range=[0, max_days * 1.25])
    return fig


# ---------------------------------------------------------------------------
# MEVCUT GRAFİKLER (d, e, f, g, h — ortak temaya uyarlanmış)
# ---------------------------------------------------------------------------


def stock_projection_chart(
    proj: Mapping[str, Any],
    *,
    target_days: int,
    plan_label: str | None = None,
    component_id: str | None = None,
) -> go.Figure:
    """d) Canlı stok projeksiyonu (müdahalesiz vs. seçilen plan)."""
    plan_trace_name = f"{plan_label} ile" if plan_label else "Seçilen plan ile"
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=proj["days"],
            y=proj["no_action"],
            name="Müdahalesiz",
            line={"color": PENALTY_COLOR, "dash": "dash", "width": 2},
            hovertemplate="Müdahalesiz: %{y:,.0f} adet<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=proj["days"],
            y=proj["with_plan"],
            name=plan_trace_name,
            line={"color": OK_COLOR, "width": 3},
            hovertemplate=f"{plan_trace_name}: %{{y:,.0f}} adet<extra></extra>",
        )
    )
    fig.add_hline(
        y=proj["safety_stock"],
        line_dash="dot",
        line_color=BUDGET_LINE_COLOR,
        annotation_text=f"Güvenlik stoğu ({proj['safety_stock']})",
        annotation_position="bottom right",
        annotation_font={"color": BUDGET_LINE_COLOR, "size": 11},
    )
    fig.add_hline(y=0, line_color=MUTED_COLOR, line_width=1)

    arrivals_by_day: dict[int, list[str]] = defaultdict(list)
    last_day = proj["days"][-1] if proj["days"] else 0
    for day, qty, who in proj["arrivals"]:
        if day <= last_day:
            arrivals_by_day[day].append(f"{who} +{qty}")
    for idx_arr, (day, labels) in enumerate(sorted(arrivals_by_day.items())):
        shown_lbls = labels[:2]
        if len(labels) > 2:
            shown_lbls.append(f"+{len(labels) - 2} diğer")
        fig.add_vline(
            x=day,
            line_dash="dot",
            line_color=SPEND_COLOR,
            annotation_text="<br>".join(shown_lbls),
            annotation_position="top right" if day <= 2 else "top left",
            annotation_yshift=-(idx_arr % 3) * 18,
            annotation_font={"color": SPEND_COLOR, "size": 10.5},
        )

    fig.add_vline(
        x=target_days,
        line_dash="dash",
        line_color=MUTED_COLOR,
        annotation_text=f"Plan ufku ({target_days}g)",
        annotation_position="bottom left",
        annotation_yshift=14,
        annotation_font={"color": MUTED_COLOR, "size": 11},
    )
    title: str | None = None
    if component_id and plan_label:
        title = f"{component_id} Stok Projeksiyonu — {plan_label}"
    elif plan_label:
        title = f"Stok Projeksiyonu — {plan_label}"
    rev = (
        f"proj|{plan_label}|{component_id}|{target_days}|{proj['safety_stock']}|"
        f"{tuple(proj['no_action'])}|{tuple(proj['with_plan'])}|{tuple(proj['arrivals'])}"
    )
    return apply_theme(
        fig,
        title=title,
        xaxis_title="Gün",
        yaxis_title="Stok (adet)",
        height=350,
        hovermode="x unified",
        datarevision=rev,
        margin={"l": 24, "r": 24, "t": 52 if title else 44, "b": 40},
    )


def supplier_alternatives_chart(
    alts: Sequence[Mapping[str, Any]],
    chosen: set[str],
    dos: float,
    *,
    plan_label: str | None = None,
    component_id: str | None = None,
) -> go.Figure:
    """e) Tedarikçi alternatif balon grafiği (maliyet – süre – risk – kapasite)."""
    fig = go.Figure()
    max_cap = max((a["capacity"] for a in alts), default=1) or 1
    max_lt = max((float(a["lead_time"]) for a in alts), default=1.0)
    for a in alts:
        color = "#9aa5b5" if not a["eligible"] else None
        is_chosen = a["supplier"] in chosen
        mode_lbl = _MODE_TR.get(str(a["mode"]).upper(), str(a["mode"]))
        bubble_size = 14.0 + 28.0 * math.sqrt(max(0.0, float(a["capacity"])) / max_cap)
        fig.add_trace(
            go.Scatter(
                x=[a["lead_time"]],
                y=[a["eff_cost"]],
                mode="markers+text",
                text=[a["supplier"]],
                textposition="top center",
                textfont={"family": FONT_STACK, "size": 11, "color": INK_COLOR},
                marker={
                    "size": bubble_size,
                    "color": color if color else [a["route_risk"]],
                    "cmin": 0,
                    "cmax": 1,
                    "colorscale": [
                        [0.0, OK_COLOR],
                        [0.5, "#e09f24"],
                        [1.0, PENALTY_COLOR],
                    ],
                    "line": {
                        "width": 3 if is_chosen else 1,
                        "color": SPEND_COLOR if is_chosen else MUTED_COLOR,
                    },
                    "symbol": "x" if not a["eligible"] else "circle",
                },
                name=a["supplier"],
                hovertemplate=(
                    f"<b>{a['supplier']}</b> ({mode_lbl})<br>Teslim: {a['lead_time']} gün<br>"
                    f"Etkin maliyet: {usd(float(a['eff_cost']))}<br>Kapasite: {a['capacity']} adet<br>"
                    f"Rota riski: {float(a['route_risk']):.2f}<extra></extra>"
                ),
                showlegend=False,
            )
        )
    if math.isfinite(dos):
        fig.add_vline(
            x=dos,
            line_dash="dash",
            line_color=PENALTY_COLOR,
            annotation_text=f"Stok biter ({dos:.1f} g)",
            annotation_position="top left" if dos >= max_lt * 0.75 else "top right",
            annotation_font={"color": PENALTY_COLOR, "size": 11},
        )
    title = "Maliyet – Süre – Risk – Kapasite"
    if component_id and plan_label:
        title = f"{component_id} Alternatif Tedarikçiler — {plan_label}"
    elif plan_label:
        title = f"Alternatif Tedarikçiler — {plan_label}"
    dos_rev = round(float(dos), 2) if math.isfinite(dos) else "inf"
    alts_rev = tuple(
        (
            a["supplier"],
            a["lead_time"],
            round(float(a["eff_cost"]), 2),
            a["capacity"],
            round(float(a["route_risk"]), 4),
            bool(a["eligible"]),
        )
        for a in alts
    )
    rev = f"alt|{plan_label}|{component_id}|{dos_rev}|{sorted(chosen)}|{alts_rev}"
    return apply_theme(
        fig,
        title=title,
        xaxis_title="Teslim süresi (gün)",
        yaxis_title="Etkin birim maliyet ($)",
        height=350,
        datarevision=rev,
        margin={"l": 24, "r": 24, "t": 52, "b": 40},
    )


def stock_life_chart(
    state: Mapping[str, Any],
    r: YbsRules,
    *,
    top_n: int = 10,
) -> go.Figure:
    """f) Stok ömrü / R-06 yatay çubuk grafiği."""
    comps_all = state.get("components", [])
    total_count = len(comps_all)

    def _dos(comp: Mapping[str, Any]) -> float:
        cons = float(comp.get("daily_consumption", 0.0))
        if cons <= 1e-9:
            return float("inf")
        return float(comp.get("current_stock", 0.0)) / cons

    ranked = sorted(
        comps_all,
        key=lambda c: (
            _dos(c),
            -float(c.get("daily_stockout_penalty_usd", 0.0)),
            c["id"],
        ),
    )
    comps = ranked[:top_n] if top_n > 0 else ranked
    labels = [f"{c['id']} ({c['criticality_level']})" for c in comps]
    raw_values = [_dos(c) for c in comps]
    finite_vals = [v for v in raw_values if math.isfinite(v)]
    max_x = max([*finite_vals, float(r.warning_dos), 1.0])
    plot_values = [round(v, 2) if math.isfinite(v) else round(max_x * 1.15, 2) for v in raw_values]
    text_labels = [f"{v:.1f} gün" if math.isfinite(v) else "∞ (tüketim 0)" for v in raw_values]
    hover_labels = [
        f"<b>{lbl}</b><br>Stok ömrü: {v:.2f} gün"
        if math.isfinite(v)
        else f"<b>{lbl}</b><br>Stok ömrü: ∞ (günlük tüketim 0)"
        for lbl, v in zip(labels, raw_values)
    ]
    colors = [STATUS_COLORS[component_status(v, r)] for v in raw_values]

    fig = go.Figure(
        go.Bar(
            x=plot_values,
            y=labels,
            orientation="h",
            marker_color=colors,
            text=text_labels,
            textposition="outside",
            cliponaxis=False,
            textfont={"family": FONT_STACK, "size": 11, "color": INK_COLOR},
            hovertext=hover_labels,
            hoverinfo="text",
            showlegend=False,
        )
    )
    fig.add_vline(
        x=r.critical_dos,
        line_dash="dash",
        line_color=PENALTY_COLOR,
        annotation_text=f"Kritik ≤ {r.critical_dos:g}g",
        annotation_position="top right" if r.critical_dos < max_x * 0.15 else "top left",
        annotation_font={"color": PENALTY_COLOR, "size": 11},
    )
    fig.add_vline(
        x=r.warning_dos,
        line_dash="dot",
        line_color=BUDGET_LINE_COLOR,
        annotation_text=f"Uyarı < {r.warning_dos:g}g",
        annotation_position="top right",
        annotation_yshift=-16,
        annotation_font={"color": BUDGET_LINE_COLOR, "size": 11},
    )
    title = (
        f"İlk {len(comps)} Kritik Bileşen — Stok Ömrü"
        if total_count > len(comps)
        else "Stok Ömrü (R-06)"
    )
    apply_theme(
        fig,
        title=title,
        xaxis_title="Stok Ömrü (Gün)",
        height=max(290, 34 * len(comps) + 95),
        margin={"l": 20, "r": 64, "t": 58, "b": 36},
    )
    fig.update_yaxes(showgrid=False, autorange="reversed")
    fig.update_xaxes(rangemode="tozero", range=[0, max_x * 1.35])
    return fig


def budget_tradeoff_chart(analysis: BudgetTradeoffAnalysis) -> go.Figure:
    """g) Bütçe – kritik tükenme ödünleşim eğrisi."""
    pts = analysis.points
    x_cats = [f"+%{p.step_pct:g}<br>{usd(p.budget_usd)}" for p in pts]
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=x_cats,
            y=[p.critical_stockout_days for p in pts],
            mode="lines+markers+text",
            name="Kritik Stoksuz Gün",
            text=[f"{p.critical_stockout_days:.1f}g" for p in pts],
            textposition="top center",
            textfont={"family": FONT_STACK, "size": 11, "color": INK_COLOR},
            line={"color": PENALTY_COLOR, "width": 3},
            marker={"size": 9, "color": PENALTY_COLOR},
            hovertext=[
                (
                    f"<b>Bütçe (+%{p.step_pct:g}): {usd(p.budget_usd)}</b><br>"
                    f"Toplam Maliyet: {usd(p.total_cost)} (Nakliye: {usd(p.fixed_shipping_total)})<br>"
                    f"Kritik Stoksuz Gün: {p.critical_stockout_days:.1f} gün<br>"
                    f"Kurtarılan Gün: {p.saved_critical_stockout_days:.1f} gün<br>"
                    f"Karşılanamayan: {p.total_unmet_qty} adet<br>"
                    f"Yetki: {LEVEL_LABELS[p.effective_level]}"
                )
                for p in pts
            ],
            hoverinfo="text",
        )
    )
    fig.add_trace(
        go.Bar(
            x=x_cats,
            y=[p.total_unmet_qty for p in pts],
            name="Karşılanamayan Talep (adet)",
            yaxis="y2",
            opacity=0.28,
            marker_color=SPEND_COLOR,
            hovertemplate="<b>%{x}</b><br>Karşılanamayan talep: %{y:,.0f} adet<extra></extra>",
        )
    )
    prof_disp = plan_display_name(analysis.profile)
    max_so = max((float(p.critical_stockout_days) for p in pts), default=1.0) or 1.0
    rev = (
        f"td|{analysis.profile}|"
        f"{tuple((p.step_pct, round(p.budget_usd, 2), round(p.total_cost, 2), p.critical_stockout_days, p.total_unmet_qty, int(p.effective_level)) for p in pts)}"
    )
    apply_theme(
        fig,
        title=f"Bütçe – Kritik Tükenme Ödünleşim Eğrisi — {prof_disp}",
        xaxis_title="Bütçe Seviyesi (Artış / Tavan)",
        height=380,
        datarevision=rev,
        margin={"l": 35, "r": 35, "t": 54, "b": 70},
        legend={
            "orientation": "h",
            "yanchor": "top",
            "y": -0.22,
            "xanchor": "center",
            "x": 0.5,
            "font": {"size": 11, "color": MUTED_COLOR},
        },
        yaxis={"title": "Kritik Stoksuz Gün", "rangemode": "tozero", "range": [0, max_so * 1.22]},
        yaxis2={
            "title": "Karşılanamayan Talep (Adet)",
            "overlaying": "y",
            "side": "right",
            "rangemode": "tozero",
            "showgrid": False,
            "tickfont": {"color": MUTED_COLOR, "size": 11},
            "title_font": {"color": MUTED_COLOR, "size": 12},
        },
    )
    fig.update_xaxes(type="category", showgrid=False)
    return fig


def process_flow_chart(
    title: str,
    steps: Sequence[tuple[str, float]],
    *,
    tone: str = "error",
) -> go.Figure:
    """h) As-Is / To-Be süreç adımlarını yatay Plotly akış şeması olarak çizer."""
    tone_styles = {
        "ok": (PALETTE["ok_soft"], PALETTE["ok"]),
        "warn": (PALETTE["warn_soft"], PALETTE["warn"]),
        "error": (PALETTE["error_soft"], PALETTE["error"]),
        "in": (PALETTE["accent_soft"], PALETTE["accent"]),
    }
    fill_color, border_color = tone_styles.get(tone, tone_styles["in"])
    n = len(steps)
    fig = go.Figure()

    if n > 0:
        box_w = 0.72
        for i, (label, mins) in enumerate(steps):
            if mins >= 120:
                hrs = mins / 60.0
                dur = f"{hrs:.0f} sa" if abs(hrs - round(hrs)) < 1e-6 else f"{hrs:.1f} sa"
            else:
                dur = f"{mins:.0f} dk"
            x0, x1 = i - box_w / 2.0, i + box_w / 2.0
            fig.add_shape(
                type="rect",
                x0=x0,
                x1=x1,
                y0=0.20,
                y1=0.80,
                fillcolor=fill_color,
                line={"color": border_color, "width": 1.6},
            )
            words = label.split()
            lines_lbl: list[str] = []
            cur_line = ""
            for w in words:
                if cur_line and len(cur_line) + 1 + len(w) > 18:
                    lines_lbl.append(cur_line)
                    cur_line = w
                else:
                    cur_line = f"{cur_line} {w}".strip()
            if cur_line:
                lines_lbl.append(cur_line)
            if len(lines_lbl) > 3:
                shown_lbl = lines_lbl[:3]
                shown_lbl[-1] = shown_lbl[-1][:16].rstrip() + "…"
            else:
                shown_lbl = lines_lbl
            wrapped_lbl = "<br>".join(shown_lbl)
            fig.add_annotation(
                x=i,
                y=0.60,
                text=f"<b>{wrapped_lbl}</b>",
                showarrow=False,
                font={"family": FONT_STACK, "size": 10.0, "color": INK_COLOR},
            )
            fig.add_annotation(
                x=i,
                y=0.30,
                text=f"({dur})",
                showarrow=False,
                font={"family": FONT_STACK, "size": 10.5, "color": border_color},
            )
            if i < n - 1:
                fig.add_annotation(
                    x=i + 1 - box_w / 2.0 - 0.02,
                    y=0.50,
                    ax=i + box_w / 2.0 + 0.02,
                    ay=0.50,
                    xref="x",
                    yref="y",
                    axref="x",
                    ayref="y",
                    showarrow=True,
                    arrowhead=2,
                    arrowsize=1.1,
                    arrowwidth=1.6,
                    arrowcolor=MUTED_COLOR,
                )

        # Hover desteği için şeffaf işaret noktaları
        fig.add_trace(
            go.Scatter(
                x=list(range(n)),
                y=[0.5] * n,
                mode="markers",
                marker={"size": 36, "opacity": 0.0},
                hovertext=[
                    f"<b>{lbl}</b><br>Tahmini süre: {m / 60:.1f} saat ({m:.0f} dk)"
                    if m >= 120
                    else f"<b>{lbl}</b><br>Tahmini süre: {m:.0f} dk"
                    for lbl, m in steps
                ],
                hoverinfo="text",
                showlegend=False,
            )
        )

    apply_theme(
        fig,
        title=title,
        height=185,
        margin={"l": 12, "r": 12, "t": 44, "b": 12},
    )
    fig.update_xaxes(
        range=[-0.55, max(n - 0.45, 0.55)],
        showgrid=False,
        showticklabels=False,
        zeroline=False,
        showline=False,
    )
    fig.update_yaxes(
        range=[0.0, 1.0],
        showgrid=False,
        showticklabels=False,
        zeroline=False,
        showline=False,
    )
    return fig
