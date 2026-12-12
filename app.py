import streamlit as st
import pandas as pd
from engine.loader import load_state, clone, load_rules
from engine.inventory import analyze_components
from engine.plans import build_all_plans
from engine.whatif import PRESETS
from ui.ybs_views import render_ybs_dashboard

ICON = {0: "🟢", 1: "🟡", 2: "🔴"}
PREFIXES = ("cons_", "lead_", "capp_", "rule_")


def reset_all():
    for k in list(st.session_state.keys()):
        if k.startswith(PREFIXES) or k == "cap_over":
            del st.session_state[k]


def apply_preset(name):
    reset_all()
    p = PRESETS[name]
    for cid, v in p.get("cons", {}).items():
        st.session_state[f"cons_{cid}"] = v
    for sid, v in p.get("lead", {}).items():
        st.session_state[f"lead_{sid}"] = v
    for k, v in p.get("rule", {}).items():
        st.session_state[f"rule_{k}"] = v
    st.session_state["cap_over"] = p.get("cap", {})
    st.session_state["active_preset"] = name


def clear_preset():
    reset_all()
    st.session_state["active_preset"] = None


def w_slider(label, lo, hi, default, key, **kw):
    if key in st.session_state:
        return st.slider(label, lo, hi, key=key, **kw)
    return st.slider(label, lo, hi, default, key=key, **kw)


def w_number(label, lo, hi, default, key, **kw):
    if key in st.session_state:
        return st.number_input(label, lo, hi, key=key, **kw)
    return st.number_input(label, lo, hi, default, key=key, **kw)


st.set_page_config(page_title="AUTODEFENSE - Senaryo 1", layout="wide")
st.title("Kriz Anında Otonom Tedarik Karar Sistemi")

base = load_state()
base_rules = load_rules(base)
baseline = {p["name"]: p for p in build_all_plans(clone(base), dict(base_rules), False)}

state = clone(base)
rules = dict(base_rules)

sb = st.sidebar
sb.header("Hazır stres testleri")
for name in PRESETS:
    sb.button(name, on_click=apply_preset, args=(name,), width="stretch")
sb.button("Sıfırla (başlangıç krizi)", on_click=clear_preset, width="stretch")
if st.session_state.get("active_preset"):
    sb.info("Aktif test: " + st.session_state["active_preset"])

sb.header("What-If parametreleri")
include_transit = sb.checkbox("Yoldaki sevkiyatı hesaba kat (varış ≤ hedef gün)", value=False)

with sb.expander("Günlük tüketim", expanded=True):
    for c in state["components"]:
        c["daily_consumption"] = w_slider(
            f'{c["id"]} günlük tüketim', 1, 40, int(c["daily_consumption"]), f'cons_{c["id"]}')

with sb.expander("Tedarikçi parametreleri"):
    for s in state["suppliers"]:
        s["lead_time_days"] = w_slider(
            f'{s["id"]} teslim süresi (gün)', 1, 40, int(s["lead_time_days"]), f'lead_{s["id"]}')
        mult = w_slider(f'{s["id"]} kapasite (%)', 0, 150, 100, f'capp_{s["id"]}', step=5)
        for cap in s["capabilities"].values():
            cap["max_capacity"] = int(round(cap["max_capacity"] * mult / 100))

# preset ile gelen bileşen bazlı kapasite şokları
for (sid, cid), v in st.session_state.get("cap_over", {}).items():
    for s in state["suppliers"]:
        if s["id"] == sid and cid in s["capabilities"]:
            s["capabilities"][cid]["max_capacity"] = v

with sb.expander("Yetki kuralları (YBS)", expanded=True):
    rules["auto_limit"] = w_number("Otonom limit ($)", 0, 1_000_000, int(rules["auto_limit"]),
                                   "rule_auto_limit", step=5000)
    rules["manager_limit"] = w_number("Yönetici limiti ($)", 0, 2_000_000, int(rules["manager_limit"]),
                                      "rule_manager_limit", step=10000)
    rules["max_risk_auto"] = w_slider("Otonom risk eşiği", 0.0, 1.0, float(rules["max_risk_auto"]),
                                      "rule_max_risk_auto", step=0.01)
    rules["max_risk_manager"] = w_slider("Yönetici risk eşiği", 0.0, 1.0, float(rules["max_risk_manager"]),
                                         "rule_max_risk_manager", step=0.01)
    rules["max_overrun_pct"] = w_slider("Maks. bütçe aşımı % (otonom)", 0, 100, int(rules["max_overrun_pct"]),
                                        "rule_max_overrun_pct")
    rules["total_budget"] = w_number("Toplam acil bütçe ($)", 0, 2_000_000, int(rules["total_budget"]),
                                     "rule_total_budget", step=10000)

