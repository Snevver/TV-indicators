"""Bar-by-bar backtest of one bot, pricing the option with optionmodel.

Fills, in order of how pessimistic they are:
- entry at the NEXT bar's open (the signal is only known when a bar closes),
  paying half the bid/ask spread plus a per-contract fee;
- inside a bar, if both the stop and the target could have been hit, the stop
  is assumed to have come first;
- a stop that the bar gaps through fills at the bar's open, not at the stop;
- the trailing peak only moves at the end of a bar, so a bar's own high can't
  set a trail that its own low then hits.
"""
from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from . import indicators
from .optionmodel import bs_price, minutes_to_expiry
from .rules import Config, ExitManager, Signal, SignalEngine, hm


@dataclass
class Trade:
    bot: str
    day: str
    side: str
    strategy: str
    reason: str
    entry_time: str
    exit_time: str
    strike: float
    contracts: int
    entry_px: float          # $ per share paid, spread included
    exit_px: float           # $ per share received, spread included
    exit_reason: str
    pnl: float               # $ after spread and fees
    pnl_pct: float
    und_entry: float
    und_exit: float
    und_move_bps: float      # QQQ's move in the trade's direction: model-free
    held_min: int
    detail: dict


def _opt(kind, S, K, mins, cfg):
    return bs_price(kind, S, K, minutes_to_expiry(mins, cfg.dte), cfg.iv)


