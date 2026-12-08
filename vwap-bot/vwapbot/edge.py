"""Six "is the edge real?" checks on a list of trades (from an ayaantrades reel).

They work on any strategy's trades: a table with `entry` (timestamp) and `pnl`
(dollars or percent), plus optional `side` and `prev_up` (was the day before the
entry an up day?). Used by `run.py validate` for the QQQ options bots and for IBS.

1. t-stat: mean / sd * sqrt(n). Under 2 is a coin flip, 2-3 is a maybe, over 3
   means something. (Not adjusted for how many things were tried: the deflated
   Sharpe from the search does that part.)
2. Label shuffle: the same number of trades at random entries, many times. Where
   does the real t-stat land among the random ones?
3. Stability: both halves and every calendar year, each with its own t-stat.
4. Where the money comes from: P&L by entry hour (intraday), weekday and side.
5. Why: a conditional split, after an up day vs a down day and after a win vs a
   loss. If the edge has a reason, it should show up in one of the splits.
6. Break it: drop the 10 best trades, and a rolling t-stat over 50 trades to show
   dead stretches; plus the longest time the equity spent below its last peak.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

ROLL = 50


def tstat(x) -> float:
    x = np.asarray(x, dtype=float)
    if len(x) < 3 or x.std(ddof=1) == 0:
        return 0.0
    return float(x.mean() / x.std(ddof=1) * math.sqrt(len(x)))


def verdict(t: float) -> str:
    return "something" if t > 3 else "maybe" if t > 2 else "coin flip" if t > -2 else "losing"


def underwater_days(tr: pd.DataFrame) -> int:
    """Longest calendar stretch between an equity peak and the trade that beat it."""
    eq = tr.pnl.cumsum().values
    when = pd.to_datetime(tr.entry).values
    peak, peak_t, worst = 0.0, when[0], 0
    for v, t in zip(eq, when):
        if v > peak:
            worst = max(worst, int((t - peak_t) / np.timedelta64(1, "D")))
            peak, peak_t = v, t
    return max(worst, int((when[-1] - peak_t) / np.timedelta64(1, "D")))


def _group(tr: pd.DataFrame, key) -> list[dict]:
    out = []
    for k, g in tr.groupby(key, sort=True):
        out.append({"key": k, "trades": len(g), "net": float(g.pnl.sum()),
                    "mean": float(g.pnl.mean()), "t": round(tstat(g.pnl), 2)})
    return out


def checks(tr: pd.DataFrame, shuffled_t: list[float] | None = None, intraday: bool = True,
           streak_by: str | None = None) -> dict:
    tr = tr.sort_values("entry").reset_index(drop=True)
    tr["entry"] = pd.to_datetime(tr.entry)
    p = tr.pnl.values
    n = len(p)
    r = {"trades": n, "net": float(p.sum()), "mean": float(p.mean()) if n else 0.0,
         "t": round(tstat(p), 2)}
    r["verdict"] = verdict(r["t"])
    if shuffled_t:
        s = np.asarray(shuffled_t)
        r["shuffle"] = {"runs": len(s), "beats": round(float(np.mean(s < r["t"])), 3),
                        "random_median_t": round(float(np.median(s)), 2),
                        "random_95th_t": round(float(np.percentile(s, 95)), 2)}
    half = n // 2
    r["halves"] = [{"key": f"{tr.entry.iloc[a].date()} .. {tr.entry.iloc[b - 1].date()}",
                    "trades": b - a, "net": float(p[a:b].sum()), "mean": float(p[a:b].mean()),
                    "t": round(tstat(p[a:b]), 2)} for a, b in ((0, half), (half, n)) if b > a]
    r["years"] = _group(tr, tr.entry.dt.year)
    r["years_green"] = sum(y["net"] > 0 for y in r["years"])
    if intraday:
        r["by_hour"] = _group(tr, tr.entry.dt.hour)
    r["by_weekday"] = _group(tr, tr.entry.dt.day_name().str[:3])
    order = {d: i for i, d in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])}
    r["by_weekday"].sort(key=lambda g: order.get(g["key"], 9))
    if "side" in tr:
        r["by_side"] = _group(tr, "side")
    cond = []
    if "prev_up" in tr and tr.prev_up.notna().any():
        for k, g in tr[tr.prev_up.notna()].groupby("prev_up"):
            cond.append({"key": "after an up day" if k else "after a down day", "trades": len(g),
                         "net": float(g.pnl.sum()), "mean": float(g.pnl.mean()), "t": round(tstat(g.pnl), 2)})
    # previous trade of the same instrument (other ETFs' trades on the same day would
    # just echo the market and fake a streak effect)
    key = tr[streak_by] if streak_by and streak_by in tr else pd.Series(0, index=tr.index)
    prev = tr.pnl.groupby(key).shift(1)
    for k in (True, False):
        g = p[prev.notna().values & ((prev > 0).values == k)]
        if len(g):
            cond.append({"key": "after a win" if k else "after a loss", "trades": len(g),
                         "net": float(g.sum()), "mean": float(g.mean()), "t": round(tstat(g), 2)})
    r["conditional"] = cond
    top = np.sort(p)[::-1]
    rest = top[10:]
    r["ex_top10"] = {"net": float(rest.sum()), "t": round(tstat(rest), 2),
                     "share_of_net_from_top10": round(float(top[:10].sum() / p.sum()), 2) if p.sum() > 0 else None}
    if n >= ROLL + 5:
        roll = [tstat(p[i - ROLL:i]) for i in range(ROLL, n + 1)]
        r["rolling"] = {"window": ROLL, "min_t": round(min(roll), 2), "max_t": round(max(roll), 2),
                        "share_below_0": round(float(np.mean(np.array(roll) < 0)), 2)}
    r["longest_underwater_days"] = underwater_days(tr) if n else 0
    return r


def _m(v: float, unit: str, d: int = 2) -> str:
    return f"{unit}{v:,.{d}f}" if unit == "$" else f"{v:,.{d}f}{unit}"


def _table(rows: list[dict], head: str, unit: str) -> list[str]:
    L = [f"| {head} | trades | net {unit} | per trade {unit} | t-stat |", "|---|---:|---:|---:|---:|"]
    for g in rows:
        L.append(f"| {g['key']} | {g['trades']} | {g['net']:,.2f} | {g['mean']:,.3f} | {g['t']} |")
    return L


def markdown(r: dict, unit: str = "$", start: int = 4) -> str:
    h = start
    L = [f"## {h}. t-stat of the trades", "",
         f"{r['trades']} trades, net {_m(r['net'], unit)}, mean {_m(r['mean'], unit, 3)} per trade. "
         f"**t-stat {r['t']}** ({r['verdict']}). Under 2 is a coin flip, over 3 means something.", ""]
    h += 1
    L += [f"## {h}. Label shuffle (random entries, same trade count)", ""]
    if "shuffle" in r:
        s = r["shuffle"]
        L.append(f"The real t-stat beats **{s['beats']:.0%}** of {s['runs']} random runs "
                 f"(random median t {s['random_median_t']}, 95th percentile {s['random_95th_t']}). "
                 "Below 95% means random entries do this often enough that the entries add nothing provable.")
    else:
        L.append("Not run (use --shuffles).")
    h += 1
    L += ["", f"## {h}. Stability: halves and years", ""] + _table(r["halves"], "half", unit) + [""]
    L += _table(r["years"], "year", unit)
    L += ["", f"Green years: **{r['years_green']} of {len(r['years'])}**."]
    h += 1
    L += ["", f"## {h}. Where the money comes from", ""]
    if "by_hour" in r:
        L += _table(r["by_hour"], "entry hour (NY)", unit) + [""]
    L += _table(r["by_weekday"], "weekday", unit)
    if "by_side" in r:
        L += [""] + _table(r["by_side"], "side", unit)
    h += 1
    L += ["", f"## {h}. Why: conditional splits", "",
          "If the edge has a reason, it should be stronger in the split the reason predicts. "
          "If every split looks the same as the total, there's no story behind it yet.", ""]
    L += _table(r["conditional"], "condition", unit)
    h += 1
    x = r["ex_top10"]
    L += ["", f"## {h}. Break it", "",
          f"- Without the 10 best trades: net {_m(x['net'], unit)}, **t-stat {x['t']}** ({verdict(x['t'])})."
          + (f" The top 10 made {x['share_of_net_from_top10']:.0%} of the net." if x["share_of_net_from_top10"] is not None else "")]
    if "rolling" in r:
        ro = r["rolling"]
        L.append(f"- Rolling t-stat over {ro['window']} trades: from {ro['min_t']} to {ro['max_t']}; "
                 f"below zero {ro['share_below_0']:.0%} of the time.")
    L.append(f"- Longest time below the last equity peak: **{r['longest_underwater_days']} days**. "
             "Could you keep it running through that?")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- helpers for the bots

def prev_day_up_map(df: pd.DataFrame) -> dict:
    """day -> was the previous session's close above the one before (intraday bars)."""
    close = df.groupby("day").close.last()
    up = close.diff() > 0
    return {d: (bool(up.iloc[i - 1]) if i >= 2 else None) for i, d in enumerate(close.index)}


