"""Gold Fib pullback: the research rule, copied from research-lab/strategy-search/gold_fib.py.

Rule (1h XAUUSD): a confirmed swing of at least 3x ATR(14) in the direction of the 200-hour
EMA, limit entry at the 61.8% pullback (valid 48 bars), stop beyond the swing start, target
at the 161.8% extension, close after 48 bars if neither is hit. Daily stop: no new trades
after 2 losses or -2R on the day (UTC). The maths is unchanged from the research; sim() only
also reports how and when each trade ended, whether it is still open, and the pending order.
test_goldbot.py checks this file gives the same trades as the research module.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

LEVEL, N_PIVOT, SWING_ATR, EXT, MAXH, COST_BPS = 0.618, 5, 3.0, 1.618, 48, 1.5


def atr(df, n=14):
    pc = df.close.shift()
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean().values


def signals(h1, lv=LEVEL, n=N_PIVOT, swing_atr=SWING_ATR, ext=EXT):
    """Limit-order signals (i, side, 'limit', entry, stop, None, target, None, expiry_bar).
    A pivot is only known n bars after it, so signal bar i = confirm bar + 1: no look-ahead."""
    A1 = atr(h1); C1 = h1.close.values
    e200 = h1.close.ewm(span=200, adjust=False).mean().values
    Hh, Ll = h1.high.values, h1.low.values
    piv = []
    for j in range(n, len(Hh) - n):
        if Hh[j] == Hh[j - n:j + n + 1].max(): piv.append((j + n, "H", Hh[j]))
        if Ll[j] == Ll[j - n:j + n + 1].min(): piv.append((j + n, "L", Ll[j]))
    piv.sort(); legs = []; lastH = lastL = None
    for cb, kd, p in piv:
        if kd == "H":
            if lastL is not None and C1[cb] > e200[cb] and p - lastL[1] >= swing_atr * A1[cb]: legs.append((cb, 1, lastL[1], p))
            lastH = (cb, p)
        else:
            if lastH is not None and C1[cb] < e200[cb] and lastH[1] - p >= swing_atr * A1[cb]: legs.append((cb, -1, lastH[1], p))
            lastL = (cb, p)
    return [(cb + 1, sd, "limit", b - lv * (b - a), a, None, a + ext * (b - a), None, cb + MAXH) for cb, sd, a, b in legs]


def first_fill(df, sig):
    """Bar where a limit signal fills, or a large number if it doesn't (within the data)."""
    i, side, kind, lev, *_, exp = sig
    lo = df.low.values if side > 0 else -df.high.values
    lv = lev if side > 0 else -lev
    for k in range(i, min(exp + 1, len(lo))):
        if lo[k] <= lv: return k
    return 10**12


def sim(df, sigs, cost=COST_BPS, maxh=MAXH, realtime=True):
    """Research sim. Extra columns: exit time/price/reason, open (still running at the last bar).
    Also returns the pending limit orders: a signal not filled yet whose window is still open.

    realtime=False is the research order: signals are taken oldest first, so an older order
    that fills later beats a newer one that filled sooner. That can't be traded live (you
    don't know yet that the older one will fill). realtime=True takes whichever working order
    fills first, which is what the live bot does. test_goldbot.py measures the difference."""
    O, H, L, C = (df[k].values for k in ("open", "high", "low", "close"))
    t = df.index; out = []; busy = -1; pending = []
    key = (lambda s: (first_fill(df, s), s[0])) if realtime else (lambda s: s[0])
    for sig in sorted(sigs, key=key):
        i, side, kind, lev, sa, sd, ta, rm, exp = sig
        if i <= busy: continue
        if i >= len(C):
            pending.append(sig); continue
        if side > 0: o, h, l, c = O, H, L, C
        else: o, h, l, c = -O, -L, -H, -C; lev = -lev if lev is not None else None; sa = -sa if sa is not None else None; ta = -ta if ta is not None else None
        j, px = None, None
        for k in range(i, min(exp + 1, len(c))):
            if kind == "mkt": j, px = k, o[k]; break
            if kind == "limit" and l[k] <= lev: j, px = k, min(o[k], lev); break
            if kind == "stop" and h[k] >= lev: j, px = k, max(o[k], lev); break
        if j is None:
            if exp >= len(c): pending.append(sig)
            continue
        stop = sa if sa is not None else px - sd
        if not stop < px: continue
        risk = px - stop
        tgt = ta if ta is not None else px + rm * risk
        if not tgt > px: continue
        res = None; why = "time"
        for k in range(j, min(j + maxh, len(c))):
            if l[k] <= stop: res = (min(o[k], stop) if k > j else stop); why = "stop"; break
            if k > j and h[k] >= tgt: res = max(o[k], tgt) if o[k] > tgt else tgt; why = "target"; break
        still = res is None and j + maxh > len(c)
        if res is None: k = min(j + maxh, len(c)) - 1; res = c[k]
        r = (res - px) / risk - 2 * cost / 1e4 * abs(px) / risk
        out.append((t[j], side, r, risk / abs(px), (tgt - px) / risk, j,
                    side * px, side * stop, side * tgt, t[k], side * res, "open" if still else why, still, t[min(i, len(t) - 1)]))
        busy = k
        if still: pending = []; break
    cols = ["entry", "side", "pnl", "risk", "rmult", "bar", "entry_px", "stop", "target", "exit", "exit_px", "reason", "open", "signal"]
    return pd.DataFrame(out, columns=cols), [p for p in pending if p[0] > busy]


def limit(tr):
    """Daily stop from the research: skip trades after 2 losses or -2R that day (UTC, by entry)."""
    keep = []
    for _, g in tr.groupby(tr.entry.dt.date):
        losses, r, n = 0, 0.0, 0
        for i, x in g.iterrows():
            if losses >= 2 or r <= -2: continue
            keep.append(i); r += x.pnl; losses += x.pnl < 0
    return tr.loc[keep]


def day_stopped(closed: pd.DataFrame, day) -> bool:
    g = closed[closed.entry.dt.date == day]
    return bool((g.pnl < 0).sum() >= 2 or g.pnl.sum() <= -2)
