"""IBS on 5 US index ETFs as IBKR CFDs, €5,000 pretend account, IBKR PAPER only.

Same rule as ibs.py (buy when IBS < 0.10, drop when IBS > 0.80, decided at 15:50 New York),
sized for a €5k account (research thread "Find a real edge", Dec 2026):
  each held ETF gets 1/max(held, 2) of the account (2 slots of ~€2.5k), never more than
  the whole account in total; idle money just sits (no T-bills on CFDs).

Prices and the IBS reading come from Alpaca market data (IBS_ALPACA_* keys, read only).
Orders go to IBKR through IB Gateway as CFDs (symbol SPY etc., SMART, USD).

Safety, on purpose and not configurable:
  - only the paper ports 4002 (IB Gateway) and 7497 (TWS);
  - every managed account must be a paper account (id starts with "DU"), else it stops;
  - targets are sized from the bot's own €5k book, not the 1M paper balance, and the total
    target value is checked against that book before any buy.

The book (state/ibs_cfd_book.json) is kept in USD from fills and IBKR commissions, plus an
estimated financing charge while holding. state/ibs.json gets one row a day, equity in EUR,
for the dashboard.
"""
from __future__ import annotations

import json
import math
import os
import time
import traceback
from pathlib import Path

import pandas as pd

from .data import NY
from .ibs import ETFS, decide, ibs
from .paper import Alpaca

START_EUR, SLOTS = 5000.0, 2
FIN_YEAR = 0.05  # ponytail: benchmark (~3.5%) + IBKR's 1.5%, fixed estimate on held value; real rate drifts
PAPER_PORTS = (4002, 7497)


def targets(held: list[str], equity_usd: float, px: dict[str, float]) -> dict[str, int]:
    w = 1 / max(len(held), SLOTS)
    t = {s: math.floor(equity_usd * w / px[s]) if s in held else 0 for s in ETFS}
    assert sum(t[s] * px[s] for s in ETFS) <= equity_usd, "hard cap: targets exceed the €5k book"
    return t


def connect():
    from ib_async import IB
    port = int(os.environ.get("IBKR_PORT", "4002"))
    if port not in PAPER_PORTS:
        raise SystemExit(f"Refusing port {port}: IBS only talks to paper ports {PAPER_PORTS}.")
    ib = IB()
    ib.connect(os.environ.get("IBKR_HOST", "127.0.0.1"), port, clientId=int(os.environ.get("IBKR_CLIENT_ID", "21")), timeout=20)
    accts = ib.managedAccounts()
    if not accts or not all(a.startswith("DU") for a in accts):
        ib.disconnect()
        raise SystemExit(f"Refusing accounts {accts}: not an IBKR paper account (paper ids start with DU).")
    return ib, accts[0]


def cfds(ib) -> dict:
    from ib_async import Contract
    out = {}
    for s in ETFS:
        c = Contract(symbol=s, secType="CFD", exchange="SMART", currency="USD")
        if not ib.qualifyContracts(c):
            raise RuntimeError(f"IBKR has no CFD for {s}")
        out[s] = c
    return out


def eurusd(ib) -> float:
    """USD per EUR: the account's own rate once it holds USD, else the ECB reference rate
    (paper has no forex data permission)."""
    r = {x.currency: float(x.value) for x in ib.accountValues() if x.tag.endswith("ExchangeRate")}
    if r.get("USD"):
        return 1 / r["USD"]  # base EUR: USD value = EUR per USD
    import re
    import urllib.request
    xml = urllib.request.urlopen("https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml", timeout=20).read().decode()
    return float(re.search(r"currency='USD' rate='([0-9.]+)'", xml).group(1))


