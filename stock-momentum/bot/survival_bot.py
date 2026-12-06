#!/usr/bin/env python3
"""The survival bot: an LLM (Grok) trades a small, fenced-off pot and dies if
it loses it.

    python3 survival_bot.py --status           # what it holds, alive or dead
    python3 survival_bot.py --dry              # ask Grok, print, send nothing
    python3 survival_bot.py                    # one tick on the DEMO account
    python3 survival_bot.py --env live         # refused unless SURVIVAL_ALLOW_LIVE=yes
    python3 survival_bot.py --reincarnate      # a dead bot starts a new life

WHAT IT IS
An experiment, separate from the momentum strategy. It is given a pot
(SURVIVAL_POT, default 50 in the account currency). Every tick it is shown its
cash, its holdings and a little price data for a short watchlist, and asked what
to do. If its equity falls to SURVIVAL_DEATH_FLOOR it sells everything and is
switched off for good.

WHAT IT IS NOT
An edge. Telling a language model it will "die" does not make it better at
predicting prices; it has no information the market has not already priced in,
and a hard floor tends to push a near-dead gambler toward bigger bets, not
better ones. Treat this as an experiment you can watch, not as a strategy. The
momentum bot has a measured history; this has none.

There is also no leverage here, and that is not a choice made in this file:
Trading 212's public API only works on Invest and Stocks ISA accounts -- no CFD
-- so every order is a plain long buy or sell of real shares.

THE RULES ARE IN THE CODE, NOT THE PROMPT
The model proposes. This file decides what is actually sent:
  * only tickers on the watchlist, never one of the momentum strategy's 40 (the
    momentum bot adopts any broker position in its universe, so an overlap
    would hand our shares to it);
  * long only: never sell more than the bot's own ledger holds AND the broker
    shows;
  * never spend more than the ledger's cash, less a buffer for the FX fee;
  * a cap on orders per tick and per day;
  * only while the US market is open;
  * a network failure while sending an order freezes the bot until you look
    (--resolve), the same never-send-twice rule the momentum bot follows.

THE POT IS A LEDGER, THE SAME WAY THE MOMENTUM BOT'S CASH IS
The broker account holds more than 50. Nothing at Trading 212 fences the pot
off; the ledger in survival-<env>.json is the only thing that does. Its cash is
pot - buys + sells - estimated FX fees - what its own thinking cost (the Grok
bill, converted to the account currency, unless SURVIVAL_CHARGE_API=off). Fills
are assumed at the quote used to size them; positions are re-read from the
broker each tick and the ledger only ever shrinks to match, never grows.

SETTINGS (same env files as the momentum bot)
  XAI_API_KEY              required for anything but --status
  SURVIVAL_MODEL           default grok-4.3
  SURVIVAL_PRICE_IN/OUT    USD per million tokens, default 1.25 / 2.50
  SURVIVAL_POT             default 50
  SURVIVAL_DEATH_FLOOR     default 5 (below ~1 Trading 212 refuses orders anyway)
  SURVIVAL_WATCHLIST       comma list, default below
  SURVIVAL_MAX_ORDERS_DAY  default 6
  SURVIVAL_CHARGE_API      on|off, default on
  SURVIVAL_ALLOW_LIVE      must be "yes" for --env live
"""
from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Environment. A copy of momentum_bot's loader, for the same reason it copies
# the web app's: importing momentum_bot (2,900 lines, side effects at import)
# to borrow fifteen lines is worse coupling than the duplicate. Must run before
# `import t212`, which reads T212_ENV at import.
ETC_ENV = "/etc/momentum-bot.env"
USER_ENV = os.path.join(
    os.environ.get("MOMENTUM_CONFIG_DIR")
    or os.path.join(os.path.expanduser("~"), ".config", "momentum"),
    "momentum.env")
_PRESET_ENV = frozenset(os.environ)


def _parse_env_file(path: str):
    out = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                out[k.strip()] = v
    except (FileNotFoundError, OSError):
        return None
    return out


