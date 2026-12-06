"""The critic: its only job is to kill strategies. Cheap tests run first.

Why so many tests: test a couple of thousand ideas on the same 20 years of data
and a handful will look brilliant by pure chance. The video's "1,989 tested, 10
passed" is roughly what you would expect from noise alone if the bar were a
plain backtest Sharpe. So the bar here is the Deflated Sharpe Ratio (Bailey &
Lopez de Prado, 2014), which raises the hurdle with every trial the lab has
ever run, plus tests that a curve-fit tends to fail: costs, neighbouring
parameters, consistency over time, and one look at a holdout period.

Even a pass is not proof. The holdout has been looked at by every earlier
trial too, so it leaks a little each time; only the forward test on prices
that did not exist when the strategy was frozen is clean.
"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

from . import backtest, config, dsl

Z = NormalDist()
EULER = 0.5772156649


def deflated_sharpe(sr_ann: float, n_days: int, skew: float, kurt: float,
                    n_trials: int, var_trials_ann: float) -> float:
    """Probability that the true Sharpe is above what the best of n_trials
    pure-noise strategies would show. All maths in daily units."""
    sr = sr_ann / math.sqrt(252)
    if n_trials > 1:
        sd = math.sqrt(max(var_trials_ann, 1e-12) / 252)
        sr0 = sd * ((1 - EULER) * Z.inv_cdf(1 - 1 / n_trials)
                    + EULER * Z.inv_cdf(1 - 1 / (n_trials * math.e)))
    else:
        sr0 = 0.0
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    if denom <= 0 or n_days < 3:
        return 0.0
    return Z.cdf((sr - sr0) * math.sqrt(n_days - 1) / math.sqrt(denom))


def trial_variance(sharpes: list[float]) -> float:
    """Variance of annual Sharpe across trials. With few trials the sample is
    meaningless, so use a prior of 0.5^2 (a typical spread for simple rules
    on ETFs) until there are 20."""
    if len(sharpes) < 20:
        return 0.25
    return float(np.var(sharpes, ddof=1))


def neighbours(spec: dict) -> list[dict]:
    out = []
    for p, (lo, hi, kind) in dsl.FAMILIES[spec["family"]].items():
        for f in (0.8, 1.2):
            s = {**spec, "params": dict(spec["params"])}
            v = spec["params"][p] * f
            v = int(round(v)) if kind == "int" else round(v, 2)
            if v == spec["params"][p]:
                v = v + (1 if f > 1 else -1)
            s["params"][p] = min(max(v, lo), hi)
            try:
                out.append(dsl.validate(s))
            except dsl.SpecError:
                pass
    return out


def year_blocks(r: pd.Series, years: int) -> list[float]:
    out = []
    start = r.index[0]
    while start < r.index[-1]:
        end = start + pd.DateOffset(years=years)
        chunk = r.loc[start:end - pd.Timedelta(days=1)]
        if len(chunk) > 126:
            out.append(float((1 + chunk).prod() - 1))
        start = end
    return out


def judge(spec: dict, px: pd.DataFrame, n_trials: int, trial_sharpes: list[float]) -> dict:
    """Returns {"verdict", "killed_by", "reasons": [..], "is", "oos", "dsr"}."""
    spec = dsl.validate(spec)
    ist, ise, oos_start = config.IS_START, config.IS_END, pd.Timestamp(config.IS_END) + pd.Timedelta(days=1)
    reasons: list[str] = []
    flags: list[str] = []
    res = {"verdict": None, "killed_by": None, "reasons": reasons, "is": None, "oos": None, "dsr": None}

    def dead(test, why):
        reasons.append(f"FAIL {test}: {why}")
        res.update(verdict="dead", killed_by=test)
        return res

    bt = backtest.run(spec, px, ist, ise)
    m = bt["metrics"]
    res["is"] = m
    bh = backtest.buy_and_hold(spec["universe"], px, ist, ise)["metrics"]
    m["bh_sharpe"] = bh["sharpe"]

    if m["trades"] < config.MIN_TRADES:
        return dead("min_trades", f"{m['trades']} trades < {config.MIN_TRADES}; too few to tell skill from luck")
    reasons.append(f"ok min_trades: {m['trades']}")

    if m["max_dd"] > config.MAX_DD:
        return dead("max_dd", f"worst fall {m['max_dd']:.0%} > {config.MAX_DD:.0%}")
    reasons.append(f"ok max_dd: {m['max_dd']:.0%}")

    excess = m["sharpe"] - bh["sharpe"]
    if excess < config.MIN_EXCESS_SHARPE:
        return dead("beats_hold", f"Sharpe {m['sharpe']:.2f} vs {bh['sharpe']:.2f} for just holding the same ETFs")
    reasons.append(f"ok beats_hold: {m['sharpe']:.2f} vs {bh['sharpe']:.2f}")

    dsr = deflated_sharpe(m["sharpe"], m["days"], m["skew"], m["kurt"],
                          max(n_trials, 1), trial_variance(trial_sharpes))
    res["dsr"] = dsr
    if dsr < config.DSR_FLAG:
        return dead("deflated_sharpe", f"DSR {dsr:.2f} after {n_trials} trials; "
                    f"a Sharpe of {m['sharpe']:.2f} is what luck produces at this many tries")
    (reasons if dsr >= config.DSR_PASS else flags).append(f"{'ok' if dsr >= config.DSR_PASS else 'weak'} deflated_sharpe: {dsr:.2f}")

    stress = backtest.run(spec, px, ist, ise, cost_bps=config.COST_BPS * config.COST_STRESS_X)["metrics"]
    if stress["sharpe"] < bh["sharpe"]:
        return dead("cost_stress", f"at {config.COST_STRESS_X:g}x costs Sharpe {stress['sharpe']:.2f} "
                    f"falls below holding ({bh['sharpe']:.2f}); the edge is eaten by trading")
    reasons.append(f"ok cost_stress: {stress['sharpe']:.2f}")

    nb = [backtest.run(s, px, ist, ise)["metrics"]["sharpe"] for s in neighbours(spec)]
    if nb:
        med = float(np.median(nb))
        if med < config.NEIGHBOUR_KEEP * m["sharpe"]:
            return dead("neighbours", f"nearby parameters give median Sharpe {med:.2f} vs {m['sharpe']:.2f}: "
                        "a lucky spike, not a plateau")
        reasons.append(f"ok neighbours: median {med:.2f} over {len(nb)}")

    blocks = year_blocks(bt["ret"], config.BLOCK_YEARS)
    if blocks:
        share = sum(b > 0 for b in blocks) / len(blocks)
        if share < config.BLOCK_WIN_SHARE:
            return dead("consistency", f"positive in {share:.0%} of {config.BLOCK_YEARS}-year blocks; "
                        "the result hangs on one period")
        reasons.append(f"ok consistency: {share:.0%} of blocks positive")

    # The one look at the holdout.
    o = backtest.run(spec, px, oos_start)["metrics"]
    obh = backtest.buy_and_hold(spec["universe"], px, oos_start)["metrics"]
    o["bh_sharpe"] = obh["sharpe"]
    res["oos"] = o
    if o["sharpe"] <= 0:
        return dead("holdout", f"holdout Sharpe {o['sharpe']:.2f} since {oos_start.date()}; it stopped working")
    if o["sharpe"] < obh["sharpe"]:
        flags.append(f"weak holdout: {o['sharpe']:.2f} vs holding {obh['sharpe']:.2f}")
    else:
        reasons.append(f"ok holdout: {o['sharpe']:.2f} vs holding {obh['sharpe']:.2f}")

    reasons.extend(flags)
    res["verdict"] = "flagged" if flags else "passed"
    return res
