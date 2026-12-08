"""Backtest of the 'trend gate + trailing line + strong signal + 2xATR stop' system
from a TradeIQ reel, on daily bars. Research only: nothing here trades.

Rules as the reel shows them (parameters it doesn't show are our guesses, marked *):
  Gate      long only when EMA13 > EMA34 and close > EMA50; short only when the
            reverse; otherwise stay out. (Reel uses the DAILY close vs EMA50 under a
            4H chart; on daily bars both checks are on the same bars.)
  Signal    the trailing line flips: Supertrend(10, 3)*. 'Strong' when volume >= 1.2x
            its 20-bar average and the gate agrees.
  Entry     next bar's open after a strong signal in the gate's direction.
  Stop      2 x ATR(14) from entry = 1R. Risk 0.5% of the account per trade.
  Exit      stop hit, or the trailing line flips against the trade (at next open).
Costs: 5 bps per side*, charged in R.

Usage: python research/trendgate.py [path/to/etfs_daily.csv.gz] [--long-only]
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from vwapbot.indicators import ema, supertrend_dir  # noqa: E402

COST_BPS = 5.0
SPLIT = "2019-01-01"


def prep(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["e13"], df["e34"], df["e50"] = ema(df.close, 13), ema(df.close, 34), ema(df.close, 50)
    pc = df.close.shift()
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    df["st"] = supertrend_dir(df, 10, 3.0)
    df["vr"] = df.volume / df.volume.rolling(20).mean()
    df["gate"] = np.where((df.e13 > df.e34) & (df.close > df.e50), 1,
                          np.where((df.e13 < df.e34) & (df.close < df.e50), -1, 0))
    return df.iloc[60:]


def simulate(df: pd.DataFrame, long_only: bool, entries: dict | None = None) -> list[dict]:
    """entries: {bar_index: direction} forces entries (random baseline); exits unchanged."""
    o, h, l, c = df.open.values, df.high.values, df.low.values, df.close.values
    st, gate, vr, atr = df.st.values, df.gate.values, df.vr.values, df.atr.values
    trades, pos, i, n = [], None, 1, len(df)
    while i < n - 1:
        if pos is None:
            if entries is not None:
                d = entries.get(i, 0)
            else:
                flip = st[i] != st[i - 1]
                strong = flip and vr[i] >= 1.2 and gate[i] == st[i]
                d = int(st[i]) if strong else 0
            if d == -1 and long_only:
                d = 0
            if d:
                e = o[i + 1]
                risk = 2 * atr[i]
                pos = dict(d=d, e=e, stop=e - d * risk, risk=risk, i=i + 1, t=df.index[i + 1])
            i += 1
            continue
        d = pos["d"]
        # stop first (pessimistic), gap fills at the open
        if (d == 1 and l[i] <= pos["stop"]) or (d == -1 and h[i] >= pos["stop"]):
            x = o[i] if (d == 1 and o[i] < pos["stop"]) or (d == -1 and o[i] > pos["stop"]) else pos["stop"]
            out, why = x, "stop"
        elif st[i] != d:
            out, why = o[i + 1], "trail"
        else:
            i += 1
            continue
        r = d * (out - pos["e"]) / pos["risk"] - (2 * COST_BPS / 1e4) * pos["e"] / pos["risk"]
        trades.append(dict(t=pos["t"], d=d, r=r, why=why, days=i - pos["i"]))
        pos = None
        i += 1 if why == "stop" else 2
    return trades


def stats(tr: list[dict]) -> dict:
    if not tr:
        return dict(n=0, win=0, avgR=0, totR=0, maxR=0, worst_streak=0, eq=0)
    r = np.array([t["r"] for t in tr])
    streak = best = 0
    for x in r:
        streak = streak + 1 if x < 0 else 0
        best = max(best, streak)
    eq = float(np.prod(1 + 0.005 * r) - 1)  # 0.5% risk per trade, compounding
    return dict(n=len(r), win=round(float((r > 0).mean()), 3), avgR=round(float(r.mean()), 3),
                totR=round(float(r.sum()), 1), maxR=round(float(r.max()), 1), worst_streak=best,
                eq=round(eq, 3))


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    long_only = "--long-only" in sys.argv
    path = args[0] if args else str(HERE.parent / "_data-export/data/etfs_daily.csv.gz")
    raw = pd.read_csv(path, parse_dates=["time"])
    rows = []
    for tk, g in raw.groupby("ticker"):
        df = prep(g.set_index("time").sort_index()[["open", "high", "low", "close", "volume"]])
        tr = simulate(df, long_only)
        ins = [t for t in tr if t["t"] < pd.Timestamp(SPLIT)]
        out = [t for t in tr if t["t"] >= pd.Timestamp(SPLIT)]
        # random baseline: same number of entries, random bars, random side, same exits
        rnd = []
        for s in range(30):
            rng = random.Random(s)
            k = max(1, len(tr))
            picks = rng.sample(range(1, len(df) - 2), min(k * 3, len(df) - 3))
            ent = {p: (1 if long_only else rng.choice([1, -1])) for p in picks}
            rnd.append(stats(simulate(df, long_only, ent))["avgR"])
        hold = df.close.iloc[-1] / df.close[df.index >= SPLIT].iloc[0] - 1
        rows.append(dict(ticker=tk, **{f"is_{k}": v for k, v in stats(ins).items()},
                         **{f"ho_{k}": v for k, v in stats(out).items()},
                         rand_avgR=round(float(np.median(rnd)), 3), ho_hold=round(float(hold), 2)))
    res = pd.DataFrame(rows).set_index("ticker")
    pd.set_option("display.width", 220)
    cols = ["is_n", "is_win", "is_avgR", "ho_n", "ho_win", "ho_avgR", "ho_maxR", "ho_worst_streak",
            "ho_eq", "ho_hold", "rand_avgR"]
    print(res[cols].to_string())
    ins_all = res.is_avgR.mul(res.is_n).sum() / res.is_n.sum()
    ho_all = res.ho_avgR.mul(res.ho_n).sum() / res.ho_n.sum()
    print(f"\n{'long only' if long_only else 'long + short'} · all tickers pooled: "
          f"in-sample avg {ins_all:+.3f}R over {res.is_n.sum()} trades, "
          f"holdout avg {ho_all:+.3f}R over {res.ho_n.sum()} trades, "
          f"random-entry median {res.rand_avgR.median():+.3f}R")
    print(f"holdout: system beat holding on {(res.ho_eq > res.ho_hold).sum()} of {len(res)} tickers "
          f"(at 0.5% risk per trade the system is mostly in cash, so compare risk too)")


if __name__ == "__main__":
    main()
