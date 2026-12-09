"""Checks that Mr Gold trades exactly like the research backtest.

  python test_goldbot.py [path to xauusd-m5-bid csv]

1. fib.py gives the same trades and R as research-lab/strategy-search/gold_fib.py (if present).
2. Live = replay: cutting the data at any hour never changes a trade that was already closed,
   and the trade the bot holds open at the cut is the one the full history later closes.
3. The daily stop and events behave.
"""
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from goldbot import bot, fib  # noqa: E402

CSV = Path(sys.argv[1] if len(sys.argv) > 1 else HERE.parent / "vwap-bot/data/xauusd-m5-bid-2021-01-01-2026-12-01.csv")
RESEARCH = HERE.parent / "research-lab/strategy-search"

d = pd.read_csv(CSV); d["time"] = pd.to_datetime(d.timestamp, unit="ms", utc=True)
raw = d.set_index("time")[["open", "high", "low", "close"]]
h1 = raw.resample("1h", label="left", closed="left").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
tr, pend = fib.sim(h1, fib.signals(h1))
old, _ = fib.sim(h1, fib.signals(h1), realtime=False)

if (RESEARCH / "gold_fib.py").exists():
    sys.path.insert(0, str(RESEARCH)); import gold_fib  # noqa: E402
    ref = gold_fib.fib_trades(raw)
    assert len(ref) == len(old), (len(ref), len(old))
    assert (ref.entry.values == old.entry.values).all() and (abs(ref.pnl.values - old.pnl.values) < 1e-12).all()
    print(f"1. research order identical to research: {len(old)} trades, {old.pnl.mean():+.3f}R/trade, total {old.pnl.sum():+.1f}R")
else:
    print("1. skipped (research-lab not here)")

same = len(set(tr.entry) & set(old.entry))
print(f"   live order (first fill wins): {len(tr)} trades, {tr.pnl.mean():+.3f}R/trade, total {tr.pnl.sum():+.1f}R, "
      f"t {tr.pnl.mean() / tr.pnl.std() * len(tr) ** .5:.2f}; {same} trades shared with the research order")
for y, g in tr.groupby(tr.entry.dt.year):
    print(f"   {y}: {len(g)} trades {g.pnl.mean():+.3f}R")
full = tr.set_index("entry")
for m in range(3000, len(h1), 997):
    cut, _ = fib.sim(h1.iloc[:m], fib.signals(h1.iloc[:m]))
    done = cut[~cut.open].set_index("entry")
    assert (abs(done.pnl - full.loc[done.index].pnl) < 1e-12).all(), m
    if cut.open.any():
        o = cut[cut.open].iloc[0]
        assert o.entry in full.index and full.loc[o.entry].exit >= h1.index[m - 1], m
print("2. replay at every cut matches the full history")

lim = fib.limit(tr)
for day, g in lim.groupby(lim.entry.dt.date):
    r, n = 0.0, 0
    for x in g.pnl[:-1]:
        r += x; n += x < 0
    assert n < 2 and r > -2, day
p0 = bot.compute(h1.iloc[:20000], h1.index[15000], 10000, 0.005)
p1 = bot.compute(h1.iloc[:20500], h1.index[15000], 10000, 0.005)
ev = bot.events(p0, p1)
assert sum(e["kind"] == "close" for e in ev) == len(p1["trades"]) - len(p0["trades"])
assert abs(p1["equity"] - 10000 - sum(t["pnl"] for t in p1["trades"])) < 0.05
print(f"3. daily stop and events ok ({len(ev)} events between the two snapshots)")
