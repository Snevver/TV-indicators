# The momentum bot — everything you need to know

Written for someone picking this up cold. It describes the system **as the code
is today**, not as it was designed. Where a comment in the source is stale, that
is called out.

---

## 1. What the strategy is

Rank 40 large US stocks by their return over the last 6 months **skipping the
most recent month**, hold the top 8 in equal size, rebalance on the **first
trading day of each month**.

```python
UNIVERSE = 40 fixed tickers        # momentum_bot.py:173 — frozen, see below
LOOKBACK = 126   # trading days of momentum
SKIP     = 21    # skip the most recent month (short-term reversal)
HOLD     = 8     # positions
```

**The universe is frozen.** Changing it changes the strategy, and the measured
results stop describing what is running.

**Drift, not re-equalising.** Only the names that change are traded; survivors
run on untrimmed. This won 7 of 8 test windows and the full 2005–2026 history
with a *smaller* worst fall (55.1% vs 59.7%) and far fewer orders. Its cost is
concentration: the biggest position runs at a median 17.6% against a fixed
12.5%, peaking at 37.8%.

**New money is spread over all eight**, not poured into the arriving names.
Sell proceeds fund the arrivals; the monthly contribution is spread. Won 7 of 8
windows by ~1.3% — a preference, not a discovery. `plan()` implements this as
`pot = cash + sell proceeds − contribution`.

### What the backtest is worth

Be honest about this with the user; they already know and will notice if you
aren't.

- The 40 names are **survivors**. 974 companies were in the S&P 500 at some
  point; this list is 40 that made it. The chosen 40 sit at the 88th percentile
  of randomly drawn 40s.
- Honest reproductions: the 40 = **22.3%/yr, −55.2% drawdown**. A point-in-time
  index-membership version = **20.1%/yr, −72.6%**.
- Both are **floors**: the 2008 bankruptcies (Lehman, WaMu, Bear Stearns,
  Merrill, Countrywide, old GM, Kodak) are unavailable from Yahoo, Stooq, the
  EODHD free tier and Kaggle, so even the point-in-time run never has to hold
  anything that went to zero.
- Any backtested difference under about **5%/year is noise**. Measured
  directly: rebalancing on the last trading day of the month instead of the
  first is a coin flip — 11 years to 10, mean −0.98%, sd 5.55%, range −13.6% to
  +11.0%.

---

## 2. How it runs

A Vue dashboard plus a Python bot on the user's Ubuntu mini PC at
`192.168.2.37`, dashboard at `http://192.168.2.37:6767`.

**The dashboard is plain HTTP on a LAN and must never be exposed to the
internet.** The ufw rule is deliberately scoped to `192.168.2.0/24`.

### Two books, two real Trading 212 accounts

`demo` and `live` are **both real Trading 212 accounts** (their practice account
and their funded one), each with its own API key pair. This is not a
paper-vs-real simulation; an older design had `MOMENTUM_TRACK=paper|live` and
`MOMENTUM_AUTOTRADE`, and **both are gone**. The strategy now runs on both
accounts every month:

- **demo** — placed automatically, no approval.
- **live** — placed only after the owner reacts ✅ in Discord.

Selected per run with `--env demo|live`; defaults to `live`.

### systemd units (`bot/systemd/`, `web/systemd/`)

| unit | schedule | what it does |
|---|---|---|
| `momentum-bot` | Mon–Fri 21:00 and 22:30 | the rebalance run, once per account |
| `momentum-smoke` | every minute | `--poll` — reads Discord reactions, places approved orders |
| `momentum-live` | — | `--refresh-live`, ~90s dashboard refresh |
| `momentum-pulse` | every minute | 10-second sampler for the live header and the 1-minute candles |
| `momentum-tracker` | hourly | writes `hourly.csv`, the money-over-time chart |
| `momentum-simdata` | Mon–Fri 23:00 | refreshes the Simulate page's price data |
| `momentum-web` | — | the Flask dashboard |
| `momentum-embed` | — | Discord embed service |

All units carry a `CHANGEME` for the username and read **both**
`/etc/momentum-bot.env` and `~/.config/momentum/momentum.env`, later wins. The
bot loads the same two files itself before `import t212`, so the CLI and the
service always agree. Getting this wrong once meant the dashboard's settings
never reached the bot.

---

## 3. The accounting model — read this before touching money code

This is the subtle part and the source of every serious bug so far.

### THE BROKER OWNS THE POSITIONS. THE BOT OWNS THE CASH.

Share counts are read back from Trading 212 and adopted — the broker holds them,
so it is right. **Cash is never adopted.** `/equity/account/cash` reports free
funds for the *whole account*, and the strategy is only a part of it. Adopting
it once told the strategy it had €21,310 when €1,000 had been declared, and the
next rebalance would have deployed the lot.

Cash is a **ledger**: `deposited + realised − cost basis − fees`.

**There is no broker-side fence.** Trading 212 enforces nothing. The ledger's
arithmetic is the only thing keeping the bot off the rest of the account. Treat
any change to it as a change to a safety boundary.

### Known defect: the ledger drifts upward

