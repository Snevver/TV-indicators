"""One research cycle: scout -> backtester/critic -> librarian (lessons) ->
forward-test registration for survivors. Every step is a row on the board.

Judging is the slow part and each idea is independent, so it runs in worker
processes. Writing stays in this process, in the order the ideas were drawn,
and each idea is judged against the trial count it would have had in a
one-at-a-time run, so the deflated-Sharpe bar is the same either way."""
from __future__ import annotations

import json
import os
import time
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp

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


def _save(c, spec, h, n, v, source):
    c.execute("INSERT INTO strategies(hash,spec,family,ukey,source,created) VALUES(?,?,?,?,?,?)",
              (h, json.dumps(spec), spec["family"], dsl.universe_key(spec["universe"]), source, time.time()))
    if v.get("error"):
        c.execute("UPDATE strategies SET verdict='error', reasons=? WHERE hash=?", (json.dumps([v["error"]]), h))
        return
    # Dead rows are the vast majority (hundreds of thousands a night), so they
    # keep only what the lab reads back: the Sharpe (for the trial variance),
    # the worst fall and trade count, and the reason it died. Survivors keep
    # everything, including the thresholds that judged them.
    dead = v["verdict"] == "dead"
    ism = v["is"]
    if dead and ism:
        ism = {k: round(ism[k], 4) for k in ("sharpe", "max_dd", "trades") if k in ism}
    c.execute("""UPDATE strategies SET verdict=?, killed_by=?, reasons=?, is_metrics=?,
                 oos_metrics=?, dsr=?, trials_at_test=?, thresholds=? WHERE hash=?""",
              (v["verdict"], v["killed_by"], json.dumps(v["reasons"][-1:] if dead else v["reasons"]),
               json.dumps(ism) if ism else None,
               json.dumps(v["oos"]) if v["oos"] else None,
               v["dsr"], n, None if dead else json.dumps(thresholds()), h))
    if v["verdict"] == "dead":
        record_lesson(c, spec, v["killed_by"], v["reasons"][-1])


def test_one(c, spec: dict, px, source: str) -> dict:
    why = spec.pop("why", "")
    spec = dsl.validate(spec)
    h = dsl.spec_hash(spec)
    if db.known(c, h):
        return {"hash": h, "verdict": "duplicate"}
    n = db.trials(c) + 1          # this one counts
    with db.task(c, "critic", dsl.describe(spec), {"hash": h}) as t:
        v = critic.judge(spec, px, n, db.is_sharpes(c))
        _save(c, spec, h, n, v, source + (f": {why}" if why else ""))
        if v["verdict"] == "passed":
            forward.register(c, h, px.index[-1], v["is"]["max_dd"])
        c.commit()
        t["result"] = {"verdict": v["verdict"], "killed_by": v["killed_by"]}
    return {"hash": h, **v}


# ------------------------------------------------------------ parallel judging
_PX = None


def _init(px):
    global _PX
    _PX = px


def _judge(args):
    spec, n, sharpes = args
    try:
        return critic.judge(spec, _PX, n, sharpes)
    except Exception as e:  # one bad idea must not take the batch down
        return {"error": f"{type(e).__name__}: {e}"}


def workers() -> int:
    w = int(os.environ.get("LAB_WORKERS", 0) or 0)
    return w if w > 0 else max(1, (os.cpu_count() or 2) - 1)


def cycle(c, px, n: int, scout_kind: str = "random", seed=None, log=print, n_workers=None) -> dict:
    with db.task(c, "scout", f"{scout_kind}: {n} ideas") as t:
        if scout_kind == "grok":
            ideas, info = scout.grok_ideas(c, n)
            t["result"] = {"ideas": len(ideas), **info}
        else:
            ideas = scout.random_ideas(c, n, seed)
            t["result"] = {"ideas": len(ideas)}
    tally = {"dead": 0, "screened": 0, "flagged": 0, "passed": 0, "error": 0}
    if not ideas:
        return tally
    whys = [i.pop("why", "") for i in ideas]
    ideas = [dsl.validate(i) for i in ideas]
    base, sharpes = db.trials(c), db.is_sharpes(c)
    # Trial number for each idea as if run one at a time. Ideas screened out on
    # trade count do not count, which we only learn afterwards; assuming every
    # one counts makes the bar slightly higher than needed, never lower.
    jobs = [(s, base + i + 1, sharpes) for i, s in enumerate(ideas)]
    nw = n_workers or workers()
    t0 = time.time()
    with db.task(c, "critic", f"judge {len(ideas)} ideas on {nw} worker(s)") as t:
        if nw > 1 and len(ideas) > 8:
            ctx = mp.get_context("fork") if "fork" in mp.get_all_start_methods() else None
            with ProcessPoolExecutor(nw, mp_context=ctx, initializer=_init, initargs=(px,)) as ex:
                verdicts = list(ex.map(_judge, jobs, chunksize=max(1, len(jobs) // (nw * 8))))
        else:
            _init(px)
            verdicts = [_judge(j) for j in jobs]
        for spec, why, (_, k, _), v in zip(ideas, whys, jobs, verdicts):
            h = dsl.spec_hash(spec)
            _save(c, spec, h, k, v, scout_kind + (f": {why}" if why else ""))
            if v.get("error"):
                tally["error"] += 1
                log(f"  error  {dsl.describe(spec)}: {v['error']}")
                continue
            key = "screened" if v["killed_by"] == "min_trades" else v["verdict"]
            tally[key] += 1
            if v["verdict"] == "passed":
                forward.register(c, h, px.index[-1], v["is"]["max_dd"])
            if v["verdict"] in ("passed", "flagged"):
                log(f"  {v['verdict']:7s} {dsl.describe(spec)}  IS Sharpe {v['is']['sharpe']:.2f}  "
                    f"DSR {v['dsr']:.2f}  holdout {v['oos']['sharpe']:.2f}")
        c.commit()
        t["result"] = {**tally, "seconds": round(time.time() - t0, 1)}
    tally["seconds"] = round(time.time() - t0, 1)
    return tally


def funnel(c) -> dict:
    rows = dict(c.execute("SELECT verdict, COUNT(*) FROM strategies GROUP BY verdict").fetchall())
    screened = c.execute("SELECT COUNT(*) FROM strategies WHERE killed_by='min_trades'").fetchone()[0]
    kills = dict(c.execute("SELECT killed_by, COUNT(*) FROM strategies WHERE verdict='dead' "
                           "AND killed_by!='min_trades' GROUP BY killed_by ORDER BY 2 DESC").fetchall())
    return {"tested": sum(v for k, v in rows.items() if k and k != "error") - screened,
            "screened": screened,
            "dead": rows.get("dead", 0) - screened, "flagged": rows.get("flagged", 0),
            "passed": rows.get("passed", 0), "error": rows.get("error", 0), "kills": kills}
