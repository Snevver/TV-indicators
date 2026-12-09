"""Combo replay: the live combo rules (combo.py) run day by day over history, for the dashboard.

Leg 1, IBS on 5 US ETF CFDs: IBS at the close decides what is held over the next day
(buy < 0.10, drop > 0.50), each held ETF gets 1/max(held, 2) of the account.
Leg 2, Turnaround Tuesday DAX: Monday's Xetra close below its 40-day average -> hold the DAX
at 1x the account from Monday's close to Wednesday's close.
Both legs use the same account, so for a day or two it can be up to 2x invested.

Costs as in the research (research-lab/strategy-search/tt_improve.py), but rounded against us:
IBS 5 bps per side + financing at the T-bill rate (^IRX) + 1.5%/yr on what is held;
DAX 12 bps round trip (IBKR's EUR CFD fee on ~€5k + spread) + 4.5%/yr per night;
idle cash earns nothing. US ETF returns in USD terms (EUR/USD moves on the profit left out).
A decision only uses that day's bar and earlier ones.

Data: data/ibs_replay.csv.gz (time,ticker,open,high,low,close,irx; DAX from Yahoo ^GDAXI), not in git.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

ETFS = ["SPY", "QQQ", "IWM", "DIA", "MDY"]
LO, HI, SLOTS, COST_BPS, FIN_SPREAD = 0.10, 0.50, 2, 5, 0.015
TT_MA, TT_COST, TT_FIN = 40, 12e-4, 0.045
DATA = Path(__file__).resolve().parent.parent / "data" / "ibs_replay.csv.gz"


@lru_cache(maxsize=1)
def _load(path: str = str(DATA)):
    m = pd.read_csv(path, parse_dates=["time"])
    d = {t: g.set_index("time").sort_index() for t, g in m.groupby("ticker")}
    idx = d["SPY"].loc["2003-03-03":].index  # DAX history starts 2003
    px = pd.DataFrame({t: d[t].close for t in ETFS}).reindex(idx)
    rng = pd.DataFrame({t: d[t].high - d[t].low for t in ETFS}).reindex(idx)
    val = (px - pd.DataFrame({t: d[t].low for t in ETFS}).reindex(idx)) / rng.where(rng > 0)
    sig = pd.DataFrame(np.nan, index=idx, columns=ETFS)  # 1 = hold after this close
    sig[val > HI] = 0
    sig[val < LO] = 1
    sig = sig.ffill().fillna(0)
    rf = (d["SPY"].irx.reindex(idx).ffill().fillna(0) / 100 / 252)
    # just holding the S&P 500 in EUR with dividends (SPY close here is dividend-adjusted, like SXR8)
    fx = d["EURUSD"].close.reindex(idx).ffill().bfill()  # ponytail: no EUR/USD before 2005 -> flat 2003-04
    hold = d["SPY"].close.reindex(idx) / fx
    # Turnaround Tuesday DAX trades: (Monday, Wednesday, return after costs)
    c = d["DAX"].close.dropna()
    ma, dw, tt = c.rolling(TT_MA).mean(), c.index.dayofweek, []
    for i in range(TT_MA, len(c) - 2):
        if dw[i] == 0 and dw[i + 1] == 1 and dw[i + 2] == 2 and c.iloc[i] < ma.iloc[i]:
            nights = (c.index[i + 2] - c.index[i]).days
            tt.append((c.index[i], c.index[i + 2], float(c.iloc[i + 2] / c.iloc[i] - 1 - TT_COST - TT_FIN * nights / 365)))
    return px, val, sig, rf, tt, hold


def run(start: str, end: str, equity0: float = 6_000.0, path: str = str(DATA)) -> dict:
    px, val, sig, rf, tt, hold = _load(path)
    full = px.index
    sl = slice(pd.Timestamp(start), pd.Timestamp(end))
    px, val, sig, rf, hold = px.loc[sl], val.loc[sl], sig.loc[sl], rf.loc[sl], hold.loc[sl]
    if len(px) < 2:
        raise ValueError(f"pick at least two trading days between {full[0].date()} and {full[-1].date()}")
    w = sig.div(np.maximum(sig.sum(axis=1), SLOTS), axis=0)
    held = w.shift().fillna(0)                        # weights held over each day
    r = px.pct_change(fill_method=None).fillna(0)
    turn = w.diff().abs().sum(axis=1).fillna(w.abs().sum(axis=1))  # traded at each close
    daily = (held * r).sum(axis=1) - held.sum(axis=1) * (rf + FIN_SPREAD / 252) - turn * COST_BPS / 1e4
    # DAX leg: book each trade's return on the first US day on/after its Wednesday
    tt = [x for x in tt if x[0] >= px.index[0] and x[1] <= px.index[-1]]
    on = lambda t: px.index[min(px.index.searchsorted(t), len(px) - 1)]
    for mon, wed, ret in tt:
        daily[on(wed)] += ret
    eq = equity0 * (1 + daily).cumprod()
    hq = equity0 * hold / hold.iloc[0]
    # 50/50 bot + hold, back to 50/50 on the first trading day of each year
    mix, v, ep, hp = [], equity0, eq.shift().fillna(equity0), hq.shift().fillna(equity0)
    b_in = h_in = equity0 / 2; last = None
    for _, g in pd.DataFrame({"b": eq, "h": hq}).groupby(eq.index.year):
        if last is not None:  # January: money moved between the halves counts as paid in / taken out
            b_in += v / 2 - last.b; h_in += v / 2 - last.h
        part = pd.DataFrame({"b": v / 2 * g.b / ep[g.index[0]], "h": v / 2 * g.h / hp[g.index[0]], "b_in": b_in, "h_in": h_in})
        mix.append(part); last = part.iloc[-1]; v = last.b + last.h
    halves = pd.concat(mix); mx = halves.b + halves.h
    buys = {on(m): m for m, _, _ in tt}
    sells = {on(wd): (m, wd, x) for m, wd, x in tt}
    rows, trades, open_, prev, dax = [], [], {}, [], False
    for i, day in enumerate(px.index):
        now = [t for t in ETFS if sig.at[day, t] > 0]
        orders = [f"SELL {t}" for t in prev if t not in now] + [f"BUY {t}" for t in now if t not in prev]
        for t in now:
            if t not in prev:
                open_[t] = (day, px.at[day, t])
        for t in prev:
            if t not in now:
                d0, p0 = open_.pop(t)
                trades.append({"ticker": t, "entry": str(d0.date()), "exit": str(day.date()),
                               "ret": round(px.at[day, t] / p0 - 1 - 2 * COST_BPS / 1e4, 5), "days": (day - d0).days})
        if day in sells:
            m, wd, x = sells[day]
            orders.append("SELL DAX"); dax = False
            trades.append({"ticker": "DAX", "entry": str(m.date()), "exit": str(wd.date()), "ret": round(x, 5), "days": (wd - m).days})
        if day in buys:
            orders.append("BUY DAX"); dax = True
        rows.append({"day": str(day.date()), "equity": round(float(eq.iloc[i]), 2), "spy": round(float(px.at[day, "SPY"]), 2),
                     "hold": round(float(hq.iloc[i]), 2), "mix": round(float(mx.iloc[i]), 2),
                     "mix_b": round(float(halves.b.iloc[i]), 2), "mix_h": round(float(halves.h.iloc[i]), 2), "start": equity0,
                     "b_in": round(float(halves.b_in.iloc[i]), 2), "h_in": round(float(halves.h_in.iloc[i]), 2),
                     "ibs": {t: (None if pd.isna(val.at[day, t]) else round(float(val.at[day, t]), 3)) for t in ETFS},
                     "held": now + (["DAX"] if dax else []), "orders": orders})
        prev = now
    spy = px.SPY / px.SPY.iloc[0]
    yrs = max((px.index[-1] - px.index[0]).days / 365.25, 1e-9)
    tr = pd.DataFrame(trades)
    exp = held.sum(axis=1) + pd.Series([any(m < d <= wd for m, wd, _ in tt) for d in px.index], index=px.index)
    summary = {
        "start": rows[0]["day"], "end": rows[-1]["day"], "days": len(rows),
        "ret": float(eq.iloc[-1] / equity0 - 1), "cagr": float((eq.iloc[-1] / equity0) ** (1 / yrs) - 1),
        "dd": float(-(eq / eq.cummax() - 1).min()),
        "spy_ret": float(spy.iloc[-1] - 1), "spy_cagr": float(spy.iloc[-1] ** (1 / yrs) - 1),
        "spy_dd": float(-(spy / spy.cummax() - 1).min()),
        "trades": len(tr), "win_rate": float((tr.ret > 0).mean()) if len(tr) else 0.0,
        "avg_win": float(tr.ret[tr.ret > 0].mean()) if (len(tr) and (tr.ret > 0).any()) else 0.0,
        "avg_loss": float(tr.ret[tr.ret <= 0].mean()) if (len(tr) and (tr.ret <= 0).any()) else 0.0,
        "in_market": float((exp > 0).mean()), "cost_bps": COST_BPS,
    }
    for k, e in (("hold", hq), ("mix", mx)):
        summary.update({f"{k}_ret": float(e.iloc[-1] / equity0 - 1), f"{k}_cagr": float((e.iloc[-1] / equity0) ** (1 / yrs) - 1),
                        f"{k}_dd": float(-(e / e.cummax() - 1).min())})
    return {"rows": rows, "trades": trades, "summary": summary, "range": [str(full[0].date()), str(full[-1].date())]}


if __name__ == "__main__":  # self-check: 2016.. near the research combo (IBS 0.5 + TT DAX Wed: 15.7%/yr, DD 15%; ours costs a bit more)
    s = run("2016-01-01", "2030-01-01")["summary"]
    print({k: round(v, 4) if isinstance(v, float) else v for k, v in s.items()})
    assert 0.11 < s["cagr"] < 0.17 and 0.10 < s["dd"] < 0.22, s
