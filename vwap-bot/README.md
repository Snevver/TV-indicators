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
