"""The board: one static HTML page with the agents, the funnel, the forward
tests, the paper trades, the lessons and the morning regime. Written to
state/board.html; `run_lab.py serve` shows it on the LAN like the dashboard.
No JavaScript, no external assets: it opens from disk too."""
from __future__ import annotations

import datetime as dt
import html
import json
import time

from . import backtest, config, dsl
from .research import funnel

ROLES = [("scout", "S", "Scout", "hunts for ideas"),
         ("critic", "C", "Backtester + critic", "builds the backtest, tries to kill it"),
         ("forward", "F", "Forward tester", "paper-trades survivors on new prices"),
         ("regime", "R", "Regime analyst", "checks the macro backdrop each morning"),
         ("librarian", "L", "Librarian", "writes everything into the brain")]

CSS = """
*{box-sizing:border-box}body{margin:0;background:#0c0d10;color:#d7d9de;font:14px/1.45 -apple-system,
Segoe UI,Roboto,sans-serif}main{max-width:1180px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:20px;margin:0 0 4px;color:#fff}h2{font-size:12px;letter-spacing:.12em;text-transform:uppercase;
color:#8b8f98;margin:34px 0 12px}.muted{color:#8b8f98}.grid{display:grid;gap:12px;
grid-template-columns:repeat(auto-fill,minmax(210px,1fr))}.card{background:#14161b;border:1px solid #23262d;
border-radius:12px;padding:14px 16px}.card b{color:#fff}.tag{display:inline-block;border:1px solid #2b2f37;
border-radius:8px;padding:1px 8px;margin:6px 6px 0 0;font-size:12px}.big{font-size:44px;font-weight:700;
color:#fff;line-height:1}.bar{display:flex;height:8px;border-radius:4px;overflow:hidden;background:#23262d;
margin:12px 0 8px}.k{width:22px;height:22px;border-radius:6px;background:#23262d;display:inline-flex;
align-items:center;justify-content:center;font-size:11px;margin-right:8px;color:#fff}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:7px 8px;border-bottom:1px solid #1f2228;
text-align:left;vertical-align:top}th{color:#8b8f98;font-weight:500}.r{text-align:right}
.dead{color:#e5484d}.flagged{color:#f5a524}.passed,.up{color:#30a46c}.down{color:#e5484d}
.pill{padding:3px 10px;border-radius:999px;font-size:12px;border:1px solid}.dot{display:inline-block;
width:8px;height:8px;border-radius:50%;margin-right:6px}svg{display:block}
"""

REG_COLOUR = {"risk-on": "#30a46c", "neutral": "#8b8f98", "thin ice": "#f5a524", "risk-off": "#e5484d"}


def _ago(ts) -> str:
    if not ts:
        return "never"
    s = time.time() - ts
    for unit, n in (("d", 86400), ("h", 3600), ("min", 60)):
        if s >= n:
            return f"{int(s // n)} {unit} ago"
    return "just now"


def _dsr(v) -> str:
    return '' if v is None else f'{v:.2f}'


def _spark(values, mark_at=None, w=260, h=56) -> str:
    if len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    span = hi - lo or 1
    step = w / (len(values) - 1)
    pts = " ".join(f"{i * step:.1f},{h - (v - lo) / span * (h - 4) - 2:.1f}" for i, v in enumerate(values))
    mark = ""
    if mark_at is not None:
        x = mark_at * step
        mark = f'<line x1="{x:.1f}" x2="{x:.1f}" y1="0" y2="{h}" stroke="#f5a524" stroke-dasharray="3 3"/>'
    return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}">{mark}'
            f'<polyline fill="none" stroke="#7ee0c3" stroke-width="1.6" points="{pts}"/></svg>')


