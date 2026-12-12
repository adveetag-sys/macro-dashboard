"""Macro Dashboard: USA -> India.   Run locally with:  streamlit run app.py"""
import html as _html
import json
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import importlib

import build
import config
import events
import indicator_info
import live
import simulator as sim
import topics

# Streamlit Cloud re-runs app.py after each push but keeps the other .py files it already loaded, so a push
# that changes them (new indicators, new simulator parts) would mix new and old code. Reloading them on every
# run (a few milliseconds) means a push never needs an app reboot.
for _mod in (config, build, topics, events, indicator_info, live, sim):
    importlib.reload(_mod)

from config import INDICATORS, PULSE, STAGES, TRENDS
from topics import TOPICS
from events import EVENTS, KEY
from indicator_info import INFO

EVENT_IMPACT = {
    "fomc": ("Fed decision", "Sets US rates. A hike or hawkish tone pushes US yields and the dollar up, which usually means FII selling and a weaker rupee. A cut does the reverse. India reacts the next morning."),
    "rbi": ("RBI decision", "Changes the repo rate and liquidity steps. Moves bond yields, Bank Nifty and the rupee the same day."),
    "us_jobs": ("US jobs", "Strong hiring keeps the Fed tight: yields and the dollar rise. One of the biggest market movers each month."),
    "us_cpi": ("US inflation", "A hot reading raises rate-hike fears: dollar up, FII outflows, pressure on Indian stocks."),
    "in_cpi": ("India inflation", "Above 6% raises the odds of an RBI hike; below 4% opens room for cuts. Moves bond yields and banks."),
    "in_gdp": ("India growth", "Strong growth supports earnings and foreign interest. A weak number raises rate-cut hopes."),
    "pmi": ("Factory surveys", "Early signal of growth turning. Above 50 = expanding."),
    "tax": ("Advance tax", "Companies pay tax to the government, pulling cash out of banks. Liquidity tightens for a few days and short-term rates jump; watch Bank Nifty."),
    "budget": ("Budget", "Sets government borrowing (bond supply, so India 10Y), taxes and spending. Usually a high-volatility day."),
}

st.set_page_config(page_title="Macro Dashboard · USA → India", layout="wide")

IND = {i["k"]: i for i in INDICATORS}
STAGE_COLOR = {"L": "#60A5FA", "T": "#A78BFA", "R": "#2DD4BF", "F": "#FBBF24"}
SIG_TEXT = {"T": "▲ Tailwind", "H": "▼ Headwind", "N": "● Neutral", "": "No data"}
SIG_STYLE = {"T": ("#0F3B2A", "#6EE7B7"), "H": ("#46161B", "#FCA5A5"), "N": ("#1F2A44", "#C7CEDB"), "": ("#1F2A44", "#8A93A4")}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

st.markdown("""<style>
.block-container{padding-top:2.2rem;padding-bottom:1rem;max-width:1500px}
.pill{display:inline-block;font-size:12px;font-weight:700;padding:2px 9px;border-radius:999px;white-space:nowrap}
.cap{font-size:11px;font-weight:700;letter-spacing:.07em;text-transform:uppercase;color:#A3ADBF;margin:0}
.big{font-family:ui-monospace,Menlo,monospace;font-weight:700;font-size:26px;color:#F9FAFB}
.stagehead{border-top:4px solid;padding:10px 4px 6px;margin-bottom:4px}
.rowline{display:flex;justify-content:space-between;gap:8px;align-items:baseline;font-size:14px}
.rowline b{font-family:ui-monospace,Menlo,monospace}
.muted{color:#A3ADBF;font-size:13px}
</style>""", unsafe_allow_html=True)


# ---------- data ----------
@st.cache_data(ttl=600)
def load(stamp):
    """stamp = file times, so new data is picked up as soon as it lands."""
    vals = pd.read_csv("data/monthly.csv", index_col="month")
    sigs = pd.read_csv("data/signals.csv", index_col="month", dtype=str).fillna("")
    asof = pd.read_csv("data/asof.csv", index_col="month", dtype=str).fillna("") if Path("data/asof.csv").exists() else sigs.copy().replace(r".*", "", regex=True)
    meta = json.loads(Path("data/meta.json").read_text()) if Path("data/meta.json").exists() else {}
    ev_path = Path("data/manual/events.csv")
    events = pd.read_csv(ev_path, comment="#", parse_dates=["date"]) if ev_path.exists() else pd.DataFrame(columns=["date", "event"])
    return vals, sigs, asof, meta, events


if not Path("data/monthly.csv").exists():
    st.error("No data yet. Run `python fetch.py` and then `python build.py` (see README).")
    st.stop()

stamp = tuple(Path(f).stat().st_mtime for f in ["data/monthly.csv", "data/signals.csv", "data/meta.json", "data/manual/events.csv"] if Path(f).exists())
vals, sigs, asof, meta, events = load(stamp)
months = list(vals.index)
vals, sigs = vals.copy(), sigs.copy()  # the cached copies stay untouched; live prices go into these
LATEST = json.loads(Path("data/latest.json").read_text()) if Path("data/latest.json").exists() else {}


@st.cache_data(ttl=300, show_spinner=False)
def live_quotes():
    """Near-live market prices from Yahoo Finance, kept for 5 minutes."""
    try:
        return live.fetch()
    except Exception:
        return {}


LIVE = live_quotes()
LIVE_AT = max((ts for _, ts in LIVE.values()), default=None)
if LIVE and months:
    _last = months[-1]
    _rules = {i["k"]: i["rule"] for i in INDICATORS}
    _changed = []
    for _k, (_v, _ts) in LIVE.items():
        _old = LATEST.get(_k, {}).get("date")
        if _k not in vals.columns or (_old and _ts.date() < pd.Timestamp(_old).date()):
            continue  # never replace a newer daily close with an older quote
        vals.loc[_last, _k] = _v
        LATEST[_k] = {"label": _ts.strftime("%d %b, %H:%M IST").lstrip("0"), "freq": "live", "date": _ts.strftime("%Y-%m-%d")}
        _changed.append(_k)
    if {"us10", "in10y"} & set(_changed) and "in10y" in vals.columns:  # the India-US gap moves with both 10Y yields
        vals.loc[_last, "gap"] = vals.loc[_last, "in10y"] - vals.loc[_last, "us10"]
        _changed.append("gap")
    for _k in _changed:  # re-label the latest month with the live value
        sigs.loc[_last, _k] = build.classify(vals[_k], _rules[_k]).loc[_last]


def fmt(k, v):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    return IND[k]["fmt"].format(v)


def pill(code):
    bg, fg = SIG_STYLE.get(code, SIG_STYLE[""])
    return f'<span class="pill" style="background:{bg};color:{fg}">{SIG_TEXT.get(code, "")}</span>'


def label_month(m):
    y, mm = m.split("-")
    return f"{MONTHS[int(mm) - 1]} {y}"


LIVE_FREQ = "live while the page is open (daily history)"
FREQ = {  # how often each indicator's own data really updates (the topic's freq covers several indicators)
    "usJobs": "monthly", "usCpi": "monthly", "pmi": "monthly", "gdp": "quarterly",
    "fed": "daily (the rate itself changes at the 8 Fed meetings a year)", "fedBs": "weekly", "usRes": "weekly",
    "in10y": "daily", "gap": "live (both yields)", "fii": "daily, shown as the month's total",
    "rbi": "at RBI policy meetings, about 6 a year", "inCpi": "monthly", "fx": "weekly (RBI, every Friday)",
    "inLiq": "daily (RBI money market operations), shown as the month's average", "inDur": "about every two weeks (RBI money market operations)", "inGdp": "quarterly", "cad": "quarterly",
}


def freq_of(k):
    return LIVE_FREQ if (k in live.TICKERS or k in live.CNBC) else FREQ.get(k, TOPICS[IND[k]["topic"]]["freq"])


def short_asof(k, month):
    """Compact 'when' tag for small spaces like the flow chart: live, 24 Nov, Oct, Q3."""
    if not (months and month == months[-1] and k in LATEST):
        return ""
    x = LATEST[k]
    if x["freq"] == "live":
        return "live"
    if x["freq"] in ("daily", "weekly", "fortnightly"):
        return pd.Timestamp(x["date"]).strftime("%d %b").lstrip("0")
    return x["label"].split(" ")[0]


def asof_note(k, month):
    if months and month == months[-1] and k in LATEST:  # latest month: the exact date (or live time) of the number
        live_tag = " · live" if LATEST[k]["freq"] == "live" else ""
        day = LATEST[k].get("last_day")
        day_tag = (f" (month to date) · {day['label']}: FII {'+' if day['fii'] >= 0 else '−'}₹{abs(day['fii']):,.0f} cr, "
                   f"DII {'+' if day['dii'] >= 0 else '−'}₹{abs(day['dii']):,.0f} cr") if day else ""
        return f"as of {LATEST[k]['label']}{live_tag}{day_tag}"
    a = asof.loc[month, k] if k in asof.columns else ""
    return f"as of {label_month(a)}" if a and a != month else ""


def val_at(k, month):
    return vals.loc[month, k] if month in vals.index else np.nan


def sig_at(k, month):
    return sigs.loc[month, k] if month in sigs.index else ""


SCORED = [i["k"] for i in INDICATORS if i["rule"]["type"] != "neutral"]


TREND = {i["k"] for i in INDICATORS if i["rule"].get("pct")} | {"fedBs", "gold", "silver"}
RATES = {"fed", "us10", "in10y", "gap", "rbi"}


@st.cache_data(show_spinner=False)
def state_ranks(v):
    """Each month described by numbers that are comparable across 25 years, as percentile ranks (0 to 1).
    Prices and balance sheets: 6-month % change (their level only drifts up over time).
    Interest rates: level and 6-month change. Everything else: level."""
    f = {}
    for k in v.columns:
        s = v[k]
        if k in TREND:
            f[k] = s.pct_change(6, fill_method=None) * 100
        elif k in RATES:
            f[k] = s
            f[k + "_chg"] = s.diff(6)
        else:
            f[k] = s
    return pd.DataFrame(f).rank(pct=True)


RANKS = state_ranks(vals)


def label_score(m1, m2):
    """Share of indicators that carry the same headwind/tailwind/neutral label in both months."""
    both = [k for k in SCORED if sig_at(k, m1) and sig_at(k, m2)]
    same = [k for k in both if sig_at(k, m1) == sig_at(k, m2)]
    return (len(same) / len(both) if both else 0.0), len(same), len(both)


def level_score(m1, m2):
    """How close the actual numbers are. Average gap in percentile rank, scaled so identical = 100%,
    two random months = about 33%, opposite ends of history = 0%."""
    if m1 not in RANKS.index or m2 not in RANKS.index:
        return 0.0, 0
    d = (RANKS.loc[m1] - RANKS.loc[m2]).abs().dropna()
    return (max(0.0, 1 - 2 * d.mean()) if len(d) else 0.0), len(d)


def match_score(m1, m2):
    """Half label agreement, half closeness of the actual numbers."""
    lab, same, n = label_score(m1, m2)
    lev, _ = level_score(m1, m2)
    return 0.5 * lab + 0.5 * lev, same, n, lab, lev


def first_of_topic(topic):
    return next(i["k"] for i in INDICATORS if i["topic"] == topic)


def open_page(k):
    st.session_state.open = k


CHART_CONFIG = {"displayModeBar": False, "scrollZoom": False, "doubleClick": False, "showTips": False}


