"""SQLite store the dashboard reads: trades, bars, bot settings and live status.

Two books, two files: state/paper.db (what the paper bot did) and
state/backtest.db (a backtest written out so you can browse it in the same UI).
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from .rules import Config, default_bots

SCHEMA = """
create table if not exists trades(
  id integer primary key, bot text, day text, side text, strategy text, reason text,
  entry_time text, exit_time text, strike real, contracts int, entry_px real, exit_px real,
  exit_reason text, pnl real, pnl_pct real, und_entry real, und_exit real, und_move_bps real,
  held_min int, detail text, contract text default '');
create index if not exists trades_day on trades(day);
create table if not exists bars(ts text primary key, day text, open real, high real, low real,
  close real, volume real, ema9 real, ema21 real, ema50 real, vwap real, rsi real);
create index if not exists bars_day on bars(day);
create table if not exists bots(name text primary key, config text);
create table if not exists status(name text primary key, updated real, body text);
create table if not exists meta(k text primary key, v text);
"""

TRADE_COLS = ["bot", "day", "side", "strategy", "reason", "entry_time", "exit_time", "strike", "contracts",
              "entry_px", "exit_px", "exit_reason", "pnl", "pnl_pct", "und_entry", "und_exit", "und_move_bps",
              "held_min", "detail", "contract"]


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists()
        self.db = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.execute("pragma journal_mode=wal")
        if new:  # only a brand-new book gets the default bots; an emptied one stays empty
            for c in default_bots():
                self.save_bot(c)

    # bots
    def bots(self) -> list[Config]:
        rows = self.db.execute("select config from bots order by rowid").fetchall()
        return [Config.from_dict(json.loads(r["config"])) for r in rows]

    def save_bot(self, cfg: Config):
        self.db.execute("insert or replace into bots(name, config) values(?,?)",
                        (cfg.name, json.dumps(cfg.to_dict())))
        self.db.commit()

    def replace_bots(self, cfgs: list[Config]):
        self.db.execute("delete from bots")
        for c in cfgs:
            self.save_bot(c)

    # trades
    def add_trade(self, t: dict):
        t = dict(t)
        t["detail"] = json.dumps(t.get("detail") or {})
        t.setdefault("contract", "")
        self.db.execute(f"insert into trades({','.join(TRADE_COLS)}) values({','.join('?' * len(TRADE_COLS))})",
                        [t.get(c) for c in TRADE_COLS])
        self.db.commit()

    def trades(self, start: str = "0000", end: str = "9999") -> list[dict]:
        rows = self.db.execute("select * from trades where day between ? and ? order by entry_time desc",
                               (start, end)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d["detail"] or "{}")
            out.append(d)
        return out

    def daily_totals(self) -> dict[str, float]:
        return {r[0]: r[1] for r in self.db.execute("select day, sum(pnl) from trades group by day")}

    def clear_trades(self):
        self.db.execute("delete from trades")
        self.db.commit()

    # bars (with indicators) for the chart
    def put_bars(self, df):
        cols = ["open", "high", "low", "close", "volume", "ema9", "ema21", "ema50", "vwap", "rsi"]
        rows = [(ts.isoformat(), str(r.day), *[float(getattr(r, c)) for c in cols])
                for ts, r in zip(df.index, df.itertuples())]
        self.db.executemany("insert or replace into bars values(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        self.db.commit()

    def bars(self, day: str) -> list[dict]:
        return [dict(r) for r in self.db.execute("select * from bars where day=? order by ts", (day,))]

    def days(self) -> list[str]:
        return [r[0] for r in self.db.execute("select distinct day from bars order by day")]

    # live status per bot
    def set_status(self, name: str, body: dict):
        self.db.execute("insert or replace into status values(?,?,?)", (name, time.time(), json.dumps(body)))
        self.db.commit()

    def status(self) -> dict:
        return {r["name"]: dict(json.loads(r["body"]), updated=r["updated"])
                for r in self.db.execute("select * from status")}

    def meta(self, k: str, v: str | None = None):
        if v is None:
            r = self.db.execute("select v from meta where k=?", (k,)).fetchone()
            return r[0] if r else None
        self.db.execute("insert or replace into meta values(?,?)", (k, v))
        self.db.commit()
