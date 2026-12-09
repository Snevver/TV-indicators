"""1-hour XAUUSD bid bars from Dukascopy's free datafeed: the same source as the research data.

Finished days come from the day's 1-minute candle file, today's finished hours from the hourly
tick files. Flat minutes with zero volume (market closed) are dropped, as in the research export.
No account or key needed. Bars are cached in a CSV so a restart only fetches what's new.
"""
from __future__ import annotations

import lzma
import struct
import time
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd

BASE = "https://datafeed.dukascopy.com/datafeed/XAUUSD"
POINT = 1000.0  # XAUUSD prices are stored as integers x 1000


def _get(url: str) -> bytes | None:
    """Bytes of a .bi5 file (empty for a closed-market hour); None if not published yet."""
    for attempt in range(4):
        time.sleep(0.5)  # be gentle: Dukascopy blocks bursts of requests for a while
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 gold-bot"})
            with urllib.request.urlopen(req, timeout=30) as r:
                b = r.read()
            return lzma.decompress(b) if b else b""
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 429:  # rate limited: retrying now only extends the block; the bot tries again later
                raise RuntimeError("Dukascopy rate limit (HTTP 429), will retry in a few minutes") from None
            time.sleep(2 * (attempt + 1))
        except (urllib.error.URLError, TimeoutError, lzma.LZMAError):
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Dukascopy unreachable: {url}")


def _path(day: pd.Timestamp) -> str:
    return f"{BASE}/{day.year}/{day.month - 1:02d}/{day.day:02d}"  # months are 0-based


def day_minutes(day: pd.Timestamp) -> pd.DataFrame | None:
    raw = _get(f"{_path(day)}/BID_candles_min_1.bi5")
    if raw is None:
        return None
    rows = [struct.unpack(">5if", raw[i:i + 24]) for i in range(0, len(raw), 24)]
    df = pd.DataFrame(rows, columns=["s", "open", "close", "low", "high", "volume"])
    df = df[df.volume > 0]
    df.index = day + pd.to_timedelta(df.s, unit="s")
    return df[["open", "high", "low", "close"]] / POINT


def hour_bar(hour: pd.Timestamp):
    """(open, high, low, close) of the bid in one hour, () if no ticks, None if not published."""
    raw = _get(f"{_path(hour)}/{hour.hour:02d}h_ticks.bi5")
    if raw is None:
        return None
    bids = [struct.unpack(">3I2f", raw[i:i + 20])[2] / POINT for i in range(0, len(raw), 20)]
    return (bids[0], max(bids), min(bids), bids[-1]) if bids else ()


def to_hours(m: pd.DataFrame) -> pd.DataFrame:
    return m.resample("1h", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()


def seed(m5_csv: Path, cache: Path, days: int = 150):
    """Start the cache from a research export (timestamp,open,high,low,close in ms), so the first
    run fetches only the days after it instead of ~150 files."""
    d = pd.read_csv(m5_csv); d.index = pd.to_datetime(d.timestamp, unit="ms", utc=True)
    h = to_hours(d[["open", "high", "low", "close"]])
    h = h[h.index >= h.index[-1].normalize() - pd.Timedelta(days=days)]
    h.index.name = "time"
    cache.parent.mkdir(parents=True, exist_ok=True)
    h.to_csv(cache)
    return h


def update(cache: Path, days: int = 150, now: pd.Timestamp | None = None) -> pd.DataFrame:
    """Finished 1h bars for the last `days` days, newest included.

    Only hours after the last cached bar are fetched. If Dukascopy fails half-way, what was
    fetched is kept and saved; the caller sees the last bar is stale and tries again later."""
    now = (now or pd.Timestamp.now(tz="UTC")).floor("h")  # the hour that is still running is excluded
    today = now.normalize()
    old = pd.read_csv(cache, index_col=0, parse_dates=True) if cache.exists() else pd.DataFrame()
    nxt = today - pd.Timedelta(days=days)  # first hour we still need
    if len(old):
        old.index = pd.to_datetime(old.index, utc=True)
        nxt = max(nxt, old.index[-1] + pd.Timedelta(hours=1))
    parts = [old] if len(old) else []
    err = None
    try:
        d = nxt.normalize()
        while d <= today:
            # a whole past day still missing: one minute-candle file; otherwise hourly tick files
            m = day_minutes(d) if d < today and nxt <= d else None
            if m is not None:
                parts.append(to_hours(m))
            else:
                rows = {}
                for h in range(24):
                    hr = d + pd.Timedelta(hours=h)
                    if hr < nxt:
                        continue
                    if hr >= now:
                        break
                    b = hour_bar(hr)
                    if b is None:
                        break
                    if b:
                        rows[hr] = b
                if rows:
                    parts.append(pd.DataFrame.from_dict(rows, orient="index", columns=["open", "high", "low", "close"]))
            d += pd.Timedelta(days=1)
    except RuntimeError as e:  # keep what we have
        err = e
    if not parts:
        raise err or RuntimeError("no gold bars")
    df = pd.concat([p for p in parts if len(p)]).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    df = df[(df.index >= today - pd.Timedelta(days=days)) & (df.index < now)]
    df.index.name = "time"
    cache.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(cache)
    if err:
        print(f"feed: {err} (kept {len(df)} bars, last {df.index[-1]})", flush=True)
    return df
