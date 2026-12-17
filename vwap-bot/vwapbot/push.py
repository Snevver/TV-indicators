"""Push a read-only snapshot of the paper setup to trade.snev.dev (the Laravel dashboard).

  python run.py push            # one push (systemd timer: every 5 minutes)
  python run.py push --dry-run  # print the JSON, send nothing

Sends raw facts only (positions, entry prices, live prices, deposits, fees, EUR/USD). The website computes
every number itself (app/Support/PaperStats.php there). Nothing comes back: the site can't reach the bot.

Env (~/.config/vwap-bot/vwap-bot.env):
  TRADE_PUSH_URL=https://trade.snev.dev/api/ingest
  TRADE_PUSH_SECRET=<same value as INGEST_SECRET on the website, 32+ characters>
Signature: hex HMAC-SHA256(secret, "<unix seconds>.<body>") in X-Trade-Signature, seconds in X-Trade-Timestamp.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

ETFS = ["SPY", "QQQ", "IWM", "DIA", "MDY"]


def live_price(sym: str) -> Optional[float]:
    try:
        from .combo import yahoo
        return float(yahoo(sym)[1])
    except Exception as e:  # a missing price is shown as missing, never guessed
        print(f"push: no price for {sym}: {e}", flush=True)
        return None


def build(state: Path, price: Callable[[str], Optional[float]] = live_price) -> dict:
    bk = json.loads((state / "combo_book.json").read_text())
    hb = json.loads((state / "hold_book.json").read_text())
    rows = [r for r in json.loads((state / "ibs.json").read_text()) if not r.get("live")] if (state / "ibs.json").exists() else []
    last = rows[-1] if rows else {}

    import pandas as pd
    from .combo import NY, days_held  # same day count as the bot's 5-day exit
    fx = price("EURUSD=X") or last.get("eurusd")  # USD per EUR
    positions = []
    for s, q in (last.get("qty") or {}).items():
        if s == "DAX" or s not in ETFS or q <= 0:
            continue
        positions.append({"symbol": s, "qty": q, "currency": "USD", "entry": bk.get("entry", {}).get(s),
                          "entry_fee_eur": round(bk.get("entry_fee", {}).get(s, 0.0), 4),
                          "price": price(s), "days_held": days_held(bk, s, pd.Timestamp.now(tz=NY).date()) if s in bk.get("age", {}) else None})
    tt = bk.get("tt")
    if tt:  # Turnaround Tuesday DAX leg (EXS1 CFD, euros)
        positions.append({"symbol": "DAX (EXS1)", "qty": tt["qty"], "currency": "EUR", "entry": tt["px"],
                          "entry_fee_eur": tt.get("fee", 0.0), "price": price("EXS1.DE"), "days_held": None})

    # the bot's own idea of Tom's value right now, for the site's cross-check
    book = None
    if fx and all(p["price"] is not None for p in positions):
        book = bk["cash"] + bk.get("usd", 0.0) / fx + sum(
            p["qty"] * p["price"] / (fx if p["currency"] == "USD" else 1) for p in positions)

    sx = price("SXR8.DE") if hb.get("qty") else 0.0
    return {
        "eurusd": fx,
        "prices_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tom": {
            "deposited": bk["in"],
            "realized": bk.get("realized", 0.0),
            "financing_ibs": bk.get("fin", 0.0) - bk.get("fin_dax", 0.0),
            "fees_total": bk.get("fees", 0.0),
            "book_equity": None if book is None else round(book, 2),
            "positions": positions,
        },
        "eddie": {"deposited": hb["in"], "symbol": "SXR8", "qty": hb.get("qty", 0), "cash": hb["cash"],
                  "fees_total": hb.get("fees", 0.0), "price": sx},
        # per bot day, the bot's own 15:50 inputs and book, so the site can check every order against the rules
        "days": [{"day": r["day"], "orders": r.get("orders", []), "held": r.get("held", []),
                  **{k: r.get(k) for k in ("ibs", "rng", "qty", "equity", "b_in", "realized", "fees_eur", "fin_eur", "eurusd", "src")}}
                 for r in rows],
    }


def sign(secret: str, ts: str, body: bytes) -> str:
    return hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()


def push(state: Path, dry_run: bool = False) -> int:
    data = build(state)
    body = json.dumps({"schema": 1, "kind": "paper", "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "data": data}, separators=(",", ":")).encode()
    if dry_run:
        print(json.dumps(json.loads(body), indent=1))
        return 0
    url, secret = os.environ.get("TRADE_PUSH_URL"), os.environ.get("TRADE_PUSH_SECRET", "")
    if not url or len(secret) < 32:
        print("push: TRADE_PUSH_URL / TRADE_PUSH_SECRET (32+ chars) not set; nothing sent", flush=True)
        return 1
    ts = str(int(time.time()))
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "trade-pusher/1",
        "X-Trade-Timestamp": ts, "X-Trade-Signature": sign(secret, ts, body)})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            print(f"push: {r.status} {r.read()[:200].decode(errors='replace')}", flush=True)
            return 0
    except urllib.error.HTTPError as e:
        print(f"push: HTTP {e.code} {e.read()[:300].decode(errors='replace')}", flush=True)
    except Exception as e:
        print(f"push failed: {e}", flush=True)
    return 1