def build(c, px=None, out=None) -> str:
    out = out or config.BOARD_HTML
    e = html.escape
    f = funnel(c)
    parts = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Strategy lab</title>"
             f"<meta name='viewport' content='width=device-width,initial-scale=1'><style>{CSS}</style></head><body><main>"]
    reg = c.execute("SELECT * FROM regime ORDER BY date DESC LIMIT 1").fetchone()
    regtxt = ""
    if reg:
        col = REG_COLOUR.get(reg["label"], "#8b8f98")
        regtxt = (f"<span class='pill' style='color:{col};border-color:{col}'>{e(reg['label'])} · "
                  f"{reg['score']:+d} · {e(reg['date'])}</span>")
    parts.append(f"<h1>Strategy lab {regtxt}</h1><div class='muted'>Research only: nothing here places "
                 f"orders. Built {dt.datetime.now():%Y-%m-%d %H:%M}.</div>")

    # Agents
    parts.append("<h2>Agents</h2><div class='grid'>")
    for role, k, name, what in ROLES:
        r = c.execute("SELECT SUM(status='done') d, SUM(status='failed') x, SUM(status='running') o, "
                      "MAX(created) last FROM tasks WHERE role=?", (role,)).fetchone()
        parts.append(f"<div class='card'><span class='k'>{k}</span><b>{e(name)}</b><div class='muted'>{e(what)}</div>"
                     f"<span class='tag'>{r['d'] or 0} done</span><span class='tag'>{r['x'] or 0} failed</span>"
                     f"<span class='tag'>{r['o'] or 0} running</span><span class='tag'>{_ago(r['last'])}</span></div>")
    parts.append("</div>")

    # Funnel
    t = max(f["tested"], 1)
    seg = "".join(f"<div style='width:{f[k] / t * 100:.2f}%;background:{c_}'></div>"
                  for k, c_ in (("dead", "#e5484d"), ("flagged", "#f5a524"), ("passed", "#30a46c")))
    kills = " ".join(f"<span class='tag'>{e(k or '?')} {v}</span>" for k, v in f["kills"].items())
    parts.append(f"<h2>Research funnel</h2><div class='card'><span class='big'>{f['tested']}</span> "
                 f"<span class='muted'>tested</span><div class='bar'>{seg}</div>"
                 f"<span class='dead'>● dead {f['dead']}</span> &nbsp; <span class='flagged'>● flagged "
                 f"{f['flagged']}</span> &nbsp; <span class='passed'>● passed {f['passed']}</span>"
                 f" &nbsp; <span class='muted'>+{f['screened']} screened out (too few trades, not counted)</span>"
                 f"<div style='margin-top:10px' class='muted'>Killed by:</div>{kills or '<span class=muted>nothing yet</span>'}"
                 f"<div class='muted' style='margin-top:10px'>The pass bar rises with every trial "
                 f"(deflated Sharpe), so later passes are harder than early ones.</div></div>")

    # Forward tests
    parts.append("<h2>Forward tests (paper)</h2>")
    rows = c.execute("SELECT f.*, s.spec, s.is_metrics FROM forward f JOIN strategies s USING(hash) "
                     "ORDER BY f.status, f.registered DESC").fetchall()
    if not rows:
        parts.append("<div class='card muted'>No survivors yet.</div>")
    else:
        parts.append("<div class='grid' style='grid-template-columns:repeat(auto-fill,minmax(290px,1fr))'>")
        for r in rows:
            spec = json.loads(r["spec"])
            pnl = r["equity"] / r["capital"] - 1
            spark = ""
            if px is not None:
                try:
                    import pandas as pd
                    bt = backtest.run(spec, px, config.IS_START)
                    eq = (1 + bt["ret"]).cumprod()
                    eq = eq.iloc[:: max(1, len(eq) // 260)]
                    mark = int((eq.index <= pd.Timestamp(r["registered"])).sum()) - 1
                    spark = _spark(list(eq.values), mark)
                except Exception:
                    spark = ""
            parts.append(
                f"<div class='card'><b>{e(dsl.describe(spec))}</b><div class='muted'>{r['hash']} · "
                f"registered {r['registered']} · {e(r['status'])}</div>{spark}"
                f"<span class='tag'>{r['days']} days</span><span class='tag {'up' if pnl >= 0 else 'down'}'>"
                f"{pnl:+.2%}</span><span class='tag'>Sharpe {r['sharpe'] or 0:.2f}</span>"
                f"<span class='tag'>DD {r['max_dd'] or 0:.0%} (bt {r['bt_max_dd'] or 0:.0%})</span>"
                f"{'<div class=down>' + e(r['note']) + '</div>' if r['note'] else ''}</div>")
        parts.append("</div><div class='muted' style='margin-top:6px'>Dashed line: the day it was frozen. "
                     "Left of it is backtest, right of it is the only honest evidence.</div>")

    trades = c.execute("SELECT * FROM paper_trades ORDER BY date DESC LIMIT 25").fetchall()
    if trades:
        parts.append("<h2>Paper trades</h2><div class='card'><table><tr><th>signal date</th><th>strategy</th>"
                     "<th>ticker</th><th class='r'>weight</th><th class='r'>close</th></tr>")
        for t_ in trades:
            parts.append(f"<tr><td>{t_['date']}</td><td>{t_['hash']}</td><td>{e(t_['ticker'])}</td>"
                         f"<td class='r'>{t_['w_from']:.0%} → {t_['w_to']:.0%}</td><td class='r'>{'' if t_['price'] is None else format(t_['price'], '.2f')}</td></tr>")
        parts.append("</table><div class='muted'>Decided at that close, filled at the next.</div></div>")

    # Recent verdicts
    parts.append("<h2>Latest verdicts</h2><div class='card'><table><tr><th>strategy</th><th>verdict</th>"
                 "<th>why</th><th class='r'>IS Sharpe</th><th class='r'>DSR</th></tr>")
    for r in c.execute("SELECT * FROM strategies WHERE verdict IS NOT NULL ORDER BY created DESC LIMIT 20"):
        reasons = json.loads(r["reasons"] or "[]")
        why = reasons[-1] if reasons else ""
        ism = json.loads(r["is_metrics"]) if r["is_metrics"] else {}
        parts.append(f"<tr><td>{e(dsl.describe(json.loads(r['spec'])))}</td><td class='{r['verdict']}'>"
                     f"{r['verdict']}</td><td class='muted'>{e(why)}</td><td class='r'>"
                     f"{ism.get('sharpe', 0):.2f}</td><td class='r'>{_dsr(r['dsr'])}</td></tr>")
    parts.append("</table></div>")

    les = c.execute("SELECT * FROM lessons ORDER BY n DESC LIMIT 12").fetchall()
    from .scout import banned
    ban_set = banned(c)
    if les:
        parts.append("<h2>Lessons</h2><div class='card'><table><tr><th>family</th><th>universe</th>"
                     "<th>killed by</th><th class='r'>times</th></tr>")
        for l in les:
            ban = " <span class='dead'>banned</span>" if (l["family"], l["ukey"]) in ban_set else ""
            parts.append(f"<tr><td>{e(l['family'])}</td><td>{e(l['ukey'])}</td><td>{e(l['test'])}{ban}</td>"
                         f"<td class='r'>{l['n']}</td></tr>")
        parts.append("</table></div>")

    if reg:
        sig = json.loads(reg["detail"])
        parts.append("<h2>Morning regime</h2><div class='card'><table>" + "".join(
            f"<tr><td>{e(k)}</td><td>{e(v['value'])}</td><td class='r'>{v['score']:+d}</td></tr>"
            for k, v in sig.items()) + "</table></div>")

    parts.append("</main></body></html>")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(parts))
    return str(out)
