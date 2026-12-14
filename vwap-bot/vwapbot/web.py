"""Dashboard server: stdlib only. Serves web/hq.html (the space dashboard) and a small read-only JSON API.

Plain HTTP with no login: keep it on your LAN (default bind is localhost).
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


WEB = Path(__file__).resolve().parent.parent / "web"


def make_handler(state: Path):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            b = json.dumps(obj, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _file(self, f: Path, cache: bool = False):
            b = f.read_bytes()
            ct = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                  ".woff2": "font/woff2"}.get(f.suffix, "text/plain; charset=utf-8")
            self.send_response(200)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(b)))
            if cache:
                self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/api/summary":  # the old options bots are gone; the page still asks
                return self._json({"book": "paper", "books": ["paper"], "bots": [], "status": {}, "trades": [], "days": [], "report": None})
            if u.path == "/api/sxr8":  # Steady Eddie's wall chart: SXR8 daily closes, cached 10 min
                import time
                if time.time() - _px_cache.get("ts", 0) > 600:
                    try:
                        from .combo import yahoo
                        _px_cache.update(ts=time.time(), series=yahoo("SXR8.DE")[0])
                    except Exception:
                        _px_cache["ts"] = time.time()
                return self._json(_px_cache.get("series", []))
            if u.path == "/api/ibs":
                f = state / "ibs.json"
                rows = json.loads(f.read_text()) if f.exists() else []
                return self._json(rows + _now_row(state, rows))
            if u.path == "/api/replay":  # IBS 5-ETF replay over history (simulated, not the paper account)
                from . import replay
                try:
                    return self._json(replay.run(q.get("start", "2020-01-01"), q.get("end", "2030-01-01"), start_eur=min(max(float(q.get("eur", 6000)), 100), 1e7), monthly=min(max(float(q.get("month", 100)), 0), 1e6)))
                except (ValueError, FileNotFoundError) as e:
                    return self._json({"error": str(e)}, 400)
            if u.path == "/api/lab":  # Lab universe: UNPROVEN simulated ledgers (live from 2026-12-11, or any history range)
                from . import lab
                try:
                    out = lab.run(state, q.get("start", lab.LAB_START), q.get("end", "2030-01-01"),
                                              min(max(float(q.get("eur", lab.START_EUR)), 100), 1e7), min(max(float(q.get("month", lab.MONTHLY)), 0), 1e6), q.get("slim") == "1")
                    return self._json({k: v for k, v in out.items() if q.get("only") in (None, k)})
                except (ValueError, FileNotFoundError) as e:
                    return self._json({"error": str(e)}, 400)
            if u.path in ("/", "/hq", "/index.html", "/lab"):
                return self._file(WEB / "hq.html")
            if u.path.startswith(("/vendor/", "/fonts/")):
                f = (WEB / u.path.lstrip("/")).resolve()
                root = (WEB / u.path.split("/")[1]).resolve()
                if f.is_file() and root in f.parents:
                    return self._file(f, cache=True)
            self._json({"error": "not found"}, 404)

    return H


_px_cache: dict = {}


def _live(sym: str) -> float | None:
    """Live price from Yahoo, cached 5 min per symbol (None if Yahoo fails)."""
    import time
    t, px = _px_cache.get("live", {}).get(sym, (0, None))
    if time.time() - t > 300:
        try:
            from .combo import yahoo
            px = yahoo(sym)[1]
        except Exception:
            pass
        _px_cache.setdefault("live", {})[sym] = (time.time(), px)
    return px


def _now_row(state, rows) -> list:
    """Right now: both halves valued at live prices (Tom's open ETFs and DAX, Eddie's SXR8), fees included.
    Marked live=True; the bot never reads it. Also added on a trading day after 21:50 while Tom holds something."""
    import pandas as pd
    bf, hf = state / "combo_book.json", state / "hold_book.json"
    if not (bf.exists() and hf.exists()):
        return []
    bk, hb = json.loads(bf.read_text()), json.loads(hf.read_text())
    last = rows[-1] if rows else {}
    today = str(pd.Timestamp.now(tz="Europe/Amsterdam").date())
    qty = last.get("qty", {})
    if last.get("day") == today and not qty:
        return []
    fx = last.get("eurusd") or 1.08  # the bot's own IBKR rate, so cash and positions use the same rate
    open_, tom = {}, bk["cash"] + bk.get("usd", 0.0) / fx  # dollar side of the CFDs (see combo.usd_migrate)
    for s, q in qty.items():
        px = _live("EXS1.DE" if s == "DAX" else s)
        if px is None:  # no live price: the bot's own value stands
            tom = None
            break
        tom += q * px / (1 if s == "DAX" else fx)
        ent = bk.get("entry", {}).get(s)
        open_[s] = {"qty": q, "entry": ent, "px": round(px, 2),
                    "pnl": round((px - ent) * q / (1 if s == "DAX" else fx), 2) if ent else None}
    tom = round(bk["equity"] if tom is None else tom, 2)
    sx = _live("SXR8.DE") or 0.0
    hv = hb["cash"] + hb["qty"] * sx
    return [dict(last, day=today, live=True, equity=tom, mix_b=tom, mix_h=round(hv, 2), mix=round(tom + hv, 2),
                 b_in=bk["in"], h_in=hb["in"], start=bk.get("dep", 6000.0), hold_qty=hb["qty"], orders=[], open=open_,
                 fees_eur=round(bk["fees"], 2), realized=round(bk.get("realized", 0), 2),
                 open_fees=round(sum(bk.get("entry_fee", {}).values()) + ((bk.get("tt") or {}).get("fee", 0)), 2), spy=last.get("spy", 0), ibs=last.get("ibs", {}), held=last.get("held", []))]


def serve(state: Path, host: str = "127.0.0.1", port: int = 6770):
    httpd = ThreadingHTTPServer((host, port), make_handler(state))
    def warm():  # compute the Lab once at startup, so the first visit is fast
        try:
            from . import lab
            lab.run(state); lab.run(state, "2016-01-01", slim=True)
        except Exception as e:
            print(f"lab warm-up failed: {e}", flush=True)
    __import__("threading").Thread(target=warm, daemon=True).start()
    print(f"dashboard on http://{host}:{port}")
    httpd.serve_forever()
