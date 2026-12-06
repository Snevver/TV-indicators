"""The morning macro check. Informational only: it labels the backdrop, it does
not switch strategies on and off (that would be an untested parameter sneaking
in through the back door; a strategy that wants a regime rule has to carry it
in its spec and survive the critic with it).

Each signal scores -2..+1; the sum gives the label.
  trend   SPY above its 200-day average                 +1 / -1
  vol     VIX under 20 / 20-30 / over 30                +1 / 0 / -2
  term    VIX above VIX3M (stress is front-loaded)        -1
  curve   10-year yield below 3-month                     -1
  credit  HYG/IEF above its 100-day average             +1 / -1
VIX, VIX3M and the yields need Yahoo; offline those lines read "n/a".
"""
from __future__ import annotations

import datetime as dt
import json
import time

import pandas as pd

from . import config

EXTRA = ["^VIX", "^VIX3M", "^TNX", "^IRX"]


def _yahoo_extra() -> pd.DataFrame:
    try:
        import yfinance as yf
        raw = yf.download(EXTRA, period="1y", auto_adjust=False, progress=False)
        close = raw["Close"]
        close.index = pd.to_datetime(close.index).tz_localize(None)
        return close
    except Exception:
        return pd.DataFrame()


def check(px: pd.DataFrame, extra: pd.DataFrame = None) -> dict:
    extra = _yahoo_extra() if extra is None else extra
    sig, score = {}, 0
    spy = px["SPY"].dropna()
    above = spy.iloc[-1] > spy.rolling(200).mean().iloc[-1]
    sig["trend"] = {"value": f"SPY {'above' if above else 'below'} 200d", "score": 1 if above else -1}

    def last(col):
        if extra is not None and col in getattr(extra, "columns", []):
            s = extra[col].dropna()
            return float(s.iloc[-1]) if len(s) else None
        return None

    vix, vix3m, tnx, irx = (last(t) for t in EXTRA)
    if vix is not None:
        sig["vol"] = {"value": f"VIX {vix:.1f}", "score": 1 if vix < 20 else (0 if vix <= 30 else -2)}
    else:
        sig["vol"] = {"value": "n/a", "score": 0}
    if vix is not None and vix3m is not None:
        back = vix > vix3m
        sig["term"] = {"value": f"VIX/VIX3M {vix / vix3m:.2f}", "score": -1 if back else 0}
    else:
        sig["term"] = {"value": "n/a", "score": 0}
    if tnx is not None and irx is not None:
        sig["curve"] = {"value": f"10y-3m {tnx - irx:+.2f}pp", "score": -1 if tnx < irx else 0}
    else:
        sig["curve"] = {"value": "n/a", "score": 0}
    if "HYG" in px and "IEF" in px:
        ratio = (px["HYG"] / px["IEF"]).dropna()
        ok = ratio.iloc[-1] > ratio.rolling(100).mean().iloc[-1]
        sig["credit"] = {"value": f"HYG/IEF {'above' if ok else 'below'} 100d", "score": 1 if ok else -1}
    score = sum(s["score"] for s in sig.values())
    label = ("risk-on" if score >= 2 else "neutral" if score >= 0
             else "thin ice" if score >= -2 else "risk-off")
    return {"date": spy.index[-1].strftime("%Y-%m-%d"), "label": label, "score": score, "signals": sig}


def save(c, r: dict):
    c.execute("INSERT OR REPLACE INTO regime VALUES(?,?,?,?,?)",
              (r["date"], r["label"], r["score"], json.dumps(r["signals"]), time.time()))
    c.commit()
