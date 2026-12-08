"""Backtest of the 'VWAP Wave' fade from a @traderdrysdale reel. Research only.

What the reel shows (on NQ futures, 5-minute):
  1 Bands     VWAP with standard-deviation bands. Price closing outside a band for a
              long time (75 min shown) = 'acceptance' -> trade only with it. Price
              staying inside = 'balance' -> fade the edges.
  2 Level     price reaches the band edge.
  3 Behavior  rejection: pokes past the band and closes back inside.
  4 Order flow  delta / tape shows sellers (or buyers) stepping in.
  5 Entry     enter just past the rejection candle, stop beyond its extreme,
              target VWAP.
Not shown (our guesses, marked *): band width (1 SD*, tested 1/1.5/2), how long
counts as acceptance (75 min as shown), the exact rejection test*.
Step 4 can't be reproduced: real delta needs tick-by-tick trades, which we don't
have. We test steps 1-3 + 5 and say so.

Trades the underlying (QQQ shares or a futures-like position), results in R where
1R = entry-to-stop distance. Costs 1 bp per side*.

Usage: python research/vwapwave.py path/to/bars.csv.gz [--resample 5]
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from vwapbot.data import load_csv  # noqa: E402
from vwapbot.indicators import bar_minutes  # noqa: E402

COST_BPS = 1.0
ACCEPT_MIN = 75


def bands(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["day"] = df.index.date
    tp = (df.high + df.low + df.close) / 3
    v = df.volume
    cv = v.groupby(df.day).cumsum()
    vw = (tp * v).groupby(df.day).cumsum() / cv
    var = (v * tp * tp).groupby(df.day).cumsum() / cv - vw * vw
    df["vwap"], df["sd"] = vw, np.sqrt(var.clip(lower=0))
    return df


def simulate(df: pd.DataFrame, k: float, entries: dict | None = None, min_bar: int = 6) -> list[dict]:
    """Fade rejections of the k-SD band on balance days. entries forces (i -> side)."""
    bm = bar_minutes(df)
    need = max(1, ACCEPT_MIN // bm)
    o, h, l, c = df.open.values, df.high.values, df.low.values, df.close.values
    vw, sd, day = df.vwap.values, df.sd.values, df.day.values
    t = df.index.hour.values * 60 + df.index.minute.values
    trades, pos = [], None
    out_up = out_dn = 0
    accepted = None
    for i in range(1, len(df) - 1):
        if day[i] != day[i - 1]:
            out_up = out_dn = 0
            accepted = None
            if pos:  # flat at the close
                trades.append(_close(pos, c[i - 1], "eod"))
                pos = None
        up, dn = vw[i] + k * sd[i], vw[i] - k * sd[i]
        out_up = out_up + 1 if c[i] > up else 0
        out_dn = out_dn + 1 if c[i] < dn else 0
        if out_up >= need:
            accepted = 1
        if out_dn >= need:
            accepted = -1
        if pos:
            d = pos["d"]
            if (d == -1 and h[i] >= pos["stop"]) or (d == 1 and l[i] <= pos["stop"]):
                px = o[i] if (d == -1 and o[i] > pos["stop"]) or (d == 1 and o[i] < pos["stop"]) else pos["stop"]
                trades.append(_close(pos, px, "stop")); pos = None
            elif (d == -1 and l[i] <= vw[i]) or (d == 1 and h[i] >= vw[i]):
                trades.append(_close(pos, vw[i], "vwap")); pos = None
            elif t[i] + bm >= 15 * 60 + 55:
                trades.append(_close(pos, c[i], "eod")); pos = None
            continue
        if t[i] + bm > 15 * 60 + 30 or (t[i] - 570) // bm < min_bar:
            continue
        side = 0
        if entries is not None:
            side = entries.get(i, 0)
            ext = h[i] if side == -1 else l[i]
        elif accepted is None and sd[i] > 0:
            if h[i] > up and c[i] < up and c[i] < o[i]:
                side, ext = -1, h[i]
            elif l[i] < dn and c[i] > dn and c[i] > o[i]:
                side, ext = 1, l[i]
        if side:
            e = o[i + 1]
            stop = ext + side * -1 * 0.0001 * e  # a tick past the extreme
            risk = abs(e - stop)
            if risk <= 0 or (side == -1 and e <= vw[i + 1]) or (side == 1 and e >= vw[i + 1]):
                continue
            pos = dict(d=side, e=e, stop=stop, risk=risk, t=df.index[i + 1])
    return trades


def _close(pos, px, why):
    r = pos["d"] * (px - pos["e"]) / pos["risk"] - 2 * COST_BPS / 1e4 * pos["e"] / pos["risk"]
    return dict(t=pos["t"], d=pos["d"], r=r, why=why)


def summ(tr):
    if not tr:
        return "0 trades"
    r = np.array([x["r"] for x in tr])
    return (f"{len(r):>4} trades  win {np.mean(r > 0):.0%}  avg {r.mean():+.3f}R  total {r.sum():+.1f}R  "
            f"(t-stat {r.mean() / (r.std(ddof=1) / np.sqrt(len(r))) if len(r) > 2 else 0:+.2f})")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    path = args[0] if args else str(HERE.parent / "_data-export/data/intraday15m_sample.csv.gz")
    df = load_csv(path)
    if "--resample" in sys.argv:
        m = int(sys.argv[sys.argv.index("--resample") + 1])
        df = df.resample(f"{m}min", label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    df = bands(df)
    days = sorted(set(df.day))
    cut = days[int(len(days) * 0.7)]
    print(f"{len(df):,} bars of {bar_minutes(df)} min, {days[0]} .. {days[-1]}; holdout from {cut}")
    for k in (1.0, 1.5, 2.0):
        tr = simulate(df, k)
        ins = [x for x in tr if x["t"].date() < cut]
        ho = [x for x in tr if x["t"].date() >= cut]
        rnd = []
        for s in range(40):
            rng = random.Random(s)
            picks = rng.sample(range(6, len(df) - 2), min(len(df) - 8, max(3, len(tr)) * 3))
            ent = {p: rng.choice([1, -1]) for p in picks}
            rr = [x["r"] for x in simulate(df, k, ent)]
            rnd.append(np.mean(rr) if rr else 0)
        print(f"\n{k} SD bands")
        print(f"  in-sample  {summ(ins)}")
        print(f"  holdout    {summ(ho)}")
        print(f"  random entries, same stops/targets: median avg {np.median(rnd):+.3f}R")


if __name__ == "__main__":
    main()
