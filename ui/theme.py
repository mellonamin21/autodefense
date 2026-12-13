"""Kurumsal, açık tema renk paleti, CSS kuralları ve yardımcı HTML rozetleri."""

from __future__ import annotations

import html
import streamlit as st

PALETTE: dict[str, str] = {
    "bg": "#f3f5f8",
    "surface": "#ffffff",
    "ink": "#12213a",
    "muted": "#5b6678",
    "line": "#d9dfe7",
    "accent": "#1f5fa8",
    "accent_soft": "#e6eefa",
    "header": "#14233b",
    "header_ctrl": "#1c2d49",
    "header_border": "#3a4a66",
    "ok": "#1b7f4b",
    "ok_soft": "#e4f4ec",
    "warn": "#a8620a",
    "warn_soft": "#fbefd9",
    "error": "#b42318",
    "error_soft": "#fbe7e5",
}

FONT_STACK = '"IBM Plex Sans", system-ui, "Segoe UI", Arial, sans-serif'

_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&display=swap');

:root {
  --ad-bg: #f3f5f8;
  --ad-surf: #ffffff;
  --ad-ink: #12213a;
  --ad-mut: #5b6678;
  --ad-line: #d9dfe7;
  --ad-acc: #1f5fa8;
  --ad-acc-s: #e6eefa;
  --ad-ok: #1b7f4b;
  --ad-ok-s: #e4f4ec;
  --ad-wa: #a8620a;
  --ad-wa-s: #fbefd9;
  --ad-er: #b42318;
  --ad-er-s: #fbe7e5;
  --ad-hd: #14233b;
}

html, body, [class*="css"], .stApp {
  font-family: "IBM Plex Sans", system-ui, "Segoe UI", Arial, sans-serif;
  color: var(--ad-ink);
  font-variant-numeric: tabular-nums;
}

.stApp {
  background-color: var(--ad-bg);
}

.block-container {
  padding-top: 4.5rem;
  padding-bottom: 3rem;
  max-width: 1400px;
}

/* Lacivert üst bar */
.st-key-ad_top {
  background: var(--ad-hd);
  color: #ffffff;
  padding: 12px 18px 10px 18px;
  border-radius: 6px;
  margin-bottom: 6px;
}
.st-key-ad_top [data-testid="stMarkdownContainer"] {
  margin-bottom: 0;
}
.ad-brand b {
  display: block;
  font-size: 1.05rem;
  font-weight: 600;
  letter-spacing: 0.02em;
  color: #ffffff;
  line-height: 1.3;
}
.ad-brand span {
  display: block;
  font-size: 0.78rem;
  color: #aab6c9;
  margin-top: 2px;
}
.st-key-ad_top label,
.st-key-ad_top [data-testid="stWidgetLabel"] p {
  color: #aab6c9 !important;
  font-size: 0.76rem !important;
  font-weight: 500 !important;
}
.st-key-ad_top [data-testid="stCaptionContainer"] p {
  color: #c7d2e2 !important;
  font-size: 0.76rem !important;
}
.st-key-ad_top [data-baseweb="select"] > div {
  background-color: #ffffff !important;
  border: 1px solid #3a4a66 !important;
  border-radius: 4px !important;
  min-height: 36px;
}
.st-key-ad_top [data-baseweb="select"] span,
.st-key-ad_top [data-baseweb="select"] div,
.st-key-ad_top [data-baseweb="select"] input {
  color: #12213a !important;
}
.st-key-ad_top [data-baseweb="select"] svg {
  fill: #12213a !important;
}
.st-key-ad_top [data-baseweb="input"] > div {
  background-color: #ffffff !important;
  border: 1px solid #3a4a66 !important;
  border-radius: 4px !important;
}
.st-key-ad_top input[type="text"] {
  color: #12213a !important;
}
.st-key-ad_top input[type="text"]::placeholder {
  color: #5b6678 !important;
}
.st-key-ad_top button[kind="secondary"],
.st-key-ad_top button[data-testid="stBaseButton-secondary"] {
  background-color: #1c2d49 !important;
  border: 1px solid #3a4a66 !important;
  color: #ffffff !important;
  border-radius: 4px !important;
}
.st-key-ad_top button[kind="secondary"]:hover,
.st-key-ad_top button[data-testid="stBaseButton-secondary"]:hover {
  background-color: #253b60 !important;
  border-color: #6aa5ec !important;
}

