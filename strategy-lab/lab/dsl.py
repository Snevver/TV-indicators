"""The strategy language. A strategy is a small JSON spec, never code.

That is a deliberate limit. Letting a model (or a random generator) write
arbitrary Python and then executing it is how you get lookahead bugs, crashes
and things you cannot audit. A spec can be validated, hashed for de-duplication,
perturbed by the critic, and frozen for a forward test.

    {"family": "sma_trend", "universe": ["SPY"], "params": {"n": 200},
     "rebalance": "W", "regime_filter": false}

Every family turns prices into target weights using data up to and including
day t's close; the backtester applies them from t+1. No family may look ahead.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np
import pandas as pd

from . import config

# family -> {param: (min, max, kind)} ; kind int|float
FAMILIES: dict[str, dict] = {
    "sma_trend":    {"n": (20, 300, "int")},
    "sma_cross":    {"fast": (5, 100, "int"), "slow": (30, 300, "int")},
    "tsmom":        {"lookback": (21, 252, "int"), "skip": (0, 21, "int")},
    "xs_momentum":  {"lookback": (21, 252, "int"), "skip": (0, 21, "int"), "top": (1, 8, "int")},
    "rsi_revert":   {"n": (2, 14, "int"), "lo": (5.0, 40.0, "float"), "hi": (50.0, 90.0, "float")},
    "donchian":     {"entry": (20, 200, "int"), "exit": (5, 100, "int")},
    "low_vol":      {"n": (21, 252, "int"), "top": (1, 8, "int")},
    "dip_trend":    {"trend": (100, 250, "int"), "dip": (2, 10, "int"), "hold": (2, 20, "int")},
    "bb_revert":    {"n": (10, 100, "int"), "k": (1.0, 3.0, "float")},
    "macd_trend":   {"fast": (5, 50, "int"), "slow": (20, 200, "int"), "signal": (3, 20, "int")},
    "high_52w":     {"n": (100, 252, "int"), "pct": (1.0, 10.0, "float")},
    "vol_target":   {"n": (50, 250, "int"), "target": (0.05, 0.25, "float"), "vwin": (10, 60, "int")},
    "turn_of_month": {"before": (1, 5, "int"), "after": (1, 5, "int")},
    "ratio_switch": {"n": (20, 250, "int")},
    "dual_momentum": {"lookback": (21, 252, "int"), "top": (1, 6, "int")},
    "st_reversal":  {"lookback": (2, 21, "int"), "top": (1, 6, "int")},
}
SINGLE_ASSET_OK = {"sma_trend", "sma_cross", "tsmom", "rsi_revert", "donchian", "dip_trend",
                   "bb_revert", "macd_trend", "high_52w", "vol_target", "turn_of_month"}
CROSS_SECTIONAL = {"xs_momentum", "low_vol", "dual_momentum", "st_reversal"}
PAIR = {"ratio_switch"}
SAFE_ASSET = "IEF"   # where dual_momentum hides when nothing beats it
REBALANCE = {"D", "W", "M"}


class SpecError(ValueError):
    pass


def validate(spec: dict) -> dict:
    """Return a clean copy or raise SpecError. Used on everything, including
    what an LLM proposes, before it goes anywhere near the backtester."""
    if not isinstance(spec, dict):
        raise SpecError("spec is not an object")
    fam = spec.get("family")
    if fam not in FAMILIES:
        raise SpecError(f"unknown family {fam!r}")
    uni = spec.get("universe")
    if not isinstance(uni, list) or not uni or not all(isinstance(t, str) for t in uni):
        raise SpecError("universe must be a non-empty list of tickers")
    uni = sorted({t.upper() for t in uni})
    bad = [t for t in uni if t not in config.UNIVERSE]
    if bad:
        raise SpecError(f"tickers outside the lab universe: {bad}")
    if fam in CROSS_SECTIONAL and len(uni) < 3:
        raise SpecError(f"{fam} needs at least 3 tickers")
    params = {}
    raw = spec.get("params") or {}
    for p, (lo, hi, kind) in FAMILIES[fam].items():
        if p not in raw:
            raise SpecError(f"missing param {p}")
        v = raw[p]
        try:
            v = int(round(float(v))) if kind == "int" else round(float(v), 2)
        except (TypeError, ValueError):
            raise SpecError(f"param {p} is not a number")
        if not lo <= v <= hi:
            raise SpecError(f"param {p}={v} outside [{lo}, {hi}]")
        params[p] = v
    if fam == "sma_cross" and params["fast"] >= params["slow"]:
        raise SpecError("fast must be < slow")
    if fam == "rsi_revert" and params["lo"] >= params["hi"]:
        raise SpecError("lo must be < hi")
    if fam in PAIR and len(uni) != 2:
        raise SpecError(f"{fam} needs exactly 2 tickers")
    if fam == "macd_trend" and params["fast"] >= params["slow"]:
        raise SpecError("fast must be < slow")
    if fam in CROSS_SECTIONAL and params["top"] >= len(uni):
        raise SpecError("top must be smaller than the universe")
    reb = spec.get("rebalance", "D")
    if reb not in REBALANCE:
        raise SpecError(f"rebalance must be one of {sorted(REBALANCE)}")
    return {"family": fam, "universe": uni, "params": params, "rebalance": reb,
            "regime_filter": bool(spec.get("regime_filter", False))}


def spec_hash(spec: dict) -> str:
    s = json.dumps(validate(spec), sort_keys=True)
    return hashlib.sha1(s.encode()).hexdigest()[:12]


def universe_key(uni: list[str]) -> str:
    s = sorted(uni)
    for name, members in config.GROUPS.items():
        if s == sorted(members):
            return name
    return "+".join(s) if len(s) <= 4 else f"{len(s)} ETFs:{hashlib.sha1('+'.join(s).encode()).hexdigest()[:6]}"


def describe(spec: dict) -> str:
    p = ", ".join(f"{k}={v}" for k, v in spec["params"].items())
    u = universe_key(spec["universe"])
    rf = " +regime" if spec.get("regime_filter") else ""
    return f"{spec['family']}({p}) on {u} [{spec['rebalance']}]{rf}"


# ---------------------------------------------------------------- signals

def _rsi(px: pd.DataFrame, n: int) -> pd.DataFrame:
    d = px.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = up / dn.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def _hold_state(enter: pd.DataFrame, exit_: pd.DataFrame) -> pd.DataFrame:
    """1 from an entry day until (and including) the first exit day after it."""
    state = pd.DataFrame(np.nan, index=enter.index, columns=enter.columns)
    state[exit_] = 0.0
    state[enter] = 1.0
    return state.ffill().fillna(0.0)


def _equal_among(on: pd.DataFrame) -> pd.DataFrame:
    on = on.astype(float)
    n = len(on.columns)
    return on / n          # each slot is 1/N; unused slots sit in cash


def _top_k(score: pd.DataFrame, k: int, largest: bool = True) -> pd.DataFrame:
    r = score.rank(axis=1, ascending=not largest, method="first")
    pick = (r <= k) & score.notna()
    return pick.astype(float).div(k)


def target_weights(spec: dict, px: pd.DataFrame) -> pd.DataFrame:
    """Weights decided with information up to each row's close (no shift
    here; the backtester shifts by one day)."""
    spec = validate(spec)
    p = spec["params"]
    full = px
    px = full[spec["universe"]]
    fam = spec["family"]
    if fam == "sma_trend":
        w = _equal_among(px > px.rolling(p["n"]).mean())
    elif fam == "sma_cross":
        w = _equal_among(px.rolling(p["fast"]).mean() > px.rolling(p["slow"]).mean())
    elif fam == "tsmom":
        ret = px.shift(p["skip"]) / px.shift(p["skip"] + p["lookback"]) - 1
        w = _equal_among(ret > 0)
    elif fam == "xs_momentum":
        ret = px.shift(p["skip"]) / px.shift(p["skip"] + p["lookback"]) - 1
        w = _top_k(ret, p["top"])
    elif fam == "low_vol":
        vol = px.pct_change().rolling(p["n"]).std()
        w = _top_k(vol, p["top"], largest=False)
    elif fam == "rsi_revert":
        r = _rsi(px, p["n"])
        w = _equal_among(_hold_state(r < p["lo"], r > p["hi"]))
    elif fam == "donchian":
        hi = px.rolling(p["entry"]).max().shift(1)
        lo = px.rolling(p["exit"]).min().shift(1)
        w = _equal_among(_hold_state(px > hi, px < lo))
    elif fam == "dip_trend":
        up = px > px.rolling(p["trend"]).mean()
        dip = px < px.rolling(p["dip"]).min().shift(1)   # a fresh N-day low
        enter = up & dip
        # Hold for `hold` days after the latest entry.
        held = enter.astype(float).rolling(p["hold"], min_periods=1).max() > 0
        w = _equal_among(held & up)
    elif fam == "bb_revert":
        mean = px.rolling(p["n"]).mean()
        z = (px - mean) / px.rolling(p["n"]).std()
        w = _equal_among(_hold_state(z < -p["k"], z > 0))
    elif fam == "macd_trend":
        macd = px.ewm(span=p["fast"], adjust=False).mean() - px.ewm(span=p["slow"], adjust=False).mean()
        sig = macd.ewm(span=p["signal"], adjust=False).mean()
        w = _equal_among((macd > sig) & px.notna().cumsum().gt(p["slow"]))
    elif fam == "high_52w":
        hi = px.rolling(p["n"]).max()
        w = _equal_among(px >= hi * (1 - p["pct"] / 100))
    elif fam == "vol_target":
        # Trend filter, sized so each sleeve aims at `target` annual vol
        # (never above 100%: no leverage).
        vol = px.pct_change(fill_method=None).rolling(p["vwin"]).std() * np.sqrt(252)
        size = (p["target"] / vol).clip(upper=1.0)
        w = (px > px.rolling(p["n"]).mean()).astype(float) * size / len(px.columns)
    elif fam == "turn_of_month":
        # Days to month end from the business-day calendar, not from the
        # data, so the newest row knows it as well as any other.
        d = px.index.values.astype("datetime64[D]")
        month_end = (px.index + pd.offsets.BMonthEnd(0)).values.astype("datetime64[D]")
        left = np.busday_count(d, month_end)          # 0 on the last business day
        month_start = (px.index - pd.offsets.BMonthBegin(0)).values.astype("datetime64[D]")
        into = np.busday_count(month_start, d)        # 0 on the first business day
        on = pd.Series((left < p["before"]) | (into < p["after"] - 1), index=px.index)
        w = _equal_among(pd.DataFrame({t: on & px[t].notna() for t in px.columns}))
    elif fam == "ratio_switch":
        a, b = px.columns[0], px.columns[1]
        ratio = px[a] / px[b]
        up = ratio > ratio.rolling(p["n"]).mean()
        ready = ratio.rolling(p["n"]).mean().notna()
        w = pd.DataFrame({a: (up & ready).astype(float), b: (~up & ready).astype(float)})
    elif fam == "dual_momentum":
        ret = px / px.shift(p["lookback"]) - 1
        safe = full[SAFE_ASSET] / full[SAFE_ASSET].shift(p["lookback"]) - 1
        pick = _top_k(ret, p["top"])
        beats = ret.gt(safe, axis=0)
        w = pick * beats
        rest = (1 - w.sum(axis=1)).where(ret.notna().any(axis=1), 0.0)
        if SAFE_ASSET in w.columns:
            w[SAFE_ASSET] = w[SAFE_ASSET] + rest
        else:
            w[SAFE_ASSET] = rest
    elif fam == "st_reversal":
        ret = px / px.shift(p["lookback"]) - 1
        w = _top_k(ret, p["top"], largest=False)
    else:  # pragma: no cover - validate() already refused it
        raise SpecError(fam)

    if spec["regime_filter"]:
        # Flat whenever SPY is under its 200-day average. Decided at the same
        # close as everything else, so no lookahead.
        spy = full["SPY"]
        w = w.mul((spy > spy.rolling(200).mean()).astype(float), axis=0)

    w = w.fillna(0.0)
    if spec["rebalance"] != "D":
        # Hold the weights decided at each period's last day until the next.
        # "Last day of the period" must not depend on where the data ends:
        # on the newest row, the data alone would always call it a period end
        # and the forward test would log a rebalance that never happens. So
        # the newest row asks the calendar (next weekday) instead. A month
        # ending on a US holiday is the one case this gets a day early.
        freq = "W" if spec["rebalance"] == "W" else "M"
        key = w.index.to_period(freq)
        last = pd.Series(key != pd.Series(key).shift(-1).values, index=w.index)
        nxt = (w.index[-1] + pd.offsets.BDay(1)).to_period(freq)
        last.iloc[-1] = nxt != key[-1]
        w = w.where(last, np.nan).ffill().fillna(0.0)
    return w

