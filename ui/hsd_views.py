"""ui/hsd_views.py - Darboğaz uyarıları, alternatif kıyası, stok projeksiyonu, canlı etki paneli."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from engine.governance import LEVEL_LABELS, Level, usd
from engine.insights import (
    authority_flips,
    bottleneck_alerts,
    component_alternatives,
    decision_packages,
    fast_route_status,
    route_shifts,
    stockout_shifts,
    stock_projection,
)

_ICON = {Level.AUTO: "🟢", Level.MANAGER: "🟡", Level.CRISIS: "🔴"}
_MODE_TR = {"AIR": "Hava", "ROAD": "Kara", "SEA": "Deniz", "MULTIMODAL": "Çoklu-mod"}


def render_bottleneck_alerts(rows: list[dict[str, Any]]) -> None:
    msgs = bottleneck_alerts(rows)
    crit = sum(1 for r in rows if r["Durum"] == "KRİTİK")
    warn = sum(1 for r in rows if r["Durum"] == "UYARI")
    c1, c2, c3 = st.columns(3)
    c1.metric("🔴 Kritik bileşen", crit)
    c2.metric("🟠 Uyarı bileşen", warn)
    soonest = min((r["Stok ömrü (gün)"] for r in rows), default=None)
    soonest_txt = "—" if soonest is None or math.isinf(soonest) else f"{soonest} gün"
    c3.metric("En yakın stok tükenmesi", soonest_txt)
    if msgs:
        (st.error if crit else st.warning)("**Darboğaz uyarıları (en acilden):**\n\n" + "\n".join(f"- {m}" for m in msgs))
    else:
        st.success("Tüm bileşenler NORMAL stok ömrü aralığında.")


def render_alternatives(
    state: dict[str, Any],
    plan: dict[str, Any],
    weights: tuple[float, float, float],
    use_penalty: bool,
) -> None:
    st.subheader("Bileşen bazlı alternatif tedarikçi / rota kıyası")
    st.caption(
        "Seçilen bileşen için tüm tedarikçi-rota seçenekleri aynı çok kriterli skorla (maliyet · süre · risk) "
        "sıralanır. Kesintili (DISRUPTED) tedarikçiler listelenir ancak otomatik aday olmaz."
    )
    comp_ids = [c["id"] for c in state["components"]]
    comp_map = {c["id"]: c for c in state["components"]}
    cid = st.selectbox(
        "Kıyaslanacak bileşen",
        comp_ids,
        format_func=lambda x: f"{x} — {comp_map[x]['name']} ({comp_map[x]['criticality_level']})",
        key="alt_component",
    )
    comp = comp_map[cid]
    cons = comp["daily_consumption"]
    dos = comp["current_stock"] / cons if cons > 0 else float("inf")
    cov = (plan.get("coverage") or {}).get(cid, comp["target_coverage_days"])
    alts = component_alternatives(state, cid, weights, use_penalty, coverage_days=cov)
    if not alts:
        has_zero_cap = any(
            cid in (s.get("capabilities") or {})
            for s in state.get("suppliers", [])
            if s.get("status") != "DISRUPTED"
        )
        if has_zero_cap:
            st.error("Bu bileşen için aktif tedarikçi kapasitesi 0 — hiçbir tedarikçi karşılayamıyor.")
        else:
            st.info("Bu bileşen için tanımlı tedarikçi bulunmuyor.")
        return
    eligible = [a for a in alts if a["eligible"]]
    if len(eligible) < 2:
        st.warning("Dikkat: bu bileşen için 2'den az uygun alternatif var — tek kaynak riski.")

    chosen = {ln["supplier"] for ln in plan.get("lines", []) if ln["component"] == cid}
    need = alts[0]["need"]
    st.write(
        f"**Stok ömrü:** {dos:.1f} gün · **{cov:g} günlük kapsama için ihtiyaç:** {need} adet · "
        f"**Planın seçtiği tedarikçiler:** {', '.join(sorted(chosen)) or '—'}"
    )

    table = pd.DataFrame([
        {
            "Sıra": str(a["rank"]) if a["rank"] else "—",
            "Tedarikçi": a["supplier"],
            "Mod": _MODE_TR.get(a["mode"], a["mode"]),
            "Birim maliyet ($)": a["unit_cost"],
            "Etkin maliyet ($)": a["eff_cost"],
            "Teslim (gün)": a["lead_time"],
            "Kapasite": a["capacity"],
            "Tek başına yeter mi": "Evet" if a["covers_need_alone"] else "Hayır (bölünmeli)",
            "Stok bitmeden gelir mi": "Evet" if a["arrives_before_stockout"] else f"Hayır (+{a['stockout_days_gap']} gün boşluk)",
            "Rota riski": a["route_risk"],
            "Güvenilirlik": a["reliability"],
            "Skor (düşük iyi)": f"{a['score']:.3f}" if a["score"] is not None else "—",
            "Durum": "Plana dahil" if a["supplier"] in chosen else ("KESİNTİLİ — aday dışı" if not a["eligible"] else "Alternatif"),
        }
        for a in alts
    ])
    st.dataframe(table, width="stretch", hide_index=True)

    fig = go.Figure()
    max_cap = max(a["capacity"] for a in alts) or 1
    for a in alts:
        color = "#9e9e9e" if not a["eligible"] else None
        fig.add_trace(go.Scatter(
            x=[a["lead_time"]], y=[a["eff_cost"]],
            mode="markers+text",
            text=[a["supplier"]], textposition="top center",
            marker={
                "size": 14 + 46 * a["capacity"] / max_cap,
                "color": color if color else [a["route_risk"]],
                "cmin": 0, "cmax": 1, "colorscale": "RdYlGn_r",
                "line": {"width": 3 if a["supplier"] in chosen else 1, "color": "#1f77b4" if a["supplier"] in chosen else "#555"},
                "symbol": "x" if not a["eligible"] else "circle",
            },
            name=a["supplier"],
            hovertemplate=(
                f"{a['supplier']} ({a['mode']})<br>Teslim: {a['lead_time']} gün<br>"
                f"Etkin maliyet: {a['eff_cost']:,.0f} $<br>Kapasite: {a['capacity']}<br>"
                f"Rota riski: {a['route_risk']}<extra></extra>"
            ),
            showlegend=False,
        ))
    if dos != float("inf"):
        fig.add_vline(x=dos, line_dash="dash", line_color="#d62728",
                      annotation_text=f"Stok biter ({dos:.1f} g)", annotation_position="top")
    fig.update_layout(
        title="Maliyet – Süre – Risk – Kapasite (balon boyutu: kapasite, renk: rota riski, mavi çerçeve: plana dahil)",
        xaxis_title="Teslim süresi (gün)", yaxis_title="Etkin birim maliyet ($)",
        height=380, margin={"l": 20, "r": 20, "t": 60, "b": 40},
    )
    st.plotly_chart(fig, width="stretch", key=f"alt_chart_{cid}")


def render_projection(
    state: dict[str, Any],
    plan: dict[str, Any],
    include_transit: bool,
) -> None:
    st.subheader("Canlı stok projeksiyonu (müdahalesiz vs. seçilen plan)")
    comp_ids = [c["id"] for c in state["components"]]
    comp_map = {c["id"]: c for c in state["components"]}
    cid = st.selectbox(
        "Projeksiyon bileşeni",
        comp_ids,
        format_func=lambda x: f"{x} — {comp_map[x]['name']} ({comp_map[x]['criticality_level']})",
        key="proj_component",
    )
    p = stock_projection(state, plan, cid, include_transit=include_transit)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=p["days"], y=p["no_action"], name="Müdahalesiz", line={"color": "#d62728", "dash": "dash"}))
    fig.add_trace(go.Scatter(x=p["days"], y=p["with_plan"], name="Seçilen plan ile", line={"color": "#2ca02c", "width": 3}))
    fig.add_hline(y=p["safety_stock"], line_dash="dot", line_color="#ff7f0e",
                  annotation_text=f"Güvenlik stoğu ({p['safety_stock']})", annotation_position="bottom right")
    fig.add_hline(y=0, line_color="#555")
    arrivals_by_day: dict[int, list[str]] = defaultdict(list)
    for day, qty, who in p["arrivals"]:
        if day <= p["days"][-1]:
            arrivals_by_day[day].append(f"{who} +{qty}")
    for day, labels in sorted(arrivals_by_day.items()):
        fig.add_vline(
            x=day,
            line_dash="dot",
            line_color="#1f77b4",
            annotation_text=", ".join(labels),
            annotation_position="top left",
        )
    comp = comp_map[cid]
    target_days = int(comp["target_coverage_days"])
    fig.add_vline(
        x=target_days,
        line_dash="dash",
        line_color="#6c757d",
        annotation_text=f"Plan ufku ({target_days}g)",
        annotation_position="bottom left",
    )
    fig.update_layout(
        xaxis_title="Gün", yaxis_title="Stok (adet)", height=360,
        margin={"l": 20, "r": 20, "t": 30, "b": 40},
        legend={"orientation": "h", "y": 1.12},
    )
    st.plotly_chart(fig, width="stretch", key=f"proj_chart_{cid}")
    na, wp = p["first_stockout_no_action"], p["first_stockout_plan"]
    cons = float(comp["daily_consumption"])
    dos_txt = f"{comp['current_stock'] / cons:.1f} gün" if cons > 0 else "—"
    if na is None:
        st.success("Müdahalesiz bile bu ufukta stok tükenmiyor.")
    elif wp is None:
        st.success(f"Müdahalesiz stok ömrü **{dos_txt}** ({na}. günde eksik başlar); seçilen plan ile ufuk boyunca tükenme **yok**.")
    elif wp > target_days:
        st.success(
            f"{target_days} günlük plan hedefi boyunca stok tükenmesi **yok** "
            f"(ek sipariş verilmezse plan ufku sonrasında, {wp}. günde eksik başlar)."
        )
    else:
        st.warning(
            f"Müdahalesiz stok ömrü **{dos_txt}** ({na}. günde eksik başlar); "
            f"seçilen planda da {target_days} günlük hedef içinde **{wp}. günde** tükenme var "
            "(sevkiyat gecikmesi veya bütçe/kapasite kısıtı)."
        )


def render_live_impact(
    plan: dict[str, Any],
    base_plan: dict[str, Any],
    gov: dict[str, Any],
    base_gov: dict[str, Any],
    auto_limit: float,
    base_auto_limit: float,
    state: dict[str, Any] | None = None,
    base_state: dict[str, Any] | None = None,
    rules: dict[str, Any] | None = None,
) -> None:
    """Stres testi sonrası: rota değişimi + yetki geçişi + bileşen karar paketleri."""
    st.subheader("Canlı etki paneli — rota değişimi ve yetki geçişi")
    flips = authority_flips(base_gov, base_auto_limit, gov, auto_limit)

    cur, base = flips["cur_counts"], flips["base_counts"]
    m1, m2, m3 = st.columns(3)
    for col, lvl in zip((m1, m2, m3), (Level.AUTO, Level.MANAGER, Level.CRISIS)):
        col.metric(
            f"{_ICON[lvl]} {LEVEL_LABELS[lvl]} (satır)",
            cur[lvl], f"{cur[lvl] - base[lvl]:+d} (başlangıca göre)", delta_color="off",
        )

    if flips["flips"]:
        lines = []
        for f in flips["flips"]:
            lines.append(
                f"- `{f['key']}` ({usd(f['amount'])}): {_ICON[f['from']]} {LEVEL_LABELS[f['from']]} → "
                f"{_ICON[f['to']]} **{LEVEL_LABELS[f['to']]}** — {f['why']}"
            )
        (st.error if any(f["to"] == Level.CRISIS for f in flips["flips"]) else st.warning)(
            "**Yetki seviyesi değişti (başlangıç krizine göre):**\n\n" + "\n".join(lines)
        )
    else:
        st.info("Başlangıç krizine göre sipariş yetki seviyelerinde geçiş yok.")

    if state is not None and base_state is not None:
        early = stockout_shifts(base_state, state)
        if early:
            st.warning("**Stok tükenme uyarısı güncellendi:**\n\n" + "\n".join(f"- {m}" for m in early))
    if state is not None and rules is not None:
        fr = [f for f in fast_route_status(state, plan, rules) if f.get("fastest")]
        if fr:
            lines = []
            for f in fr:
                tail = (
                    f"kapasite **doldu** ({f['allocated']}/{f['capacity']}); stok bitmeden gelemeyen {f['late_qty']} adet var"
                    if f["saturated"] else
                    f"{f['allocated']}/{f['capacity']} adet kullanıldı; stok bitmeden gelemeyen {f['late_qty']} adet"
                )
                lines.append(
                    f"- `{f['component']}` (stok ömrü {f['dos']:.1f} g): en hızlı uygun rota "
                    f"**{f['fastest']} ({f['mode']}, {f['lead']} g)** — {tail}"
                )
            st.info("**⚡ Hızlı rota durumu (KRİTİK bileşenler):**\n\n" + "\n".join(lines))

    shifts = route_shifts(base_plan, plan)
    if shifts:
        st.markdown("**Rota / tedarikçi değişimi (başlangıç krizine göre):**\n\n" + "\n".join(f"- {s}" for s in shifts))
    else:
        st.caption("Rota / tedarikçi dağılımı başlangıç planıyla aynı.")