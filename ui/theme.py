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
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&display=swap">
<style>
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

html, body, .stApp {
  font-family: "IBM Plex Sans", system-ui, "Segoe UI", Arial, sans-serif;
  color: var(--ad-ink);
  font-variant-numeric: tabular-nums;
}

code, pre {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
}

.stApp {
  background-color: var(--ad-bg);
}

.block-container {
  padding-top: 3.6rem;
  padding-bottom: 2.4rem;
  max-width: 1320px;
}

/* Kompakt kriz özet bandı */
.st-key-ad_crisis_banner [data-testid="stAlert"] {
  padding: 0.45rem 0.85rem !important;
  margin-bottom: 0.35rem !important;
  border-radius: 6px !important;
}
.st-key-ad_crisis_banner [data-testid="stAlert"] p {
  font-size: 0.82rem !important;
  line-height: 1.38 !important;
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
.st-key-ad_top button:disabled {
  background-color: #16253e !important;
  border-color: #2c3c57 !important;
  color: #7d8ca3 !important;
  opacity: 0.72 !important;
}

/* Sabit üst özet şeridi */
[data-testid="stLayoutWrapper"]:has(> .st-key-ad_strip),
[data-testid="stElementContainer"]:has(.st-key-ad_strip),
[data-testid="stLayoutWrapper"].st-key-ad_strip {
  position: sticky;
  top: 3.75rem;
  z-index: 100;
}
.st-key-ad_strip [data-testid="stMarkdownContainer"] {
  margin-bottom: 0;
}
.st-key-ad_strip {
  background: var(--ad-surf);
  border: 1px solid var(--ad-line);
  border-radius: 6px;
  box-shadow: 0 2px 6px rgba(18, 33, 58, 0.06);
}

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
  [data-testid="stLayoutWrapper"]:has(> .st-key-ad_strip),
  [data-testid="stElementContainer"]:has(.st-key-ad_strip),
  [data-testid="stLayoutWrapper"].st-key-ad_strip {
    position: static;
  }
  .ad-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .ad-strip > div {
    border-bottom: 1px solid var(--ad-line);
  }
  .ad-strip > div:nth-child(2n) {
    border-right: 0;
  }
  .ad-strip > div:nth-last-child(-n+2) {
    border-bottom: 0;
  }
}

/* Kartlar (beyaz, ince çerçeveli, hafif derinlik — PDF taslağıyla uyumlu kurumsal görünüm) */
[data-testid="stVerticalBlockBorderWrapper"],
[class*="st-key-ad_card"],
[class*="st-key-ad_plan_"],
[class*="st-key-ad_kpi_"] {
  background-color: var(--ad-surf) !important;
  border: 1px solid var(--ad-line) !important;
  border-radius: 6px !important;
  box-shadow: 0 1px 2px rgba(18, 33, 58, 0.04) !important;
}
[class*="st-key-ad_kpi_"] {
  min-height: 112px;
}

/* Açılır kutular (expander) — temiz beyaz kart akordeonu */
[data-testid="stExpander"] {
  background-color: var(--ad-surf) !important;
  border: 1px solid var(--ad-line) !important;
  border-radius: 6px !important;
  box-shadow: 0 1px 2px rgba(18, 33, 58, 0.03);
}
[data-testid="stExpander"]:hover {
  border-color: #b8c4d4 !important;
}
[data-testid="stExpander"] summary p {
  font-weight: 500;
  font-size: 0.9rem;
  color: var(--ad-ink);
}

/* Darboğaz uyarı satırları (PDF taslağı rozet stili) */
.ad-alert-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 8px;
}
.ad-alert-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 0.85rem;
  line-height: 1.45;
  color: var(--ad-ink);
  padding: 6px 8px;
  border-radius: 5px;
  background: #f8f9fc;
  border: 1px solid #e7ecf2;
}
.ad-alert-row .ad-tag {
  flex: none;
  margin-top: 1px;
}

/* Seçili plan kartı mavi çerçevesi ve kompakt 2x3 plan metrikleri */
[class*="st-key-ad_plan_sel"] {
  border: 1px solid var(--ad-acc) !important;
  border-radius: 6px !important;
  box-shadow: 0 0 0 1px var(--ad-acc) !important;
  background-color: var(--ad-surf) !important;
}
[class*="st-key-ad_plan_"] [data-testid="stMetric"] {
  padding: 1px 0 !important;
}
[class*="st-key-ad_plan_"] [data-testid="stMetricLabel"] p {
  font-size: 0.72rem !important;
}
[class*="st-key-ad_plan_"] [data-testid="stMetricValue"] {
  font-size: 1.05rem !important;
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

/* Sekme çubuğu (PDF taslağıyla uyumlu alt çizgili temiz kurumsal şerit) */
.stTabs [data-baseweb="tab-list"] {
  background-color: var(--ad-surf);
  border: 1px solid var(--ad-line);
  border-radius: 6px;
  padding: 0 14px;
  gap: 6px;
  margin-bottom: 14px;
  box-shadow: 0 1px 2px rgba(18, 33, 58, 0.03);
}
.stTabs button[data-baseweb="tab"] {
  font-weight: 500;
  font-size: 0.9rem;
  color: var(--ad-mut);
  padding: 11px 14px;
  transition: color 0.15s ease;
}
.stTabs button[data-baseweb="tab"]:hover {
  color: var(--ad-ink);
}
.stTabs button[data-baseweb="tab"][aria-selected="true"] {
  color: var(--ad-acc);
  font-weight: 600;
}
/* İç (alt) sekme çubuklarını ana navigasyondan görsel olarak ayır */
.stTabs .stTabs [data-baseweb="tab-list"] {
  background-color: transparent;
  border: 0;
  border-bottom: 1px solid var(--ad-line);
  border-radius: 0;
  padding: 0 2px;
  margin-bottom: 10px;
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
    """Kurumsal açık tema CSS kurallarını sayfaya enjekte eder.

    Markdown HTML bloğu boş satırda sona erdiği için <link> ayrı çağrıyla, <style> ise boş satırsız verilir.
    """
    link_tag, _, style_part = _CSS.strip().partition("<style>")
    st.markdown(link_tag.strip(), unsafe_allow_html=True)
    css_body = "\n".join(ln for ln in ("<style>" + style_part).splitlines() if ln.strip())
    st.markdown(css_body, unsafe_allow_html=True)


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
