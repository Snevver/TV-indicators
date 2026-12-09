#!/usr/bin/env python3
"""Trend-line break reversal (tori.trades whiteboard reel), made mechanical.

Shown: an uptrend line through the higher lows; when price breaks it, enter short
(her mirror case: a downtrend line broken -> long). Exit: draw the new trend line
along the lower highs and stay in while price respects it; get out when it breaks.
Risk 1-2% of capital per trade. No stop level, timeframe or instrument given, and no
performance claimed.

Mechanical version: pivots of `n` bars each side. Uptrend line through the last two
higher pivot lows; a close below the line (projected to today) -> short at the next
open, stop at the last pivot high. Then a line through the next two lower pivot highs
trails it: a close above that line (or the stop) exits. Mirror for longs.
Usage: research/tlbreak.py FILE [--tickers ...] [--n 3 5] [--split 2019-01-01] [--cost-bps 2]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from vwapbot import edge  # noqa: E402


def run(df: pd.DataFrame, n: int = 3, cost_bps: float = 2.0) -> pd.DataFrame:
    o, h, l, c = (df[k].values for k in ("open", "high", "low", "close"))
    t = df.index
    piv_h, piv_l = [], []      # (bar, price), appended when confirmed (n bars later)
    out, pos = [], None
    for i in range(2 * n, len(df) - 1):
        j = i - n
        if h[j] == h[j - n:j + n + 1].max(): piv_h.append((j, h[j]))
        if l[j] == l[j - n:j + n + 1].min(): piv_l.append((j, l[j]))
        if pos is not None:
            s, ent, stop, b0, risk = pos
            ex = None
            if (s == -1 and h[i] >= stop) or (s == 1 and l[i] <= stop):
                ex = max(o[i], stop) if s == -1 else min(o[i], stop)
            else:
                # trailing line along the pivots made since entry
                pv = [p for p in (piv_h if s == -1 else piv_l) if p[0] >= b0 - n]
                if len(pv) >= 2:
                    (a, pa), (b, pb) = pv[-2], pv[-1]
                    if (s == -1 and pb < pa) or (s == 1 and pb > pa):
                        line = pb + (pb - pa) / (b - a) * (i - b)
                        if (s == -1 and c[i] > line) or (s == 1 and c[i] < line):
                            ex = c[i]
            if ex is not None:
                out.append({"entry": t[b0], "exit": t[i], "side": "short" if s == -1 else "long",
                            "pnl": s * (ex - ent) / risk - 2 * cost_bps / 1e4 * ent / risk})
                pos = None
            continue
        for s, pv, other in ((-1, piv_l, piv_h), (1, piv_h, piv_l)):
            if len(pv) < 2 or not other:
                continue
            (a, pa), (b, pb) = pv[-2], pv[-1]
            if (s == -1 and pb <= pa) or (s == 1 and pb >= pa):
                continue                                  # not a trend line
            line = pb + (pb - pa) / (b - a) * (i - b)
            prev = pb + (pb - pa) / (b - a) * (i - 1 - b)
            broke = (c[i] < line and c[i - 1] >= prev) if s == -1 else (c[i] > line and c[i - 1] <= prev)
            if broke:
                ent, stop = o[i + 1], other[-1][1]
                risk = abs(ent - stop)
                if ((s == -1 and stop > ent) or (s == 1 and stop < ent)) and risk > 0.005 * ent:
                    pos = (s, ent, stop, i + 1, risk)
                    break
    return pd.DataFrame(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file"); ap.add_argument("--tickers", nargs="*")
    ap.add_argument("--n", type=int, nargs="*", default=[3, 5])
    ap.add_argument("--split", default="2019-01-01"); ap.add_argument("--cost-bps", type=float, default=2.0)
    a = ap.parse_args()
    d = pd.read_csv(a.file); d["time"] = pd.to_datetime(d.time)
    tks = a.tickers or sorted(d.ticker.unique())
    rows, trials = [], 0
    for tk in tks:
        df = d[d.ticker == tk].set_index("time").sort_index()
        for n in a.n:
            trials += 1
            tr = run(df, n, a.cost_bps)
            if tr.empty:
                continue
            tr["entry"] = pd.to_datetime(tr.entry)
            for part, g in (("in", tr[tr.entry < a.split]), ("out", tr[tr.entry >= a.split])):
                for side in ("long", "short"):
                    x = g[g.side == side].pnl
                    rows.append({"ticker": tk, "n": n, "part": part, "side": side, "trades": len(x),
                                 "R": x.mean() if len(x) else 0, "t": edge.tstat(x)})
    r = pd.DataFrame(rows)
    print(f"{trials} trials, cost {a.cost_bps} bps/side, split {a.split}\n")
    piv = r.pivot_table(index=["ticker", "n"], columns=["part", "side"], values=["R", "t"]).round(2)
    print(piv.to_string())
    for part in ("in", "out"):
        for side in ("long", "short"):
            g = r[(r.part == part) & (r.side == side)]
            w = np.average(g.R, weights=g.trades) if g.trades.sum() else 0
            print(f"\nALL {part}-sample {side}: {g.trades.sum()} trades, {w:+.3f} R/trade, "
                  f"{(g.R > 0).mean():.0%} of rows positive, rows with t>2: {(g.t > 2).sum()} of {len(g)}")


if __name__ == "__main__":
    main()
