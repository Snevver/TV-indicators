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
