import io
import os
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import requests
import streamlit as st
import yfinance as yf

st.set_page_config(page_title="Nifty 500 Turnaround BO Scanner", layout="wide")
st.title("5-Point Turnaround BO (Anti-Trap) — Nifty 500")
st.caption("Independent interval scanning | MACD peak breakout | Volume confirmation | Higher-low filter")

IST = ZoneInfo("Asia/Kolkata")
NSE_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"
STATE_FILE = "turnaround_signals_history.csv"

INTERVALS = {
    "1 Minute": {"yf_interval": "1m", "period": "5d", "lookback": 60, "sl_lookback": 30, "vol_mult": 2.0, "max_risk": 1.5, "minutes": 1},
    "15 Minutes": {"yf_interval": "15m", "period": "60d", "lookback": 20, "sl_lookback": 12, "vol_mult": 1.5, "max_risk": 4.0, "minutes": 15},
    "30 Minutes": {"yf_interval": "30m", "period": "60d", "lookback": 20, "sl_lookback": 12, "vol_mult": 1.5, "max_risk": 4.0, "minutes": 30},
}

@st.cache_data(ttl=6 * 60 * 60, show_spinner=False)
def load_nifty500():
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "text/csv,*/*",
        "Referer": "https://www.nseindia.com/",
    }
    response = requests.get(NSE_URL, headers=headers, timeout=25)
    response.raise_for_status()
    frame = pd.read_csv(io.StringIO(response.text))
    symbol_col = "Symbol" if "Symbol" in frame.columns else None
    if not symbol_col:
        raise ValueError("NSE CSV did not contain the expected Symbol column.")
    symbols = frame[symbol_col].dropna().astype(str).str.strip().str.upper()
    symbols = symbols[symbols.ne("")].drop_duplicates().tolist()
    if len(symbols) < 450:
        raise ValueError(f"NSE returned only {len(symbols)} symbols; refusing to scan an incomplete universe.")
    return [s + ".NS" for s in symbols], len(symbols)

def normalize_yf_frame(df):
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        # Single ticker downloads can still return a two-level column index.
        df.columns = df.columns.get_level_values(0)
    df = df.loc[:, ~df.columns.duplicated()].copy()
    required = ["Open", "High", "Low", "Close", "Volume"]
    if not all(c in df.columns for c in required):
        return pd.DataFrame()
    for col in required:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.dropna(subset=["High", "Low", "Close", "Volume"])

def only_completed_bars(df, minutes):
    if df.empty:
        return df
    # Yahoo timestamps represent the start of each intraday candle.
    idx = pd.to_datetime(df.index)
    if getattr(idx, "tz", None) is None:
        idx = idx.tz_localize("UTC")
    now_utc = pd.Timestamp.now(tz="UTC")
    keep = (idx + pd.Timedelta(minutes=minutes)) <= now_utc
    return df.loc[keep].copy()

def scan_one(ticker, config):
    try:
        raw = yf.download(
            ticker,
            period=config["period"],
            interval=config["yf_interval"],
            auto_adjust=False,
            progress=False,
            threads=False,
            timeout=20,
        )
        df = normalize_yf_frame(raw)
        df = only_completed_bars(df, config["minutes"])
        lb, slb = config["lookback"], config["sl_lookback"]
        minimum = max(lb + slb + 5, 40)
        if len(df) < minimum:
            return None, "insufficient data"

        close = df["Close"]
        high = df["High"]
        low = df["Low"]
        volume = df["Volume"]

        ema12 = close.ewm(span=12, adjust=False).mean()
        ema26 = close.ewm(span=26, adjust=False).mean()
        macd = ema12 - ema26

        prev_macd_peak = macd.shift(1).rolling(lb).max()
        prev_price_high = high.shift(1).rolling(lb).max()
        vol_avg = volume.shift(1).rolling(lb).mean()
        recent_low = low.shift(1).rolling(slb).min()
        older_low = low.shift(slb + 1).rolling(slb).min()

        pos = len(df) - 1
        entry = float(close.iloc[pos])
        sl = float(recent_low.iloc[pos])
        macd_now = float(macd.iloc[pos])
        peak = float(prev_macd_peak.iloc[pos])
        ceiling = float(prev_price_high.iloc[pos])
        avg_vol = float(vol_avg.iloc[pos])
        current_vol = float(volume.iloc[pos])
        old_low = float(older_low.iloc[pos])

        values = [entry, sl, macd_now, peak, ceiling, avg_vol, current_vol, old_low]
        if not np.isfinite(values).all() or avg_vol <= 0 or entry <= 0:
            return None, "invalid indicator data"

        risk_pct = ((entry - sl) / entry) * 100
        checks = {
            "MACD > 0": macd_now > 0,
            "MACD peak break": macd_now > peak,
            "Price breakout": entry > ceiling,
            "Volume confirmation": current_vol > avg_vol * config["vol_mult"],
            "Higher-low filter": sl >= old_low,
            "Risk limit": 0 < risk_pct <= config["max_risk"],
        }
        if all(checks.values()):
            signal_time = pd.Timestamp(df.index[pos])
            if signal_time.tzinfo is None:
                signal_time = signal_time.tz_localize("UTC")
            signal_time = signal_time.tz_convert(IST)
            target = entry + (entry - sl) * 2.5
            return {
                "Ticker": ticker.replace(".NS", ""),
                "Interval": config["label"],
                "Signal Time (IST)": signal_time.strftime("%Y-%m-%d %H:%M:%S"),
                "Entry": round(entry, 2),
                "CMP": round(entry, 2),
                "SL": round(sl, 2),
                "Risk %": round(risk_pct, 2),
                "Target (1:2.5)": round(target, 2),
                "Volume x": round(current_vol / avg_vol, 2),
                "MACD": round(macd_now, 4),
                "Prior Ceiling": round(ceiling, 2),
            }, None
        return None, None
    except Exception as exc:
        return None, str(exc)[:120]

