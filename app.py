import html
import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import pandas as pd
import streamlit as st

from engine.governance import evaluate_plan_governance, usd
from engine.insights import effective_lines, enrich_components
from engine.kpi import no_action_penalty_usd
from engine.loader import (
    ORIGINAL_DATA_PATH,
    SYNTHETIC_DATA_PATH,
    SYNTHETIC_NOTICE,
    SYNTHETIC_SCENARIOS_PATH,
    clone,
    is_synthetic_dataset,
    load_rules,
    load_scenarios,
    load_state,
)
from engine.override import PlanSession
from engine.plans import _resolve_profiles, build_all_plans, plan_display_name, plan_report_csv
from engine.whatif import PRESETS, apply_scenario_changes
from engine.workflow import ApprovalWorkflow
from engine.ybs_rules import resolve_ybs_rules
from ui.backup_plan_view import render_backup_plan_panel
from ui.charts import PLOTLY_CONFIG, budget_utilization_chart, total_loss_comparison_chart
from ui.crisis_memory_view import render_crisis_memory_panel
from ui.decision_views import (
    active_audit_log_view,
    compute_plan_signature,
    render_decision_support_suite,
)
from ui.help_views import render_help_assistant
from ui.hsd_views import (
    render_alternatives,
    render_bottleneck_alerts,
    render_live_impact,
    render_projection,
)
from ui.process_views import render_process_transformation
from ui.summary import render_summary_strip
from ui.theme import inject_css, render_brand_html, tag_html
from ui.ybs_views import (
    _get_audit_log,
    _sim_now,
    render_kpi_cards,
    render_stock_life_section,
    render_ybs_dashboard,
)

ICON = {0: "🟢", 1: "🟡", 2: "🔴"}
ORIG_LABEL = "Orijinal Veri (5 bileşen, 6 tedarikçi)"
SYNTH_LABEL = "Sentetik Veri (40 bileşen, 20 tedarikçi, 60 senaryo)"
DEFAULT_SCENARIO_LABEL = "Başlangıç krizi (varsayılan)"
RESET_PREFIXES = ("rule_", "delay_", "edit_comp_", "edit_sup_", "ds_")


@st.cache_data(show_spinner=False)
def _cached_load_state(path_str: str) -> dict:
    return load_state(path_str)


@st.cache_data(show_spinner=False)
def _cached_load_rules(path_str: str) -> dict:
    return load_rules(_cached_load_state(path_str))


@st.cache_data(show_spinner=False)
def _cached_load_scenarios(path_str: str) -> list[dict]:
    return load_scenarios(path_str)


@st.cache_data(show_spinner=False)
def _cached_baseline_plans(path_str: str, include_transit: bool) -> dict[str, dict]:
    b_state = clone(_cached_load_state(path_str))
    b_rules = dict(_cached_load_rules(path_str))
    return {p["name"]: p for p in build_all_plans(b_state, b_rules, include_transit)}


def _sync_rule_widgets(target_rules: dict, target_delay: int | None = None) -> None:
    """Tarayıcıdaki React sayı/kaydırıcı widget'larının varsayılanlara kesin dönmesi için değerleri açıkça yazar."""
    st.session_state["rule_auto_limit"] = int(target_rules["auto_limit"])
    st.session_state["rule_manager_limit"] = int(target_rules["manager_limit"])
    st.session_state["rule_max_risk_auto"] = float(target_rules["max_risk_auto"])
    st.session_state["rule_max_risk_manager"] = float(target_rules["max_risk_manager"])
    st.session_state["rule_max_overrun_pct"] = int(target_rules["max_overrun_pct"])
    st.session_state["rule_total_budget"] = int(target_rules["total_budget"])
    if target_delay is not None:
        st.session_state["delay_days"] = int(target_delay)
    st.session_state["include_transit"] = False


def reset_all(
    clear_audit: bool = False,
    target_rules: dict | None = None,
    target_delay: int | None = None,
    clear_plan_selection: bool = False,
):
    for k in list(st.session_state.keys()):
        if k.startswith(RESET_PREFIXES) or k in (
            "cap_over",
            "comp_edits",
            "sup_edits",
            "active_preset",
            "active_scenario_id",
            "active_scenario_changes",
            "active_scenario_meta",
            "scenario_selector",
            "include_transit",
            "filter_comp_q",
            "filter_sup_q",
            "filter_alloc_q",
            "ybs_queue_q",
            "ybs_queue_lvl",
            "crisis_memory_type",
            "selected_edit_comp",
            "selected_edit_sup",
            "alt_component",
            "proj_component",
            "help_history",
            "help_pending_query",
            "syn_scen_cat",
            "syn_scen_q",
            "syn_scen_sel",
        ):
            del st.session_state[k]
    if target_rules is not None:
        _sync_rule_widgets(target_rules, target_delay)
    if clear_audit and "ybs_audit_log" in st.session_state:
        del st.session_state["ybs_audit_log"]
    if clear_plan_selection:
        for k in ("selected_plan_name", "plan_selection_manual", "plan_selection_auto_value"):
            st.session_state.pop(k, None)


def _mark_manual_plan_selection() -> None:
    st.session_state["plan_selection_manual"] = True


def _select_plan_from_card(plan_name: str) -> None:
    st.session_state["selected_plan_name"] = plan_name
    st.session_state["plan_selection_manual"] = True


def on_dataset_change():
    is_syn = st.session_state.get("dataset_mode") == SYNTH_LABEL
    target_path = str(SYNTHETIC_DATA_PATH if is_syn else ORIGINAL_DATA_PATH)
    new_base = _cached_load_state(target_path)
    new_rules = _cached_load_rules(target_path)
    new_delay = int(new_base.get("disruption_event", {}).get("expected_delay_days", 12))
    reset_all(clear_audit=True, target_rules=new_rules, target_delay=new_delay, clear_plan_selection=True)


def apply_preset(name, target_rules: dict, target_delay: int):
    reset_all(target_rules=target_rules, target_delay=target_delay)
    p = PRESETS[name]
    comp_edits = {}
    for cid, v in p.get("cons", {}).items():
        comp_edits.setdefault(cid, {})["daily_consumption"] = v
    for cid, v in p.get("stock", {}).items():
        comp_edits.setdefault(cid, {})["current_stock"] = v
    if comp_edits:
        st.session_state["comp_edits"] = comp_edits
    sup_edits = {}
    for sid, v in p.get("lead", {}).items():
        sup_edits.setdefault(sid, {})["lead_time_days"] = v
    if sup_edits:
        st.session_state["sup_edits"] = sup_edits
    for k, v in p.get("rule", {}).items():
        st.session_state[f"rule_{k}"] = v
    st.session_state["cap_over"] = p.get("cap", {})
    st.session_state["active_preset"] = name
    st.session_state["scenario_selector"] = name


def apply_synthetic_scenario(scenario: dict, target_state: dict, target_rules: dict, target_delay: int):
    tmp_state = clone(target_state)
    tmp_rules = dict(target_rules)
    apply_scenario_changes(tmp_state, tmp_rules, scenario["changes"])
    new_delay = int(tmp_state.get("disruption_event", {}).get("expected_delay_days", target_delay))
    reset_all(target_rules=tmp_rules, target_delay=new_delay)
    st.session_state["active_scenario_id"] = scenario["id"]
    st.session_state["active_scenario_changes"] = scenario["changes"]
    st.session_state["active_scenario_meta"] = scenario
    st.session_state["active_preset"] = f"{scenario['id']}: {scenario['name']}"


