"""ui/help_views.py - İstemle çalışan salt okunur Karar Yardımcısı arayüz paneli.

Karar ve Tahsis sekmesinde yer aldığı için ekranın en altına sabitlenen üst düzey
st.chat_input yerine satır içi st.form + st.text_input kullanır.
Yalnızca "help_" önekli session_state/widget anahtarları kullanır; mevcut state, plan,
onay kuyruğu ve AuditLog üzerinde değişiklik yapmaz.
"""

from __future__ import annotations

from typing import Any

import streamlit as st

from engine.help_engine import answer

_QUICK_PROMPTS: tuple[str, ...] = (
    "Neden Kriz Masası?",
    "Ne yapmalıyım?",
    "Planları karşılaştır",
    "Bütçeyi %30 artırırsam ne olur?",
)


def _submit_help_query(
    query: str,
    *,
    state: dict[str, Any],
    rules: dict[str, Any],
    plan: dict[str, Any],
    plans: list[dict[str, Any]],
    gov: dict[str, Any],
    include_transit: bool,
) -> str | None:
    clean = query.strip()
    if not clean:
        return "Lütfen bir soru veya kural/bileşen kodu yazın."
    try:
        res = answer(
            clean,
            state=state,
            rules=rules,
            plan=plan,
            plans=plans,
            gov=gov,
            include_transit=include_transit,
        )
    except ValueError as err:
        return str(err)
    history: list[dict[str, Any]] = st.session_state.setdefault("help_history", [])
    history.append(
        {
            "query": clean,
            "intent": res.intent,
            "text": res.text,
            "confidence": res.confidence,
            "follow_ups": tuple(res.follow_ups),
        }
    )
    return None


def render_help_assistant(
    state: dict[str, Any],
    rules: dict[str, Any],
    plan: dict[str, Any],
    plans: list[dict[str, Any]],
    gov: dict[str, Any],
    *,
    include_transit: bool | None = None,
) -> None:
    """Deterministik Karar Yardımcısı panelini çizer (yalnızca 'help_' anahtarları kullanır)."""
    with st.container(border=True, key="ad_card_help"):
        st.subheader("Karar Yardımcısı (Deterministik İstem Paneli)")
        st.caption(
            "Sorularınızı doğrudan mevcut karar motoru ve güncel YBS eşikleri üzerinden yanıtlar "
            "(LLM/dış API kullanılmaz; planları, onayları ve denetim izini değiştirmez)."
        )

        history: list[dict[str, Any]] = st.session_state.setdefault("help_history", [])
        use_transit = (
            bool(st.session_state.get("include_transit", False))
            if include_transit is None
            else bool(include_transit)
        )

        pending_query = st.session_state.pop("help_pending_query", None)
        if isinstance(pending_query, str) and pending_query.strip():
            err_msg = _submit_help_query(
                pending_query,
                state=state,
                rules=rules,
                plan=plan,
                plans=plans,
                gov=gov,
                include_transit=use_transit,
            )
            if err_msg:
                st.session_state["help_last_error"] = err_msg

        # Hızlı örnek istem butonları (4. uzun metin için genişletilmiş sütun oranı)
        q_cols = st.columns([1.1, 0.9, 1.1, 1.5])
        for idx, prompt_text in enumerate(_QUICK_PROMPTS):
            if q_cols[idx].button(prompt_text, key=f"help_quick_{idx}", width="stretch"):
                st.session_state["help_pending_query"] = prompt_text
                st.rerun()

        # Satır içi istem formu (sekme içinde konum koruması ve Enter ile gönderim için)
        with st.form(key="help_query_form", clear_on_submit=True):
            in_col, btn_col = st.columns([5, 1])
            user_query = in_col.text_input(
                "Karar Yardımcısına soru sorun",
                placeholder="Örn. Neden Kriz Masası?, P-05 nedir?, CMP-101 ne zaman biter?, bütçeyi %30 artırırsam?",
                label_visibility="collapsed",
                key="help_query_input",
            )
            submitted = btn_col.form_submit_button("Sor", key="help_submit_btn", width="stretch")

        if submitted:
            err_msg = _submit_help_query(
                user_query,
                state=state,
                rules=rules,
                plan=plan,
                plans=plans,
                gov=gov,
                include_transit=use_transit,
            )
            if err_msg:
                st.warning(err_msg)
            else:
                st.rerun()

        last_err = st.session_state.pop("help_last_error", None)
        if last_err:
            st.warning(last_err)

        if not history:
            st.caption(
                "Örnek sorular: `neden Kriz Masası?`, `P-05 nedir?`, `R-06 nedir?`, "
                "`CMP-101 ne zaman biter?`, `SUP-02 neden seçildi?`, `bütçeyi %30 artırırsam ne olur?`"
            )
            return

        for turn_idx, item in enumerate(history):
            with st.chat_message("user"):
                st.write(item["query"])
            with st.chat_message("assistant"):
                st.write(item["text"])
                follow_ups: tuple[str, ...] = tuple(item.get("follow_ups") or ())
                if follow_ups:
                    fu_cols = st.columns(len(follow_ups))
                    for fu_idx, fu_text in enumerate(follow_ups):
                        if fu_cols[fu_idx].button(
                            f"↳ {fu_text}",
                            key=f"help_followup_{turn_idx}_{fu_idx}",
                            width="stretch",
                        ):
                            st.session_state["help_pending_query"] = fu_text
                            st.rerun()

        if st.button("Soru Geçmişini Temizle", key="help_clear_btn"):
            st.session_state["help_history"] = []
            st.rerun()
