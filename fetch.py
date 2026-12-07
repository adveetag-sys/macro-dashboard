"""Download every automatic series into data/raw/<name>.csv (columns: date,value).

Run:  python fetch.py
FRED: if the environment variable FRED_API_KEY is set (free key from
fred.stlouisfed.org), the official API is used; it is the reliable route from
cloud servers such as GitHub Actions. Without a key it falls back to FRED's
public CSV download link, which works fine from a home connection.
A series that fails keeps its previous file, so one broken source never
wipes the dashboard. Failures are listed in data/fetch_log.json.
"""
import io
import json
import os
import signal
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

from config import RAW, START

RAW_DIR = Path("data/raw")
RAW_DIR.mkdir(parents=True, exist_ok=True)
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={id}&cosd={start}"
FRED_API = "https://api.stlouisfed.org/fred/series/observations"
FRED_KEY = os.environ.get("FRED_API_KEY", "").strip()
TIMEOUT = (10, 30)  # seconds to connect, seconds to wait for data


def fetch_fred(series_id: str) -> pd.Series:
    if FRED_KEY:
        resp = requests.get(FRED_API, timeout=TIMEOUT, params={
            "series_id": series_id, "api_key": FRED_KEY, "file_type": "json", "observation_start": START})
        resp.raise_for_status()
        obs = resp.json()["observations"]
        df = pd.DataFrame(obs)[["date", "value"]]
        df["date"] = pd.to_datetime(df["date"])
        df["value"] = pd.to_numeric(df["value"], errors="coerce")
        return df.dropna().set_index("date")["value"]
    resp = requests.get(FRED_URL.format(id=series_id, start=START), timeout=TIMEOUT,
                        headers={"User-Agent": "Mozilla/5.0 (macro-dashboard)"})
    resp.raise_for_status()
    df = pd.read_csv(io.StringIO(resp.text))
    df.columns = ["date", "value"]
    df["date"] = pd.to_datetime(df["date"])
    df["value"] = pd.to_numeric(df["value"], errors="coerce")  # FRED uses "." for missing
    return df.dropna().set_index("date")["value"]


def fetch_yahoo(ticker: str) -> pd.Series:
    import yfinance as yf
    df = yf.download(ticker, start=START, interval="1d", progress=False, auto_adjust=False,
                     threads=False, timeout=20)
    if df.empty:
        raise ValueError("no rows returned")
    close = df["Close"]
    if isinstance(close, pd.DataFrame):  # newer yfinance returns one column per ticker
        close = close.iloc[:, 0]
    close.index = pd.to_datetime(close.index).tz_localize(None)
    return close.dropna().rename("value")


FLOWS_DAILY = Path("data/auto/fii_dii_daily.csv")


def _num(x) -> float:
    return float(str(x).replace(",", "").strip())


def fii_dii_from_nse() -> dict:
    """NSE's own feed for the latest day's FII/FPI and DII net buying (₹ crore). Needs NSE's cookies first."""
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
                      "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
                      "Referer": "https://www.nseindia.com/reports/fii-dii"})
    s.get("https://www.nseindia.com/reports/fii-dii", timeout=TIMEOUT)
    resp = s.get("https://www.nseindia.com/api/fiidiiTradeReact", timeout=TIMEOUT)
    resp.raise_for_status()
    out = {}
    for row in resp.json():
        cat = str(row.get("category", "")).upper()
        key = "fii_cr" if "FII" in cat or "FPI" in cat else "dii_cr" if "DII" in cat else None
        if key:
            out[key] = _num(row["netValue"])
            out["date"] = pd.to_datetime(row["date"], format="%d-%b-%Y")
    return out


def fii_dii_from_msei() -> dict:
    """Backup: MSEI publishes the same combined NSE + BSE + MSEI numbers on a plain web page."""
    import re
    resp = requests.get("https://www.msei.in/downloads/equity-reports/fii-dii-activities", timeout=TIMEOUT,
                        headers={"User-Agent": "Mozilla/5.0 (macro-dashboard)"})
    resp.raise_for_status()
    text = " ".join(re.sub(r"<[^>]+>", " ", resp.text).split())
    out = {}
    for cat, key in (("FII/FPI", "fii_cr"), ("DII", "dii_cr")):
        m = re.search(re.escape(cat) + r"\s+(\d{2}-[A-Za-z]{3}-\d{4})\s+([-\d,.]+)\s+([-\d,.]+)\s+([-\d,.]+)", text)
        if m:
            out[key] = _num(m.group(4))
            out["date"] = pd.to_datetime(m.group(1), format="%d-%b-%Y")
    return out