def clear_preset(target_rules: dict, target_delay: int):
    reset_all(target_rules=target_rules, target_delay=target_delay)
    st.session_state["scenario_selector"] = DEFAULT_SCENARIO_LABEL


def _on_scenario_selector_change(target_rules: dict, target_delay: int) -> None:
    chosen = st.session_state.get("scenario_selector", DEFAULT_SCENARIO_LABEL)
    if chosen == DEFAULT_SCENARIO_LABEL or chosen not in PRESETS:
        clear_preset(target_rules, target_delay)
    else:
        apply_preset(chosen, target_rules, target_delay)


def _sync_auto_le_manager_limit(default_mgr_limit: int) -> None:
    mgr_limit = int(st.session_state.get("rule_manager_limit", default_mgr_limit))
    auto_limit = int(st.session_state.get("rule_auto_limit", 0))
    if auto_limit > mgr_limit:
        st.session_state["rule_auto_limit"] = mgr_limit
        st.session_state["rule_clamp_notice"] = (
            f"Otonom limit yönetici limitini ({usd(mgr_limit)}) aşamaz; "
            f"otonom limit {usd(mgr_limit)} değerine indirildi."
        )
    else:
        st.session_state.pop("rule_clamp_notice", None)


def _sync_auto_le_manager_risk(default_mgr_risk: float) -> None:
    mgr_risk = float(st.session_state.get("rule_max_risk_manager", default_mgr_risk))
    auto_risk = float(st.session_state.get("rule_max_risk_auto", 0.0))
    if auto_risk > mgr_risk + 1e-9:
        st.session_state["rule_max_risk_auto"] = mgr_risk
        st.session_state["rule_clamp_notice"] = (
            f"Otonom risk eşiği yönetici risk eşiğini ({mgr_risk:.2f}) aşamaz; "
            f"otonom risk eşiği {mgr_risk:.2f} değerine indirildi."
        )
    else:
        st.session_state.pop("rule_clamp_notice", None)


def w_slider(label, lo, hi, default, key, **kw):
    if key in st.session_state:
        return st.slider(label, lo, hi, key=key, **kw)
    return st.slider(label, lo, hi, default, key=key, **kw)


def w_number(label, lo, hi, default, key, **kw):
    if key in st.session_state:
        return st.number_input(label, lo, hi, key=key, **kw)
    return st.number_input(label, lo, hi, default, key=key, **kw)


st.set_page_config(page_title="AUTODEFENSE - Senaryo 1", layout="wide")
inject_css()

sb = st.sidebar
sb.header("Veri Kaynağı")
dataset_choice = sb.radio(
    "Kullanılacak veri seti",
    [ORIG_LABEL, SYNTH_LABEL],
    index=0,
    key="dataset_mode",
    on_change=on_dataset_change,
)
use_synthetic = dataset_choice == SYNTH_LABEL
data_path = SYNTHETIC_DATA_PATH if use_synthetic else ORIGINAL_DATA_PATH
data_path_str = str(data_path)

base = clone(_cached_load_state(data_path_str))
base_rules = dict(_cached_load_rules(data_path_str))
base_delay_default = int(base.get("disruption_event", {}).get("expected_delay_days", 12))
is_synth = is_synthetic_dataset(base)

state = clone(base)
rules = dict(base_rules)

# 1. Lacivert üst başlık (solda AUTODEFENSE, sağda Senaryo ve Seçili plan seçicileri)
with st.container(key="ad_top"):
    top_brand_col, top_scen_col, top_plan_col = st.columns([2.4, 2.3, 1.7], vertical_alignment="center")
    top_brand_col.markdown(render_brand_html(), unsafe_allow_html=True)
    plan_picker_slot = top_plan_col.empty()

    if not use_synthetic:
        scen_options = [DEFAULT_SCENARIO_LABEL, *PRESETS.keys()]
        if st.session_state.get("scenario_selector") not in scen_options:
            st.session_state["scenario_selector"] = (
                st.session_state["active_preset"]
                if st.session_state.get("active_preset") in PRESETS
                else DEFAULT_SCENARIO_LABEL
            )
        top_scen_col.selectbox(
            "Senaryo",
            scen_options,
            key="scenario_selector",
            on_change=_on_scenario_selector_change,
            args=(base_rules, base_delay_default),
        )
    else:
        syn_scen_slot = top_scen_col.empty()
        all_scenarios = _cached_load_scenarios(str(SYNTHETIC_SCENARIOS_PATH))
        cats = ["Tümü"] + sorted({sc["category"] for sc in all_scenarios})
        sf_cat, sf_q, sf_apply, sf_reset = st.columns([1.6, 1.8, 1.0, 0.8], vertical_alignment="bottom")
        cat_filter = sf_cat.selectbox("Senaryo kategorisi", cats, key="syn_scen_cat")
        scen_query = sf_q.text_input(
            "Senaryo ara", "", key="syn_scen_q", placeholder="ID veya anahtar kelime..."
        )
        filtered_scens = [
            sc
            for sc in all_scenarios
            if (cat_filter == "Tümü" or sc["category"] == cat_filter)
            and (
                not scen_query.strip()
                or scen_query.strip().lower() in f"{sc['id']} {sc['name']} {sc['category']}".lower()
            )
        ]
        if filtered_scens:
            if int(st.session_state.get("syn_scen_sel", 0)) >= len(filtered_scens):
                st.session_state["syn_scen_sel"] = 0
            labels = [f"{sc['id']} — {sc['name']}" for sc in filtered_scens]
            sel_idx = syn_scen_slot.selectbox(
                "Senaryo",
                range(len(labels)),
                format_func=lambda i: labels[i],
                key="syn_scen_sel",
            )
            chosen_scen = filtered_scens[sel_idx]
            sf_apply.button(
                "Senaryoyu Uygula",
                on_click=apply_synthetic_scenario,
                args=(chosen_scen, base, base_rules, base_delay_default),
                width="stretch",
                key="btn_apply_syn_scen",
            )
            sf_reset.button(
                "Sıfırla",
                on_click=clear_preset,
                args=(base_rules, base_delay_default),
                width="stretch",
                key="btn_clear_syn_scen",
            )
        else:
            syn_scen_slot.caption("Aramaya uygun senaryo bulunamadı.")
            sf_apply.button("Senaryoyu Uygula", disabled=True, width="stretch", key="btn_apply_syn_scen")
            sf_reset.button(
                "Sıfırla",
                on_click=clear_preset,
                args=(base_rules, base_delay_default),
                width="stretch",
                key="btn_clear_syn_scen",
            )
        st.caption(f"Eşleşen senaryo: {len(filtered_scens)} / {len(all_scenarios)}")

    if st.session_state.get("active_preset"):
        meta = st.session_state.get("active_scenario_meta")
        extra = f" · Beklenen davranış: {meta['expected_behavior']}" if meta and meta.get("expected_behavior") else ""
        st.caption(f"Aktif test: {st.session_state['active_preset']}{extra}")

# Sabit üst özet şeridi ve kriz bandı yer tutucuları (hesaplama sonrası doldurulur)
with st.container(key="ad_strip"):
    summary_strip_slot = st.empty()

with st.container(key="ad_crisis_banner"):
    crisis_banner_slot = st.empty()

if is_synth:
    st.warning(SYNTHETIC_NOTICE)