def trades_frame(trades, df: pd.DataFrame | None = None) -> pd.DataFrame:
    """backtest.Trade list -> the table checks() wants."""
    tr = pd.DataFrame({"entry": [t.entry_time for t in trades], "pnl": [t.pnl for t in trades],
                       "side": [t.side for t in trades], "day": [t.day for t in trades]})
    if df is not None and len(tr):
        m = prev_day_up_map(df)
        tr["prev_up"] = tr.day.map(m)
    if len(tr):
        e = pd.to_datetime(tr.entry, utc=True)
        tr["entry"] = e.dt.tz_convert("America/New_York").dt.tz_localize(None)
    return tr


def shuffled_tstats(df, cfg, n_trades: int, runs: int) -> list[float]:
    """Random-entry runs of the options bot (same exits/costs), t-stat of each."""
    import random as _r
    from . import backtest, indicators
    from .rules import hm
    bm = indicators.bar_minutes(df)
    ok = [i for i, m in enumerate(df.mins.values) if hm(cfg.first_entry) <= m + bm <= hm(cfg.last_entry)]
    out = []
    for s in range(runs):
        rng = _r.Random(1000 + s)
        picks = sorted(rng.sample(ok, min(len(ok), max(1, n_trades))))
        tr = backtest.run(df, cfg, entries=[(i, rng.choice(["call", "put"])) for i in picks])
        out.append(tstat([t.pnl for t in tr]))
    return out