/* Sabit üst özet şeridi */
[data-testid="stLayoutWrapper"]:has(> .st-key-ad_strip),
[data-testid="stElementContainer"]:has(.st-key-ad_strip){position:sticky;top:3.75rem;z-index:100}
.st-key-ad_strip [data-testid="stMarkdownContainer"]{margin-bottom:0}
.st-key-ad_strip{background:#fff;border:1px solid #d9dfe7;border-radius:6px}

.ad-strip {
  display: grid;
  grid-template-columns: 1.1fr 1.8fr 1fr 1.05fr 0.85fr 0.75fr;
}
.ad-strip > div {
  padding: 9px 12px;
  border-right: 1px solid var(--ad-line);
  min-width: 0;
  overflow: hidden;
}
.ad-strip > div:last-child {
  border-right: 0;
}
.ad-strip > div > span {
  display: block;
  font-size: 0.74rem;
  color: var(--ad-mut);
  margin-bottom: 2px;
}
.ad-strip > div > b {
  display: inline-block;
  font-size: 0.95rem;
  font-weight: 600;
  color: var(--ad-ink);
  max-width: 100%;
}
.ad-strip .ad-tag {
  white-space: normal;
  line-height: 1.25;
}
@media (max-width: 960px) {
  .ad-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .ad-strip > div {
    border-bottom: 1px solid var(--ad-line);
  }
}

/* Kartlar (beyaz, ince çerçeveli, 6px köşe) */
[data-testid="stVerticalBlockBorderWrapper"] {
  background-color: var(--ad-surf);
  border: 1px solid var(--ad-line) !important;
  border-radius: 6px !important;
}

/* Seçili plan kartı mavi çerçevesi */
[class*="st-key-ad_plan_sel"] {
  border-color: var(--ad-acc) !important;
  box-shadow: 0 0 0 1px var(--ad-acc) !important;
  background-color: var(--ad-surf) !important;
}

/* Rozetler (pill tags) */
.ad-tag {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 10px;
  font-size: 0.75rem;
  font-weight: 500;
  line-height: 1.4;
  white-space: nowrap;
}
.ad-ok { background: var(--ad-ok-s); color: var(--ad-ok); }
.ad-wa { background: var(--ad-wa-s); color: var(--ad-wa); }
.ad-er { background: var(--ad-er-s); color: var(--ad-er); }
.ad-in { background: var(--ad-acc-s); color: var(--ad-acc); }

/* Plan öneri kutusu */
.ad-rec {
  padding: 9px 12px;
  background: var(--ad-acc-s);
  color: var(--ad-acc);
  border-radius: 4px;
  font-size: 0.82rem;
  min-height: 44px;
  margin: 6px 0 10px 0;
}
.ad-rec-no {
  padding: 9px 12px;
  background: var(--ad-bg);
  color: var(--ad-mut);
  border-radius: 4px;
  font-size: 0.82rem;
  min-height: 44px;
  margin: 6px 0 10px 0;
}

/* Sekme çubuğu */
.stTabs [data-baseweb="tab-list"] {
  background-color: var(--ad-surf);
  border: 1px solid var(--ad-line);
  border-radius: 6px;
  padding: 0 10px;
  gap: 4px;
  margin-bottom: 12px;
}
.stTabs button[data-baseweb="tab"] {
  font-weight: 500;
  color: var(--ad-mut);
  padding: 10px 14px;
}
.stTabs button[data-baseweb="tab"][aria-selected="true"] {
  color: var(--ad-acc);
  font-weight: 600;
}

/* Metrik ve başlık tipografisi */
[data-testid="stMetric"] {
  padding: 2px 0;
}
[data-testid="stMetricLabel"] p {
  font-size: 0.78rem;
  color: var(--ad-mut);
  font-weight: 500;
}
[data-testid="stMetricValue"] {
  font-size: 1.28rem;
  font-weight: 600;
  color: var(--ad-ink);
}
h2, h3 {
  font-weight: 600;
  color: var(--ad-ink);
}
h3 {
  font-size: 1.04rem !important;
}

/* Kenar çubuğu açık kurumsal görünüm */
[data-testid="stSidebar"] {
  background-color: var(--ad-surf);
  border-right: 1px solid var(--ad-line);
}

/* Buton köşeleri */
.stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {
  border-radius: 4px;
  font-weight: 500;
}
</style>
"""


def inject_css() -> None:
    """Kurumsal açık tema CSS kurallarını sayfaya enjekte eder."""
    st.markdown(_CSS, unsafe_allow_html=True)


def tag_html(text: str, tone: str = "in") -> str:
    """HTML rozet (`ad-tag`) bileşeni üretir (tone: ok | wa | er | in)."""
    cls = tone if tone in ("ok", "wa", "er", "in") else "in"
    return f'<span class="ad-tag ad-{cls}">{html.escape(text)}</span>'


def render_brand_html() -> str:
    """Üst lacivert başlığın solundaki marka ve alt başlık HTML'ini döndürür."""
    return (
        '<div class="ad-brand"><b>AUTODEFENSE</b>'
        "<span>Senaryo 1 (Arka Hat) – Kriz Anında Tedarik ve Rota Karar Sistemi</span></div>"
    )