def sparkline(series, color, height=70, marker=None, k=None, shade=None):
    """Line chart: hover shows month + value. Zoom, pan and drag are switched off."""
    s = series.copy()
    s.index = pd.PeriodIndex(s.index, freq="M").to_timestamp()
    labels = [fmt(k, v) if k else f"{v:,.2f}" for v in s.values]
    fig = go.Figure(go.Scatter(
        x=s.index, y=s.values, mode="lines", line=dict(color=color, width=2), connectgaps=False,
        customdata=labels, hovertemplate="%{x|%b %Y}<br><b>%{customdata}</b><extra></extra>"))
    for a, b, c in shade or []:
        fig.add_vrect(x0=pd.Period(a, "M").to_timestamp(), x1=pd.Period(b, "M").to_timestamp("M"),
                      fillcolor=c, opacity=0.18, line_width=0, layer="below")
    if marker is not None:
        fig.add_vline(x=pd.Period(marker, "M").to_timestamp(), line=dict(color="#FCD34D", width=1, dash="dot"))
    big = height > 80
    axis = dict(gridcolor="#1F2A44", fixedrange=True, showspikes=True, spikemode="across", spikesnap="data",
                spikethickness=1, spikedash="solid", spikecolor="#64748B")
    fig.update_layout(height=height, margin=dict(l=0, r=0, t=0, b=0), paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", showlegend=False, dragmode=False, hovermode="x",
                      hoverlabel=dict(bgcolor="#111A2E", bordercolor=color, font=dict(color="#E5E7EB", size=13)),
                      xaxis=dict(axis, visible=big), yaxis=dict(axis, visible=big, showspikes=False))
    return fig


# ---------- state & header ----------
ss = st.session_state
ss.setdefault("month", months[-1])
ss.setdefault("open", None)
ss.setdefault("view", "Dashboard")

VIEWS = ["Dashboard", "Understand the flow", "Past events", "Compare to past events", "Simulator"]
VIEW_SHORT = {"Understand the flow": "Flow", "Compare to past events": "Compare"}
h_title, h_views, h_live, h_year, h_month = st.columns([2.1, 4.4, 2.6, 0.85, 0.85], vertical_alignment="center")
with h_title:
    st.markdown(f"<div style='font-size:24px;font-weight:800;line-height:1.1'>USA → India</div>"
                f"<div class='muted' style='font-size:12px'>Macro dashboard · {label_month(ss.month)} · files {meta.get('built_at', '?')[:10]}</div>",
                unsafe_allow_html=True)
with h_views:
    ss.view = st.radio("View", VIEWS, horizontal=True, label_visibility="collapsed", format_func=lambda v: VIEW_SHORT.get(v, v),
                       index=VIEWS.index(ss.view) if ss.view in VIEWS else 0)
with h_live:
    lt, lb = st.columns([5, 1], vertical_alignment="center")
    if LIVE_AT is not None:
        lt.markdown(f"<div style='font-size:12px;line-height:1.3'><span style='color:#34D399'>●</span> Live · {LIVE_AT:%a %d %b, %H:%M} IST"
                    f"<br><span class='muted' style='font-size:11px'>refreshes every 5 min · Indian prices ~15 min behind</span></div>",
                    unsafe_allow_html=True)
    else:
        lt.markdown("<div style='font-size:12px'><span style='color:#F87171'>●</span> Live prices unavailable"
                    "<br><span class='muted' style='font-size:11px'>showing latest daily closes</span></div>", unsafe_allow_html=True)
    if lb.button("↻", help="Prices refresh by themselves every 5 minutes; this fetches them now"):
        live_quotes.clear()
        st.rerun()
years = sorted({m[:4] for m in months}, reverse=True)
year = h_year.selectbox("Year", years, index=years.index(ss.month[:4]), label_visibility="collapsed")
in_year = [m for m in months if m.startswith(year)]
cur_mm = ss.month if ss.month in in_year else in_year[-1]
month = h_month.selectbox("Month", in_year, index=in_year.index(cur_mm), format_func=lambda m: MONTHS[int(m[5:]) - 1],
                          label_visibility="collapsed")
if month != ss.month:
    ss.month, ss.open = month, None
    st.rerun()

m = ss.month
row_v, row_s = vals.loc[m], sigs.loc[m]


# ---------- detail page ----------
def detail_page(k):
    ind, t = IND[k], TOPICS[IND[k]["topic"]]
    st.button(f"← Back to {label_month(m)}", on_click=open_page, args=(None,))
    a, b = st.columns([3, 2])
    a.markdown(f"<p class='cap' style='color:{STAGE_COLOR[ind['stage']]}'>{STAGES[ind['stage']][1]}</p>", unsafe_allow_html=True)
    a.header(ind["label"])
    a.caption(f"{ind['sub']} · updates {freq_of(k)}" + (f" · latest reading {asof_note(k, m)}" if asof_note(k, m) else ""))
    b.markdown(f"<p class='cap'>On {label_month(m)}</p><div class='big'>{fmt(k, row_v[k])}</div>{pill(row_s[k])} for India",
               unsafe_allow_html=True)
    info = INFO.get(k, {})
    c = st.columns(2)
    with c[0].container(border=True):
        st.markdown("<p class='cap'>What it is</p>", unsafe_allow_html=True)
        st.write(info.get("what", t["what"]))
        st.markdown("<p class='cap'>Where it comes from</p>", unsafe_allow_html=True)
        st.write(info.get("source", "") + (f" While the page is open, the latest value comes live from Yahoo Finance ({live.TICKERS[k]}), "
                                           "refreshed every 5 minutes." if k in live.TICKERS else " While the page is open, the latest value comes live from CNBC's quote feed, refreshed every 5 minutes." if k in live.CNBC else ""))
    with c[1].container(border=True):
        st.markdown("<p class='cap'>How to read it</p>", unsafe_allow_html=True)
        st.write(info.get("read", t["how"]))
        st.markdown("<p class='cap'>What to watch</p>", unsafe_allow_html=True)
        st.write(info.get("watch", ""))
    with st.container(border=True):
        st.markdown("<p class='cap'>How it reaches India</p>", unsafe_allow_html=True)
        st.write(info.get("path", t["india"]))
    left, right = st.columns([3, 2])
    with left.container(border=True):
        span = st.radio("Range", ["Last 10 years", "Full history"], horizontal=True, label_visibility="collapsed", key=f"span-{k}")
        s_all = vals[k].dropna()
        if span == "Last 10 years":
            s_all = s_all[s_all.index >= str(int(m[:4]) - 10) + m[4:]]
            s_all = s_all[s_all.index <= months[-1]]
        shade = [(e["runup"], e["worst"], e["color"]) for e in EVENTS.values()
                 if len(s_all) and e["worst"] >= s_all.index[0] and e["runup"] <= s_all.index[-1]]
        st.markdown("<p class='cap'>Dotted line = selected month · shaded = past events (run-up to worst)</p>", unsafe_allow_html=True)
        st.plotly_chart(sparkline(s_all, STAGE_COLOR[ind["stage"]], height=320, marker=m, k=k, shade=shade), width="stretch", config=CHART_CONFIG)
        counts = sigs[k].value_counts()
        st.caption(f"Since 1995: headwind in {counts.get('H', 0)} months, tailwind in {counts.get('T', 0)}, neutral in {counts.get('N', 0)}.")
    with right.container(border=True):
        st.markdown("<p class='cap'>Last 24 months</p>", unsafe_allow_html=True)
        idx = months.index(m)
        hist = pd.DataFrame({"Month": [label_month(x) for x in months[max(0, idx - 23): idx + 1]],
                             "Value": [fmt(k, vals.loc[x, k]) for x in months[max(0, idx - 23): idx + 1]],
                             "For India": [SIG_TEXT.get(sigs.loc[x, k], "") for x in months[max(0, idx - 23): idx + 1]]})
        st.dataframe(hist.iloc[::-1], hide_index=True, width="stretch", height=320)
    with st.container(border=True):
        st.markdown("<p class='cap'>In past events</p>", unsafe_allow_html=True)
        rows = []
        for e in EVENTS.values():
            rows.append({"Event": e["name"],
                         "Run-up": f"{fmt(k, val_at(k, e['runup']))}  ({label_month(e['runup'])})",
                         "Worst point": f"{fmt(k, val_at(k, e['worst']))}  ({label_month(e['worst'])})",
                         "For India at worst": SIG_TEXT.get(sig_at(k, e["worst"]), "")})
        rows.append({"Event": "Selected month", "Run-up": "", "Worst point": f"{fmt(k, row_v[k])}  ({label_month(m)})",
                     "For India at worst": SIG_TEXT.get(row_s[k], "")})
        df = pd.DataFrame(rows)
        st.dataframe(df, hide_index=True, width="stretch")
    with st.container(border=True):
        st.markdown("<p class='cap'>In the chain</p>", unsafe_allow_html=True)
        p, ch = st.columns(2)
        p.write("Driven by")
        for tp in t["parents"] or []:
            p.button(f"← {TOPICS[tp]['name']}", key=f"p-{tp}", on_click=open_page, args=(first_of_topic(tp),))
        if not t["parents"]:
            p.caption("Starts the chain")
        ch.write("Drives")
        for tp in t["children"] or []:
            ch.button(f"{TOPICS[tp]['name']} →", key=f"c-{tp}", on_click=open_page, args=(first_of_topic(tp),))
        if not t["children"]:
            ch.caption("End of the chain")


if ss.open:
    detail_page(ss.open)
    st.stop()


# ---------- dashboard (one screen) ----------
DASH_CSS = """<style>
.st-key-dash [data-testid="stVerticalBlock"]{gap:.45rem}
.st-key-dash [data-testid="stHorizontalBlock"]{gap:.5rem}
.tile{border-radius:10px;padding:5px 8px 4px;display:grid;grid-template-columns:minmax(0,1fr) 42px;column-gap:4px;line-height:1.25;min-height:60px}
.tile .n{font-size:11.5px;grid-column:1/3;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;opacity:.95}
.tile .v{font-size:14px;font-weight:700;white-space:nowrap;font-family:ui-monospace,Menlo,monospace;overflow:hidden;text-overflow:ellipsis}
.tile .w{font-size:10.5px;opacity:.85;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tile svg{grid-row:2;grid-column:2;align-self:center}
.tile .w{grid-column:1/3}
.tile.T{background:#0F3B2A;color:#6EE7B7}.tile.H{background:#46161B;color:#FCA5A5}.tile.N,.tile.X{background:#1A2338;color:#C7CEDB}
[class*="st-key-tile_"]{position:relative;min-height:60px}
[class*="st-key-tile_"] .stMarkdown,[class*="st-key-tile_"] .stElementContainer{margin-bottom:0!important}
.tile{box-sizing:border-box;height:60px;padding-top:4px!important}
[class*="st-key-tile_"]:hover .tile{outline:1px solid #64748B}
[class*="st-key-tile_"] [class*="st-key-pick-"]{position:absolute!important;inset:0!important;z-index:3;width:100%!important;height:100%!important;margin:0!important}
[class*="st-key-tile_"] [class*="st-key-pick-"] .stButton,[class*="st-key-tile_"] [class*="st-key-pick-"] .stButton>div{width:100%!important;height:100%!important}
[class*="st-key-tile_"] [class*="st-key-pick-"] button{width:100%!important;height:100%!important;min-height:0;opacity:0;cursor:pointer;padding:0}
.tile.sel{outline:2px solid #E5E7EB;outline-offset:-1px}
.sthead{display:flex;justify-content:space-between;align-items:center;font-size:13.5px;font-weight:700}
.bal{display:flex;height:4px;border-radius:2px;overflow:hidden;margin:4px 0 2px}
.chip{font-size:10.5px;padding:1px 7px;border-radius:999px;background:#1F2A44;color:#C7CEDB;margin-left:4px}
.ev{position:relative;padding-left:18px;margin-bottom:9px;font-size:12.5px;line-height:1.35}
.ev .dot{position:absolute;left:0;top:4px;width:10px;height:10px;border-radius:50%}
.chg{display:flex;gap:9px;align-items:flex-start;font-size:13px;line-height:1.3;margin-bottom:7px}
.chg .ic{width:22px;height:22px;border-radius:6px;display:flex;align-items:center;justify-content:center;font-size:12px;flex-shrink:0}
</style>"""


def change_txt(k, now, prev):
    """Change since last month, in the indicator's own units (% for prices, points for rates)."""
    if pd.isna(now) or pd.isna(prev):
        return ""
    if k in TREND or IND[k]["rule"].get("pct"):
        if not prev:
            return ""
        p = (now / prev - 1) * 100
        return "flat" if abs(p) < 0.05 else f"{'▲' if p > 0 else '▼'} {abs(p):.1f}%"
    d = now - prev
    if abs(d) < 1e-9:
        return "flat"
    s = fmt(k, abs(d)).replace("+", "").replace(" lakh cr", " L cr")
    if s.endswith("%") and k != "cad":
        s = s[:-1]
    return f"{'▲' if d > 0 else '▼'} {s}"


