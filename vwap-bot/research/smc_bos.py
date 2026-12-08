#!/usr/bin/env python3
"""Backtest of the 'TradingNoir bot' reel (XAUUSD, 4H bias + 5m double break of structure).

What the reel shows (stills only, no audio):
  Higher timeframe (4H): read the bias (trend line, higher highs/lows = BULLISH),
    mark liquidity and unfilled fair value gaps.
  Lower timeframe (M5), it waits for:
    1. BOS 1: a close through the last swing high (bullish case);
    2. mitigation: price comes back into that first leg (below the BOS 1 level);
    3. BOS 2: a close above the high of the first leg.  Only then: entry.
  Stop under the mitigation low = -1R. Target shown at +2.5R; some winners +5R/+6R.
  "AI + GEX data picks the exact moment": not shown, not reproducible, left out.

Everything the reel doesn't give a number for is a setting here (swing size, bias
method, FVG filter, target, setup timeout). Short side is the mirror image.

Usage
  research/smc_bos.py FILE [FILE ...]   one CSV per instrument, columns time,open,high,low,close
                                        (optionally ticker); any bar size <= 5m, resampled to 5m
  research/smc_bos.py --download GLD,SLV,SPY,QQQ,IWM --start 2021-01-01   (Alpaca, needs keys)
Options: --ltf 5 --cost-bps 1.0 --holdout 0.3 --grid (all variants, every one counted as a trial)
Writes state/smc-report.md.
"""
from __future__ import annotations

import argparse
import itertools
import os
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from vwapbot import edge  # noqa: E402
from vwapbot.validate import monte_carlo  # noqa: E402


@dataclass(frozen=True)
class P:
    swing: int = 3            # pivot = highest/lowest of swing bars each side (LTF)
    htf_swing: int = 2        # same on the 4H bars
    bias: str = "structure"   # structure (HH+HL / LH+LL on 4H) | ema (4H close vs EMA50) | none
    fvg: bool = False         # mitigation must touch an unfilled 4H fair value gap in the bias direction
    target_r: float = 2.5
    timeout: int = 48         # LTF bars a setup may take from BOS 1 to BOS 2
    min_risk_bps: float = 5.0 # skip setups whose stop is closer than this (noise)
    max_hold: int = 288       # LTF bars (24h at 5m)
    session_flat: bool = True # stock/ETF data: flat at the session end, no overnight


def load(path: str) -> dict[str, pd.DataFrame]:
    d = pd.read_csv(path)
    d.columns = [c.lower() for c in d.columns]
    tcol = next(c for c in ("time", "timestamp", "date", "datetime") if c in d.columns)
    tv = d.pop(tcol)
    d["time"] = pd.to_datetime(tv, unit="ms", utc=True) if pd.api.types.is_numeric_dtype(tv) else pd.to_datetime(tv, utc=True)
    if "ticker" not in d:
        import re
        d["ticker"] = re.split(r"[._-]", Path(path).name)[0].upper()
    return {tk: g.set_index("time")[["open", "high", "low", "close"]].sort_index()
            for tk, g in d.groupby("ticker")}


def resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    return df.resample(rule, label="right", closed="right").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()


def pivots(h, l, n):
    """Confirmed swing highs/lows: value and the bar index at which they become known."""
    sh, sl = np.full(len(h), np.nan), np.full(len(h), np.nan)
    for j in range(n, len(h) - n):
        if h[j] == h[j - n:j + n + 1].max():
            sh[j + n] = h[j]
        if l[j] == l[j - n:j + n + 1].min():
            sl[j + n] = l[j]
    return sh, sl


