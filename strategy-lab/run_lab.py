#!/usr/bin/env python3
"""Strategy lab CLI. Research only: no command here places an order.

    python3 run_lab.py research                   # 1,000 ideas, judged in parallel
    python3 run_lab.py research --minutes 60      # keep going for an hour
    python3 run_lab.py research --n 10 --scout grok
    python3 run_lab.py morning                    # regime + forward tests + brain + board
    python3 run_lab.py status                     # the funnel and the survivors
    python3 run_lab.py show HASH                  # one strategy, every critic line
    python3 run_lab.py promote HASH               # forward-test a flagged one by hand
    python3 run_lab.py board | brain              # rebuild just that
    python3 run_lab.py serve --bind 192.168.2.37  # the board on the LAN (never the internet)

Settings are environment variables (see lab/config.py); the units read the same
env files as the momentum bot.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def _load_env_files():
    """Same files, same order as the momentum bot: later wins, real env wins."""
    for p in (Path("/etc/momentum-bot.env"), Path.home() / ".config/momentum/momentum.env"):
        try:
            for line in p.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip().removeprefix("export ").strip()
                    os.environ.setdefault(k, v.strip().strip('"').strip("'"))
        except OSError:
            pass


_load_env_files()

from lab import board, brain, config, data, db, dsl, forward, regime, research  # noqa: E402


def _notify(text: str):
    if not config.DISCORD_WEBHOOK:
        return
    try:
        import requests
        requests.post(config.DISCORD_WEBHOOK, json={"content": text[:1900]}, timeout=15)
    except Exception as e:
        print(f"discord: {e}", file=sys.stderr)


def cmd_research(a, c):
    import time
    px, src = data.load_prices()
    print(f"prices: {src}, {px.index[0].date()} .. {px.index[-1].date()}, {px.shape[1]} ETFs, "
          f"{a.workers or research.workers()} worker(s)")
    stop = time.time() + a.minutes * 60 if a.minutes else 0
    total = {}
    rounds = 0
    while True:
        rounds += 1
        seed = None if a.seed is None else a.seed + rounds
        tally = research.cycle(c, px, a.n, a.scout, seed, n_workers=a.workers)
        print(f"round {rounds}: {tally}")
        for k, v in tally.items():
            total[k] = total.get(k, 0) + v
        if not stop or time.time() >= stop or a.scout == "grok" or not tally.get("dead", 0) + tally.get("screened", 0):
            break
    f = research.funnel(c)
    if rounds > 1:
        print(f"this run: {total}")
    print(f"all time: tested {f['tested']} (+{f['screened']} screened out for too few trades), "
          f"dead {f['dead']}, flagged {f['flagged']}, passed {f['passed']}")
    with db.task(c, "librarian", "rebuild brain + board") as t:
        t["result"] = {"notes": brain.build(c), "board": board.build(c, px)}
    if total.get("passed"):
        _notify(f"Strategy lab: {total['passed']} new survivor(s) frozen for forward testing. "
                f"All time {f['passed']} passed of {f['tested']}.")


def cmd_morning(a, c):
    px, src = data.load_prices()
    with db.task(c, "regime", "morning macro check") as t:
        r = regime.check(px)
        regime.save(c, r)
        t["result"] = {"label": r["label"], "score": r["score"]}
    print(f"regime {r['date']}: {r['label']} ({r['score']:+d}) " +
          "; ".join(f"{k} {v['value']}" for k, v in r["signals"].items()))
    with db.task(c, "forward", "update paper forward tests") as t:
        res = forward.update_all(c, px)
        t["result"] = {"running": len(res)}
    for x in res:
        print(f"forward {x['hash']}: {x['days']} days, equity {x['equity']:.2f}"
              + (f"  RETIRED: {x['note']}" if x.get("status") == "retired" else ""))
        if x.get("status") == "retired":
            _notify(f"Strategy lab: forward test {x['hash']} retired. {x['note']}")
    with db.task(c, "librarian", "rebuild brain + board") as t:
        t["result"] = {"notes": brain.build(c), "board": board.build(c, px)}
    print(f"prices: {src}. board: {config.BOARD_HTML}")


def cmd_status(a, c):
    f = research.funnel(c)
    print(f"tested {f['tested']} · dead {f['dead']} · flagged {f['flagged']} · passed {f['passed']}"
          f" · screened {f['screened']} · errors {f['error']}")
    for k, v in f["kills"].items():
        print(f"  killed by {k}: {v}")
    rows = c.execute("SELECT f.*, s.spec FROM forward f JOIN strategies s USING(hash)").fetchall()
    for r in rows:
        print(f"  forward {r['hash']} {r['status']:8s} since {r['registered']}  {r['days']}d  "
              f"{r['equity'] / r['capital'] - 1:+.2%}  {dsl.describe(json.loads(r['spec']))}")
    reg = c.execute("SELECT * FROM regime ORDER BY date DESC LIMIT 1").fetchone()
    if reg:
        print(f"regime {reg['date']}: {reg['label']} ({reg['score']:+d})")


def cmd_show(a, c):
    r = c.execute("SELECT * FROM strategies WHERE hash LIKE ?", (a.hash + "%",)).fetchone()
    if not r:
        sys.exit("no such strategy")
    print(dsl.describe(json.loads(r["spec"])))
    print(f"verdict {r['verdict']}  (trial {r['trials_at_test']}, DSR {r['dsr']})  source {r['source']}")
    for line in json.loads(r["reasons"] or "[]"):
        print("  " + line)
    print(json.dumps(json.loads(r["spec"]), indent=2))


def cmd_promote(a, c):
    """Forward-test a flagged strategy by hand. Recorded as such: it did not
    clear the critic, a person chose to watch it anyway."""
    r = c.execute("SELECT * FROM strategies WHERE hash LIKE ?", (a.hash + "%",)).fetchone()
    if not r or r["verdict"] not in ("flagged", "passed"):
        sys.exit("only a flagged (or passed) strategy can be forward-tested")
    px, _ = data.load_prices()
    forward.register(c, r["hash"], px.index[-1], json.loads(r["is_metrics"])["max_dd"])
    c.execute("UPDATE forward SET note=COALESCE(note, ?) WHERE hash=?",
              ("promoted by hand from flagged" if r["verdict"] == "flagged" else None, r["hash"]))
    c.commit()
    print(f"{r['hash']} frozen for forward testing from {px.index[-1].date()}")


def cmd_serve(a, c):
    import functools
    import http.server
    board.build(c, data.load_prices()[0])
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(config.BOARD_HTML.parent))
    print(f"http://{a.bind}:{a.port}/board.html  (LAN only; do not port-forward this)")
    http.server.ThreadingHTTPServer((a.bind, a.port), h).serve_forever()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("research")
    r.add_argument("--n", type=int, default=1000, help="ideas per round")
    r.add_argument("--minutes", type=float, default=0,
                   help="keep drawing rounds until this much time has passed (random scout only)")
    r.add_argument("--workers", type=int, default=None, help="judging processes (default: cores - 1)")
    r.add_argument("--scout", choices=["random", "grok"], default="random")
    r.add_argument("--seed", type=int, default=None)
    sub.add_parser("morning")
    sub.add_parser("status")
    s = sub.add_parser("show")
    s.add_argument("hash")
    pr = sub.add_parser("promote")
    pr.add_argument("hash")
    sub.add_parser("board")
    sub.add_parser("brain")
    v = sub.add_parser("serve")
    v.add_argument("--bind", default=os.environ.get("LAB_BIND", "127.0.0.1"))
    v.add_argument("--port", type=int, default=int(os.environ.get("LAB_PORT", 6768)))
    a = p.parse_args(argv)
    c = db.connect()
    if a.cmd == "board":
        print(board.build(c, data.load_prices()[0]))
    elif a.cmd == "brain":
        print(f"{brain.build(c)} strategy notes in {config.BRAIN_DIR}")
    else:
        {"research": cmd_research, "morning": cmd_morning, "status": cmd_status,
         "show": cmd_show, "promote": cmd_promote, "serve": cmd_serve}[a.cmd](a, c)


if __name__ == "__main__":
    main()
