"""Daily closes as a wide DataFrame (dates x tickers), total-return adjusted.

Sources, in order for LAB_DATA=auto:
  1. today's cache in state/prices.csv.gz (one download a day is plenty);
  2. yfinance, if installed and Yahoo answers;
  3. the repo's exported _data-export/data/etfs_daily.csv.gz (stale but
     reproducible, and what the tests use).
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pandas as pd

from . import config


def _from_local(path: Path = None) -> pd.DataFrame:
    path = path or config.LOCAL_ETF_FILE
    d = pd.read_csv(path, usecols=["time", "ticker", "close"])
    wide = d.pivot(index="time", columns="ticker", values="close")
    wide.index = pd.to_datetime(wide.index)
    return wide.sort_index()


def _from_yahoo(tickers: list[str]) -> pd.DataFrame:
    import yfinance as yf
    raw = yf.download(tickers, start="2005-01-01", auto_adjust=True,
                      progress=False, threads=True)
    close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
    if isinstance(close, pd.Series):
        close = close.to_frame(tickers[0])
    close.index = pd.to_datetime(close.index).tz_localize(None)
    return close.sort_index()


def load_prices(tickers: list[str] = None, source: str = None) -> tuple[pd.DataFrame, str]:
    """Returns (closes, where_they_came_from)."""
    tickers = list(tickers or config.UNIVERSE)
    source = source or config.DATA_SOURCE
    if source == "local":
        px, src = _from_local(), "local export"
    else:
        px, src = None, ""
        cache = config.PRICE_CACHE
        if cache.exists() and dt.date.fromtimestamp(cache.stat().st_mtime) == dt.date.today():
            px = pd.read_csv(cache, index_col=0, parse_dates=True)
            src = "yahoo (cached today)"
            if not set(tickers) <= set(px.columns):
                px = None
        if px is None:
            try:
                px = _from_yahoo(tickers)
                if px.dropna(how="all").empty:
                    raise RuntimeError("empty download")
                config.STATE.mkdir(parents=True, exist_ok=True)
                px.to_csv(cache)
                src = "yahoo"
            except Exception as e:  # no yfinance, no network, Yahoo throttling
                if source == "yahoo":
                    raise
                px, src = _from_local(), f"local export (yahoo failed: {type(e).__name__})"
    keep = [t for t in tickers if t in px.columns]
    return px[keep].astype(float), src