def spark_svg(s, w=42, h=20):
    s = s.dropna()
    if len(s) < 3:
        return f"<svg width='{w}' height='{h}'></svg>"
    lo, hi = float(s.min()), float(s.max())
    r = (hi - lo) or 1
    pts = " ".join(f"{i * w / (len(s) - 1):.1f},{h - 2 - (v - lo) / r * (h - 4):.1f}" for i, v in enumerate(s.values))
    return (f"<svg width='{w}' height='{h}' viewBox='0 0 {w} {h}'><polyline fill='none' stroke='currentColor' "
            f"stroke-width='1.5' stroke-linejoin='round' points='{pts}'/></svg>")


def short_val(k, v):
    """Tile-sized value: same number, shorter units."""
    if pd.isna(v):
        return "—"
    if k == "fii":
        sign = "+" if v >= 0 else "−"
        return f"{sign}₹{abs(v) / 1000:.1f}k cr" if abs(v) >= 10000 else f"{sign}₹{abs(v):,.0f}cr"
    if k in ("inLiq", "inDur"):
        return f"₹{v:+.1f}L"
    return fmt(k, v).replace(" pts", "")


QUARTERLY = {"gdp", "inGdp", "cad"}


def reading_period(k):
    """Month of the latest real reading, from data/latest.json ('Nov 2026', 'Q3 2026', 'Jul 2026'), or None."""
    x = LATEST.get(k, {})
    if x.get("freq") not in ("monthly", "quarterly"):
        return None
    lab = str(x.get("label", ""))
    try:
        if lab.startswith("Q"):
            q, y = lab.split()
            return pd.Period(f"{y}{q}", "Q").asfreq("M", "start")
        return pd.Period(pd.to_datetime(lab, format="%b %Y"), "M")
    except Exception:
        return None


def prev_reading(k, month):
    """The reading before the one shown for `month` (monthly and quarterly data repeat until the next release)."""
    rp = reading_period(k) if month == months[-1] else None
    if rp is not None:  # latest month: step back one release from the reading's own period
        prev = str(rp - (3 if k in QUARTERLY else 1))
        return vals.loc[prev, k] if prev in vals.index else np.nan

    def src(mm):
        a = asof.loc[mm, k] if (k in asof.columns and mm in asof.index) else ""
        return a or mm
    cur, i = src(month), months.index(month) - 1
    while i >= 0:
        if src(months[i]) != cur:
            return vals.loc[months[i], k]
        i -= 1
    return np.nan


# event types in data/manual/events.csv -> the indicator that the release updates
NEWS_OF = {"us_cpi": "usCpi", "in_cpi": "inCpi", "us_jobs": "usJobs", "fomc": "fed", "rbi": "rbi", "in_gdp": "inGdp",
           "us_gdp": "gdp", "pmi": "pmi"}
RATE_NAME = {"fed": "Fed", "rbi": "RBI"}


def news_line(k, month, when):
    """(signal, headline, detail) for a release: what came out, compared with the reading before it."""
    v, p = vals.loc[month, k], prev_reading(k, month)
    info = LATEST.get(k, {})
    period = info.get("label", "")
    rp = reading_period(k)
    if k in QUARTERLY and rp is not None:
        period = f"{rp.strftime('%b')}–{(rp + 2).strftime('%b %Y')}"
    d = v - p if pd.notna(v) and pd.notna(p) else np.nan
    sig = sigs.loc[month, k] if k in sigs.columns else ""
    impact = {"T": "tailwind for India", "H": "headwind for India"}.get(sig, "neutral for India")
    day = f"{when:%d %b}"
    if k in RATE_NAME:  # policy decisions: hike / cut / hold
        if pd.isna(d) or abs(d) < 0.05:
            head = f"<b>{RATE_NAME[k]} held</b> rates at {fmt(k, v)}"
        else:
            head = f"<b>{RATE_NAME[k]} {'hiked' if d > 0 else 'cut'}</b> by {abs(d):.2f} to {fmt(k, v)}"
        return sig, head, f"{day} · {impact}"
    name = IND[k]["label"]
    if k in ("usCpi", "inCpi", "usJobs", "pmi"):  # monthly releases cover the month before; is that reading in yet?
        due = (pd.Period(when, "M") - 1).strftime("%b %Y")
        try:
            behind = pd.Period(period, "M") < pd.Period(due, "M")
        except Exception:
            behind = False
        if behind:
            return "N", f"<b>{name}</b> for {due[:3]} is out", f"{day} · the number arrives with the next data update"
    if pd.isna(d):
        return sig, f"<b>{name}</b> {fmt(k, v)}", f"{day} · {period} · {impact}"
    if abs(d) < 1e-9:
        verb = "unchanged at"
    elif k in ("usCpi", "inCpi"):
        verb = "rose to" if d > 0 else "eased to"
    elif k in ("usJobs",):
        verb = "came in at"
    else:
        verb = "rose to" if d > 0 else "fell to"
    return sig, f"<b>{name}</b> {verb} {fmt(k, v)}", f"from {fmt(k, p)} · {period} data, out {day} · {impact}"


# indicators that have a daily (or weekly) history behind the monthly table: raw file and scale
HERO_DAILY = {"nifty": ("nifty", 1), "bank": ("bank", 1), "sp": ("sp", 1), "ndx": ("ndx", 1), "gold": ("gold", 1),
              "silver": ("silver", 1), "dxy": ("dxy", 1), "inVix": ("invix", 1), "vix": ("vix", 1), "brent": ("brent", 1),
              "us10": ("us10", 1), "inr": ("usdinr", 1), "fed": ("dff", 1), "fedBs": ("walcl", 1e-6), "usRes": ("wresbal", 1e-6),
              "in10y": ("in10", 1), "fx": ("fx_in", 1e-3), "inLiq": ("liq_d", 1)}


@st.cache_data(show_spinner=False)
def hero_series(k, stamp):
    """(series, is_daily) for the big chart: the daily history when there is one, else the monthly values."""
    if k in HERO_DAILY:
        name, scale = HERO_DAILY[k]
        try:
            s = build.load_daily(name, config.RAW[name])
        except Exception:
            s = None
        if s is not None and len(s) > 30:
            s = s * scale
            if k == "in10y":  # the monthly OECD history before the daily record starts
                s = s[s.index >= s.index[-1] - pd.DateOffset(years=6)]
            return s.dropna(), True
    s = vals[k].dropna().copy()
    s.index = pd.PeriodIndex(s.index, freq="M").to_timestamp()
    return s, False


def set_hero(k):
    st.session_state.hero = k


def tile_click(k):
    """First click shows the indicator in the big chart; clicking the one already shown opens its page."""
    if st.session_state.get("hero", "nifty") == k:
        open_page(k)
    else:
        st.session_state.hero = k


def score_of(month):
    s = sigs.loc[month] if month in sigs.index else pd.Series(dtype=str)
    return int((s == "T").sum()), int((s == "H").sum())


