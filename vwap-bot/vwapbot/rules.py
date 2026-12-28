"""The trading rules, reconstructed from the reel.

What the reel shows (and so what is copied): QQQ on 1-minute bars, EMA 9/21/50,
VWAP and RSI 14; three bots; "Original" entries = VWAP cross, EMA50 cross,
opening-range break, each once a day per direction; "Trend" entries = trend
continuation with EMAs stacked and price on the right side of VWAP, after a
pullback; a trend filter and a chop filter; exits = stop loss, trailing stop,
profit lock, quick target; daily loss limit, loss brake, profit brake; next-day
expiry options, ~11-23 contracts.

What the reel does NOT show (and so every number below is our own default, not
his): stop/target/trail sizes, how chop is measured, how deep a pullback must
be, the strike, the size per risk level. Change them in the dashboard or a
config file; the backtest will tell you what each choice is worth.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields

RISK_BUDGET = {"low": 1000.0, "medium": 2500.0, "high": 5000.0}  # $ premium per trade


@dataclass
class Config:
    name: str = "QQQ"
    symbol: str = "QQQ"
    style: str = "original"          # original | trend | both | none (extra families only)
    enabled: bool = True             # "Auto trading"
    # entries
    vwap_cross: bool = True
    ema50_cross: bool = True
    orb: bool = True
    or_minutes: int = 15
    trend_max_per_day: int = 4
    # extra entry families (not in the reel; here for the wider search)
    macd_cross: bool = False         # MACD crosses its signal line
    bb_break: bool = False           # close breaks out of the Bollinger band (momentum)
    bb_revert: bool = False          # close comes back inside the band (mean reversion)
    rsi_revert: bool = False         # RSI crosses back up through 30 / down through 70
    supertrend_flip: bool = False    # Supertrend(10, 3) changes direction
    pd_break: bool = False           # close breaks yesterday's high / low
    volume_filter: bool = False      # only enter on a bar with volume >= vol_mult x 20-bar average
    vol_mult: float = 1.5
    atr_filter: bool = False         # only enter when ATR is at least atr_min_bps of price
    atr_min_bps: float = 5.0
    # filters
    trend_filter: bool = True        # calls only when EMA21 > EMA50, puts the reverse
    chop_filter: bool = True         # skip when price whipped through VWAP a lot lately
    chop_lookback_min: int = 30
    chop_max_crosses: int = 3
    rsi_guard: bool = True           # no calls into RSI > hi, no puts into RSI < lo
    rsi_hi: float = 75.0
    rsi_lo: float = 25.0
    first_entry: str = "09:45"
    last_entry: str = "15:30"
    flat_at: str = "15:55"
    # exits, as a fraction of the option's entry price
    stop_loss: bool = True
    stop_pct: float = 0.25
    quick_target: bool = True
    target_pct: float = 0.30
    trailing_stop: bool = True
    trail_arm_pct: float = 0.10
    trail_pct: float = 0.10          # give back this fraction of the peak
    profit_lock: bool = True
    lock_arm_pct: float = 0.15
    lock_floor_pct: float = 0.05
    max_hold_min: int = 45
    # day-level brakes, in $
    daily_loss_limit: bool = True
    daily_loss_usd: float = 1500.0
    loss_brake: bool = True          # stop for the day after N losses in a row
    loss_brake_n: int = 3
    profit_brake: bool = False       # stop for the day once up this much
    profit_brake_usd: float = 3000.0
    # sizing and contract
    risk_level: str = "medium"
    dte: int = 1
    strike_offset: float = 0.0       # 0 = at the money; +1 = $1 out of the money
    # backtest model only
    iv: float = 0.20
    half_spread: float = 0.02        # $ per share, paid on each side
    fee_per_contract: float = 0.03   # regulatory/clearing, each side

    @classmethod
    def from_dict(cls, d: dict) -> "Config":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def budget(self) -> float:
        return RISK_BUDGET.get(self.risk_level, RISK_BUDGET["medium"])


def hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def default_bots() -> list[Config]:
    """The three bots from the reel. 'QQQ OG' is the original entries with no filters."""
    return [
        Config(name="QQQ", style="original"),
        Config(name="QQQ OG", style="original", trend_filter=False, chop_filter=False, rsi_guard=False),
        Config(name="QQQ TREND", style="trend"),
    ]


@dataclass
class Signal:
    side: str                        # call | put
    strategy: str                    # Original | Trend
    reason: str                      # "VWAP cross", "EMA50 cross", "Opening-range break", "Trend continuation"
    detail: dict = field(default_factory=dict)


class SignalEngine:
    """Feed it closed bars in order (rows of indicators.add_indicators); it returns
    at most one entry Signal per bar. Holds the per-day 'done for today' state."""

    def __init__(self, cfg: Config, bar_minutes: int):
        self.cfg = cfg
        self.bar_minutes = bar_minutes
        self.day = None
        self.prev = None
        self.used: set[tuple[str, str]] = set()
        self.trend_count = 0
        self.armed = {"call": False, "put": False}
        self.cross_hist: list[int] = []
        self.status = "Waiting for the open"
        self.watch: dict = {}

    def _new_day(self, day):
        self.day = day
        self.prev = None
        self.used.clear()
        self.trend_count = 0
        self.armed = {"call": False, "put": False}
        self.cross_hist = []

    def _chop(self) -> bool:
        n = max(1, self.cfg.chop_lookback_min // self.bar_minutes)
        return sum(self.cross_hist[-n:]) >= self.cfg.chop_max_crosses

    def _filters_ok(self, side: str, row) -> tuple[bool, str]:
        c = self.cfg
        if c.trend_filter:
            if side == "call" and not row.ema21 > row.ema50:
                return False, "trend filter (EMA21 below EMA50)"
            if side == "put" and not row.ema21 < row.ema50:
                return False, "trend filter (EMA21 above EMA50)"
        if c.chop_filter and self._chop():
            return False, "chop filter (whipping through VWAP)"
        if c.volume_filter and row.vol_ratio < c.vol_mult:
            return False, f"volume filter ({row.vol_ratio:.1f}x average)"
        if c.atr_filter and row.atr / row.close * 1e4 < c.atr_min_bps:
            return False, "ATR filter (too quiet)"
        if c.rsi_guard:
            if side == "call" and row.rsi > c.rsi_hi:
                return False, f"RSI {row.rsi:.0f} too high for a call"
            if side == "put" and row.rsi < c.rsi_lo:
                return False, f"RSI {row.rsi:.0f} too low for a put"
        return True, ""

    def on_bar(self, ts, row, can_enter: bool) -> Signal | None:
        c = self.cfg
        if row.day != self.day:
            self._new_day(row.day)
        p = self.prev
        self.prev = row
        if p is None:
            self.status = "Reading the trend..."
            return None
        crossed = (p.close - p.vwap) * (row.close - row.vwap) < 0
        self.cross_hist.append(1 if crossed else 0)

        end_mins = row.mins + self.bar_minutes  # the bar has closed at this time
        cands: list[Signal] = []
        snap = {
            "QQQ": round(float(row.close), 2),
            "EMA 9/21/50": [round(float(row.ema9), 2), round(float(row.ema21), 2), round(float(row.ema50), 2)],
            "VWAP": round(float(row.vwap), 2),
            "RSI": round(float(row.rsi), 1),
        }

        if c.style in ("original", "both"):  # "none" = only the extra families
            if c.vwap_cross:
                if p.close <= p.vwap < row.close:
                    cands.append(Signal("call", "Original", "VWAP cross"))
                elif p.close >= p.vwap > row.close:
                    cands.append(Signal("put", "Original", "VWAP cross"))
            if c.ema50_cross:
                if p.close <= p.ema50 < row.close:
                    cands.append(Signal("call", "Original", "EMA50 cross"))
                elif p.close >= p.ema50 > row.close:
                    cands.append(Signal("put", "Original", "EMA50 cross"))
            if c.orb and row.or_high == row.or_high:  # not NaN
                if p.close <= p.or_high < row.close:
                    cands.append(Signal("call", "Original", "Opening-range break"))
                elif p.close >= p.or_low > row.close:
                    cands.append(Signal("put", "Original", "Opening-range break"))

        def x(cond_up, cond_dn, name):
            if cond_up:
                cands.append(Signal("call", "Indicator", name))
            elif cond_dn:
                cands.append(Signal("put", "Indicator", name))

        if c.macd_cross:
            x(p.macd <= p.macd_sig and row.macd > row.macd_sig, p.macd >= p.macd_sig and row.macd < row.macd_sig, "MACD cross")
        if c.bb_break:
            x(p.close <= p.bb_up < row.close, p.close >= p.bb_lo > row.close, "Bollinger break")
        if c.bb_revert:
            x(p.close < p.bb_lo <= row.close, p.close > p.bb_up >= row.close, "Bollinger revert")
        if c.rsi_revert:
            x(p.rsi < 30 <= row.rsi, p.rsi > 70 >= row.rsi, "RSI revert")
        if c.supertrend_flip:
            x(p.st_dir < 0 < row.st_dir, p.st_dir > 0 > row.st_dir, "Supertrend flip")
        if c.pd_break and row.pdh == row.pdh:
            x(p.close <= p.pdh < row.close, p.close >= p.pdl > row.close, "Prior-day break")

        if c.style in ("trend", "both"):
            up = row.ema9 > row.ema21 > row.ema50 and row.close > row.vwap
            dn = row.ema9 < row.ema21 < row.ema50 and row.close < row.vwap
            if not up:
                self.armed["call"] = False
            if not dn:
                self.armed["put"] = False
            if up and row.low <= row.ema21:
                self.armed["call"] = True
            if dn and row.high >= row.ema21:
                self.armed["put"] = True
            if self.trend_count < c.trend_max_per_day:
                if up and self.armed["call"] and row.close > row.ema9 and row.close > row.open:
                    cands.append(Signal("call", "Trend", "Trend continuation"))
                elif dn and self.armed["put"] and row.close < row.ema9 and row.close < row.open:
                    cands.append(Signal("put", "Trend", "Trend continuation"))
            self.status = ("Watching for a pullback..." if (up or dn) else "Waiting for its setup...")

        in_window = hm(c.first_entry) <= end_mins <= hm(c.last_entry)
        if c.orb:
            in_window = in_window or (hm("09:30") + c.or_minutes <= end_mins <= hm(c.last_entry))

        for s in cands:
            key = (s.reason, s.side)
            if s.strategy in ("Original", "Indicator") and key in self.used:
                continue
            if s.reason != "Opening-range break" and not hm(c.first_entry) <= end_mins <= hm(c.last_entry):
                continue
            if not in_window or not can_enter:
                continue
            ok, why = self._filters_ok(s.side, row)
            if not ok:
                self.status = f"Signal forming, but a filter says no: {why}"
                continue
            if s.strategy in ("Original", "Indicator"):
                self.used.add(key)
            else:
                self.trend_count += 1
                self.armed[s.side] = False
            stack = "up (9 > 21 > 50)" if row.ema9 > row.ema21 > row.ema50 else (
                "down (9 < 21 < 50)" if row.ema9 < row.ema21 < row.ema50 else "mixed")
            vw = row.close - row.vwap
            s.detail = dict(snap, **{
                "EMA stack": stack,
                "vs VWAP": f"QQQ {'above' if vw >= 0 else 'below'} by ${abs(vw):.2f}",
            })
            self.status = f"In a {s.side.upper()} trade"
            return s
        return None


class ExitManager:
    """Tracks one open option position and decides when to sell, on the option's price."""

    def __init__(self, cfg: Config, entry: float):
        self.cfg = cfg
        self.entry = entry
        self.peak = entry
        self.locked = False

    def stop_level(self) -> tuple[float, str]:
        c, e = self.cfg, self.entry
        lvl, why = (e * (1 - c.stop_pct), "Stop loss") if c.stop_loss else (0.0, "")
        if c.profit_lock and self.locked and e * (1 + c.lock_floor_pct) > lvl:
            lvl, why = e * (1 + c.lock_floor_pct), "Profit lock"
        if c.trailing_stop and self.peak >= e * (1 + c.trail_arm_pct):
            t = self.peak * (1 - c.trail_pct)
            if t > lvl:
                lvl, why = t, "Trailing stop"
        return lvl, why

    def target_level(self) -> float | None:
        return self.entry * (1 + self.cfg.target_pct) if self.cfg.quick_target else None

    def update_peak(self, best: float):
        self.peak = max(self.peak, best)
        if self.peak >= self.entry * (1 + self.cfg.lock_arm_pct):
            self.locked = True