def fetch_fii_dii(log: dict) -> None:
    """Add the latest trading day's FII/DII net flows to data/auto/fii_dii_daily.csv.
    Only the latest day is published, so this keeps a running daily record; build.py adds it up by month."""
    row, errors = {}, []
    for name, fn in (("NSE", fii_dii_from_nse), ("MSEI", fii_dii_from_msei)):
        try:
            row = with_time_limit(fn)
            if {"date", "fii_cr", "dii_cr"} <= set(row):
                break
            errors.append(f"{name}: incomplete {row}")
        except Exception as exc:
            errors.append(f"{name}: {exc}")
        row = {}
    if not row:
        log["failed"]["fii_dii"] = "; ".join(errors)
        print(f"FAILED  fii_dii  {'; '.join(errors)}", flush=True)
        return
    FLOWS_DAILY.parent.mkdir(parents=True, exist_ok=True)
    old = pd.read_csv(FLOWS_DAILY, parse_dates=["date"]) if FLOWS_DAILY.exists() else pd.DataFrame(columns=["date", "fii_cr", "dii_cr"])
    new = pd.concat([old, pd.DataFrame([row])]).drop_duplicates("date", keep="last").sort_values("date")
    new.to_csv(FLOWS_DAILY, index=False, date_format="%Y-%m-%d")
    log["ok"].append("fii_dii")
    print(f"ok      fii_dii  {row['date'].date()}  FII {row['fii_cr']:+,.2f} cr  DII {row['dii_cr']:+,.2f} cr", flush=True)


UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}


def _merge_raw(name: str, new: pd.Series) -> pd.Series:
    """Add new dated values to data/raw/<name>.csv, keeping the history already collected."""
    path = RAW_DIR / f"{name}.csv"
    old = pd.read_csv(path, parse_dates=["date"], index_col="date")["value"] if path.exists() else pd.Series(dtype=float)
    s = pd.concat([old, new.astype(float)])
    s = s[~s.index.duplicated(keep="last")].sort_index().dropna()
    s.rename("value").to_frame().to_csv(path, index_label="date")
    return s


# ---- India 10Y yield, daily (CNBC's public quote feed; FRED/OECD only has a monthly average, a month late) ----
CNBC_QUOTE = "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
CNBC_BARS = "https://ts-api.cnbc.com/harmony/app/bars/{sym}/1D/{start}000000/{end}000000/adjusted/EST5EDT.json"


def cnbc_quote(symbol: str):
    """Latest value and time from CNBC, e.g. ('IN10Y-IN') -> (7.385, Timestamp in IST)."""
    resp = requests.get(CNBC_QUOTE, timeout=(5, 15), headers=UA, params={
        "symbols": symbol, "requestMethod": "itv", "noform": "1", "partnerId": "2", "fund": "1",
        "exthrs": "1", "output": "json", "events": "1"})
    resp.raise_for_status()
    q = resp.json()["FormattedQuoteResult"]["FormattedQuote"][0]
    v = float(str(q["last"]).replace("%", "").replace(",", "").strip())
    ts = pd.Timestamp(q.get("last_time") or q.get("last_timedate") or pd.Timestamp.now(tz="UTC"))
    ts = (ts.tz_localize("UTC") if ts.tzinfo is None else ts).tz_convert("Asia/Kolkata")
    return v, ts


def cnbc_history(symbol: str, years: int = 6) -> pd.Series:
    end = pd.Timestamp.today()
    url = CNBC_BARS.format(sym=symbol, start=(end - pd.DateOffset(years=years)).strftime("%Y%m%d"), end=end.strftime("%Y%m%d"))
    resp = requests.get(url, timeout=(5, 20), headers=UA)
    resp.raise_for_status()
    bars = resp.json()["barData"]["priceBars"]
    s = pd.Series({pd.to_datetime(str(b["tradeTime"])[:8], format="%Y%m%d"): float(b["close"]) for b in bars})
    return s.sort_index()


