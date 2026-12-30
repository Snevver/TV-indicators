"""Places Frank's yen trade on an FTMO free trial and writes down what every fill really cost."""
import bisect
import csv
import json
import os
import statistics
import time
import urllib.request
from collections import deque
from pathlib import Path

import rule
from ctrader import ApiError, Link
from messages import OpenApiMessages_pb2 as oa, OpenApiModelMessages_pb2 as om

LABEL = "frank-yen-cost"
COLUMNS = ["day", "account", "side", "lots", "level", "entry", "entry_cost_pips", "entry_spread_pips", "entry_time", "late_seconds", "exit_kind",
           "exit_wanted", "exit", "exit_cost_pips", "exit_spread_pips", "exit_time", "commission_usd", "net_usd"]
SCALE = 100000


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def read_json(path, empty):
    return json.loads(path.read_text()) if path.exists() else empty


class Bot:
    def __init__(self, secrets_path, data, link=Link, now=time.time):
        self.secrets_path, self.data, self.make_link, self.now = Path(secrets_path), Path(data), link, now
        self.secrets = read_json(self.secrets_path, {})
        self.state = read_json(self.data / "state.json", {})
        self.trades = read_json(self.data / "trades.json", {})
        self.quotes, self.bid, self.ask_price = deque(maxlen=200000), None, None
        self.changed, self.synced, self.minute, self.spreads = True, 0, None, []
        self.link = None

    # ---------- connection ----------
    def log(self, text):
        print(text, flush=True)

    def tell(self, text):
        self.log(text)
        hook = self.secrets.get("discord_webhook")
        if hook:
            try:
                urllib.request.urlopen(urllib.request.Request(hook, json.dumps({"content": text}).encode(), {"Content-Type": "application/json", "User-Agent": "yen-cost-bot"}), timeout=10).close()
            except OSError as e:
                self.log(f"Discord did not answer: {type(e).__name__}")

    def connect(self):
        s = self.secrets
        self.link = self.make_link(self.on_event)
        ask = self.link.ask
        ask(oa.ProtoOAApplicationAuthReq(clientId=s["client_id"], clientSecret=s["client_secret"]))
        if s["expires"] - self.now() < 7 * 86400:
            r = ask(oa.ProtoOARefreshTokenReq(refreshToken=s["refresh_token"]))
            s.update(access_token=r.accessToken, refresh_token=r.refreshToken, expires=self.now() + r.expiresIn)
            write_json(self.secrets_path, s)  # the old one stops working at once
        accounts = ask(oa.ProtoOAGetAccountListByAccessTokenReq(accessToken=s["access_token"])).ctidTraderAccount
        mine = [a for a in accounts if a.traderLogin == s["account"]]
        if not mine:
            raise ApiError("ACCOUNT_GONE", f"account {s['account']} is not in the list. Trial over? Start a new one and run setup again.")
        if mine[0].isLive:
            raise ApiError("LIVE_ACCOUNT", "this bot only trades demo accounts")
        self.id = mine[0].ctidTraderAccountId
        ask(oa.ProtoOAAccountAuthReq(ctidTraderAccountId=self.id, accessToken=s["access_token"]))
        names = ask(oa.ProtoOASymbolsListReq(ctidTraderAccountId=self.id)).symbol
        light = next((x for x in names if x.symbolName.upper().replace("/", "") == "USDJPY"), None)
        if light is None:
            raise ApiError("NO_USDJPY", "this account has no USDJPY")
        self.symbol = ask(oa.ProtoOASymbolByIdReq(ctidTraderAccountId=self.id, symbolId=[light.symbolId])).symbol[0]
        t = ask(oa.ProtoOATraderReq(ctidTraderAccountId=self.id)).trader
        self.bid = self.ask_price = None
        ask(oa.ProtoOASubscribeSpotsReq(ctidTraderAccountId=self.id, symbolId=[self.symbol.symbolId], subscribeToSpotTimestamp=True))
        self.changed = True
        self.log(f"Connected to demo account {s['account']} ({t.brokerName}), balance {t.balance / 10 ** t.moneyDigits:.2f}")

    def on_event(self, m):
        if isinstance(m, oa.ProtoOASpotEvent) and m.symbolId == self.symbol.symbolId:
            self.bid = m.bid / SCALE if m.HasField("bid") else self.bid
            self.ask_price = m.ask / SCALE if m.HasField("ask") else self.ask_price
            if self.bid and self.ask_price:
                self.quotes.append((m.timestamp or int(self.now() * 1000), self.bid, self.ask_price))
                self.spreads.append((self.ask_price - self.bid) / rule.PIP)
        elif isinstance(m, oa.ProtoOAExecutionEvent):
            self.changed = True

    def spread_at(self, ms):
        q = list(self.quotes)
        i = bisect.bisect_right(q, (ms, float("inf"), 0)) - 1
        return round((q[i][2] - q[i][1]) / rule.PIP, 2) if i >= 0 and ms - q[i][0] < 60000 else None

    def save(self):
        write_json(self.data / "state.json", self.state)

    # ---------- one round ----------
    def step(self):
        """What the account holds decides what happens, so a restart at any moment is safe."""
        t = self.now()
        if self.changed or t - self.synced > 30:
            self.changed, self.synced = False, t
            self.sync(t)
        day, minute, weekday = rule.clock(t)
        if weekday and rule.TO <= minute < rule.OUT and t >= rule.at(t, rule.TO) + 5 and self.state.get("day") != day and self.bid and self.ask_price:
            self.decide(t, day)
        if self.state.get("day") == day and self.state.get("active") and t >= self.state["out"]:
            self.sync(t)
        self.note_spread(t, weekday and rule.TO - 1 <= minute < rule.OUT)

    def sync(self, t):
        me, st = dict(ctidTraderAccountId=self.id), self.state
        r = self.link.ask(oa.ProtoOAReconcileReq(**me))
        orders = [o for o in r.order if o.tradeData.label == LABEL and o.orderType != om.STOP_LOSS_TAKE_PROFIT]
        held = sorted((p for p in r.position if p.tradeData.label == LABEL), key=lambda p: (p.tradeData.openTimestamp, p.positionId))
        over = t >= st.get("out", 0) or rule.clock(t)[0] != st.get("day") or not st.get("hi")
        if orders and (over or held):
            for o in orders:
                self.tolerate(oa.ProtoOACancelOrderReq(orderId=o.orderId, **me))
        for i, p in enumerate(held):
            if over or i:  # out of time, or the second side filled before it could be cancelled
                if over and "out_bid" not in st and self.bid and t - st.get("out", 0) < 60:
                    st["out_bid"] = self.bid
                    self.save()
                self.tolerate(oa.ProtoOAClosePositionReq(positionId=p.positionId, volume=p.tradeData.volume, **me))
            else:
                sl = st["lo"] if p.tradeData.tradeSide == om.BUY else st["hi"]
                if abs(p.stopLoss - sl) > 0.0005:
                    self.tolerate(oa.ProtoOAAmendPositionSLTPReq(positionId=p.positionId, stopLoss=sl, **me))
        if st.get("day"):
            self.book(t)
        if st.get("active") and over and not held and not orders:
            st["active"] = False
            self.save()

    def tolerate(self, msg):
        """Filled, cancelled or stopped out in the meantime is normal: the next round looks again."""
        try:
            self.link.ask(msg)
        except ApiError as e:
            self.log(f"{type(msg).__name__}: {e}")
        self.changed = True

    def bars(self, period, start, end):
        r = self.link.ask(oa.ProtoOAGetTrendbarsReq(ctidTraderAccountId=self.id, symbolId=self.symbol.symbolId, period=period, fromTimestamp=int(start * 1000), toTimestamp=int(end * 1000)))
        return sorted(({"time": b.utcTimestampInMinutes * 60, "high": (b.low + b.deltaHigh) / SCALE, "low": b.low / SCALE} for b in r.trendbar), key=lambda b: b["time"])

    def decide(self, t, day):
        zero = rule.at(t, rule.TO)
        hi, lo, why = rule.night_range(self.bars(om.M5, rule.at(t, rule.FROM), t), t)
        self.state = {"day": day, "zero": zero, "out": rule.at(t, rule.OUT), "active": why is None, "hi": hi, "lo": lo}
        if why:
            self.save()
            return self.log(f"{day}: no trade, {why}.")
        broke = rule.first_break([b for b in self.bars(om.M1, zero, t) if b["time"] >= zero], hi, lo)
        if not broke and (self.ask_price >= hi or self.bid <= lo):
            broke = (1 if self.ask_price >= hi else -1), t
        if broke and t - broke[1] >= rule.LATE:
            self.state["active"] = False
            self.save()
            return self.log(f"{day}: missed, the breakout was {int((t - broke[1]) / 60)} minutes old.")
        self.save()  # before the orders: after a crash here he skips the day, he never orders twice
        if broke:
            return self.market(t, broke[0])
        try:
            for side, price, sl in ((om.BUY, hi, lo), (om.SELL, lo, hi)):
                self.order(side, price, sl, orderType=om.STOP, stopPrice=price, stopLoss=sl, timeInForce=om.GOOD_TILL_DATE, expirationTimestamp=self.state["out"] * 1000)
            self.log(f"{day}: buy above {hi:.3f}, sell below {lo:.3f}.")
        except ApiError as e:
            self.log(f"{day}: a waiting order was refused ({e}).")
            self.changed = True
            r = self.link.ask(oa.ProtoOAReconcileReq(ctidTraderAccountId=self.id))
            if any(p.tradeData.label == LABEL for p in r.position):
                return
            for o in r.order:
                if o.tradeData.label == LABEL:
                    self.tolerate(oa.ProtoOACancelOrderReq(ctidTraderAccountId=self.id, orderId=o.orderId))
            if self.ask_price >= hi or self.bid <= lo:
                self.market(t, 1 if self.ask_price >= hi else -1)

    def market(self, t, d):
        hi, lo = self.state["hi"], self.state["lo"]
        level, sl = (hi, lo) if d > 0 else (lo, hi)
        price = self.ask_price if d > 0 else self.bid
        if (price - sl) * d <= 0.01:
            return self.log("Missed: price is already at the other side.")
        self.state["late"] = int(t - self.state["zero"])
        self.save()
        # A market order takes its stop as a distance. The next round puts it on the exact price.
        self.order(om.BUY if d > 0 else om.SELL, level, sl, orderType=om.MARKET, relativeStopLoss=round(abs(price - sl) * 1000) * 100)
        self.log(f"{self.state['day']}: already broken, {'bought' if d > 0 else 'sold'} at the market.")

    def order(self, side, level, sl, **kind):
        volume = int(rule.lots(level, sl) * self.symbol.lotSize + 0.5) // self.symbol.stepVolume * self.symbol.stepVolume
        if volume < self.symbol.minVolume:
            raise ApiError("TOO_SMALL", "the stop is too far away for the smallest size")
        self.link.ask(oa.ProtoOANewOrderReq(ctidTraderAccountId=self.id, symbolId=self.symbol.symbolId, tradeSide=side, volume=volume, label=LABEL, **kind))

    # ---------- the log ----------
    def book(self, t):
        """Rebuilds today's trades from the fills cTrader reports. A trade is found again after a restart, only its spread can be missing."""
        st, by = self.state, {}
        r = self.link.ask(oa.ProtoOADealListReq(ctidTraderAccountId=self.id, fromTimestamp=st["zero"] * 1000, toTimestamp=int(t * 1000) + 60000, maxRows=500))
        for d in r.deal:
            if d.symbolId == self.symbol.symbolId and d.dealStatus in (om.FILLED, om.PARTIALLY_FILLED):
                by.setdefault(d.positionId, []).append(d)
        before = json.dumps(self.trades)
        # Only the first position of the day is the trade. A second one means both sides filled at once, and sync closes it.
        for pid, deals in sorted(by.items(), key=lambda x: min(d.executionTimestamp for d in x[1]))[:1]:
            opens, closes = [d for d in deals if not d.HasField("closePositionDetail")], [d for d in deals if d.HasField("closePositionDetail")]
            if not opens or not st.get("hi"):
                continue
            avg = lambda ds: sum(d.executionPrice * d.filledVolume for d in ds) / sum(d.filledVolume for d in ds)
            size = lambda ds: sum(d.filledVolume for d in ds)
            d = 1 if opens[0].tradeSide == om.BUY else -1
            key, level = f"{self.secrets['account']}-{pid}", st["hi"] if d > 0 else st["lo"]
            old = self.trades.get(key, {})
            entry, ms = avg(opens), min(x.executionTimestamp for x in opens)
            row = {"day": st["day"], "account": self.secrets["account"], "side": "long" if d > 0 else "short", "lots": round(size(opens) / self.symbol.lotSize, 2), "level": level,
                   "entry": round(entry, 5), "entry_cost_pips": rule.cost_pips(d, level, entry, True), "entry_time": ms // 1000, "late_seconds": st.get("late"),
                   "entry_spread_pips": old.get("entry_spread_pips") if old.get("entry_spread_pips") is not None else self.spread_at(ms)}
            if closes and size(closes) >= size(opens):
                out, ms = avg(closes), max(x.executionTimestamp for x in closes)
                timed = ms >= st["out"] * 1000 - 3000  # their clock can differ a little from ours
                wanted = st.get("out_bid") if timed else (st["lo"] if d > 0 else st["hi"])
                det = [x.closePositionDetail for x in closes]
                money = lambda f: sum(getattr(x, f) / 10 ** x.moneyDigits for x in det)
                row.update({"exit_kind": "time" if timed else "stop", "exit_wanted": wanted, "exit": round(out, 5), "exit_time": ms // 1000,
                            "exit_cost_pips": None if wanted is None else rule.cost_pips(d, wanted, out, False),
                            "exit_spread_pips": old.get("exit_spread_pips") if old.get("exit_spread_pips") is not None else self.spread_at(ms),
                            "commission_usd": round(money("commission"), 2), "net_usd": round(money("grossProfit") + money("commission") + money("swap"), 2)})
            self.trades[key] = row
            if "exit" in row and "exit" not in old:
                self.tell(f"Yen {row['side']} {row['day']}: in {row['entry']} (wanted {level}, cost {row['entry_cost_pips']} pip), out {row['exit']} by {row['exit_kind']} (cost {row['exit_cost_pips']} pip), net ${row['net_usd']}.")
        if json.dumps(self.trades) != before:
            write_json(self.data / "trades.json", self.trades)
            with open(self.data / "trades.csv", "w", newline="") as f:
                w = csv.DictWriter(f, COLUMNS)
                w.writeheader()
                w.writerows(sorted(self.trades.values(), key=lambda x: x["entry_time"]))

    def note_spread(self, t, wanted):
        m = int(t // 60)
        if self.minute is None:
            self.minute = m
        if m == self.minute:
            return
        if wanted and self.spreads:
            path = self.data / "spreads.csv"
            path.parent.mkdir(parents=True, exist_ok=True)
            new = not path.exists()
            with open(path, "a", newline="") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["unix_minute", "median_pips", "max_pips", "quotes"])
                w.writerow([self.minute * 60, round(statistics.median(self.spreads), 2), round(max(self.spreads), 2), len(self.spreads)])
        self.minute, self.spreads = m, []

    # ---------- forever ----------
    def run(self):
        wait, told = 5, None
        while True:
            try:
                self.connect()
                wait = 5
                while True:
                    self.link.pump(0.5)
                    self.step()
            except (ApiError, OSError) as e:
                today = rule.clock(self.now())[0]
                if isinstance(e, ApiError) and told != today:
                    told = today
                    self.tell(f"Yen cost bot can't trade: {e}")
                else:
                    self.log(f"Connection lost: {e}. Trying again in {wait} s.")
            finally:
                if self.link:
                    self.link.close()
                    self.link = None
            time.sleep(wait)
            wait = min(wait * 2, 900 if rule.clock(self.now())[2] else 3600)