# Aktif sentetik senaryo değişikliklerini uygula
if st.session_state.get("active_scenario_changes"):
    apply_scenario_changes(state, rules, st.session_state["active_scenario_changes"])

# Senaryo sonrası (manuel slider öncesi) referans değerler: kullanıcı slider'ı senaryo bazına
# çektiğinde düzenleme kaydı temizlensin, orijinal bazla çakışmasın
scenario_comp_map = {
    c["id"]: {
        "daily_consumption": int(c["daily_consumption"]),
        "current_stock": int(c["current_stock"]),
    }
    for c in state["components"]
}
scenario_sup_map = {
    s["id"]: {
        "lead_time_days": int(s["lead_time_days"]),
        "status": s["status"],
    }
    for s in state["suppliers"]
}
scenario_delay_default = int(state.get("disruption_event", {}).get("expected_delay_days", base_delay_default))

# 2. Kenar çubuğu senaryo ve kısıt kontrolleri (ölçeklenebilir: seçilen tek bileşen + tek tedarikçi)
sb.header("Senaryo ve Kısıt Parametreleri")
include_transit = sb.checkbox("Yoldaki sevkiyatı hesaba kat (varış ≤ hedef gün)", value=False, key="include_transit")
cur_delay_default = int(state.get("disruption_event", {}).get("expected_delay_days", 12))
with sb:
    delay_days = w_slider(
        "Liman kesinti gecikmesi (gün)",
        0,
        30,
        cur_delay_default,
        "delay_days",
        disabled=not include_transit,
        help="Yalnızca 'Yoldaki sevkiyatı hesaba kat' seçiliyken planlara yansır.",
    )
state.setdefault("disruption_event", {})["expected_delay_days"] = delay_days
for c in state["components"]:
    t = c.get("in_transit_delayed")
    if t:
        t["revised_eta_days"] = int(t["original_eta_days"]) + delay_days
if not include_transit:
    sb.caption(
        "Kaydırıcı şu an kapalı: etkinleştirmek için yukarıdaki "
        "'Yoldaki sevkiyatı hesaba kat (varış ≤ hedef gün)' kutusunu işaretleyin."
    )
else:
    transit_comps = [c for c in state["components"] if c.get("in_transit_delayed")]
    within_horizon = [
        c
        for c in transit_comps
        if int(c["in_transit_delayed"]["revised_eta_days"]) <= int(c["target_coverage_days"])
    ]
    if not transit_comps:
        sb.info("Bu senaryoda yoldaki gecikmeli sevkiyat bulunmadığı için gecikme süresi sonucu değiştirmiyor.")
    elif not within_horizon:
        min_eta = min(int(c["in_transit_delayed"]["revised_eta_days"]) for c in transit_comps)
        max_target = max(int(c["target_coverage_days"]) for c in transit_comps)
        sb.info(
            f"Bu gecikme ({delay_days} gün) sonucu değiştirmiyor: yoldaki tüm sevkiyatların varışı "
            f"(en erken {min_eta}. gün) hedef günü ({max_target} gün) aşıyor."
        )
    else:
        sb.caption(
            f"Yoldaki {len(transit_comps)} sevkiyattan {len(within_horizon)} tanesi hedef gün içinde "
            f"varıyor ve plan hesabına dahil ediliyor."
        )

# Kayıtlı bileşen / tedarikçi düzenlemelerini uygula
comp_edits: dict[str, dict] = st.session_state.setdefault("comp_edits", {})
sup_edits: dict[str, dict] = st.session_state.setdefault("sup_edits", {})

for c in state["components"]:
    ed = comp_edits.get(c["id"], {})
    if "daily_consumption" in ed:
        c["daily_consumption"] = int(ed["daily_consumption"])
    if "current_stock" in ed:
        c["current_stock"] = int(ed["current_stock"])

# Preset ile gelen bileşen bazlı kapasite şokları (tedarikçi % kaydırıcısından ÖNCE uygulanır)
for (sid, cid), v in st.session_state.get("cap_over", {}).items():
    for s in state["suppliers"]:
        if s["id"] == sid and cid in s["capabilities"]:
            s["capabilities"][cid]["max_capacity"] = v

scenario_sup_caps = {
    s["id"]: {
        cid: {"max_capacity": cap["max_capacity"], "unit_cost": cap["unit_cost"]}
        for cid, cap in s["capabilities"].items()
    }
    for s in state["suppliers"]
}

for s in state["suppliers"]:
    ed = sup_edits.get(s["id"], {})
    if "lead_time_days" in ed:
        s["lead_time_days"] = int(ed["lead_time_days"])
    if "status" in ed:
        s["status"] = ed["status"]
    cap_mult = ed.get("cap_mult", 100)
    cost_mult = ed.get("cost_mult", 100)
    for cap in s["capabilities"].values():
        cap["max_capacity"] = int(round(cap["max_capacity"] * cap_mult / 100))
        cap["unit_cost"] = round(cap["unit_cost"] * cost_mult / 100, 2)

with sb.expander("Seçilen bileşen parametreleri", expanded=False):
    comp_map = {c["id"]: c for c in state["components"]}
    comp_ids = list(comp_map.keys())
    sel_cid = st.selectbox(
        "Düzenlenecek bileşen",
        comp_ids,
        format_func=lambda cid: f"{cid} — {comp_map[cid]['name']} ({comp_map[cid]['criticality_level']})",
        key="selected_edit_comp",
    )
    sel_c = comp_map[sel_cid]
    cons_val = int(sel_c["daily_consumption"])
    stock_val = int(sel_c["current_stock"])
    new_cons = st.slider(
        f"{sel_cid} günlük tüketim",
        1,
        max(80, cons_val),
        cons_val,
        key=f"edit_comp_cons_{sel_cid}",
    )
    new_stock = st.slider(
        f"{sel_cid} mevcut stok",
        0,
        max(500, stock_val),
        stock_val,
        key=f"edit_comp_stock_{sel_cid}",
    )
    if new_cons != int(sel_c["daily_consumption"]):
        if new_cons == scenario_comp_map[sel_cid]["daily_consumption"]:
            comp_edits.get(sel_cid, {}).pop("daily_consumption", None)
            if not comp_edits.get(sel_cid):
                comp_edits.pop(sel_cid, None)
        else:
            comp_edits.setdefault(sel_cid, {})["daily_consumption"] = new_cons
        sel_c["daily_consumption"] = new_cons
    if new_stock != int(sel_c["current_stock"]):
        if new_stock == scenario_comp_map[sel_cid]["current_stock"]:
            comp_edits.get(sel_cid, {}).pop("current_stock", None)
            if not comp_edits.get(sel_cid):
                comp_edits.pop(sel_cid, None)
        else:
            comp_edits.setdefault(sel_cid, {})["current_stock"] = new_stock
        sel_c["current_stock"] = new_stock
    if comp_edits:
        st.caption("Düzenlenen bileşenler: " + ", ".join(sorted(comp_edits.keys())))

