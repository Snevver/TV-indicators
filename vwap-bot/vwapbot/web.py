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
            if u.path in ("/", "/hq", "/index.html"):
                return self._file(WEB / "hq.html")
            if u.path.startswith(("/vendor/", "/fonts/")):
                f = (WEB / u.path.lstrip("/")).resolve()
                root = (WEB / u.path.split("/")[1]).resolve()
                if f.is_file() and root in f.parents:
                    return self._file(f, cache=True)
            self._json({"error": "not found"}, 404)

    return H


_px_cache: dict = {}


def _now_row(state, rows) -> list:
    """Between daily updates: today's value of both halves from their books (no trading), so Tom and
    Eddie are on the floor from the start. Marked live=True; the bot never reads it."""
    import time
    import pandas as pd
    bf, hf = state / "combo_book.json", state / "hold_book.json"
    today = str(pd.Timestamp.now(tz="Europe/Amsterdam").date())
    if not (bf.exists() and hf.exists()) or (rows and rows[-1]["day"] == today):
        return []
    bk, hb = json.loads(bf.read_text()), json.loads(hf.read_text())
    if time.time() - _px_cache.get("t", 0) > 600:
        try:
            from .combo import yahoo
            _px_cache.update(t=time.time(), px=yahoo("SXR8.DE")[1])
        except Exception:
            _px_cache["t"] = time.time()
    hv = hb["cash"] + hb["qty"] * _px_cache.get("px", 0)
    last = rows[-1] if rows else {}
    return [dict(last, day=today, live=True, equity=bk["equity"], mix_b=bk["equity"], mix_h=round(hv, 2), mix=round(bk["equity"] + hv, 2),
                 b_in=bk["in"], h_in=hb["in"], start=bk.get("dep", 6000.0), hold_qty=hb["qty"], orders=[],
                 spy=last.get("spy", 0), ibs=last.get("ibs", {}), held=last.get("held", []))]


def serve(state: Path, host: str = "127.0.0.1", port: int = 6770):
    httpd = ThreadingHTTPServer((host, port), make_handler(state))
    print(f"dashboard on http://{host}:{port}")
    httpd.serve_forever()
