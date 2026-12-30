"""Runs the real bot over a real socket against a fake cTrader server with a clock we move by hand. python -m unittest"""
import json
import socket
import struct
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

import rule
from bot import Bot, LABEL
from ctrader import ApiError, Link, TYPES
from messages import OpenApiCommonMessages_pb2 as common, OpenApiMessages_pb2 as oa, OpenApiModelMessages_pb2 as om
from run import report

T = lambda s: int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())
ZERO, OUT = T("2027-01-12T04:00"), T("2027-01-12T16:00")  # 06:00 and 18:00 on the New York + 7 hours clock
HI, LO = 150.5, 150.0


class Server:
    def __init__(self, live=False):
        self.t, self.quote, self.live, self.bars1, self.refused = ZERO + 10, (150.2, 150.202), live, [], None
        self.orders, self.positions, self.deals, self.ids, self.seen, self.slip = {}, {}, [], 100, [], 0.0
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.lock, self.conn = threading.RLock(), None
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.conn, f = conn, conn.makefile("rb")
            try:
                self.talk(f)
            finally:
                conn.close()
                f.close()  # a mistake in here ends the test at once

    def talk(self, f):
        while head := f.read(4):
            m = common.ProtoMessage.FromString(f.read(struct.unpack(">I", head)[0]))
            body = TYPES[m.payloadType].FromString(m.payload)
            with self.lock:
                self.seen.append(type(body).__name__)
                a = self.answer(body)
                for x in a if isinstance(a, list) else [a]:
                    if x is not None:
                        self.push(x, m.clientMsgId)

    def push(self, x, mid=""):
        raw = common.ProtoMessage(payloadType=x.payloadType, payload=x.SerializeToString(), clientMsgId=mid).SerializeToString()
        self.conn.sendall(struct.pack(">I", len(raw)) + raw)

    def spot(self, only_bid=False):
        q = dict(bid=round(self.quote[0] * 1e5)) if only_bid else dict(bid=round(self.quote[0] * 1e5), ask=round(self.quote[1] * 1e5))
        self.push(oa.ProtoOASpotEvent(ctidTraderAccountId=1, symbolId=4, timestamp=self.t * 1000, **q))

    def event(self, kind):
        return oa.ProtoOAExecutionEvent(ctidTraderAccountId=1, executionType=kind)

    def deal(self, pid, side, volume, price, close=None):
        self.ids += 1
        d = om.ProtoOADeal(dealId=self.ids, orderId=1, positionId=pid, volume=volume, filledVolume=volume, symbolId=4, createTimestamp=self.t * 1000, executionTimestamp=self.t * 1000, executionPrice=price, tradeSide=side, dealStatus=om.FILLED, moneyDigits=2)
        if close:
            p = self.positions.pop(pid)
            gross = (price - p.price) * (1 if p.tradeData.tradeSide == om.BUY else -1) * volume / 100 / price
            d.closePositionDetail.CopyFrom(om.ProtoOAClosePositionDetail(entryPrice=p.price, grossProfit=round(gross * 100), swap=0, commission=-round(500 * volume / 1e7), balance=5000000, moneyDigits=2))
        self.deals.append(d)

    def open(self, side, volume, price, sl):
        self.ids += 1
        td = om.ProtoOATradeData(symbolId=4, volume=volume, tradeSide=side, openTimestamp=self.t * 1000, label=LABEL)
        self.positions[self.ids] = om.ProtoOAPosition(positionId=self.ids, tradeData=td, positionStatus=1, swap=0, price=price, stopLoss=sl)
        self.deal(self.ids, side, volume, price)

    def move(self, t, bid, ask):
        """New price: fills waiting orders and stops with `slip`, then sends the quote."""
        with self.lock:
            self.t, self.quote, hit = t, (bid, ask), False
            for pid, p in list(self.positions.items()):
                long = p.tradeData.tradeSide == om.BUY
                if (bid <= p.stopLoss) if long else (ask >= p.stopLoss):
                    self.deal(pid, om.SELL if long else om.BUY, p.tradeData.volume, p.stopLoss - self.slip * (1 if long else -1), True)
                    hit = True
            for oid, o in list(self.orders.items()):
                buy = o.tradeData.tradeSide == om.BUY
                if (ask >= o.stopPrice) if buy else (bid <= o.stopPrice):
                    del self.orders[oid]
                    self.open(o.tradeData.tradeSide, o.tradeData.volume, o.stopPrice + self.slip * (1 if buy else -1), o.stopLoss)
                    hit = True
            self.spot()
            if hit:
                self.push(self.event(om.ORDER_FILLED))

    def answer(self, m):
        me = dict(ctidTraderAccountId=1)
        if isinstance(m, common.ProtoHeartbeatEvent):
            return None
        if isinstance(m, oa.ProtoOAApplicationAuthReq):
            return oa.ProtoOAApplicationAuthRes()
        if isinstance(m, oa.ProtoOARefreshTokenReq):
            return oa.ProtoOARefreshTokenRes(accessToken="new", tokenType="bearer", expiresIn=2628000, refreshToken="new-r")
        if isinstance(m, oa.ProtoOAGetAccountListByAccessTokenReq):
            return oa.ProtoOAGetAccountListByAccessTokenRes(accessToken=m.accessToken, ctidTraderAccount=[om.ProtoOACtidTraderAccount(ctidTraderAccountId=1, isLive=self.live, traderLogin=777)])
        if isinstance(m, oa.ProtoOAAccountAuthReq):
            return oa.ProtoOAAccountAuthRes(**me)
        if isinstance(m, oa.ProtoOASymbolsListReq):
            return oa.ProtoOASymbolsListRes(symbol=[om.ProtoOALightSymbol(symbolId=1, symbolName="EURUSD"), om.ProtoOALightSymbol(symbolId=4, symbolName="USDJPY")], **me)
        if isinstance(m, oa.ProtoOASymbolByIdReq):
            return oa.ProtoOASymbolByIdRes(symbol=[om.ProtoOASymbol(symbolId=4, digits=3, pipPosition=2, lotSize=10000000, stepVolume=100000, minVolume=100000, maxVolume=10 ** 9)], **me)
        if isinstance(m, oa.ProtoOATraderReq):
            return oa.ProtoOATraderRes(trader=om.ProtoOATrader(ctidTraderAccountId=1, balance=5000000, depositAssetId=1, moneyDigits=2, brokerName="fake"), **me)
        if isinstance(m, oa.ProtoOASubscribeSpotsReq):
            self.push(oa.ProtoOASubscribeSpotsRes(**me), "")
            self.spot()
            return oa.ProtoOASubscribeSpotsRes(**me)
        if isinstance(m, oa.ProtoOAReconcileReq):
            return oa.ProtoOAReconcileRes(position=list(self.positions.values()), order=list(self.orders.values()), **me)
        if isinstance(m, oa.ProtoOADealListReq):
            return oa.ProtoOADealListRes(deal=[d for d in self.deals if m.fromTimestamp <= d.executionTimestamp <= m.toTimestamp], hasMore=False, **me)
        if isinstance(m, oa.ProtoOAGetTrendbarsReq):
            b = [(ZERO - 10800 + i * 300, HI if i == 7 else 150.3, LO if i == 20 else 150.1) for i in range(36)] if m.period == om.M5 else self.bars1
            return oa.ProtoOAGetTrendbarsRes(timestamp=0, period=m.period, symbolId=4, trendbar=[om.ProtoOATrendbar(volume=1, low=round(l * 1e5), deltaHigh=round((h - l) * 1e5), utcTimestampInMinutes=t // 60) for t, h, l in b], **me)
        if isinstance(m, oa.ProtoOANewOrderReq):
            if m.orderType == om.STOP and self.refused == m.tradeSide:
                return oa.ProtoOAOrderErrorEvent(errorCode="TRADING_BAD_STOPS", description="price passed", **me)
            if m.orderType == om.MARKET:
                assert not m.HasField("stopLoss")
                price, d = (self.quote[1], 1) if m.tradeSide == om.BUY else (self.quote[0], -1)
                self.open(m.tradeSide, m.volume, price, price - d * m.relativeStopLoss / 1e5)
                return [self.event(om.ORDER_ACCEPTED), self.event(om.ORDER_FILLED)]
            self.ids += 1
            td = om.ProtoOATradeData(symbolId=4, volume=m.volume, tradeSide=m.tradeSide, label=m.label)
            self.orders[self.ids] = om.ProtoOAOrder(orderId=self.ids, tradeData=td, orderType=m.orderType, orderStatus=1, stopPrice=m.stopPrice, stopLoss=m.stopLoss, expirationTimestamp=m.expirationTimestamp)
            return self.event(om.ORDER_ACCEPTED)
        if isinstance(m, oa.ProtoOACancelOrderReq):
            if not self.orders.pop(m.orderId, None):
                return oa.ProtoOAOrderErrorEvent(errorCode="ORDER_NOT_FOUND", **me)
            return self.event(om.ORDER_CANCELLED)
        if isinstance(m, oa.ProtoOAAmendPositionSLTPReq):
            self.positions[m.positionId].stopLoss = m.stopLoss
            return self.event(om.ORDER_REPLACED)
        if isinstance(m, oa.ProtoOAClosePositionReq):
            long = self.positions[m.positionId].tradeData.tradeSide == om.BUY
            self.deal(m.positionId, om.SELL if long else om.BUY, m.volume, self.quote[0] if long else self.quote[1], True)
            return [self.event(om.ORDER_ACCEPTED), self.event(om.ORDER_FILLED)]
        raise AssertionError(type(m).__name__)


class BotTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def start(self, server, expires=60):
        self.s = server
        self.addCleanup(server.sock.close)
        p = Path(self.dir.name) / "secrets.json"
        p.write_text(json.dumps(dict(client_id="a", client_secret="b", access_token="c", refresh_token="d", expires=ZERO + expires * 86400, account=777)))
        return self.again()

    def again(self):
        b = Bot(Path(self.dir.name) / "secrets.json", self.dir.name, lambda f: Link(f, self.s.sock.getsockname(), tls=False), lambda: self.s.t)
        b.log = lambda text: None
        b.connect()
        self.addCleanup(b.link.close)
        self.go(b)
        return b

    def go(self, b, n=6):
        for _ in range(n):
            b.link.pump(0.02)
            b.step()

    def move(self, b, *a):
        self.s.move(*a)
        self.go(b)

    def trade(self, b):
        self.assertEqual(len(b.trades), 1)
        return next(iter(b.trades.values()))

    def test_a_day_with_a_time_exit(self):
        b = self.start(Server())
        self.assertEqual(sorted((o.stopPrice, o.stopLoss, o.tradeData.volume, o.expirationTimestamp) for o in self.s.orders.values()), [(150.0, 150.5, 4500000, OUT * 1000), (150.5, 150.0, 4500000, OUT * 1000)])  # 0.45 lot, as Frank
        self.s.slip = 0.004
        self.move(b, ZERO + 3600, 150.503, 150.506)
        self.assertEqual((len(self.s.orders), len(self.s.positions)), (0, 1))  # the sell order is gone
        self.move(b, OUT + 1, 151.0, 151.003)
        self.assertEqual(self.s.positions, {})
        t = self.trade(b)
        self.assertEqual([t[k] for k in ("side", "lots", "entry", "entry_cost_pips", "exit_kind", "exit_wanted", "exit", "exit_cost_pips", "commission_usd")], ["long", 0.45, 150.504, 0.4, "time", 151.0, 151.0, 0.0, -2.25])
        self.assertAlmostEqual(t["entry_spread_pips"], 0.3)
        self.assertFalse(b.state["active"])
        self.go(b)
        self.assertEqual(len(self.s.orders) + len(self.s.positions), 0)  # nothing new after 18:00

    def test_a_short_that_hits_its_stop_and_no_second_trade(self):
        b = self.start(Server())
        self.s.slip = 0.01
        self.move(b, ZERO + 60, 149.99, 149.993)
        self.move(b, ZERO + 600, 150.5, 150.503)
        t = self.trade(b)
        self.assertEqual([t[k] for k in ("side", "entry_cost_pips", "exit_kind", "exit_cost_pips", "exit")], ["short", 1.0, "stop", 1.0, 150.51])
        self.assertLess(t["net_usd"], -150)
        self.move(b, ZERO + 900, 149.9, 149.903)
        self.assertEqual(self.s.positions, {})

    def test_restart_with_an_open_trade(self):
        b = self.start(Server())
        self.move(b, ZERO + 60, 150.51, 150.513)
        b.link.close()
        b = self.again()
        self.assertEqual((len(self.s.orders), len(self.s.positions), self.s.seen.count("ProtoOANewOrderReq")), (0, 1, 2))
        self.move(b, OUT, 150.8, 150.803)
        self.assertEqual(self.trade(b)["exit_kind"], "time")

    def test_stopped_out_while_the_bot_was_off(self):
        b = self.start(Server())
        self.move(b, ZERO + 60, 150.51, 150.513)
        b.link.close()
        with self.s.lock:
            pid, p = next(iter(self.s.positions.items()))
            self.s.t = ZERO + 5000
            self.s.deal(pid, om.SELL, p.tradeData.volume, 149.98, True)
            self.s.t += 120
        t = self.trade(self.again())
        self.assertEqual((t["exit_kind"], t["exit_cost_pips"], t["exit_spread_pips"]), ("stop", 2.0, None))

    def test_already_broken_goes_to_the_market_with_the_exact_stop(self):
        s = Server()
        s.quote, s.bars1 = (150.52, 150.523), [(ZERO, 150.53, 150.4)]
        b = self.start(s)
        p = next(iter(s.positions.values()))
        self.assertEqual((p.price, p.stopLoss), (150.523, 150.0))
        self.assertEqual(b.state["late"], 10)

    def test_old_breakout_is_missed(self):
        s = Server()
        s.t, s.bars1 = ZERO + 1800, [(ZERO + 60, 150.53, 150.4)]
        self.start(s)
        self.assertEqual((s.orders, s.positions), ({}, {}))

    def test_refused_waiting_order_leaves_nothing_behind(self):
        s = Server()
        s.refused = om.SELL
        self.start(s)
        self.assertEqual((s.orders, s.positions, s.seen.count("ProtoOANewOrderReq")), ({}, {}, 2))

    def test_both_sides_filled_keeps_one(self):
        b = self.start(Server())
        with self.s.lock:
            self.s.orders.clear()
            self.s.open(om.BUY, 4500000, 150.5, 150.0)
            self.s.open(om.SELL, 4500000, 150.0, 150.5)
            self.s.push(self.s.event(om.ORDER_FILLED))
        self.go(b)
        self.assertEqual([p.tradeData.tradeSide for p in self.s.positions.values()], [om.BUY])

    def test_live_account_is_refused_and_token_is_renewed(self):
        with self.assertRaisesRegex(ApiError, "LIVE_ACCOUNT"):
            self.start(Server(live=True), expires=3)
        saved = Path(self.dir.name) / "secrets.json"
        self.assertEqual(json.loads(saved.read_text())["refresh_token"], "new-r")
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)

    def test_rule(self):
        self.assertEqual(rule.clock(T("2027-07-12T03:00"))[:2], ("2027-07-12", 360))  # summer time
        self.assertEqual(rule.at(ZERO + 77, rule.OUT), OUT)
        self.assertEqual(rule.lots(150.5, 150.0), 0.45)

    def test_report(self):
        row = lambda i, o, kind="stop", late=None: dict(entry_cost_pips=i, exit_cost_pips=o, exit_kind=kind, late_seconds=late, lots=0.5, commission_usd=-2.5)
        text = report([row(0.4, 0.6), row(0.2, 0.0, "time"), row(9, 9, late=300), row(1, None, "time")])
        for part in ("2 of 60", "2 left out", "per trade: 0.60 pip", "$5.00 per lot"):
            self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main()
