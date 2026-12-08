#!/usr/bin/env python3
"""Backtest of the 'Gold Parabolic SAR strategy' reel (zerotrade_ai).

Rules shown (stills only, no audio):
  price closes above the SAR dots -> buy; below -> sell;
  the dots at entry are the stop (1R, $1,000 on $100K); target about 3R ($3,000).
Not shown: the timeframe (256 trades in ~2 years suggests roughly 1H-4H), the SAR
settings (we use the standard 0.02 / 0.02 / 0.20), and whether the stop trails.

Variants: fixed (stop at the entry SAR, 3R target, an opposite flip also closes it)
          trail  (the stop follows the SAR, no target: plain stop-and-reverse)
Usage:  research/psar.py FILE [--ticker GLD] [--resample 1h|4h|1D] [--cost-bps 2] [--split 2024-01-01]
FILE has time,open,high,low,close (and optionally ticker).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from vwapbot import edge  # noqa: E402


def psar(h, l, af0=0.02, step=0.02, amax=0.2):
    n = len(h)
    sar, up = np.zeros(n), np.zeros(n, bool)
    bull, af, ep, s = True, af0, h[0], l[0]
    for i in range(1, n):
        s = s + af * (ep - s)
        if bull:
            s = min(s, l[i - 1], l[i - 2] if i > 1 else l[i - 1])
            if l[i] < s:
                bull, s, ep, af = False, ep, l[i], af0
            elif h[i] > ep:
                ep, af = h[i], min(af + step, amax)
        else:
            s = max(s, h[i - 1], h[i - 2] if i > 1 else h[i - 1])
            if h[i] > s:
                bull, s, ep, af = True, ep, h[i], af0
            elif l[i] < ep:
                ep, af = l[i], min(af + step, amax)
        sar[i], up[i] = s, bull
    return sar, up


def backtest(df, mode="fixed", target_r=3.0, cost_bps=2.0, af=(0.02, 0.02, 0.2)):
    o, h, l, c = (df[k].values for k in ("open", "high", "low", "close"))
    sar, up = psar(h, l, *af)
    t, out, pos = df.index, [], None
    for i in range(2, len(df) - 1):
        flip = up[i] != up[i - 1]
        if pos is not None:
            s, ent, stop, tgt, b0, _ = pos
            if mode == "trail":
                stop = sar[i - 1] if (s == 1) == up[i - 1] else stop
            px = None
            if (s == 1 and l[i] <= stop) or (s == -1 and h[i] >= stop):
                px = min(o[i], stop) if s == 1 else max(o[i], stop)   # gap through the stop
            elif tgt is not None and ((s == 1 and h[i] >= tgt) or (s == -1 and l[i] <= tgt)):
                px = max(o[i], tgt) if s == 1 else min(o[i], tgt)
            elif flip:
                px = c[i]
            if px is not None:
                risk = pos[5]
                out.append({"entry": t[b0], "exit": t[i], "side": "long" if s == 1 else "short",
                            "pnl": s * (px - ent) / risk - 2 * cost_bps / 1e4 * ent / risk})
                pos = None
            else:
                pos = (s, ent, stop, tgt, b0, pos[5])
        if pos is None and flip:
            s = 1 if up[i] else -1
            ent, stop = o[i + 1], sar[i]           # the dots under/over price are the stop
            risk = s * (ent - stop)
            if risk > ent * 1e-4:
                pos = (s, ent, stop, ent + s * target_r * risk if mode == "fixed" else None, i + 1, risk)
    return pd.DataFrame(out)


def load(path, ticker=None, rule=None):
    d = pd.read_csv(path)
    d.columns = [x.lower() for x in d.columns]
    tc = d.pop("time" if "time" in d else "timestamp")
    d["time"] = pd.to_datetime(tc, unit="ms", utc=True) if pd.api.types.is_numeric_dtype(tc) else pd.to_datetime(tc, utc=True)
    if ticker:
        d = d[d.ticker == ticker]
    d = d.set_index("time").sort_index()[["open", "high", "low", "close"]]
    if rule:
        d = d.resample(rule, label="right", closed="right").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    return d


def row(name, tr):
    if tr.empty:
        return f"| {name} | 0 | | | | |"
    w = tr.pnl[tr.pnl > 0]; lo = tr.pnl[tr.pnl <= 0]
    return (f"| {name} | {len(tr)} | {(tr.pnl > 0).mean():.0%} | {w.mean() / -lo.mean() if len(lo) and len(w) else 0:.2f} | "
            f"{tr.pnl.mean():+.3f} | {edge.tstat(tr.pnl):.2f} |")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file"); ap.add_argument("--ticker", nargs="*"); ap.add_argument("--resample")
    ap.add_argument("--cost-bps", type=float, default=2.0); ap.add_argument("--split", default="2024-01-01")
    a = ap.parse_args()
    tickers = a.ticker or [None]
    print("| instrument / variant / period | trades | win | avg win / avg loss | R per trade | t |")
    print("|---|---:|---:|---:|---:|---:|")
    for tk in tickers:
        df = load(a.file, tk, a.resample)
        for mode in ("fixed", "trail"):
            tr = backtest(df, mode, cost_bps=a.cost_bps)
            if tr.empty:
                continue
            e = pd.to_datetime(tr.entry)
            cut = pd.Timestamp(a.split, tz=e.dt.tz)
            print(row(f"{tk or Path(a.file).name.split('-')[0]} {mode} before {a.split}", tr[e < cut]))
            print(row(f"{tk or Path(a.file).name.split('-')[0]} {mode} from {a.split}", tr[e >= cut]))


if __name__ == "__main__":
    main()