if ss.view == "Dashboard":
    st.markdown(DASH_CSS, unsafe_allow_html=True)
    idx = months.index(m)
    prev_m = months[idx - 1] if idx else m
    window = months[max(0, idx - 11): idx + 1]
    latest = m == months[-1]
    today = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None).normalize()

    with st.container(key="dash"):
        # ----- hero row: Nifty chart · market weather · what changed -----
        c_hero, c_gauge, c_news = st.columns([2.15, 1, 1.35])
        with c_hero.container(border=True, height=292):
            hk = ss.hero if ss.get("hero") in IND else "nifty"
            hs, daily = hero_series(hk, stamp)
            hs = hs.copy()
            if latest and hk in LIVE:
                lv, lts = LIVE[hk]
                day = pd.Timestamp(lts.date())
                if hs.empty or day >= hs.index[-1]:
                    hs.loc[day] = lv
                    hs = hs.sort_index()
            if not latest and len(hs):
                hs = hs[hs.index <= pd.Period(m, "M").to_timestamp("M")]
            if not daily and len(hs):  # monthly/quarterly values repeat until the next release: stop at the latest real reading
                rp = reading_period(hk) if latest else None
                src = str(rp) if rp is not None else (asof.loc[m, hk] if (hk in asof.columns and m in asof.index and asof.loc[m, hk]) else m)
                hs = hs[hs.index <= pd.Period(src, "M").to_timestamp()]
            end = hs.index[-1] if len(hs) else pd.Timestamp.today()
            sig = row_s[hk] or "X"
            lc, fillc = {"T": ("#34D399", "rgba(52,211,153,0.10)"), "H": ("#F87171", "rgba(248,113,113,0.10)")}.get(
                sig, ("#93A3BF", "rgba(147,163,191,0.10)"))
            top_a, top_b = st.columns([1.25, 1], vertical_alignment="top")
            if len(hs) > 1:
                last = hs.iloc[-1]
                mon_base = hs[hs.index < pd.Timestamp(end.year, end.month, 1)]
                yr_base = hs[hs.index <= end - pd.DateOffset(years=1)]
                step = change_txt(hk, last, hs.iloc[-2] if daily else prev_reading(hk, m))
                step_lbl = ("today" if latest and end.normalize() >= today - pd.Timedelta(days=4) else f"on {end:%d %b}") if daily \
                    else "vs last reading"
                scol = "#34D399" if step.startswith("▲") else "#F87171" if step.startswith("▼") else "#A3ADBF"
                parts = []
                if daily and len(mon_base):
                    parts.append(f"{change_txt(hk, last, mon_base.iloc[-1]) or 'flat'} this month")
                if len(yr_base):
                    parts.append(f"{change_txt(hk, last, yr_base.iloc[-1]) or 'flat'} over 1 year")
                note = asof_note(hk, m)
                big = short_val(hk, last) if len(fmt(hk, last)) > 9 else fmt(hk, last)
                parts.insert(0, f"<span style='color:{scol}'>{step or 'flat'} {step_lbl}</span>")
                top_a.markdown(
                    f"<p class='cap' style='white-space:nowrap;overflow:hidden;text-overflow:ellipsis'>{IND[hk]['label']} "
                    f"<span style='color:{lc};letter-spacing:0'>{SIG_TEXT.get(row_s[hk], '')}</span></p>"
                    f"<div style='font-size:28px;font-weight:800;line-height:1.15;font-family:ui-monospace,Menlo,monospace;white-space:nowrap'>{big}</div>"
                    f"<div class='muted' style='font-size:12px;line-height:1.35'>{' · '.join(parts)}{'<br>' + note if note else ''}</div>",
                    unsafe_allow_html=True)
            with top_b:
                rng = st.segmented_control("Range", ["1M", "6M", "1Y", "5Y"], default="1Y", key="hero_range",
                                           label_visibility="collapsed") or "1Y"
                if hk == "nifty":
                    mini = "".join(f"<div style='text-align:right'><div class='muted' style='font-size:11px'>{IND[k]['label']}</div>"
                                   f"<div style='font-size:15px;font-weight:700;font-family:ui-monospace,Menlo,monospace'>{short_val(k, row_v[k])}</div></div>"
                                   for k in ("inr", "us10", "inVix"))
                    st.markdown(f"<div style='display:flex;gap:14px;justify-content:flex-end'>{mini}</div>", unsafe_allow_html=True)
                else:
                    b1, b2 = st.columns(2)
                    b1.button("← Nifty", on_click=set_hero, args=("nifty",), width="stretch", key="hero-back")
                    b2.button("Full page ›", on_click=open_page, args=(hk,), width="stretch", key="hero-open", type="primary")
            span = {"1M": pd.DateOffset(months=1), "6M": pd.DateOffset(months=6), "1Y": pd.DateOffset(years=1), "5Y": pd.DateOffset(years=5)}[rng]
            sd = hs[hs.index >= end - span]
            if not daily and len(sd) < 6:  # monthly or quarterly data: always show enough points to see a trend
                sd = hs.iloc[-6:]
            if len(sd) > 1:
                labels = [fmt(hk, v) for v in sd.values]
                fig = go.Figure(go.Scatter(x=sd.index, y=sd.values, mode="lines" if daily or len(sd) > 30 else "lines+markers",
                                           line=dict(color=lc, width=2), marker=dict(size=5), fill="tozeroy", fillcolor=fillc,
                                           customdata=labels, hovertemplate="%{x|%d %b %Y}<br><b>%{customdata}</b><extra></extra>"))
                # policy decisions inside the window: RBI (amber) and Fed (blue)
                past = events[(events["date"] >= sd.index[0]) & (events["date"] <= sd.index[-1] + pd.Timedelta(days=1))]
                for j, (_, e) in enumerate(past[past["type"].astype(str).str.strip().isin(["rbi", "fomc"])].iterrows()):
                    t = str(e.get("type", "")).strip()
                    if True:
                        c = "#FBBF24" if t == "rbi" else "#60A5FA"
                        fig.add_vline(x=e["date"], line=dict(color=c, width=1, dash="dot"))
                        fig.add_annotation(x=e["date"], y=1 - 0.09 * (j % 3), yref="paper", text=f"{'RBI' if t == 'rbi' else 'Fed'} {e['date']:%d %b}",
                                           showarrow=False, xanchor="right", yanchor="top", font=dict(size=10, color=c))
                lo, hi = float(sd.min()), float(sd.max())
                pad = (hi - lo) * 0.08 or abs(hi) * 0.05 or 1
                ax = dict(gridcolor="#1F2A44", fixedrange=True)
                fig.update_layout(height=170, margin=dict(l=0, r=0, t=4, b=0), paper_bgcolor="rgba(0,0,0,0)",
                                  plot_bgcolor="rgba(0,0,0,0)", showlegend=False, dragmode=False, hovermode="x",
                                  hoverlabel=dict(bgcolor="#111A2E", font=dict(color="#E5E7EB", size=12)),
                                  xaxis=dict(ax, showgrid=False), yaxis=dict(ax, range=[lo - pad, hi + pad]))
                st.plotly_chart(fig, width="stretch", config=CHART_CONFIG, key="hero-chart")
            else:
                st.caption("Not enough data for this range.")

        with c_gauge.container(border=True, height=292):
            nT, nH = score_of(m)
            pT, pH = score_of(prev_m)
            nN = int((row_s == "N").sum())
            total = max(nT + nH + nN, 1)
            score, prev_score = nT - nH, pT - pH
            ang = np.pi * (1 - (score / total + 1) / 2)  # -total -> left, +total -> right
            nx, ny = 110 + 62 * np.cos(ang), 112 - 62 * np.sin(ang)
            mood, mcol = (("Strong tailwind", "#34D399") if score >= 0.35 * total else ("Mild tailwind", "#34D399") if score >= 3
                          else ("Strong headwind", "#F87171") if score <= -0.35 * total else ("Mild headwind", "#F87171") if score <= -3
                          else ("Mixed", "#C7CEDB"))
            trend = "same as" if score == prev_score else ("better than" if score > prev_score else "worse than")
            st.markdown(
                f"<p class='cap'>Market weather for India</p>"
                f"<div style='text-align:center'><svg viewBox='0 0 220 124' width='100%' style='max-width:220px'>"
                f"<path d='M22 112 A88 88 0 0 1 66 36' fill='none' stroke='#F87171' stroke-width='14' stroke-linecap='round' opacity='.75'/>"
                f"<path d='M74 31 A88 88 0 0 1 146 31' fill='none' stroke='#6B7280' stroke-width='14' stroke-linecap='round' opacity='.7'/>"
                f"<path d='M154 36 A88 88 0 0 1 198 112' fill='none' stroke='#34D399' stroke-width='14' stroke-linecap='round' opacity='.75'/>"
                f"<line x1='110' y1='112' x2='{nx:.1f}' y2='{ny:.1f}' stroke='#E5E7EB' stroke-width='4' stroke-linecap='round'/>"
                f"<circle cx='110' cy='112' r='7' fill='#E5E7EB'/>"
                f"</svg>"
                f"<div style='font-size:19px;font-weight:800;color:{mcol};margin-top:-2px'>{score:+d} · {mood}</div>"
                f"<div style='font-size:13px;margin-top:2px'><span style='color:#34D399'>▲ {nT} tailwinds</span> · "
                f"<span style='color:#F87171'>▼ {nH} headwinds</span> · <span style='color:#C7CEDB'>● {nN}</span></div>"
                f"<div class='muted' style='font-size:12px;margin-top:4px'>{trend} {label_month(prev_m)} ({prev_score:+d})</div>"
                f"<div class='muted' style='font-size:11px;margin-top:2px'>score = tailwinds − headwinds</div></div>",
                unsafe_allow_html=True)

        with c_news.container(border=True, height=292):
            st.markdown(f"<p class='cap' style='margin-bottom:8px'>{'What changed · last 5 weeks' if latest else 'What changed since ' + label_month(prev_m)}</p>",
                        unsafe_allow_html=True)
            ICON = {"T": ("▲", "#0F3B2A", "#6EE7B7"), "H": ("▼", "#46161B", "#FCA5A5"), "N": ("●", "#1F2A44", "#C7CEDB")}
            IMPACT = {"T": "tailwind for India", "H": "headwind for India", "N": "neutral for India"}
            items, seen = [], set()
            # (a) the news: data releases and policy decisions in the window, newest first, read off the numbers themselves
            win_end = today if latest else pd.Period(m, "M").to_timestamp("M")
            win = events[(events["date"] <= win_end) & (events["date"] > win_end - pd.Timedelta(days=35))].sort_values("date", ascending=False)
            for _, e in win.iterrows():
                k = NEWS_OF.get(str(e.get("type", "")).strip())
                if not k or k in seen or k not in IND:
                    continue
                seen.add(k)
                items.append(news_line(k, m, e["date"]))
            # (b) markets: indicators whose tailwind/headwind label flipped this month
            flips = []
            for i in INDICATORS:
                k = i["k"]
                if i["rule"]["type"] == "neutral" or k in seen:
                    continue
                a_, b_ = sig_at(k, prev_m), row_s[k]
                if a_ and b_ and a_ != b_:
                    flips.append((2 if "N" not in (a_, b_) else 1, k, b_))
            for _, k, b_ in sorted(flips, key=lambda t: -t[0]):
                ch = change_txt(k, row_v[k], prev_reading(k, m))
                items.append((b_, f"<b>{IND[k]['label']}</b> {'turned a tailwind' if b_ == 'T' else 'turned a headwind' if b_ == 'H' else 'went neutral'}",
                              f"now {short_val(k, row_v[k])}{' · ' + ch if ch and ch != 'flat' else ''} this month"))
            lines = []
            for sg, head, sub in items:
                sym, bg, fg = ICON.get(sg, ICON["N"])
                lines.append(f"<div class='chg'><span class='ic' style='background:{bg};color:{fg}'>{sym}</span><div>{head}"
                             f"<br><span class='muted' style='font-size:12px'>{sub}</span></div></div>")
            if not lines:
                lines.append("<div class='muted' style='font-size:13px'>No releases or label changes in this window.</div>")
            st.markdown(f"<div style='height:160px;overflow-y:auto;padding-right:4px'>{''.join(lines)}</div>", unsafe_allow_html=True)
            best = None
            for ek, e in EVENTS.items():
                for ph in ("runup", "worst"):
                    sc = match_score(m, e[ph])[0]
                    if best is None or sc > best[0]:
                        best = (sc, ek, ph)
            if best:
                sc, ek, ph = best

                def go_compare(ek=ek, ph=ph):
                    ss.view, ss.cmp_month, ss.cmp_event, ss.cmp_phase = "Compare to past events", m, ek, ph

                st.markdown("<div style='height:4px'></div>", unsafe_allow_html=True)
                st.button(f"Most like: {EVENTS[ek].get('short', EVENTS[ek]['name'])} {'run-up' if ph == 'runup' else 'worst point'} · {sc:.0%}  ›",
                          on_click=go_compare, width="stretch", help="Open the Compare page for this event")

        # ----- the chain: four stages of tiles + coming up -----
        cols = st.columns([1, 1, 1, 1, 0.9])
        for col, (stage, (num, title, note)) in zip(cols, STAGES.items()):
            with col:
                ks = [i["k"] for i in INDICATORS if i["stage"] == stage and vals[i["k"]].notna().any()]
                nT_ = sum(row_s[k] == "T" for k in ks)
                nH_ = sum(row_s[k] == "H" for k in ks)
                nN_ = len(ks) - nT_ - nH_
                st.markdown(
                    f"<div class='sthead'><span><span style='color:{STAGE_COLOR[stage]}'>●</span> {num} · {title}</span>"
                    f"<span style='font-weight:400;font-size:12px'><span style='color:#34D399'>▲{nT_}</span> "
                    f"<span style='color:#F87171'>▼{nH_}</span></span></div>"
                    f"<div class='bal'><span style='flex:{nT_};background:#34D399'></span><span style='flex:{nN_};background:#4B5563'></span>"
                    f"<span style='flex:{nH_};background:#F87171'></span></div><div style='height:10px'></div>", unsafe_allow_html=True)
                for r in range(0, len(ks), 2):
                    pair = st.columns(2)
                    for pc, k in zip(pair, ks[r:r + 2]):
                        with pc.container(key=f"tile_{k}"):
                            sgn = row_s[k] or "X"
                            if k == "fii" and latest and LATEST.get("fii", {}).get("last_day"):
                                d = LATEST["fii"]["last_day"]
                                sub = f"{d['label']}: {'+' if d['fii'] >= 0 else '−'}₹{abs(d['fii']):,.0f} cr"
                            else:
                                ch = change_txt(k, row_v[k], prev_reading(k, m))
                                when = short_asof(k, m)
                                sub = " · ".join(x for x in (ch, when) if x)
                            note_ = asof_note(k, m)
                            tip = f"{IND[k]['label']}: {SIG_TEXT.get(row_s[k], '')} for India{' · ' + note_ if note_ else ''}. Click to chart it; click again for its full page."
                            st.markdown(f"<div class='tile {sgn}{' sel' if k == ss.get('hero', 'nifty') else ''}' title='{_html.escape(tip, quote=True)}'><span class='n'>{IND[k]['label']}</span>"
                                        f"<span class='v'>{short_val(k, row_v[k])}</span>{spark_svg(vals.loc[window, k])}"
                                        f"<span class='w'>{sub or '&nbsp;'}</span></div>", unsafe_allow_html=True)
                            st.button("Open", key=f"pick-{k}", on_click=tile_click, args=(k,))

        with cols[4].container(border=True, height=372):
            start = pd.Period(m, "M").to_timestamp()
            if latest:  # the latest month: only what is still ahead (today included), so passed events drop off by themselves
                start = max(start, today)
            nxt = events[events["date"] >= start].sort_values("date").head(5)
            DOT = {"fomc": "#F87171", "rbi": "#F87171", "us_cpi": "#FBBF24", "in_cpi": "#FBBF24", "us_jobs": "#FBBF24",
                   "budget": "#F87171", "in_gdp": "#A78BFA", "pmi": "#A78BFA", "tax": "#6B7280"}
            html = ["<div class='sthead' style='margin-bottom:10px'>Coming up</div>"]
            if nxt.empty:
                html.append("<div class='muted' style='font-size:12px'>Add dates to data/manual/events.csv to list them here.</div>")
            for _, e in nxt.iterrows():
                t = str(e.get("type", "")).strip()
                tag, note_ = EVENT_IMPACT.get(t, ("", ""))
                days = (e["date"].normalize() - today).days
                if days == 0:
                    chip = "<span class='chip' style='background:#46161B;color:#FCA5A5'>today</span>"
                elif days == 1:
                    chip = "<span class='chip' style='background:#46161B;color:#FCA5A5'>tomorrow</span>"
                elif 1 < days <= 7:
                    chip = f"<span class='chip'>in {days} days</span>"
                else:
                    chip = ""
                name = str(e["event"]).replace(" (expected)", "*")
                html.append(f"<div class='ev' title='{_html.escape((tag + ": " + note_) if note_ else "", quote=True)}'><span class='dot' style='background:{DOT.get(t, '#6B7280')}'></span>"
                            f"<b>{e['date']:%a %d %b}</b>{chip}<br>{name}</div>")
            html.append("<div class='muted' style='font-size:11px;line-height:1.45;margin-top:6px;border-top:1px solid #1F2A44;padding-top:6px'>"
                        "Hover an event for what it moves<br>Tiles: colour = good / bad for India · ▲▼ = change vs previous reading · "
                        "line = 12 months · click: chart it, again: full page</div>")
            st.markdown("".join(html), unsafe_allow_html=True)

