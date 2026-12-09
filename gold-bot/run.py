#!/usr/bin/env python3
"""Mr Gold, the gold Fib pullback paper bot.

  python run.py once                 # one cycle now, print what the bot sees
  python run.py run                  # every hour, forever (dry-run, or IBKR paper if GOLDBOT_MODE=ibkr)
  python run.py web --host 0.0.0.0   # dashboard on :6771 (LAN only, read-only)
  python run.py seed data.csv       # start the bar cache from a Dukascopy m5 export (optional)
  python run.py ibkr-check           # connect to IB Gateway (paper) and print account + contract, no orders
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
STATE = Path(os.environ.get("GOLDBOT_STATE", HERE / "state"))
WEB = HERE / "web"
SHARED = HERE.parent / "vwap-bot" / "web"  # three.js and fonts, shared with the :6770 dashboard


def load_env():
    f = Path.home() / ".config/gold-bot/gold-bot.env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.split(" #")[0].strip().strip('"'))


def broker_for(cfg):
    if cfg["mode"] != "ibkr":
        return None
    from goldbot.ibkr import PaperBroker
    return PaperBroker()


def serve(host: str, port: int):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, b: bytes, ct: str, cache=False):
            self.send_response(200)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(b)))
            if cache:
                self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/api/state":
                f = STATE / "gold.json"
                return self._send(f.read_bytes() if f.exists() else b"{}", "application/json")
            if path in ("/", "/index.html"):
                return self._send((WEB / "gold.html").read_bytes(), "text/html; charset=utf-8")
            if path.startswith(("/vendor/", "/fonts/")):
                root = (SHARED / path.split("/")[1]).resolve()
                f = (SHARED / path.lstrip("/")).resolve()
                if f.is_file() and root in f.parents:
                    ct = {".js": "text/javascript; charset=utf-8", ".woff2": "font/woff2"}.get(f.suffix, "text/plain")
                    return self._send(f.read_bytes(), ct, cache=True)
            self.send_error(404)

    httpd = ThreadingHTTPServer((host, port), H)
    print(f"Mr Gold dashboard on http://{host}:{port}", flush=True)
    httpd.serve_forever()


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("once"); sp.add_parser("run"); sp.add_parser("ibkr-check")
    sd = sp.add_parser("seed"); sd.add_argument("csv")
    w = sp.add_parser("web"); w.add_argument("--host", default="127.0.0.1"); w.add_argument("--port", type=int, default=6771)
    a = ap.parse_args()
    load_env()
    from goldbot import bot
    if a.cmd == "web":
        return serve(a.host, a.port)
    if a.cmd == "seed":
        from goldbot import feed
        h = feed.seed(Path(a.csv), STATE / "xauusd_1h.csv")
        return print(f"cache: {len(h)} 1h bars {h.index[0]} .. {h.index[-1]}")
    cfg = bot.config()
    if a.cmd == "ibkr-check":
        from goldbot.ibkr import PaperBroker
        b = PaperBroker()
        print(f"connected, paper account {b.account}, equity ${b.equity():,.2f}")
        print(f"contract {b.contract}\nmin size {b.min_size:g}, step {b.step:g}, tick {b.tick:g}")
        return
    STATE.mkdir(parents=True, exist_ok=True)
    if a.cmd == "once":
        p = bot.cycle(STATE, cfg, broker_for(cfg))
        print(json.dumps({k: p[k] for k in ("mode", "state", "line", "price", "trend", "atr", "last_bar", "equity", "pending", "open")}, indent=1))
        print(f"{len(p['trades'])} closed trades since {p['started']}")
        return
    bot.run_forever(STATE, cfg, broker_for(cfg))


if __name__ == "__main__":
    main()
