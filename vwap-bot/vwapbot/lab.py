"""Lab universe: UNPROVEN paper experiments, each on its own virtual ledger (SIMULATED, no orders anywhere).

Each agent starts with EUR 6,000 and gets EUR 100 on the first trading day of every month. Its ledger is
recomputed every day from prices alone (same code for the live ledger and for Replay), with fixed fees per
order, so small accounts show the real fee drag. Nothing here touches IBKR or Tom & Eddie.

Agents (rules fixed, from research-lab; honest note in NOTE):
  goldie   gold daily breakout, long: close > prior 20-day high, close > EMA190, RSI14 50-70 -> buy next open,
           stop = breakout day's low, target 2R. 1x the ledger. $4 per order + 2 bp, financing 6%/yr.
  yen      USD/JPY range breakout: range 03:00-06:00 server time (New York + 7 h), first break after 06:00,
           stop at the other side, flat at 18:00. Risks 1% of the ledger (max 30x leverage). $2 per order + 2 pips spread/slippage.
  tom2     Tom's IBS (5 ETFs, IBS < 0.10 with 20-day range >= 1%, 2 slots of 75%) but sells half at IBS > 0.50
           and the rest at IBS > 0.80 or day 5. No DAX. $1 per order + 1 bp, financing T-bill + 1.5%.
  dax      Turnaround Tuesday alone: Monday close < 40-day average -> DAX from Monday to Wednesday close.
           EUR 3 per order + 2 bp, financing 4.5%/yr.
  btc/eth  hold the coin while its close is above its 50-day average. 0.15% per trade.

Data: data/lab_daily.csv.gz + data/usdjpy_m15.csv.gz (history, built once with build_history), plus
state/lab_new*.csv.gz (Yahoo, appended by update(); spliced by price ratio on the overlap day).
Returns of USD instruments are applied to the EUR ledger (CFD margin in EUR; FX on the P&L ignored).
"""
from __future__ import annotations

import json
import time
import urllib.request
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent.parent
DAILY, JPY = HERE / "data" / "lab_daily.csv.gz", HERE / "data" / "usdjpy_m15.csv.gz"
START_EUR, MONTHLY, LAB_START = 6000.0, 100.0, "2026-12-11"
USD = 0.92  # ponytail: fixed USD->EUR for fees only
ETFS = ["SPY", "QQQ", "IWM", "DIA", "MDY"]
YAHOO = {"SPY": "SPY", "QQQ": "QQQ", "IWM": "IWM", "DIA": "DIA", "MDY": "MDY", "DAX": "^GDAXI", "XAU": "GC=F",
         "BTC": "BTC-USD", "ETH": "ETH-USD"}
AGENTS = {
    "goldie": ("Goldie", "#ffcf4a", "Gold daily breakout, long only",
               "Backtest 2003-26: +0.31R per trade, t 2.4, 16 of 23 years positive. Below our proof bar (t 4.6)."),
    "yen": ("Yen", "#ff6b9a", "USD/JPY early-morning breakout",
            "Backtest with 2 pips cost + IBKR $2 minimum per order: about +9%/yr since 2016, +5%/yr since 2023, worst drop 37%. At a fixed EUR 5k the fees eat the whole edge."),
    "tom2": ("Tom 2", "#6fd3ff", "Tom's IBS, sells half early",
             "Near-miss variant of Tom (no DAX). Here to see live whether it beats Tom."),
    "dax": ("Dax", "#9b8cff", "Turnaround Tuesday on the DAX alone",
            "Tom's DAX leg on its own. Backtest 2003-26 about 5%/yr after fees at EUR 3k."),
    "btc": ("Satoshi", "#ff9f40", "Bitcoin only while above its 50-day average",
            "Backtest 2017-26: 54%/yr vs 29% holding, worst drop 66%. Few years of data, wild swings."),
    "eth": ("Vitalik", "#7fe0a8", "Ether only while above its 50-day average",
            "Backtest 2017-26: 50%/yr vs 18% holding, worst drop 66%. Few years of data, wild swings."),
}


