import streamlit as st
import pandas as pd
from engine.loader import load_state, clone
from engine.inventory import analyze_components

st.set_page_config(page_title="AUTODEFENSE - Senaryo 1", layout="wide")
st.title("Kriz Anında Otonom Tedarik Karar Sistemi")

base = load_state()
state = clone(base)

st.sidebar.header("What-If parametreleri")
for c in state["components"]:
    c["daily_consumption"] = st.sidebar.slider(
        f'{c["id"]} günlük tüketim', 1, 40, int(c["daily_consumption"])
    )

rows = analyze_components(state)
st.subheader("Darboğaz tablosu")
st.dataframe(pd.DataFrame(rows), use_container_width=True)