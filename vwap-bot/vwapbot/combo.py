"""50/50 setup on IBKR PAPER: €3,000 combo bot (IBS on 5 US ETF CFDs + Turnaround Tuesday DAX)
next to €3,000 simply held in the S&P 500 (SXR8, iShares Core S&P 500 UCITS, accumulating).
Every January (first weekday, 17:25 Berlin) both halves go back to 50/50.

Leg 1, IBS (decided 15:50 New York, every US trading day):
  IBS = (price - day low) / (day high - day low) per ETF (SPY, QQQ, IWM, DIA, MDY)
  not held and IBS < 0.10 -> hold it; held and IBS > 0.50 -> drop it (the calmer exit)
  each held ETF gets 1/max(held, 2) of the account, never more than the account in total.
Leg 2, Turnaround Tuesday DAX (decided 17:25 Berlin, just before the Xetra close):
  Monday: DAX below its 40-day average -> buy the account's worth of EXS1 (iShares Core DAX) CFD
  Wednesday (or the first day after, if missed): sell it. No stop.
Both legs share the account, so for a day or two it can be up to 2x invested (as in the research:
"Find a real edge across strategies", IBS exit 0.5 + TT DAX Wednesday exit).

Data: US prices from Alpaca market data (IBS_ALPACA_* keys, read only); DAX and EXS1 prices from
Yahoo (paper IBKR has no permission for them). Orders: IBKR through IB Gateway.

Safety, on purpose and not configurable:
  - only the paper ports 4002 (IB Gateway) and 7497 (TWS);
  - every managed account must be a paper account (id starts with "DU"), else it stops;
  - each leg is sized from the bot's own € book (not the 1M paper balance) and checked
    against it before any buy.

Book: state/combo_book.json (EUR cash from fills and IBKR commissions, estimated financing).
state/ibs.json gets one row per US trading day for the dashboard (equity in EUR).
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import traceback
import urllib.request
from pathlib import Path

import pandas as pd

from .data import NY
from .ibs import ibs
from .paper import Alpaca

ETFS = ["SPY", "QQQ", "IWM", "DIA", "MDY"]
LO, HI, SLOTS = 0.10, 0.50, 2
START_EUR = 3000.0  # per half; total €6,000
FIN_USD, FIN_EUR = 0.05, 0.045  # ponytail: fixed estimates (benchmark + 1.5%); the real rates drift
TT_MA, TT_AT = 40, (17, 25)     # Berlin time, 5 min before the Xetra close auction
BER = "Europe/Berlin"
PAPER_PORTS = (4002, 7497)


def hold(v: float, holding: bool) -> bool:
    return v < LO if not holding else v <= HI


def ibs_targets(held: list[str], equity_usd: float, px: dict[str, float]) -> dict[str, int]:
    w = 1 / max(len(held), SLOTS)
    t = {s: math.floor(equity_usd * w / px[s]) if s in held else 0 for s in ETFS}
    assert sum(t[s] * px[s] for s in ETFS) <= equity_usd, "hard cap: IBS targets exceed the book"
    return t


def tt_signal(closes: list[float]) -> bool:
    """closes: daily DAX closes, the last one being today's (Monday's)."""
    return len(closes) >= TT_MA and closes[-1] < sum(closes[-TT_MA:]) / TT_MA


def connect():
    from ib_async import IB
    port = int(os.environ.get("IBKR_PORT", "4002"))
    if port not in PAPER_PORTS:
        raise SystemExit(f"Refusing port {port}: the combo bot only talks to paper ports {PAPER_PORTS}.")
    ib = IB()
    ib.connect(os.environ.get("IBKR_HOST", "127.0.0.1"), port, clientId=int(os.environ.get("IBKR_CLIENT_ID", "21")), timeout=20)
    accts = ib.managedAccounts()
    if not accts or not all(a.startswith("DU") for a in accts):
        ib.disconnect()
        raise SystemExit(f"Refusing accounts {accts}: not an IBKR paper account (paper ids start with DU).")
    return ib, accts[0]


def contracts(ib) -> dict:
    from ib_async import Contract
    out = {s: Contract(symbol=s, secType="CFD", exchange="SMART", currency="USD") for s in ETFS}
    out["DAX"] = Contract(symbol="EXS1", secType="CFD", exchange="SMART", currency="EUR")
    for s, c in out.items():
        if not ib.qualifyContracts(c):
            raise RuntimeError(f"IBKR has no CFD for {s}")
    return out


def eurusd(ib) -> float:
    """USD per EUR: the account's own rate once it holds USD, else the ECB reference rate."""
    r = {x.currency: float(x.value) for x in ib.accountValues() if x.tag.endswith("ExchangeRate")}
    if r.get("USD"):
        return 1 / r["USD"]
    xml = urllib.request.urlopen("https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml", timeout=20).read().decode()
    return float(re.search(r"currency='USD' rate='([0-9.]+)'", xml).group(1))


