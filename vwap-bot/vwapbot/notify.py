"""Discord posts for the 50/50 paper setup (Tuesday Tom + Steady Eddie).

Webhook from DISCORD_WEBHOOK in ~/.config/vwap-bot/vwap-bot.env (never in git). Empty = nothing sent.
A failed post is printed and ignored: Discord being down must never stop the bot.
"""
from __future__ import annotations

import json
import os
import urllib.request

GREEN, RED, GREY, BLUE = 0x0AAC23, 0xDC3C3D, 0x6D6A64, 0x3B6FB6


def post(title: str, text: str = "", color: int = GREY, fields: list[tuple[str, str]] = ()) -> bool:
    url = os.environ.get("DISCORD_WEBHOOK")
    if not url:
        return False
    e = {"title": title[:250], "description": text[:1500], "color": color,
         "footer": {"text": "Tuesday Tom + Steady Eddie · IBKR PAPER, not real money"},
         "fields": [{"name": k, "value": str(v)[:1000], "inline": True} for k, v in fields]}
    # content = plain text, so the phone notification says what happened (embed-only posts show almost nothing)
    req = urllib.request.Request(url, data=json.dumps({"username": "Tuesday Tom", "content": title[:250], "embeds": [e]}).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "vwap-bot"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            print(f"discord: sent ({r.status}) {title}", flush=True)  # proof in the journal that it went out
            return True
    except Exception as ex:
        print(f"discord post failed: {ex}", flush=True)
        return False
