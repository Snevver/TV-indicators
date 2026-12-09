"""Send Mr Gold's orders to an IBKR PAPER account through IB Gateway (ib_async).

Safety, on purpose and not configurable:
  - only the paper ports 4002 (IB Gateway) and 7497 (TWS) are accepted;
  - after connecting, every account must be a paper account (id starts with "DU"),
    otherwise the bot disconnects and stops.

What it does each hour: place the pending limit order as a bracket (entry limit, stop, target),
cancel orders the rule no longer wants, and close a position after 48 hours like the backtest.
Untested against a live gateway until Sven's paper account exists: run `python run.py ibkr-check`
first and read what it prints.
"""
from __future__ import annotations

import math
import os

import pandas as pd

PAPER_PORTS = (4002, 7497)
REF = "mrgold:"


class PaperBroker:
    def __init__(self):
        from ib_async import IB, Contract  # imported here so dry-run needs no extra package
        port = int(os.environ.get("IBKR_PORT", "4002"))
        if port not in PAPER_PORTS:
            raise SystemExit(f"Refusing port {port}: Mr Gold only talks to paper ports {PAPER_PORTS}.")
        self.ib = IB()
        self.ib.connect(os.environ.get("IBKR_HOST", "127.0.0.1"), port,
                        clientId=int(os.environ.get("IBKR_CLIENT_ID", "17")), timeout=20)
        accts = self.ib.managedAccounts()
        if not accts or not all(a.startswith("DU") for a in accts):
            self.ib.disconnect()
            raise SystemExit(f"Refusing accounts {accts}: not an IBKR paper account (paper ids start with DU).")
        self.account = accts[0]
        c = Contract(symbol="XAUUSD", secType="CFD", exchange="SMART", currency="USD")
        self.ib.qualifyContracts(c)
        det = self.ib.reqContractDetails(c)[0]
        self.contract, self.tick = c, float(det.minTick or 0.01)  # ib_async returns Decimals
        self.min_size = float(det.minSize or 1)
        self.step = float(det.sizeIncrement or 1)
        self.opened_at: dict[str, str] = {}

    def _connected(self):
        if not self.ib.isConnected():
            self.ib.connect(os.environ.get("IBKR_HOST", "127.0.0.1"), int(os.environ.get("IBKR_PORT", "4002")),
                            clientId=int(os.environ.get("IBKR_CLIENT_ID", "17")), timeout=20)

    def bars(self, days: int = 5) -> pd.DataFrame:
        """Finished 1h BID bars from IBKR: the backup when Dukascopy is slow or blocked."""
        self._connected()
        b = self.ib.reqHistoricalData(self.contract, "", f"{days} D", "1 hour", "BID", False, formatDate=2)
        df = pd.DataFrame([(x.date, float(x.open), float(x.high), float(x.low), float(x.close)) for x in b],
                          columns=["time", "open", "high", "low", "close"]).set_index("time")
        df.index = pd.to_datetime(df.index, utc=True)
        return df[df.index < pd.Timestamp.now(tz="UTC").floor("h")]

    def equity(self) -> float:
        v = [x for x in self.ib.accountSummary(self.account) if x.tag == "NetLiquidation"]
        return float(v[0].value) if v else float("nan")

    def _px(self, v: float) -> float:
        return round(round(v / self.tick) * self.tick, 6)

    def _qty(self, risk_usd: float, dist: float) -> float:
        q = math.floor(risk_usd / dist / self.step) * self.step
        return q if q >= self.min_size else 0.0

    def sync(self, p: dict) -> dict:
        self._connected()
        ib = self.ib
        eq = self.equity()
        pos = float(sum(x.position for x in ib.positions(self.account) if x.contract.conId == self.contract.conId))
        working = [t for t in ib.openTrades() if t.order.orderRef.startswith(REF)]
        want = {} if pos else {o["key"]: o for o in p["pending"] if not o["blocked"]}
        notes = []
        # cancel entry orders the rule no longer wants (expired, filled in the sim elsewhere, day stop)
        for t in working:
            if t.order.parentId == 0 and t.order.orderRef[len(REF):] not in want and t.orderStatus.status not in ("Filled",):
                ib.cancelOrder(t.order); notes.append(f"cancelled {t.order.orderRef}")
        have = {t.order.orderRef[len(REF):] for t in working}
        for key, o in want.items():
            if key in have:
                continue
            # size off Mr Gold's own notional account (GOLD_START_EQUITY + his results), not the
            # paper balance: paper accounts start at 1M, which would make the results unrealistic
            qty = self._qty(p["risk"] * p["equity"], abs(o["entry"] - o["stop"]))
            if not qty:
                notes.append(f"skipped {key}: 0.5% risk buys less than the minimum size {self.min_size:g}")
                continue
            action = "BUY" if o["side"] == "LONG" else "SELL"
            br = ib.bracketOrder(action, qty, self._px(o["entry"]), self._px(o["target"]), self._px(o["stop"]))
            gtd = pd.Timestamp(o["expires"]).strftime("%Y%m%d %H:%M:%S") + " UTC"
            for od in br:
                od.orderRef = REF + key; od.account = self.account
                od.tif = "GTD" if od is br.parent else "GTC"
                if od is br.parent:
                    od.goodTillDate = gtd
                ib.placeOrder(self.contract, od)
            notes.append(f"placed {action} {qty:g} @ {o['entry']}")
        # time exit after 48 hours, like the backtest
        if pos:
            first = self.opened_at.setdefault("t", pd.Timestamp.now(tz="UTC").isoformat())
            if pd.Timestamp.now(tz="UTC") - pd.Timestamp(first) >= pd.Timedelta(hours=48):
                for t in working:
                    ib.cancelOrder(t.order)
                from ib_async import MarketOrder
                ib.placeOrder(self.contract, MarketOrder("SELL" if pos > 0 else "BUY", abs(pos)))
                notes.append("48h time exit"); self.opened_at.clear()
        else:
            self.opened_at.clear()
        ib.sleep(2)
        return {"account": self.account, "equity": eq, "position_oz": pos, "notes": notes,
                "working": len(working)}