def _solve_und(kind, K, mins, cfg, target, lo, hi):
    for _ in range(40):
        mid = (lo + hi) / 2
        v = _opt(kind, mid, K, mins, cfg)
        if (v < target) == (kind == "call"):
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def run(df: pd.DataFrame, cfg: Config, entries: list | None = None) -> list[Trade]:
    """df: output of indicators.add_indicators. entries: optional forced list of
    (bar_index, side) used by the random-entry baseline instead of the signals."""
    bm = indicators.bar_minutes(df)
    eng = SignalEngine(cfg, bm)
    trades: list[Trade] = []
    rows = list(df.itertuples())
    forced = {i: s for i, s in (entries or [])}
    pending: Signal | None = None
    pos = None
    day, day_pnl, streak, halted = None, 0.0, 0, False
    flat_at = hm(cfg.flat_at)

    for i, row in enumerate(rows):
        ts = row.Index
        if row.day != day:
            day, day_pnl, streak, halted = row.day, 0.0, 0, False
            pending = None
            if pos is not None:  # should not happen: positions close at flat_at
                pos = None

        # 1) fill an entry decided on the previous bar's close, at this bar's open
        if pending is not None and pos is None:
            kind = pending.side
            K = round(row.open) + (cfg.strike_offset if kind == "call" else -cfg.strike_offset)
            mid = _opt(kind, row.open, K, row.mins, cfg)
            px = mid + cfg.half_spread
            n = max(1, int(cfg.budget // (px * 100)))
            pos = dict(sig=pending, kind=kind, K=K, px=px, n=n, i=i, ts=ts, und=row.open,
                       em=ExitManager(cfg, mid))
        pending = None

        # 2) manage the open position through this bar
        if pos is not None:
            kind, K, em = pos["kind"], pos["K"], pos["em"]
            o = _opt(kind, row.open, K, row.mins, cfg)
            worst_und = row.low if kind == "call" else row.high
            best_und = row.high if kind == "call" else row.low
            w = _opt(kind, worst_und, K, row.mins, cfg)
            b = _opt(kind, best_und, K, row.mins, cfg)
            c = _opt(kind, row.close, K, row.mins + bm, cfg)
            stop, why = em.stop_level()
            tgt = em.target_level()
            exit_mid, exit_why = None, None
            if stop > 0 and o <= stop:
                exit_mid, exit_why = o, why
            elif stop > 0 and w <= stop:
                exit_mid, exit_why = stop, why
            elif tgt is not None and o >= tgt:
                exit_mid, exit_why = o, "Quick target"
            elif tgt is not None and b >= tgt:
                exit_mid, exit_why = tgt, "Quick target"
            elif row.mins + bm >= flat_at:
                exit_mid, exit_why = c, "End of day"
            elif (row.mins + bm) - (pos["ts"].hour * 60 + pos["ts"].minute) >= cfg.max_hold_min:
                exit_mid, exit_why = c, "Time stop"
            if exit_mid is None:
                em.update_peak(b)
            else:
                out = max(exit_mid - cfg.half_spread, 0.0)
                pnl = (out - pos["px"]) * 100 * pos["n"] - 2 * cfg.fee_per_contract * pos["n"]
                if exit_why in ("End of day", "Time stop"):
                    und_exit = row.close
                elif exit_mid == o:
                    und_exit = row.open
                else:  # the QQQ price at which the option was worth exit_mid
                    und_exit = _solve_und(kind, K, row.mins, cfg, exit_mid, row.low, row.high)
                sgn = 1 if kind == "call" else -1
                exit_ts = ts + pd.Timedelta(minutes=bm)
                trades.append(Trade(
                    bot=cfg.name, day=str(row.day), side=kind.upper(), strategy=pos["sig"].strategy,
                    reason=pos["sig"].reason, entry_time=pos["ts"].isoformat(), exit_time=exit_ts.isoformat(),
                    strike=float(K), contracts=pos["n"], entry_px=round(pos["px"], 2), exit_px=round(out, 2),
                    exit_reason=exit_why, pnl=round(pnl, 2), pnl_pct=round(out / pos["px"] - 1, 4),
                    und_entry=round(pos["und"], 2), und_exit=round(float(und_exit), 2),
                    und_move_bps=round(sgn * (und_exit / pos["und"] - 1) * 1e4, 2),
                    held_min=int((exit_ts - pos["ts"]).total_seconds() // 60), detail=pos["sig"].detail))
                day_pnl += pnl
                streak = streak + 1 if pnl < 0 else 0
                if cfg.daily_loss_limit and day_pnl <= -cfg.daily_loss_usd:
                    halted = True
                if cfg.loss_brake and streak >= cfg.loss_brake_n:
                    halted = True
                if cfg.profit_brake and day_pnl >= cfg.profit_brake_usd:
                    halted = True
                pos = None

        # 3) read this closed bar for a new entry (filled next bar)
        can = cfg.enabled and pos is None and not halted and i + 1 < len(rows) and rows[i + 1].day == row.day
        if entries is not None:
            eng.on_bar(ts, row, False)
            if can and i in forced and hm(cfg.first_entry) <= row.mins + bm <= hm(cfg.last_entry):
                pending = Signal(forced[i], "Random", "Random entry")
        else:
            sig = eng.on_bar(ts, row, can)
            if sig is not None:
                pending = sig
    return trades


# ---------------------------------------------------------------- statistics

Z_EULER = 0.5772156649


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _ninv(p):
    # Acklam-free: bisection is plenty fast for a handful of calls
    lo, hi = -10.0, 10.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if _ncdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def deflated_sharpe(daily: np.ndarray, n_trials: int, var_trials: float) -> float:
    """Probability the daily Sharpe beats the best of n_trials noise strategies
    (Bailey & Lopez de Prado)."""
    n = len(daily)
    if n < 3 or np.std(daily) == 0:
        return 0.0
    sr = float(np.mean(daily) / np.std(daily, ddof=1))
    x = (daily - daily.mean()) / daily.std(ddof=1)
    skew, kurt = float(np.mean(x ** 3)), float(np.mean(x ** 4))
    sr0 = 0.0
    if n_trials > 1:
        sd = math.sqrt(max(var_trials, 1e-12))
        sr0 = sd * ((1 - Z_EULER) * _ninv(1 - 1 / n_trials) + Z_EULER * _ninv(1 - 1 / (n_trials * math.e)))
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    if denom <= 0:
        return 0.0
    return _ncdf((sr - sr0) * math.sqrt(n - 1) / math.sqrt(denom))


def daily_pnl(trades: list[Trade], days: list) -> np.ndarray:
    s = pd.Series(0.0, index=[str(d) for d in days])
    for t in trades:
        s[t.day] += t.pnl
    return s.values


def summary(trades: list[Trade], days: list) -> dict:
    pnl = np.array([t.pnl for t in trades]) if trades else np.zeros(0)
    d = daily_pnl(trades, days)
    wins = pnl[pnl > 0]
    losses = pnl[pnl <= 0]
    eq = np.cumsum(d)
    dd = float((eq - np.maximum.accumulate(np.concatenate([[0], eq]))[1:]).min()) if len(eq) else 0.0
    return {
        "trades": int(len(pnl)),
        "days": len(days),
        "net": round(float(pnl.sum()), 2),
        "win_rate": round(float(len(wins) / len(pnl)), 3) if len(pnl) else 0.0,
        "avg_win": round(float(wins.mean()), 2) if len(wins) else 0.0,
        "avg_loss": round(float(losses.mean()), 2) if len(losses) else 0.0,
        "per_trade": round(float(pnl.mean()), 2) if len(pnl) else 0.0,
        "worst_day": round(float(d.min()), 2) if len(d) else 0.0,
        "best_day": round(float(d.max()), 2) if len(d) else 0.0,
        "max_drawdown": round(dd, 2),
        "green_days": round(float((d > 0).sum() / max(1, (d != 0).sum())), 3),
        "daily_sharpe": round(float(d.mean() / d.std(ddof=1)), 4) if len(d) > 2 and d.std() > 0 else 0.0,
        "und_move_bps": round(float(np.mean([t.und_move_bps for t in trades])), 2) if trades else 0.0,
    }


def random_baseline(df: pd.DataFrame, cfg: Config, n_trades: int, seeds: int = 100) -> list[float]:
    """Same exits, same costs, same number of trades, but entries at random bars in
    a random direction. If the real entries can't beat this, they carry no edge."""
    bm = indicators.bar_minutes(df)
    ok = [i for i, m in enumerate(df.mins.values)
          if hm(cfg.first_entry) <= m + bm <= hm(cfg.last_entry)]
    nets = []
    for s in range(seeds):
        rng = random.Random(s)
        k = min(len(ok), max(1, n_trades))
        picks = sorted(rng.sample(ok, k))
        ent = [(i, rng.choice(["call", "put"])) for i in picks]
        nets.append(sum(t.pnl for t in run(df, cfg, entries=ent)))
    return nets


def trades_to_dicts(trades: list[Trade]) -> list[dict]:
    return [asdict(t) for t in trades]