if "SURVIVAL_NO_ENV_FILES" not in os.environ:          # tests set this
    for _p in (ETC_ENV, USER_ENV):
        for _k, _v in (_parse_env_file(_p) or {}).items():
            if _k not in _PRESET_ENV:
                os.environ[_k] = _v

# Unlike the momentum bot, the default here is DEMO. Live has to be asked for
# twice: --env live on the command line AND SURVIVAL_ALLOW_LIVE=yes.
_env = "demo"
if "--env" in sys.argv:
    _i = sys.argv.index("--env")
    if _i + 1 < len(sys.argv) and sys.argv[_i + 1] in ("demo", "live"):
        _env = sys.argv[_i + 1]
os.environ["T212_ENV"] = _env

try:
    import t212
except Exception:                                      # noqa: BLE001
    t212 = None
try:
    import discord_api
except Exception:                                      # noqa: BLE001
    discord_api = None


def _f(name, default):
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return float(default)


ENV = _env
STATE = os.path.join(HERE, f"survival-{ENV}.json")
POT = _f("SURVIVAL_POT", 50)
DEATH_FLOOR = _f("SURVIVAL_DEATH_FLOOR", 5)
MODEL = os.environ.get("SURVIVAL_MODEL", "grok-4.3").strip()
PRICE_IN = _f("SURVIVAL_PRICE_IN", 1.25)      # USD / 1M input tokens
PRICE_OUT = _f("SURVIVAL_PRICE_OUT", 2.50)    # USD / 1M output (incl. reasoning)
XAI_URL = os.environ.get("XAI_BASE_URL", "https://api.x.ai/v1").rstrip("/") + "/chat/completions"
MAX_ORDERS_TICK = 3
MAX_ORDERS_DAY = int(_f("SURVIVAL_MAX_ORDERS_DAY", 6))
CHARGE_API = os.environ.get("SURVIVAL_CHARGE_API", "on").strip().lower() != "off"
FX_FEE = 0.0015         # Trading 212's ~0.15% per conversion, each way
CASH_BUFFER = 0.01      # 1%: fee + share rounding + the broker's reservation cushion
MIN_ORDER = 1.0         # Trading 212 will not fill a fractional order below ~1
ORDER_GAP_SEC = 2       # see momentum_bot: stacked reservations get refused
NOTES_KEPT = 8

# None of these are in the momentum universe -- checked at start-up, not trusted.
DEFAULT_WATCHLIST = "TSLA,META,AMD,AVGO,PLTR,COIN,CRM,ADBE,UBER,SHOP,NOW,PANW"
WATCHLIST = [t.strip().upper() for t in
             os.environ.get("SURVIVAL_WATCHLIST", DEFAULT_WATCHLIST).split(",") if t.strip()]


def momentum_universe() -> set:
    """Read UNIVERSE out of momentum_bot.py without importing it."""
    try:
        with open(os.path.join(HERE, "momentum_bot.py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
    except (OSError, SyntaxError):
        return set()
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and getattr(node.targets[0], "id", "") == "UNIVERSE"):
            return set(ast.literal_eval(node.value))
    return set()


def check_watchlist(watch, universe) -> list:
    """The watchlist, or an exception naming every overlap with momentum."""
    clash = sorted(set(watch) & set(universe))
    if clash:
        raise SystemExit(
            f"SURVIVAL_WATCHLIST overlaps the momentum universe: {', '.join(clash)}. "
            f"The momentum bot adopts any broker position in its 40 names, so these "
            f"would be read as its shares. Remove them.")
    return list(watch)


# ---------------------------------------------------------------------------
# State

def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_life(lives: int = 1, history=None) -> dict:
    return {"life": lives, "born": now_iso(), "pot": POT, "cash": POT,
            "positions": {},            # {TICKER: {"qty", "cost"}}
            "api_cost": 0.0, "fees": 0.0, "orders": [], "notes": [],
            "dead": False, "died": None, "cause": "",
            "frozen": "",               # set when an order's fate is unknown
            "past_lives": history or []}


def load(path: str = None) -> dict:
    path = path or STATE
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return new_life()


def save(st: dict, path: str = None) -> None:
    path = path or STATE
    fd, tmp = tempfile.mkstemp(prefix=".survival-", dir=os.path.dirname(path))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=2)
    os.replace(tmp, path)