with sb.expander("Seçilen tedarikçi parametreleri", expanded=False):
    sup_map = {s["id"]: s for s in state["suppliers"]}
    sup_ids = list(sup_map.keys())
    sel_sid = st.selectbox(
        "Düzenlenecek tedarikçi",
        sup_ids,
        format_func=lambda sid: (
            f"{sid} — {sup_map[sid]['name']} ({sup_map[sid]['route_mode']}, {sup_map[sid]['status']})"
        ),
        key="selected_edit_sup",
    )
    sel_s = sup_map[sel_sid]
    cur_sup_ed = sup_edits.get(sel_sid, {})
    lead_val = int(sel_s["lead_time_days"])
    new_lead = st.slider(
        f"{sel_sid} teslim süresi (gün)",
        1,
        max(40, lead_val),
        lead_val,
        key=f"edit_sup_lead_{sel_sid}",
    )
    new_cap_mult = st.slider(
        f"{sel_sid} kapasite (%)",
        0,
        150,
        int(cur_sup_ed.get("cap_mult", 100)),
        step=5,
        key=f"edit_sup_cap_{sel_sid}",
    )
    new_cost_mult = st.slider(
        f"{sel_sid} birim maliyet (%)",
        50,
        200,
        int(cur_sup_ed.get("cost_mult", 100)),
        step=5,
        key=f"edit_sup_cost_{sel_sid}",
    )
    new_status = st.selectbox(
        f"{sel_sid} durum",
        ["ACTIVE", "DISRUPTED"],
        index=0 if sel_s["status"] == "ACTIVE" else 1,
        key=f"edit_sup_status_{sel_sid}",
    )
    if new_lead != int(sel_s["lead_time_days"]):
        if new_lead == scenario_sup_map[sel_sid]["lead_time_days"]:
            sup_edits.get(sel_sid, {}).pop("lead_time_days", None)
        else:
            sup_edits.setdefault(sel_sid, {})["lead_time_days"] = new_lead
        sel_s["lead_time_days"] = new_lead
    if new_cap_mult != int(cur_sup_ed.get("cap_mult", 100)):
        if new_cap_mult == 100:
            sup_edits.get(sel_sid, {}).pop("cap_mult", None)
        else:
            sup_edits.setdefault(sel_sid, {})["cap_mult"] = new_cap_mult
        for cid, cap in sel_s["capabilities"].items():
            base_cap = scenario_sup_caps[sel_sid][cid]["max_capacity"]
            cap["max_capacity"] = int(round(base_cap * new_cap_mult / 100))
    if new_cost_mult != int(cur_sup_ed.get("cost_mult", 100)):
        if new_cost_mult == 100:
            sup_edits.get(sel_sid, {}).pop("cost_mult", None)
        else:
            sup_edits.setdefault(sel_sid, {})["cost_mult"] = new_cost_mult
        for cid, cap in sel_s["capabilities"].items():
            base_cost = scenario_sup_caps[sel_sid][cid]["unit_cost"]
            cap["unit_cost"] = round(base_cost * new_cost_mult / 100, 2)
    if new_status != sel_s["status"]:
        if new_status == scenario_sup_map[sel_sid]["status"]:
            sup_edits.get(sel_sid, {}).pop("status", None)
        else:
            sup_edits.setdefault(sel_sid, {})["status"] = new_status
        sel_s["status"] = new_status
    if sel_sid in sup_edits and not sup_edits[sel_sid]:
        sup_edits.pop(sel_sid, None)
    if str(sel_s.get("status", "")).strip().upper() == "DISRUPTED":
        st.info(
            f"{sel_sid} şu an kesintili (DISRUPTED) durumda; otomatik planlara dahil edilmez. "
            "Süre, kapasite veya maliyet değişimlerinin plan grafiklerine yansıması için "
            "durumu ACTIVE yapın veya aktif bir tedarikçi seçin."
        )
    if sup_edits:
        st.caption("Düzenlenen tedarikçiler: " + ", ".join(sorted(sup_edits.keys())))

# Etkilenen tedarikçi listesini güncel tut
state.setdefault("disruption_event", {})["affected_supplier_ids"] = sorted(
    s["id"] for s in state["suppliers"] if s.get("status") == "DISRUPTED"
)

max_budget_hi = max(2_000_000, int(rules["total_budget"] * 2))
with sb.expander("Yetki kuralları (YBS)", expanded=False):
    default_mgr_limit = int(rules["manager_limit"])
    default_mgr_risk = float(rules["max_risk_manager"])
    max_mgr_hi = max(2_000_000, max_budget_hi, int(default_mgr_limit * 2))
    cur_auto_limit = int(st.session_state.get("rule_auto_limit", rules["auto_limit"]))
    cur_mgr_limit = int(st.session_state.get("rule_manager_limit", default_mgr_limit))
    cur_risk_auto = float(st.session_state.get("rule_max_risk_auto", rules["max_risk_auto"]))
    cur_risk_mgr = float(st.session_state.get("rule_max_risk_manager", default_mgr_risk))
    cur_overrun_pct = int(st.session_state.get("rule_max_overrun_pct", rules["max_overrun_pct"]))
    cur_total_budget = int(st.session_state.get("rule_total_budget", rules["total_budget"]))
    rules["auto_limit"] = w_number(
        "Otonom limit ($)",
        0,
        max_mgr_hi,
        int(rules["auto_limit"]),
        "rule_auto_limit",
        step=5000,
        on_change=_sync_auto_le_manager_limit,
        args=(default_mgr_limit,),
        help=(
            f"S-00 (≤ {usd(cur_auto_limit)}): otonom sınır. "
            f"S-03 / S-06 / S-07 / S-08 (> {usd(cur_auto_limit)}): satır veya kümülatif tutar "
            "bu eşiği aşarsa Yönetici Onayı (Seviye 1) gerekir."
        ),
    )
    rules["manager_limit"] = w_number(
        "Yönetici limiti ($)",
        0,
        max_mgr_hi,
        default_mgr_limit,
        "rule_manager_limit",
        step=10000,
        on_change=_sync_auto_le_manager_limit,
        args=(default_mgr_limit,),
        help=(
            f"S-01 / P-05: Satır veya plan toplamı bu eşiği ({usd(cur_mgr_limit)}) "
            "aşarsa Kriz Masası (Seviye 2) gerekir."
        ),
    )
    rules["max_risk_auto"] = w_slider(
        "Otonom risk eşiği",
        0.0,
        1.0,
        float(rules["max_risk_auto"]),
        "rule_max_risk_auto",
        step=0.01,
        on_change=_sync_auto_le_manager_risk,
        args=(default_mgr_risk,),
        help=(
            f"S-00 (≤ {cur_risk_auto:.2f}): otonom risk sınırı. "
            f"S-04 (> {cur_risk_auto:.2f}): rota kesinti riski bu eşiği aşarsa "
            "Seviye 1 (Yönetici Onayı) tetiklenir."
        ),
    )
    rules["max_risk_manager"] = w_slider(
        "Yönetici risk eşiği",
        0.0,
        1.0,
        default_mgr_risk,
        "rule_max_risk_manager",
        step=0.01,
        on_change=_sync_auto_le_manager_risk,
        args=(default_mgr_risk,),
        help=(
            f"S-02: Rota kesinti riski bu eşiği ({cur_risk_mgr:.2f}) aşarsa "
            "Seviye 2 (Kriz Masası) tetiklenir."
        ),
    )
    if st.session_state.get("rule_clamp_notice"):
        st.warning(st.session_state["rule_clamp_notice"])
    rules["max_overrun_pct"] = w_slider(
        "Maks. bütçe aşımı % (Yönetici → Kriz eşiği)",
        0,
        100,
        int(rules["max_overrun_pct"]),
        "rule_max_overrun_pct",
        help=(
            f"P-03 (%0–%{cur_overrun_pct}): Seviye 1 (Yönetici Onayı); "
            f"P-01 (> %{cur_overrun_pct}): Seviye 2 (Kriz Masası) tetiklenir."
        ),
    )
    rules["total_budget"] = w_number(
        "Toplam acil bütçe ($)",
        0,
        max_budget_hi,
        int(rules["total_budget"]),
        "rule_total_budget",
        step=10000,
        help=(
            f"Acil tedarik bütçe tavanı ({usd(cur_total_budget)}). Aşım riskinde "
            "düşük kritiklikteki bileşenlerin kapsama günü kısılır (P-04)."
        ),
    )

