"""Daily price file for trade.snev.dev's Simulate tab (read-only, nothing comes back).

  python run.py push-prices            # fetch, build, send (systemd timer: weekdays 23:15)
  python run.py push-prices --check    # fetch + compare with data/ibs_replay.csv.gz, send nothing
  python run.py push-prices --dry-run  # fetch + build, print a summary, send nothing

Same columns as the Replay file data/ibs_replay.csv.gz: time,ticker,open,high,low,close,irx
  SPY QQQ IWM DIA MDY: Yahoo daily bars, dividend/split-adjusted (OHLC x adjclose / close), from 2002;
                       irx = ^IRX close that day (13-week T-bill, for CFD financing), carried forward.
  DAX: ^GDAXI from 2003-01-02.   EURUSD: EURUSD=X close (USD per EUR).
A bar of a session that has not closed yet is left out. The local Replay file is not touched.
Sent as kind "prices" to TRADE_PUSH_URL, signed like push.py.
"""
from __future__ import annotations

import base64
import gzip
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

ETFS = ["SPY", "QQQ", "IWM", "DIA", "MDY"]
FROM = {"ETF": "2002-01-01", "DAX": "2003-01-02", "EURUSD": "2005-01-01"}
HERE = Path(__file__).resolve().parent.parent
REPLAY = HERE / "data" / "ibs_replay.csv.gz"


def daily(sym: str, adjust: bool) -> pd.DataFrame:
    """All daily bars of one Yahoo symbol, indexed by exchange-local date, closed sessions only."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?period1=946684800&period2={int(time.time()) + 86400}&interval=1d&events=div%7Csplit"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    r = json.load(urllib.request.urlopen(req, timeout=30))["chart"]["result"][0]
    q, m = r["indicators"]["quote"][0], r["meta"]
    tz = m.get("exchangeTimezoneName", "America/New_York")
    d = pd.DataFrame({k: q[k] for k in ("open", "high", "low", "close")},
                     index=pd.to_datetime(r["timestamp"], unit="s", utc=True).tz_convert(tz).normalize().tz_localize(None))
    if adjust:
        adj = pd.Series(r["indicators"]["adjclose"][0]["adjclose"], index=d.index, dtype=float)
        f = adj / d.close
        d[["open", "high", "low", "close"]] = d[["open", "high", "low", "close"]].mul(f, axis=0)
    d = d.dropna()
    d = d[~d.index.duplicated(keep="last")]
    end = m.get("currentTradingPeriod", {}).get("regular", {}).get("end")
    if end and end > time.time():  # today's session still running: its bar is not a close yet
        today = pd.Timestamp(end, unit="s", tz="UTC").tz_convert(tz).normalize().tz_localize(None)
        d = d[d.index < today]
    return d


def build() -> pd.DataFrame:
    irx = daily("^IRX", False).close
    parts = []
    for t in ETFS:
        d = daily(t, True).loc[FROM["ETF"]:]
        d["irx"] = irx.reindex(d.index).ffill()
        parts.append(d.assign(ticker=t))
    parts.append(daily("^GDAXI", False).loc[FROM["DAX"]:].assign(ticker="DAX", irx=float("nan")))
    parts.append(daily("EURUSD=X", False).loc[FROM["EURUSD"]:].assign(ticker="EURUSD", irx=float("nan")))
    out = pd.concat(parts)
    out.index.name = "time"
    out = out.reset_index()[["time", "ticker", "open", "high", "low", "close", "irx"]]
    out["time"] = out.time.dt.strftime("%Y-%m-%d")
    for t in ETFS + ["DAX", "EURUSD"]:
        n = (out.ticker == t).sum()
        if n < 1000:
            raise RuntimeError(f"only {n} rows for {t}")
    return out


def csv_gz(df: pd.DataFrame) -> bytes:
    buf = io.StringIO()
    df.to_csv(buf, index=False, lineterminator="\n")
    return gzip.compress(buf.getvalue().encode(), mtime=0)


def check(df: pd.DataFrame, path: Path = REPLAY) -> int:
    """Largest relative close difference vs the Replay file on the days both have (adjusted prices drift a
    little after each dividend; DAX and EURUSD should be ~0)."""
    old = pd.read_csv(path)
    worst = 0.0
    for t, g in df.groupby("ticker"):
        o = old[old.ticker == t].set_index("time").close
        n = g.set_index("time").close
        both = o.index.intersection(n.index)
        diff = (n[both] / o[both] - 1).abs()
        print(f"{t:7} new {len(n):5} rows {n.index[0]}..{n.index[-1]}  overlap {len(both):5}  max diff {diff.max():.4%}  median {diff.median():.4%}")
        worst = max(worst, float(diff.median()))
    return 0 if worst < 0.01 else 1


def push_prices(check_only: bool = False, dry_run: bool = False) -> int:
    import os

    from .push import sign
    df = build()
    if check_only:
        return check(df)
    gz = csv_gz(df)
    body = json.dumps({"schema": 1, "kind": "prices", "data": {"csv_gz_b64": base64.b64encode(gz).decode()}},
                      separators=(",", ":")).encode()
    print(f"prices: {len(df)} rows, last {df.time.max()}, {len(gz) / 1e6:.2f} MB gzipped, body {len(body) / 1e6:.2f} MB", flush=True)
    if dry_run:
        return 0
    url, secret = os.environ.get("TRADE_PUSH_URL"), os.environ.get("TRADE_PUSH_SECRET", "")
    if not url or len(secret) < 32:
        print("prices: TRADE_PUSH_URL / TRADE_PUSH_SECRET (32+ chars) not set; nothing sent", flush=True)
        return 1
    ts = str(int(time.time()))
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "trade-pusher/1",
        "X-Trade-Timestamp": ts, "X-Trade-Signature": sign(secret, ts, body)})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            print(f"prices: {r.status} {r.read()[:200].decode(errors='replace')}", flush=True)
            return 0
    except urllib.error.HTTPError as e:
        print(f"prices: HTTP {e.code} {e.read()[:300].decode(errors='replace')}", flush=True)
    except Exception as e:
        print(f"prices failed: {e}", flush=True)
    return 1
