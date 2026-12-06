"""The "one brain": a folder of Markdown notes with [[wiki links]], written
from the database. Open state/brain/ as an Obsidian vault and its graph view
draws the web of strategies, families, lessons and regimes. It is rebuilt from
scratch each time, so the database stays the single source of truth."""
from __future__ import annotations

import datetime as dt
import json
import shutil

from . import config, dsl


def _fmt(m: dict | None) -> str:
    if not m:
        return "n/a"
    return (f"CAGR {m.get('cagr', 0):.1%} · Sharpe {m.get('sharpe', 0):.2f} · worst fall "
            f"{m.get('max_dd', 0):.0%} · {m.get('trades', '?')} trades")


def build(c, out=None) -> int:
    out = out or config.BRAIN_DIR
    if out.exists():
        shutil.rmtree(out)
    (out / "strategies").mkdir(parents=True)
    (out / "families").mkdir()
    n = 0
    fams: dict[str, list] = {}
    for r in c.execute("SELECT * FROM strategies WHERE verdict IN ('passed','flagged') "
                       "OR hash IN (SELECT hash FROM forward)"):
        spec = json.loads(r["spec"])
        fams.setdefault(spec["family"], []).append(r["hash"])
        fwd = c.execute("SELECT * FROM forward WHERE hash=?", (r["hash"],)).fetchone()
        body = [f"# {dsl.describe(spec)}", "",
                f"Verdict: **{r['verdict']}** · family [[{spec['family']}]] · source {r['source']}",
                f"Tested as trial {r['trials_at_test']} · DSR {r['dsr']:.2f}" if r["dsr"] is not None else "",
                "", f"In-sample: {_fmt(json.loads(r['is_metrics']) if r['is_metrics'] else None)}",
                f"Holdout: {_fmt(json.loads(r['oos_metrics']) if r['oos_metrics'] else None)}", "",
                "## Critic", *[f"- {x}" for x in json.loads(r["reasons"] or "[]")], ""]
        if fwd:
            body += ["## Forward test", f"Registered {fwd['registered']} · {fwd['status']} · "
                     f"{fwd['days']} days · paper equity {fwd['equity']:.0f} of {fwd['capital']:.0f}",
                     fwd["note"] or ""]
        body += ["", "```json", json.dumps(spec, indent=2), "```", "", "[[Index]] · [[Lessons]]"]
        (out / "strategies" / f"{r['hash']}.md").write_text("\n".join(body))
        n += 1
    # Families: what was tried, what died of what.
    for (fam,) in c.execute("SELECT DISTINCT family FROM strategies"):
        rows = c.execute("SELECT verdict, COUNT(*) n FROM strategies WHERE family=? GROUP BY verdict",
                         (fam,)).fetchall()
        kills = c.execute("SELECT test, SUM(n) n FROM lessons WHERE family=? GROUP BY test ORDER BY n DESC",
                          (fam,)).fetchall()
        lines = [f"# {fam}", "", *[f"- {r['verdict']}: {r['n']}" for r in rows], "", "## Killed by",
                 *[f"- {k['test']}: {k['n']}" for k in kills], "", "## Survivors",
                 *([f"- [[{h}]]" for h in fams.get(fam, [])] or ["- none"]), "", "[[Index]] · [[Lessons]]"]
        (out / "families" / f"{fam}.md").write_text("\n".join(lines))
    les = c.execute("SELECT * FROM lessons ORDER BY n DESC").fetchall()
    (out / "Lessons.md").write_text("\n".join(
        ["# Lessons", "", "Every death, grouped. A family/universe pair with "
         f"{config.LESSON_BAN}+ deaths and no survivor is banned from the scout.", "",
         "| family | universe | killed by | times | last example |", "|---|---|---|---|---|",
         *[f"| [[{l['family']}]] | {l['ukey']} | {l['test']} | {l['n']} | {(l['example'] or '').replace('|', '/')} |"
           for l in les], "", "[[Index]]"]))
    reg = c.execute("SELECT * FROM regime ORDER BY date DESC LIMIT 60").fetchall()
    (out / "Regime.md").write_text("\n".join(
        ["# Regime log", "", "| date | label | score | signals |", "|---|---|---|---|",
         *[f"| {r['date']} | {r['label']} | {r['score']} | "
           + "; ".join(f"{k} {v['value']}" for k, v in json.loads(r['detail']).items()) + " |" for r in reg],
         "", "[[Index]]"]))
    from .research import funnel
    f = funnel(c)
    (out / "Index.md").write_text("\n".join(
        ["# Strategy lab", f"_Rebuilt {dt.datetime.now():%Y-%m-%d %H:%M}_", "",
         f"Tested **{f['tested']}** · dead {f['dead']} · flagged {f['flagged']} · passed {f['passed']}", "",
         "- [[Lessons]]", "- [[Regime]]", "", "## Families",
         *[f"- [[{p.stem}]]" for p in sorted((out / "families").glob("*.md"))], "", "## Survivors",
         *([f"- [[{p.stem}]]" for p in sorted((out / "strategies").glob("*.md"))] or ["- none yet"])]))
    return n
