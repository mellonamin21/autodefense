"""ui/hsd_views.py - Darboğaz uyarıları, alternatif kıyası, stok projeksiyonu, canlı etki paneli."""

from __future__ import annotations

import html
import math
from typing import Any

import pandas as pd
import streamlit as st

from engine.governance import LEVEL_LABELS, Level, usd
from engine.insights import (
    authority_flips,
    bottleneck_alerts,
    component_alternatives,
    fast_route_status,
    route_shifts,
    stockout_shifts,
    stock_projection,
)
from engine.plans import plan_display_name
from ui.charts import PLOTLY_CONFIG, stock_projection_chart, supplier_alternatives_chart
from ui.theme import tag_html

_ICON = {Level.AUTO: "🟢", Level.MANAGER: "🟡", Level.CRISIS: "🔴"}
_MODE_TR = {"AIR": "Hava", "ROAD": "Kara", "SEA": "Deniz", "MULTIMODAL": "Çoklu-mod"}


def _render_capped_bullets(
    items: list[str],
    *,
    limit: int = 8,
    expander_label: str = "Diğer satırları göster",
    box_fn: Any | None = None,
    header: str = "",
) -> None:
    shown = items[:limit]
    rest = items[limit:]
    body = (f"{header}\n\n" if header else "") + "\n".join(shown)
    if box_fn is not None:
        box_fn(body)
    else:
        st.markdown(body)
    if rest:
        with st.expander(f"{expander_label} (+{len(rest)} kayıt daha)", expanded=False):
            st.markdown("\n".join(rest))


def render_bottleneck_alerts(rows: list[dict[str, Any]]) -> None:
    st.markdown("**Darboğaz Uyarıları**")
    msgs = bottleneck_alerts(rows)
    crit = sum(1 for r in rows if r["Durum"] == "KRİTİK")
    warn = sum(1 for r in rows if r["Durum"] == "UYARI")
    total_risky = crit + warn
    c1, c2, c3 = st.columns(3)
    c1.metric("Kritik bileşen", crit)
    c2.metric("Uyarı bileşeni", warn)
    soonest = min((r["Stok ömrü (gün)"] for r in rows), default=None)
    soonest_txt = "—" if soonest is None or math.isinf(soonest) else f"{soonest} gün"
    c3.metric("En yakın stok tükenmesi", soonest_txt)
    if msgs:
        suffix = f" (en acil {len(msgs)} / {total_risky})" if total_risky > len(msgs) else " (en acil olandan)"
        st.caption(f"Öncelikli darboğaz uyarıları{suffix}")
        items_html: list[str] = []
        for m in msgs:
            is_crit_msg = m.startswith("KRİTİK") or "KRİTİK" in m.split(":", 1)[0]
            badge = tag_html("Kritik", "er") if is_crit_msg else tag_html("Uyarı", "wa")
            clean_m = m.replace("KRİTİK — ", "").replace("UYARI — ", "")
            items_html.append(f'<div class="ad-alert-row">{badge}<span>{html.escape(clean_m)}</span></div>')
        st.markdown(f'<div class="ad-alert-list">{"".join(items_html)}</div>', unsafe_allow_html=True)
    else:
        st.markdown(
            f'<div class="ad-alert-list"><div class="ad-alert-row">{tag_html("Normal", "ok")}'
            "<span>Tüm bileşenler NORMAL stok ömrü aralığında.</span></div></div>",
            unsafe_allow_html=True,
        )


