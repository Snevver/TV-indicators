# Mr Gold: gold Fib pullback paper bot

One rule on 1-hour spot gold (XAUUSD), from the research in `research-lab/` (gold round 3):

- **Trend:** price above the 200-hour EMA means only longs, below means only shorts.
- **Swing:** a confirmed swing (pivot, 5 bars each side) of at least 3 × ATR(14) in the trend's direction.
- **Entry:** a limit order at the 61.8% pullback of that swing, valid for 48 hours.
- **Stop:** beyond the start of the swing. **Target:** the 161.8% extension. **Time exit:** 48 hours.
- **Daily stop:** no new trades after 2 losses or −2R on the day (UTC).
- **Risk:** 0.5% of the account per trade.

`goldbot/fib.py` is the research code, copied with the maths unchanged. `python test_goldbot.py`
checks it against the research module and checks that running it live, hour by hour, gives the
same trades as running it over the whole history.

## Honest note: the backtest number was too high

Building the live bot showed a flaw in the research simulator. When two limit orders overlapped,
it took the older one whenever that one *would later fill*, even if the newer one filled first.
Live you can't know that, so the bot takes whichever order fills first. On 2021–Nov 2026:

| | trades | per trade | t-stat |
|---|---|---|---|
| research order (look-ahead) | 572 | +0.27R | 3.2 |
| live order: first fill wins (what Mr Gold does) | 606 | +0.11R | 1.3 |
| live, only the oldest order | 448 | +0.08R | 0.8 |
| live, newest order replaces older | 605 | +0.09R | 1.1 |

So there is no proven edge. Mr Gold is worth running on paper to test the machinery (data,
orders, broker, dashboard, alerts), not to expect profit. Don't put real money on it.

## What runs where

- `python run.py run`: one cycle a minute or two after every hour. It fetches the finished 1h bars
  from Dukascopy (free, no key, the same feed as the research), runs the rule, and writes
  `state/gold.json`. In **dry-run** (the default) the research simulator is the broker.
- `python run.py web --host 0.0.0.0`: the dashboard on port **6771**, in the same Brutalist
  gallery style as the Orbital Desk on 6770 but fully separate: its own account, stats, logbook
  and figure. Read-only, no login: LAN only.
- Discord: set `GOLD_DISCORD_WEBHOOK` and Mr Gold posts when a trade opens or closes, when the
  daily stop hits, and when something breaks.

Mini PC setup (already done once; repeat after a fresh clone):

```bash
mkdir -p ~/.config/gold-bot && cp gold-bot.env.example ~/.config/gold-bot/gold-bot.env && chmod 600 ~/.config/gold-bot/gold-bot.env
cp systemd/gold-*.service ~/.config/systemd/user/ && systemctl --user daemon-reload
systemctl --user enable --now gold-bot gold-web
sudo ufw allow from 192.168.2.0/24 to any port 6771 proto tcp
```

## Making a Discord webhook

In Discord: open your server, right-click the channel → **Edit Channel** → **Integrations** →
**Webhooks** → **New Webhook** → name it "Mr Gold" → **Copy Webhook URL**. Paste it after
`GOLD_DISCORD_WEBHOOK=` in `~/.config/gold-bot/gold-bot.env`, then
`systemctl --user restart gold-bot`. Treat the URL like a password: anyone with it can post there.

## Switching to the IBKR paper account later

1. In IBKR Client Portal, make sure the **paper** account exists (Settings → Paper Trading Account).
   Its account id starts with `DU`.
2. Install IB Gateway on the mini PC and log in with the **paper** username. Headless options:
   IBC (keeps Gateway logged in) or the `gnzsnz/ib-gateway` Docker image. API port 4002,
   "Read-Only API" off, trusted IP 127.0.0.1.
3. `~/.venvs/vwap-bot/bin/pip install ib_async`
4. `python run.py ibkr-check`: connects, prints the paper account, its equity and the XAUUSD CFD
   contract with its minimum size. Places nothing.
5. Set `GOLDBOT_MODE=ibkr` in the env file and restart `gold-bot`.

Safety that can't be switched off: the bot only accepts ports 4002 and 7497 (paper), and it
disconnects and stops if any account it sees doesn't start with `DU`. Prices for the signals
still come from Dukascopy, so the rule is the same in both modes; IBKR fills will differ a little.

Sizing uses Mr Gold's own account (`GOLD_START_EQUITY`, default $10,000, plus his results), not the
IBKR paper balance (paper starts at 1M). 0.5% risk on a small account is less than one ounce. If the paper account is small,
IBKR's minimum CFD size will block orders (the bot logs "skipped"). The `ibkr` mode is written
but has not run against a real gateway yet: watch the first few orders by hand.
