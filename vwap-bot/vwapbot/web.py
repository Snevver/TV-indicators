"""Dashboard server: stdlib only. Serves web/index.html and a small JSON API.

Plain HTTP with no login: keep it on your LAN (default bind is localhost).
Anyone who can open it can flip the paper bots' switches.
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .rules import Config
from .store import Store

WEB = Path(__file__).resolve().parent.parent / "web"


def make_handler(books: dict[str, Path]):
    stores: dict[str, Store] = {}

    def store(name: str) -> Store:
        name = name if name in books else "paper"
        if name not in stores:
            stores[name] = Store(books[name])
        return stores[name]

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
            s = store(q.get("book", "paper"))
            if u.path == "/api/summary":
                rep = s.meta("report")
                return self._json({
                    "book": q.get("book", "paper"),
                    "books": [b for b, p in books.items() if p.exists() or b == "paper"],
                    "bots": [c.to_dict() for c in s.bots()],
                    "status": s.status(),
                    "trades": s.trades(),
                    "days": s.days(),
                    "report": json.loads(rep) if rep else None,
                })
            if u.path == "/api/ibs":
                f = books["paper"].parent / "ibs.json"
                return self._json(json.loads(f.read_text()) if f.exists() else [])
            if u.path == "/api/replay":  # IBS 5-ETF replay over history (simulated, not the paper account)
                from . import replay
                try:
                    return self._json(replay.run(q.get("start", "2020-01-01"), q.get("end", "2030-01-01")))
                except (ValueError, FileNotFoundError) as e:
                    return self._json({"error": str(e)}, 400)
            if u.path == "/api/bars":
                return self._json(s.bars(q.get("day", "")))
            if u.path in ("/", "/hq", "/index.html"):
                return self._file(WEB / "hq.html")
            if u.path == "/classic":
                return self._file(WEB / "index.html")
            if u.path.startswith(("/vendor/", "/fonts/")):
                f = (WEB / u.path.lstrip("/")).resolve()
                root = (WEB / u.path.split("/")[1]).resolve()
                if f.is_file() and root in f.parents:
                    return self._file(f, cache=True)
            self._json({"error": "not found"}, 404)

        def do_POST(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/api/bot":
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                s = store(q.get("book", "paper"))
                old = {c.name: c for c in s.bots()}
                if body.get("name") not in old:
                    return self._json({"error": "unknown bot"}, 400)
                merged = dict(old[body["name"]].to_dict(), **body)
                s.save_bot(Config.from_dict(merged))
                return self._json({"ok": True})
            self._json({"error": "not found"}, 404)

    return H


def serve(books: dict[str, Path], host: str = "127.0.0.1", port: int = 6770):
    httpd = ThreadingHTTPServer((host, port), make_handler(books))
    print(f"dashboard on http://{host}:{port}")
    httpd.serve_forever()
