"""Alpaca market data for the combo bot (IBS_ALPACA_* keys, read only: no Alpaca orders)."""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

import pandas as pd

from .data import NY, regular_session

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
