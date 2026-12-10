"""Paper trading on Alpaca. PAPER ONLY: the trading URL is fixed to Alpaca's paper
endpoint and there is no switch for a live account in this file, on purpose.

Every ~10 seconds during market hours:
  - pull today's 1-minute QQQ bars (IEX feed: free and real time, so its volume
    and VWAP differ slightly from the consolidated tape the backtest used);
  - feed each newly closed bar to every bot's SignalEngine;
  - on a signal, buy the option the bot's settings pick, at market;
  - manage open positions on the option's live mid price with the same
    ExitManager the backtest uses, and sell at market on an exit;
  - write trades, bars and each bot's status to state/paper.db for the dashboard.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
import traceback
import urllib.parse
import urllib.request

import pandas as pd

from . import discord, indicators
from .data import NY, regular_session
from .rules import Config, ExitManager, SignalEngine, hm
from .store import Store

PAPER_URL = "https://paper-api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"


class Alpaca:
    def __init__(self, prefix: str = ""):
        # prefix "IBS_" reads IBS_ALPACA_KEY_ID / IBS_ALPACA_SECRET_KEY: a separate paper account
        self.key = os.environ.get(prefix + "ALPACA_KEY_ID")
        self.secret = os.environ.get(prefix + "ALPACA_SECRET_KEY")
        if not self.key or not self.secret:
            raise SystemExit(f"Set {prefix}ALPACA_KEY_ID and {prefix}ALPACA_SECRET_KEY to your Alpaca PAPER keys.")

    def _req(self, method, base, path, params=None, body=None):
        url = base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "APCA-API-KEY-ID": self.key, "APCA-API-SECRET-KEY": self.secret,
            "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)

    def clock(self):
        return self._req("GET", PAPER_URL, "/v2/clock")

    def account(self):
        return self._req("GET", PAPER_URL, "/v2/account")

    def bars_today(self, symbol: str, days_back: int = 4, feed: str = "iex", end: pd.Timestamp | None = None) -> pd.DataFrame:
        start = (pd.Timestamp.now(tz=NY) - pd.Timedelta(days=days_back)).normalize()
        rows, token = [], None
        while True:
            p = {"timeframe": "1Min", "start": start.isoformat(), "limit": 10000, "feed": feed,
                 "adjustment": "all"}
            if end is not None:
                p["end"] = end.isoformat()
            if token:
                p["page_token"] = token
            js = self._req("GET", DATA_URL, f"/v2/stocks/{symbol}/bars", p)
            rows += js.get("bars") or []
            token = js.get("next_page_token")
            if not token:
                break
        if not rows:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"], index=pd.DatetimeIndex([], tz=NY))
        df = pd.DataFrame(rows).rename(columns={"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"})
        df.index = pd.DatetimeIndex(pd.to_datetime(df.pop("t"), utc=True).dt.tz_convert(NY))
        return regular_session(df[["open", "high", "low", "close", "volume"]].astype(float))

    def pick_contract(self, symbol: str, kind: str, spot: float, dte: int, offset: float) -> dict:
        today = dt.date.today()
        js = self._req("GET", PAPER_URL, "/v2/options/contracts", {
            "underlying_symbols": symbol, "type": kind, "status": "active",
            "expiration_date_gte": today.isoformat(),
            "expiration_date_lte": (today + dt.timedelta(days=10)).isoformat(),
            "strike_price_gte": spot - 6, "strike_price_lte": spot + 6, "limit": 1000})
        cs = js.get("option_contracts") or []
        exps = sorted({c["expiration_date"] for c in cs})
        if not exps:
            raise RuntimeError(f"no {kind} contracts found near {spot}")
        exp = exps[min(dte, len(exps) - 1)]
        want = spot + (offset if kind == "call" else -offset)
        cs = [c for c in cs if c["expiration_date"] == exp]
        return min(cs, key=lambda c: abs(float(c["strike_price"]) - want))

    def quote(self, occ: str) -> tuple[float, float]:
        js = self._req("GET", DATA_URL, "/v1beta1/options/quotes/latest",
                       {"symbols": occ, "feed": "indicative"})
        q = js["quotes"][occ]
        return float(q["bp"]), float(q["ap"])

    def market(self, occ: str, qty: int, side: str) -> dict:
        o = self._req("POST", PAPER_URL, "/v2/orders", body={
            "symbol": occ, "qty": str(qty), "side": side, "type": "market", "time_in_force": "day"})
        for _ in range(30):
            o = self._req("GET", PAPER_URL, f"/v2/orders/{o['id']}")
            if o["status"] == "filled":
                return o
            if o["status"] in ("canceled", "rejected", "expired"):
                raise RuntimeError(f"order {o['status']}: {occ}")
            time.sleep(1)
        raise RuntimeError(f"order not filled in 30s: {occ}")


class BotRunner:
    def __init__(self, cfg: Config, store: Store):
        self.cfg = cfg
        self.store = store
        self.eng = SignalEngine(cfg, 1)
        self.last_ts = None
        self.day = None
        self.pos = None
        self.day_pnl = 0.0
        self.streak = 0
        self.halted = ""
        self.seed_used: set = set()
        saved = store.meta(f"pos:{cfg.name}")
        if saved:
            self.pos = json.loads(saved)

    def new_day(self, day):
        """Also rebuilds today's P&L and loss streak from the store, so a restart
        mid-session can't reset the daily brakes."""
        self.day, self.day_pnl, self.streak, self.halted = day, 0.0, 0, ""
        mine = [t for t in reversed(self.store.trades(str(day), str(day))) if t["bot"] == self.cfg.name]
        self.seed_used = {(t["reason"], t["side"].lower()) for t in mine if t["strategy"] in ("Original", "Indicator")}
        if self.pos and self.pos.get("strategy") in ("Original", "Indicator"):
            self.seed_used.add((self.pos["reason"], self.pos["side"].lower()))
        for t in mine:
            self.day_pnl += t["pnl"]
            self.streak = self.streak + 1 if t["pnl"] < 0 else 0
        c = self.cfg
        if c.daily_loss_limit and self.day_pnl <= -c.daily_loss_usd:
            self.halted = "Daily loss limit hit, done for today"
        elif c.loss_brake and self.streak >= c.loss_brake_n:
            self.halted = f"Loss brake: {self.streak} losses in a row, done for today"
        elif c.profit_brake and self.day_pnl >= c.profit_brake_usd:
            self.halted = "Profit brake: target for the day reached"

    def status(self, extra=None):
        body = {"state": "IN A TRADE" if self.pos else ("STOPPED" if self.halted or not self.cfg.enabled else "RUNNING"),
                "line": (f"In a {self.pos['side']} trade" if self.pos else (self.halted or self.eng.status)),
                "day_pnl": round(self.day_pnl, 2), "position": self.pos, "used": sorted(f"{a}|{b}" for a, b in self.eng.used)}
        body.update(extra or {})
        self.store.set_status(self.cfg.name, body)

    def _persist(self):
        self.store.meta(f"pos:{self.cfg.name}", json.dumps(self.pos) if self.pos else "")