# ------------------------------------------------------------------
# ÇEKİRDEK HESAPLAMALAR (Sekmelerin dışında, mevcut sırayla)
# ------------------------------------------------------------------
try:
    r_obj = resolve_ybs_rules(rules, state)
except ValueError as err:
    st.error(f"YBS yetki eşiklerinde tutarsızlık var — lütfen kenar çubuğundan düzeltin: {err}")
    st.stop()

baseline = _cached_baseline_plans(data_path_str, include_transit)
rows = enrich_components(state, rules, base_state=base)
plans = build_all_plans(state, rules, include_transit)

plan_by_name = {pl["name"]: pl for pl in plans}
rec_plan = next((pl for pl in plans if pl.get("is_recommended")), plans[0])
names = [pl["name"] for pl in plans]
recommended_name = rec_plan["name"]

has_active_work = bool(
    st.session_state.get("ds_approved_keys")
    or (
        "ds_session" in st.session_state
        and getattr(st.session_state["ds_session"], "history", None)
    )
    or (
        "ybs_audit_log" in st.session_state
        and len(getattr(st.session_state["ybs_audit_log"], "entries", [])) > 1
    )
)
if (
    "selected_plan_name" not in st.session_state
    or st.session_state["selected_plan_name"] not in names
):
    st.session_state["selected_plan_name"] = recommended_name
    st.session_state["plan_selection_manual"] = False
    st.session_state["plan_selection_auto_value"] = recommended_name
else:
    if st.session_state["selected_plan_name"] != st.session_state.get("plan_selection_auto_value"):
        st.session_state["plan_selection_manual"] = True
    if not st.session_state.get("plan_selection_manual", False) and not has_active_work:
        st.session_state["selected_plan_name"] = recommended_name
        st.session_state["plan_selection_auto_value"] = recommended_name

choice = plan_picker_slot.selectbox(
    "Seçili plan",
    names,
    key="selected_plan_name",
    on_change=_mark_manual_plan_selection,
    format_func=lambda n: (
        f"⭐ {plan_by_name[n].get('display_name', plan_display_name(n))} (Önerilen)"
        if plan_by_name[n].get("is_recommended")
        else plan_by_name[n].get("display_name", plan_display_name(n))
    ),
)
engine_plan = plans[names.index(choice)]

# Kapalı döngü override / kısmi yeniden planlama oturumunu tüm panellerde tek kaynak olarak yönet
base_plan_sig = compute_plan_signature(engine_plan, state.get("scenario_id"), r_obj, include_transit)
prev_base_sig = st.session_state.get("ds_base_plan_sig")
if prev_base_sig != base_plan_sig or "ds_session" not in st.session_state:
    prev_session = st.session_state.get("ds_session")
    prev_approved = bool(st.session_state.get("ds_approved_keys"))
    prev_excluded = bool(st.session_state.get("ds_excluded_pairs"))
    prev_history = bool(prev_session is not None and getattr(prev_session, "history", None))
    prev_audit_log = st.session_state.get("ybs_audit_log")
    prev_epoch_idx = int(st.session_state.get("ds_audit_epoch_idx", 0))
    prev_active_decisions = (
        active_audit_log_view(prev_audit_log, prev_epoch_idx).latest_decision_by_target()
        if prev_audit_log is not None
        else {}
    )
    had_prior_work = bool(
        prev_base_sig is not None
        and (prev_approved or prev_excluded or prev_history or prev_active_decisions)
    )

    st.session_state["ds_base_plan_sig"] = base_plan_sig
    st.session_state["ds_session"] = PlanSession(active_plan=clone(engine_plan))
    st.session_state["ds_override_preview"] = None
    st.session_state["ds_replan_preview"] = None
    st.session_state["ds_approved_keys"] = set()
    st.session_state["ds_excluded_pairs"] = set()
    st.session_state["ds_clock_offset_min"] = 0
    st.session_state["ds_audit_epoch_idx"] = (
        len(prev_audit_log.entries) if prev_audit_log is not None else 0
    )
    st.session_state.pop("ds_workflow", None)
    st.session_state.pop("ds_wf_sig", None)
    if had_prior_work:
        st.session_state["ds_plan_reset_notice"] = (
            "Baz motor planı değiştiği için eski onaylar, kısmi kararlar ve override oturumu sıfırlandı; "
            "denetim izi kayıtları korunmaktadır."
        )
    else:
        st.session_state.pop("ds_plan_reset_notice", None)

session: PlanSession = st.session_state["ds_session"]
p = session.active_plan
b = baseline[choice]
a = p["authority"]
base_r_obj = resolve_ybs_rules(base_rules, base)
cur_gov = evaluate_plan_governance(p, state, r_obj)
base_gov = evaluate_plan_governance(b, base, base_r_obj)
active_disp = p.get("display_name", plan_display_name(choice))
critical_count = sum(1 for r in rows if r["Durum"] == "KRİTİK")

# SLA denetimini YBS Denetim İzi ve KPI çizimlerinden önce çalıştır (1-rerun gecikmesini önler)
audit_log_shared = _get_audit_log(state, r_obj)
wf_sig = compute_plan_signature(p, state.get("scenario_id"), r_obj, include_transit)
if st.session_state.get("ds_wf_sig") != wf_sig or "ds_workflow" not in st.session_state:
    st.session_state["ds_wf_sig"] = wf_sig
    st.session_state["ds_workflow"] = ApprovalWorkflow(p, state, r_obj, clock=_sim_now)
wf_shared: ApprovalWorkflow = st.session_state["ds_workflow"]
audit_epoch_idx = int(st.session_state.get("ds_audit_epoch_idx", 0))
audit_log_shared.epoch_idx = audit_epoch_idx
active_log_shared = active_audit_log_view(audit_log_shared, audit_epoch_idx)
wf_shared.sync_from_audit_log(active_log_shared)
sla_snaps_shared = wf_shared.check_slas(audit_log=audit_log_shared)

# Sabit üst özet şeridini doldur
render_summary_strip(
    plan_name=active_disp,
    gov=cur_gov,
    plan=p,
    critical_count=critical_count,
    slot=summary_strip_slot,
)

# Tek satırlık kriz özet bandı (şeridin altında)
ev = state.get("disruption_event") or {}
ev_id = ev.get("event_id", "DIS-PORT-01")
ev_desc = ev.get("description") or f"{delay_days} günlük tedarik kesintisi"
if delay_days != scenario_delay_default:
    ev_desc = f"{ev_desc} [güncel gecikme: {delay_days} gün]"
