"""Black-Scholes pricing to *model* an option's price from QQQ's price.

We have no historical options quotes, so backtests price the contract from the
underlying with a flat implied volatility. This gets the shape right (leverage,
time decay, a call gaining when QQQ rises) but not the detail: real IV moves
intraday, spikes on selloffs and differs by strike. Treat modelled option P&L as
an estimate; the model-free number to trust is how far QQQ moved in the trade's
favour (see backtest.Trade.und_move_bps).
"""
from __future__ import annotations

import math

YEAR_MIN = 365 * 24 * 60


def _ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_price(kind: str, S: float, K: float, minutes_left: float, iv: float, r: float = 0.04) -> float:
    """Price per share. kind is 'call' or 'put'."""
    T = max(minutes_left, 1.0) / YEAR_MIN
    if T <= 0 or iv <= 0:
        return max(0.0, S - K) if kind == "call" else max(0.0, K - S)
    v = iv * math.sqrt(T)
    d1 = (math.log(S / K) + (r + iv * iv / 2) * T) / v
    d2 = d1 - v
    if kind == "call":
        return S * _ncdf(d1) - K * math.exp(-r * T) * _ncdf(d2)
    return K * math.exp(-r * T) * _ncdf(-d2) - S * _ncdf(-d1)


def minutes_to_expiry(now_mins_of_day: int, dte: int) -> float:
    """Calendar minutes from now until 16:00 on expiry day, `dte` trading days out.
    Weekends are ignored on purpose (small effect, and it keeps the model simple)."""
    return (16 * 60 - now_mins_of_day) + dte * 24 * 60
