"""Forward testing: survivors are frozen (pre-registered) the day they pass and
then paper-traded on prices that did not exist when they were chosen.

Paper only. Nothing here talks to a broker. The forward equity is the frozen
spec run over the days after registration, with the same t+1 execution and
costs as the backtest, so a missed day changes nothing. Each change of weight
after registration is logged as a paper trade at that day's close.
"""
from __future__ import annotations

import json
import time

import pandas as pd

from . import backtest, config, dsl


def register(c, h: str, last_date, bt_max_dd: float):
    c.execute("""INSERT OR IGNORE INTO forward(hash, registered, status, capital, equity, days,
                 bt_max_dd, updated) VALUES(?,?,?,?,?,0,?,?)""",
              (h, pd.Timestamp(last_date).strftime("%Y-%m-%d"), "running",
               config.FORWARD_CAPITAL, config.FORWARD_CAPITAL, bt_max_dd, time.time()))


def update_all(c, px: pd.DataFrame) -> list[dict]:
    out = []
    for row in c.execute("SELECT f.*, s.spec FROM forward f JOIN strategies s USING(hash) "
                         "WHERE f.status='running'").fetchall():
        spec = json.loads(row["spec"])
        start = pd.Timestamp(row["registered"]) + pd.Timedelta(days=1)
        if start > px.index[-1]:
            out.append({"hash": row["hash"], "days": 0, "equity": row["capital"]})
            continue
        bt = backtest.run(spec, px, start)
        r, held = bt["ret"], bt["w"]
        eq = row["capital"] * float((1 + r).prod())
        m = bt["metrics"]
        status, note = "running", None
        if m["days"] >= 20 and m["max_dd"] > config.FORWARD_DD_RETIRE_X * (row["bt_max_dd"] or 1):
            status, note = "retired", (f"paper drawdown {m['max_dd']:.0%} > "
                                       f"{config.FORWARD_DD_RETIRE_X:g}x backtest {row['bt_max_dd']:.0%}")
        c.execute("""UPDATE forward SET equity=?, days=?, sharpe=?, max_dd=?, status=?, note=?,
                     updated=? WHERE hash=?""",
                  (eq, m["days"], m["sharpe"], m["max_dd"], status, note, time.time(), row["hash"]))
        # Paper trades: weight changes after registration. held is "weight in
        # force on day d", which was decided at the close of the day before.
        w = dsl.target_weights(spec, px)
        last_px = px.ffill()          # a holiday gap in one ETF is not a missing price
        w = w.loc[pd.Timestamp(row["registered"]):]
        prev = w.shift(1)
        prev.iloc[0] = 0.0  # registration day: start from cash
        for d, rw in w.iterrows():
            for t, v in rw.items():
                pv = prev.at[d, t]
                if abs(v - pv) > 1e-9:
                    c.execute("INSERT OR IGNORE INTO paper_trades VALUES(?,?,?,?,?,?)",
                              (row["hash"], d.strftime("%Y-%m-%d"), t, float(pv), float(v),
                               float(last_px.at[d, t])))
        out.append({"hash": row["hash"], "days": m["days"], "equity": eq, "status": status, "note": note})
    c.commit()
    return out