def htf_context(ltf: pd.DataFrame, p: P) -> pd.DataFrame:
    """Per LTF bar: bias (+1/-1/0) and the open 4H FVGs, from completed 4H bars only."""
    h4 = resample(ltf, "4h")
    H, L, C = h4.high.values, h4.low.values, h4.close.values
    bias = np.zeros(len(h4))
    if p.bias == "ema":
        e = h4.close.ewm(span=50, adjust=False).mean().values
        bias = np.where(C > e, 1, -1)
    elif p.bias == "structure":
        sh, sl = pivots(H, L, p.htf_swing)
        highs, lows, b = [], [], 0
        for i in range(len(h4)):
            if not np.isnan(sh[i]): highs.append(sh[i])
            if not np.isnan(sl[i]): lows.append(sl[i])
            if len(highs) >= 2 and len(lows) >= 2:
                if highs[-1] > highs[-2] and lows[-1] > lows[-2]: b = 1
                elif highs[-1] < highs[-2] and lows[-1] < lows[-2]: b = -1
            bias[i] = b
    # unfilled FVGs as (lo, hi) lists, known at the close of bar i
    bull, bear, gaps_b, gaps_s = [], [], [], []
    for i in range(len(h4)):
        if i >= 2 and L[i] > H[i - 2]: bull.append([H[i - 2], L[i]])
        if i >= 2 and H[i] < L[i - 2]: bear.append([H[i], L[i - 2]])
        bull = [g for g in bull if L[i] > g[0]]     # filled once price trades through the bottom
        bear = [g for g in bear if H[i] < g[1]]
        gaps_b.append(tuple(map(tuple, bull[-5:]))); gaps_s.append(tuple(map(tuple, bear[-5:])))
    ctx = pd.DataFrame({"bias": bias, "gb": gaps_b, "gs": gaps_s}, index=h4.index)
    return ctx.reindex(ltf.index, method="ffill").fillna({"bias": 0})  # 4H bar labelled by its close


def _in_gap(price, gaps) -> bool:
    return isinstance(gaps, tuple) and any(lo <= price <= hi for lo, hi in gaps)


def backtest(ltf: pd.DataFrame, p: P, cost_bps: float, entries=None, ctx=None) -> pd.DataFrame:
    """Trades in R. entries: optional list of (bar, side, stop) to replay random entries."""
    o, h, l, c = (ltf[k].values for k in ("open", "high", "low", "close"))
    t = ltf.index
    day = t.tz_convert("America/New_York").date if p.session_flat else None
    last_bar_of_day = np.r_[day[1:] != day[:-1], True] if p.session_flat else np.zeros(len(t), bool)
    ctx = htf_context(ltf, p) if ctx is None and entries is None else ctx
    sh, sl = pivots(h, l, p.swing)
    trades, pos = [], None
    st = {1: None, -1: None}   # per side: dict(state, level, leg_lo, leg_hi, mit, start)
    last_sh = last_sl = np.nan
    want = {}
    if entries is not None:
        for b, s, stop in entries: want[b] = (s, stop)
    for i in range(len(t) - 1):
        if not np.isnan(sh[i]): last_sh = sh[i]
        if not np.isnan(sl[i]): last_sl = sl[i]
        # manage open position on bar i
        if pos is not None:
            s, ent, stop, tgt, b0 = pos
            hit_stop = (l[i] <= stop) if s == 1 else (h[i] >= stop)
            hit_tgt = (h[i] >= tgt) if s == 1 else (l[i] <= tgt)
            px = None
            if hit_stop: px, why = stop, "stop"
            elif hit_tgt: px, why = tgt, "target"
            elif last_bar_of_day[i] or i - b0 >= p.max_hold: px, why = c[i], "time"
            if px is not None:
                risk = abs(ent - stop)
                r = s * (px - ent) / risk - 2 * cost_bps / 1e4 * ent / risk
                trades.append({"entry": t[b0], "exit": t[i], "side": "long" if s == 1 else "short",
                               "pnl": r, "why": why, "risk_bps": risk / ent * 1e4, "bar": b0})
                pos = None
        signal = None
        if entries is not None:
            if pos is None and i in want:
                signal = want[i]
        else:
            b = ctx.bias.iat[i]
            for s in (1, -1):
                x = st[s]
                if p.bias != "none" and b != s:
                    st[s] = None; continue
                if x is None:
                    lvl = last_sh if s == 1 else last_sl
                    if not np.isnan(lvl) and s * (c[i] - lvl) > 0:   # BOS 1
                        leg_lo = last_sl if s == 1 else last_sh
                        if not np.isnan(leg_lo) and s * (lvl - leg_lo) > 0:
                            st[s] = {"state": 1, "level": lvl, "leg_lo": leg_lo,
                                     "leg_hi": h[i] if s == 1 else l[i], "start": i, "mit": None}
                            # this swing is used
                            if s == 1: last_sh = np.nan
                            else: last_sl = np.nan
                    continue
                if i - x["start"] > p.timeout or s * (( l[i] if s == 1 else h[i]) - x["leg_lo"]) < 0:
                    st[s] = None; continue                            # expired or first leg broken
                far = l[i] if s == 1 else h[i]
                if x["state"] == 1:
                    x["leg_hi"] = max(x["leg_hi"], h[i]) if s == 1 else min(x["leg_hi"], l[i])
                    if s * (far - x["level"]) <= 0:                   # back into the first leg
                        if p.fvg and not _in_gap(far, ctx.gb.iat[i] if s == 1 else ctx.gs.iat[i]):
                            continue
                        x["state"], x["mit"] = 2, far
                elif x["state"] == 2:
                    x["mit"] = min(x["mit"], l[i]) if s == 1 else max(x["mit"], h[i])
                    if s * (c[i] - x["leg_hi"]) > 0:                  # BOS 2
                        if pos is None and signal is None:
                            signal = (s, x["mit"])
                        st[s] = None
        if signal is not None and pos is None:
            s, stop = signal
            ent = o[i + 1]
            if s * (ent - stop) > ent * p.min_risk_bps / 1e4 and not last_bar_of_day[i]:
                risk = abs(ent - stop)
                pos = (s, ent, stop, ent + s * p.target_r * risk, i + 1)
    return pd.DataFrame(trades)


