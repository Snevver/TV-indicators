#!/usr/bin/env python3
"""Daily top-up for the Simulate page's price data.

export_for_claude.py rebuilds the whole ~1,000-ticker survivorship-bias-free
history from scratch -- a few minutes, tens of MB -- which is overkill just to
keep the Simulate page's date picker current, since that page only ever reads
the 40 UNIVERSE tickers plus SPY (see simulate.py). This fetches only those 41,
appends whatever bars are newer than what's on disk, and exits in seconds.

No git commit: this is meant to run on the mini PC via a systemd timer (same
place momentum_bot.py already calls yfinance daily), writing straight to the
path the web app reads. simulate.py notices the new mtime and reloads itself,
so no restart is needed either.

    stock-momentum/bot/.venv/bin/python _data-export/refresh_daily.py
"""
from __future__ import annotations

import gzip
import os
import sys

import pandas as pd
import yfinance as yf

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "stock-momentum", "web"))
from simulate import UNIVERSE, DATA        # noqa: E402  the same 40 names, same path

SP = os.path.join(DATA, "sp500_daily.csv.gz")
ET = os.path.join(DATA, "etfs_daily.csv.gz")


def _write_checked(df: pd.DataFrame, path: str) -> None:
    """Write via a temp file in the same directory and prove it reads back
    before replacing the original -- see export_for_claude.py's write_checked,
    which this mirrors."""
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False, compression="gzip")
    try:
        with gzip.open(tmp, "rt") as fh:
            rows = sum(1 for _ in fh)
    except Exception as exc:                               # noqa: BLE001
        os.unlink(tmp)
        raise SystemExit(f"{path}: wrote a .gz that will not read back ({exc})")
    if rows < 2:
        os.unlink(tmp)
        raise SystemExit(f"{path}: wrote an empty file, nothing replaced")
    os.replace(tmp, path)


def _merge(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Old rows plus new ones, newer bar wins on an overlapping day."""
    return (pd.concat([old, new], ignore_index=True)
            .drop_duplicates(subset=["time", "ticker"], keep="last")
            .sort_values(["time", "ticker"], ignore_index=True))


def _fetch(tickers: list[str], since: pd.Timestamp) -> pd.DataFrame:
    """[time, ticker, open, high, low, close, volume] for bars after `since`.

    Asks from 6 days before `since` -- covers a long weekend or holiday --
    then the merge's drop_duplicates discards whatever was already on disk.
    """
    start = (since - pd.Timedelta(days=6)).date().isoformat()
    raw = yf.download(tickers, start=start, group_by="ticker", progress=False,
                       threads=True, auto_adjust=True)
    frames = []
    for t in tickers:
        try:
            sub = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
            sub = sub.dropna(how="all")
        except (KeyError, ValueError):
            continue
        if sub.empty:
            continue
        df = sub.reset_index().rename(columns={
            "Date": "time", "Open": "open", "High": "high", "Low": "low",
            "Close": "close", "Volume": "volume"})
        df.insert(1, "ticker", t)
        frames.append(df[["time", "ticker", "open", "high", "low", "close", "volume"]])
    return (pd.concat(frames, ignore_index=True) if frames
            else pd.DataFrame(columns=["time", "ticker", "open", "high", "low",
                                        "close", "volume"]))


def _refresh(path: str, tickers: list[str], cols: list[str]) -> None:
    old = pd.read_csv(path)
    old["time"] = pd.to_datetime(old["time"])
    last = old["time"].max()

    new = _fetch(tickers, last)
    new = new[new["time"] > last][cols]
    if cols == ["time", "ticker", "close"]:
        new = new.assign(close=new["close"].round(4))
    if new.empty:
        print(f"{path}: already current ({last.date()})")
        return

    merged = _merge(old, new)
    _write_checked(merged, path)
    print(f"{path}: +{len(merged) - len(old)} rows, "
          f"now through {merged['time'].max().date()}")


def main() -> int:
    _refresh(SP, UNIVERSE, ["time", "ticker", "close"])
    _refresh(ET, ["SPY"], ["time", "ticker", "open", "high", "low", "close", "volume"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