def render_alternatives(
    state: dict[str, Any],
    plan: dict[str, Any],
    weights: tuple[float, float, float],
    use_penalty: bool,
    *,
    include_transit: bool = False,
) -> None:
    st.subheader("Bileşen bazlı alternatif tedarikçi / rota kıyası")
    st.caption(
        "Seçilen bileşen için tüm tedarikçi-rota seçenekleri aynı çok kriterli skorla (maliyet · süre · risk) "
        "sıralanır. Kesintili (DISRUPTED) tedarikçiler listelenir ancak otomatik aday olmaz."
    )
    comp_ids = [c["id"] for c in state.get("components", [])]
    if not comp_ids:
        st.info("Kıyaslanacak bileşen bulunmuyor.")
        return
    comp_map = {c["id"]: c for c in state["components"]}
    cid = st.selectbox(
        "Kıyaslanacak bileşen",
        comp_ids,
        format_func=lambda x: f"{x} — {comp_map[x]['name']} ({comp_map[x]['criticality_level']})",
        key="alt_component",
    )
    comp = comp_map[cid]
    cons = float(comp["daily_consumption"])
    dos = float(comp["current_stock"]) / cons if cons > 0 else float("inf")
    cov = (plan.get("coverage") or {}).get(cid, comp["target_coverage_days"])
    alts = component_alternatives(
        state, cid, weights, use_penalty, coverage_days=cov, include_transit=include_transit
    )
    if not alts:
        has_zero_cap = any(
            cid in (s.get("capabilities") or {})
            for s in state.get("suppliers", [])
            if str(s.get("status", "")).strip().upper() != "DISRUPTED"
        )
        if has_zero_cap:
            st.error("Bu bileşen için aktif tedarikçi kapasitesi 0 — hiçbir tedarikçi karşılayamıyor.")
        else:
            st.info("Bu bileşen için tanımlı tedarikçi bulunmuyor.")
        return
    eligible = [a for a in alts if a["eligible"]]
    if len(eligible) < 2:
        st.warning("Dikkat: Bu bileşen için 2'den az uygun alternatif var — tek kaynak riski.")

    chosen = {ln["supplier"] for ln in plan.get("lines", []) if ln["component"] == cid}
    plan_disp = str(plan.get("display_name") or plan_display_name(str(plan.get("name", "Plan"))))
    need = alts[0]["need"]
    dos_txt = "∞ (tüketim 0)" if math.isinf(dos) else f"{dos:.1f} gün"
    st.caption(
        f"**{plan_disp}** · Stok ömrü: **{dos_txt}** · {cov:g}G ihtiyaç: **{need} adet** · "
        f"Seçilen tedarikçiler: **{', '.join(sorted(chosen)) or '—'}**"
    )

    fig = supplier_alternatives_chart(alts, chosen, dos, plan_label=plan_disp, component_id=cid)
    st.plotly_chart(fig, width="stretch", theme=None, config=PLOTLY_CONFIG, key=f"alt_chart_{plan_disp}_{cid}")
    st.caption(
        "Balon rengi = rota riski (yeşil düşük → kırmızı yüksek) · Boyut = kapasite · "
        "Kalın mavi çerçeve = plana dahil · `×` = kesintili."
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
            "Tek başına yeterli mi?": "Evet" if a["covers_need_alone"] else "Hayır (bölünmeli)",
            "Stok bitmeden ulaşır mı?": "Evet" if a["arrives_before_stockout"] else f"Hayır (+{a['stockout_days_gap']} gün boşluk)",
            "Rota riski": a["route_risk"],
            "Güvenilirlik": a["reliability"],
            "Skor (düşük iyi)": f"{a['score']:.3f}" if a["score"] is not None else "—",
            "Durum": "Plana dahil" if a["supplier"] in chosen else ("KESİNTİLİ — aday dışı" if not a["eligible"] else "Alternatif"),
        }
        for a in alts
    ])
    with st.expander("Alternatif tedarikçi karşılaştırma tablosu", expanded=False):
        st.dataframe(table, width="stretch", hide_index=True)