`reconcile()` re-squares cash nightly against a cost basis converted through
*our* cached yfinance FX rate, not the broker's. Observed on 2026-12-01: two
`--status` runs an hour apart, market closed, nothing traded, and cash moved
**€3.31 → €6.75**. At ~€3.44 per daily run that is ~€70/month; it builds up and
is flushed at each rebalance.

Three aggravating details:

1. The re-square **runs even when the broker's cash read failed** (a 429 was
   observed). `snapshot()` sets `account_cash` to `None` on failure while
   `cash` falls back to `0.0` — so `account_cash is None` is the correct
   discriminator, not a zero check.
2. The guard is `-1.0 <= raw <= deposited * 1.25` — on a €2,300 book that
   accepts anything up to **€2,875**.
3. `refresh_live()` already passes `resquare_cash=False` to avoid this noise, so
   only the daily full run is affected.

**Unfixed.** A plan exists (clamp to real free funds, skip when the cash read
failed, narrow the guard); the user declined it for now. The practical effect
today is small — the rebalance may try to spend slightly more than is there, and
the insufficient-funds retry handles it.

### Costs that are real and not in the backtest

- **FX fee**: Trading 212 charges ~0.15% per EUR→USD conversion. €3.39 on a
  single rebalance of a €2,270 book — roughly €40/year, about 1.8% of the
  account. `FX_FEE_BPS` (default 15) estimates it in the re-square.
- **`CASH_BUFFER`** (0.5%): held back so the last buy of a batch is not rejected.
  A batch sized to the last cent fails on the FX fee, share rounding, and
  Trading 212's per-order reservation cushion. **This cannot be zero.**
- **`ORDER_GAP_SEC`** (2): Trading 212 reserves a market buy's cash plus a
  slippage cushion until it fills. Eight back-to-back orders stack reservations
  and the last is refused, so orders are spaced.

---

## 4. Placing orders

### The flow

1. **21:00** — the rebalance run ranks the 40, works out orders, posts them to
   Discord with ✅ and ❌. **Nothing is sent.** The month is not marked done and
   the book has not moved, because none of it is true yet.
2. **The owner reacts.** Only `DISCORD_OWNER_ID` counts; anyone else's
   checkmark is ignored and said so out loud.
3. **Within ~a minute** the poller sends the orders: **every sell first**, then
   every buy, because the sells pay for the buys.
4. **Only then** does the book move and the month count as rebalanced.

Expiry is **6 hours** (`PENDING_EXPIRY_H`). The US market closes at 22:00
Amsterdam, so approving after that sends orders that sit until the next open.

### Discord approval needs no gateway

`GET /channels/{id}/messages/{id}/reactions/{emoji}` returns who reacted, on
demand, with just a bot token. No websocket, no privileged intents, no public
endpoint — which matters because the box is deliberately not internet-facing.
Permissions needed: View Channels, Send Messages, Read Message History, Add
Reactions.

### The rules the order code is built around

**A request that might have placed an order is never sent twice.** Each order is
written to `pending.json` as `sending` *before* the request and `sent` after. A
crash after three of eight resumes at four. A crash *during* an order — or a
network failure, which looks identical — leaves its fate unknown and the batch
stops dead. `t212._post()` never retries a network failure; it retries a 429
once, because that is definitively *not* accepted.

**Never sell what you do not hold.** Positions are read back from the broker
before every sell and the order is sized from that. Nothing held → skipped, not
shorted.

**Never overspend when a sell falls short.** If a sell is skipped or smaller
than planned, the shortfall is carried and the remaining buys scale by
`(B − short) / B`.

**Any surprise halts the whole batch**, because the cash paying for the buys
depends on the sells ahead of it. `--pending-resume` carries on,
`--pending-abandon` records what went out and closes the month there.

### No pie

Trading 212's pies API is **deprecated and has no funding endpoint** — a pie
cannot be funded programmatically. The strategy therefore holds positions
directly, and scoping is done with `quantity − pieQuantity` intersected with the
universe. This matters: the user's pie holds NVDA, which is in the universe.

### Kill switch

`MOMENTUM_KILL=on` sells every strategy position at market immediately and
freezes all trading. Pies and anything outside the 40 names are untouched. A
`kill_done` marker stops it repeating; clearing the setting clears the marker.

---

## 5. Files

### `bot/`

| file | what it is |
|---|---|
| `momentum_bot.py` | ~2,900 lines. Strategy, book, orders, Discord, CLI. The module docstring is **stale** — it says "It has no connection to your broker", which stopped being true in August 2026. |
| `t212.py` | Broker client. HTTP Basic auth with `(API_KEY, API_SECRET)`. `place_market_order()` is the only function that spends money; negative quantity sells. |
| `discord_api.py` | REST-only Discord client. |
| `tracker.py` | Hourly `hourly.csv` for the money chart. Must not import `momentum_bot`. |
| `pulse.py` | 10-second live sampler; writes the header figure and 1-minute OHLC. |
| `test_*.py` | 8 files. Run with `python3 run_tests.py` from `stock-momentum/`. All green. |

### `web/`

