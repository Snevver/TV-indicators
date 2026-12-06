"""One research cycle: scout -> backtester/critic -> librarian (lessons) ->
forward-test registration for survivors. Every step is a row on the board."""
from __future__ import annotations

import datetime as dt
import json
import time

from . import config, critic, db, dsl, forward, scout


def record_lesson(c, spec: dict, test: str, why: str):
    c.execute("""INSERT INTO lessons(family, ukey, test, n, last, example) VALUES(?,?,?,1,?,?)
                 ON CONFLICT(family, ukey, test) DO UPDATE SET n=n+1, last=excluded.last,
                 example=excluded.example""",
              (spec["family"], dsl.universe_key(spec["universe"]), test, time.time(), why[:300]))


def thresholds() -> dict:
    keys = ["COST_BPS", "MIN_TRADES", "MIN_EXCESS_SHARPE", "DSR_PASS", "DSR_FLAG",
            "COST_STRESS_X", "NEIGHBOUR_KEEP", "BLOCK_YEARS", "BLOCK_WIN_SHARE", "MAX_DD",
            "IS_START", "IS_END"]
    return {k: getattr(config, k) for k in keys}


def test_one(c, spec: dict, px, source: str) -> dict:
    why = spec.pop("why", "")
    spec = dsl.validate(spec)
    h = dsl.spec_hash(spec)
    if db.known(c, h):
        return {"hash": h, "verdict": "duplicate"}
    c.execute("INSERT INTO strategies(hash,spec,family,ukey,source,created) VALUES(?,?,?,?,?,?)",
              (h, json.dumps(spec), spec["family"], dsl.universe_key(spec["universe"]),
               source + (f": {why}" if why else ""), time.time()))
    c.commit()
    n = db.trials(c) + 1          # this one counts
    with db.task(c, "critic", dsl.describe(spec), {"hash": h}) as t:
        try:
            v = critic.judge(spec, px, n, db.is_sharpes(c))
        except Exception as e:
            c.execute("UPDATE strategies SET verdict='error', reasons=? WHERE hash=?",
                      (json.dumps([f"{type(e).__name__}: {e}"]), h))
            c.commit()
            raise
        c.execute("""UPDATE strategies SET verdict=?, killed_by=?, reasons=?, is_metrics=?,
                     oos_metrics=?, dsr=?, trials_at_test=?, thresholds=? WHERE hash=?""",
                  (v["verdict"], v["killed_by"], json.dumps(v["reasons"]),
                   json.dumps(v["is"]) if v["is"] else None,
                   json.dumps(v["oos"]) if v["oos"] else None,
                   v["dsr"], n, json.dumps(thresholds()), h))
        if v["verdict"] == "dead":
            record_lesson(c, spec, v["killed_by"], v["reasons"][-1])
        elif v["verdict"] == "passed":
            forward.register(c, h, px.index[-1], v["is"]["max_dd"])
        c.commit()
        t["result"] = {"verdict": v["verdict"], "killed_by": v["killed_by"]}
    return {"hash": h, **v}


def cycle(c, px, n: int, scout_kind: str = "random", seed=None, log=print) -> dict:
    with db.task(c, "scout", f"{scout_kind}: {n} ideas") as t:
        if scout_kind == "grok":
            ideas, info = scout.grok_ideas(c, n)
            t["result"] = {"ideas": len(ideas), **info}
        else:
            ideas = scout.random_ideas(c, n, seed)
            t["result"] = {"ideas": len(ideas)}
    tally = {"dead": 0, "flagged": 0, "passed": 0, "error": 0, "duplicate": 0}
    for spec in ideas:
        desc = dsl.describe(dsl.validate(spec))
        try:
            r = test_one(c, spec, px, scout_kind)
        except Exception as e:
            tally["error"] += 1
            log(f"  error  {desc}: {type(e).__name__}: {e}")
            continue
        tally[r["verdict"]] += 1
        if r["verdict"] in ("passed", "flagged"):
            log(f"  {r['verdict']:7s} {desc}  IS Sharpe {r['is']['sharpe']:.2f}  DSR {r['dsr']:.2f}  "
                f"holdout {r['oos']['sharpe']:.2f}")
    return tally


def funnel(c) -> dict:
    rows = dict(c.execute("SELECT verdict, COUNT(*) FROM strategies GROUP BY verdict").fetchall())
    kills = dict(c.execute("SELECT killed_by, COUNT(*) FROM strategies WHERE verdict='dead' "
                           "GROUP BY killed_by ORDER BY 2 DESC").fetchall())
    return {"tested": sum(v for k, v in rows.items() if k and k != "error"),
            "dead": rows.get("dead", 0), "flagged": rows.get("flagged", 0),
            "passed": rows.get("passed", 0), "error": rows.get("error", 0), "kills": kills}