def run_paper(store: Store, poll: int = 10, once: bool = False):
    api = Alpaca()
    runners: dict[str, BotRunner] = {}
    print("paper loop started (Alpaca PAPER endpoint)")
    while True:
        try:
            cfgs = store.bots()
            for c in cfgs:
                if c.name not in runners:
                    runners[c.name] = BotRunner(c, store)
                runners[c.name].cfg = c
                runners[c.name].eng.cfg = c
            clock = api.clock()
            if not clock["is_open"]:
                for r in runners.values():
                    r.status({"line": f"Market closed, opens {clock['next_open'][:16].replace('T', ' ')}"})
                if once:
                    return
                time.sleep(60)
                continue
            tick(api, store, runners)
        except Exception:
            traceback.print_exc()
        if once:
            return
        time.sleep(poll)


def tick(api: Alpaca, store: Store, runners: dict[str, BotRunner]):
    now = pd.Timestamp.now(tz=NY)
    df = api.bars_today("QQQ")
    df = df[df.index + pd.Timedelta(minutes=1) <= now]  # closed bars only
    if df.empty:
        return
    x = indicators.add_indicators(df, 15)
    today = now.date()
    store.put_bars(x[x.day == today])
    mins_now = now.hour * 60 + now.minute
    spot = float(x.close.iloc[-1])

    for r in runners.values():
        c = r.cfg
        if r.day != today:
            r.new_day(today)
        xb = x if c.or_minutes == 15 else indicators.add_indicators(df, c.or_minutes)
        new = xb[xb.index > r.last_ts] if r.last_ts is not None else xb
        sig = None
        for ts, row in zip(new.index, new.itertuples()):
            live = row.day == today and ts == xb.index[-1]
            can = live and c.enabled and r.pos is None and not r.halted
            s = r.eng.on_bar(ts, row, can)
            if live and s is not None:
                sig = s
            r.last_ts = ts
        if r.seed_used and r.eng.day == today:
            r.eng.used |= r.seed_used
            r.seed_used = set()

        if r.pos is not None:
            manage(api, store, r, mins_now)
        if sig is not None and r.pos is None and not r.halted and c.enabled and mins_now < hm(c.last_entry) + 1:
            enter(api, r, sig, spot)
        r.status()