def save_signals(signals):
    cols = ["Ticker", "Interval", "Signal Time (IST)", "Entry", "CMP", "SL", "Risk %", "Target (1:2.5)", "Volume x", "MACD", "Prior Ceiling"]
    new = pd.DataFrame(signals, columns=cols)
    if os.path.exists(STATE_FILE):
        try:
            old = pd.read_csv(STATE_FILE)
        except Exception:
            old = pd.DataFrame(columns=cols)
    else:
        old = pd.DataFrame(columns=cols)
    combined = pd.concat([old, new], ignore_index=True)
    if not combined.empty:
        combined = combined.drop_duplicates(subset=["Ticker", "Interval", "Signal Time (IST)"], keep="first")
        combined.to_csv(STATE_FILE, index=False)
    return combined

with st.sidebar:
    st.header("Scanner settings")
    selected_interval = st.selectbox("Choose scanning interval", list(INTERVALS.keys()), index=1)
    cfg = INTERVALS[selected_interval].copy()
    cfg["label"] = selected_interval
    st.markdown("---")
    st.write("**Strategy parameters**")
    st.write(f"MACD: 12, 26, 9")
    st.write(f"Lookback: {cfg['lookback']} bars")
    st.write(f"Swing-low SL: {cfg['sl_lookback']} bars")
    st.write(f"Volume multiplier: {cfg['vol_mult']}×")
    st.write(f"Maximum SL risk: {cfg['max_risk']}%")
    st.write("Target: 1:2.5")
    workers = st.slider("Parallel downloads", 2, 12, 8)
    run_scan = st.button("🔎 Scan Nifty 500", type="primary", use_container_width=True)

st.info(f"Selected interval: **{selected_interval}**. Each interval is scanned independently; change the selector to scan another timeframe.")

try:
    symbols, universe_count = load_nifty500()
    st.success(f"Nifty 500 universe loaded: {universe_count} constituents")
except Exception as exc:
    st.error(f"Could not load the official NSE Nifty 500 universe: {exc}")
    st.warning("The scanner will not silently substitute another stock universe. Check connectivity and retry.")
    st.stop()

if run_scan:
    found, errors = [], []
    progress = st.progress(0.0, text="Starting scan...")
    status = st.empty()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(scan_one, ticker, cfg): ticker for ticker in symbols}
        completed = 0
        for future in as_completed(futures):
            ticker = futures[future]
            signal, error = future.result()
            if signal:
                found.append(signal)
            elif error:
                errors.append((ticker, error))
            completed += 1
            if completed % 5 == 0 or completed == len(symbols):
                progress.progress(completed / len(symbols), text=f"Scanned {completed}/{len(symbols)} stocks")
                status.write(f"Signals found: **{len(found)}** | Download/data issues: **{len(errors)}**")
    progress.empty()
    history = save_signals(found)
    st.session_state["last_scan_signals"] = pd.DataFrame(found)
    st.session_state["last_scan_errors"] = errors
    st.session_state["last_scan_count"] = len(symbols)
    st.success(f"Scan complete. {len(symbols)} stocks checked; {len(found)} new qualifying signal(s) found. Signals saved to history.")

if "last_scan_signals" in st.session_state:
    results = st.session_state["last_scan_signals"]
    st.subheader(f"Current scan results — {selected_interval}")
    if not results.empty:
        st.dataframe(results, use_container_width=True, hide_index=True)
        st.download_button("Download current scan CSV", results.to_csv(index=False).encode("utf-8"), file_name="turnaround_current_signals.csv", mime="text/csv")
    else:
        st.write("No stock qualified on the latest completed candle for this scan.")

    errors = st.session_state.get("last_scan_errors", [])
    if errors:
        with st.expander(f"Download details for {len(errors)} data/download issues"):
            err_df = pd.DataFrame(errors, columns=["Ticker", "Issue"])
            st.dataframe(err_df, use_container_width=True, hide_index=True)
            st.download_button("Download scan issues CSV", err_df.to_csv(index=False).encode("utf-8"), file_name="scan_issues.csv", mime="text/csv")

st.markdown("---")
st.subheader("Recorded signal history")
st.caption("First qualifying completed candle is recorded once per ticker, interval and signal timestamp. Entry, SL and target are preserved in the CSV; later scans do not overwrite them.")
if os.path.exists(STATE_FILE):
    try:
        history = pd.read_csv(STATE_FILE)
        st.metric("Recorded signals", len(history))
        st.dataframe(history.tail(500).iloc[::-1], use_container_width=True, hide_index=True)
        st.download_button("Download full signal history CSV", history.to_csv(index=False).encode("utf-8"), file_name="turnaround_signals_history.csv", mime="text/csv")
    except Exception as exc:
        st.warning(f"Could not read signal history: {exc}")
else:
    st.write("No signals recorded yet. Run a scan to create the history file.")

st.caption("Data source: Yahoo Finance via yfinance. Intraday data availability and delays are controlled by Yahoo Finance. Run scans during/after market hours; only completed candles are evaluated.")