def yahoo(sym: str) -> tuple[list[float], float]:
    """Daily closes (last = today, live price while open) and the live price."""
    req = urllib.request.Request(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=4mo&interval=1d",
                                 headers={"User-Agent": "Mozilla/5.0"})
    r = json.load(urllib.request.urlopen(req, timeout=20))["chart"]["result"][0]
    live = float(r["meta"]["regularMarketPrice"])
    days = [pd.Timestamp(t, unit="s", tz=BER).date() for t in r["timestamp"]]
    closes = [c for c in r["indicators"]["quote"][0]["close"]]
    out = [float(c) for d, c in zip(days, closes) if c is not None and d < pd.Timestamp.now(tz=BER).date()]
    return out + [live], live


def pos_of(ib, acct, c) -> int:
    return int(float(sum(p.position for p in ib.positions(acct) if p.contract.conId == c.conId)))


def trade(ib, c, qty: int, ref: str) -> tuple[int, float, float]:
    """Market order; returns (filled signed qty, avg price, commission). Cancels if not done in 60 s."""
    from ib_async import MarketOrder
    tr = ib.placeOrder(c, MarketOrder("BUY" if qty > 0 else "SELL", abs(qty), tif="DAY", orderRef=ref))
    for _ in range(60):
        if tr.isDone():
            break
        ib.sleep(1)
    else:
        ib.cancelOrder(tr.order)  # never leave an order working into a retry
        ib.sleep(2)
    q = int(float(tr.orderStatus.filled)) * (1 if qty > 0 else -1)
    fee = sum(float(f.commissionReport.commission or 0) for f in tr.fills) or (1.0 if q else 0.0)
    print(f"{c.symbol}: wanted {qty:+d}, filled {q:+d} at {tr.orderStatus.avgFillPrice} ({tr.orderStatus.status})", flush=True)
    return q, float(tr.orderStatus.avgFillPrice or 0), fee


def load_book(f: Path) -> dict:
    return json.loads(f.read_text()) if f.exists() else {"cash": START_EUR, "fees": 0.0, "fin": 0.0, "in": START_EUR,
                                                         "last": None, "equity": START_EUR, "tt": None, "log": []}


def hold_file(book_f: Path) -> Path:
    return book_f.with_name("hold_book.json")


def load_hold(f: Path) -> dict:
    return json.loads(f.read_text()) if f.exists() else {"qty": 0, "cash": START_EUR, "fees": 0.0, "in": START_EUR, "rebal": None}


def sxr8(ib):
    from ib_async import Stock
    c = Stock("SXR8", "SMART", "EUR", primaryExchange="IBIS")
    if not ib.qualifyContracts(c):
        raise RuntimeError("IBKR has no SXR8")
    return c