`app.py` (Flask + SPA host), `config.py` (settings), `data.py` (dashboard data
and the bot-command whitelist), `simulate.py` (the Simulate page's backtest),
`embed.py`, and `ui/` (Vue 3 + Vite; `npm run build` writes `static/dist`,
which is committed).

### State files (all gitignored, all live only on the mini PC)

`state.json` (the books), `pending.json` (this month's batch), `smoke.json`,
`rebalances.csv`, `hourly.csv`, `samples_1m.csv`, `deposits.csv`,
`history.csv`, `latest.json`, `instruments.json`.

---

## 6. Settings

Only three are editable in the dashboard (`web/config.py`):

- **`MOMENTUM_START_BUDGET`** — what the strategy opens with, drawn from free
  funds on the first rebalance. Applied once.
- **`MOMENTUM_MONTHLY`** — added on every rebalance after the first, drawn from
  free funds, spread over the new basket. **Do not also run a bank standing
  order on top**: the bot deploys only this amount and anything extra piles up
  untouched.
- **`MOMENTUM_KILL`** — the kill switch, rendered as a red button.

Everything else is set once over SSH in `/etc/momentum-bot.env`.

### Secrets

`T212_API_KEY`, `T212_API_SECRET`, `DISCORD_BOT_TOKEN`, `DISCORD_WEBHOOK` and
the EODHD key are **passwords**. They live in mode-600 env files, never in the
repo, never in a crontab, never in a systemd unit (both world-readable), never
pasted into chat. Secrets are **write-only** in the dashboard — a stored key
renders as `stored · ···4f2a` and is never sent back to the browser.

**Run a grep secret-scan before every push.** This has been the standing rule
for the whole project.

---

## 7. Commands

```
--status            holdings, cash, open vs banked P&L
--dry               decide and print, post nothing
--force             rebalance regardless of the date
--env demo|live     which account (default live)
--deposit / --withdraw AMOUNT
--fill TICKER=SHARES@PRICE       correct an assumed fill
--t212-check        the bot's book against the broker, changes nothing
--t212-sync         adopt the broker's positions
--t212-probe        print what Trading 212 returns
--t212-instruments  resolve the universe to instrument codes
--pending-status    this month's orders and what happened to each
--pending-cancel / --pending-resume / --pending-abandon
--poll              what the timer runs; acts on any Discord reaction
--smoke-offer       a real ~€2 AAPL round trip, to prove the chain end to end
--kill              the kill switch
```

---

## 8. Where things stand (2026-12-02)

Live account: **€2,274.67 on €2,300 paid in, −1.1%.** 8 positions, book matches
the broker. Realised to date −€30.90.

**Just fixed** (`2824e9c`): the money chart counted only stocks, not uninvested
cash, so a recorded contribution read as a €100 loss until the next rebalance
spent it — then snapped back. On 1 December that produced a €162 one-hour jump
that looked like a sudden gain and was neither a gain nor a banked loss.
`fresh_latest_totals()` now returns `(total, cash)` and `main()` adds back the
book's cash, clamped at zero so it cannot double-count. Verified on the box:
tracker 2,274.57 vs `--status` 2,274.67.

**Open, not acted on:**

1. The cash re-square drift (§3). A plan exists; the user declined it.
2. `tracker.broker_holdings()` reads the **whole account's** `invested + ppl`,
   so a pie leaks in. Documented, not fixed. It is only the fallback for when
   `latest.json` goes stale. Fixing it properly means moving
   `t212_strategy_value()` into `t212.py` so both modules can scope by universe.
3. Rows in `hourly.csv` before the fix keep their old wrong values, so the chart
   has a visible seam. A one-off recompute is possible from `rebalances.csv` and
   `deposits.csv`.
4. `momentum_bot.py` is ~2,900 lines and was slated to be split into modules.
   Not done.

**Measured and settled — do not redo:**

- First vs last trading day of the month: coin flip, keep the first.
- Deploying contributions on arrival instead of at the rebalance: ~0.05%/year,
  and **beaten outright** by simply having the standing order land on the last
  business day of the month (no code at all).

---

## 9. How to work on this well

- **The user runs every command.** There is no access to their machine from a
  session; ask for output rather than assuming.
- **Verify before explaining.** The 1 December spike got three wrong
  explanations in a row from theorising ahead of the data. The giveaway that
  killed the first one was `banked −30.90` in `--status` — the number was
  already on screen.
- **Every backtest needs a control.** The contribution-timing study was wrong
  twice and both times a deliberate control row (a case where two variants must
  agree to the cent) caught it. Without it the first set of numbers looked
  entirely plausible.
- **Never ship money code unrun.** A systemd unit shipped unchecked once;
  `OnCalendar=*:*:0/60` is invalid because the seconds field is 0–59, and it
  silently rejected the whole unit. `systemd-analyze verify` exists.
- **Isolate test state.** A test once wrote a real cache into the repo, so a
  later stub was never consulted. Point `STATE`, `PENDING` etc. at a temp dir.
- **The comments carry the reasoning.** Much of the "why" in this file is also
  in the source, at the decision it explains. Keep that up — a bare diff here
  loses most of its value.
