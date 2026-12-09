"""Mr Gold: one hourly cycle of the gold Fib pullback paper bot.

Each hour: fetch the finished 1h bars, run the research rule over them, and compare with what
the bot knew last hour. New open/closed trades and a new daily stop become events (and Discord
posts). In dry-run the research simulator is the broker: fills happen exactly as in the
backtest. In ibkr mode the same pending order is also sent to the IBKR *paper* account.
Everything the dashboard shows is written to state/gold.json.
"""
from __future__ import annotations

import json
import math
import os
import time
import traceback
from pathlib import Path

import pandas as pd

from . import feed, fib, notify

KEEP_BARS = 240  # bars shown on the dashboard chart


def _iso(t) -> str:
    return pd.Timestamp(t).isoformat()


def _trade_dict(x, equity_before: float, risk: float) -> dict:
    pnl = equity_before * risk * x.pnl
    return {"key": _iso(x.signal), "side": "LONG" if x.side > 0 else "SHORT", "entry_time": _iso(x.entry),
            "entry_px": round(x.entry_px, 2), "stop": round(x.stop, 2), "target": round(x.target, 2),
            "exit_time": _iso(x.exit), "exit_px": round(x.exit_px, 2), "reason": x.reason, "r": round(x.pnl, 3),
            "pnl": round(pnl, 2), "equity_before": round(equity_before, 2),
            "oz": round(equity_before * risk / abs(x.entry_px - x.stop), 2), "day": x.entry.strftime("%Y-%m-%d")}


def compute(bars: pd.DataFrame, start: pd.Timestamp, equity0: float, risk: float) -> dict:
    """Pure function: bars -> the bot's whole picture (trades since `start`, open trade, pending orders)."""
    tr, pending = fib.sim(bars, fib.signals(bars))
    tr = tr[tr.entry >= start]
    kept = fib.limit(tr) if len(tr) else tr
    skipped = tr.drop(kept.index) if len(tr) else tr
    closed, opened = kept[~kept.open], kept[kept.open]
    eq, trades = equity0, []
    for _, x in closed.iterrows():
        d = _trade_dict(x, eq, risk); eq += d["pnl"]; trades.append(d)
    open_t = _trade_dict(opened.iloc[0], eq, risk) if len(opened) else None
    if open_t:  # mark-to-market at the last close
        last = bars.close.iloc[-1]; o = opened.iloc[0]
        open_t["r_now"] = round((last - o.entry_px) / (o.entry_px - o.stop), 3)
        open_t["pnl_now"] = round(eq * risk * open_t["r_now"], 2)
    now_day = (bars.index[-1] + pd.Timedelta(hours=1)).date()
    stopped = fib.day_stopped(closed, now_day) if len(closed) else False
    t = bars.index
    pend = []
    for i, side, _, lev, sa, _, ta, _, exp in pending:
        dist = abs(lev - sa)
        pend.append({"key": _iso(t[i - 1] + pd.Timedelta(hours=1)), "side": "LONG" if side > 0 else "SHORT",
                     "entry": round(lev, 2), "stop": round(sa, 2), "target": round(ta, 2),
                     "expires": _iso(t[-1] + pd.Timedelta(hours=exp - len(t) + 2)),
                     "oz": round(eq * risk / dist, 2), "risk_usd": round(eq * risk, 2), "blocked": stopped})
    e200 = bars.close.ewm(span=200, adjust=False).mean()
    a = fib.atr(bars)
    tail = bars.iloc[-KEEP_BARS:]
    return {
        "trades": trades, "open": open_t, "pending": pend, "day_stopped": stopped,
        "skipped": [_iso(x) for x in skipped.entry], "equity": round(eq, 2),
        "trend": "UP" if bars.close.iloc[-1] > e200.iloc[-1] else "DOWN",
        "price": round(float(bars.close.iloc[-1]), 2), "atr": round(float(a[-1]), 2),
        "last_bar": _iso(bars.index[-1]),
        "bars": [{"t": _iso(i), "o": r.open, "h": r.high, "l": r.low, "c": r.close, "e": round(float(e200[i]), 2)}
                 for i, r in tail.iterrows()],
    }


def status_line(p: dict) -> tuple[str, str]:
    if p["open"]:
        o = p["open"]; return "IN A TRADE", f"{o['side']} from ${o['entry_px']:,.2f}, stop ${o['stop']:,.2f}, target ${o['target']:,.2f}"
    if p["day_stopped"]:
        return "DAY STOPPED", "2 losses or -2R today: no new trades until 00:00 UTC"
    if p["pending"]:
        o = p["pending"][-1]; return "ORDER WAITING", f"{o['side']} limit at ${o['entry']:,.2f} (61.8% pullback), stop ${o['stop']:,.2f}, target ${o['target']:,.2f}"
    return "WATCHING", f"Trend {p['trend'].lower()}. Waiting for a swing of 3x ATR (${3 * p['atr']:,.0f}) with the trend"


