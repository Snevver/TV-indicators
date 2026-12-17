"""50/50 setup on IBKR PAPER: €3,000 combo bot (IBS on 5 US ETF CFDs + Turnaround Tuesday DAX)
next to €3,000 simply held in the S&P 500 (SXR8, iShares Core S&P 500 UCITS, accumulating).
Every January (first weekday, 17:25 Berlin) both halves go back to 50/50.

Leg 1, IBS (decided 15:50 New York, every US trading day):
  IBS = (price - day low) / (day high - day low) per ETF (SPY, QQQ, IWM, DIA, MDY)
  buy: not held, IBS < 0.10 and the 20-day average (high - low) / close >= 1%
  sell: IBS > 0.50 or the 5th trading day held, whichever comes first
  2 fixed slots: each buy gets 75% of the book (up to 1.5x invested), held positions are never resized; both slots full -> skip;
  several signals on one day -> lowest IBS first. (Research 2026-12-10, tom_new_robust.py.)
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
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd

from .data import NY
from .paper import Alpaca
from .notify import BLUE, GREEN, GREY, RED, post

ETFS = ["SPY", "QQQ", "IWM", "DIA", "MDY"]
LO, HI, SLOTS, RMIN, MAXDAYS, SLOT_W = 0.10, 0.50, 2, 0.01, 5, 0.75  # each slot 75% of the book (CFD margin; max 1.5x)
START_EUR = 3000.0  # per half; total €6,000
TOPUP = 50.0        # per half, each month (virtual: paper IBKR takes no deposits)
FIN_USD, FIN_EUR = 0.05, 0.045  # ponytail: fixed estimates (benchmark + 1.5%); the real rates drift
TT_MA, TT_AT = 40, (17, 25)     # Berlin time, 5 min before the Xetra close auction
BER = "Europe/Berlin"
PAPER_PORTS = (4002, 7497)


def ibs(high: float, low: float, price: float) -> float:
    return 0.5 if high <= low else (price - low) / (high - low)


def decide(age: dict[str, int], val: dict, rng: dict) -> tuple[list[str], list[str]]:
    """age: held ETF -> trading days held (already counting today). Returns (sells, buys), buys lowest IBS first.
    An ETF sold today is not bought back the same day; no data (None) never forces a sell or a buy."""
    sells = [s for s, a in age.items() if val.get(s) is not None and (val[s] > HI or a >= MAXDAYS)]
    free = SLOTS - (len(age) - len(sells))
    cand = sorted((s for s in ETFS if s not in age and val.get(s) is not None and val[s] < LO and (rng.get(s) or 0) >= RMIN), key=lambda s: val[s])
    return sells, cand[:max(free, 0)]


def yahoo_days(sym: str) -> tuple[pd.DataFrame, dict]:
    """Daily bars from Yahoo (today's bar is live while the market is open) and the chart's meta. Backup when Alpaca fails."""
    req = urllib.request.Request(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=3mo&interval=1d",
                                 headers={"User-Agent": "Mozilla/5.0"})
    r = json.load(urllib.request.urlopen(req, timeout=20))["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    d = pd.DataFrame({k: q[k] for k in ("high", "low", "close")}, index=[pd.Timestamp(t, unit="s", tz=NY).date() for t in r["timestamp"]]).dropna()
    return d[~d.index.duplicated(keep="last")], r["meta"]


def yahoo_clock() -> dict:
    """Alpaca-style clock from Yahoo: open = SPY traded today and the regular session is running."""
    m = yahoo_days("SPY")[1]
    reg = m["currentTradingPeriod"]["regular"]
    now = pd.Timestamp.now(tz=NY)
    start, end = (pd.Timestamp(reg[k], unit="s", tz=NY) for k in ("start", "end"))
    traded = pd.Timestamp(m["regularMarketTime"], unit="s", tz=NY).date() == now.date()
    return {"is_open": traded and start <= now < end, "next_close": str(end), "source": "yahoo"}


def yahoo_hlc(sym: str, today) -> tuple[tuple[float, float, float] | None, float | None]:
    """(today's high, low, last) and the 20-day range from Yahoo daily bars."""
    d = yahoo_days(sym)[0]
    if today not in d.index:
        return None, None
    t = d.loc[today]; past = d[d.index < today].tail(19)
    hlc = (float(t.high), float(t.low), float(t.close))
    rng = float(((past.high - past.low) / past.close).sum() / 20 + (hlc[0] - hlc[1]) / hlc[2] / 20) if len(past) == 19 else None
    return hlc, rng


def range20(api: Alpaca, sym: str, today_hlc: tuple[float, float, float]) -> float | None:
    """20-day average of (high - low) / close: the last 19 full days (Alpaca daily SIP bars) plus today so far."""
    js = api._req("GET", "https://data.alpaca.markets", f"/v2/stocks/{sym}/bars",
                  {"timeframe": "1Day", "start": (pd.Timestamp.now(tz=NY) - pd.Timedelta(days=45)).date().isoformat(),
                   "end": (pd.Timestamp.now(tz=NY) - pd.Timedelta(minutes=16)).isoformat(), "feed": "sip", "adjustment": "all", "limit": 100})
    past = [b for b in js.get("bars") or [] if pd.Timestamp(b["t"]).tz_convert(NY).date() < pd.Timestamp.now(tz=NY).date()][-19:]
    if len(past) < 19:
        return None
    h, l, c = today_hlc
    return sum((b["h"] - b["l"]) / b["c"] for b in past) / 20 + (h - l) / c / 20


def day_bars(api: Alpaca, sym: str, today) -> pd.DataFrame:
    """Today's 1-min bars: SIP (all US exchanges, like the backtest's daily bars) up to 16 minutes ago,
    which Alpaca's free plan allows, then IEX for the last minutes. IEX alone is thin for MDY/DIA."""
    cut = pd.Timestamp.now(tz=NY).floor("min") - pd.Timedelta(minutes=16)
    sip = api.bars_today(sym, days_back=1, feed="sip", end=cut)
    iex = api.bars_today(sym, days_back=1)
    d = pd.concat([sip, iex[iex.index > cut]]).sort_index()
    return d[d.index.date == today]


def xetra_open(today) -> bool:
    """True if the DAX traded today (Xetra holidays such as 1 Jan, Good Friday, Easter Monday are weekdays too)."""
    req = urllib.request.Request("https://query1.finance.yahoo.com/v8/finance/chart/%5EGDAXI?range=5d&interval=1d",
                                 headers={"User-Agent": "Mozilla/5.0"})
    t = json.load(urllib.request.urlopen(req, timeout=20))["chart"]["result"][0]["meta"]["regularMarketTime"]
    return pd.Timestamp(t, unit="s", tz=BER).date() == today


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
    from ib_async import Contract, MarketOrder
    # Order by contract id only: IBKR rejected EXS1 CFD orders (error 478, "requested ibLocalSymbol EXS1D,
    # from contract EXS1d") because the local symbol came back upper-cased. The id alone is unambiguous.
    tr = ib.placeOrder(Contract(conId=c.conId, exchange=c.exchange or "SMART"), MarketOrder("BUY" if qty > 0 else "SELL", abs(qty), tif="DAY", orderRef=ref))
    for _ in range(60):
        if tr.isDone():
            break
        ib.sleep(1)
    else:
        ib.cancelOrder(tr.order)  # never leave an order working into a retry
        ib.sleep(2)
    q = int(float(tr.orderStatus.filled or 0)) * (1 if qty > 0 else -1)  # rejected orders report None: that's 0, not a crash
    fee = sum(float(f.commissionReport.commission or 0) for f in tr.fills) or (1.0 if q else 0.0)
    print(f"{c.symbol}: wanted {qty:+d}, filled {q:+d} at {tr.orderStatus.avgFillPrice} ({tr.orderStatus.status})", flush=True)
    return q, float(tr.orderStatus.avgFillPrice or 0), fee


def load_book(f: Path) -> dict:
    return json.loads(f.read_text()) if f.exists() else {"cash": START_EUR, "fees": 0.0, "fin": 0.0, "in": START_EUR,
                                                         "last": None, "equity": START_EUR, "tt": None, "log": [], "dep": 2 * START_EUR, "entry": {}}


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
    if not xetra_open(today):
        print(f"HOLD {today}: Xetra closed, nothing to do", flush=True)
        return []
    bk, hf = load_book(book_f), hold_file(book_f)
    hb = load_hold(hf)
    _, px = yahoo("SXR8.DE")
    month = f"{today.year}-{today.month:02d}"
    if hb.get("month") is None:
        hb["month"] = month
    elif hb["month"] != month:  # first weekday of a new month: €50 to each half
        hb["month"] = month
        bk["cash"] += TOPUP; bk["in"] += TOPUP; bk["equity"] += TOPUP; bk["dep"] = bk.get("dep", 2 * START_EUR) + 2 * TOPUP
        hb["cash"] += TOPUP; hb["in"] += TOPUP
        post("Monthly top-up: €50 to Tuesday Tom, €50 to Steady Eddie", f"Total put in so far: €{bk['dep']:,.0f}", BLUE)
    hf.write_text(json.dumps(hb, indent=1)); book_f.write_text(json.dumps(bk, indent=1))
    rebal = today.month == 1 and hb["rebal"] != today.year and hb["qty"]
    if hb["qty"] and not rebal and hb["cash"] < px:
        return []  # Steady Eddie only buys whole SXR8 shares, so top-ups wait until one fits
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
                post(f"Steady Eddie {'bought' if q > 0 else 'sold'} {abs(q)} SXR8 (S&P 500)",
                     "January: back to 50/50 with Tuesday Tom." if rebal else "Buying with the money that came in.", BLUE,
                     [("Price", f"€{p:,.2f}"), ("Fee", f"€{fee:,.2f}"), ("Now holds", f"{hb['qty']} shares")])
        bk["log"] += done
        hf.write_text(json.dumps(hb, indent=1)); book_f.write_text(json.dumps(bk, indent=1))
        print(f"HOLD {today}: {done or 'nothing'} (SXR8 {px}, {hb['qty']} held, cash €{hb['cash']:.2f})", flush=True)
    finally:
        ib.disconnect()
    return done


def usd_migrate(bk: dict, pos: dict, rows: list) -> None:
    """Books before 2026-12-14 paid for US CFDs in euros at the buy day's rate but valued them at today's rate,
    which counted a currency gain/loss on the whole position (a CFD only has FX on its profit). Since then the
    dollar side is kept in bk["usd"] (minus what was paid for open US CFDs, plus closed dollar P/L).
    Once: give the euros back at the rate they were taken at (that day's row) and owe the dollars instead."""
    if "usd" in bk:
        return
    bk["usd"] = 0.0
    for s in ETFS:
        q, ent = pos.get(s, 0), bk.get("entry", {}).get(s)
        if q <= 0 or not ent:
            continue
        fx0 = next((r["eurusd"] for r in reversed(rows) if f"BUY {q} {s}" in r.get("orders", []) and r.get("eurusd")), None)
        if fx0 is None:
            print(f"usd_migrate: no buy row for {q} {s}; left as it was", flush=True)
            continue
        bk["cash"] += q * ent / fx0
        bk["usd"] -= q * ent
    print(f"usd_migrate: cash EUR {bk['cash']:.2f}, usd {bk['usd']:.2f}", flush=True)


def tt_step(book_f: Path) -> list[str]:
    """17:25 Berlin: Monday buy if DAX < 40-day average; sell from Wednesday on."""
    today = pd.Timestamp.now(tz=BER)
    if not xetra_open(today.date()):
        print(f"TT {today.date()}: Xetra closed, nothing to do", flush=True)
        return []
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
            if not q:  # not filled: keep the position, try again tomorrow 17:25
                post("Tuesday Tom could not sell the DAX today", "IBKR did not fill the sell order. He still holds it and tries again tomorrow.", RED)
                print(f"TT {today.date()}: DAX sell not filled, still holding {have}", flush=True)
                return done
            nights = (today.normalize() - pd.Timestamp(bk["tt"]["day"], tz=BER)).days if bk.get("tt") else 2
            fin = -q * p * FIN_EUR * nights / 365
            bk["cash"] += -q * p - fee - fin; bk["fees"] += fee; bk["fin"] += fin
            bk["fin_dax"] = bk.get("fin_dax", 0.0) + fin  # DAX financing is inside realized; the dashboard must not count it twice
            done.append(f"SELL {-q} DAX")
            t0 = bk.get("tt") or {}
            pnl = -q * (p - t0.get("px", p)) - fee - fin
            post(f"Tuesday Tom sold the DAX: {'+' if pnl >= 0 else '-'}€{abs(pnl):,.2f}", "Turnaround Tuesday exit (Wednesday 17:25).",
                 GREEN if pnl >= 0 else RED, [("Bought", f"€{t0.get('px', 0):,.2f}"), ("Sold", f"€{p:,.2f}"), ("Units", -q)])
            if q == -have:
                bk["realized"] = bk.get("realized", 0) + pnl - t0.get("fee", 0)  # profit counts on the day he sells, both fees in
                bk["tt"] = None
        elif not have and today.dayofweek == 0 and tt_signal(dax):
            qty = math.floor(bk["equity"] / px)
            assert qty * px <= bk["equity"], "hard cap: DAX leg exceeds the book"
            if qty:
                q, p, fee = trade(ib, c, qty, f"tt:{today.date()}")
                if not q:  # rejected or unfilled: no retry today (the loop marks the day done), say so once
                    post("Tuesday Tom could not buy the DAX today", "IBKR did not fill the order, so nothing was bought. "
                         "He tries again next Monday if the signal is there.", RED)
                    print(f"TT {today.date()}: DAX buy not filled, nothing booked", flush=True)
                    return done
                bk["cash"] -= q * p + fee; bk["fees"] += fee
                bk["tt"] = {"day": str(today.date()), "qty": q, "px": p, "fee": fee}
                done.append(f"BUY {q} DAX")
                post(f"Tuesday Tom bought the DAX (€{q * p:,.0f})", f"Monday close: DAX {dax[-1]:,.0f} below its 40-day average "
                     f"{sum(dax[-TT_MA:]) / TT_MA:,.0f}. Sells Wednesday 17:25.", GREY, [("EXS1 price", f"€{p:,.2f}"), ("Units", q), ("Fee", f"€{fee:,.2f}")])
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
        px, val, held, rng = {}, {}, [], {}
        src = "alpaca"
        for s in ETFS:
            try:
                d = day_bars(api, s, today)
                hlc = (float(d.high.max()), float(d.low.min()), float(d.close.iloc[-1])) if not d.empty else None
                r20 = range20(api, s, hlc) if hlc else None
            except urllib.error.URLError as e:  # Alpaca down or keys refused: Yahoo's daily bars instead
                print(f"{s}: Alpaca failed ({e}), using Yahoo", flush=True)
                src = "yahoo"
                hlc, r20 = yahoo_hlc(s, today)
            if hlc is None:  # no data today: keep what we have, never a forced sell
                val[s] = None
                if pos[s] > 0:
                    held.append(s)
                print(f"{s}: no bars today, keeping position {pos[s]}", flush=True)
                continue
            px[s] = hlc[2]
            val[s] = round(ibs(*hlc), 3)
            rng[s] = r20
        for s in ETFS:  # sizing needs a price for every held ETF
            if s not in px and pos[s]:
                px[s] = yahoo(s)[1]
            px.setdefault(s, 1.0)
        fx = eurusd(ib)
        dax_px = yahoo("EXS1.DE")[1] if pos["DAX"] else 0.0
        hb = load_hold(hold_file(book_f))
        hold_v = hb["cash"] + hb["qty"] * (yahoo("SXR8.DE")[1] if hb["qty"] else 0.0)
        if bk["last"]:
            fin = sum(pos[s] * px[s] for s in ETFS) / fx * FIN_USD / 360 * (pd.Timestamp(today) - pd.Timestamp(bk["last"])).days
            bk["cash"] -= fin; bk["fin"] += fin
        bk["last"] = str(today)
        usd_migrate(bk, pos, json.loads(log.read_text()) if log.exists() else [])
        value = lambda: bk["cash"] + (bk["usd"] + sum(pos[s] * px[s] for s in ETFS)) / fx + pos["DAX"] * dax_px
        orders = bk["log"]; bk["log"] = []  # DAX orders since the last row
        pre = list(orders)
        age = bk.setdefault("age", {})
        for s in list(age):
            if pos[s] <= 0: age.pop(s)
        if bk.get("age_day") != str(today):  # a retry on the same day never counts twice
            for s in ETFS:
                if pos[s] > 0:
                    age[s] = days_held(bk, s, today)
            bk["age_day"] = str(today)
        sells, buys = decide(age, val, rng)
        plan = [(s, -pos[s]) for s in sells]
        room = value() * fx * SLOT_W * SLOTS - sum(pos[t] * px[t] for t in ETFS if t not in sells)
        for s in buys:  # 75% of the book each, capped so all IBS positions stay within SLOTS x 75% of the book
            plan.append((s, math.floor(min(value() * fx * SLOT_W, max(room, 0)) / px[s])))
            room -= plan[-1][1] * px[s]
        if plan:
            for s, d in plan:  # sells first
                if d:
                    q, p, fee = trade(ib, con[s], d, f"ibs:{today}")
                    bk["usd"] -= q * p; bk["cash"] -= fee / fx; bk["fees"] += fee / fx  # CFD: the position's value stays in dollars
                    pos[s] += q
                    if q:
                        orders.append(f"{'SELL' if q < 0 else 'BUY'} {abs(q)} {s}")
                        ent = bk.setdefault("entry", {})
                        if q > 0 and pos[s] == q:
                            ent[s] = p; age[s] = 0; bk.setdefault("entry_fee", {})[s] = fee / fx
                            post(f"Tuesday Tom bought {q} {s} (${q * p:,.0f})", f"IBS {val[s]:.2f}: {s} closed in the bottom 10% of its day range.",
                                 GREY, [("Price", f"${p:,.2f}"), ("Fee", f"${fee:,.2f}")])
                        elif q < 0 and pos[s] == 0:
                            pnl = (p - ent.pop(s, p)) * -q / fx - fee / fx
                            bk["realized"] = bk.get("realized", 0) + pnl - bk.get("entry_fee", {}).pop(s, 0)  # booked on the sell day
                            post(f"Tuesday Tom sold {-q} {s}: {'+' if pnl >= 0 else '-'}€{abs(pnl):,.2f}", f"IBS {val[s]:.2f}: closed in the top half of its day range." if val[s] > HI else f"Held {age.get(s, MAXDAYS)} days: time exit.",
                                 GREEN if pnl >= 0 else RED, [("Price", f"${p:,.2f}"), ("Fee", f"${fee:,.2f}")])
                        if pos[s] == 0: age.pop(s, None)
                    book_f.write_text(json.dumps(bk, indent=1))  # after every fill, so a crash keeps the cash right
        held = [s for s in ETFS if pos[s] > 0]
        bk["equity"] = round(value(), 2)
        book_f.write_text(json.dumps(bk, indent=1))
    finally:
        ib.disconnect()
    if orders == pre:  # nothing traded at 21:50 (earlier SXR8/DAX fills already got their own post)
        post(f"{today}: no trades today", f"IBS: " + ", ".join(f"{s} {'?' if v is None else f'{v:.2f}'}" for s, v in val.items())
             + f". Holding: {', '.join(held + (['DAX'] if pos['DAX'] else [])) or 'cash'}. Total €{bk['equity'] + hold_v:,.0f} (put in €{bk.get('dep', 2 * START_EUR):,.0f}).", GREY)
    row = {"day": str(today), "src": src, "equity": bk["equity"], "realized": round(bk.get("realized", 0), 2), "spy": px["SPY"], "ibs": val, "rng": {s: round(v, 4) for s, v in rng.items() if v is not None}, "start": bk.get("dep", 2 * START_EUR),
           "mix_b": bk["equity"], "mix_h": round(hold_v, 2), "mix": round(bk["equity"] + hold_v, 2), "b_in": round(bk["in"], 2), "h_in": round(hb["in"], 2),
           "hold_qty": hb["qty"], "hold_fees": round(hb["fees"], 2),
           "held": held + (["DAX"] if pos["DAX"] else []), "qty": {s: q for s, q in pos.items() if q},
           "orders": orders, "eurusd": round(fx, 5), "fees_eur": round(bk["fees"], 2), "fin_eur": round(bk["fin"], 2)}
    rows = json.loads(log.read_text()) if log.exists() else []
    rows = [r for r in rows if r["day"] != row["day"]] + [row]
    log.write_text(json.dumps(rows, indent=1))
    return row


def days_held(bk: dict, s: str, today) -> int:
    """Trading days held, counting today. Weekdays the bot missed (an outage) count too. Same number the dashboard shows."""
    age, last = bk.get("age", {}), bk.get("age_day")
    if s not in age or not last:
        return age.get(s, 0) + 1
    return age[s] + max(len(pd.bdate_range(last, today)) - 1, 0)


def is_network(e: BaseException) -> bool:
    """A hiccup that usually fixes itself: timeout, refused/reset connection, DNS, server busy (429, 5xx)."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code == 429 or e.code >= 500
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError))


def should_page(network: bool, down_min: float, near_trade: bool) -> bool:
    """Post to Discord? Real errors at once. Network errors only when they last: 10 min, or 2 min around a trading moment."""
    return not network or down_min >= (2 if near_trade else 10)


def ny_window(now: pd.Timestamp) -> bool:
    """When the market clock matters: weekdays 12:45-16:05 New York (half days close at 13:00). No calls at night or in weekends."""
    return now.dayofweek < 5 and 12 * 60 + 45 <= now.hour * 60 + now.minute <= 16 * 60 + 5


def run_combo(log: Path, book_f: Path, poll: int = 20):
    api = Alpaca("IBS_")  # market data only; no Alpaca orders
    print(f"50/50 loop started (IBKR PAPER): combo bot €{START_EUR:,.0f} (IBS on {', '.join(ETFS)} + Turnaround Tuesday DAX) + hold SXR8 €{START_EUR:,.0f}", flush=True)
    rows = json.loads(log.read_text()) if log.exists() else []
    done_ibs = rows[-1]["day"] if rows else None  # a restart never trades twice in one day
    done_tt = None
    down_since, paged, close_at = None, None, None  # first failure in a row, error already posted, today's close
    paged_ibs = False  # the posted problem came from the US-ETF step (so a DAX/SXR8 success doesn't say "fine again")
    fails_on = None  # "alpaca" while running on the Yahoo backup
    while True:
        ber, now = pd.Timestamp.now(tz=BER), pd.Timestamp.now(tz=NY)
        tt_due = done_tt != ber.date() and ber.dayofweek < 5 and (ber.hour, ber.minute) >= TT_AT and ber.hour < 18
        ibs_due = done_ibs != str(now.date()) and ny_window(now)
        if ibs_due and close_at is None and paged and now < now.normalize() + pd.Timedelta(hours=16):  # failing before we ever saw today's close: assume 16:00
            close_at = now.normalize() + pd.Timedelta(hours=16)
        if close_at is not None and now >= close_at:
            if done_ibs != str(close_at.date()):
                post("Tuesday Tom missed today's 21:50 decision", "The market closed before he could get prices or reach IBKR. Nothing was bought or sold "
                     "in the US ETFs unless a trade was posted above. He tries again next trading day.", RED)
            close_at = None
        try:
            if tt_due:
                hold_step(book_f)
                b = load_book(book_f)
                if ber.dayofweek == 0 or b.get("tt"):  # only Mondays, or while a DAX trade is open
                    tt_step(book_f)
                done_tt = ber.date()
            c = {}
            if ibs_due:
                try:
                    c = api.clock()
                except urllib.error.HTTPError as e:  # Alpaca refuses (keys) or is down: Yahoo knows the market hours too
                    if e.code not in (401, 403) and e.code < 500:
                        raise
                    c = yahoo_clock()
                    if fails_on != "alpaca":
                        fails_on = "alpaca"
                        post("Tuesday Tom can't reach Alpaca", f"HTTP {e.code}: {'the Alpaca paper keys were refused' if e.code in (401, 403) else 'Alpaca is down'}. "
                             "He uses Yahoo prices instead, so he still trades at 21:50. Fix the keys when you can.", RED)
                if c["is_open"]:
                    close_at = pd.Timestamp(c["next_close"]).tz_convert(NY)
                    if now >= close_at - pd.Timedelta(minutes=10):
                        print(ibs_step(api, log, book_f), flush=True)
                        done_ibs = str(now.date())
            if ibs_due and c.get("source") != "yahoo" and fails_on:
                fails_on = None; post("Tuesday Tom reaches Alpaca again", "Back on Alpaca prices.", GREY)
            if paged and paged_ibs <= ibs_due:  # only when the part that failed worked this time
                post("Tuesday Tom is fine again", "The problem fixed itself.", GREY)
            if paged_ibs <= ibs_due or not paged:
                down_since = paged = None
        except Exception as e:
            net = is_network(e)
            down_since = down_since or now
            down = (pd.Timestamp.now(tz=NY) - down_since).total_seconds() / 60
            near = tt_due or now >= (close_at or now.normalize() + pd.Timedelta(hours=16)) - pd.Timedelta(minutes=20)
            if net:
                print(f"network problem, retrying ({down:.0f} min): {type(e).__name__}: {e}", flush=True)
            else:
                traceback.print_exc()
            err = "network" if net else str(e)
            if err != paged and should_page(net, down, near):  # one post per problem
                paged, paged_ibs = err, ibs_due
                post("Tuesday Tom has a problem", f"{type(e).__name__}: {e}" + (f"\nNo connection for {down:.0f} minutes. He keeps trying every {poll} seconds." if net else ""), RED)
        time.sleep(poll)


if __name__ == "__main__":  # self-checks
    H = lambda c: urllib.error.HTTPError("u", c, "", None, None)
    assert is_network(urllib.error.URLError("timed out")) and is_network(TimeoutError()) and is_network(ConnectionRefusedError()) and is_network(H(503)) and is_network(H(429))
    assert not is_network(H(401)) and not is_network(AssertionError("hard cap")) and not is_network(KeyError("x"))
    assert should_page(False, 0, False) and not should_page(True, 9, False) and should_page(True, 10, False) and should_page(True, 2, True) and not should_page(True, 1, True)
    B = {"age": {"SPY": 2}, "age_day": "2026-12-14"}
    assert days_held(B, "SPY", pd.Timestamp("2026-12-17").date()) == 5 and days_held(B, "SPY", pd.Timestamp("2026-12-14").date()) == 2 and days_held(B, "QQQ", None) == 1
    W = lambda t: ny_window(pd.Timestamp(t, tz=NY))
    assert W("2026-12-11 15:50") and W("2026-11-27 12:50") and not W("2026-12-12 15:50") and not W("2026-12-11 03:00")
    R = {s: .02 for s in ETFS}
    assert decide({}, {"SPY": .05, "QQQ": .02, "IWM": .08, "DIA": .5, "MDY": .3}, R) == ([], ["QQQ", "SPY"])  # lowest IBS first, 2 slots
    assert decide({}, {"SPY": .05, "QQQ": .02, "IWM": .5, "DIA": .5, "MDY": .3}, {**R, "QQQ": .009}) == ([], ["SPY"])  # range filter
    assert decide({"SPY": 2}, {"SPY": .4, "QQQ": .02, "IWM": .03, "DIA": .5, "MDY": .5}, R) == ([], ["QQQ"])  # one slot free, no resize
    assert decide({"SPY": 5}, {"SPY": .4, "QQQ": .9, "IWM": .9, "DIA": .9, "MDY": .9}, R) == (["SPY"], [])  # 5th day held: out
    assert decide({"SPY": 2, "QQQ": 1}, {"SPY": .51, "QQQ": .3, "IWM": .01, "DIA": .5, "MDY": .5}, R) == (["SPY"], ["IWM"])  # IBS exit frees a slot
    assert decide({"SPY": 2, "QQQ": 1}, {"SPY": .4, "QQQ": .3, "IWM": .01, "DIA": .5, "MDY": .5}, R) == ([], [])  # both slots full: skip
    assert decide({"SPY": 1}, {"SPY": None, "QQQ": None, "IWM": None, "DIA": None, "MDY": None}, R) == ([], [])  # no data: nothing
    assert decide({"SPY": 6}, {"SPY": .05, "QQQ": .5, "IWM": .5, "DIA": .5, "MDY": .5}, R) == (["SPY"], [])  # no same-day buy-back
    assert tt_signal([100.0] * 39 + [99.0]) and not tt_signal([100.0] * 39 + [101.0]) and not tt_signal([90.0] * 10)
    class FakeApi:  # day_bars: SIP up to the cut, IEX after it, only today
        def bars_today(self, sym, days_back=4, feed="iex", end=None):
            now = pd.Timestamp.now(tz=NY).floor("min")
            ix = pd.DatetimeIndex([now - pd.Timedelta(minutes=m) for m in (30, 20, 5, 1)])
            df = pd.DataFrame({"open": 1.0, "high": [10, 9, 8, 7], "low": 1.0, "close": [2, 3, 4, 5], "volume": 1.0}, index=ix)
            df["high"] = df.high + (100 if feed == "iex" else 0)  # IEX-only highs must only count after the cut
            return df[df.index <= end] if end is not None else df
    d = day_bars(FakeApi(), "MDY", pd.Timestamp.now(tz=NY).date())
    if len(d) == 4:  # (skip just after midnight NY, when the fake bars fall on yesterday)
        assert list(d.close) == [2, 3, 4, 5] and d.high.max() == 108, d
    print("ok")
