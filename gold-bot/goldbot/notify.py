"""Discord posts for Mr Gold: trade opened, trade closed, daily stop, errors.

The webhook URL comes from GOLD_DISCORD_WEBHOOK (in ~/.config/gold-bot/gold-bot.env, never in
the repo). Empty means nothing is sent. A failed post is printed and ignored.
"""
from __future__ import annotations

import json
import os
import urllib.request

GOLD, GREEN, RED, GREY = 0xC9A227, 0x0AAC23, 0xDC3C3D, 0x6D6A64


def _usd(v: float) -> str:
    return f"{'+' if v >= 0 else '-'}${abs(v):,.2f}"


def embed(e: dict, p: dict) -> dict:
    mode = (p.get("mode") or "dry-run").upper()
    foot = {"text": f"Mr Gold · {mode} · paper, not real money"}
    t = e.get("trade") or {}
    if e["kind"] == "open":
        return {"title": f"Mr Gold opened a {t['side']} on gold", "color": GOLD, "footer": foot, "fields": [
            {"name": "Entry", "value": f"${t['entry_px']:,.2f}", "inline": True},
            {"name": "Stop", "value": f"${t['stop']:,.2f}", "inline": True},
            {"name": "Target", "value": f"${t['target']:,.2f}", "inline": True},
            {"name": "Size", "value": f"{t['oz']:g} oz (risk ${t['equity_before'] * p.get('risk', .005):,.2f})", "inline": True},
            {"name": "Why", "value": "61.8% pullback of a 3x ATR swing with the 200h trend", "inline": False}]}
    if e["kind"] == "close":
        return {"title": f"Mr Gold closed a {t['side']}: {t['r']:+.2f}R ({_usd(t['pnl'])})",
                "color": GREEN if t["pnl"] > 0 else RED, "footer": foot, "fields": [
            {"name": "Entry", "value": f"{t['entry_time'][:16].replace('T', ' ')} UTC at ${t['entry_px']:,.2f}", "inline": True},
            {"name": "Exit", "value": f"{t['exit_time'][:16].replace('T', ' ')} UTC at ${t['exit_px']:,.2f}", "inline": True},
            {"name": "Exit reason", "value": t["reason"], "inline": True},
            {"name": "Account", "value": f"${p.get('equity', 0):,.2f}", "inline": True}]}
    if e["kind"] == "daystop":
        return {"title": "Mr Gold stopped for the day", "color": GREY, "footer": foot,
                "description": "2 losses or -2R today. No new trades until 00:00 UTC (01:00 Amsterdam)."}
    return {"title": "Mr Gold has a problem", "color": RED, "footer": foot, "description": str(e.get("text"))[:1500]}


def post_event(e: dict, p: dict, url: str | None = None) -> bool:
    url = url or os.environ.get("GOLD_DISCORD_WEBHOOK")
    if not url:
        return False
    body = json.dumps({"username": "Mr Gold", "embeds": [embed(e, p)]}).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "gold-bot"})
    try:
        with urllib.request.urlopen(req, timeout=10):
            return True
    except Exception as ex:  # Discord being down must never stop the bot
        print(f"discord post failed: {ex}")
        return False