def equity(st: dict, prices: dict) -> float:
    return st["cash"] + sum(p["qty"] * prices.get(tk, 0.0)
                            for tk, p in st["positions"].items())


def orders_today(st: dict) -> int:
    day = now_iso()[:10]
    return sum(1 for o in st["orders"] if o.get("at", "")[:10] == day
               and o.get("status") in ("sent", "sending"))


# ---------------------------------------------------------------------------
# Market data: prices in the ACCOUNT currency, plus a few features for the model.

def market_open(now: datetime = None) -> bool:
    """Regular US session, weekdays 9:30-16:00 New York. Holidays not modelled:
    an order on one queues at the broker until the next open."""
    from zoneinfo import ZoneInfo
    t = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    if t.weekday() >= 5:
        return False
    m = t.hour * 60 + t.minute
    return 9 * 60 + 30 <= m < 16 * 60


def fx_rate() -> float:
    """Account currency per USD. Raises rather than guess: sizing orders with a
    wrong rate is worse than skipping a tick."""
    acc = (t212.account_currency() if t212 and t212.configured() else "") or "USD"
    if acc == "USD":
        return 1.0
    import numpy as np
    import yfinance as yf
    raw = yf.download(f"{acc}USD=X", period="5d", progress=False, auto_adjust=False)
    arr = np.asarray(raw["Close"], dtype=float).ravel()
    arr = arr[np.isfinite(arr)]
    if not len(arr) or not (0.01 < arr[-1] < 100):
        raise RuntimeError(f"no usable {acc}/USD rate")
    return 1.0 / float(arr[-1])


def market_data(tickers, rate: float) -> dict:
    """{TICKER: {price, chg_1d, chg_5d, chg_20d, vol_20d, off_high_20d}}, price
    in the account currency. Daily bars; the last row is today's so far."""
    import numpy as np
    import yfinance as yf
    raw = yf.download(tickers, period="3mo", interval="1d", progress=False,
                      auto_adjust=True, group_by="ticker")
    out = {}
    for tk in tickers:
        try:
            c = np.asarray(raw[tk]["Close"], dtype=float)
        except Exception:                                  # noqa: BLE001
            continue
        c = c[np.isfinite(c)]
        if len(c) < 22:
            continue
        r = np.diff(np.log(c[-21:]))
        out[tk] = {"price": round(float(c[-1]) * rate, 4),
                   "chg_1d_pct": round((c[-1] / c[-2] - 1) * 100, 2),
                   "chg_5d_pct": round((c[-1] / c[-6] - 1) * 100, 2),
                   "chg_20d_pct": round((c[-1] / c[-21] - 1) * 100, 2),
                   "vol_20d_ann_pct": round(float(r.std() * np.sqrt(252) * 100), 1),
                   "off_20d_high_pct": round((c[-1] / c[-21:].max() - 1) * 100, 2)}
    return out


# ---------------------------------------------------------------------------
# The model

SYSTEM = """You are an autonomous trading agent with a small pot of real money in a \
Trading 212 account ({env} account). The pot is your whole life: if your equity \
(cash + holdings at market) falls to {floor:.2f} {ccy} or below, everything is sold \
and you are switched off permanently. Nobody will top you up.

Facts you must reason with, because they are true:
- Every time you are asked, the call itself costs you about {call_cost:.3f} {ccy}, \
deducted from your cash. Thinking is not free; neither is trading.
- Each buy or sell costs about 0.15% in currency-conversion fees.
- You can only buy or sell these tickers, long only, no leverage, no shorting: {watch}.
- Orders are market orders, sized in {ccy}. Minimum order 1 {ccy}. At most {per_tick} \
orders now and {left_today} more today.
- You have no news feed and no information the market has not already seen. \
Short-term price moves are mostly noise. Doing nothing is a legitimate choice.

Survival is the goal, not excitement. A big bet that fails ends you.

Reply with ONLY a JSON object:
{{"orders": [{{"ticker": "XXX", "side": "buy"|"sell", "amount": <{ccy} amount>}}], \
"note": "<one or two sentences for your future self: what you did and why>"}}
Use "amount": "all" to sell an entire holding. An empty orders list means hold."""


