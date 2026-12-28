"""Look for a rule combination that holds up, without fooling ourselves.

1. Split the history: the first part is for searching (in-sample), the last part
   (the holdout) is locked away and looked at once, at the end.
2. Draw random combinations of the switches and numbers the dashboard exposes.
   EVERY combination tried is counted, kept in the results file, and goes into
   the deflated Sharpe: the more you try, the higher the bar.
3. A combination passes only if ALL of these hold:
   - in-sample: deflated Sharpe >= 0.95 over all trials so far, and >= MIN_TRADES;
   - holdout: makes money after costs, and still does with the spread doubled;
   - holdout: beats >= 95% of random-entry runs that use the same exits and costs
     (otherwise the exits and luck, not the entries, are doing the work);
   - holdout: QQQ actually moved in the trades' favour on average (model-free).
Anything that passes goes to paper trading, not to real money.
"""
from __future__ import annotations

import json
import random
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from . import backtest
from .rules import Config

MIN_TRADES = 60
SPACE = {
    "style": ["original", "trend", "both", "none"],
    "macd_cross": [True, False],
    "bb_break": [True, False],
    "bb_revert": [True, False],
    "rsi_revert": [True, False],
    "supertrend_flip": [True, False],
    "pd_break": [True, False],
    "volume_filter": [True, False],
    "vol_mult": [1.2, 1.5, 2.0],
    "atr_filter": [True, False],
    "atr_min_bps": [3.0, 5.0, 8.0],
    "vwap_cross": [True, False],
    "ema50_cross": [True, False],
    "orb": [True, False],
    "or_minutes": [5, 15, 30],
    "trend_filter": [True, False],
    "chop_filter": [True, False],
    "chop_max_crosses": [2, 3, 4],
    "rsi_guard": [True, False],
    "first_entry": ["09:35", "09:45", "10:00"],
    "last_entry": ["11:30", "14:00", "15:30"],
    "stop_pct": [0.10, 0.15, 0.25, 0.40],
    "quick_target": [True, False],
    "target_pct": [0.10, 0.20, 0.30, 0.50, 1.00],
    "trailing_stop": [True, False],
    "trail_arm_pct": [0.05, 0.10, 0.20],
    "trail_pct": [0.05, 0.10, 0.20],
    "profit_lock": [True, False],
    "max_hold_min": [5, 15, 30, 60, 120],
    "dte": [0, 1],
    "strike_offset": [0.0, 1.0],
    "loss_brake": [True, False],
}


def draw(rng: random.Random, base: Config) -> Config:
    while True:
        c = replace(base, **{k: rng.choice(v) for k, v in SPACE.items()})
        has = (c.style in ("trend", "both") or (c.style in ("original", "both") and (c.vwap_cross or c.ema50_cross or c.orb))
               or c.macd_cross or c.bb_break or c.bb_revert or c.rsi_revert or c.supertrend_flip or c.pd_break)
        if has:
            return replace(c, name=f"trial")


_DF = None
_HOLD = None


def _init(df, hold):
    global _DF, _HOLD
    _DF, _HOLD = df, hold


def _eval(args):
    """Runs a trial on both periods. Ranking only ever reads the in-sample numbers;
    the holdout numbers are stored to show, next to each ranked result, whether it held up."""
    i, cfg = args
    days = sorted(set(_DF.day))
    tr = backtest.run(_DF, cfg)
    s = backtest.summary(tr, days)
    hdays = sorted(set(_HOLD.day))
    hs = backtest.summary(backtest.run(_HOLD, cfg), hdays)
    return i, cfg.to_dict(), s, backtest.daily_pnl(tr, days).tolist(), hs


def split(df: pd.DataFrame, holdout_frac: float):
    days = sorted(set(df.day))
    cut = days[int(len(days) * (1 - holdout_frac))]
    return df[df.day < cut], df[df.day >= cut], cut


