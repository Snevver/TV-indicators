# Strategy lab

A research desk that runs itself: it hunts for trading ideas, backtests them,
tries hard to kill them, writes down why each one died, forward-tests the few
that survive on paper, checks the macro backdrop every morning, and keeps all of
it in one place you can read. Built after a reel of a "trading desk run by eight
AI agents"; this is the honest version of that idea.

**It never places an order.** There is no broker code in this folder. It cannot
touch the momentum bot's book, the survival bot's pot, or anything else in the
Trading 212 accounts. A strategy that survives here is a candidate for a human
to think about, not something that trades.

## The desk

| role | what it does | where |
|---|---|---|
| Scout | proposes ideas in a small JSON strategy language: 16 families (trend, crossovers, MACD, time-series / cross-sectional / dual momentum, 52-week highs, vol-targeted trend, RSI and Bollinger reversion, short-term reversal, Donchian, low-vol, dip-in-trend, turn-of-month, pair ratio switch) on single ETFs, small baskets or named groups. `random` (free) or `grok` (an LLM, costs API money) | `lab/scout.py` |
| Backtester | daily, total-return ETF closes; a signal at close *t* trades at *t+1*; costs on every change | `lab/backtest.py` |
| Critic | tries to kill it: too few trades, worst fall, must beat just holding the same ETFs, **deflated Sharpe** (the bar rises with every trial ever run), 3x costs, neighbouring parameters, consistency across 3-year blocks, one look at a holdout (2019 on) | `lab/critic.py` |
| Librarian | logs every death by family, universe and cause; a family/universe pair that dies 6 times with no survivor is banned from the scout | `lab/research.py`, `lab/brain.py` |
| Forward tester | freezes each survivor the day it passes and paper-trades it on prices that did not exist then; retires it if its paper drawdown runs past 1.5x its backtest's | `lab/forward.py` |
| Regime analyst | each morning: SPY vs 200-day, VIX level and term structure, 10y-3m curve, HYG/IEF credit → risk-on / neutral / thin ice / risk-off. Informational only | `lab/regime.py` |
| Board | one static HTML page: agents, funnel, forward tests, paper trades, verdicts, lessons, regime | `lab/board.py` |
| Brain | an Obsidian-style Markdown vault with `[[links]]`, rebuilt from the database; open `state/brain/` in Obsidian for the graph view | `lab/brain.py` |

Everything is in one SQLite file, `state/lab.sqlite` (gitignored).

## Commands

```
python3 run_lab.py research                    # 1,000 ideas, judged on all cores but one
python3 run_lab.py research --minutes 60       # rounds of 1,000 until the hour is up
python3 run_lab.py research --n 10 --scout grok
python3 run_lab.py morning                     # regime + forward tests + brain + board
python3 run_lab.py status
python3 run_lab.py show HASH                   # every critic line for one strategy
python3 run_lab.py promote HASH                # forward-test a *flagged* one by hand
python3 run_lab.py serve --bind 192.168.2.37   # board at :6768, LAN only
python3 test_lab.py                            # offline, synthetic prices
```

Settings are environment variables listed in `lab/config.py`; the CLI and the
units read the same env files as the momentum bot. `--scout grok` needs
`XAI_API_KEY` (the survival bot's). `LAB_DISCORD_WEBHOOK` is optional and
posts new survivors and retirements.

Install `systemd/strategy-lab-*` like the momentum units (edit the CHANGEMEs):
research nightly at 03:15 for 20 minutes, the morning run weekdays at 08:00, the board as a
service. All run at `Nice=10` so they never slow the rebalance.

## What to expect, honestly

Speed: about 200 ideas a second on 4 cores, so the nightly 20 minutes is roughly
200,000 ideas and ~120MB of database. Longer is one flag away (`--minutes`), but
past a few hundred thousand the random scout is mostly retesting near-copies of
ideas it has already killed, and each one raises the bar for the rest. Ideas that barely trade are screened out and do not count as
trials, since nothing about their returns was used.

Runs on the repo's exported ETF data (2005 to Sep 2026), random scout: **2,000
ideas: 0 passed, 8 flagged. 39,000 ideas (four minutes): 0 passed, 2 flagged.**
More ideas did not find more winners; the bar rose with them, as it should. The flagged ones are mostly
"hold the least volatile ETFs", which looked great from 2007 to 2018 because it
meant holding bonds through 2008, and then lost to plain holding from 2019 on.
The critic caught exactly that.

That is the point. Test a couple of thousand rules on the same twenty years and
some will look brilliant by luck alone; "1,989 tested, 10 passed" is roughly
what noise produces if the bar is an ordinary backtest. So:

- The critic's main bar is the deflated Sharpe ratio, which raises the hurdle
  with every trial the lab has ever run. Running more trials makes passing
  harder, on purpose.
- The holdout leaks: each new trial has, in effect, looked at it. Only the
  forward test, on prices that came after a strategy was frozen, is clean
  evidence, and it needs months.
- The tests prove the machinery, not an edge: on pure noise the critic passes
  nothing, on a planted trend it finds it, and no family can see tomorrow.
- An LLM scout proposes textbook ideas. Useful as hypotheses, not evidence;
  the critic treats them exactly like random ones.
- Cash earns nothing in the backtest and costs are 10 bps a side, so results
  are a little pessimistic for mostly-flat strategies and fair for the rest.
