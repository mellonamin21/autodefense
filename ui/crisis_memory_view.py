"""ui/crisis_memory_view.py - Salt okunur Kriz Hafızası bilgi paneli.

Bu panel yalnızca data/kriz-hafizasi-temsili.json içindeki temsili geçmiş
kayıtları gösterir. Planları, tedarikçi skorlarını, state/rules sözlüklerini
ve yetki/onay kararlarını etkilemez.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from engine.crisis_memory import (
    DEFAULT_MEMORY_PATH,
    assess,
    compare_sentence,
    crisis_types,
    load_memory,
)

NO_IMPACT_NOTICE = "Bu panel planları ve onayları etkilemez."


def _fmt_pct(rate: float | None) -> str:
    if rate is None:
        return "—"
    return f"%{rate * 100.0:.1f}".replace(".", ",")


def _supplier_ids_ordered(memory: dict[str, Any]) -> list[str]:
    summary_ids = [
        str(item["tedarikci_id"])
        for item in memory.get("tedarikci_ozeti", [])
        if isinstance(item, dict) and item.get("tedarikci_id")
    ]
    if summary_ids:
        return summary_ids
    return sorted(
        {
            str(rec["tedarikci_id"])
            for rec in memory.get("teslimatlar", [])
            if isinstance(rec, dict) and rec.get("tedarikci_id")
        }
    )


def render_crisis_memory_panel(
    state: dict[str, Any],
    rules: dict[str, Any],
    *,
    is_synthetic: bool = False,
    memory_path: Path | str | None = None,
) -> None:
    """Plan karşılaştırmasının altında salt okunur Kriz Hafızası bilgi panelini çizer."""
    if is_synthetic:
        return

    st.divider()
    st.subheader("Kriz Hafızası (Bilgi Paneli)")

    resolved_path = DEFAULT_MEMORY_PATH if memory_path is None else memory_path
    try:
        memory = load_memory(resolved_path)
    except (OSError, ValueError) as exc:
        st.warning(
            f"Kriz hafızası verisi okunamadı; bilgi paneli gösterilemiyor ({exc}). "
            f"{NO_IMPACT_NOTICE}"
        )
        return

    st.warning(f"{memory['uyari']} **{NO_IMPACT_NOTICE}**")

    try:
        options = crisis_types(memory, rules=rules)
    except (OSError, ValueError) as exc:
        st.warning(
            f"Kriz hafızası ayarları okunamadı ({exc}). {NO_IMPACT_NOTICE}"
        )
        return

    selected_crisis = st.selectbox(
        "Geçmiş kriz türü filtresi",
        options,
        index=0,
        key="crisis_memory_type",
    )

    status_by_id = {
        str(s.get("id")): str(s.get("status", "—"))
        for s in state.get("suppliers", [])
        if isinstance(s, dict)
    }

    rows: list[dict[str, Any]] = []
    for sid in _supplier_ids_ordered(memory):
        stat = assess(memory, sid, crisis_type=selected_crisis, rules=rules)
        ci_txt = (
            f"[{_fmt_pct(stat['ci_low'])} – {_fmt_pct(stat['ci_high'])}]"
            if stat["total"] > 0
            else "—"
        )
        rows.append(
            {
                "Tedarikçi": stat["supplier_id"],
                "Ad": stat["supplier_name"],
                "Mevcut Durum": status_by_id.get(sid, "—"),
                "Zamanında / Toplam": f"{stat['on_time']}/{stat['total']}",
                "Oran": _fmt_pct(stat["on_time_rate"]),
                "%95 Güven Aralığı": ci_txt,
                "Adet Bazlı Oran": _fmt_pct(stat["unit_on_time_rate"]),
                "Veri Durumu": stat["data_label"],
            }
        )

    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

    example_text = compare_sentence(
        memory,
        "CMP-103",
        "SUP-05",
        "SUP-04",
        crisis_type=selected_crisis,
        rules=rules,
        state=state,
    )
    st.info(
        f"**Örnek geçmiş kayıt özeti (CMP-103: SUP-05 vs SUP-04):**\n\n{example_text}"
    )