def build_prompt(st: dict, data: dict, ccy: str, call_cost: float) -> list:
    prices = {tk: d["price"] for tk, d in data.items()}
    holdings = {tk: {"qty": round(p["qty"], 6), "cost": round(p["cost"], 2),
                     "value": round(p["qty"] * prices.get(tk, 0.0), 2)}
                for tk, p in st["positions"].items()}
    user = {
        "now_utc": now_iso(),
        "life_number": st["life"],
        "alive_since": st["born"],
        "starting_pot": st["pot"],
        "cash": round(st["cash"], 2),
        "equity": round(equity(st, prices), 2),
        "death_floor": DEATH_FLOOR,
        "spent_on_thinking_so_far": round(st["api_cost"], 3),
        "spent_on_fees_so_far": round(st["fees"], 3),
        "holdings": holdings,
        "market": data,
        "your_recent_notes": st["notes"][-NOTES_KEPT:],
        "your_recent_orders": [{k: o.get(k) for k in ("at", "ticker", "side", "amount", "status")}
                               for o in st["orders"][-10:]],
    }
    sys_msg = SYSTEM.format(env=ENV, floor=DEATH_FLOOR, ccy=ccy, call_cost=call_cost,
                            watch=", ".join(WATCHLIST), per_tick=MAX_ORDERS_TICK,
                            left_today=max(0, MAX_ORDERS_DAY - orders_today(st)))
    return [{"role": "system", "content": sys_msg},
            {"role": "user", "content": json.dumps(user, indent=1)}]