def random_entries(ltf, real: pd.DataFrame, p: P, cost_bps: float, runs: int, seed=0):
    """Same number of trades, same stop distances (in bps) and side mix, random bars."""
    rng = np.random.default_rng(seed)
    o = ltf.open.values
    ok = np.arange(1, len(ltf) - 2)
    out = []
    for _ in range(runs):
        bars = np.sort(rng.choice(ok, size=len(real), replace=False))
        ent = []
        for b, (_, tr) in zip(bars, real.sample(frac=1, random_state=int(rng.integers(1e9))).iterrows()):
            s = 1 if tr.side == "long" else -1
            ent.append((b - 1, s, o[b] * (1 - s * tr.risk_bps / 1e4)))
        rt = backtest(ltf, p, cost_bps, entries=ent)
        out.append(rt.pnl.values)
    return out


def stats(tr: pd.DataFrame) -> dict:
    if tr.empty:
        return {"trades": 0, "net_R": 0.0, "per_trade_R": 0.0, "win_rate": 0.0, "t": 0.0}
    return {"trades": len(tr), "net_R": round(tr.pnl.sum(), 1), "per_trade_R": round(tr.pnl.mean(), 3),
            "win_rate": round((tr.pnl > 0).mean(), 3), "t": round(edge.tstat(tr.pnl), 2)}


GRID = {"swing": [2, 3, 5], "bias": ["structure", "ema", "none"], "fvg": [False, True],
        "target_r": [1.5, 2.5, 4.0]}