def fetch_in10_daily(log: dict) -> None:
    got, errors = pd.Series(dtype=float), []
    try:
        got = with_time_limit(cnbc_history, "IN10Y-IN")
    except Exception as exc:
        errors.append(f"history: {exc}")
    try:
        v, ts = with_time_limit(cnbc_quote, "IN10Y-IN")
        got.loc[pd.Timestamp(ts.date())] = v
    except Exception as exc:
        errors.append(f"quote: {exc}")
    got = got[(got > 2) & (got < 20)]  # a yield, not a price or an error code
    if got.empty:
        log["failed"]["in10_d"] = "; ".join(errors)
        print(f"FAILED  in10_d   {'; '.join(errors)}", flush=True)
        return
    s = _merge_raw("in10_d", got)
    log["ok"].append("in10_d")
    print(f"ok      in10_d   CNBC IN10Y-IN      {len(s):6d} rows, last {s.index.max().date()} = {s.iloc[-1]:.3f}%"
          + (f"  ({'; '.join(errors)})" if errors else ""), flush=True)


# ---- RBI pages: forex reserves (weekly) and money market operations (daily liquidity) ----
# RBI numbers every page in sequence and has no simple "latest" link, so these walk forward from the last page
# found, keep what they recognise, and stop after a run of numbers with nothing there yet. Progress is saved in
# data/auto/rbi_state.json, so a run that runs out of time carries on the next time.
RBI_STATE = Path("data/auto/rbi_state.json")
RBI_WALKS = {
    #        page address                                                         first page to try
    "wss": ("https://www.rbi.org.in/Scripts/WSSView.aspx?Id={id}", 28740),               # WSS release of 2 Oct 2026
    "mmo": ("https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid={id}", 63800),  # press releases, mid-Oct 2026
}


def _page_text(session, url: str) -> str:
    import html
    import re
    resp = session.get(url, timeout=(10, 20))
    if resp.status_code != 200:
        return ""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", resp.text)).replace("\xa0", " ").split())


def _date(mon: str, day: str, year: str):
    return pd.to_datetime(f"{mon[:3]} {day} {year}", format="%b %d %Y")


def parse_fx(text: str):
    """{as-on date: reserves excluding gold, $ million} from an RBI 'Foreign Exchange Reserves' table."""
    import re
    if "Foreign Exchange Reserves" not in text or "Total Reserves" not in text:
        return {}
    d = re.search(r"As on\s+([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})", text)
    tot = re.search(r"Total Reserves\s+([\d,]+)\s+([\d,]+)", text)
    gold = re.search(r"1\.2\s+Gold\s+([\d,]+)\s+([\d,]+)", text)
    if not (d and tot and gold):
        return {}
    return {_date(*d.groups()): _num(tot.group(2)) - _num(gold.group(2))}  # excluding gold, like FRED's history


def parse_mmo(text: str):
    """From a 'Money Market Operations as on <date>' release: that day's net liquidity (line F) and the
    latest net durable liquidity (line I), both as surplus (+) / deficit (-) in ₹ lakh crore."""
    import re
    title = re.search(r"Money Market Operations as on\s+([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})", text)
    if not title:
        return {}, {}
    liq, dur = {}, {}
    f = re.search(r"F\.\s*Net liquidity injected \(outstanding including today.{1,3}s operations\)[^\d]{0,80}?(-?[\d,]+\.\d+)", text)
    if f:  # RBI reports injection (+) / absorption (-); the dashboard shows surplus (+), so flip the sign
        liq[_date(*title.groups())] = -_num(f.group(1)) / 1e5
    d = re.search(r"Net durable liquidity \[surplus \(\+\)/deficit \(-\)\] as on\s*([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})[^\d-]{0,20}(-?[\d,]+\.\d+)", text)
    if d:
        dur[_date(*d.groups()[:3])] = _num(d.group(4)) / 1e5
    return liq, dur