def step(api: Alpaca, log: Path, book_f: Path) -> dict:
    from ib_async import MarketOrder
    today = pd.Timestamp.now(tz=NY).date()
    ib, acct = connect()
    try:
        con = cfds(ib)
        pos = {s: int(float(sum(p.position for p in ib.positions(acct) if p.contract.conId == con[s].conId))) for s in ETFS}
        px, val, held = {}, {}, []
        for s in ETFS:
            df = api.bars_today(s, days_back=4)
            px[s] = float(df.close.iloc[-1])
            d = df[df.index.date == today]
            val[s] = round(ibs(float(d.high.max()), float(d.low.min()), px[s]), 3)
            if decide(val[s], pos[s] > 0):
                held.append(s)
        fx = eurusd(ib)
        bk = json.loads(book_f.read_text()) if book_f.exists() else {"cash": START_EUR * fx, "fees": 0.0, "fin": 0.0, "last": str(today)}
        days = (pd.Timestamp(today) - pd.Timestamp(bk["last"])).days
        fin = sum(pos[s] * px[s] for s in ETFS) * FIN_YEAR / 360 * days
        bk["cash"] -= fin; bk["fin"] += fin; bk["last"] = str(today)
        equity = bk["cash"] + sum(pos[s] * px[s] for s in ETFS)
        orders = []
        if sorted(s for s in ETFS if pos[s] > 0) != sorted(held):
            want = targets(held, equity, px)
            for s, d in sorted(((s, want[s] - pos[s]) for s in ETFS), key=lambda kv: kv[1]):  # sells first
                if not d:
                    continue
                tr = ib.placeOrder(con[s], MarketOrder("SELL" if d < 0 else "BUY", abs(d), tif="DAY", orderRef=f"ibs:{today}"))
                for _ in range(60):
                    if tr.isDone():
                        break
                    ib.sleep(1)
                else:
                    ib.cancelOrder(tr.order)  # never leave an order working into a retry
                    ib.sleep(2)
                q = float(tr.orderStatus.filled) * (1 if d > 0 else -1)
                fee = sum(float(f.commissionReport.commission or 0) for f in tr.fills) or (1.0 if q else 0.0)
                bk["cash"] -= q * float(tr.orderStatus.avgFillPrice or 0) + fee
                bk["fees"] += fee
                pos[s] += int(q)
                print(f"{s}: wanted {d:+d}, filled {q:+.0f} ({tr.orderStatus.status})", flush=True)
                if q:
                    orders.append(f"{'SELL' if d < 0 else 'BUY'} {abs(int(q))} {s}")
                book_f.write_text(json.dumps(bk, indent=1))  # after every fill, so a crash keeps the cash right
            equity = bk["cash"] + sum(pos[s] * px[s] for s in ETFS)
        book_f.write_text(json.dumps(bk, indent=1))
    finally:
        ib.disconnect()
    row = {"day": str(today), "equity": round(equity / fx, 2), "spy": px["SPY"], "ibs": val, "held": held,
           "qty": {s: q for s, q in pos.items() if q}, "orders": orders, "eurusd": round(fx, 5),
           "fees_usd": round(bk["fees"], 2), "fin_usd": round(bk["fin"], 2)}
    rows = json.loads(log.read_text()) if log.exists() else []
    rows = [r for r in rows if r["day"] != row["day"]] + [row]
    log.write_text(json.dumps(rows, indent=1))
    return row


def run_ibs_cfd(log: Path, book_f: Path, poll: int = 20):
    api = Alpaca("IBS_")  # market data only; no Alpaca orders
    print("IBS CFD loop started (IBKR PAPER, " + ", ".join(ETFS) + f", €{START_EUR:,.0f}, {SLOTS} slots)", flush=True)
    rows = json.loads(log.read_text()) if log.exists() else []
    done = rows[-1]["day"] if rows else None  # a restart never trades twice in one day
    while True:
        try:
            now = pd.Timestamp.now(tz=NY)
            if done != str(now.date()):
                c = api.clock()
                if c["is_open"] and now >= pd.Timestamp(c["next_close"]).tz_convert(NY) - pd.Timedelta(minutes=10):
                    print(step(api, log, book_f), flush=True)
                    done = str(now.date())
        except Exception:
            traceback.print_exc()
        time.sleep(poll)


if __name__ == "__main__":  # sizing self-check
    t = targets(["SPY", "QQQ", "IWM"], 5800.0, {"SPY": 680, "QQQ": 610, "IWM": 250, "DIA": 480, "MDY": 600})
    assert t == {"SPY": 2, "QQQ": 3, "IWM": 7, "DIA": 0, "MDY": 0}, t
    assert targets(["SPY"], 5800.0, {s: 680 for s in ETFS})["SPY"] == 4  # one held: half the book, not all of it
    print("ok", t)