# ---------------------------------------------------------------- data
def build_history(research_data: str):
    """One-off: copy the research history the lab needs into data/ (not in git)."""
    d = Path(research_data)
    rep = pd.read_csv(HERE / "data" / "ibs_replay.csv.gz", parse_dates=["time"])
    xau = pd.read_csv(d / "commod" / "xauusd-d1-bid-2003-01-01-2026-12-10.csv")
    xau = xau.assign(time=pd.to_datetime(xau.timestamp, unit="ms").dt.normalize(), ticker="XAU").drop(columns="timestamp")
    xau = xau[xau.high > xau.low]
    cr = pd.read_csv(d / "research" / "crypto_1d.csv.gz", parse_dates=["time"])
    cr = cr[cr.ticker.isin(["BTC", "ETH"])].drop(columns="volume")
    out = pd.concat([rep, xau, cr])[["time", "ticker", "open", "high", "low", "close", "irx"]]
    out.to_csv(DAILY, index=False, compression="gzip")
    j = pd.read_csv(d / "m15" / "usdjpy-m15-bid-2013-01-01-2026-12-01.csv")
    j[["timestamp", "open", "high", "low", "close"]].to_csv(JPY, index=False, compression="gzip")


def _yahoo(sym: str, interval: str = "1d", rng: str = "3mo") -> pd.DataFrame:
    req = urllib.request.Request(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval={interval}",
                                 headers={"User-Agent": "Mozilla/5.0"})
    r = json.load(urllib.request.urlopen(req, timeout=20))["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    df = pd.DataFrame({k: q[k] for k in ("open", "high", "low", "close")}, index=pd.to_datetime(r["timestamp"], unit="s", utc=True)).dropna()
    return df


def update(state: Path):
    """Append finished days from Yahoo to state/lab_new.csv.gz (and USD/JPY 15-min bars), spliced to the history."""
    old = _daily(str(state))
    new = []
    today = pd.Timestamp.now(tz="UTC").normalize().tz_localize(None)
    for t, sym in YAHOO.items():
        try:
            y = _yahoo(sym)
        except Exception as e:
            print(f"lab: {sym} failed: {e}", flush=True); continue
        tz = "America/New_York" if t in ETFS + ["IRX"] else "Europe/Berlin" if t in ("DAX",) else "UTC"
        y.index = y.index.tz_convert(tz).tz_localize(None).normalize()
        y = y[~y.index.duplicated(keep="last")]
        y = y[y.index < today]  # finished days only
        h = old[old.ticker == t].set_index("time")
        common = h.index.intersection(y.index)
        if not len(common):
            print(f"lab: {t} has no overlap with the history", flush=True); continue
        k = h.close.loc[common[-1]] / y.close.loc[common[-1]]  # splice: Yahoo's level -> the history's level
        add = (y.loc[y.index > h.index.max(), ["open", "high", "low", "close"]] * k).assign(ticker=t)
        new.append(add)
    if new:
        add = pd.concat(new).rename_axis("time").reset_index()
        add["irx"] = np.nan  # Tom 2's T-bill rate carries forward from the history
        f = state / "lab_new.csv.gz"
        prev = pd.read_csv(f, parse_dates=["time"]) if f.exists() else add.iloc[:0]
        all_ = pd.concat([prev, add]).drop_duplicates(["time", "ticker"], keep="last")
        all_.to_csv(f, index=False, compression="gzip")
    try:  # USD/JPY 15-min bars (Yahoo keeps 60 days)
        y = _yahoo("JPY=X", "15m", "60d")
        f = state / "lab_new_jpy.csv.gz"
        y = y.assign(timestamp=y.index.as_unit("ms").asi8).reset_index(drop=True)
        prev = pd.read_csv(f) if f.exists() else y.iloc[:0]
        pd.concat([prev, y]).drop_duplicates("timestamp", keep="last").sort_values("timestamp").to_csv(f, index=False, compression="gzip")
    except Exception as e:
        print(f"lab: JPY=X 15m failed: {e}", flush=True)
    _daily.cache_clear(); _jpy.cache_clear(); _returns.cache_clear()


@lru_cache(maxsize=1)
def _daily(state: str) -> pd.DataFrame:
    d = pd.read_csv(DAILY, parse_dates=["time"])
    f = Path(state) / "lab_new.csv.gz"
    if f.exists():
        d = pd.concat([d, pd.read_csv(f, parse_dates=["time"])]).drop_duplicates(["time", "ticker"], keep="first")
    return d.sort_values("time")


@lru_cache(maxsize=1)
def _jpy(state: str) -> pd.DataFrame:
    j = pd.read_csv(JPY)
    f = Path(state) / "lab_new_jpy.csv.gz"
    if f.exists():
        j = pd.concat([j, pd.read_csv(f)]).drop_duplicates("timestamp", keep="first")
    j = j.sort_values("timestamp")
    j.index = pd.DatetimeIndex(pd.to_datetime(j.pop("timestamp"), unit="ms", utc=True)).tz_convert("America/New_York").tz_localize(None) + pd.Timedelta(hours=7)
    return j


# ---------------------------------------------------------------- rules -> (daily return before fixed fees, orders per day, notes per day)
def _ohlc(D, t):
    x = D[D.ticker == t].set_index("time")
    return x[~x.index.duplicated()]


def r_goldie(D):
    x = _ohlc(D, "XAU"); o, h, l, c = (x[k].to_numpy() for k in ("open", "high", "low", "close"))
    ema = x.close.ewm(span=190, adjust=False).mean().to_numpy()
    dlt = x.close.diff(); up = dlt.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean(); dn = (-dlt.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = (100 - 100 / (1 + up / dn)).to_numpy(); hi20 = x.high.rolling(20).max().shift().to_numpy()
    n = len(c); r = np.zeros(n); od = np.zeros(n); note = [""] * n; pos = False
    for i in range(1, n):
        if pos:
            ref = entry if i == ei else c[i - 1]
            ex = stop if l[i] <= stop else tp if h[i] >= tp else None
            r[i] = (ex if ex is not None else c[i]) / ref - 1 - .06 / 365 * (x.index[i] - x.index[i - 1]).days
            if ex is not None:
                r[i] -= 2e-4; od[i] += 1; pos = False; note[i] += f"SELL gold {'stop' if ex == stop else 'target 2R'}"
        if not pos and i >= 200 and c[i] > hi20[i] and c[i] > ema[i] and 50 <= rsi[i] <= 70 and i + 1 < n:
            pos, ei, entry, stop = True, i + 1, o[i + 1], l[i]
            if entry <= stop:
                pos = False; continue
            tp = entry + 2 * (entry - stop); r[i + 1] -= 2e-4; od[i + 1] += 1; note[i + 1] += "BUY gold (20-day breakout)"
    return pd.DataFrame({"r": r, "orders": od, "fee": 4 * USD, "note": note}, index=x.index)


def r_yen(state):
    x = _jpy(state); out = {}
    for day, g in x.groupby(x.index.date):
        if pd.Timestamp(day).dayofweek > 4:
            continue
        rng = g[(g.index.hour >= 3) & (g.index.hour < 6)]
        tr = g[(g.index.hour >= 6) & (g.index.hour < 18)]
        if len(rng) < 10 or not len(tr) or tr.index[-1].hour * 60 + tr.index[-1].minute < 17 * 60 + 30:
            continue  # day not finished yet (flat at 18:00 server time)
        hi, lo = rng.high.max(), rng.low.min(); R = hi - lo
        if R <= 0:
            continue
        risk = min(0.01, 30 * R / hi)  # 1% of the ledger, at most 30x leverage
        res, pos = None, 0
        for _, b in tr.iterrows():
            if pos == 0:
                if b.high >= hi and b.low <= lo: res = -1; break
                if b.high >= hi: pos, entry, stop = 1, hi, lo
                elif b.low <= lo: pos, entry, stop = -1, lo, hi
                else: continue
            if (pos == 1 and b.low <= stop) or (pos == -1 and b.high >= stop): res = -1; break
        if res is None and pos:
            res = pos * (tr.close.iloc[-1] - entry) / R
        if res is not None:
            out[pd.Timestamp(day)] = (risk * (res - 0.02 / R), 2, f"{'BUY' if pos >= 0 else 'SELL'} USD/JPY range break, {res:+.1f}R")
    s = pd.DataFrame(out, index=["r", "orders", "note"]).T
    return s.astype({"r": float, "orders": float}).assign(fee=2 * USD)


def r_tom2(D):
    px = pd.DataFrame({t: _ohlc(D, t).close for t in ETFS}).dropna(how="all")
    hi = pd.DataFrame({t: _ohlc(D, t).high for t in ETFS}).reindex(px.index); lo = pd.DataFrame({t: _ohlc(D, t).low for t in ETFS}).reindex(px.index)
    v = ((px - lo) / (hi - lo).where(hi > lo)).to_numpy(); r20 = ((hi - lo) / px).rolling(20).mean().to_numpy()
    rf = (_ohlc(D, "SPY").irx.reindex(px.index).ffill().fillna(0) / 100 / 252).to_numpy()
    W = np.zeros(px.shape); w, age = {}, {}; note = [""] * len(px)
    for i in range(len(px)):
        sold = set()
        for j in list(w):
            age[j] += 1
            if v[i, j] > .8 or age[j] >= 5: w.pop(j); age.pop(j); sold.add(j); note[i] += f"SELL {ETFS[j]} "
            elif v[i, j] > .5 and w[j] > .375: w[j] = .375; note[i] += f"SELL half {ETFS[j]} "
        for j in sorted((j for j in range(5) if j not in w and j not in sold and v[i, j] < .1 and r20[i, j] >= .01), key=lambda j: v[i, j]):
            if len(w) < 2: w[j], age[j] = .75, 0; note[i] += f"BUY {ETFS[j]} "
        for j, x in w.items(): W[i, j] = x
    W = pd.DataFrame(W, index=px.index); held = W.shift().fillna(0)
    ret = px.pct_change(fill_method=None).fillna(0).to_numpy()
    dW = W.diff().abs().fillna(W.abs())
    r = (held.to_numpy() * ret).sum(axis=1) - held.sum(axis=1).to_numpy() * (rf + .015 / 252) - dW.sum(axis=1).to_numpy() * 1e-4
    return pd.DataFrame({"r": r, "orders": (dW > 1e-9).sum(axis=1).to_numpy(), "fee": 1 * USD, "note": [n.strip() for n in note]}, index=px.index)


def r_dax(D):
    x = _ohlc(D, "DAX"); c = x.close.to_numpy(); ma = x.close.rolling(40).mean().to_numpy(); dw = x.index.dayofweek
    n = len(c); r = np.zeros(n); od = np.zeros(n); note = [""] * n; held = False
    for i in range(1, n):
        if held:
            r[i] = c[i] / c[i - 1] - 1 - .045 / 365 * (x.index[i] - x.index[i - 1]).days
            if dw[i] >= 2 or dw[i] < dw[i - 1]: held = False; od[i] += 1; r[i] -= 2e-4; note[i] = "SELL DAX (Wednesday)"
        if not held and dw[i] == 0 and c[i] < ma[i]: held = True; od[i] += 1; r[i] -= 2e-4; note[i] = "BUY DAX (Monday below 40-day avg)"
    return pd.DataFrame({"r": r, "orders": od, "fee": 3.0, "note": note}, index=x.index)


def r_coin(D, t):
    x = _ohlc(D, t); c = x.close; on = (c > c.rolling(50).mean()).astype(float)
    held = on.shift().fillna(0); ch = on.diff().fillna(0)
    r = held * c.pct_change().fillna(0) - ch.abs() * 0.0015
    note = np.where(ch > 0, f"BUY {t} (above 50-day avg)", np.where(ch < 0, f"SELL {t} (below 50-day avg)", ""))
    return pd.DataFrame({"r": r, "orders": 0.0, "fee": 0.0, "note": note}, index=x.index)


def _stamp(state: Path) -> float:
    return sum(f.stat().st_mtime for f in state.glob("lab_new*.csv.gz"))


@lru_cache(maxsize=2)
def _returns(state: str, stamp: float = 0) -> dict:  # stamp: new data -> recompute (the web process caches)
    _daily.cache_clear(); _jpy.cache_clear()
    D = _daily(state)
    return {"goldie": r_goldie(D), "yen": r_yen(state), "tom2": r_tom2(D), "dax": r_dax(D), "btc": r_coin(D, "BTC"), "eth": r_coin(D, "ETH")}


# ---------------------------------------------------------------- ledger
def ledger(s: pd.DataFrame, start: str, end: str, start_eur=START_EUR, monthly=MONTHLY) -> dict:
    s = s.loc[pd.Timestamp(start):pd.Timestamp(end)]
    E, dep, rows, idx = start_eur, start_eur, [], []
    prev_m = None
    for day, x in s.iterrows():
        m = (day.year, day.month)
        add = monthly if prev_m is not None and m != prev_m else 0.0
        prev_m = m
        E = (E + add) * (1 + x.r) - x.orders * x.fee if E > 0 else E + add
        dep += add
        rows.append({"day": str(day.date()), "equity": round(E, 2), "put_in": dep, "add": add, "note": x.note})
    if not rows:
        return {"rows": [], "summary": {}}
    eq = pd.Series([r["equity"] for r in rows]); add = pd.Series([r["add"] for r in rows])
    twr = ((eq - add) / eq.shift() - 1).fillna(eq.iloc[0] / start_eur - 1)
    ix = (1 + twr).cumprod()
    yrs = max((pd.Timestamp(rows[-1]["day"]) - pd.Timestamp(rows[0]["day"])).days / 365.25, 1 / 365)
    return {"rows": rows, "summary": {"start": rows[0]["day"], "end": rows[-1]["day"], "put_in": dep, "final": round(E, 2),
            "profit": round(E - dep, 2), "cagr": float(ix.iloc[-1] ** (1 / yrs) - 1) if yrs > .5 else None,
            "dd": float(-(ix / ix.cummax() - 1).min()), "trades": int(sum(1 for r in rows if r["note"]))}}


def run(state: Path, start: str = LAB_START, end: str = "2030-01-01", start_eur=START_EUR, monthly=MONTHLY, slim=False) -> dict:
    return _run(str(state), _stamp(Path(state)), start, end, float(start_eur), float(monthly), bool(slim))


@lru_cache(maxsize=32)  # same question + same data -> same answer, instantly
def _run(state: str, stamp: float, start, end, start_eur, monthly, slim) -> dict:
    R = _returns(state, stamp)
    out = {}
    for k, (name, col, what, note) in AGENTS.items():
        L = ledger(R[k], start, end, start_eur, monthly)
        if not L["rows"]:  # nothing traded yet since the start: just the money put in
            L = {"rows": [{"day": start, "equity": start_eur, "put_in": start_eur, "add": 0.0, "note": ""}], "summary": {}}
        h = R[k].loc[:pd.Timestamp(end)]
        t = h[h.note.astype(str) != ""].tail(1)
        if k == "yen":
            status = f"Trades every weekday: range 02:00-05:00 NL, trades 05:00-17:00 NL; a day counts once it ends. Prices up to {h.index[-1].date()}."
        elif len(t):
            d, n = str(t.index[-1].date()), str(t.note.iloc[-1])
            status = (f"In a trade since {d}: {n}." if ("BUY" in n or "half" in n) else f"No position since {d} ({n}), waiting for its signal.") + f" Prices up to {h.index[-1].date()}."
        else:
            status = "No signal yet."
        out[k] = {"status": status, "name": name, "color": col, "what": what, "note": note, **L}
        if slim:  # charts only: weekly points, no notes (1.7 MB -> ~60 kB)
            r = out[k]["rows"]
            out[k]["rows"] = [{"day": x["day"], "equity": x["equity"], "put_in": x["put_in"]} for x in r[::5] + r[-1:]]
    return out


if __name__ == "__main__":  # self-checks
    st = HERE / "state"
    a = run(st, "2016-01-01")
    for k, v in a.items():
        s = v["summary"]
        print(f"{v['name']:8s} {s['start']}..{s['end']} put in {s['put_in']:,.0f} -> {s['final']:,.0f}  "
              f"{(s['cagr'] or 0):+.1%}/yr  worst drop {s['dd']:.0%}  {s['trades']} trade days")
    t = pd.DataFrame({"r": [0, .1, 0], "orders": [0, 1, 0], "fee": 1.0, "note": ["", "x", ""]}, index=pd.to_datetime(["2020-01-30", "2020-01-31", "2020-02-03"]))
    L = ledger(t, "2020-01-01", "2020-12-31", 1000, 100)
    assert L["rows"][-1]["equity"] == 1199.0 and L["summary"]["put_in"] == 1100, L  # 1000*1.1 - 1 fee, then +100 in February