def rbi_walk(key: str, parse, budget: int = 150, max_misses: int = 40):
    """Walk RBI's page numbers forward from the last one found; returns (list of parse results, note)."""
    import re
    state = json.loads(RBI_STATE.read_text()) if RBI_STATE.exists() else {}
    url, start = RBI_WALKS[key]
    last_hit = state.get(key, start)
    session = requests.Session()
    session.headers.update(UA)
    i, misses, found, errors, deadline = last_hit + 1, 0, [], [], time.time() + budget
    while misses < max_misses and time.time() < deadline:
        try:
            text = _page_text(session, url.format(id=i))
        except Exception as exc:
            errors.append(f"page {i}: {exc}")
            if len(errors) > 3:
                break
            i += 1
            continue
        if re.search(r"Date\s*:\s*[A-Z][a-z]{2}\.?\s+\d{1,2},\s*\d{4}", text):  # a published page carries its release date
            misses, last_hit = 0, i
            got = parse(text)
            if got and any(got if isinstance(got, dict) else got):
                found.append(got)
        else:
            misses += 1
        i += 1
        time.sleep(0.25)
    state[key] = last_hit
    state[key + "_checked"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    RBI_STATE.parent.mkdir(parents=True, exist_ok=True)
    RBI_STATE.write_text(json.dumps(state, indent=1))
    note = f"pages up to {last_hit}" + (" (stopped for time, continues next run)" if time.time() >= deadline else "")
    return found, errors, note


def fetch_fx_weekly(log: dict) -> None:
    found, errors, note = rbi_walk("wss", parse_fx)
    new = {d: v for x in found for d, v in x.items()}
    if new:
        s = _merge_raw("fx_wss", pd.Series(new))
        log["ok"].append("fx_wss")
        print(f"ok      fx_wss   RBI WSS            {len(new)} new week(s), last {s.index.max().date()} = ${s.iloc[-1] / 1e3:,.1f}B excl. gold · {note}", flush=True)
    elif errors:
        log["failed"]["fx_wss"] = "; ".join(errors)
        print(f"FAILED  fx_wss   {'; '.join(errors)}", flush=True)
    else:
        log["ok"].append("fx_wss")
        print(f"ok      fx_wss   RBI WSS            no new week · {note}", flush=True)


def fetch_liquidity_daily(log: dict) -> None:
    found, errors, note = rbi_walk("mmo", parse_mmo)
    liq = {d: v for l, _ in found for d, v in l.items()}
    dur = {d: v for _, du in found for d, v in du.items()}
    for name, new, what in (("liq_d", liq, "day(s)"), ("dliq_d", dur, "reading(s)")):
        if new:
            s = _merge_raw(name, pd.Series(new))
            log["ok"].append(name)
            print(f"ok      {name:8s} RBI money market ops {len(new)} new {what}, last {s.index.max().date()} = ₹{s.iloc[-1]:+.2f} lakh cr · {note}", flush=True)
        elif errors:
            log["failed"][name] = "; ".join(errors)
            print(f"FAILED  {name:8s} {'; '.join(errors)}", flush=True)
        else:
            log["ok"].append(name)
            print(f"ok      {name:8s} RBI money market ops nothing new · {note}", flush=True)


PER_SERIES_SECONDS = 40  # give up on one series after this long and keep its old file


class TimedOut(Exception):
    pass


def with_time_limit(fn, *args):
    """Run fn(*args) but stop waiting after PER_SERIES_SECONDS."""
    if hasattr(signal, "SIGALRM") and threading.current_thread() is threading.main_thread():  # Linux / macOS / GitHub
        def _raise(signum, frame):
            raise TimedOut(f"took longer than {PER_SERIES_SECONDS}s")
        old = signal.signal(signal.SIGALRM, _raise)
        signal.alarm(PER_SERIES_SECONDS)
        try:
            return fn(*args)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)
    return fn(*args)  # Windows: no alarm; requests/yfinance timeouts still apply


def main() -> None:
    print(f"FRED via {'API key' if FRED_KEY else 'public CSV link'}", flush=True)
    log = {"run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok": [], "failed": {}}
    for name, spec in RAW.items():
        if spec["source"] not in ("fred", "yahoo"):  # manual files, and the RBI / CNBC series fetched below
            continue
        try:
            fn = fetch_fred if spec["source"] == "fred" else fetch_yahoo
            s = with_time_limit(fn, spec["id"])
            s.rename("value").to_frame().to_csv(RAW_DIR / f"{name}.csv", index_label="date")
            log["ok"].append(name)
            print(f"ok      {name:8s} {spec['id']:18s} {len(s):6d} rows, last {s.index.max().date()}", flush=True)
        except Exception as exc:  # keep the old file and carry on
            log["failed"][name] = f"{spec['id']}: {exc}"
            print(f"FAILED  {name:8s} {spec['id']:18s} {exc}", flush=True)
        time.sleep(0.5)  # be polite to the free endpoints
    fetch_fii_dii(log)
    fetch_in10_daily(log)
    fetch_fx_weekly(log)
    fetch_liquidity_daily(log)
    Path("data/fetch_log.json").write_text(json.dumps(log, indent=2))
    print(f"\n{len(log['ok'])} ok, {len(log['failed'])} failed")


if __name__ == "__main__":
    main()
