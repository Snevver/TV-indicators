"""IBS on 5 US index ETFs, paper only, on its own Alpaca paper account (IBS_ALPACA_* keys).

The best variant from the research, fixed and not tuned here:
  IBS = (price - day low) / (day high - day low), per ETF
  not held and IBS < 0.10  -> hold it
  held and IBS > 0.80      -> drop it
  each held ETF gets 1/max(held, 3) of the account; the rest sits in SGOV (T-bills).
  No leverage.
Decided once a day 10 minutes before the close (15:50 New York time) from the live
price and traded with market orders (the research found the 15:50 reading matches
the closing one almost always).

Each trading day it appends one row to state/ibs.json (equity, SPY price, holdings,
orders), which the dashboard uses for its card and the hold-SPY comparison.
"""
from __future__ import annotations

import json
import math
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

from .data import NY
from .paper import PAPER_URL, Alpaca

ETFS = ["SPY", "QQQ", "IWM", "DIA", "MDY"]
TBILL = "SGOV"
LO, HI, SLOTS = 0.10, 0.80, 3


def ibs(high: float, low: float, price: float) -> float:
    return 0.5 if high <= low else (price - low) / (high - low)


def decide(value: float, holding: bool) -> bool:
    """True = hold it after today's close."""
    return value < LO if not holding else value <= HI


def targets(held: list[str], equity: float, px: dict[str, float]) -> dict[str, int]:
    """Whole shares per symbol: 1/max(n, 3) of equity per held ETF, the rest in T-bills."""
    w = 1 / max(len(held), SLOTS)
    t = {s: math.floor(equity * w * 0.99 / px[s]) if s in held else 0 for s in ETFS}
    rest = equity - sum(t[s] * px[s] for s in ETFS)
    t[TBILL] = max(0, math.floor(rest * 0.98 / px[TBILL]))  # ponytail: 2% cash buffer so fills never bounce
    return t


def step(api: Alpaca, log: Path) -> dict:
    today = pd.Timestamp.now(tz=NY).date()
    pos = {p["symbol"]: int(float(p["qty"])) for p in api._req("GET", PAPER_URL, "/v2/positions")}
    px, val, held = {}, {}, []
    for s in ETFS + [TBILL]:
        df = api.bars_today(s, days_back=4)
        px[s] = float(df.close.iloc[-1])
        if s in ETFS:
            d = df[df.index.date == today]
            val[s] = round(ibs(float(d.high.max()), float(d.low.min()), px[s]), 3)
            if decide(val[s], pos.get(s, 0) > 0):
                held.append(s)
    equity = float(api.account()["equity"])
    want = targets(held, equity, px)
    before = sorted(s for s in ETFS if pos.get(s, 0) > 0)
    # ponytail: trade only when the held set changes or cash sits idle; drift between ETFs is left alone
    if before != sorted(held) or float(api.account()["cash"]) > 0.05 * equity:
        diff = {s: want[s] - pos.get(s, 0) for s in want}
        orders = []
        for s, d in sorted(diff.items(), key=lambda kv: kv[1]):  # sells first, so buys have the cash
            if d:
                api.market(s, abs(d), "sell" if d < 0 else "buy")
                orders.append(f"{'SELL' if d < 0 else 'BUY'} {abs(d)} {s}")
    else:
        orders = []
    acct = api.account()
    pos = {p["symbol"]: int(float(p["qty"])) for p in api._req("GET", PAPER_URL, "/v2/positions")}
    row = {"day": str(today), "equity": float(acct["equity"]), "spy": px["SPY"], "ibs": val,
           "held": held, "qty": pos, "orders": orders}
    rows = json.loads(log.read_text()) if log.exists() else []
    rows = [r for r in rows if r["day"] != row["day"]] + [row]
    log.write_text(json.dumps(rows, indent=1))
    return row


def run_ibs(log: Path, poll: int = 20):
    api = Alpaca("IBS_")
    print("IBS loop started (Alpaca PAPER endpoint, " + ", ".join(ETFS) + f" + {TBILL})", flush=True)
    rows = json.loads(log.read_text()) if log.exists() else []
    done = rows[-1]["day"] if rows else None  # a restart never trades twice in one day
    while True:
        try:
            now = pd.Timestamp.now(tz=NY)
            if done != str(now.date()):
                c = api.clock()
                # 10 minutes before the close: 15:50 normally, 12:50 on half days
                if c["is_open"] and now >= pd.Timestamp(c["next_close"]).tz_convert(NY) - pd.Timedelta(minutes=10):
                    print(step(api, log), flush=True)
                    done = str(now.date())
        except Exception:
            traceback.print_exc()
        time.sleep(poll)


# ---------------------------------------------------------------- backtest for validate

def backtest(daily: pd.DataFrame, tickers=ETFS, lo: float = LO, hi: float = HI,
             cost_bps: float = 5.0) -> pd.DataFrame:
    """Per-ETF trades of the IBS rule on daily bars (columns time,ticker,open,high,low,close).
    Buy at the close when IBS < lo, sell at the close when IBS > hi. pnl is the trade's
    return in percent after cost_bps each side. Sizing and T-bills are left out: this is
    for judging the per-trade edge."""
    rows = []
    for tk in tickers:
        d = daily[daily.ticker == tk].sort_values("time").reset_index(drop=True)
        if d.empty:
            continue
        rng = (d.high - d.low).replace(0, np.nan)
        v = ((d.close - d.low) / rng).fillna(0.5).values
        c, t = d.close.values, pd.to_datetime(d.time).values
        up = np.concatenate([[np.nan], (np.diff(c) > 0).astype(float)])
        held = None
        for i in range(len(d)):
            if held is None and v[i] < lo:
                held = i
            elif held is not None and v[i] > hi:
                ret = c[i] / c[held] - 1 - 2 * cost_bps / 1e4
                rows.append({"entry": t[held], "exit": t[i], "ticker": tk, "pnl": 100 * ret,
                             "days": i - held, "prev_up": None if np.isnan(up[held]) else bool(up[held]),
                             "i0": held, "i1": i})
                held = None
    return pd.DataFrame(rows)


def shuffled_tstats(daily: pd.DataFrame, trades: pd.DataFrame, runs: int = 2000,
                    cost_bps: float = 5.0, seed: int = 0) -> list[float]:
    """Same tickers, same number of trades and same holding lengths, random entry days."""
    from .edge import tstat
    rng = np.random.default_rng(seed)
    closes = {tk: daily[daily.ticker == tk].sort_values("time").close.values for tk in trades.ticker.unique()}
    out = []
    groups = [(closes[tk], g.days.values) for tk, g in trades.groupby("ticker")]
    for _ in range(runs):
        rets = []
        for c, days in groups:
            starts = rng.integers(0, len(c) - days)
            rets.append(c[starts + days] / c[starts] - 1 - 2 * cost_bps / 1e4)
        out.append(tstat(100 * np.concatenate(rets)))
    return out