def render_projection(
    state: dict[str, Any],
    plan: dict[str, Any],
    include_transit: bool,
) -> None:
    st.subheader("Canlı stok projeksiyonu (müdahalesiz ve seçilen plan)")
    comp_ids = [c["id"] for c in state.get("components", [])]
    if not comp_ids:
        st.info("Projeksiyon çizilecek bileşen bulunmuyor.")
        return
    comp_map = {c["id"]: c for c in state["components"]}
    cid = st.selectbox(
        "Projeksiyon bileşeni",
        comp_ids,
        format_func=lambda x: f"{x} — {comp_map[x]['name']} ({comp_map[x]['criticality_level']})",
        key="proj_component",
    )
    p = stock_projection(state, plan, cid, include_transit=include_transit)
    comp = comp_map[cid]
    target_days = int(comp["target_coverage_days"])
    plan_disp = str(plan.get("display_name") or plan_display_name(str(plan.get("name", "Plan"))))
    fig = stock_projection_chart(p, target_days=target_days, plan_label=plan_disp, component_id=cid)
    st.plotly_chart(fig, width="stretch", theme=None, config=PLOTLY_CONFIG, key=f"proj_chart_{plan_disp}_{cid}")
    arr_summary = (
        ", ".join(f"{who} (+{qty} adet, {day}. gün)" for day, qty, who in p["arrivals"])
        if p["arrivals"]
        else "bu bileşen için aktif teslimat yok"
    )
    st.caption(f"**{plan_disp}** teslimatları: {arr_summary}.")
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
    """Stres testi sonrası rota değişimi, stok uyarısı kayması ve kümülatif yetki geçişleri."""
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
        lines = [
            f"- `{f['key']}` ({usd(f['amount'])}): {_ICON[f['from']]} {LEVEL_LABELS[f['from']]} → "
            f"{_ICON[f['to']]} **{LEVEL_LABELS[f['to']]}** — {f['why']}"
            for f in flips["flips"]
        ]
        _render_capped_bullets(
            lines,
            limit=8,
            expander_label="Tüm yetki geçişlerini göster",
            box_fn=st.error if any(f["to"] == Level.CRISIS for f in flips["flips"]) else st.warning,
            header="**Yetki seviyesi değişti (başlangıç krizine göre):**",
        )
    else:
        st.info("Başlangıç krizine göre sipariş yetki seviyelerinde geçiş yok.")

    if state is not None and base_state is not None:
        early = stockout_shifts(base_state, state)
        if early:
            _render_capped_bullets(
                [f"- {m}" for m in early],
                limit=8,
                expander_label="Tüm stok ömrü değişimlerini göster",
                box_fn=st.warning,
                header="**Stok tükenme uyarısı güncellendi:**",
            )
    if state is not None and rules is not None:
        fr_all = fast_route_status(state, plan, rules)
        if fr_all:
            lines = []
            for f in fr_all:
                if not f.get("fastest"):
                    lines.append(
                        f"- `{f['component']}` (stok ömrü {f['dos']:.1f} g): **uygun aktif rota yok** (tüm adaylar kesintili veya 0 kapasiteli)"
                    )
                    continue
                mode_lbl = _MODE_TR.get(str(f["mode"]).upper(), str(f["mode"]))
                tail = (
                    f"kapasite **doldu** ({f['allocated']}/{f['capacity']}); stok bitmeden gelemeyen {f['late_qty']} adet var"
                    if f["saturated"] else
                    f"{f['allocated']}/{f['capacity']} adet kullanıldı; stok bitmeden gelemeyen {f['late_qty']} adet"
                )
                lines.append(
                    f"- `{f['component']}` (stok ömrü {f['dos']:.1f} g): en hızlı uygun rota "
                    f"**{f['fastest']} ({mode_lbl}, {f['lead']} g)** — {tail}"
                )
            _render_capped_bullets(
                lines,
                limit=8,
                expander_label="Tüm kritik hızlı rota durumlarını göster",
                box_fn=st.error if any(not f.get("fastest") for f in fr_all) else st.info,
                header="**⚡ Hızlı rota durumu (KRİTİK bileşenler):**",
            )

    shifts = route_shifts(base_plan, plan)
    if shifts:
        _render_capped_bullets(
            [f"- {s}" for s in shifts],
            limit=8,
            expander_label="Tüm rota / tedarikçi değişimlerini göster",
            header="**Rota / tedarikçi değişimi (başlangıç krizine göre):**",
        )
    else:
        st.caption("Rota / tedarikçi dağılımı başlangıç planıyla aynı.")