def enter(api: Alpaca, r: BotRunner, sig, spot: float):
    c = r.cfg
    con = api.pick_contract(c.symbol, sig.side, spot, c.dte, c.strike_offset)
    bid, ask = api.quote(con["symbol"])
    if ask <= 0:
        r.eng.status = "No ask on the contract; skipped"
        return
    qty = max(1, int(c.budget // (ask * 100)))
    o = api.market(con["symbol"], qty, "buy")
    px = float(o["filled_avg_price"])
    r.pos = {"contract": con["symbol"], "side": sig.side.upper(), "strike": float(con["strike_price"]),
             "expiry": con["expiration_date"], "qty": int(float(o["filled_qty"])), "entry_px": px,
             "entry_time": pd.Timestamp(o["filled_at"]).tz_convert(NY).isoformat(), "und_entry": spot,
             "peak": px, "locked": False, "strategy": sig.strategy, "reason": sig.reason, "detail": sig.detail}
    r._persist()


def manage(api: Alpaca, store: Store, r: BotRunner, mins_now: int):
    c, p = r.cfg, r.pos
    bid, ask = api.quote(p["contract"])
    mid = (bid + ask) / 2 if bid > 0 and ask > 0 else bid
    em = ExitManager(c, p["entry_px"])
    em.peak, em.locked = p["peak"], p["locked"]
    stop, why = em.stop_level()
    tgt = em.target_level()
    held = (pd.Timestamp.now(tz=NY) - pd.Timestamp(p["entry_time"])).total_seconds() / 60
    reason = None
    if stop > 0 and mid <= stop:
        reason = why
    elif tgt is not None and mid >= tgt:
        reason = "Quick target"
    elif mins_now >= hm(c.flat_at):
        reason = "End of day"
    elif held >= c.max_hold_min:
        reason = "Time stop"
    if reason is None:
        em.update_peak(mid)
        p["peak"], p["locked"] = em.peak, em.locked
        r._persist()
        return
    o = api.market(p["contract"], p["qty"], "sell")
    out = float(o["filled_avg_price"])
    exit_time = pd.Timestamp(o["filled_at"]).tz_convert(NY)
    und = float(api.bars_today("QQQ", 1).close.iloc[-1])
    sgn = 1 if p["side"] == "CALL" else -1
    pnl = (out - p["entry_px"]) * 100 * p["qty"]
    trade = {
        "bot": c.name, "day": str(exit_time.date()), "side": p["side"], "strategy": p["strategy"],
        "reason": p["reason"], "entry_time": p["entry_time"], "exit_time": exit_time.isoformat(),
        "strike": p["strike"], "contracts": p["qty"], "entry_px": p["entry_px"], "exit_px": out,
        "exit_reason": reason, "pnl": round(pnl, 2), "pnl_pct": round(out / p["entry_px"] - 1, 4),
        "und_entry": p["und_entry"], "und_exit": und, "und_move_bps": round(sgn * (und / p["und_entry"] - 1) * 1e4, 2),
        "held_min": int(held), "detail": p["detail"], "contract": p["contract"]}
    store.add_trade(trade)
    r.day_pnl += pnl
    discord.post_trade(trade, r.day_pnl)
    r.streak = r.streak + 1 if pnl < 0 else 0
    if c.daily_loss_limit and r.day_pnl <= -c.daily_loss_usd:
        r.halted = "Daily loss limit hit, done for today"
    elif c.loss_brake and r.streak >= c.loss_brake_n:
        r.halted = f"Loss brake: {r.streak} losses in a row, done for today"
    elif c.profit_brake and r.day_pnl >= c.profit_brake_usd:
        r.halted = "Profit brake: target for the day reached"
    r.pos = None
    r._persist()
