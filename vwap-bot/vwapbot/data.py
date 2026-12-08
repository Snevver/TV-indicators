"""Bars: load from CSV, or download 1-minute QQQ history from Alpaca's free data API.

Alpaca's free plan serves historical SIP bars (all US exchanges) as long as the
request ends more than 15 minutes ago, which is all a backtest needs. Keys come
from ALPACA_KEY_ID / ALPACA_SECRET_KEY (paper keys work for data).
"""
from __future__ import annotations

import gzip
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

NY = "America/New_York"
DATA_URL = "https://data.alpaca.markets/v2/stocks/{sym}/bars"


def regular_session(df: pd.DataFrame) -> pd.DataFrame:
    t = df.index.hour * 60 + df.index.minute
    df = df[(t >= 570) & (t < 960) & (df.index.dayofweek < 5)]
    return df[~df.index.duplicated()].sort_index()


def load_csv(path: str | Path, symbol: str = "QQQ") -> pd.DataFrame:
    """Reads either our cache format (time,open,high,low,close,volume) or the
    multi-ticker export (time,ticker,...)."""
    df = pd.read_csv(path)
    if "ticker" in df.columns:
        df = df[df.ticker == symbol].drop(columns="ticker")
    ts = pd.to_datetime(df.pop("time"), utc=True).dt.tz_convert(NY)
    df.index = pd.DatetimeIndex(ts)
    return regular_session(df[["open", "high", "low", "close", "volume"]].astype(float))


def _get(url: str, key: str, secret: str) -> dict:
    req = urllib.request.Request(url, headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(2 ** attempt)
                continue
            raise
    raise RuntimeError("Alpaca kept rate-limiting; try again later")


def fetch_alpaca(symbol: str, start: str, end: str, timeframe: str = "1Min",
                 feed: str = "sip") -> pd.DataFrame:
    key, secret = os.environ.get("ALPACA_KEY_ID"), os.environ.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise SystemExit("Set ALPACA_KEY_ID and ALPACA_SECRET_KEY (paper keys are fine).")
    rows, token = [], None
    while True:
        q = {"timeframe": timeframe, "start": start, "end": end, "limit": 10000,
             "adjustment": "all", "feed": feed}
        if token:
            q["page_token"] = token
        js = _get(DATA_URL.format(sym=symbol) + "?" + urllib.parse.urlencode(q), key, secret)
        rows += js.get("bars") or []
        token = js.get("next_page_token")
        if not token:
            break
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows).rename(columns={"t": "time", "o": "open", "h": "high", "l": "low",
                                            "c": "close", "v": "volume"})
    df.index = pd.DatetimeIndex(pd.to_datetime(df.pop("time"), utc=True).dt.tz_convert(NY))
    return regular_session(df[["open", "high", "low", "close", "volume"]].astype(float))


def download_history(symbol: str, start: str, end: str, out: Path) -> pd.DataFrame:
    """Download month by month into one gzip CSV, resuming if it already exists."""
    out.parent.mkdir(parents=True, exist_ok=True)
    have = load_csv(out) if out.exists() else None
    months = pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="MS")
    parts = [have] if have is not None and len(have) else []
    for m in months:
        m_end = min(m + pd.offsets.MonthBegin(1), pd.Timestamp(end))
        if have is not None and len(have) and have.index[-1].tz_localize(None) >= m_end - pd.Timedelta(days=3):
            continue
        print(f"  {symbol} {m:%Y-%m} ...", flush=True)
        parts.append(fetch_alpaca(symbol, m.strftime("%Y-%m-%dT00:00:00Z"), m_end.strftime("%Y-%m-%dT00:00:00Z")))
    df = pd.concat([p for p in parts if len(p)]).sort_index()
    df = df[~df.index.duplicated()]
    save_csv(df, out)
    return df


def save_csv(df: pd.DataFrame, path: Path):
    d = df.copy()
    d.insert(0, "time", d.index.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ"))
    with gzip.open(path, "wt") if str(path).endswith(".gz") else open(path, "w") as f:
        d.to_csv(f, index=False)
