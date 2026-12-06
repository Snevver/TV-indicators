"""Vectorised daily backtest. Weights decided at close t are held from t+1,
so a signal can never trade on the price that produced it. Costs are charged
on every change of weight, both ways. Cash earns nothing (conservative: no
T-bill yield is credited, so a mostly-flat strategy is not flattered)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import config, dsl

TD = 252


def run(spec: dict, px: pd.DataFrame, start=None, end=None,
        cost_bps: float = None, weights: pd.DataFrame = None) -> dict:
    """Returns {"ret": daily net returns, "w": held weights, "metrics": {...}}.
    Signals are computed on the full history (so indicators are warm at
    `start`), and only returns between start and end are scored."""
    cost_bps = config.COST_BPS if cost_bps is None else cost_bps
    w = dsl.target_weights(spec, px) if weights is None else weights
    rets = px[w.columns].pct_change(fill_method=None).fillna(0.0)
    held = w.shift(1).fillna(0.0)
    gross = (held * rets).sum(axis=1)
    turnover = held.diff().abs().sum(axis=1).fillna(held.abs().sum(axis=1))
    net = gross - turnover * cost_bps / 1e4
    sl = slice(pd.Timestamp(start) if start else None, pd.Timestamp(end) if end else None)
    net, held, turnover = net.loc[sl], held.loc[sl], turnover.loc[sl]
    return {"ret": net, "w": held, "metrics": metrics(net, held, turnover)}


def metrics(r: pd.Series, held: pd.DataFrame = None, turnover: pd.Series = None) -> dict:
    r = r.dropna()
    n = len(r)
    if n < 2:
        return {"days": n, "cagr": 0.0, "vol": 0.0, "sharpe": 0.0, "max_dd": 0.0,
                "trades": 0, "exposure": 0.0, "turnover_yr": 0.0, "skew": 0.0, "kurt": 3.0}
    eq = (1 + r).cumprod()
    years = n / TD
    cagr = eq.iloc[-1] ** (1 / years) - 1 if eq.iloc[-1] > 0 else -1.0
    sd = r.std()
    sharpe = r.mean() / sd * math.sqrt(TD) if sd > 0 else 0.0
    dd = (eq / eq.cummax() - 1).min()
    out = {"days": n, "cagr": float(cagr), "vol": float(sd * math.sqrt(TD)),
           "sharpe": float(sharpe), "max_dd": float(-dd),
           "skew": float(r.skew()) if sd > 0 else 0.0,
           "kurt": float(r.kurt() + 3) if sd > 0 else 3.0}
    if held is not None:
        # A "trade" is an entry into a position: a weight going 0 -> >0, or a
        # change at a rebalance. Count entries, which is what MIN_TRADES means.
        on = held > 1e-9
        out["trades"] = int((on & ~on.shift(1, fill_value=False)).sum().sum())
        out["exposure"] = float(held.sum(axis=1).mean())
    if turnover is not None:
        out["turnover_yr"] = float(turnover.sum() / years)
    return out


def buy_and_hold(universe: list[str], px: pd.DataFrame, start=None, end=None) -> dict:
    """Equal weight, rebalanced monthly, same costs: the bar a strategy must
    clear. Anything that only matches this is just owning the market."""
    spec = {"family": "sma_trend", "universe": universe, "params": {"n": 20}, "rebalance": "M"}
    w = pd.DataFrame(1.0 / len(universe), index=px.index, columns=sorted(universe))
    w = w.where(px[sorted(universe)].notna(), 0.0)
    return run(spec, px, start, end, weights=w)
