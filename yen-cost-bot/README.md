# Yen cost bot

Places Funded Frank's yen trade on a **free FTMO trial** (cTrader) and logs what each fill costs. It measures costs; its profit
says nothing about Frank. Frank's own paper accounts on trade.snev.dev are not touched.

**Not yet run against the real cTrader.** The tests use a fake server, because there is no approved app or trial account yet.

## What it does

* 06:00 on the New York + 7 hours clock (05:00 in the Netherlands, in winter): a buy stop at the night's high and a sell stop at its
  low, stop loss on the other side, $150 at risk. The first fill cancels the other order. Out at 18:00 (17:00 NL).
* Same rule as `decideYen` in `trade.snev.dev/quant/lib/funded.js`. The range comes from FTMO's own prices, so levels can differ a little.
* `data/trades.csv`: per trade the wanted price, the real price, the spread at that moment, and the commission.
  `data/spreads.csv`: the USDJPY spread for every minute from 05:59 to 18:00.
* `python run.py report`: cost per trade against the 0.80 pip (0.25 spread + 0.55 slippage) and $5 per lot of the backtest.
* cTrader's fill list is the source for the log, so a restart loses no trades. Only a spread can be missing then.

A cost is the fill against the breakout price or the stop price, as in the backtest. The exit at 18:00 is measured against the bid.

## Safety

* It only knows cTrader's demo address and refuses an account marked as live.
* A **paid** FTMO account is a demo account too, and the bot can't tell the difference. Allow and type only the free trial's number.
* No password is used. The app's secret and the access keys are in `~/.config/yen-cost-bot/secrets.json`, readable by you alone.

## Install on the mini PC

First: the app at openapi.ctrader.com is approved and has `http://localhost:8765/callback` as a redirect address.
Then start the free trial (2-Step, Swing, $50,000, USD, cTrader) and right after that:

```
cd ~/tv-indicators/yen-cost-bot
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python run.py setup
mkdir -p ~/.config/systemd/user && cp systemd/yen-cost-bot.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now yen-cost-bot
journalctl --user -u yen-cost-bot -n 20     # "Connected to demo account ..."
```

**Every 14 days**, when a trial ends: start a new one, run `setup` again (Enter keeps the app's keys) and
`systemctl --user restart yen-cost-bot`. The log continues. About 6 trials give 60 trades.

Tests: `python -m unittest` in this folder.