affected_sups = ", ".join(ev.get("affected_supplier_ids") or []) or "—"
raw_no_action_pen = no_action_penalty_usd(state, include_transit=include_transit)
prevented_pen = max(0.0, raw_no_action_pen - float(p.get("penalty_total", 0.0)))
crisis_banner_slot.info(
    f"**Kriz ({ev_id}):** {ev_desc} (devre dışı: `{affected_sups}`) · "
    f"Müdahalesiz 14G ceza **{usd(raw_no_action_pen)}** → seçili plan **{usd(prevented_pen)}** ceza önlüyor · "
    f"Sıradaki aksiyon: **{ICON[int(cur_gov['plan_level'])]} {cur_gov['plan_label']}** "
    f"({cur_gov['plan_owner']}, SLA ≤ {cur_gov['plan_sla_min']} dk)"
)

reset_notice = st.session_state.pop("ds_plan_reset_notice", None)
if reset_notice:
    st.warning(reset_notice)

if session.history:
    ob1, ob2 = st.columns([4, 1])
    ob1.info(
        f"Aktif plan üzerinde **{len(session.history)}** adet kapalı döngü override / kısmi yeniden planlama "
        "uygulandı (Planlar ve baz grafikler motorun baz planlarını, diğer tablolar, grafikler ve KPI'lar güncel aktif planı gösterir)."
    )
    if ob2.button("Motor Planına Dön", key="ds_reset_to_engine"):
        cur_audit_log = st.session_state.get("ybs_audit_log")
        st.session_state["ds_session"] = PlanSession(active_plan=clone(engine_plan))
        st.session_state["ds_override_preview"] = None
        st.session_state["ds_replan_preview"] = None
        st.session_state["ds_approved_keys"] = set()
        st.session_state["ds_excluded_pairs"] = set()
        st.session_state["ds_audit_epoch_idx"] = (
            len(cur_audit_log.entries) if cur_audit_log is not None else 0
        )
        st.session_state.pop("ds_workflow", None)
        st.session_state.pop("ds_wf_sig", None)
        st.rerun()

profiles_cfg = _resolve_profiles(rules)
_, active_use_penalty = profiles_cfg.get(choice, (p["weights"], choice != "En Ekonomik"))

# ------------------------------------------------------------------
# 6 SEKME
# ------------------------------------------------------------------
tab_ov, tab_pl, tab_al, tab_an, tab_yb, tab_ks = st.tabs(
    [
        "Genel Bakış",
        "Planlar",
        "Karar ve Tahsis",
        "Analiz",
        "Yönetişim (YBS)",
        "Karar Destek",
    ]
)

# 1. GENEL BAKIŞ
with tab_ov:
    render_kpi_cards(
        p,
        state,
        r_obj,
        cur_gov,
        active_log_shared,
        include_transit=include_transit,
    )

    ov_left, ov_right = st.columns([1.35, 1.0])
    with ov_left:
        with st.container(border=True, key="ad_card_ov_stock"):
            render_stock_life_section(state, r_obj, top_n=10)
    with ov_right:
        with st.container(border=True, key="ad_card_ov_alerts"):
            render_bottleneck_alerts(rows)

    with st.expander(f"Darboğaz tablosu ve filtreler ({len(rows)} bileşen)", expanded=False):
        st.subheader(f"Darboğaz tespiti ve stok tükenme riski ({len(rows)} bileşen)")
        st.caption(
            f"Stok ömrü (R-06) = mevcut stok / günlük tüketim: "
            f"≤ {r_obj.critical_dos:g} gün KRİTİK, < {r_obj.warning_dos:g} gün UYARI, ≥ {r_obj.warning_dos:g} gün NORMAL."
        )
        f_col1, f_col2, f_col3, f_col4 = st.columns([2, 1.5, 1.5, 1.2])
        q_comp = f_col1.text_input("Bileşen ara (ID / Ad / Kategori)", "", key="filter_comp_q")
        f_status = f_col2.multiselect(
            "Durum", ["KRİTİK", "UYARI", "NORMAL"], default=["KRİTİK", "UYARI", "NORMAL"]
        )
        all_crits = sorted({r["Kritiklik"] for r in rows})
        f_crit = f_col3.multiselect("Kritiklik", all_crits, default=all_crits)
        f_src = f_col4.selectbox("Kaynak", ["Tümü", "Orijinal", "Sentetik"], index=0) if is_synth else "Tümü"

        df_rows = pd.DataFrame(rows)
        if not df_rows.empty:
            if q_comp.strip():
                ql = q_comp.strip().lower()
                df_rows = df_rows[
                    df_rows["Bileşen"].str.lower().str.contains(ql, regex=False, na=False)
                    | df_rows["Ad"].str.lower().str.contains(ql, regex=False, na=False)
                    | df_rows["Kategori"].str.lower().str.contains(ql, regex=False, na=False)
                ]
            df_rows = df_rows[df_rows["Durum"].isin(f_status)]
            df_rows = df_rows[df_rows["Kritiklik"].isin(f_crit)]
            if f_src != "Tümü":
                df_rows = df_rows[df_rows["Kaynak"] == f_src]
        if df_rows.empty:
            st.info("Seçili filtrelere uyan bileşen yok.")
        else:
            st.dataframe(df_rows, width="stretch", hide_index=True)

    with st.expander(f"Tedarikçi havuzu ({len(state['suppliers'])} tedarikçi — aranabilir / filtrelenebilir)"):
        sf1, sf2, sf3 = st.columns([2, 1.5, 1.5])
        q_sup = sf1.text_input("Tedarikçi ara (ID / Ad / Bölge)", "", key="filter_sup_q")
        f_modes = sf2.multiselect(
            "Taşıma modu",
            ["AIR", "ROAD", "MULTIMODAL", "SEA"],
            default=["AIR", "ROAD", "MULTIMODAL", "SEA"],
        )
        f_sup_status = sf3.multiselect(
            "Tedarikçi durumu", ["ACTIVE", "DISRUPTED"], default=["ACTIVE", "DISRUPTED"]
        )
        sup_df = pd.DataFrame(
            [
                {
                    "Tedarikçi": s["id"],
                    "Ad": s["name"],
                    "Bölge": s["region"],
                    "Mod": s["route_mode"],
                    "Durum": s["status"],
                    "Teslim (gün)": s["lead_time_days"],
                    "Güvenilirlik": s["reliability_score"],
                    "Rota Riski": s["route_disruption_risk"],
                    "Sabit Nakliye ($)": s["fixed_shipping_cost_usd"],
                    "Yetkinlik Sayısı": len(s["capabilities"]),
                    "Kaynak": "Sentetik" if s.get("is_synthetic") else "Orijinal",
                }
                for s in state["suppliers"]
            ]
        )
        if not sup_df.empty:
            if q_sup.strip():
                ql = q_sup.strip().lower()
                sup_df = sup_df[
                    sup_df["Tedarikçi"].str.lower().str.contains(ql, regex=False, na=False)
                    | sup_df["Ad"].str.lower().str.contains(ql, regex=False, na=False)
                    | sup_df["Bölge"].str.lower().str.contains(ql, regex=False, na=False)
                ]
            sup_df = sup_df[sup_df["Mod"].isin(f_modes)]
            sup_df = sup_df[sup_df["Durum"].isin(f_sup_status)]
        if sup_df.empty:
            st.info("Seçili filtrelere uyan tedarikçi yok.")
        else:
            st.dataframe(sup_df, width="stretch", hide_index=True)

