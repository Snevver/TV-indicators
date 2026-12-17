#!/usr/bin/env python3
"""Tuesday Tom + Steady Eddie (IBKR PAPER) and their dashboard.

  python run.py combo                    # the bot: IBS + DAX Tuesday (Tom) and SXR8 (Eddie)
  python run.py web --host 0.0.0.0       # space dashboard on :6770 (LAN only!)
  python run.py lab                      # Lab universe: fetch yesterday's prices (systemd timer, daily)
  python run.py push [--dry-run]         # send a read-only snapshot to trade.snev.dev (systemd timer, 5 min)
  python run.py push-prices [--check]    # send daily prices for trade.snev.dev's Simulate (systemd timer, weekdays)
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
STATE = Path(os.environ.get("VWAPBOT_STATE", HERE / "state"))


def load_env():
    for f in (Path("/etc/vwap-bot.env"), Path.home() / ".config/vwap-bot/vwap-bot.env"):
        if f.exists():
            for line in f.read_text().splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"'))


def main():
    load_env()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("combo"); sub.add_parser("lab")
    sub.add_parser("push").add_argument("--dry-run", action="store_true")
    p = sub.add_parser("push-prices"); p.add_argument("--dry-run", action="store_true"); p.add_argument("--check", action="store_true")
    p = sub.add_parser("web"); p.add_argument("--host", default="127.0.0.1"); p.add_argument("--port", type=int, default=6770)
    a = ap.parse_args()
    if a.cmd == "combo":
        from vwapbot.combo import run_combo
        run_combo(STATE / "ibs.json", STATE / "combo_book.json")
    elif a.cmd == "push":
        from vwapbot.push import push
        raise SystemExit(push(STATE, a.dry_run))
    elif a.cmd == "push-prices":
        from vwapbot.prices import push_prices
        raise SystemExit(push_prices(a.check, a.dry_run))
    elif a.cmd == "lab":
        from vwapbot import lab
        lab.update(STATE)
    else:
        from vwapbot.web import serve
        serve(STATE, a.host, a.port)


if __name__ == "__main__":
    main()