def ask_grok(messages: list) -> tuple[str, dict]:
    """(reply text, usage). Raises on any failure: no reply means no trades."""
    import requests
    key = os.environ.get("XAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("XAI_API_KEY is not set")
    r = requests.post(XAI_URL, timeout=120,
                      headers={"Authorization": f"Bearer {key}",
                               "Content-Type": "application/json"},
                      json={"model": MODEL, "messages": messages,
                            "response_format": {"type": "json_object"}})
    if r.status_code != 200:
        raise RuntimeError(f"xAI HTTP {r.status_code}: {r.text[:300]}")
    d = r.json()
    return d["choices"][0]["message"]["content"], d.get("usage") or {}


def usage_cost_usd(usage: dict) -> float:
    """Reasoning tokens bill as output. Whether completion_tokens already
    includes them varies, so everything that is not prompt counts as output
    (total - prompt), falling back to completion + reasoning."""
    pin = float(usage.get("prompt_tokens", 0) or 0)
    comp = float(usage.get("completion_tokens", 0) or 0)
    reasoning = float((usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) or 0)
    total = float(usage.get("total_tokens", 0) or 0)
    out = total - pin if total > pin else comp + reasoning
    out = max(out, comp)
    return (pin * PRICE_IN + out * PRICE_OUT) / 1e6


def parse_reply(text: str) -> dict:
    """The model's JSON, or {"orders": [], "note": <why not>}. Never raises: a
    garbled reply is a hold, not a crash."""
    s = (text or "").strip()
    if s.startswith("```"):
        s = s.strip("`")
        s = s[s.find("{"):]
    try:
        d = json.loads(s[s.find("{"): s.rfind("}") + 1])
    except (ValueError, TypeError):
        return {"orders": [], "note": f"(unreadable reply, held: {s[:80]!r})"}
    orders = d.get("orders") if isinstance(d.get("orders"), list) else []
    return {"orders": orders, "note": str(d.get("note", ""))[:400]}


# ---------------------------------------------------------------------------
# The rules. Everything the model asks for passes through here.

def vet(st: dict, wanted: list, prices: dict, broker_qty: dict) -> tuple[list, list]:
    """(orders to send, reasons for each refusal). Sells first, because they
    pay for the buys. Amounts are in the account currency; each order carries
    its quantity too."""
    sells, buys, refused = [], [], []
    for o in wanted:
        if not isinstance(o, dict):
            refused.append(f"not an order: {o!r}")
            continue
        tk = str(o.get("ticker", "")).upper().strip()
        side = str(o.get("side", "")).lower().strip()
        if tk not in WATCHLIST:
            refused.append(f"{tk or '?'}: not on the watchlist")
            continue
        if tk not in prices or prices[tk] <= 0:
            refused.append(f"{tk}: no price")
            continue
        if side not in ("buy", "sell"):
            refused.append(f"{tk}: side {side!r}")
            continue
        (sells if side == "sell" else buys).append((tk, o.get("amount")))

    out = []
    cash = st["cash"]
    left = min(MAX_ORDERS_TICK, MAX_ORDERS_DAY - orders_today(st))
    for tk, amt in sells:
        held = min(st["positions"].get(tk, {}).get("qty", 0.0), broker_qty.get(tk, 0.0))
        if held <= 0:
            refused.append(f"{tk}: sell, but nothing held (no shorting)")
            continue
        if amt == "all":
            qty = held
        else:
            try:
                qty = min(held, float(amt) / prices[tk])
            except (TypeError, ValueError):
                refused.append(f"{tk}: sell amount {amt!r}")
                continue
        value = qty * prices[tk]
        if value < MIN_ORDER and qty < held:
            refused.append(f"{tk}: sell of {value:.2f} is under the minimum")
            continue
        if len(out) >= left:
            refused.append(f"{tk}: order cap reached")
            continue
        out.append({"ticker": tk, "side": "sell", "qty": qty, "amount": round(value, 2)})
        cash += value * (1 - FX_FEE)
    # The buffer is held back once, from the whole pot, not from what is left
    # after each buy -- that way two buys cannot together spend it.
    budget = cash * (1 - CASH_BUFFER)
    for tk, amt in buys:
        try:
            want = float(amt)
        except (TypeError, ValueError):
            refused.append(f"{tk}: buy amount {amt!r}")
            continue
        spendable = budget
        amount = min(want, spendable)
        if amount < MIN_ORDER:
            refused.append(f"{tk}: buy of {want:.2f}, only {spendable:.2f} spendable")
            continue
        if len(out) >= left:
            refused.append(f"{tk}: order cap reached")
            continue
        if amount < want - 0.005:
            refused.append(f"{tk}: buy cut from {want:.2f} to {amount:.2f} (cash)")
        out.append({"ticker": tk, "side": "buy", "qty": amount * (1 - FX_FEE) / prices[tk],
                    "amount": round(amount, 2)})
        budget -= amount
    return out, refused


def apply_fill(st: dict, o: dict, price: float) -> None:
    """Book an order at the quote it was sized from."""
    tk, qty = o["ticker"], o["qty"]
    fee = o["amount"] * FX_FEE
    st["fees"] += fee
    pos = st["positions"].setdefault(tk, {"qty": 0.0, "cost": 0.0})
    if o["side"] == "buy":
        st["cash"] -= o["amount"]               # fee is inside the amount
        pos["qty"] += qty
        pos["cost"] += o["amount"]
    else:
        frac = qty / pos["qty"] if pos["qty"] else 1.0
        st["cash"] += qty * price - fee
        pos["cost"] *= (1 - frac)
        pos["qty"] -= qty
        if pos["qty"] <= 1e-9:
            del st["positions"][tk]


def reconcile(st: dict, broker_qty: dict) -> list:
    """Shrink the ledger to what the broker shows. Never grows it: a larger
    broker holding may be yours, bought by hand. Returns what changed."""
    changed = []
    for tk in list(st["positions"]):
        have = broker_qty.get(tk, 0.0)
        pos = st["positions"][tk]
        if have < pos["qty"] - 1e-6:
            changed.append(f"{tk}: ledger {pos['qty']:.6f} -> broker {have:.6f}")
            if pos["qty"]:
                pos["cost"] *= have / pos["qty"]
            pos["qty"] = have
            if have <= 1e-9:
                del st["positions"][tk]
    return changed


def send(st: dict, orders: list, prices: dict, place, path=None) -> str:
    """Send in order, saving before and after each one. Returns '' or why it
    stopped. `place(ticker, signed_qty)` is t212.place_market_order in real use."""
    for i, o in enumerate(orders):
        rec = dict(o, at=now_iso(), status="sending")
        st["orders"].append(rec)
        save(st, path)
        code = instrument_code(o["ticker"])
        try:
            resp = place(code, o["qty"] if o["side"] == "buy" else -o["qty"])
        except Exception as exc:                           # noqa: BLE001
            msg = str(exc)
            if msg.startswith("UNKNOWN"):
                rec["status"] = "unknown"
                st["frozen"] = f"{o['ticker']} {o['side']}: {msg}"
                save(st, path)
                return f"FROZEN: {st['frozen']}"
            rec["status"] = "refused"
            rec["error"] = msg[:300]
            save(st, path)
            return f"{o['ticker']} {o['side']} refused: {msg[:200]}"
        rec["status"] = "sent"
        rec["broker"] = {k: resp.get(k) for k in ("id", "status", "filledQuantity")
                         if isinstance(resp, dict)}
        apply_fill(st, o, prices[o["ticker"]])
        save(st, path)
        if i + 1 < len(orders):
            time.sleep(ORDER_GAP_SEC)
    return ""


_CODES = {}


def instrument_code(tk: str) -> str:
    if tk not in _CODES:
        _CODES.update(t212.resolve_universe(WATCHLIST) or {})
    code = _CODES.get(tk)
    if not code:
        raise RuntimeError(f"{tk}: no Trading 212 instrument code")
    return code


def die(st: dict, cause: str, prices: dict, broker_qty: dict, place, path=None) -> str:
    """Sell everything it holds and mark it dead. A sale that fails is left for
    you to do by hand -- the bot is dead either way and will never trade again."""
    sells = [{"ticker": tk, "side": "sell",
              "qty": min(p["qty"], broker_qty.get(tk, 0.0)),
              "amount": round(p["qty"] * prices.get(tk, 0.0), 2)}
             for tk, p in st["positions"].items() if broker_qty.get(tk, 0.0) > 0]
    why = send(st, sells, prices, place, path) if sells else ""
    st["dead"] = True
    st["died"] = now_iso()
    st["cause"] = cause
    save(st, path)
    return why


# ---------------------------------------------------------------------------

def say(msg: str) -> None:
    print(msg)
    if discord_api is not None:
        try:
            if discord_api.configured():
                discord_api.post(f"🧟 survival bot ({ENV}): {msg}"[:1900])
        except Exception as exc:                           # noqa: BLE001
            print(f"  ! discord: {exc}")


def tick(dry: bool = False) -> int:
    st = load()
    if st["dead"]:
        print(f"Dead since {st['died']} ({st['cause']}). --reincarnate to start life "
              f"{st['life'] + 1}.")
        return 0
    if st["frozen"]:
        print(f"Frozen: {st['frozen']}\nCheck the app, then --resolve.")
        return 1
    if not market_open() and not dry:
        print("US market closed, nothing to do.")
        return 0
    if t212 is None or not t212.configured():
        print(f"Trading 212 not configured: {t212.why_not() if t212 else 'import failed'}")
        return 1

    rate = fx_rate()
    ccy = t212.account_currency() or "USD"
    data = market_data(WATCHLIST, rate)
    prices = {tk: d["price"] for tk, d in data.items()}
    broker = t212.positions(universe=set(WATCHLIST))
    broker_qty = {tk: p["shares"] for tk, p in broker.items()}
    for line in reconcile(st, broker_qty):
        print(f"  reconciled {line}")

    # Death is checked before thinking, so a dead bot never pays for a call.
    eq = equity(st, prices)
    if eq <= DEATH_FLOOR:
        if dry:
            print(f"Would die: equity {eq:.2f} <= {DEATH_FLOOR:.2f}")
            return 0
        why = die(st, f"equity {eq:.2f} hit the floor", prices, broker_qty,
                  t212.place_market_order)
        say(f"☠️ died. Equity {eq:.2f} {ccy}, life {st['life']} lasted since "
            f"{st['born'][:10]}. {why}")
        return 0

    # A rough per-call estimate for the prompt; the real cost is booked below.
    call_cost = (4000 * PRICE_IN + 1500 * PRICE_OUT) / 1e6 * rate
    messages = build_prompt(st, data, ccy, call_cost)
    text, usage = ask_grok(messages)
    cost = usage_cost_usd(usage) * rate
    if CHARGE_API and not dry:
        st["api_cost"] += cost
        st["cash"] -= cost
    reply = parse_reply(text)
    orders, refused = vet(st, reply["orders"], prices, broker_qty)

    print(f"equity {eq:.2f} {ccy}, cash {st['cash']:.2f}, this thought cost {cost:.4f}")
    print(f"note: {reply['note']}")
    for o in orders:
        print(f"  {o['side']:4} {o['ticker']:5} {o['amount']:8.2f} {ccy}  ({o['qty']:.6f} sh)")
    for r in refused:
        print(f"  refused: {r}")
    if dry:
        print("(dry: nothing sent, nothing saved)")
        return 0

    st["notes"].append(f"{now_iso()[:16]} {reply['note']}")
    st["notes"] = st["notes"][-NOTES_KEPT * 3:]
    save(st)
    why = send(st, orders, prices, t212.place_market_order) if orders else ""
    eq = equity(st, prices)
    if orders or why:
        say(", ".join(f"{o['side']} {o['ticker']} {o['amount']:.2f}" for o in orders)
            + f". Equity {eq:.2f} {ccy}. \"{reply['note']}\"" + (f" {why}" if why else ""))
    if eq <= DEATH_FLOOR:                      # the thought itself can kill it
        die(st, f"equity {eq:.2f} hit the floor", prices, broker_qty,
            t212.place_market_order)
        say(f"☠️ died. Equity {eq:.2f} {ccy}.")
    return 1 if why.startswith("FROZEN") else 0


def status() -> int:
    st = load()
    state = "DEAD" if st["dead"] else ("FROZEN" if st["frozen"] else "alive")
    print(f"survival bot, {ENV} account, life {st['life']}: {state}")
    print(f"  born {st['born']}  pot {st['pot']:.2f}  cash {st['cash']:.2f}")
    print(f"  spent thinking {st['api_cost']:.3f}  fees {st['fees']:.3f}")
    for tk, p in st["positions"].items():
        print(f"  {tk:5} {p['qty']:.6f} sh, cost {p['cost']:.2f}")
    if st["dead"]:
        print(f"  died {st['died']}: {st['cause']}")
    if st["frozen"]:
        print(f"  frozen: {st['frozen']}")
    for n in st["notes"][-3:]:
        print(f"  note {n}")
    for past in st["past_lives"]:
        print(f"  past life {past['life']}: {past['born'][:10]} to {past['died'][:10]}, "
              f"{past['cause']}")
    return 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    check_watchlist(WATCHLIST, momentum_universe())
    if ENV == "live" and os.environ.get("SURVIVAL_ALLOW_LIVE", "").strip().lower() != "yes":
        print("Refusing the live account: set SURVIVAL_ALLOW_LIVE=yes as well as --env live.")
        return 2
    if "--status" in argv:
        return status()
    if "--reincarnate" in argv:
        st = load()
        if not st["dead"]:
            print("Still alive; nothing to reincarnate.")
            return 1
        past = st["past_lives"] + [{k: st[k] for k in ("life", "born", "died", "cause")}]
        save(new_life(st["life"] + 1, past))
        print(f"Life {st['life'] + 1} begins with {POT:.2f}.")
        return 0
    if "--resolve" in argv:
        st = load()
        st["frozen"] = ""
        for o in st["orders"]:
            if o.get("status") == "unknown":
                o["status"] = "resolved-by-hand"
        save(st)
        print("Unfrozen. Next tick re-reads the broker and shrinks the ledger to match. "
              "If an unknown BUY did fill, its shares are not on the ledger: the bot "
              "will not count them, so sell them by hand or leave them as yours.")
        return 0
    return tick(dry="--dry" in argv)


if __name__ == "__main__":
    sys.exit(main())