rows = analyze_components(state)
st.subheader("Darboğaz tablosu")
st.dataframe(pd.DataFrame(rows), width="stretch")

plans = build_all_plans(state, rules, include_transit)

st.subheader("Plan karşılaştırması")
cols = st.columns(len(plans))
for col, p in zip(cols, plans):
    a = p["authority"]
    with col:
        st.markdown(f"### {p['name']}")
        st.markdown(f"**{ICON[a['level']]} {a['label']}**")
        st.metric("Harcama ($)", f"{p['spend']:,.0f}")
        st.metric("Tükenme cezası ($)", f"{p['penalty_total']:,.0f}")
        st.metric("En geç varış (gün)", p["max_arrival"])
        st.metric("Ağırlıklı rota riski", f"{p['risk']:.2f}")
        st.metric("Karşılanamayan (adet)", p["unmet_total"])

names = [p["name"] for p in plans]
choice = st.selectbox("Ayrıntısı görülecek plan", names, index=names.index("Dengeli (önerilen)"))
p = plans[names.index(choice)]
b = baseline[choice]
a = p["authority"]

st.subheader(f"{choice} — karar ve gerekçe")
msg = f'{ICON[a["level"]]} **{a["label"]}** | Onay mercii: {a["owner"]}'
(st.success if a["level"] == 0 else st.warning if a["level"] == 1 else st.error)(msg)
for r in a["reasons"]:
    st.write("• " + r)

st.caption(f'Siparişler: {a["counts"][0]} otonom, {a["counts"][1]} yönetici onayı, '
           f'{a["counts"][2]} kriz masası')
st.markdown("**Sipariş bazında yetki (tedarikçi × bileşen satırı)**")
st.dataframe(pd.DataFrame([{
    "Tedarikçi": o["supplier"],
    "Bileşenler": ", ".join(o.get("components", [])),
    "Tutar ($)": round(o["spend"]),
    "Rota riski": o["risk"],
    "Seviye": f'{ICON[o["level"]]} {o["level"]}',
    "Gerekçe": "; ".join(o["reasons"]),
} for o in a["orders"]]), width="stretch")

st.markdown("**Önce / Sonra (başlangıç krizine göre)**")
st.write(f'Yetki seviyesi: {ICON[b["authority"]["level"]]} {b["authority"]["label"]}  →  '
         f'{ICON[a["level"]]} {a["label"]}')
m1, m2, m3, m4 = st.columns(4)
m1.metric("Harcama ($)", f"{p['spend']:,.0f}", f"{p['spend'] - b['spend']:,.0f}", delta_color="inverse")
m2.metric("Tükenme cezası ($)", f"{p['penalty_total']:,.0f}",
          f"{p['penalty_total'] - b['penalty_total']:,.0f}", delta_color="inverse")
m3.metric("En geç varış (gün)", p["max_arrival"], p["max_arrival"] - b["max_arrival"], delta_color="inverse")
m4.metric("Karşılanamayan (adet)", p["unmet_total"], p["unmet_total"] - b["unmet_total"], delta_color="inverse")

if p["reductions"]:
    st.info("Bütçe tavanı nedeniyle kapsama kısıldı: " + "; ".join(p["reductions"]))

st.markdown("**Tedarik tahsisi (bölünmüş sipariş dahil)**")
if p["lines"]:
    df = pd.DataFrame(p["lines"]).rename(columns={
        "component": "Bileşen", "supplier": "Tedarikçi", "status": "Durum", "mode": "Mod",
        "qty": "Adet", "unit_cost": "Birim maliyet ($)", "arrival": "Varış (gün)",
        "score": "Skor (düşük iyi)", "p_cost": "Maliyet payı", "p_time": "Süre payı", "p_risk": "Risk payı",
    })
    st.dataframe(df, width="stretch")
else:
    st.warning("Sipariş gerekmiyor veya hiçbir tedarikçi karşılayamıyor.")

st.markdown("**Bileşen bazında sonuç**")
st.dataframe(pd.DataFrame(p["components"]), width="stretch")
st.caption(
    f'Harcama = mal bedeli {p["goods"]:,.0f} $ + sabit nakliye {p["shipping"]:,.0f} $ (tedarikçi başına bir kez). '
    f'Skor = {p["weights"][0]}×maliyet + {p["weights"][1]}×süre + {p["weights"][2]}×risk '
    f'(maliyet, gecikme cezası dahil etkin birim maliyettir).'
)

render_ybs_dashboard(p, state, rules, include_transit=include_transit)