# 2. PLANLAR
with tab_pl:
    st.subheader("Plan karşılaştırması (14 günlük kısıtlanmamış hedefe göre)")
    best_loss = min(float(pl.get("total_loss", pl["spend"] + pl["penalty_total"])) for pl in plans)
    cols = st.columns(len(plans))
    for idx, (col, pl) in enumerate(zip(cols, plans)):
        pl_gov = evaluate_plan_governance(pl, state, r_obj)
        pl_lvl = int(pl_gov["cumulative_effective_level"])
        pl_lbl = pl_gov["cumulative_effective_label"]
        disp = pl.get("display_name", plan_display_name(pl["name"]))
        is_sel = pl["name"] == choice
        is_rec = bool(pl.get("is_recommended"))
        card_key = f"ad_plan_sel_{idx}" if is_sel else f"ad_plan_card_{idx}"
        with col:
            with st.container(border=True, key=card_key):
                hdr_l, hdr_r = st.columns([3, 1], vertical_alignment="center")
                title = f"### ⭐ {disp} (Önerilen)" if is_rec else f"### {disp}"
                hdr_l.markdown(title)
                if is_sel:
                    hdr_r.markdown(tag_html("Seçili", "in"), unsafe_allow_html=True)

                st.markdown(f"**{ICON[pl_lvl]} {pl_lbl}**")
                pm1, pm2 = st.columns(2)
                pm1.metric(
                    "14G tahmini toplam kayıp ($)",
                    f"{pl['total_loss']:,.0f}".replace(",", "."),
                    help=(
                        "14 günlük model tahmini: bütçe içi harcama + 14G tükenme cezası. "
                        "Eylemsizlik analizindeki net fayda baz mal bedelini düşerek hesaplanır."
                    ),
                )
                pm2.metric(
                    "Bütçe içi harcama ($)",
                    f"{pl['spend']:,.0f}".replace(",", "."),
                    help=(
                        f"Mal bedeli + tedarikçi başına tek kez sabit nakliye (acil bütçe tavanı: "
                        f"{usd(r_obj.total_budget)}). Etkin maliyet skorlamasında gecikme cezası payı da dikkate alınır."
                    ),
                )
                pm3, pm4 = st.columns(2)
                pm3.metric("14G tükenme cezası ($)", f"{pl['penalty_total']:,.0f}".replace(",", "."))
                pm4.metric("En geç varış (gün)", pl["max_arrival"] if pl.get("lines") else "—")
                pm5, pm6 = st.columns(2)
                pm5.metric(
                    "Ağırlıklı rota riski",
                    f"{pl['risk']:.2f}",
                    help=(
                        f"Tedarikçi harcama ağırlıklı rota kesinti riski (S-04 otonom eşik: "
                        f"{r_obj.max_risk_auto:.2f}, S-02 kriz eşiği: {r_obj.max_risk_manager:.2f})."
                    ),
                )
                pm6.metric("14G karşılanamayan (adet)", pl["unmet_total"])
                st.caption(
                    f"14G tam maliyet: **{usd(pl['unconstrained_spend'])}** · "
                    f"Kapsama: **{pl['total_coverage_days']}/{pl['total_target_days']} gün**"
                )

                if is_rec:
                    rec_txt = pl.get("recommendation_reason") or "Önerilen: en düşük 14G tahmini toplam kayıp."
                    st.markdown(f'<div class="ad-rec">{html.escape(rec_txt)}</div>', unsafe_allow_html=True)
                else:
                    extra_loss = max(0.0, float(pl["total_loss"]) - best_loss)
                    note_txt = (
                        f"Önerilen plana göre +{usd(extra_loss)} daha yüksek 14G tahmini toplam kayıp."
                        if extra_loss > 1e-6
                        else "Önerilen planla eşit 14G tahmini toplam kayıp."
                    )
                    st.markdown(f'<div class="ad-rec-no">{html.escape(note_txt)}</div>', unsafe_allow_html=True)

                st.button(
                    "Seçili" if is_sel else "Bu planı seç",
                    key=f"plan_pick_{idx}",
                    type="secondary" if is_sel else "primary",
                    disabled=is_sel,
                    on_click=_select_plan_from_card,
                    args=(pl["name"],),
                    width="stretch",
                )

    econ_p = plan_by_name.get("En Ekonomik")
    bal_p = plan_by_name.get("Dengeli (önerilen)")
    if econ_p and bal_p:
        rec_disp = rec_plan.get("display_name", plan_display_name(rec_plan["name"]))
        if (
            econ_p["unconstrained_spend"] < bal_p["unconstrained_spend"]
            and econ_p["penalty_total"] <= bal_p["penalty_total"]
            and econ_p["unmet_total"] <= bal_p["unmet_total"]
            and econ_p["total_loss"] < bal_p["total_loss"] - 1e-6
        ):
            st.caption(
                f"Not: 'En Ekonomik' plan 14G tam maliyette daha ucuz olduğu için "
                f"({usd(econ_p['unconstrained_spend'])} yerine {usd(bal_p['unconstrained_spend'])}) "
                f"aynı bütçe tavanında daha fazla gün/adet kapsar; bu senaryoda 14G tahmini toplam kaybı "
                f"({usd(econ_p['total_loss'])} / {usd(bal_p['total_loss'])}) daha düşüktür."
            )
        elif econ_p["penalty_total"] > bal_p["penalty_total"] or econ_p["unmet_total"] > bal_p["unmet_total"]:
            if rec_plan["name"] == "En Ekonomik":
                st.caption(
                    f"Not: Bu senaryoda 'En Ekonomik' planın 14G cezası ({usd(econ_p['penalty_total'])}) "
                    f"'Dengeli' plandan ({usd(bal_p['penalty_total'])}) yüksek olsa da daha düşük tedarik harcaması "
                    f"sayesinde 14G tahmini toplam kaybı ({usd(econ_p['total_loss'])} / {usd(bal_p['total_loss'])}) "
                    f"daha düşüktür ve önerilen plandır."
                )
            elif econ_p["total_loss"] > rec_plan["total_loss"] + 1e-6:
                st.caption(
                    f"Not: Bu senaryoda 'En Ekonomik' plan sıralamada gecikme cezasını hariç tuttuğu için "
                    f"14G cezası ({usd(econ_p['penalty_total'])}) ve 14G tahmini toplam kaybı "
                    f"({usd(econ_p['total_loss'])}) daha yüksek çıkmaktadır; bu nedenle '{rec_disp}' planı "
                    f"({usd(rec_plan['total_loss'])}) önerilmektedir."
                )

