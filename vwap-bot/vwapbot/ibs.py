"""IBS on SPY shares, paper only, on its own Alpaca paper account (IBS_ALPACA_* keys).

The rule, fixed and not tuned here:
  IBS = (price - day low) / (day high - day low)
  flat and IBS < 0.10  -> buy SPY with the whole account
  long and IBS > 0.80  -> sell everything
Decided once a day 10 minutes before the close (15:50 New York time) from the live
price and sent as a market order (the research found the 15:50 reading matches the closing one almost always).

Each trading day it appends one row to state/ibs.json (equity, SPY price, IBS, action),
which the dashboard uses for its card and the hold-SPY comparison.
"""
from __future__ import annotations

import json
import math
import time
import traceback
import urllib.error
from pathlib import Path

import pandas as pd

from .data import NY
from .paper import PAPER_URL, Alpaca

LO, HI = 0.10, 0.80


def ibs(high: float, low: float, price: float) -> float:
    return 0.5 if high <= low else (price - low) / (high - low)


def decide(value: float, holding: bool) -> str | None:
    if not holding and value < LO:
        return "buy"
    if holding and value > HI:
        return "sell"
    return None


def spy_qty(api: Alpaca) -> int:
    try:
        return int(float(api._req("GET", PAPER_URL, "/v2/positions/SPY")["qty"]))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 0
        raise


def step(api: Alpaca, log: Path) -> dict:
    df = api.bars_today("SPY", days_back=1)
    today = pd.Timestamp.now(tz=NY).date()
    df = df[df.index.date == today]
    hi, lo, px = float(df.high.max()), float(df.low.min()), float(df.close.iloc[-1])
    v = ibs(hi, lo, px)
    qty = spy_qty(api)
    action = decide(v, qty > 0)
    if action == "buy":
        cash = float(api.account()["cash"])
        n = math.floor(cash * 0.98 / px)  # ponytail: 2% cash buffer so a market fill never bounces
        if n > 0:
            api.market("SPY", n, "buy")
    elif action == "sell":
        api.market("SPY", qty, "sell")
    acct = api.account()
    row = {"day": str(today), "ibs": round(v, 3), "spy": px, "action": action or "",
           "equity": float(acct["equity"]), "qty": spy_qty(api)}
    rows = json.loads(log.read_text()) if log.exists() else []
    rows = [r for r in rows if r["day"] != row["day"]] + [row]
    log.write_text(json.dumps(rows, indent=1))
    return row


def run_ibs(log: Path, poll: int = 20):
    api = Alpaca("IBS_")
    print("IBS loop started (Alpaca PAPER endpoint, SPY shares)", flush=True)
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
