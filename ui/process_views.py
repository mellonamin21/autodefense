"""ui/process_views.py - As-Is → To-Be şeması, canlı yetki matrisi ve KPI tanımları."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from engine.governance import LEVEL_LABELS, LEVEL_OWNERS, Level, usd
from engine.insights import effective_lines, process_gain
from engine.ybs_rules import YbsRules

_ICON = {Level.AUTO: "🟢", Level.MANAGER: "🟡", Level.CRISIS: "🔴"}
_FILL = {Level.AUTO: "#c8e6c9", Level.MANAGER: "#fff59d", Level.CRISIS: "#ffcdd2"}


def _chain_dot(title: str, steps: list[tuple[str, float]], color: str) -> str:
    nodes, edges = [], []
    for i, (label, mins) in enumerate(steps):
        t = f"{mins / 60:.0f} sa" if mins >= 120 else f"{mins:.0f} dk"
        nodes.append(f'n{i} [label="{label}\\n({t})", shape=box, style="rounded,filled", fillcolor="{color}"];')
        if i:
            edges.append(f"n{i - 1} -> n{i};")
    return f'digraph G {{ rankdir=LR; labelloc=t; label="{title}"; node [fontsize=10]; ' + " ".join(nodes + edges) + " }"


def render_process_transformation(
    gov: dict[str, Any],
    rules: dict[str, Any],
    r: YbsRules,
) -> None:
    st.divider()
    st.subheader("YBS: Süreç Dönüşümü (As-Is → To-Be), Canlı Yetki Matrisi ve KPI Tanımları")

    eff = effective_lines(gov, r.auto_limit)
    active = max([gov["plan_level"], *(i["effective_level"] for i in eff)]) if eff else gov["plan_level"]
    g = process_gain(rules, int(active))

    k1, k2, k3 = st.columns(3)
    k1.metric("As-Is karar süresi (manuel)", f"{g['as_is_total_min'] / 60:.0f} saat")
    k2.metric(f"To-Be karar süresi ({LEVEL_LABELS[active]})", f"{g['to_be_total_min']:.0f} dk")
    k3.metric("Süre kazancı", f"%{g['gain_pct']:.1f}", f"≈ {g['speedup']:.0f}x hızlı", delta_color="off")
    st.caption(
        "Süreler `rules/rules.json › process_times_min` altındaki **varsayımlardır** (saha ölçümüyle güncellenmelidir). "
        "To-Be süresi = sistem adımları + aktif yetki seviyesinin SLA'sı."
    )

    tab_asis, tab_tobe = st.tabs(["As-Is (manuel süreç)", "To-Be (otonom + HITL süreç)"])
    with tab_asis:
        st.graphviz_chart(_chain_dot("Mevcut durum: talep → teklif → çoklu imza → sevkiyat", list(g["as_is"].items()), "#ffcdd2"))
        st.markdown(
            "**Darboğazlar:** bekleme süreleri (teklif toplama), onay katmanları (sıralı çoklu imza) ve "
            "bilgi kopuklukları (stok verisi ile tedarikçi kapasite/rota bilgisinin ayrı ayrı tutulması)."
        )
    with tab_tobe:
        st.graphviz_chart(_chain_dot(f"Hedef durum: aktif yetki = {LEVEL_LABELS[active]}", list(g["to_be"].items()), _FILL[active]))
        st.markdown(
            f"- 🟢 **Seviye 0:** tutar ≤ {usd(r.auto_limit)} ve rota riski ≤ {r.max_risk_auto:.2f} → sistem emri açar, `AuditLog`'a yazar, "
            f"{r.revert_window_min} dk içinde insan geri alabilir.\n"
            f"- 🟡 **Seviye 1:** {usd(r.auto_limit)} – {usd(r.manager_limit)} veya risk {r.max_risk_auto:.2f} – {r.max_risk_manager:.2f} → "
            f"yönetici onayı (SLA ≤ {r.sla_for(1)} dk).\n"
            f"- 🔴 **Seviye 2:** > {usd(r.manager_limit)}, risk > {r.max_risk_manager:.2f}, bütçe aşımı > %{r.max_overrun_pct:g} "
            f"veya kritik tükenme → Kriz Masası (SLA ≤ {r.sla_for(2)} dk)."
        )

    st.markdown("**Yetki ve Onay Matrisi (canlı — şu an tetiklenen satırlar ve plan kapısı vurgulanır)**")
    counts = {lvl: sum(1 for i in eff if i["effective_level"] == lvl) for lvl in Level}
    plan_lvl = gov["plan_level"]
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
            "İstisna / denetim": "Gerekçeli override zorunlu",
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

    def _hl(row: pd.Series) -> list[str]:
        lvl = [Level.AUTO, Level.MANAGER, Level.CRISIS][row.name]
        on = row["Şu an tetiklenen satır"] > 0 or plan_lvl == lvl
        return [f"background-color: {_FILL[lvl]}; color: #111111; font-weight: 600" if on else "" for _ in row]

    st.dataframe(matrix.style.apply(_hl, axis=1), width="stretch", hide_index=True)
    plan_total_amount = sum((float(i["amount"]) for i in gov.get("lines", [])), 0.0)
    st.caption(
        f"Plan kapısı: **{_ICON[gov['plan_level']]} {gov['plan_label']}** · "
        f"Plan toplamı {usd(plan_total_amount)} / acil bütçe {usd(r.total_budget)} · "
        f"bütçe aşımı %{gov['budget_overrun_pct']:.1f}."
    )

    t = r.kpi_targets
    st.markdown("**KPI tanımları ve hedefleri**")
    st.dataframe(
        pd.DataFrame([
            {"KPI": "Kritik Stok Tükenme Oranı (Stock-out Rate)",
             "Tanım / formül": "Tükenme yaşayan veya karşılanamayan CRITICAL bileşen sayısı ÷ toplam CRITICAL bileşen × 100",
             "Hedef": f"≤ %{t['critical_stockout_rate_max_pct']:g}"},
            {"KPI": "Ortalama Kriz Tepki / Karar Süresi",
             "Tanım / formül": "Tüm zorunlu onaylar tamamlandığında (son onay zamanı − kesinti tespit zamanı, AuditLog)",
             "Hedef": f"≤ {t['decision_time_max_min']:g} dk"},
            {"KPI": "Acil Tedarik Maliyet Sapması (%)",
             "Tanım / formül": "(Acil plan toplam maliyeti [mal + sabit nakliye] − baz mal bedeli) ÷ baz mal bedeli × 100",
             "Hedef": f"≤ %{t['cost_deviation_max_pct']:g}"},
            {"KPI": "Otonom Öneri Kabul / Override Oranı",
             "Tanım / formül": "Değiştirilmeden kabul edilen tekil öneri ÷ toplam tekil öneri × 100 (saha doğrulaması değildir)",
             "Hedef": f"≥ %{t['autonomy_accuracy_min_pct']:g}"},
            {"KPI": "Otonom Sipariş Payı (bilgi)",
             "Tanım / formül": "Otonom yürütülebilir Seviye 0 satır sayısı ÷ toplam sipariş satırı × 100",
             "Hedef": "bilgi"},
        ]),
        width="stretch", hide_index=True,
    )