"""Every knob in one place. All overridable by environment variable so the
systemd units and the CLI agree (same env files as the momentum bot)."""
from __future__ import annotations

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent          # strategy-lab/
REPO = HERE.parent


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


def _s(name: str, default: str) -> str:
    return os.environ.get(name, default).strip() or default


STATE = Path(_s("LAB_STATE", str(HERE / "state")))
DB_PATH = STATE / "lab.sqlite"
BRAIN_DIR = STATE / "brain"
BOARD_HTML = STATE / "board.html"
PRICE_CACHE = STATE / "prices.csv.gz"

# auto: yfinance if installed and reachable, else the repo's exported file.
# local: only the exported file (offline, reproducible).
DATA_SOURCE = _s("LAB_DATA", "auto")
LOCAL_ETF_FILE = REPO / "_data-export" / "data" / "etfs_daily.csv.gz"

# The research universe: liquid ETFs only. Deliberately NOT the momentum bot's
# 40 stocks, and the lab never trades anyway, so nothing here can touch that
# book. ETFs also sidestep most survivorship bias: an index fund doesn't go
# bankrupt the way a single stock in a hand-picked list can.
UNIVERSE = ["SPY", "QQQ", "IWM", "DIA", "MDY", "EFA", "EEM", "TLT", "IEF",
            "LQD", "HYG", "GLD", "SLV", "USO", "VNQ", "XLB", "XLE", "XLF",
            "XLI", "XLK", "XLP", "XLU", "XLV", "XLY", "SMH", "XBI", "KRE"]

# Named baskets the scout draws from. A universe equal to one of these is shown
# by name in lessons and on the board.
GROUPS = {
    "sectors": ["XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY"],
    "assets": ["SPY", "EFA", "EEM", "TLT", "IEF", "GLD", "VNQ", "HYG"],
    "equity_styles": ["SPY", "QQQ", "IWM", "MDY", "DIA", "EFA", "EEM"],
    "bonds_credit": ["TLT", "IEF", "LQD", "HYG"],
    "real_assets": ["GLD", "SLV", "USO", "VNQ", "XLE"],
    "industries": ["SMH", "XBI", "KRE", "XLK", "XLF", "XLE"],
    "all": list(UNIVERSE),
}

# In-sample vs holdout. The critic optimises nothing on the holdout; it only
# looks once, at the end, and a strategy that fails it is dead.
IS_START = _s("LAB_IS_START", "2007-06-01")   # HYG exists from 2007-04
IS_END = _s("LAB_IS_END", "2018-12-31")

COST_BPS = _f("LAB_COST_BPS", 10.0)           # per unit of turnover, one way
FORWARD_CAPITAL = _f("LAB_FORWARD_CAPITAL", 10_000.0)

# Critic thresholds. Change these and every past verdict stops being
# comparable, so the value in force is stored with each verdict.
MIN_TRADES = int(_f("LAB_MIN_TRADES", 30))
MIN_EXCESS_SHARPE = _f("LAB_MIN_EXCESS_SHARPE", 0.10)  # over buy & hold of its universe
DSR_PASS = _f("LAB_DSR_PASS", 0.95)
DSR_FLAG = _f("LAB_DSR_FLAG", 0.80)
COST_STRESS_X = _f("LAB_COST_STRESS_X", 3.0)
NEIGHBOUR_KEEP = _f("LAB_NEIGHBOUR_KEEP", 0.5)  # neighbours keep >= half the Sharpe
BLOCK_YEARS = int(_f("LAB_BLOCK_YEARS", 3))
BLOCK_WIN_SHARE = _f("LAB_BLOCK_WIN_SHARE", 0.6)
MAX_DD = _f("LAB_MAX_DD", 0.45)

# Lessons: after this many deaths of one family on one universe with nothing
# ever surviving, the scout stops proposing that combination.
LESSON_BAN = int(_f("LAB_LESSON_BAN", 6))

# Forward test: retire a survivor whose paper drawdown exceeds this multiple
# of its backtest drawdown.
FORWARD_DD_RETIRE_X = _f("LAB_FORWARD_DD_RETIRE_X", 1.5)

# Optional LLM scout (Grok, as in the survival bot). Off unless asked for.
XAI_URL = _s("XAI_BASE_URL", "https://api.x.ai/v1").rstrip("/") + "/chat/completions"
LAB_MODEL = _s("LAB_MODEL", "grok-4.3")

DISCORD_WEBHOOK = os.environ.get("LAB_DISCORD_WEBHOOK", "").strip()