def run_search(df: pd.DataFrame, n: int, out: Path, holdout_frac: float = 0.3,
               seed: int | None = None, workers: int = 4, base: Config | None = None) -> dict:
    base = base or Config()
    ins, hold, cut = split(df, holdout_frac)
    prev = json.loads(out.read_text()) if out.exists() else {"trials": [], "cut": str(cut)}
    if prev.get("cut") != str(cut):
        print(f"note: holdout start moved {prev.get('cut')} -> {cut}; earlier trials still count")
    rng = random.Random(seed if seed is not None else time.time_ns())
    cfgs = [(len(prev["trials"]) + k, draw(rng, base)) for k in range(n)]
    t0 = time.time()
    res = []
    with ProcessPoolExecutor(workers, initializer=_init, initargs=(ins, hold)) as ex:
        for k, r in enumerate(ex.map(_eval, cfgs, chunksize=4)):
            res.append(r)
            if (k + 1) % 50 == 0:
                print(f"  {k + 1}/{n} tried ({time.time() - t0:.0f}s)", flush=True)
    for i, cfgd, s, daily, hs in res:
        prev["trials"].append({"id": i, "config": cfgd, "in_sample": s, "_daily": daily, "holdout": hs})

    # deflated Sharpe over ALL trials ever run against this history
    valid = [t for t in prev["trials"] if t["in_sample"]["trades"] >= MIN_TRADES]
    srs = [t["in_sample"]["daily_sharpe"] for t in valid]
    var = float(np.var(srs, ddof=1)) if len(srs) >= 20 else 0.01
    n_trials = len(prev["trials"])
    for t in valid:
        t["dsr"] = round(backtest.deflated_sharpe(np.array(t["_daily"]), n_trials, var), 4)
    ranked = sorted(valid, key=lambda t: -t["in_sample"]["daily_sharpe"])

    # holdout: only the in-sample candidates, judged once
    hdays = sorted(set(hold.day))
    finalists = []
    for t in ranked[:25]:
        cfg = Config.from_dict(t["config"])
        tr = backtest.run(hold, cfg)
        hs = backtest.summary(tr, hdays)
        hs2 = backtest.summary(backtest.run(hold, replace(cfg, half_spread=cfg.half_spread * 2)), hdays)
        rnd = backtest.random_baseline(hold, cfg, len(tr), seeds=40)
        pct = float(np.mean(np.array(rnd) < hs["net"])) if rnd else 0.0
        checks = {
            "in-sample deflated Sharpe >= 0.95": t.get("dsr", 0) >= 0.95,
            "holdout profitable after costs": hs["net"] > 0,
            "holdout profitable with spread doubled": hs2["net"] > 0,
            "beats 95% of random entries": pct >= 0.95,
            "QQQ moved its way on average": hs["und_move_bps"] > 0,
        }
        finalists.append({"id": t["id"], "config": t["config"], "in_sample": t["in_sample"], "dsr": t.get("dsr"),
                          "holdout": hs, "holdout_2x_spread": hs2, "random_beaten": round(pct, 3),
                          "checks": checks, "passed": all(checks.values())})
    seen = set(prev.get("holdout_seen", [])) | {f["id"] for f in finalists}
    prev["holdout_seen"] = sorted(seen)
    report = {
        "holdout_looks": len(seen),
        "history": f"{df.index[0]:%Y-%m-%d} .. {df.index[-1]:%Y-%m-%d}",
        "holdout_from": str(cut),
        "trials_total": n_trials,
        "trials_with_enough_trades": len(valid),
        "passed": sum(f["passed"] for f in finalists),
        "finalists": finalists,
        "rank_agreement": rank_agreement(valid),
        "families": families(valid),
    }
    prev["report"] = report
    prev["cut"] = str(cut)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(prev))
    return report


ENTRY_FLAGS = ["vwap_cross", "ema50_cross", "orb", "macd_cross", "bb_break", "bb_revert",
               "rsi_revert", "supertrend_flip", "pd_break"]
FILTER_FLAGS = ["trend_filter", "chop_filter", "rsi_guard", "volume_filter", "atr_filter",
                "trailing_stop", "profit_lock", "quick_target", "loss_brake"]


def _uses(cfg: dict, flag: str) -> bool:
    if flag in ("vwap_cross", "ema50_cross", "orb"):
        return cfg[flag] and cfg["style"] in ("original", "both")
    return bool(cfg[flag])


def rank_agreement(valid: list[dict]) -> float | None:
    """Spearman correlation between in-sample and holdout P&L across all trials.
    Near 0 means a good in-sample rank tells you nothing about the future."""
    v = [t for t in valid if "holdout" in t and t["holdout"]["trades"] > 0]
    if len(v) < 10:
        return None
    a = pd.Series([t["in_sample"]["net"] for t in v]).rank()
    b = pd.Series([t["holdout"]["net"] for t in v]).rank()
    return round(float(a.corr(b)), 3)


def families(valid: list[dict]) -> list[dict]:
    """For each indicator/rule switch: how trials WITH it did vs WITHOUT it, on
    both periods. Medians, so one lucky trial can't carry a family."""
    v = [t for t in valid if "holdout" in t]
    out = []
    groups = [(f, "entry") for f in ENTRY_FLAGS] + [(f, "filter/exit") for f in FILTER_FLAGS] + [
        ("style=trend", "entry"), ("dte=0", "contract"), ("dte=1", "contract")]
    for f, kind in groups:
        if f.startswith("style="):
            on = [t for t in v if t["config"]["style"] in ("trend", "both")]
            off = [t for t in v if t["config"]["style"] not in ("trend", "both")]
        elif f.startswith("dte="):
            on = [t for t in v if t["config"]["dte"] == int(f[-1])]
            off = [t for t in v if t["config"]["dte"] != int(f[-1])]
        else:
            on = [t for t in v if _uses(t["config"], f)]
            off = [t for t in v if not _uses(t["config"], f)]
        if len(on) < 5 or len(off) < 5:
            continue
        med = lambda xs, k, p: float(np.median([x[p][k] for x in xs]))
        out.append({
            "switch": f, "kind": kind, "n_with": len(on),
            "in_sample_with": round(med(on, "per_trade", "in_sample"), 2),
            "in_sample_without": round(med(off, "per_trade", "in_sample"), 2),
            "holdout_with": round(med(on, "per_trade", "holdout"), 2),
            "holdout_without": round(med(off, "per_trade", "holdout"), 2),
            "holdout_und_bps_with": round(med(on, "und_move_bps", "holdout"), 2),
        })
    return sorted(out, key=lambda r: -(r["holdout_with"] - r["holdout_without"]))