# 3. KARAR VE TAHSİS
with tab_al:
    with st.container(border=True, key="ad_card_al_decision"):
        st.subheader(f"{active_disp} — Karar ve Gerekçe")
        msg = (
            f'{ICON[int(cur_gov["plan_level"])]} **{cur_gov["plan_label"]}** | '
            f'Onay mercii: {cur_gov["plan_owner"]} (SLA ≤ {cur_gov["plan_sla_min"]} dk)'
        )
        (st.success if cur_gov["plan_level"] == 0 else st.warning if cur_gov["plan_level"] == 1 else st.error)(msg)
        for r_txt in cur_gov["plan_reasons"]:
            st.write("• " + r_txt)

        if include_transit and p.get("pre_transit_stockout_total", 0) > 0:
            gaps = [
                f'{c["id"]}: {c["pre_transit_stockout_days"]:.2f} gün'
                for c in p["components"]
                if c.get("pre_transit_stockout_days", 0) > 0
            ]
            st.warning("Yoldaki geciken sevkiyat ulaşmadan önce stok boşluğu oluşuyor: " + ", ".join(gaps))

        eff_cur = effective_lines(cur_gov, r_obj.auto_limit)
        eff_counts = {lvl: sum(1 for x in eff_cur if int(x["effective_level"]) == lvl) for lvl in (0, 1, 2)}
        st.caption(
            f"Etkin sipariş dağılımı: {eff_counts[0]} otonom, {eff_counts[1]} yönetici onayı, {eff_counts[2]} kriz masası "
            "(satır bazlı kural ve onay işlemleri Yönetişim (YBS) sekmesindeki tek YBS Onay Kuyruğu'ndadır)."
        )

        if p["reductions"]:
            with st.expander(f"Bütçe tavanı nedeniyle kapsaması kısılan bileşenler ({len(p['reductions'])} adet)"):
                st.write("; ".join(p["reductions"]))

    with st.container(border=True, key="ad_card_al_tables"):
        st.markdown("**Tedarik Tahsisi (Bölünmüş Sipariş Dahil)**")
        if p["lines"]:
            q_alloc = st.text_input("Tahsis tablosunda ara (Bileşen / Tedarikçi / Mod)", "", key="filter_alloc_q")
            df_alloc = pd.DataFrame(p["lines"]).rename(
                columns={
                    "component": "Bileşen",
                    "supplier": "Tedarikçi",
                    "status": "Durum",
                    "mode": "Mod",
                    "qty": "Adet",
                    "unit_cost": "Birim maliyet ($)",
                    "arrival": "Varış (gün)",
                    "score": "Skor (düşük iyi)",
                    "p_cost": "Maliyet payı",
                    "p_time": "Süre payı",
                    "p_risk": "Risk payı",
                }
            )
            if q_alloc.strip():
                ql = q_alloc.strip().lower()
                df_alloc = df_alloc[
                    df_alloc["Bileşen"].str.lower().str.contains(ql, regex=False, na=False)
                    | df_alloc["Tedarikçi"].str.lower().str.contains(ql, regex=False, na=False)
                    | df_alloc["Mod"].str.lower().str.contains(ql, regex=False, na=False)
                ]
            st.dataframe(df_alloc, width="stretch", hide_index=True)
        else:
            st.warning("Sipariş gerekmiyor veya hiçbir tedarikçi karşılayamıyor.")

        with st.expander("Bileşen bazında 14G sonuç tablosu ve CSV raporu", expanded=False):
            comp_df = pd.DataFrame(p["components"]).rename(
                columns={
                    "id": "Bileşen",
                    "criticality": "Kritiklik",
                    "target_days": "Hedef (gün)",
                    "coverage": "Bütçe kapsaması (gün)",
                    "need_14d": "14G ihtiyaç",
                    "need": "Kısıtlı ihtiyaç",
                    "allocated": "Sipariş edilen",
                    "unmet": "14G karşılanamayan",
                    "stockout_days": "14G tükenme (gün)",
                    "coverage_stockout_days": "Teslimat tükenmesi (gün)",
                    "pre_transit_stockout_days": "Sevkiyat öncesi boşluk (gün)",
                    "penalty": "14G ceza ($)",
                }
            )
            st.dataframe(comp_df, width="stretch", hide_index=True)
            st.download_button(
                "Plan Bileşen Raporunu CSV İndir",
                data=plan_report_csv(p, notice=SYNTHETIC_NOTICE if is_synth else None),
                file_name="autodefense_plan_raporu.csv",
                mime="text/csv",
                key="dl_plan_report_csv",
            )
        cost_note = (
            "gecikme cezası dahil etkin birim maliyettir"
            if active_use_penalty
            else "gecikme cezası hariç saf birim maliyettir"
        )
        active_total_loss = float(p.get("total_loss", float(p["spend"]) + float(p["penalty_total"])))
        st.caption(
            f'Harcama = mal bedeli {usd(p["goods"])} + sabit nakliye {usd(p["shipping"])} (tedarikçi başına bir kez). '
            f'14G tahmini toplam kayıp = harcama ({usd(p["spend"])}) + 14G ceza ({usd(p["penalty_total"])}) = {usd(active_total_loss)}. '
            f'Skor = {p["weights"][0]}×maliyet + {p["weights"][1]}×süre + {p["weights"][2]}×risk '
            f'(maliyet, {cost_note}).'
        )

    with st.expander("Hazır B Planı (Kritik Siparişler İçin Yedek Tedarikçi)", expanded=False):
        render_backup_plan_panel(p, state, r_obj)
    with st.expander("Karar Yardımcısı (Soru-Cevap ve Kural Açıklayıcı)", expanded=False):
        render_help_assistant(state, rules, p, plans, cur_gov, include_transit=include_transit)

# 4. ANALİZ
with tab_an:
    has_override = bool(session.history)
    an_c1, an_c2 = st.columns(2)
    with an_c1:
        with st.container(border=True, key="ad_card_an_loss"):
            st.plotly_chart(
                total_loss_comparison_chart(
                    plans,
                    r_obj.total_budget,
                    has_override=has_override,
                    selected_plan_name=active_disp,
                ),
                width="stretch",
                theme=None,
                config=PLOTLY_CONFIG,
                key=f"an_total_loss_chart_{active_disp}",
            )
            if has_override:
                st.caption("Not: Grafik motorun baz planlarını gösterir; aktif planda manuel override bulunmaktadır.")
    with an_c2:
        with st.container(border=True, key="ad_card_an_budget"):
            st.plotly_chart(
                budget_utilization_chart(
                    plans,
                    r_obj.total_budget,
                    has_override=has_override,
                    selected_plan_name=active_disp,
                ),
                width="stretch",
                theme=None,
                config=PLOTLY_CONFIG,
                key=f"an_budget_util_chart_{active_disp}",
            )
            if has_override:
                st.caption("Not: Grafik motorun baz planlarını gösterir; aktif planda manuel override bulunmaktadır.")

    an_d1, an_d2 = st.columns(2)
    with an_d1:
        with st.container(border=True, key="ad_card_an_proj"):
            render_projection(state, p, include_transit)
    with an_d2:
        with st.container(border=True, key="ad_card_an_alt"):
            render_alternatives(state, p, p["weights"], active_use_penalty, include_transit=include_transit)

    with st.expander("Canlı etki paneli (rota değişimi ve yetki geçişleri)", expanded=False):
        render_live_impact(
            p,
            b,
            cur_gov,
            base_gov,
            r_obj.auto_limit,
            float(base_rules["auto_limit"]),
            state=state,
            base_state=base,
            rules=rules,
        )

    with st.expander("Kriz Hafızası (Geçmiş Benzer Krizlerde Tedarikçi Güvenilirliği)", expanded=False):
        render_crisis_memory_panel(state, rules, is_synthetic=is_synth)

# 5. YÖNETİŞİM (YBS)
with tab_yb:
    render_process_transformation(cur_gov, rules, r_obj)
    render_ybs_dashboard(
        p,
        state,
        rules,
        include_transit=include_transit,
        baseline_plan=b,
        base_state=base,
        base_rules=base_rules,
        is_synthetic=is_synth,
        gov_result=cur_gov,
        base_gov_result=base_gov,
        resolved_rules=r_obj,
    )

# 6. KARAR DESTEK
with tab_ks:
    render_decision_support_suite(
        p,
        state,
        rules,
        include_transit=include_transit,
        session=session,
        audit_log=audit_log_shared,
        workflow=wf_shared,
        sla_snaps=sla_snaps_shared,
        gov_result=cur_gov,
        resolved_rules=r_obj,
    )