def hold_step(book_f: Path) -> list[str]:
    """Xetra hours. First run: buy SXR8 for the hold half. First weekday of January: back to 50/50."""
    today = pd.Timestamp.now(tz=BER).date()
    bk, hf = load_book(book_f), hold_file(book_f)
    hb = load_hold(hf)
    _, px = yahoo("SXR8.DE")
    rebal = today.month == 1 and hb["rebal"] != today.year and hb["qty"]
    if hb["qty"] and not rebal:
        return []
    ib, acct = connect()
    done = []
    try:
        c = sxr8(ib)
        if rebal:  # move money between the halves on paper, then trade SXR8 to match
            move = (bk["equity"] + hb["cash"] + hb["qty"] * px) / 2 - (hb["cash"] + hb["qty"] * px)
            bk["cash"] -= move; bk["in"] -= move; bk["equity"] -= move
            hb["cash"] += move; hb["in"] += move; hb["rebal"] = today.year
        want = math.floor((hb["cash"] + hb["qty"] * px) / px) - hb["qty"]
        if want > 0 and want * px > hb["cash"]:
            want -= 1
        if want:
            q, p, fee = trade(ib, c, want, f"hold:{today}")
            hb["cash"] -= q * p + fee; hb["qty"] += q; hb["fees"] += fee
            if q:
                done.append(f"{'BUY' if q > 0 else 'SELL'} {abs(q)} SXR8")
        bk["log"] += done
        hf.write_text(json.dumps(hb, indent=1)); book_f.write_text(json.dumps(bk, indent=1))
        print(f"HOLD {today}: {done or 'nothing'} (SXR8 {px}, {hb['qty']} held, cash €{hb['cash']:.2f})", flush=True)
    finally:
        ib.disconnect()
    return done


def tt_step(book_f: Path) -> list[str]:
    """17:25 Berlin: Monday buy if DAX < 40-day average; sell from Wednesday on."""
    today = pd.Timestamp.now(tz=BER)
    bk = load_book(book_f)
    ib, acct = connect()
    done = []
    try:
        c = contracts(ib)["DAX"]
        have = pos_of(ib, acct, c)
        dax, _ = yahoo("%5EGDAXI")
        _, px = yahoo("EXS1.DE")
        if have and today.dayofweek >= 2:
            q, p, fee = trade(ib, c, -have, f"tt:{today.date()}")
            nights = (today.normalize() - pd.Timestamp(bk["tt"]["day"], tz=BER)).days if bk.get("tt") else 2
            fin = -q * p * FIN_EUR * nights / 365
            bk["cash"] += -q * p - fee - fin; bk["fees"] += fee; bk["fin"] += fin
            done.append(f"SELL {-q} DAX")
            if q == -have:
                bk["tt"] = None
        elif not have and today.dayofweek == 0 and tt_signal(dax):
            qty = math.floor(bk["equity"] / px)
            assert qty * px <= bk["equity"], "hard cap: DAX leg exceeds the book"
            if qty:
                q, p, fee = trade(ib, c, qty, f"tt:{today.date()}")
                bk["cash"] -= q * p + fee; bk["fees"] += fee
                bk["tt"] = {"day": str(today.date()), "qty": q, "px": p}
                done.append(f"BUY {q} DAX")
        print(f"TT {today.date()} DAX {dax[-1]:.0f} vs {TT_MA}d avg {sum(dax[-TT_MA:]) / TT_MA:.0f}, holding {have}: {done or 'nothing'}", flush=True)
        bk["log"] += done
        book_f.write_text(json.dumps(bk, indent=1))
    finally:
        ib.disconnect()
    return done


