# VWAP bots

Three QQQ options bots modelled on the rules in a reel Sven sent: EMA 9/21/50, VWAP and
RSI on 1-minute bars. They buy next-day calls and puts on VWAP crosses, EMA50 crosses,
opening-range breaks and trend continuation, and exit on a stop, trailing stop, profit
lock or quick target. Daily brakes stop each bot for the day. A dashboard shows the bots,
their switches, the day's chart with every trade marked, a P&L calendar and a trade log
where you can click any trade to see why it was taken.

It has also grown a **search** that tries thousands of combinations of those rules plus
MACD, Bollinger, RSI reversion, Supertrend, prior-day levels, volume and ATR filters. It
ranks them on past data and then shows, for each one, what happened on data it never saw.

**Paper only.** `vwapbot/paper.py` talks to Alpaca's paper endpoint and has no setting
for a live account. That's on purpose. Nothing here has shown an edge yet.

## What's copied from the reel, and what isn't

The reel shows the indicators, the three bots, the names of the entries, filters and
exits, and next-day QQQ options at 11â€“23 contracts. It **doesn't** show the numbers that
decide whether any of it makes money: stop and target sizes, how "chop" is measured, how
deep a pullback has to be, which strike, or how much each risk level buys. Every number
in `vwapbot/rules.py` is our own default. You can change them all from the dashboard.

## Setup on the mini PC

```bash
cd ~/tv-indicators/vwap-bot
mkdir -p ~/.config/vwap-bot
cat > ~/.config/vwap-bot/vwap-bot.env <<'EOF'
ALPACA_KEY_ID=your-PAPER-key
ALPACA_SECRET_KEY=your-PAPER-secret
VWAPBOT_DISCORD_WEBHOOK=https://discord.com/api/webhooks/...   # optional
EOF
chmod 600 ~/.config/vwap-bot/vwap-bot.env
python3 run.py download --start 2021-01-01     # ~5 years of 1-minute QQQ, ~15 min, resumable
python3 run.py backtest                        # the 3 bots -> state/backtest.db
python3 run.py search --n 5000                 # the honest search, report in state/search-report.md
python3 run.py web --host 0.0.0.0              # http://<mini-pc>:6770, choose "Backtest"
```

The only requirements are Python 3.10+ with pandas and numpy. Everything else is the
standard library.

A second, separate bot trades the IBS rule on SPY, QQQ, IWM, DIA and MDY shares (hold an
ETF when it sits in the bottom 10% of its day range 10 minutes before the close, drop it
in the top 20%; each held ETF gets 1/max(held, 3) of the account, the rest sits in SGOV
T-bills, no leverage). It uses
its own paper account: add `IBS_ALPACA_KEY_ID` / `IBS_ALPACA_SECRET_KEY` to the env file
and run `python3 run.py ibs`. The dashboard shows its card next to the others, with what
just holding SPY would have made over the same days.

To paper trade, run `python3 run.py paper` or install `systemd/vwap-paper.service` and
`systemd/vwap-web.service` (replace `CHANGEME` with your username).

With `VWAPBOT_DISCORD_WEBHOOK` set, every closed paper trade is posted to Discord. The
post includes the bot, the side, the P&L in $ and %, the signal, the contract, buy and
sell times and prices, how long it was held, the exit reason, how QQQ moved, and the bot's
P&L for the day. It also shows EMA 9/21/50, the EMA stack, VWAP (with QQQ above or below
it, and by how much) and RSI at the moment of entry. If Discord is down, the bot logs it
and keeps trading. The dashboard is
plain HTTP with no login, so keep it on your LAN.

## How the backtest keeps itself honest

- **Fills.** Entries happen at the *next* bar's open, because a signal only exists once
  a bar has closed. If a bar hits both the stop and the target, the stop counts as first.
  If price gaps through a stop, the fill is at the gap.
- **Costs.** Half the bid/ask spread is paid on every fill ($0.02/share by default), plus
  $0.03 per contract each way. The search re-checks every finalist with the spread doubled.
- **Option prices are modelled.** There's no free history of option quotes, so the
  contract is priced from QQQ with Black-Scholes at a flat 20% volatility. Leverage and
  time decay come out right. Real intraday volatility swings don't. Each trade also
  records how far QQQ itself moved in the trade's favour (`und_move_bps`). That number
  doesn't depend on the model, and it's the one to trust.
- **Random entries.** Each result is compared against the same exits and costs with
  entries at random times and in random directions. If the rules can't beat that, the
  entries aren't contributing anything.
- **Search discipline.** The last 30% of the history is a holdout that is never used for
  ranking. Every combination tried is counted and goes into a deflated Sharpe ratio, so
  the more you try, the higher the bar. To pass, a combination needs a deflated Sharpe
  â‰¥ 0.95 in-sample, a profit on the holdout (and with double spread), a win over 95% of
  random-entry runs, and QQQ moving its way on average. The report also shows how well
  the in-sample ranking agreed with the holdout ranking across *all* trials. It also shows
  each switch (indicator, filter, exit) as median $/trade with it vs without it, on both
  periods.

## First read (from this cloud session, which can't reach market data)

The only intraday data available here was 60 days of **15-minute** QQQ bars
(Junâ€“Aug 2026). That isn't enough to prove anything, but it's enough to show the shape:

| bot | trades | net | win rate | avg win / loss | beats random entries |
|---|---:|---:|---:|---|---:|
| QQQ | 100 | +$998 | 52% | $431 / âˆ’$446 | 78% |
| QQQ OG | 192 | +$4,096 | 53% | $459 / âˆ’$464 | 95% |
| QQQ TREND | 32 | âˆ’$4,049 | 38% | $418 / âˆ’$453 | 10% |

Search of 3,000 combinations: **0 passed**. The best in-sample results ($40â€“70k over 6
weeks) mostly lost on the holdout. For every switch, the median trial lost money per trade
in both periods. Same-day expiry was the most expensive choice, which is time decay doing
its job. The real verdict needs the 1-minute history and the full search on the mini PC.

## Files

| file | what |
|---|---|
| `vwapbot/rules.py` | the settings (`Config`), the entry engine, the exit manager |
| `vwapbot/indicators.py` | EMA, VWAP, RSI, opening range, MACD, Bollinger, ATR, Supertrend, prior-day levels |
| `vwapbot/optionmodel.py` | Black-Scholes pricing for the backtest |
| `vwapbot/backtest.py` | bar-by-bar simulation, stats, random baseline, deflated Sharpe |
| `vwapbot/search.py` | the combination search and its checks |
| `vwapbot/paper.py` | Alpaca paper loop |
| `vwapbot/store.py` / `web.py` / `web/index.html` | SQLite store, API, dashboard |
| `test_vwapbot.py` | offline tests on synthetic bars: `python3 test_vwapbot.py` |