def variants(full: bool) -> list[P]:
    if not full:
        return [P()]
    return [P(**dict(zip(GRID, v))) for v in itertools.product(*GRID.values())]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*")
    ap.add_argument("--download"); ap.add_argument("--start", default="2021-01-01"); ap.add_argument("--end")
    ap.add_argument("--ltf", type=int, default=5)
    ap.add_argument("--cost-bps", type=float, default=1.0)
    ap.add_argument("--holdout", type=float, default=0.3)
    ap.add_argument("--grid", action="store_true")
    ap.add_argument("--shuffles", type=int, default=100)
    ap.add_argument("--no-session-flat", action="store_true", help="for 24h markets (XAUUSD, crypto)")
    a = ap.parse_args()
    if a.download:
        from vwapbot import data
        end = a.end or pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d")
        for sym in a.download.split(","):
            out = HERE / "data" / f"{sym.lower()}_1m.csv.gz"
            df = data.download_history(sym, a.start, end, out)
            a.files.append(str(out))
            print(f"{sym}: {len(df):,} bars -> {out}")
    books = {}
    for f in a.files:
        books.update(load(f))
    if not books:
        raise SystemExit("no data")
    vs = variants(a.grid)
    rows, trials = [], 0
    store = {}
    for tk, raw in books.items():
        ltf = resample(raw, f"{a.ltf}min")
        if a.ltf <= 15 and not a.no_session_flat and tk not in ("XAUUSD", "BTCUSD", "ETHUSD"):
            ny = ltf.index.tz_convert("America/New_York")
            mins = ny.hour * 60 + ny.minute
            ltf = ltf[(mins > 9 * 60 + 30) & (mins <= 16 * 60)]
        cut = ltf.index[int(len(ltf) * (1 - a.holdout))]
        for p in vs:
            if a.no_session_flat or tk in ("XAUUSD", "BTCUSD", "ETHUSD"):
                p = replace(p, session_flat=False)
            trials += 1
            tr = backtest(ltf, p, a.cost_bps)
            ins = tr[tr.entry < cut] if len(tr) else tr
            oos = tr[tr.entry >= cut] if len(tr) else tr
            tr3 = backtest(ltf, p, a.cost_bps * 3)
            rows.append({"ticker": tk, **{k: getattr(p, k) for k in GRID}, "is": stats(ins), "oos": stats(oos),
                         "oos_costx3_R": round(tr3[tr3.entry >= cut].pnl.mean(), 3) if len(tr3) else 0.0})
            store[(tk, p)] = (ltf, tr, cut)
    rows.sort(key=lambda r: -r["is"]["t"])
    L = [f"# TradingNoir double-BOS backtest", "",
         f"{trials} trials ({len(books)} instruments x {len(vs)} variants), LTF {a.ltf}m, HTF 4H, "
         f"cost {a.cost_bps} bps each side, last {a.holdout:.0%} of each history held out. "
         "Ranked by in-sample t-stat; every row counted.", "",
         "| # | ticker | swing | bias | fvg | target R | IS trades | IS R/trade | IS win | IS t | OOS trades | OOS R/trade | OOS win | OOS t | OOS R/trade costs x3 |",
         "|---:|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for n, r in enumerate(rows, 1):
        i, o = r["is"], r["oos"]
        L.append(f"| {n} | {r['ticker']} | {r['swing']} | {r['bias']} | {r['fvg']} | {r['target_r']} | {i['trades']} | "
                 f"{i['per_trade_R']} | {i['win_rate']:.0%} | {i['t']} | {o['trades']} | {o['per_trade_R']} | "
                 f"{o['win_rate']:.0%} | {o['t']} | {r['oos_costx3_R']} |")
    # walk-forward per instrument: each year, re-pick the variant with the best t-stat on
    # all earlier years, then trade it that year. Only with --grid.
    if a.grid:
        L += ["", "# Walk-forward (re-pick the best variant on all earlier years, trade the next year)", "",
              "| ticker | year | picked (swing/bias/fvg/target) | trades | R/trade | t |", "|---|---|---|---:|---:|---:|"]
        for tk in books:
            ks = [k for k in store if k[0] == tk]
            yrs = sorted({e.year for k in ks for e in store[k][1].entry} if any(len(store[k][1]) for k in ks) else [])
            allo = []
            for y in yrs[1:]:
                def is_t(k):
                    tr = store[k][1]
                    return edge.tstat(tr[tr.entry.dt.year < y].pnl) if len(tr) else 0.0
                k = max(ks, key=is_t)
                tr = store[k][1]
                o = tr[tr.entry.dt.year == y] if len(tr) else tr
                allo.append(o)
                L.append(f"| {tk} | {y} | {k[1].swing}/{k[1].bias}/{k[1].fvg}/{k[1].target_r} | {len(o)} | "
                         f"{o.pnl.mean() if len(o) else 0:.3f} | {edge.tstat(o.pnl) if len(o) else 0:.2f} |")
            if allo:
                st_ = stats(pd.concat(allo))
                L.append(f"| **{tk} stitched** | | | {st_['trades']} | {st_['per_trade_R']} | **{st_['t']}** |")
    # full checks on the reel's own settings (first variant = defaults) for each instrument
    for tk in books:
        key = next(k for k in store if k[0] == tk and (not a.grid or (k[1].swing, k[1].bias, k[1].fvg, k[1].target_r) == (3, "structure", False, 2.5)))
        ltf, tr, cut = store[key]
        L += ["", f"# {tk}: the reel's settings (swing 3, 4H structure bias, target 2.5R)", ""]
        if len(tr) < 20:
            L.append(f"Only {len(tr)} trades: too few to judge."); continue
        L.append(f"Exits: {tr.why.value_counts().to_dict()}. Win rate {(tr.pnl > 0).mean():.0%} "
                 f"(the reel claims 75%; at a 2.5R target you'd need only ~29% to break even).")
        mc = monte_carlo([type("T", (), {"pnl": x})() for x in tr.pnl])
        L.append(f"Monte Carlo: backtest max drawdown {mc['backtest_max_dd']:.1f}R, worst 5% of orders {mc['worst_5pct_dd']:.1f}R.")
        sh = None
        if a.shuffles:
            sh = [edge.tstat(x) for x in random_entries(ltf, tr, key[1], a.cost_bps, a.shuffles)]
        L.append(edge.markdown(edge.checks(tr[["entry", "pnl", "side"]].assign(
            entry=tr.entry.dt.tz_convert("America/New_York").dt.tz_localize(None)), sh), "R", start=1))
    out = Path(os.environ.get("VWAPBOT_STATE", HERE / "state")) / "smc-report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L) + "\n")
    print("\n".join(L))
    print(f"\nsaved to {out}")


if __name__ == "__main__":
    main()
