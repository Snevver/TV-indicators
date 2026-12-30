"""Frank's yen breakout, the same rule as decideYen in trade.snev.dev/quant/lib/funded.js. Only calculations, no connection."""
from datetime import datetime, timezone
from math import floor
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
FROM, TO, OUT = 180, 360, 1080  # range 03:00-06:00, out 18:00 on the New York + 7 hours clock
RISK = 150.0  # dollars at the stop, 0.3% of $50,000
PIP = 0.01
LATE = 15 * 60  # a breakout older than this is not chased


def clock(t):
    """(day, minute of the day, is it a weekday) on New York + 7 hours."""
    d = datetime.fromtimestamp(t + 7 * 3600, timezone.utc).astimezone(NY)
    return d.strftime("%Y-%m-%d"), d.hour * 60 + d.minute, d.weekday() < 5


def at(t, minute):
    """Unix time of this minute on the same day as t."""
    m = clock(t)[1]
    return int(t // 60 * 60 + (minute - m) * 60)


def night_range(bars, t):
    """(high, low, None) or (None, None, why not). bars: 5-minute dicts with time, high, low."""
    day = clock(t)[0]
    r = [b for b in bars if clock(b["time"])[0] == day and FROM <= clock(b["time"])[1] < TO]
    if len(r) < 27:
        return None, None, f"only {len(r)} of 36 candles of the night range"
    hi, lo = round(max(b["high"] for b in r), 3), round(min(b["low"] for b in r), 3)
    if hi - lo < 0.03 - 1e-9:
        return None, None, "the night range is too small"
    return hi, lo, None


def first_break(bars, hi, lo):
    """(direction, time) of the first 1-minute candle that touched a side, or None."""
    for b in bars:
        if b["high"] >= hi or b["low"] <= lo:
            return (1 if b["high"] >= hi else -1), b["time"]
    return None


def lots(entry, sl, risk=RISK):
    n = floor(risk / (abs(entry - sl) * 100000 / sl) * 100 + 1e-9) / 100
    return n if n >= 0.01 else 0.0


def cost_pips(direction, wanted, got, entry):
    """What a fill cost against the wanted price, in pips. Positive is worse for us."""
    return round((got - wanted) * direction * (1 if entry else -1) / PIP, 2)
