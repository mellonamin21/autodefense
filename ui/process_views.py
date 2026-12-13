"""ui/process_views.py - As-Is → To-Be şeması ve canlı yetki matrisi."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd
import streamlit as st

from engine.governance import LEVEL_LABELS, LEVEL_OWNERS, Level, usd
from engine.insights import effective_lines, process_gain
from engine.ybs_rules import YbsRules
from ui.charts import PLOTLY_STATIC_CONFIG, process_flow_chart
from ui.theme import PALETTE

_ICON = {Level.AUTO: "🟢", Level.MANAGER: "🟡", Level.CRISIS: "🔴"}
_FILL = {Level.AUTO: PALETTE["ok_soft"], Level.MANAGER: PALETTE["warn_soft"], Level.CRISIS: PALETTE["error_soft"]}
_TONE = {Level.AUTO: "ok", Level.MANAGER: "warn", Level.CRISIS: "error"}


def render_process_transformation(
    gov: dict[str, Any],
    rules: dict[str, Any],
    r: YbsRules,
) -> None:
    eff = effective_lines(gov, r.auto_limit)
    active = gov.get("cumulative_effective_level")
    if active is None:
        active = max([gov["plan_level"], *(i["effective_level"] for i in eff)]) if eff else gov["plan_level"]
    g = process_gain(rules, int(active))

    with st.container(border=True, key="ad_card_proc_matrix"):
        st.subheader("YBS: Süreç Dönüşümü (As-Is → To-Be) ve Canlı Yetki Matrisi")
        st.markdown("**Yetki ve Onay Matrisi (canlı — tetiklenen satırlar ve plan kapısı vurgulanır)**")
        auto_ok = bool(gov.get("auto_total_allowed", True))
        counts = {
            Level.AUTO: len(gov["queue"][Level.AUTO]) if auto_ok else 0,
            Level.MANAGER: len(gov["queue"][Level.MANAGER]) + (0 if auto_ok else len(gov["queue"][Level.AUTO])),
            Level.CRISIS: len(gov["queue"][Level.CRISIS]),
        }
        plan_lvl = gov["plan_level"]
        override_note = "Gerekçeli override zorunlu" if r.override_requires_reason else "Override gerekçesi isteğe bağlı"
        matrix = pd.DataFrame([
            {
                "Seviye": f"{_ICON[Level.AUTO]} {LEVEL_LABELS[Level.AUTO]}",
                "Tutar": f"≤ {usd(r.auto_limit)}",
                "Rota riski": f"≤ {r.max_risk_auto:.2f}",
                "Bütçe sapması": "%0 (bütçe içi)",
                "Kritiklik / tükenme": "Kritik bileşende tükenme yok",
                "Onay mercii": LEVEL_OWNERS[Level.AUTO],
                "SLA (dk)": r.sla_for(0),
                "İstisna / denetim": f"Audit log + {r.revert_window_min} dk geri alma",
                "Şu an tetiklenen satır": counts[Level.AUTO],
                "Plan Kapısı": "TETİKLENDİ" if plan_lvl == Level.AUTO else "—",
            },
            {
                "Seviye": f"{_ICON[Level.MANAGER]} {LEVEL_LABELS[Level.MANAGER]}",
                "Tutar": f"{usd(r.auto_limit)} – {usd(r.manager_limit)}",
                "Rota riski": f"{r.max_risk_auto:.2f} – {r.max_risk_manager:.2f}",
                "Bütçe sapması": f"%0 – %{r.max_overrun_pct:g}",
                "Kritiklik / tükenme": "Kritik bileşende tükenme (S-05) / kapsama kısılması (P-04)",
                "Onay mercii": LEVEL_OWNERS[Level.MANAGER],
                "SLA (dk)": r.sla_for(1),
                "İstisna / denetim": override_note,
                "Şu an tetiklenen satır": counts[Level.MANAGER],
                "Plan Kapısı": "TETİKLENDİ" if plan_lvl == Level.MANAGER else "—",
            },
            {
                "Seviye": f"{_ICON[Level.CRISIS]} {LEVEL_LABELS[Level.CRISIS]}",
                "Tutar": f"> {usd(r.manager_limit)}",
                "Rota riski": f"> {r.max_risk_manager:.2f}",
                "Bütçe sapması": f"> %{r.max_overrun_pct:g}",
                "Kritiklik / tükenme": "Kritik görev kesintisi riski / önlenemeyen kritik tükenme (P-02)",
                "Onay mercii": LEVEL_OWNERS[Level.CRISIS],
                "SLA (dk)": r.sla_for(2),
                "İstisna / denetim": "Gerekçe + kriz kayıt defteri",
                "Şu an tetiklenen satır": counts[Level.CRISIS],
                "Plan Kapısı": "TETİKLENDİ" if plan_lvl == Level.CRISIS else "—",
            },
        ])

        ink_hex = PALETTE["ink"]

        def _hl(row: pd.Series) -> list[str]:
            lvl = [Level.AUTO, Level.MANAGER, Level.CRISIS][row.name]
            on = row["Şu an tetiklenen satır"] > 0 or plan_lvl == lvl
            return [f"background-color: {_FILL[lvl]}; color: {ink_hex}; font-weight: 600" if on else "" for _ in row]

        st.dataframe(matrix.style.apply(_hl, axis=1), width="stretch", hide_index=True)
        plan_total_amount = sum((float(i["amount"]) for i in gov.get("lines", [])), 0.0)
        over_pct = float(gov["budget_overrun_pct"])
        over_txt = "bütçe 0 $ (tavan aşımı)" if math.isinf(over_pct) else f"bütçe aşımı %{over_pct:.1f}"
        cum_note = (
            f" · Kümülatif uyarı: {len(gov.get('cumulative_violations', []))} (`S-06..S-08`)"
            if gov.get("cumulative_violations")
            else ""
        )
        st.caption(
            f"Plan kapısı: **{_ICON[gov['plan_level']]} {gov['plan_label']}** · "
            f"Plan toplamı {usd(plan_total_amount)} / acil bütçe {usd(r.total_budget)} · "
            f"{over_txt}{cum_note}."
        )

    speedup_txt = "Anlık" if math.isinf(g["speedup"]) else f"≈ {g['speedup']:.0f}x hızlı"
    with st.expander(
        f"Süreç Dönüşümü Akış Şemaları (As-Is {g['as_is_total_min'] / 60:.0f} sa → To-Be {g['to_be_total_min']:.0f} dk · {speedup_txt})",
        expanded=False,
    ):
        k1, k2, k3 = st.columns(3)
        k1.metric("As-Is karar süresi (manuel)", f"{g['as_is_total_min'] / 60:.0f} saat")
        k2.metric(f"To-Be karar süresi ({LEVEL_LABELS[active]})", f"{g['to_be_total_min']:.0f} dk")
        k3.metric("Süre kazancı", f"%{g['gain_pct']:.1f}", speedup_txt, delta_color="off")
        st.caption(
            "Süreler `rules/rules.json › process_times_min` altındaki **varsayımlardır** (saha ölçümüyle güncellenmelidir). "
            "To-Be süresi = sistem adımları + aktif yetki seviyesinin SLA'sı."
        )

        tab_asis, tab_tobe = st.tabs(["As-Is (manuel süreç)", "To-Be (otonom + HITL süreç)"])
        with tab_asis:
            fig_asis = process_flow_chart(
                "Mevcut durum: talep → teklif → çoklu imza → sevkiyat",
                list(g["as_is"].items()),
                tone="error",
            )
            st.plotly_chart(
                fig_asis,
                width="stretch",
                theme=None,
                config=PLOTLY_STATIC_CONFIG,
                key="process_asis_chart",
            )
            st.markdown(
                "**Darboğazlar:** Bekleme süreleri (teklif toplama), onay katmanları (sıralı çoklu imza) ve "
                "bilgi kopuklukları (stok verisi ile tedarikçi kapasite/rota bilgisinin ayrı ayrı tutulması)."
            )
        with tab_tobe:
            fig_tobe = process_flow_chart(
                f"Hedef durum: aktif yetki = {LEVEL_LABELS[active]}",
                list(g["to_be"].items()),
                tone=_TONE[active],
            )
            st.plotly_chart(
                fig_tobe,
                width="stretch",
                theme=None,
                config=PLOTLY_STATIC_CONFIG,
                key="process_tobe_chart",
            )
            st.markdown(
                f"- 🟢 **Seviye 0:** tutar ≤ {usd(r.auto_limit)} ve rota riski ≤ {r.max_risk_auto:.2f} → sistem emri açar, `AuditLog`'a yazar, "
                f"{r.revert_window_min} dk içinde insan geri alabilir.\n"
                f"- 🟡 **Seviye 1:** {usd(r.auto_limit)} – {usd(r.manager_limit)} veya risk {r.max_risk_auto:.2f} – {r.max_risk_manager:.2f} → "
                f"yönetici onayı (SLA ≤ {r.sla_for(1)} dk).\n"
                f"- 🔴 **Seviye 2:** > {usd(r.manager_limit)}, risk > {r.max_risk_manager:.2f}, bütçe aşımı > %{r.max_overrun_pct:g} "
                f"veya kritik tükenme → Kriz Masası (SLA ≤ {r.sla_for(2)} dk)."
            )
