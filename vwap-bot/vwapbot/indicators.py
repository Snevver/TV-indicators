"""Indicators the rules read: EMA 9/21/50, session VWAP, RSI 14, opening range.

Bars are a DataFrame indexed by tz-aware New York timestamps (bar *open* time),
regular session only, with open/high/low/close/volume columns.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50.0)


def bar_minutes(df: pd.DataFrame) -> int:
    gaps = df.index.to_series().diff().dropna()
    gaps = gaps[gaps < pd.Timedelta(hours=1)]
    return int(gaps.mode().iloc[0].total_seconds() // 60) if len(gaps) else 1


def add_indicators(df: pd.DataFrame, or_minutes: int = 15) -> pd.DataFrame:
    df = df.copy()
    df["day"] = df.index.date
    df["ema9"] = ema(df.close, 9)
    df["ema21"] = ema(df.close, 21)
    df["ema50"] = ema(df.close, 50)
    df["rsi"] = rsi(df.close, 14)
    tp = (df.high + df.low + df.close) / 3
    pv = (tp * df.volume).groupby(df.day).cumsum()
    vv = df.volume.groupby(df.day).cumsum().replace(0, np.nan)
    df["vwap"] = (pv / vv).fillna(df.close)

    # extra indicators for the wider search
    m = ema(df.close, 12) - ema(df.close, 26)
    df["macd"], df["macd_sig"] = m, ema(m, 9)
    mid = df.close.rolling(20).mean()
    sd = df.close.rolling(20).std()
    df["bb_up"], df["bb_lo"] = (mid + 2 * sd).fillna(df.close), (mid - 2 * sd).fillna(df.close)
    pc = df.close.shift()
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    df["vol_ratio"] = (df.volume / df.volume.rolling(20).mean()).fillna(1.0)
    df["st_dir"] = supertrend_dir(df, 10, 3.0)
    daily = df.groupby("day").agg(h=("high", "max"), l=("low", "min"))
    prev = daily.shift()
    df["pdh"] = df.day.map(prev.h)
    df["pdl"] = df.day.map(prev.l)

    mins = bar_minutes(df)
    t = df.index.hour * 60 + df.index.minute
    in_or = (t >= 9 * 60 + 30) & (t < 9 * 60 + 30 + or_minutes)
    hi = df.high.where(in_or).groupby(df.day).transform("max")
    lo = df.low.where(in_or).groupby(df.day).transform("min")
    # the range is only known once its last bar has closed
    known = t + mins >= 9 * 60 + 30 + or_minutes
    df["or_high"] = hi.where(known)
    df["or_low"] = lo.where(known)
    df["mins"] = t
    return df


def supertrend_dir(df: pd.DataFrame, n: int = 10, mult: float = 3.0) -> pd.Series:
    """+1 when price is above the Supertrend line, -1 below."""
    pc = df.close.shift()
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / n, adjust=False).mean().values
    hl2 = ((df.high + df.low) / 2).values
    close = df.close.values
    up, dn = hl2 - mult * atr, hl2 + mult * atr
    d = np.ones(len(df))
    fu, fd = up.copy(), dn.copy()
    for i in range(1, len(df)):
        fu[i] = max(up[i], fu[i - 1]) if close[i - 1] > fu[i - 1] else up[i]
        fd[i] = min(dn[i], fd[i - 1]) if close[i - 1] < fd[i - 1] else dn[i]
        if d[i - 1] < 0 and close[i] > fd[i - 1]:
            d[i] = 1
        elif d[i - 1] > 0 and close[i] < fu[i - 1]:
            d[i] = -1
        else:
            d[i] = d[i - 1]
    return pd.Series(d, index=df.index)