# ---------- flow view ----------
elif ss.view == "Understand the flow":
    st.caption("Change flows from the top down. Pick a box below the chart to open its page.")
    order = ["usdata", "brent", "fed", "incpi", "yields", "dollar", "metals", "usstocks", "fii", "inr", "rbi", "nifty", "vix"]
    fill = {"T": "#0F3B2A", "H": "#46161B", "N": "#1C212C", "": "#1C212C"}
    lines = ['digraph G {', 'rankdir=TB; bgcolor="transparent"; nodesep=0.4; ranksep=0.5;',
             'node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=11, fontcolor="#F3F4F6", penwidth=2];',
             'edge [color="#5B6886", arrowsize=0.7];']
    for tp in order:
        ks = [i["k"] for i in INDICATORS if i["topic"] == tp and vals[i["k"]].notna().any()]
        codes = {row_s[k] for k in ks if row_s[k]}
        code = "H" if codes == {"H"} or ("H" in codes and "T" not in codes) else ("T" if "T" in codes and "H" not in codes else "N")
        stage = IND[ks[0]]["stage"]
        body = "\\n".join(f"{IND[k]['label']}: {fmt(k, row_v[k])}" + (f" ({short_asof(k, m)})" if short_asof(k, m) else "") for k in ks)
        lines.append(f'{tp} [label="{TOPICS[tp]["name"]}\\n{body}\\n{SIG_TEXT[code]}", color="{STAGE_COLOR[stage]}", fillcolor="{fill[code]}"];')
    for tp in order:
        for ch in TOPICS[tp]["children"]:
            lines.append(f"{tp} -> {ch};")
    lines.append("}")
    st.graphviz_chart("\n".join(lines), width="stretch")
    pick = st.selectbox("Open a topic", order, format_func=lambda tp: TOPICS[tp]["name"], index=None, placeholder="Choose a box…")
    if pick:
        ss.open, ss.view = first_of_topic(pick), "Dashboard"
        st.rerun()


# ---------- past events ----------
elif ss.view == "Past events":
    keys = list(EVENTS)
    ek = st.radio("Event", keys, horizontal=True, format_func=lambda x: EVENTS[x]["name"], label_visibility="collapsed")
    e = EVENTS[ek]
    a, b = st.columns([3, 2])
    a.header(e["name"])
    a.markdown(f"**Trigger:** {e['trigger']}")
    b.markdown(f"<p class='cap'>Timeline</p>"
               f"<div class='rowline'><span>Run-up</span><b>{label_month(e['runup'])}</b></div>"
               f"<div class='rowline'><span>Worst for India</span><b>{label_month(e['worst'])}</b></div>"
               f"<div class='rowline'><span>Calmer again</span><b>{label_month(e['calm'])}</b></div>", unsafe_allow_html=True)
    with st.container(border=True):
        st.markdown("<p class='cap'>What happened</p>", unsafe_allow_html=True)
        st.write(e["story"])
    st.markdown("<p class='cap'>How the chain fired</p>", unsafe_allow_html=True)
    cc = st.columns(4)
    for col, (stage, (title, text)) in zip(cc, zip(STAGES, e["chain"])):
        with col.container(border=True):
            st.markdown(f"<div class='stagehead' style='border-color:{STAGE_COLOR[stage]}'><b>{title}</b></div>", unsafe_allow_html=True)
            st.write(text)
    with st.container(border=True):
        st.markdown("<p class='cap'>Key numbers · run-up vs worst point · and today</p>", unsafe_allow_html=True)
        rows = []
        for k in KEY:
            v1, v2 = val_at(k, e["runup"]), val_at(k, e["worst"])
            rows.append({"Indicator": IND[k]["label"], f"Run-up · {label_month(e['runup'])}": fmt(k, v1),
                         f"Worst · {label_month(e['worst'])}": fmt(k, v2), "For India at worst": SIG_TEXT.get(sig_at(k, e["worst"]), ""),
                         f"Today · {label_month(m)}": fmt(k, row_v[k])})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption("— means no data for that month (for example, FII data starts in 2014 and India VIX in 2008).")
    st.markdown("<p class='cap'>Around the event · shaded = run-up to worst</p>", unsafe_allow_html=True)
    lo = (pd.Period(e["runup"], "M") - 12).strftime("%Y-%m")
    hi = (pd.Period(e["calm"], "M") + 6).strftime("%Y-%m")
    grid = st.columns(4)
    for n, k in enumerate(KEY):
        sk = vals.loc[(vals.index >= lo) & (vals.index <= hi), k].dropna()
        with grid[n % 4].container(border=True):
            st.markdown(f"<p class='cap'>{IND[k]['label']}</p>", unsafe_allow_html=True)
            if len(sk) > 2:
                st.plotly_chart(sparkline(sk, e["color"], height=150, k=k, shade=[(e["runup"], e["worst"], e["color"])]),
                                width="stretch", config=CHART_CONFIG, key=f"ev-{ek}-{k}")
            else:
                st.caption("No data for this period")
    l1, l2 = st.columns(2)
    with l1.container(border=True):
        st.markdown("<p class='cap'>Lesson</p>", unsafe_allow_html=True)
        st.write(e["lesson"])
    with l2.container(border=True):
        st.markdown("<p class='cap'>Warning signs to watch today</p>", unsafe_allow_html=True)
        st.write(e["watch"])

# ---------- compare ----------
elif ss.view == "Compare to past events":
    st.subheader(f"Which past event does {label_month(m)} look like?")
    st.caption("Match % = half how many indicators carry the same tailwind/headwind label, half how close the actual numbers are "
               "(each ranked against its own 25-year history). Run-up = the calm before; worst = when India was hit hardest. "
               "Pick another month at the top to compare it instead.")

    score_rows = []
    for ek, e in EVENTS.items():
        r, rs, rn, rl, rv = match_score(m, e["runup"])
        w, ws, wn, wl, wv = match_score(m, e["worst"])
        score_rows.append(dict(key=ek, name=e["name"], short=e.get("short", e["name"]), color=e["color"], r=r, rs=rs, rn=rn, rl=rl, rv=rv,
                               w=w, ws=ws, wn=wn, wl=wl, wv=wv))
    best = max(score_rows, key=lambda x: max(x["r"], x["w"]))
    if ss.get("cmp_month") != m:  # a new month picked at the top: start from its closest match
        ss.cmp_month, ss.cmp_event = m, best["key"]
        ss.cmp_phase = "runup" if best["r"] >= best["w"] else "worst"

    def bar(pct, color):
        return (f"<div style='background:#1F2A44;border-radius:4px;height:8px;margin:2px 0 6px'>"
                f"<div style='width:{pct:.0%};background:{color};height:8px;border-radius:4px'></div></div>")

    def pick_event(key, phase):
        ss.cmp_event, ss.cmp_phase = key, phase

    # five event cards with their two scores
    cards = st.columns(len(score_rows))
    for col, x in zip(cards, score_rows):
        chosen = x["key"] == ss.cmp_event
        with col.container(border=True):
            st.markdown(f"<div style='font-weight:700;font-size:14px;color:{x['color']}'>{'● ' if chosen else ''}{x['name']}</div>"
                        f"<div class='muted' style='font-size:12px;margin-top:6px'>Like the run-up <b style='color:#E5E7EB'>{x['r']:.0%}</b></div>{bar(x['r'], '#60A5FA')}"
                        f"<div class='muted' style='font-size:12px'>Like the worst <b style='color:#E5E7EB'>{x['w']:.0%}</b></div>{bar(x['w'], '#F87171')}",
                        unsafe_allow_html=True)
            st.button("Selected" if chosen else "Compare", key=f"cmp-{x['key']}", width="stretch", disabled=chosen,
                      on_click=pick_event, args=(x["key"], "runup" if x["r"] >= x["w"] else "worst"))

    e = EVENTS[ss.cmp_event]
    x = next(r for r in score_rows if r["key"] == ss.cmp_event)
    phase = st.radio("Compare today with", ["runup", "worst"], horizontal=True, key="cmp_phase",
                     format_func=lambda p: f"Run-up · {label_month(e['runup'])}" if p == "runup" else f"Worst point · {label_month(e['worst'])}")
    em = e["runup"] if phase == "runup" else e["worst"]
    score, same_n, n, lab, lev = (x["r"], x["rs"], x["rn"], x["rl"], x["rv"]) if phase == "runup" else (x["w"], x["ws"], x["wn"], x["wl"], x["wv"])

    MARK = {"T": ("▲", "#34D399"), "H": ("▼", "#F87171"), "N": ("●", "#6B7280"), "": ("", "#6B7280")}

    def cell(k, month):
        sym, col = MARK.get(sig_at(k, month), MARK[""])
        return f"<span style='color:{col};font-size:11px'>{sym}</span>&nbsp;{fmt(k, val_at(k, month))}"

    # scorecard
    with st.container(border=True):
        a, b = st.columns([2, 3])
        a.markdown(f"<p class='cap'>{label_month(m)} vs {e['name']} {'run-up' if phase == 'runup' else 'worst point'}</p>"
                   f"<div style='font-size:46px;font-weight:800;line-height:1;color:{e['color']}'>{score:.0%} <span style='font-size:20px;color:#A3ADBF;font-weight:600'>alike</span></div>",
                   unsafe_allow_html=True)
        b.markdown(f"<div style='font-size:13px;margin-top:6px'>Same label (tailwind / headwind): <b>{same_n} of {n}</b> indicators</div>{bar(lab, '#60A5FA')}"
                   f"<div style='font-size:13px'>Numbers close to {label_month(em)}: <b>{lev:.0%}</b></div>{bar(lev, '#A78BFA')}",
                   unsafe_allow_html=True)

    # what's different: scored indicators whose label differs, biggest gap first
    diff, same = [], []
    for i in INDICATORS:
        k = i["k"]
        if i["rule"]["type"] == "neutral" or not vals[k].notna().any():
            continue
        s_now, s_then = sig_at(k, m), sig_at(k, em)
        if not s_now or not s_then:
            continue
        gap = abs(RANKS.loc[m, k] - RANKS.loc[em, k]) if (m in RANKS.index and em in RANKS.index and k in RANKS.columns) else np.nan
        (same if s_now == s_then else diff).append((i, gap))
    diff.sort(key=lambda t: -(0 if np.isnan(t[1]) else t[1]))

    left, right = st.columns([3, 2])
    with left.container(border=True):
        st.markdown(f"<p class='cap'>What's different now · {len(diff)}</p>", unsafe_allow_html=True)
        rows = ["<table style='width:100%;border-collapse:collapse;font-size:14px'>",
                f"<tr style='text-align:left;color:#A3ADBF;font-size:12px'><th style='padding:4px'>Indicator</th><th>Today</th>"
                f"<th>{label_month(em)}</th><th style='width:28%'>How far apart</th></tr>"]
        for i, gap in diff:
            k = i["k"]
            g = 0 if np.isnan(gap) else gap
            rows.append(f"<tr style='border-top:1px solid #1F2A44'><td style='padding:6px 4px'>{i['label']}</td>"
                        f"<td style='white-space:nowrap'>{cell(k, m)}</td><td style='white-space:nowrap'>{cell(k, em)}</td>"
                        f"<td>{bar(g, '#F59E0B')}</td></tr>")
        rows.append("</table>")
        st.markdown("".join(rows) if diff else "Nothing: every labelled indicator matches.", unsafe_allow_html=True)
        st.caption("How far apart = gap between the two readings, each ranked against its own history (full bar = opposite ends).")
    with right.container(border=True):
        st.markdown(f"<p class='cap'>Same as then · {len(same)}</p>", unsafe_allow_html=True)
        chips = "".join(f"<span style='display:inline-block;margin:3px 4px 3px 0;padding:3px 9px;border-radius:999px;"
                        f"background:#16213A;font-size:13px'><span style='color:{MARK[sig_at(i['k'], m)][1]}'>{MARK[sig_at(i['k'], m)][0]}</span> {i['label']}</span>" for i, _ in same)
        st.markdown(chips or "None", unsafe_allow_html=True)
        st.caption("▲ tailwind · ▼ headwind · ● neutral for India, the same in both months. Indicators that are always neutral (PMI, GDP, gold, silver) are left out here.")

    with st.expander(f"Show all {sum(1 for i in INDICATORS if vals[i['k']].notna().any())} indicators"):
        def half(stages):
            rows = ["<table style='width:100%;border-collapse:collapse;font-size:13px;line-height:1.25'>",
                    "<tr style='text-align:left;color:#A3ADBF;font-size:12px'><th style='padding:3px 4px'>Indicator</th>"
                    f"<th>Today<br><span class='muted' style='font-weight:400'>{label_month(m)}</span></th>"
                    f"<th>Run-up<br><span class='muted' style='font-weight:400'>{label_month(e['runup'])}</span></th>"
                    f"<th>Worst<br><span class='muted' style='font-weight:400'>{label_month(e['worst'])}</span></th></tr>"]
            for stage in stages:
                rows.append(f"<tr><td colspan=4 style='padding:8px 4px 2px;color:{STAGE_COLOR[stage]};font-weight:700;font-size:12px'>{STAGES[stage][1]}</td></tr>")
                for i in [i for i in INDICATORS if i["stage"] == stage and vals[i["k"]].notna().any()]:
                    k = i["k"]
                    rows.append(f"<tr style='border-top:1px solid #1F2A44'><td style='padding:3px 4px;white-space:nowrap'>{i['label']}</td>"
                                f"<td style='white-space:nowrap'>{cell(k, m)}</td><td style='white-space:nowrap'>{cell(k, e['runup'])}</td>"
                                f"<td style='white-space:nowrap'>{cell(k, e['worst'])}</td></tr>")
            rows.append("</table>")
            return "".join(rows)

        stage_list = list(STAGES)
        l2, r2 = st.columns(2)
        l2.markdown(half(stage_list[:2]), unsafe_allow_html=True)
        r2.markdown(half(stage_list[2:]), unsafe_allow_html=True)
        st.caption("▲ tailwind · ▼ headwind · ● neutral for India.")

