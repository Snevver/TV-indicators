"""The scout: proposes ideas. Two kinds.

  random  free, the default. Samples the strategy language, skipping anything
          already tested and any family/universe pair the lessons have banned.
  grok    asks an LLM for ideas in the same JSON language, with the lessons and
          the banned list in the prompt. Every idea is validated like any
          other; the model cannot run code or see the holdout. Costs money
          per call (it is the survival bot's xAI key and model).

Be clear-eyed about the LLM: it has read about trading strategies, so it
proposes textbook ideas. That is fine as a source of hypotheses. It is not
evidence of anything, and the critic treats its ideas exactly like random ones.
"""
from __future__ import annotations

import json
import os
import random

from . import config, dsl

GROUPS = config.GROUPS


def banned(c) -> set[tuple[str, str]]:
    """(family, universe key) pairs that died LESSON_BAN times and never
    produced anything that survived. The scout stops spending trials there."""
    out = set()
    rows = c.execute("""SELECT family, ukey, COUNT(*) n,
                               SUM(verdict IN ('passed','flagged')) good
                        FROM strategies WHERE verdict IS NOT NULL GROUP BY family, ukey""")
    for r in rows:
        if r["n"] >= config.LESSON_BAN and not r["good"]:
            out.add((r["family"], r["ukey"]))
    return out


def _random_params(fam: str, rng: random.Random) -> dict:
    out = {}
    for p, (lo, hi, kind) in dsl.FAMILIES[fam].items():
        out[p] = rng.randint(lo, hi) if kind == "int" else round(rng.uniform(lo, hi), 1)
    if fam in ("sma_cross", "macd_trend") and out["fast"] >= out["slow"]:
        out["fast"], out["slow"] = min(out["slow"] // 3, 100) or 5, out["slow"]
    if fam == "rsi_revert" and out["lo"] >= out["hi"]:
        out["lo"], out["hi"] = out["hi"], out["lo"]
    return out


def random_ideas(c, n: int, seed=None) -> list[dict]:
    from . import db
    rng = random.Random(seed)
    ban = banned(c)
    out, seen, tries = [], set(), 0
    while len(out) < n and tries < n * 200:
        tries += 1
        fam = rng.choice(list(dsl.FAMILIES))
        if fam in dsl.PAIR:
            uni = rng.sample(config.UNIVERSE, 2)
        elif fam in dsl.CROSS_SECTIONAL or rng.random() < 0.4:
            uni = GROUPS[rng.choice(list(GROUPS))]
        elif rng.random() < 0.15:
            uni = rng.sample(config.UNIVERSE, rng.randint(2, 4))   # small hand-made baskets
        else:
            uni = [rng.choice(config.UNIVERSE)]
        params = _random_params(fam, rng)
        if "top" in params:
            params["top"] = min(params["top"], max(1, len(uni) // 2))
        spec = {"family": fam, "universe": uni, "params": params,
                "rebalance": ("D" if fam == "turn_of_month" else
                              rng.choice(["D", "W", "M"] if fam in dsl.CROSS_SECTIONAL or fam == "tsmom" else ["D", "W"])),
                "regime_filter": rng.random() < 0.25}
        try:
            spec = dsl.validate(spec)
        except dsl.SpecError:
            continue
        h = dsl.spec_hash(spec)
        if h in seen or db.known(c, h) or (fam, dsl.universe_key(spec["universe"])) in ban:
            continue
        seen.add(h)
        out.append(spec)
    return out


PROMPT = """You are the idea scout in a systematic trading research lab. Propose {n} NEW
daily-bar strategy hypotheses for liquid US ETFs, as JSON only:
{{"ideas": [{{"family": ..., "universe": [...], "params": {{...}}, "rebalance": "D|W|M",
  "regime_filter": true|false, "why": "one sentence hypothesis"}}]}}

Families and parameter ranges (inclusive): {families}
Tickers allowed: {tickers}
Named groups you may use as a universe: {groups}
Cross-sectional families (xs_momentum, low_vol, dual_momentum, st_reversal) need >= 3 tickers
and top < len(universe). ratio_switch needs exactly 2 tickers (holds whichever is trending up
against the other). dual_momentum parks what does not beat IEF in IEF.
regime_filter = flat whenever SPY is below its 200-day average.

These family/universe pairs are dead ends; do not propose them: {banned}
What has killed recent ideas (test: count): {lessons}
Recent survivors, for inspiration but do not repeat them: {survivors}

Prefer economically motivated ideas over parameter tweaks. Vary families.
"""


def grok_ideas(c, n: int) -> tuple[list[dict], dict]:
    import requests
    key = os.environ.get("XAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("XAI_API_KEY is not set; use --scout random")
    ban = sorted(f"{f} on {u}" for f, u in banned(c))[:40]
    lessons = {f"{r['test']}": r["n"] for r in c.execute(
        "SELECT test, SUM(n) n FROM lessons GROUP BY test ORDER BY n DESC")}
    surv = [r["spec"] for r in c.execute(
        "SELECT spec FROM strategies WHERE verdict IN ('passed','flagged') ORDER BY created DESC LIMIT 8")]
    msg = PROMPT.format(
        n=n,
        families=json.dumps({f: {p: [lo, hi] for p, (lo, hi, _) in ps.items()} for f, ps in dsl.FAMILIES.items()}),
        tickers=", ".join(config.UNIVERSE), groups=json.dumps(GROUPS),
        banned=ban or "none yet", lessons=lessons or "none yet", survivors=surv or "none yet")
    r = requests.post(config.XAI_URL, timeout=120,
                      headers={"Authorization": f"Bearer {key}"},
                      json={"model": config.LAB_MODEL, "temperature": 0.9,
                            "messages": [{"role": "user", "content": msg}],
                            "response_format": {"type": "json_object"}})
    if r.status_code != 200:
        raise RuntimeError(f"xAI HTTP {r.status_code}: {r.text[:300]}")
    body = r.json()
    text = body["choices"][0]["message"]["content"]
    try:
        raw = json.loads(text).get("ideas", [])
    except ValueError:
        raw = []
    from . import db
    out, rejected = [], []
    for idea in raw:
        try:
            spec = dsl.validate(idea)
        except dsl.SpecError as e:
            rejected.append(str(e))
            continue
        if db.known(c, dsl.spec_hash(spec)):
            rejected.append("already tested")
            continue
        spec["why"] = str(idea.get("why", ""))[:200]
        out.append(spec)
    return out, {"usage": body.get("usage", {}), "rejected": rejected}