def events(old: dict, new: dict) -> list[dict]:
    ev = []
    seen = {t["key"] for t in old.get("trades", [])}
    for t in new["trades"]:
        if t["key"] not in seen:
            ev.append({"kind": "close", "trade": t})
    if new["open"] and (old.get("open") or {}).get("key") != new["open"]["key"]:
        ev.append({"kind": "open", "trade": new["open"]})
    if new["day_stopped"] and not old.get("day_stopped"):
        ev.append({"kind": "daystop"})
    return ev


def cycle(state_dir: Path, cfg: dict, broker=None) -> dict:
    f = state_dir / "gold.json"
    old = json.loads(f.read_text()) if f.exists() else {}
    start = pd.Timestamp(old.get("started") or pd.Timestamp.now(tz="UTC").floor("h"))
    cache = state_dir / "xauusd_1h.csv"
    try:
        bars = feed.update(cache, now=cfg.get("now"))
    except RuntimeError:
        if not (broker and cache.exists()):
            raise
        bars = pd.read_csv(cache, index_col=0, parse_dates=True); bars.index = pd.to_datetime(bars.index, utc=True)
    if broker and bars.index[-1] < pd.Timestamp.now(tz="UTC").floor("h") - pd.Timedelta(hours=1):
        # Dukascopy is behind: fill the missing hours from IBKR's bid bars (within cents of Dukascopy's)
        ib = broker.bars()
        bars = pd.concat([bars, ib[ib.index > bars.index[-1]]])
        bars.index.name = "time"; bars.to_csv(cache)
    p = compute(bars, start, cfg["equity"], cfg["risk"])
    p.update(started=_iso(start), mode=cfg["mode"], risk=cfg["risk"], equity_start=cfg["equity"],
             updated=time.time(), log=old.get("log", []))
    # signals Sven cancelled by hand (one key per line): never placed again
    skip = state_dir / "skip.txt"
    gone = set(skip.read_text().split()) if skip.exists() else set()
    p["pending"] = [o for o in p["pending"] if o["key"] not in gone]
    p["state"], p["line"] = status_line(p)
    ev = events(old, p) if old else []
    if broker:
        try:
            p["broker"] = broker.sync(p)
        except Exception as e:  # keep the dry-run picture going; report the broker problem
            ev.append({"kind": "error", "text": f"IBKR: {e}"}); p["broker"] = {"error": str(e)}
    for e in ev:
        notify.post_event(e, p)
        p["log"] = ([{"t": _iso(pd.Timestamp.now(tz="UTC")), **e}] + p["log"])[:50]
    tmp = f.with_suffix(".tmp"); tmp.write_text(json.dumps(p, default=str)); tmp.replace(f)
    return p


def run_forever(state_dir: Path, cfg: dict, broker=None):
    """Run a cycle just after every hour (when the finished hour is published), retry on errors."""
    state_dir.mkdir(parents=True, exist_ok=True)
    last_err = None
    while True:
        try:
            p = cycle(state_dir, cfg, broker)
            print(f"{p['last_bar']}  {p['state']:<13} {p['line']}  equity ${p['equity']:,.2f}", flush=True)
            want = pd.Timestamp.now(tz="UTC").floor("h")
            # bar for the hour before `want` not out yet (or weekend): look again in 3 minutes
            fresh = pd.Timestamp(p["last_bar"]) >= want - pd.Timedelta(hours=1)
            last_err = None
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
            print(traceback.format_exc(), flush=True)
            if msg != last_err:  # one Discord post per new problem, not one per retry
                notify.post_event({"kind": "error", "text": msg}, {})
                _mark_error(state_dir, msg)
            last_err, fresh = msg, False
        now = time.time()
        nxt = (math.floor(now / 3600) + 1) * 3600 + 90
        time.sleep(min(nxt - now, 180) if not fresh else nxt - now)


def _mark_error(state_dir: Path, msg: str):
    f = state_dir / "gold.json"
    p = json.loads(f.read_text()) if f.exists() else {}
    p.update(state="ERROR", line=msg[:300], updated=time.time())
    f.write_text(json.dumps(p, default=str))


def config() -> dict:
    mode = os.environ.get("GOLDBOT_MODE", "dry-run")
    if mode not in ("dry-run", "ibkr"):
        raise SystemExit("GOLDBOT_MODE must be dry-run or ibkr")
    return {"mode": mode, "equity": float(os.environ.get("GOLD_START_EQUITY", "10000")),
            "risk": float(os.environ.get("GOLD_RISK", "0.005"))}
