"""Kurumsal, açık tema CSS'i ve kompakt başlık."""
import streamlit as st

_CSS = """
<style>
.block-container{padding-top:2.6rem;padding-bottom:3rem;max-width:1400px}
.ad-head{background:#14233b;color:#fff;padding:9px 18px;border-radius:6px;margin-bottom:8px}
.ad-head b{font-size:1.05rem;letter-spacing:.02em}
.ad-head span{display:block;font-size:.8rem;color:#aab6c9}
[data-testid="stMetric"]{padding:2px 0}
[data-testid="stMetricLabel"] p{font-size:.78rem;color:#5b6678}
[data-testid="stMetricValue"]{font-size:1.2rem;font-weight:600}
h2,h3{font-weight:600}
h3{font-size:1.05rem!important}
button[data-baseweb="tab"]{font-weight:500}
.st-key-ad_strip{position:sticky;top:3.75rem;z-index:100;background:#fff;
  border:1px solid #d9dfe7;border-radius:6px;margin:4px 0 10px}
.ad-strip{display:grid;grid-template-columns:repeat(6,minmax(0,1fr))}
.ad-strip div{padding:8px 14px;border-right:1px solid #d9dfe7}
.ad-strip div:last-child{border-right:0}
.ad-strip span{display:block;font-size:.75rem;color:#5b6678}
.ad-strip b{font-size:1rem;color:#12213a}
@media(max-width:900px){.ad-strip{grid-template-columns:repeat(2,minmax(0,1fr))}}
</style>
"""


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def render_header() -> None:
    st.markdown(
        '<div class="ad-head"><b>AUTODEFENSE</b>'
        "<span>Senaryo 1 (Arka Hat) – Kriz Anında Otonom Tedarik Karar Sistemi</span></div>",
        unsafe_allow_html=True,
    )