# ---------- simulator ----------
else:
    st.subheader("Simulator")
    st.caption("Three ways to think about what could come next, each built only from this dashboard's own history and each with its "
               "track record shown. They give ranges and odds, not a prediction, and they are not trading advice. "
               "Big shocks (2008, March 2020) sit outside anything history-based.")

    @st.cache_data(show_spinner=False)
    def sim_daily(stamp):
        return sim.load_daily("data/raw/nifty.csv"), sim.load_daily("data/raw/invix.csv")

    @st.cache_data(show_spinner="Testing the method on past years...")
    def sim_vix_record(stamp, days):
        n, v = sim_daily(stamp)
        return sim.vix_track_record(n, v, days)

    @st.cache_data(show_spinner=False)
    def sim_outcomes(stamp):
        return sim.outcomes(vals)

    @st.cache_data(show_spinner="Testing the method on past years...")
    def sim_analog_record(stamp, h):
        return sim.analog_track_record(RANKS, sim_outcomes(stamp), h)

    @st.cache_data(show_spinner=False)
    def sim_models(stamp):
        return sim.fit_what_if(vals)

    @st.cache_data(show_spinner=False)
    def sim_lead_models(stamp):
        return sim.fit_leaders(vals)

    @st.cache_data(show_spinner=False)
    def sim_india_models(stamp):
        return sim.fit_india(vals)

    @st.cache_data(show_spinner=False)
    def sim_link_models(stamp):
        return sim.fit_leader_links(vals)

    @st.cache_data(show_spinner=False)
    def sim_validate(stamp):
        return sim.validate(vals)

    def fmt_move(x, unit):
        if x is None or (isinstance(x, float) and np.isnan(x)):
            return "—"
        return {"%": f"{x:+.1f}%", "pts": f"{x:+.2f} pts", "₹ cr": f"{'+' if x >= 0 else '−'}₹{abs(x):,.0f} cr"}[unit]

    def card(title, big, lines):
        st.markdown(f"<p class='cap'>{title}</p><div class='big' style='font-size:24px'>{big}</div>"
                    + "".join(f"<div class='muted' style='font-size:13px'>{x}</div>" for x in lines), unsafe_allow_html=True)

    t1, t2, t3 = st.tabs(["Nifty range from India VIX", "What happened next", "What if"])

    # ----- 1. India VIX range
    with t1:
        nifty_d, vix_d = sim_daily(stamp)
        spot, vix_now = float(nifty_d.iloc[-1]), float(vix_d.iloc[-1])
        spot_at, vix_at = f"{nifty_d.index[-1]:%d %b %Y}", f"{vix_d.index[-1]:%d %b}"
        if "nifty" in LIVE and LIVE["nifty"][1].date() >= nifty_d.index[-1].date():
            spot, spot_at = LIVE["nifty"][0], f"{LIVE['nifty'][1]:%d %b %H:%M} IST"
            nifty_d = pd.concat([nifty_d[nifty_d.index.date < LIVE["nifty"][1].date()],
                                 pd.Series([spot], index=[pd.Timestamp(LIVE["nifty"][1].date())])])
        if "inVix" in LIVE and LIVE["inVix"][1].date() >= vix_d.index[-1].date():
            vix_now, vix_at = LIVE["inVix"][0], f"{LIVE['inVix'][1]:%d %b %H:%M}"
        st.markdown("India VIX is the yearly move the options market is pricing in for Nifty. Scaled down to your time window, "
                    "it gives the range Nifty is expected to stay inside: about 68% of the time inside 1 sigma, 95% inside 2 sigma. "
                    "For an option expiry, pick the number of calendar days left to expiry.")
        days = st.select_slider("Calendar days ahead", options=[1, 2, 3, 4, 5, 7, 10, 14, 21, 30, 45, 60, 90], value=7)
        rg = sim.vix_range(spot, vix_now, days)
        c1, c2, c3 = st.columns(3)
        with c1.container(border=True):
            card(f"Nifty · {spot_at}", f"{spot:,.0f}", [f"India VIX {vix_now:.1f} ({vix_at})"])
        with c2.container(border=True):
            card(f"68% range · {days} days", f"{rg['lo1']:,.0f} – {rg['hi1']:,.0f}",
                 [f"±{rg['sigma_pct']:.1f}% · about ±{spot * rg['sigma_pct'] / 100:,.0f} points"])
        with c3.container(border=True):
            card(f"95% range · {days} days", f"{rg['lo2']:,.0f} – {rg['hi2']:,.0f}",
                 [f"±{2 * rg['sigma_pct']:.1f}% · about ±{2 * spot * rg['sigma_pct'] / 100:,.0f} points"])

        hist = nifty_d.loc[nifty_d.index[-1] - pd.Timedelta(days=180):]
        t_end = nifty_d.index[-1] + pd.Timedelta(days=days)
        steps = pd.date_range(nifty_d.index[-1], t_end, periods=30)
        cone = [sim.vix_range(spot, vix_now, max((d - nifty_d.index[-1]).days, 0)) for d in steps]
        fig = go.Figure()
        for lo, hi, col, name in (("lo2", "hi2", "rgba(96,165,250,0.15)", "95% range"), ("lo1", "hi1", "rgba(96,165,250,0.30)", "68% range")):
            fig.add_scatter(x=list(steps) + list(steps[::-1]), y=[c[hi] for c in cone] + [c[lo] for c in cone][::-1],
                            fill="toself", fillcolor=col, line=dict(width=0), name=name, hoverinfo="skip")
        fig.add_scatter(x=hist.index, y=hist.values, mode="lines", line=dict(color="#E5E7EB", width=2), name="Nifty",
                        hovertemplate="%{x|%d %b %Y}<br><b>%{y:,.0f}</b><extra></extra>")
        for key, lbl in (("hi1", "68% high"), ("lo1", "68% low"), ("hi2", "95% high"), ("lo2", "95% low")):
            fig.add_scatter(x=[t_end], y=[rg[key]], mode="markers", marker=dict(color="#60A5FA", size=7), showlegend=False,
                            hovertemplate=f"{lbl} by %{{x|%d %b}}<br><b>%{{y:,.0f}}</b><extra></extra>")
        fig.update_layout(height=340, margin=dict(l=0, r=0, t=10, b=0), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                          dragmode=False, legend=dict(orientation="h", y=1.1), hoverlabel=dict(bgcolor="#111A2E", font=dict(color="#E5E7EB")),
                          xaxis=dict(fixedrange=True, gridcolor="#1F2A44"), yaxis=dict(fixedrange=True, gridcolor="#1F2A44", tickformat=","))
        st.plotly_chart(fig, width="stretch", config=CHART_CONFIG)

        rec = sim_vix_record(stamp, days)
        with st.container(border=True):
            st.markdown("<p class='cap'>Track record</p>", unsafe_allow_html=True)
            st.write(f"On every trading day since {rec['since']:%b %Y} ({rec['n']:,} days), Nifty ended {days} days later "
                     f"inside the 1-sigma range **{rec['in1']:.0%}** of the time (theory: 68%) and inside 2 sigma **{rec['in2']:.0%}** (theory: 95%).")
            st.caption("India VIX has usually priced in bigger moves than actually happened. That gap is what option sellers earn most of the time, "
                       "and it disappears in sudden shocks (March 2020, election results), when moves blow through 2 sigma.")

    # ----- 2. what happened next
    with t2:
        outs = sim_outcomes(stamp)
        st.markdown(f"Finds the 15 past months whose readings looked most like **{label_month(m)}** across every indicator "
                    "(same method as the Compare page's 'numbers' score), then shows what Nifty, the rupee and FII flows actually did afterwards. "
                    "Only months whose full 12-month aftermath is known are used, and no two picks are within 3 months of each other.")
        h = st.radio("Looking ahead", sim.HORIZONS, index=1, horizontal=True, format_func=lambda x: f"{x} months")
        picks, dist = sim.analogs(RANKS, outs, m)
        if len(picks) < 5:
            st.info("Not enough earlier history to find similar months for this date. Pick a month from 2006 onwards.")
        else:
            c1, c2, c3 = st.columns(3)
            for col, key, title, unit, note in ((c1, "nifty", "Nifty", "%", ""), (c2, "inr", "Rupee (USD/INR)", "%", "+ = rupee weaker"),
                                                (c3, "fii", f"FII flows, {h}-month total", "₹ cr", "")):
                sm = sim.summarise(outs, picks, f"{key}_{h}")
                with col.container(border=True):
                    if sm is None:
                        card(title, "—", ["no data"])
                        continue
                    up_word = "rupee weaker" if key == "inr" else "net buying" if key == "fii" else "higher"
                    card(f"{title} · median after {h} months", fmt_move(sm["median"], unit),
                         [f"{up_word} in {sm['up']:.0%} of the {sm['n']} cases",
                          f"middle 80%: {fmt_move(sm['p10'], unit)} to {fmt_move(sm['p90'], unit)}",
                          f"worst {fmt_move(sm['lo'], unit)} · best {fmt_move(sm['hi'], unit)}"] + ([note] if note else []))

            pts = outs.loc[picks, f"nifty_{h}"]
            fig = go.Figure(go.Scatter(
                x=pts.values, y=[1 - 2 * d for d in dist[picks]], mode="markers+text", text=[label_month(p) for p in picks],
                textposition="top center", textfont=dict(size=10, color="#A3ADBF"), marker=dict(size=10, color=["#34D399" if x >= 0 else "#F87171" for x in pts.values]),
                customdata=[label_month(p) for p in picks], hovertemplate="%{customdata}<br>Nifty next " + str(h) + " months: <b>%{x:+.1f}%</b><extra></extra>"))
            fig.add_vline(x=0, line_color="#4B5563")
            fig.update_layout(height=300, margin=dict(l=0, r=0, t=10, b=0), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", dragmode=False,
                              xaxis=dict(title=f"Nifty change over the next {h} months", ticksuffix="%", fixedrange=True, gridcolor="#1F2A44"),
                              yaxis=dict(title="How similar", tickformat=".0%", fixedrange=True, gridcolor="#1F2A44"),
                              hoverlabel=dict(bgcolor="#111A2E", font=dict(color="#E5E7EB")))
            st.plotly_chart(fig, width="stretch", config=CHART_CONFIG)

            actual = outs.loc[m, f"nifty_{h}"]
            if not np.isnan(actual):
                st.info(f"What actually happened after {label_month(m)}: Nifty {actual:+.1f}% over the next {h} months.")

            table = pd.DataFrame({
                "Month": [label_month(p) for p in picks],
                "Similarity": [f"{max(0, 1 - 2 * d):.0%}" for d in dist[picks]],
                f"Nifty next {h}m": [fmt_move(outs.loc[p, f"nifty_{h}"], "%") for p in picks],
                f"Rupee next {h}m": [fmt_move(outs.loc[p, f"inr_{h}"], "%") for p in picks],
                f"FII next {h}m": [fmt_move(outs.loc[p, f"fii_{h}"], "₹ cr") for p in picks]})
            with st.expander("The 15 similar months"):
                st.dataframe(table, hide_index=True, width="stretch")

            rec = sim_analog_record(stamp, h)
            if rec:
                with st.container(border=True):
                    st.markdown("<p class='cap'>Track record</p>", unsafe_allow_html=True)
                    st.write(f"Tested on {rec['n']} months since {label_month(rec['since'])}, each time using only the past as it was known then: "
                             f"the real {h}-month Nifty move landed inside the similar months' middle-80% range **{rec['inside']:.0%}** of the time (ideal: 80%). "
                             f"Calling up or down from the median was right **{rec['direction']:.0%}** of the time, against **{rec['always_up']:.0%}** for simply "
                             f"always guessing 'up'.")
                    st.caption("So use this for the size of the range (what a bad and a good outcome looked like in similar setups), not for direction.")

    # ----- 3. what if
    with t3:
        models, moves_hist = sim_models(stamp)
        lead_models, lead_hist = sim_lead_models(stamp)
        india_models = sim_india_models(stamp)
        link_models = sim_link_models(stamp)
        check, test_from = sim_validate(stamp)
        any_m = next(iter(models.values()))
        st.markdown("Set where things will be in **3 months**, in real units (Brent in $, rates in %, the rupee in ₹), in three steps like the flow chart: "
                    "**US leaders** → **US markets** → **India** → results. You set Brent, US inflation and US GDP (and the RBI repo); every other slider follows the step before by its "
                    "historical slope (raise US inflation and the Fed, hiring, US 10Y, dollar, S&P 500, rupee and CPI shift with it). Each has a **Follows** switch: "
                    "turn it off and that slider stays where you put it when things above it move. Whether on or off, if you move it yourself, "
                    "everything below it and the results still change. Links marked ⚠ did not hold up on years they were not learned from. "
                    f"Learned from {any_m['n']} overlapping 3-month windows since {label_month(any_m['since'])}; "
                    "open **How are these numbers justified?** below for the method and the test.")
        st.caption("PMI is not a slider: the dashboard has PMI only from 2025, too short to learn from.")

        last_lead = lead_hist.dropna(how="all").iloc[-1]
        last_x = moves_hist.dropna(how="all").iloc[-1]

        # Sliders show real levels (Brent in $, rates in %, ...). The model works in 3-month moves, so each
        # slider's level is turned into a move from today's level: % change for prices, point change for rates.
        now = vals.iloc[-1]
        jobs_now = vals["usJobs"].rolling(3).mean().dropna()
        LEVEL = {  # key: (today's level, move type, slider step, slider format, how to show it)
            "brent": (now["brent"], "pct", 0.1, "$%.1f", lambda x: f"${x:,.1f}"),
            "cpi":   (now["usCpi"], "diff", 0.01, "%.2f%%", lambda x: f"{x:.2f}%"),
            "gdp":   (now["gdp"], "diff", 0.05, "%.1f%%", lambda x: f"{x:.1f}%"),
            "jobs":  (jobs_now.iloc[-1] if len(jobs_now) else 0.0, "diff", 5.0, "%.0fk", lambda x: f"{x:,.0f}k/month"),
            "fed":   (now["fed"], "diff", 0.01, "%.2f%%", lambda x: f"{x:.2f}%"),
            "fedBs": (now["fedBs"], "pct", 0.01, "$%.2fT", lambda x: f"${x:.2f}T"),
            "us10":  (now["us10"], "diff", 0.01, "%.2f%%", lambda x: f"{x:.2f}%"),
            "dxy":   (now["dxy"], "pct", 0.01, "%.2f", lambda x: f"{x:.1f}"),
            "sp":    (now["sp"], "pct", 1.0, "%.0f", lambda x: f"{x:,.0f}"),
            "rbi":   (now["rbi"], "diff", 0.05, "%.2f%%", lambda x: f"{x:.2f}%"),
            "inr":   (now["inr"], "pct", 0.01, "₹%.2f", lambda x: f"₹{x:.2f}"),
            "inCpi": (now["inCpi"], "diff", 0.01, "%.2f%%", lambda x: f"{x:.2f}%"),
        }
        LEVEL_NAME = {"cpi": "US CPI inflation (% a year)", "gdp": "US GDP growth (% a year)", "jobs": "US hiring (avg new jobs a month)",
                      "fed": "Fed funds rate (%)", "fedBs": "Fed balance sheet ($ trillion)", "brent": "Brent oil ($ a barrel)",
                      "us10": "US 10Y yield (%)", "dxy": "Dollar index (DXY)", "sp": "S&P 500", "rbi": "RBI repo rate (%)",
                      "inr": "USD/INR (₹ per $)", "inCpi": "India CPI inflation (% a year)"}
        MOVE_KEY = {**{k: f"wl_{k}" for k in sim.LEADERS}, **{k: f"wm_{k}" for k in sim.MARKETS}, **{k: f"wi_{k}" for k in sim.INDIA}}
        MOVE_RANGE = {**{k: v[2:4] for k, v in sim.LEADERS.items()}, **{k: v[3:5] for k, v in sim.MARKETS.items()},
                      **{k: v[3:5] for k, v in sim.INDIA.items()}}

        def to_level(k, move):
            base, kind, *_ = LEVEL[k]
            return base * (1 + move / 100) if kind == "pct" else base + move

        def to_move(k, level):
            base, kind, *_ = LEVEL[k]
            return (level / base - 1) * 100 if kind == "pct" else level - base

        def clip_move(k, move):
            lo, hi = MOVE_RANGE[k]
            return float(np.clip(move, lo, hi))

        def level_changed(k):  # the user dragged a slider: store its move
            ss[MOVE_KEY[k]] = clip_move(k, to_move(k, ss[f"lv_{k}"]))

        def level_slider(k, help_txt=None):
            """A slider in real units that reads and writes the move kept in session state."""
            base, _, step, fmt, _show = LEVEL[k]
            lo, hi = (to_level(k, x) for x in MOVE_RANGE[k])
            lo, hi = np.floor(lo / step) * step, np.ceil(hi / step) * step
            ss.setdefault(MOVE_KEY[k], 0.0)
            ss[f"lv_{k}"] = float(np.clip(round(to_level(k, ss[MOVE_KEY[k]]) / step) * step, lo, hi))
            st.slider(LEVEL_NAME[k], float(lo), float(hi), step=float(step), format=fmt, key=f"lv_{k}",
                      on_change=level_changed, args=(k,), help=help_txt)
            return ss[MOVE_KEY[k]]

        def change_txt(k, move):
            unit = "%" if LEVEL[k][1] == "pct" else "pts"
            ch = f"{move:+,.0f}k" if k == "jobs" else fmt_move(move, unit)
            return f"Today {LEVEL[k][4](LEVEL[k][0])} · change {ch}"

        def implied_txt(k, move):
            return f"{LEVEL[k][4](to_level(k, move))}"

        def implied_m_follow(leaders):
            return sim.implied_markets(lead_models, leaders)

        FOLLOWERS = list(sim.LINKED_LEADERS) + list(sim.MARKETS) + list(sim.FOLLOW)
        WEAK = {"jobs", "fed", "fedBs", "dxy", "sp", "inCpi"}  # links that failed the test on unseen years (see the justification section)
        for k in FOLLOWERS:
            ss.setdefault(f"fo_{k}", True)

        b1, b2, b3, b4 = st.columns(4)
        if b3.button("All links on"):
            for k in FOLLOWERS:
                ss[f"fo_{k}"] = True
            st.rerun()
        if b4.button("All links off"):
            for k in FOLLOWERS:
                ss[f"fo_{k}"] = False
            st.rerun()
        if b1.button("Repeat the last 3 months' moves"):
            for k in sim.LEADERS:
                v = last_lead.get(k, np.nan)
                ss[f"wl_{k}"] = 0.0 if np.isnan(v) else clip_move(k, v)
            for k in sim.MARKETS:
                v = last_x.get(k, np.nan)
                ss[f"wm_{k}"] = 0.0 if np.isnan(v) else clip_move(k, v)
            for k in sim.INDIA:
                v = last_x.get(k, np.nan)
                ss[f"wi_{k}"] = 0.0 if np.isnan(v) else clip_move(k, v)
            ss.wi_prev_l = sim.implied_leaders(link_models, {k: ss[f"wl_{k}"] for k in sim.FIXED_LEADERS})
            ss.wi_prev_m = implied_m_follow({k: ss[f"wl_{k}"] for k in sim.LEADERS})
            ss.wi_prev_i = sim.implied_india(india_models, {k: ss[f"wm_{k}"] for k in sim.MARKETS}, ss["wl_brent"], ss["wi_rbi"])
            st.rerun()
        if b2.button("Reset to today's levels"):
            for k in MOVE_KEY:
                ss[MOVE_KEY[k]] = 0.0
            ss.wi_prev_l = {k: 0.0 for k in sim.LINKED_LEADERS}
            ss.wi_prev_m = {k: 0.0 for k in sim.MARKETS}
            ss.wi_prev_i = {k: 0.0 for k in sim.FOLLOW}
            st.rerun()

        def follow(keys, implied, prev_name):
            """Move the followers by the change in what the step above implies (if their switch is on).
            prev is always updated, so turning a switch back on only passes on later changes (no sudden jump)."""
            prev = ss.get(prev_name, {k: 0.0 for k in keys})
            for k in keys:
                ss.setdefault(MOVE_KEY[k], 0.0)
                if ss[f"fo_{k}"] and abs(implied[k] - prev.get(k, 0.0)) > 1e-9:
                    ss[MOVE_KEY[k]] = clip_move(k, ss[MOVE_KEY[k]] + implied[k] - prev.get(k, 0.0))
            ss[prev_name] = implied

        # Step 1: US leaders. Brent, inflation and GDP are set by you; hiring, the Fed rate and the
        # balance sheet follow them (unless their Follows switch is off).
        st.markdown("<p class='cap'>Step 1 · US leaders · you set these (where they will be in 3 months)</p>", unsafe_allow_html=True)
        leaders = {}
        cols = st.columns(3)
        for col, k in zip(cols, sim.FIXED_LEADERS):
            with col:
                leaders[k] = level_slider(k, sim.LEADERS[k][5])
                st.caption(change_txt(k, leaders[k]))
        imp_l = sim.implied_leaders(link_models, leaders)
        follow(sim.LINKED_LEADERS, imp_l, "wi_prev_l")
        st.markdown("<p class='cap'>Step 1 · US leaders · follow the three above</p>", unsafe_allow_html=True)
        cols = st.columns(3)
        for col, k in zip(cols, sim.LINKED_LEADERS):
            rule = link_models[k].get("rule")
            with col:
                leaders[k] = level_slider(k, sim.LEADERS[k][5])
                st.toggle("Follows Brent, inflation, GDP ⚠", key=f"fo_{k}",
                          help="On: moves by the slope when Brent, US inflation or US GDP move. Off: stays where you set it. "
                               + ("Uses the inertial Taylor rule (a textbook rule), not a learned slope. " if rule else "")
                               + "⚠ This link did not hold up on years it was not learned from.")
                st.caption(f"{change_txt(k, leaders[k])} · {'Taylor rule points to' if rule else 'Brent, inflation and GDP point to'} {implied_txt(k, imp_l[k])}")

        # Step 2: US markets follow the leaders by slope, unless their Follows switch is off.
        imp_m = implied_m_follow(leaders)
        follow(list(sim.MARKETS), imp_m, "wi_prev_m")
        st.markdown("<p class='cap'>Step 2 · US markets in 3 months</p>", unsafe_allow_html=True)
        markets = {}
        cols = st.columns(3)
        for col, k in zip(cols, sim.MARKETS):
            with col:
                markets[k] = level_slider(k)
                st.toggle("Follows the leaders" + (" ⚠" if k in WEAK else ""), key=f"fo_{k}",
                          help="On: moves by the historical slope when the leaders move. Off: stays where you set it. "
                               + ("⚠ This link did not hold up on years it was not learned from." if k in WEAK else ""))
                st.caption(f"{change_txt(k, markets[k])} · leaders point to {implied_txt(k, imp_m[k])}")

        # Step 3: India. The repo is the user's call; the rupee and India CPI follow the markets, oil and the repo.
        st.markdown("<p class='cap'>Step 3 · India in 3 months</p>", unsafe_allow_html=True)
        india = {}
        cols = st.columns(3)
        with cols[0]:
            india["rbi"] = level_slider("rbi", sim.INDIA["rbi"][6])
            st.caption(f"{change_txt('rbi', india['rbi'])} · your call: history barely predicts RBI moves")
        imp_i = sim.implied_india(india_models, markets, leaders["brent"], india["rbi"])
        follow(list(sim.FOLLOW), imp_i, "wi_prev_i")
        for col, k in zip(cols[1:], sim.FOLLOW):
            with col:
                india[k] = level_slider(k, sim.INDIA[k][6])
                st.toggle("Follows markets, oil and repo" + (" ⚠" if k in WEAK else ""), key=f"fo_{k}",
                          help="On: moves by the historical slope when the sliders above move. Off: stays where you set it. "
                               + ("⚠ This link did not hold up on years it was not learned from." if k in WEAK else ""))
                repo_part = india_models[k]["beta"]["rbi"] * india["rbi"]
                unit = "%" if LEVEL[k][1] == "pct" else "pts"
                st.caption(f"{change_txt(k, india[k])} · markets, oil and repo point to {implied_txt(k, imp_i[k])}"
                           + (f" (repo's part {fmt_move(repo_part, unit)})" if india["rbi"] else ""))

        res = sim.what_if(models, {**markets, "brent": leaders["brent"], **india})
        names = {**{k: v[0].split(" (")[0] for k, v in sim.DRIVERS.items()}, **{k: v[0] for k, v in sim.INDIA.items()}}
        tested = check[check["step"] == "3"].set_index("result")
        RESULT_LEVEL = {"nifty": (now["nifty"], "pct", lambda x: f"{x:,.0f}"), "in10y": (now["in10y"], "diff", lambda x: f"{x:.2f}%")}

        def result_level(t, move):
            base, kind, show = RESULT_LEVEL[t]
            return show(base * (1 + move / 100) if kind == "pct" else base + move)

        html = ["<table style='width:100%;border-collapse:collapse;font-size:14px'>",
                "<tr style='text-align:left;color:#A3ADBF'><th style='padding:6px'>Result</th><th>Today</th><th>Expected in 3 months</th><th>Likely range (68%)</th>"
                f"<th>Biggest pushes</th><th>Tested on {test_from[:4]}–{months[-1][:4]}</th></tr>"]
        for t, (lbl, _, unit, note) in sim.TARGETS.items():
            r = res[t]
            parts = sorted(r["parts"].items(), key=lambda kv: -abs(kv[1]))
            pushes = ", ".join(f"{names[k]} {fmt_move(v, unit)}" for k, v in parts[:3]
                               if abs(v) >= {"%": 0.05, "pts": 0.005, "₹ cr": 50}[unit]) or "—"
            tv = tested.loc[lbl] if lbl in tested.index else None
            test_txt = "—" if tv is None else (f"direction right {tv['direction']:.0%} · range held {tv['inside']:.0%}"
                                                 + (" · sizes unreliable" if tv["skill"] < 0.1 else ""))
            if t in RESULT_LEVEL:
                today = RESULT_LEVEL[t][2](RESULT_LEVEL[t][0])
                expected = f"<b>{result_level(t, r['mid'])}</b> <span class='muted'>({fmt_move(r['mid'], unit)})</span>"
                rng = f"{result_level(t, r['lo'])} to {result_level(t, r['hi'])}"
            else:
                today = "—"
                expected = f"<b>{fmt_move(r['mid'], unit)}</b>"
                rng = f"{fmt_move(r['lo'], unit)} to {fmt_move(r['hi'], unit)}"
            html.append(f"<tr style='border-top:1px solid #1F2A44'><td style='padding:6px'>{lbl}<div class='muted' style='font-size:12px'>{note}</div></td>"
                        f"<td>{today}</td><td>{expected}</td><td>{rng}</td>"
                        f"<td class='muted'>{pushes}</td><td class='muted' style='font-size:13px'>{test_txt}</td></tr>")
        html.append("</table>")
        with st.container(border=True):
            st.markdown("".join(html), unsafe_allow_html=True)

        with st.expander("How are these numbers justified?"):
            st.markdown(
                "**Where the numbers come from.** Every link is measured from this dashboard's own data: for each month since 2005, "
                "how much each item moved over 3 months, set side by side with how much the inputs moved over the same 3 months. "
                "A regression then finds the typical move per unit of each input, *holding the other inputs fixed*. "
                "The regression is **ridge regression**: plain least squares gave effects that flipped sign between 2005–16 and 2017–26 "
                "(the inputs overlap: a weak rupee usually comes with a strong dollar), so effects are shrunk toward zero until they are stable. "
                "Step 1 leaves out the 2008–09 and 2020–21 crashes, where job swings of millions would swamp everything else.\n\n"
                "**The likely range** is the typical size of the miss on past data: about 2 times in 3 the real move landed inside it.\n\n"
                f"**The fair test.** Fitting and judging on the same years flatters any model. So every link was re-learned from data up to "
                f"{label_month(sim.TRAIN_END)} only, then used to predict each 3-month window from {label_month(test_from)} on, from what the inputs "
                "actually did, and compared with what really happened:")
            show = check.copy()
            show["Step"] = show["step"].map({"1a": "1a · Brent, CPI, GDP → other leaders", "1": "1 · leaders → markets", "2": "2 · → rupee, CPI", "3": "3 · → results"})
            show["Follows real moves (corr)"] = show["corr"].map(lambda x: f"{x:+.2f}")
            show["Better than guessing the average"] = show["skill"].map(lambda x: f"{x:.0%}" if x > 0 else "no")
            show["Direction right"] = show["direction"].map(lambda x: f"{x:.0%}")
            show["Inside 68% range"] = show["inside"].map(lambda x: f"{x:.0%}")
            show["Verdict"] = [("useful: size and direction" if r.skill >= 0.1 and r.corr >= 0.4 else
                                "direction only" if r.corr >= 0.25 and r.direction >= 0.55 else
                                "which way each input pushes only; overall level off" if r.corr >= 0.25 else "no reliable link")
                               for r in show.itertuples()]
            st.dataframe(show[["Step", "result", "Follows real moves (corr)", "Better than guessing the average", "Direction right",
                               "Inside 68% range", "Verdict"]].rename(columns={"result": "Predicts"}), hide_index=True, width="stretch")
            st.markdown(
                "**What that means for the sliders.**\n"
                "- **Hiring pace, Fed rate, Fed balance sheet** (step 1a) barely follow Brent, inflation and GDP within 3 months: the Fed reacts "
                "with long, uneven delays. The Fed slider uses the *inertial Taylor rule* (textbook: 1.5× the inflation change plus 0.5× the growth "
                "change, of which the Fed takes about a quarter per quarter), because the learned slope said 'inflation up → Fed cuts', which is backwards. "
                "All three are marked ⚠; switch them off and set them yourself if you have a view.\n"
                "- **Nifty** is the strongest: it beat the plain average on unseen years and its ranges held. Use its size and direction.\n"
                "- **India 10Y** is modestly useful; it uses only its real drivers (US 10Y, repo, CPI), because with every input it did worse than the average.\n"
                "- **FII flows** only show which way each input pushes (a stronger dollar means more selling, and so on). The overall level is off: "
                "flows are far bigger now than before 2017, so the predictions sat too low and even got up/down wrong most of the time.\n"
                "- **Rupee** follows the US markets and the repo in the right direction, but its average drift changed, so the size is rough.\n"
                "- **India CPI** barely follows the US side; the repo's pull on it is small.\n"
                "- **Leaders → US 10Y** carries a small real signal. **Leaders → dollar and S&P 500** did not hold up at all, and neither did "
                "**US side → India CPI**: those sliders are marked ⚠. They still follow by slope if their switch is on, but you may want to "
                "switch them off and set them yourself.\n\n"
                "These are average relationships, not cause and effect, and they can shift again (for example, DIIs now absorb far more FII selling than before 2020).")

        with st.expander("Rules of thumb behind this"):
            st.markdown("**Step 1a · other leaders vs Brent, US inflation and US GDP** (each moving alone)")
            rows = []
            for k in sim.FIXED_LEADERS:
                lbl, unit, *_r = sim.LEADERS[k]
                one, one_lbl = (10, "+10%") if k == "brent" else (1, "+1 pt")
                row = {"Input": f"{lbl} {one_lbl}"}
                for t in sim.LINKED_LEADERS:
                    tl, tu, *_t = sim.LEADERS[t]
                    v_ = link_models[t]["beta"][k] * one
                    row[tl + (" (Taylor rule)" if link_models[t].get("rule") else "")] = f"{v_:+,.0f}k/month" if t == "jobs" else fmt_move(v_, tu)
                rows.append(row)
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            st.markdown("**Step 1 · US markets vs the leaders** (normal times, each leader moving alone)")
            rows = []
            for k, (lbl, unit, *_r) in sim.LEADERS.items():
                one, one_lbl = {"jobs": (100, "+100k/month"), "brent": (10, "+10%"), "fedBs": (10, "+10%")}.get(k, (1, "+1 pt"))
                row = {"Leader": f"{lbl} {one_lbl}"}
                for mk, (ml, _, mu, *_m) in sim.MARKETS.items():
                    row[ml.split(" (")[0]] = fmt_move(lead_models[mk]["beta"][k] * one, mu) + ("" if mk in sim.FOLLOW_MARKETS else " ⚠")
                rows.append(row)
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

            def per_unit(k, du):
                return (1.0, "+1 pt") if du == "pts" else (5.0, "+5%") if k == "inr" else (10.0, "+10%")

            spec_all = {**sim.DRIVERS, **{k: v for k, v in sim.INDIA.items()}}
            st.markdown("**Step 2 · rupee and India CPI vs US markets, oil and the repo** (each moving alone)")
            rows = []
            for t in sim.FOLLOW:
                lbl, _, unit, *_r = sim.INDIA[t]
                row = {"India": lbl}
                for k in sim.STEP2_INPUTS:
                    one, ol = per_unit(k, spec_all[k][2])
                    row[f"{names[k]} {ol}"] = fmt_move(india_models[t]["beta"][k] * one, unit)
                rows.append(row)
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

            st.markdown("**Step 3 · results vs everything above** (each moving alone, the others held fixed)")
            rows = []
            for t, (lbl, _, unit, _) in sim.TARGETS.items():
                mdl = models[t]
                row = {"Result": lbl, "With nothing moving": fmt_move(mdl["const"], unit)}
                for k in list(sim.DRIVERS) + list(sim.INDIA):
                    one, ol = per_unit(k, spec_all[k][2])
                    row[f"{names[k]} {ol}"] = fmt_move(mdl["beta"][k] * one, unit) if k in mdl["beta"] else "not used"
                rows.append(row)
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            st.caption("'With nothing moving' is the typical drift of a 3-month window (Nifty has tended to rise). "
                       "In step 3 the US 10Y can show a plus for Nifty: once the rupee and the dollar are held fixed, a rising US 10Y has often meant a growing world economy. "
                       "The repo's own pull on Nifty is close to zero; most of a hike's effect comes through the rupee and CPI.")
        st.caption("These are relationships that held on average, not cause and effect. The 68% range covers step 3 only, since you set the India sliders directly.")

st.caption(f"Sources: FRED, Yahoo Finance, RBI, MoSPI, NSE and MSEI (FII/DII). Missing indicators: {', '.join(meta.get('missing_indicators', [])) or 'none'}. "
           "Tailwind/headwind labels come from simple rules in config.py, not from a forecast.")
