"""SQLite store: the task board, every strategy ever tested, the lessons,
the forward tests and the morning regime checks. One file, state/lab.sqlite."""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY, role TEXT NOT NULL, status TEXT NOT NULL,
  title TEXT, payload TEXT, result TEXT,
  created REAL NOT NULL, finished REAL);
CREATE INDEX IF NOT EXISTS tasks_role ON tasks(role, status);

CREATE TABLE IF NOT EXISTS strategies (
  hash TEXT PRIMARY KEY, spec TEXT NOT NULL, family TEXT NOT NULL,
  ukey TEXT NOT NULL, source TEXT, created REAL NOT NULL,
  verdict TEXT,               -- dead | flagged | passed | error
  killed_by TEXT, reasons TEXT, is_metrics TEXT, oos_metrics TEXT,
  dsr REAL, trials_at_test INTEGER, thresholds TEXT);
CREATE INDEX IF NOT EXISTS strat_fam ON strategies(family, ukey, verdict);

CREATE TABLE IF NOT EXISTS lessons (
  family TEXT, ukey TEXT, test TEXT, n INTEGER NOT NULL, last REAL,
  example TEXT, PRIMARY KEY (family, ukey, test));

CREATE TABLE IF NOT EXISTS forward (
  hash TEXT PRIMARY KEY, registered TEXT NOT NULL, status TEXT NOT NULL,
  capital REAL NOT NULL, equity REAL, days INTEGER, sharpe REAL, max_dd REAL,
  bt_max_dd REAL, updated REAL, note TEXT);

CREATE TABLE IF NOT EXISTS paper_trades (
  hash TEXT, date TEXT, ticker TEXT, w_from REAL, w_to REAL, price REAL,
  PRIMARY KEY (hash, date, ticker));

CREATE TABLE IF NOT EXISTS regime (
  date TEXT PRIMARY KEY, label TEXT, score INTEGER, detail TEXT, checked REAL);
"""


def connect(path=None) -> sqlite3.Connection:
    path = path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(path))
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    return c


@contextmanager
def task(c: sqlite3.Connection, role: str, title: str, payload=None):
    """A row on the board for the duration of one unit of work. The body sets
    t["result"]; an exception marks the task failed and re-raises."""
    cur = c.execute("INSERT INTO tasks(role,status,title,payload,created) VALUES(?,?,?,?,?)",
                    (role, "running", title, json.dumps(payload) if payload is not None else None, time.time()))
    c.commit()
    t = {"id": cur.lastrowid, "result": None}
    try:
        yield t
    except Exception as e:
        c.execute("UPDATE tasks SET status='failed', result=?, finished=? WHERE id=?",
                  (f"{type(e).__name__}: {e}", time.time(), t["id"]))
        c.commit()
        raise
    c.execute("UPDATE tasks SET status='done', result=?, finished=? WHERE id=?",
              (json.dumps(t["result"]) if t["result"] is not None else None, time.time(), t["id"]))
    c.commit()


# An idea killed by min_trades never had its returns judged (the decision is on
# trade count alone), so it is not a trial for the deflated Sharpe: counting it
# would raise the bar for nothing. Everything else that got a verdict counts.
COUNTED = "verdict IS NOT NULL AND verdict!='error' AND COALESCE(killed_by,'')!='min_trades'"


def trials(c) -> int:
    return c.execute(f"SELECT COUNT(*) FROM strategies WHERE {COUNTED}").fetchone()[0]


def is_sharpes(c) -> list[float]:
    out = []
    for (m,) in c.execute(f"SELECT is_metrics FROM strategies WHERE is_metrics IS NOT NULL AND {COUNTED}"):
        try:
            out.append(json.loads(m)["sharpe"])
        except (KeyError, ValueError, TypeError):
            pass
    return out


def known(c, h: str) -> bool:
    return c.execute("SELECT 1 FROM strategies WHERE hash=?", (h,)).fetchone() is not None