def ibs_step(api: Alpaca, log: Path, book_f: Path) -> dict:
    today = pd.Timestamp.now(tz=NY).date()
    bk = load_book(book_f)
    ib, acct = connect()
    try:
        con = contracts(ib)
        pos = {s: pos_of(ib, acct, con[s]) for s in con}
        px, val, held = {}, {}, []
        for s in ETFS:
            df = api.bars_today(s, days_back=4)
            px[s] = float(df.close.iloc[-1])
            d = df[df.index.date == today]
            val[s] = round(ibs(float(d.high.max()), float(d.low.min()), px[s]), 3)
            if hold(val[s], pos[s] > 0):
                held.append(s)
        fx = eurusd(ib)
        dax_px = yahoo("EXS1.DE")[1] if pos["DAX"] else 0.0
        hb = load_hold(hold_file(book_f))
        hold_v = hb["cash"] + hb["qty"] * (yahoo("SXR8.DE")[1] if hb["qty"] else 0.0)
        if bk["last"]:
            fin = sum(pos[s] * px[s] for s in ETFS) / fx * FIN_USD / 360 * (pd.Timestamp(today) - pd.Timestamp(bk["last"])).days
            bk["cash"] -= fin; bk["fin"] += fin
        bk["last"] = str(today)
        value = lambda: bk["cash"] + sum(pos[s] * px[s] for s in ETFS) / fx + pos["DAX"] * dax_px
        orders = bk["log"]; bk["log"] = []  # DAX orders since the last row
        if sorted(s for s in ETFS if pos[s] > 0) != sorted(held):
            want = ibs_targets(held, value() * fx, px)
            for s, d in sorted(((s, want[s] - pos[s]) for s in ETFS), key=lambda kv: kv[1]):  # sells first
                if d:
                    q, p, fee = trade(ib, con[s], d, f"ibs:{today}")
                    bk["cash"] -= (q * p + fee) / fx; bk["fees"] += fee / fx
                    pos[s] += q
                    if q:
                        orders.append(f"{'SELL' if q < 0 else 'BUY'} {abs(q)} {s}")
                    book_f.write_text(json.dumps(bk, indent=1))  # after every fill, so a crash keeps the cash right
        bk["equity"] = round(value(), 2)
        book_f.write_text(json.dumps(bk, indent=1))
    finally:
        ib.disconnect()
    row = {"day": str(today), "equity": bk["equity"], "spy": px["SPY"], "ibs": val, "start": 2 * START_EUR,
           "mix_b": bk["equity"], "mix_h": round(hold_v, 2), "mix": round(bk["equity"] + hold_v, 2), "b_in": round(bk["in"], 2), "h_in": round(hb["in"], 2),
           "hold_qty": hb["qty"], "hold_fees": round(hb["fees"], 2),
           "held": held + (["DAX"] if pos["DAX"] else []), "qty": {s: q for s, q in pos.items() if q},
           "orders": orders, "eurusd": round(fx, 5), "fees_eur": round(bk["fees"], 2), "fin_eur": round(bk["fin"], 2)}
    rows = json.loads(log.read_text()) if log.exists() else []
    rows = [r for r in rows if r["day"] != row["day"]] + [row]
    log.write_text(json.dumps(rows, indent=1))
    return row


def run_combo(log: Path, book_f: Path, poll: int = 20):
    api = Alpaca("IBS_")  # market data only; no Alpaca orders
    print(f"50/50 loop started (IBKR PAPER): combo bot €{START_EUR:,.0f} (IBS on {', '.join(ETFS)} + Turnaround Tuesday DAX) + hold SXR8 €{START_EUR:,.0f}", flush=True)
    rows = json.loads(log.read_text()) if log.exists() else []
    done_ibs = rows[-1]["day"] if rows else None  # a restart never trades twice in one day
    done_tt = None
    while True:
        try:
            ber = pd.Timestamp.now(tz=BER)
            if done_tt != ber.date() and ber.dayofweek < 5 and (ber.hour, ber.minute) >= TT_AT and ber.hour < 18:
                hold_step(book_f)
                b = load_book(book_f)
                if ber.dayofweek == 0 or b.get("tt"):  # only Mondays, or while a DAX trade is open
                    tt_step(book_f)
                done_tt = ber.date()
            now = pd.Timestamp.now(tz=NY)
            if done_ibs != str(now.date()):
                c = api.clock()
                if c["is_open"] and now >= pd.Timestamp(c["next_close"]).tz_convert(NY) - pd.Timedelta(minutes=10):
                    print(ibs_step(api, log, book_f), flush=True)
                    done_ibs = str(now.date())
        except Exception:
            traceback.print_exc()
        time.sleep(poll)


if __name__ == "__main__":  # self-checks
    assert ibs_targets(["SPY", "QQQ", "IWM"], 5800.0, {"SPY": 680, "QQQ": 610, "IWM": 250, "DIA": 480, "MDY": 600}) == \
        {"SPY": 2, "QQQ": 3, "IWM": 7, "DIA": 0, "MDY": 0}
    assert ibs_targets(["SPY"], 5800.0, {s: 680 for s in ETFS})["SPY"] == 4  # one held: half the book
    assert hold(0.05, False) and not hold(0.2, False) and hold(0.5, True) and not hold(0.51, True)
    assert tt_signal([100.0] * 39 + [99.0]) and not tt_signal([100.0] * 39 + [101.0]) and not tt_signal([90.0] * 10)
    print("ok")
