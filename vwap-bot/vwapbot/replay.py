"""Replay of Sven's real plan, day by day over history, for the dashboard (SIMULATED).

Tuesday Tom (bot half), the live rules in combo.py:
  IBS on 5 US ETF CFDs: buy when IBS < 0.10 and the 20-day average (high - low) / close >= 1%,
  sell when IBS > 0.50 or on the 5th day held; 2 fixed slots of 75% of Tom's money each, lowest IBS first; Turnaround Tuesday DAX: Monday's close below its 40-day average -> Tom's whole
  money in the DAX from Monday's close to Wednesday's close.
Steady Eddie (hold half): the S&P 500 in euros with dividends (like SXR8), whole shares only,
  so new money waits in cash until a share fits.
Plan: €3,000 each at the start, €50 each on the first trading day of every month, and both
  halves back to 50/50 on the first trading day of every year.
Comparison lines, same deposits (€6,000 + €100 a month): 100% Tom and 100% Eddie.

Costs in euros at the real account size (IBKR, Dec 2026):
  US ETF CFD: $1 minimum per order + 1 bp spread, financing T-bill rate (^IRX) + 1.5%/yr on what is held;
  DAX (EXS1 CFD): €3 per order + 2 bps spread, 4.5%/yr per night;
  SXR8: €3 per purchase. Idle cash earns nothing. A decision only uses that day's bar and earlier ones.
Fees are real euros on the real (growing) book, so their drag shrinks as the book grows. The research
(tom_new_robust.py) charges them as if the book stays €3,000 forever: same returns otherwise, ~4-5%/yr lower.

Data: data/ibs_replay.csv.gz (time,ticker,open,high,low,close,irx; DAX = Yahoo ^GDAXI, EURUSD), not in git.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

ETFS = ["SPY", "QQQ", "IWM", "DIA", "MDY"]
LO, HI, SLOTS, SPREAD_BPS, FIN_SPREAD, RMIN, MAXDAYS = 0.10, 0.50, 2, 1, 0.015, 0.01, 5
US_FEE_USD, DAX_FEE, DAX_SPREAD, TT_MA, TT_FIN, ETF_FEE = 1.0, 3.0, 2e-4, 40, 0.045, 3.0
START, TOPUP = 3000.0, 50.0  # per half
SXR8_NOW = 723.0             # today's SXR8 price, to scale the S&P index into share prices
DATA = Path(__file__).resolve().parent.parent / "data" / "ibs_replay.csv.gz"


@lru_cache(maxsize=1)
def _load(path: str = str(DATA)):
    m = pd.read_csv(path, parse_dates=["time"])
    d = {t: g.set_index("time").sort_index() for t, g in m.groupby("ticker")}
    idx = d["SPY"].loc["2003-03-03":].index  # DAX history starts 2003
    px = pd.DataFrame({t: d[t].close for t in ETFS}).reindex(idx)
    rng = pd.DataFrame({t: d[t].high - d[t].low for t in ETFS}).reindex(idx)
    val = (px - pd.DataFrame({t: d[t].low for t in ETFS}).reindex(idx)) / rng.where(rng > 0)
    r20 = pd.DataFrame({t: ((d[t].high - d[t].low) / d[t].close).rolling(20).mean() for t in ETFS}).reindex(idx)
    sig = pd.DataFrame(0.0, index=idx, columns=ETFS)  # weight held after this close (0 or 0.75), same rules as combo.decide
    age, v, rr = {}, val.to_numpy(), r20.to_numpy()
    for i in range(len(idx)):
        for j in list(age):
            age[j] += 1
            if v[i, j] > HI or age[j] >= MAXDAYS:
                age.pop(j); sig.iat[i, j] = -1  # sold today: no buy-back
        for j in sorted((j for j in range(len(ETFS)) if j not in age and sig.iat[i, j] == 0 and v[i, j] < LO and rr[i, j] >= RMIN), key=lambda j: v[i, j]):
            if len(age) < SLOTS:
                age[j] = 0
        sig.iloc[i] = 0.0
        for j in age:
            sig.iat[i, j] = 0.75
    rf = (d["SPY"].irx.reindex(idx).ffill().fillna(0) / 100 / 252)
    fx = d["EURUSD"].close.reindex(idx).ffill().bfill()  # ponytail: no EUR/USD before 2005 -> flat 2003-04
    hold = d["SPY"].close.reindex(idx) / fx               # SPY close here is dividend-adjusted, like SXR8
    c = d["DAX"].close.dropna()
    ma, dw, tt = c.rolling(TT_MA).mean(), c.index.dayofweek, []
    for i in range(TT_MA, len(c) - 2):  # (Monday, Wednesday, return after financing; fees are added in euros)
        if dw[i] == 0 and dw[i + 1] == 1 and dw[i + 2] == 2 and c.iloc[i] < ma.iloc[i]:
            nights = (c.index[i + 2] - c.index[i]).days
            tt.append((c.index[i], c.index[i + 2], float(c.iloc[i + 2] / c.iloc[i] - 1 - TT_FIN * nights / 365)))
    return px, val, sig, rf, fx, hold, tt


def xirr(flows: list[tuple[pd.Timestamp, float]]) -> float:
    """Yearly money-weighted return; flows: (day, amount), money in negative, final value positive."""
    t0 = flows[0][0]
    f = lambda r: sum(a / (1 + r) ** ((d - t0).days / 365.25) for d, a in flows)
    lo, hi = -0.99, 10.0
    for _ in range(200):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) > 0 else (lo, mid)
    return (lo + hi) / 2


def run(start: str, end: str, path: str = str(DATA), start_eur: float = 2 * START, monthly: float = 2 * TOPUP) -> dict:
    """start_eur / monthly: totals, split 50/50 between Tom and Eddie (fees stay fixed per order)."""
    px, val, sig, rf, fx, hold, tt = _load(path)
    full = px.index
    sl = slice(pd.Timestamp(start), pd.Timestamp(end))
    px, val, sig, rf, fx, hold = (x.loc[sl] for x in (px, val, sig, rf, fx, hold))
    if len(px) < 2:
        raise ValueError(f"pick at least two trading days between {full[0].date()} and {full[-1].date()}")
    days = px.index
    w = sig
    held = w.shift().fillna(0)
    r = px.pct_change(fill_method=None).fillna(0)
    turn = w.diff().abs().sum(axis=1).fillna(w.abs().sum(axis=1))
    n_orders = (w.diff().fillna(w) != 0).sum(axis=1)
    gross = (held * r).sum(axis=1) - held.sum(axis=1) * (rf + FIN_SPREAD / 252) - turn * SPREAD_BPS / 1e4
    fee_us = n_orders * US_FEE_USD / fx                            # euros per day
    tt = [x for x in tt if x[0] >= days[0] and x[1] <= days[-1]]
    on = lambda t: days[min(days.searchsorted(t), len(days) - 1)]
    tt_on = {on(wd): ret for _, wd, ret in tt}
    eddie_px = hold / hold.iloc[-1] * SXR8_NOW if days[-1] == full[-1] else hold / _load(path)[5].iloc[-1] * SXR8_NOW
    month = pd.Series(days.to_period("M"), index=days)
    new_month = (month != month.shift()).to_numpy().copy()
    new_month[0] = False
    new_year = np.r_[False, days.year[1:] != days.year[:-1]]
    new_year[0] = False

    def sim(b0, h0, db, dh, rebal):
        B, cash, q, b_in, h_in, dep = b0, h0, 0, b0, h0, b0 + h0
        out = []
        for i, day in enumerate(days):
            p = eddie_px.iloc[i]
            if i:
                B *= 1 + gross.iloc[i]
                B -= fee_us.iloc[i] if B > 0 else 0
                if day in tt_on and B > 0:
                    B = B * (1 + tt_on[day] - 2 * DAX_SPREAD) - 2 * DAX_FEE
            if new_month[i]:
                B += db; cash += dh; b_in += db; h_in += dh; dep += db + dh
            if rebal and new_year[i]:
                tot = B + cash + q * p
                move = tot / 2 - (cash + q * p)
                B -= move; cash += move; b_in -= move; h_in += move
                if cash < 0:  # sell whole shares to give Tom his half
                    k = int(np.ceil(-cash / p)); q -= k; cash += k * p - ETF_FEE
            if cash >= p + ETF_FEE:
                k = int((cash - ETF_FEE) // p); q += k; cash -= k * p + ETF_FEE
            out.append((B, cash + q * p, b_in, h_in, dep))
        return pd.DataFrame(out, index=days, columns=["b", "h", "b_in", "h_in", "dep"])

    mix = sim(start_eur / 2, start_eur / 2, monthly / 2, monthly / 2, True)
    tom = sim(start_eur, 0, monthly, 0, False)
    eddie = sim(0, start_eur, 0, monthly, False)
    V = {"mix": mix.b + mix.h, "bot": tom.b, "hold": eddie.h}
    dep = mix.dep

    buys = {on(m): m for m, _, _ in tt}
    sells = {on(wd): (m, wd, x) for m, wd, x in tt}
    rows, trades, open_, prev, dax = [], [], {}, [], False
    for i, day in enumerate(days):
        now = [t for t in ETFS if sig.at[day, t] > 0]
        orders = [f"SELL {t}" for t in prev if t not in now] + [f"BUY {t}" for t in now if t not in prev]
        for t in now:
            if t not in prev:
                open_[t] = (day, px.at[day, t])
        for t in prev:
            if t not in now:
                d0, p0 = open_.pop(t)
                trades.append({"ticker": t, "entry": str(d0.date()), "exit": str(day.date()),
                               "ret": round(px.at[day, t] / p0 - 1 - 2 * SPREAD_BPS / 1e4, 5), "days": (day - d0).days})
        if day in sells:
            m, wd, x = sells[day]
            orders.append("SELL DAX"); dax = False
            trades.append({"ticker": "DAX", "entry": str(m.date()), "exit": str(wd.date()), "ret": round(x - 2 * DAX_SPREAD, 5), "days": (wd - m).days})
        if day in buys:
            orders.append("BUY DAX"); dax = True
        if new_month[i]:
            orders.append(f"TOP-UP €{monthly / 2:,.0f} + €{monthly / 2:,.0f}")
        rows.append({"day": str(day.date()), "equity": round(float(V["bot"].iloc[i]), 2), "spy": round(float(px.at[day, "SPY"]), 2),
                     "hold": round(float(V["hold"].iloc[i]), 2), "mix": round(float(V["mix"].iloc[i]), 2),
                     "mix_b": round(float(mix.b.iloc[i]), 2), "mix_h": round(float(mix.h.iloc[i]), 2), "start": float(dep.iloc[i]),
                     "b_in": round(float(mix.b_in.iloc[i]), 2), "h_in": round(float(mix.h_in.iloc[i]), 2),
                     "ibs": {t: (None if pd.isna(val.at[day, t]) else round(float(val.at[day, t]), 3)) for t in ETFS},
                     "held": now + (["DAX"] if dax else []), "orders": orders})
        prev = now

    tr = pd.DataFrame(trades)
    added = dep.diff().fillna(0)
    summary = {"start": rows[0]["day"], "end": rows[-1]["day"], "days": len(rows), "put_in": float(dep.iloc[-1]),
               "trades": len(tr), "win_rate": float((tr.ret > 0).mean()) if len(tr) else 0.0,
               "avg_win": float(tr.ret[tr.ret > 0].mean()) if (len(tr) and (tr.ret > 0).any()) else 0.0,
               "avg_loss": float(tr.ret[tr.ret <= 0].mean()) if (len(tr) and (tr.ret <= 0).any()) else 0.0,
               "in_market": float(((held.sum(axis=1) > 0) | pd.Series([any(m < d <= wd for m, wd, _ in tt) for d in days], index=days)).mean())}
    years = {}
    for k, v in V.items():
        twr = ((v - added) / v.shift() - 1).fillna(0)   # daily return without the deposits
        idx = (1 + twr).cumprod()
        flows = [(days[0], -float(dep.iloc[0]))] + [(d, -float(a)) for d, a in added.items() if a] + [(days[-1], float(v.iloc[-1]))]
        p = "" if k == "bot" else k + "_"
        summary.update({f"{p}final": float(v.iloc[-1]), f"{p}ret": float(v.iloc[-1] / dep.iloc[-1] - 1),
                        f"{p}cagr": float(idx.iloc[-1] ** (252 / len(idx)) - 1), f"{p}xirr": xirr(flows), f"{p}dd": float(-(idx / idx.cummax() - 1).min())})
        years[k] = ((1 + twr).groupby(days.year).prod() - 1).round(4)
    summary["years"] = [{"year": int(y), "mix": float(years["mix"][y]), "bot": float(years["bot"][y]), "hold": float(years["hold"][y])}
                        for y in years["mix"].index]
    return {"rows": rows, "trades": trades, "summary": summary, "range": [str(full[0].date()), str(full[-1].date())]}


if __name__ == "__main__":  # self-checks
    s = run("2016-01-01", "2030-01-01")["summary"]
    print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in s.items() if k != "years"})
    for y in s["years"]:
        print(y["year"], f"50/50 {y['mix']:+.1%}  Tom {y['bot']:+.1%}  Eddie {y['hold']:+.1%}")
    assert abs(s["put_in"] - (6000 + 100 * 131)) < 1, s["put_in"]  # Feb 2016 .. Dec 2026 = 131 top-ups
    assert 0.08 < s["mix_cagr"] < 0.25 and s["mix_dd"] < s["hold_dd"], s
    assert abs(xirr([(pd.Timestamp("2020-01-01"), -100), (pd.Timestamp("2021-01-01"), 110)]) - 0.0998) < 0.001
    small, big = (run("2016-01-01", "2030-01-01", start_eur=e, monthly=0)["summary"] for e in (1000, 20000))
    assert small["put_in"] == 1000 and small["cagr"] < big["cagr"]  # fixed fees per order hurt a small book more
