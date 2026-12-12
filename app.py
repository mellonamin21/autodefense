import streamlit as st
import pandas as pd
from engine.loader import load_state, clone, load_rules
from engine.inventory import analyze_components
from engine.plans import build_all_plans

ICON = {0: "🟢", 1: "🟡", 2: "🔴"}

st.set_page_config(page_title="AUTODEFENSE - Senaryo 1", layout="wide")
st.title("Kriz Anında Otonom Tedarik Karar Sistemi")

base = load_state()
state = clone(base)
rules = load_rules(state)

sb = st.sidebar
sb.header("What-If parametreleri")
include_transit = sb.checkbox("Yoldaki sevkiyatı hesaba kat (varış ≤ hedef gün)", value=False)

with sb.expander("Günlük tüketim", expanded=True):
    for c in state["components"]:
        c["daily_consumption"] = st.slider(f'{c["id"]} günlük tüketim', 1, 40, int(c["daily_consumption"]))

with sb.expander("Tedarikçi parametreleri"):
    for s in state["suppliers"]:
        s["lead_time_days"] = st.slider(f'{s["id"]} teslim süresi (gün)', 1, 40, int(s["lead_time_days"]))
        mult = st.slider(f'{s["id"]} kapasite (%)', 0, 150, 100, step=5)
        for cap in s["capabilities"].values():
            cap["max_capacity"] = int(round(cap["max_capacity"] * mult / 100))

with sb.expander("Yetki kuralları (YBS)", expanded=True):
    rules["auto_limit"] = st.number_input("Otonom limit ($)", 0, 1_000_000, int(rules["auto_limit"]), step=5000)
    rules["manager_limit"] = st.number_input("Yönetici limiti ($)", 0, 2_000_000, int(rules["manager_limit"]), step=10000)
    rules["max_risk_auto"] = st.slider("Otonom risk eşiği", 0.0, 1.0, float(rules["max_risk_auto"]), 0.01)
    rules["max_risk_manager"] = st.slider("Yönetici risk eşiği", 0.0, 1.0, float(rules["max_risk_manager"]), 0.01)
    rules["max_overrun_pct"] = st.slider("Maks. bütçe aşımı % (otonom)", 0, 100, int(rules["max_overrun_pct"]))
    rules["total_budget"] = st.number_input("Toplam acil bütçe ($)", 0, 2_000_000, int(rules["total_budget"]), step=10000)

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
a = p["authority"]

st.subheader(f"{choice} — karar ve gerekçe")
msg = f'{ICON[a["level"]]} **{a["label"]}** | Onay mercii: {a["owner"]}'
(st.success if a["level"] == 0 else st.warning if a["level"] == 1 else st.error)(msg)
for r in a["reasons"]:
    st.write("• " + r)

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