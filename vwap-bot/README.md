# Tuesday Tom + Steady Eddie (IBKR PAPER)

`vwapbot/combo.py` runs the 50/50 plan on an IBKR **paper** account (ports 4002/7497 only, DU accounts only):

- **Tuesday Tom**: IBS on SPY/QQQ/IWM/DIA/MDY CFDs (buy IBS < 0.10 with 20-day range >= 1%, sell IBS > 0.50 or day 5,
  2 fixed slots of 75%) plus Turnaround Tuesday on the DAX (EXS1 CFD).
- **Steady Eddie**: whole SXR8 shares, never sells.
- €50 + €50 virtual top-up each month, back to 50/50 every January. Discord posts via `DISCORD_WEBHOOK`.

`vwapbot/web.py` serves the space dashboard (`web/hq.html`) on :6770, LAN only. `vwapbot/replay.py` is the
simulated Replay on `data/ibs_replay.csv.gz`.

```bash
python run.py combo                 # systemd: vwap-ibs.service
python run.py web --host 0.0.0.0    # systemd: vwap-web.service
python -m vwapbot.combo             # self-checks
python -m vwapbot.replay            # self-checks
```

Older bots (QQQ options, Alpaca IBS, Mr Gold, stock momentum) and dashboards were removed on 2026-12-10;
they are in git history. Their data stays in `state/` and `data/`.

## Push to trade.snev.dev

The new view-only dashboard (repo `Snevver/trade.snev.dev`, Laravel, Ploi) gets its data from here: every 5 minutes
`run.py push` sends a signed, read-only snapshot (positions, entry prices, live prices, deposits, fees, EUR/USD).
Nothing opens on the home network and the website can't reach the bot.

```
# ~/.config/vwap-bot/vwap-bot.env
TRADE_PUSH_URL=https://trade.snev.dev/api/ingest
TRADE_PUSH_SECRET=<same as INGEST_SECRET on the website>

python run.py push --dry-run          # look at what would be sent
cp systemd/trade-push.* ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now trade-push.timer
journalctl --user -u trade-push -n 20  # "push: 201" = arrived
```

Tom's dollar bookkeeping (2026-12-14): his book used to pay for US CFDs in euros at the buy day's EUR/USD and value
them at today's rate, which counted a currency gain or loss on the full position (≈ +€24 on 14 Dec). A CFD only has
currency risk on its profit. The book now keeps the dollar side in `usd`; `combo.usd_migrate` converts an old book once,
at the next 21:50 decision. Tests: `python tests/test_push.py`.
