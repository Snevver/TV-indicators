"""Post a summary of each closed trade to a Discord channel via a webhook.

The webhook URL comes from VWAPBOT_DISCORD_WEBHOOK (put it in
~/.config/vwap-bot/vwap-bot.env, never in the repo). Without it, nothing is sent.
A failed post is logged and swallowed: Discord being down must never stop the bot.
"""
from __future__ import annotations

import json
import os
import urllib.request

GREEN, RED = 0x0AAC23, 0xDC3C3D


def _money(v: float) -> str:
    return f"{'+' if v >= 0 else '-'}${abs(v):,.0f}"


def trade_embed(t: dict, day_pnl: float | None = None, book: str = "paper") -> dict:
    d = t.get("detail") or {}
    side = t["side"]
    arrow = "▲" if side == "CALL" else "▼"
    fields = [
        {"name": "Signal", "value": f"{t['strategy']} · {t['reason']}", "inline": True},
        {"name": "Contract", "value": t.get("contract") or f"QQQ ${t['strike']:g} {side.lower()}", "inline": True},
        {"name": "Contracts", "value": str(t["contracts"]), "inline": True},
        {"name": "Bought", "value": f"{t['entry_time'][11:19]} at ${t['entry_px']:.2f}", "inline": True},
        {"name": "Sold", "value": f"{t['exit_time'][11:19]} at ${t['exit_px']:.2f}", "inline": True},
        {"name": "Held", "value": f"{t['held_min']} min", "inline": True},
        {"name": "Exit reason", "value": t["exit_reason"], "inline": True},
        {"name": "QQQ", "value": f"${t['und_entry']:.2f} → ${t['und_exit']:.2f} "
                                 f"({t['und_move_bps']:+.1f} bps its way)", "inline": True},
    ]
    ema = d.get("EMA 9/21/50")
    lines = []
    if ema:
        lines.append(f"EMA 9/21/50  {ema[0]:.2f} / {ema[1]:.2f} / {ema[2]:.2f}")
    if "EMA stack" in d:
        lines.append(f"Stack        {d['EMA stack']}")
    if "VWAP" in d:
        lines.append(f"VWAP         {d['VWAP']:.2f} ({d.get('vs VWAP', '')})")
    if "RSI" in d:
        lines.append(f"RSI 14       {d['RSI']:.1f}")
    if lines:
        fields.append({"name": "At entry", "value": "```\n" + "\n".join(lines) + "\n```", "inline": False})
    if day_pnl is not None:
        fields.append({"name": "Bot today", "value": _money(day_pnl), "inline": True})
    return {
        "title": f"{arrow} {t['bot']} · {side} · {_money(t['pnl'])} ({t['pnl_pct'] * 100:+.1f}%)",
        "color": GREEN if t["pnl"] > 0 else RED,
        "fields": fields,
        "footer": {"text": f"{book.upper()} account · not real money"},
    }


def post(payload: dict, url: str | None = None) -> bool:
    url = url or os.environ.get("VWAPBOT_DISCORD_WEBHOOK")
    if not url:
        return False
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "vwap-bot"})
    try:
        with urllib.request.urlopen(req, timeout=10):
            return True
    except Exception as e:  # never let Discord stop trading
        print(f"discord post failed: {e}")
        return False


def post_trade(t: dict, day_pnl: float | None = None, url: str | None = None) -> bool:
    return post({"username": "VWAP bots", "embeds": [trade_embed(t, day_pnl)]}, url)
