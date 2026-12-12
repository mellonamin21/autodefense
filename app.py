import streamlit as st
import pandas as pd
from engine.loader import load_state, clone, load_rules
from engine.inventory import analyze_components
from engine.plans import build_all_plans
from engine.whatif import PRESETS
from ui.ybs_views import render_ybs_dashboard

ICON = {0: "🟢", 1: "🟡", 2: "🔴"}
PREFIXES = ("cons_", "stock_", "lead_", "capp_", "costp_", "rule_", "delay_")


def reset_all():
    for k in list(st.session_state.keys()):
        if k.startswith(PREFIXES) or k == "cap_over":
            del st.session_state[k]


def apply_preset(name):
    reset_all()
    p = PRESETS[name]
    for cid, v in p.get("cons", {}).items():
        st.session_state[f"cons_{cid}"] = v
    for cid, v in p.get("stock", {}).items():
        st.session_state[f"stock_{cid}"] = v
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

state = clone(base)
rules = dict(base_rules)

sb = st.sidebar
sb.header("Hazır stres testleri & Jüri senaryosu")
for name in PRESETS:
    sb.button(name, on_click=apply_preset, args=(name,), width="stretch")
sb.button("Sıfırla (başlangıç krizi)", on_click=clear_preset, width="stretch")
if st.session_state.get("active_preset"):
    sb.info("Aktif test: " + st.session_state["active_preset"])

sb.header("What-If parametreleri (Canlı Jüri Q&A)")
include_transit = sb.checkbox("Yoldaki sevkiyatı hesaba kat (varış ≤ hedef gün)", value=False)
base_delay = int(base.get("disruption_event", {}).get("expected_delay_days", 12))
delay_days = w_slider("Liman kesinti gecikmesi (gün)", 0, 30, base_delay, "delay_days")
state["disruption_event"]["expected_delay_days"] = delay_days
for c in state["components"]:
    t = c.get("in_transit_delayed")
    if t:
        t["revised_eta_days"] = int(t["original_eta_days"]) + delay_days

with sb.expander("Günlük tüketim", expanded=True):
    for c in state["components"]:
        c["daily_consumption"] = w_slider(
            f'{c["id"]} günlük tüketim', 1, 40, int(c["daily_consumption"]), f'cons_{c["id"]}')

with sb.expander("Mevcut stok"):
    for c in state["components"]:
        c["current_stock"] = w_slider(
            f'{c["id"]} mevcut stok', 0, 250, int(c["current_stock"]), f'stock_{c["id"]}')

with sb.expander("Tedarikçi parametreleri"):
    for s in state["suppliers"]:
        s["lead_time_days"] = w_slider(
            f'{s["id"]} teslim süresi (gün)', 1, 40, int(s["lead_time_days"]), f'lead_{s["id"]}')
        mult = w_slider(f'{s["id"]} kapasite (%)', 0, 150, 100, f'capp_{s["id"]}', step=5)
        cost_mult = w_slider(f'{s["id"]} birim maliyet (%)', 50, 200, 100, f'costp_{s["id"]}', step=5)
        for cap in s["capabilities"].values():
            cap["max_capacity"] = int(round(cap["max_capacity"] * mult / 100))
            cap["unit_cost"] = round(cap["unit_cost"] * cost_mult / 100, 2)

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

baseline = {p["name"]: p for p in build_all_plans(clone(base), dict(base_rules), include_transit)}

rows = analyze_components(state)
st.subheader("Darboğaz tablosu")
st.dataframe(pd.DataFrame(rows), width="stretch")

plans = build_all_plans(state, rules, include_transit)

st.subheader("Plan karşılaştırması (14 günlük kısıtlanmamış hedefe göre)")
cols = st.columns(len(plans))
for col, p in zip(cols, plans):
    a = p["authority"]
    with col:
        st.markdown(f"### {p['name']}")
        st.markdown(f"**{ICON[a['level']]} {a['label']}**")
        st.metric("Bütçe içi harcama ($)", f"{p['spend']:,.0f}")
        st.caption(
            f"14G tam maliyet: **{p['unconstrained_spend']:,.0f} $** · "
            f"Kapsama: **{p['total_coverage_days']}/{p['total_target_days']} gün**"
        )
        st.metric("14G tükenme cezası ($)", f"{p['penalty_total']:,.0f}")
        st.metric("En geç varış (gün)", p["max_arrival"])
        st.metric("Ağırlıklı rota riski", f"{p['risk']:.2f}")
        st.metric("14G karşılanamayan (adet)", p["unmet_total"])

st.caption(
    "Not: 'En Ekonomik' plan 14 günlük tam maliyette daha ucuz olduğu için aynı bütçe tavanında "
    "daha fazla gün/adet kapsar; bu yüzden bütçe içi harcaması 'Dengeli'den hafifçe yüksek görünürken "
    "14 günlük gerçek tükenme cezası ve karşılanamayan adedi daha düşüktür."
)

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

if include_transit and p.get("pre_transit_stockout_total", 0) > 0:
    gaps = [
        f'{c["id"]}: {c["pre_transit_stockout_days"]:.2f} gün'
        for c in p["components"]
        if c.get("pre_transit_stockout_days", 0) > 0
    ]
    st.warning(
        "Yoldaki geciken sevkiyat ulaşmadan önce stok boşluğu oluşuyor: " + ", ".join(gaps)
    )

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
m2.metric("14G tükenme cezası ($)", f"{p['penalty_total']:,.0f}",
          f"{p['penalty_total'] - b['penalty_total']:,.0f}", delta_color="inverse")
m3.metric("En geç varış (gün)", p["max_arrival"], p["max_arrival"] - b["max_arrival"], delta_color="inverse")
m4.metric("14G karşılanamayan (adet)", p["unmet_total"], p["unmet_total"] - b["unmet_total"], delta_color="inverse")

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

st.markdown("**Bileşen bazında sonuç (14 günlük kısıtlanmamış hedefe göre)**")
comp_df = pd.DataFrame(p["components"]).rename(columns={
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
})
st.dataframe(comp_df, width="stretch")
st.caption(
    f'Harcama = mal bedeli {p["goods"]:,.0f} $ + sabit nakliye {p["shipping"]:,.0f} $ (tedarikçi başına bir kez). '
    f'Skor = {p["weights"][0]}×maliyet + {p["weights"][1]}×süre + {p["weights"][2]}×risk '
    f'(maliyet, gecikme cezası dahil etkin birim maliyettir).'
)

render_ybs_dashboard(
    p,
    state,
    rules,
    include_transit=include_transit,
    baseline_plan=b,
    base_state=base,
    base_rules=base_rules,
)
