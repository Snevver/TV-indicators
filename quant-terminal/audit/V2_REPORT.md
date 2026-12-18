# NQ1! Signal Prototype V2 — Higher Frequency: audit report (18 Dec 2026)

**Verdict: none of the three variations shows a credible edge after costs.** The extra trades did not come with
an edge. The setup that looked best on 2013–2018 (Balanced) lost on the untouched 2023–2026 test. The variation
with real frequency (Aggressive, about 225 trades a year) earns about 0R per trade after costs. With micro (MNQ)
costs it loses. V2 is a learning and paper-watching tool, not a strategy.

Paper only. The indicator never places orders, and nothing in this work touches a broker, the mini PC or the bots.

## 1. What was built

| File | What it is |
|---|---|
| `quant-terminal/nq_signal_prototype_v2.js` | The V2 indicator, a new file. Name: "NQ1! Signal Prototype V2 — Higher Frequency". |
| Svens-PC `custom/nq1-signal-prototype-v2.js` | The same file, deployed. It is new, so no existing file was overwritten. |
| `audit/bt2.cjs`, `grid2.cjs`, `combo2.cjs`, `wf2.cjs`, `sens2.cjs`, `detail2.cjs` | The backtest: dev grid, variations, walk-forward, sensitivity, full stats. |
| `audit/signal_tests_v2.cjs`, `audit/sigtest2.cjs` | Integrity tests and the repaint test. |
| `audit/v2/` | Pre-registered rules, the selection, all results and the test output. |

**Not changed:** V1 (`nq_signal_prototype.js` / `custom/nq1-signal-prototype.js`), the toolkit, Quant Terminal's
chart code (the panel-position patch from V1 already covers V2) and the saved chart state.

The spec said "TradingView implementation". V1 lives in Quant Terminal, so V2 is built for Quant Terminal too. A
Pine port is possible later, but there is no edge to port.

### The indicator
- **Variation selector.** Conservative, Balanced and Aggressive are the tested presets. Custom uses your own
  toggles. The selected variation is shown in the dashboard title.
- **10 entry models**, each with an On/Off toggle used in Custom: sweep → break, CHoCH, level rejection, VWAP
  reclaim, FVG retrace, OR breakout, OR retest, BOS, EMA pullback and VWAP bounce. Each model has its own 1H filter
  and stop type.
- **Exit plans:** fixed target, half at 1R then the rest at target, break-even after 1R, or half + break-even.
  There is an R:R setting (default 2) and a choice of structure or ATR stop.
- **On the chart:** BUY/SELL arrows with the reason (for example `BUY · sweep PDL → break`), plus entry, stop, 1R and
  target lines for the last N signals.
- **Dashboard:** the running plan, the last signal and why other candles did *not* signal.
- **Signals use closed candles only.** 1H and 15M come from complete candles built from the chart's own closed
  candles. Only one plan runs at a time. When BUY and SELL fire on the same candle, there is no signal. Each
  model has a cooldown.

## 2. How it was tested (rules written before looking: `v2/PREREGISTERED.md`)
- **Data:** Nasdaq-100 CFD 5m (Dukascopy) from Jan 2013 to Nov 2026, 841,701 candles. Real NQ futures history was
  not available. The price is the same index, but the volume is tick volume.
- **Fills:** next candle open + 1 tick. Stop is a stop-market order at −1 tick (or the open on a gap). Targets are
  limit orders. If a candle hits both stop and target, the stop counts. Every trade is flat before 16:00 New York.
- **Costs:** NQ $4.50 round trip. Also tested with MNQ costs ($1.24 per micro, which is 3x heavier per point),
  with 2x NQ costs, and with no costs.
- **Periods:**
  - Development 2013–2018: everything was chosen here.
  - Validation 2019–2022: a check only.
  - Final test 2023–Nov 2026: looked at once, and nothing was chosen on it.
  - Walk-forward 2016–2022: re-selected every year using only past data.
- **Pass bar for "credible edge":**
  - positive after costs in both validation and the final test
  - t ≥ 3 overall
  - walk-forward positive
  - survives 2x costs
  - a plateau in the sensitivity test

## 3. Development: every entry model on its own (2013–2018, fixed 2R, NQ costs)

| Model | Best config | Trades | R/trade | t | Result |
|---|---|---|---|---|---|
| Sweep → break | 1H not against, ATR stop | 58 | +0.275 | 1.39 | passes dev (t ≥ 1) |
| OR breakout | 1H must agree, structure stop | 90 | +0.111 | 0.84 | > 0 only |
| Level rejection | 1H ignored, ATR stop | 61 | +0.105 | 0.56 | > 0 only |
| VWAP reclaim | 1H not against, structure stop | 1,160 | +0.014 | 0.38 | > 0 only |
| CHoCH | | | | −0.43 | out |
| VWAP bounce | | | | −0.91 | out |
| EMA pullback | | | | −1.53 | out |
| OR retest | | | | −1.60 | out |
| FVG retrace | | | | −1.66 | out |
| BOS continuation | | | | −2.22 | out |

Before costs, most models are close to 0R. That means the market does not reward these patterns by themselves,
and costs push them below zero. The six popular "continuation" ideas (BOS, FVG, EMA pullback, VWAP bounce, OR
retest, CHoCH) were all negative.

**Variations by the pre-written rules:**
- **Conservative** needed t ≥ 2 on dev. No model qualified. The Conservative preset is therefore the V1-style sweep
  with a structure stop, and it is labelled as *not* rule-selected.
- **Balanced** = sweep → break.
- **Aggressive** = sweep + OR breakout + level rejection + VWAP reclaim.

Exits were chosen on dev:
- Conservative: break-even after 1R
- Balanced: fixed 2R
- Aggressive: fixed 2R

## 4. Results per variation (NQ costs, each with its dev-chosen exit)

| | Conservative | Balanced | Aggressive |
|---|---|---|---|
| **Dev 2013–18** | 11 trades, +0.19R, t 0.6 | 58 (9.7/yr), +0.275R, t 1.4 | 1,319 (220/yr), +0.028R, t 0.8 |
| **Validation 2019–22** | 4, +0.17R | 30 (7.5/yr), +0.237R, t 0.9 | 907 (227/yr), +0.015R, t 0.4 |
| **Final test 2023–26** | 6, +0.21R | **25 (6.3/yr), −0.296R, t −1.1** | 920 (230/yr), +0.001R, t 0.0 |
| **All 2013–26: trades** | 21 (1.8/yr) | 113 (8.1/yr) | 3,146 (225/yr) |
| Win rate | 42.9% | 38.9% | 41.5% |
| Avg win / avg loss | +1.29R / −0.63R | +1.95R / −1.01R | +1.34R / −0.92R |
| Avg R:R realised | 2.05 | 1.92 | 1.45 |
| Expectancy | +0.193R | +0.138R | +0.016R |
| Profit factor | 1.54 | 1.22 | 1.03 |
| t-stat | 0.78 | 1.01 | 0.74 |
| Max drawdown | 2.6R | 9.9R | 49.6R |
| Max losses in a row | 5 | 9 | 12 |
| Sharpe (daily) | 0.23 | 0.27 | 0.20 |
| Avg stop (2013–26 / 2023–26) | 36 / 69 pts | 16 / 29 pts | 40 / 71 pts |
| **MNQ costs** | +0.172R | +0.087R | **−0.008R** |
| **2x NQ costs** | +0.167R | +0.011R | **−0.025R** |
| No costs | +0.234R | +0.241R | +0.061R |
| Walk-forward 2016–22 | n/a (no rule pick) | **−0.075R** over 87 trades | **−0.042R** over 1,042 trades |
| Passes the bar? | **No** (21 trades in 14 yrs) | **No** (lost the final test and the WF) | **No** (≈ 0R, negative on MNQ) |

**Year by year (R per trade, number of trades in brackets):**
- **Balanced:**
  - 2013 −1.01 (6), 2014 +0.14 (9), 2015 +0.95 (9), 2016 −0.53 (16), 2017 +1.28 (9), 2018 +1.03 (9)
  - 2019 −0.27 (9), 2020 +0.82 (7), 2021 +0.27 (7), 2022 +0.28 (7)
  - 2023 −0.02 (6), 2024 −0.59 (7), 2025 −0.02 (6), 2026 −0.51 (6)
  - Every year since 2023 is negative.
- **Aggressive:**
  - 2013 −0.02, 2014 +0.07, 2015 +0.01, 2016 −0.12, 2017 +0.06, 2018 +0.17, 2019 −0.01
  - 2020 −0.07, 2021 −0.04, 2022 +0.18, 2023 −0.11, 2024 +0.09, 2025 −0.03, 2026 +0.08
  - 7 of 14 years are positive, which is a coin flip.
- **Conservative:** 0–5 trades a year, too few to read.

**Splits, all 2013–26** (full tables in `v2/detail.txt`):
- **Long vs short:**
  - Balanced: long +0.08R (68), short +0.22R (45)
  - Aggressive: long −0.01R, short +0.05R
  - Conservative: long −0.09R, short +0.57R (9 trades)
  - Shorts doing better in a market that rose 10x is the kind of split that happens by luck. It is not something
    to build on.
- **Market condition:**
  - Balanced: above its 50-day average +0.20R (86 trades), below −0.01R (26). Quiet prior day +0.18R, busy prior
    day +0.08R.
  - Aggressive: below the 50-day average +0.11R (t 2.6, 874 trades), above −0.02R.
  - That Aggressive split is the most interesting number in the study, but it was found by slicing after the fact.
    It is one of about 20 splits, so a t of 2.6 is what the best of 20 random splits looks like.
- **Time of day:**
  - 09:35–10:30 is the best slot for Balanced (+0.46R, 26 trades).
  - 14:00–15:30 is the worst for every variation.
- **Exit model** (dev, then validation, then final; none of them rescues the result):
  - Balanced: fixed +0.28 / +0.24 / −0.30; half + 2R +0.18 / +0.17 / −0.22; break-even +0.12 / +0.21 / −0.10;
    half + break-even +0.10 / +0.16 / −0.12
  - Aggressive: all exit models are between −0.02 and +0.03 in every period

## 5. Parameter sensitivity (2013–2022, fixed 2R)
- **Balanced** (base: 88 trades, +0.26R, t 1.66):
  - ATR stop 0.75: +0.32 / 1.25: +0.17
  - swing length 2: **+0.06** / 4: +0.32
  - sweep window 12 candles: **+0.08** / 48: +0.21
  - R:R 1.5: +0.22 / 3: +0.31
  - 1H ignored: +0.09
  - This is a spike, not a plateau. One step on swing length or window cuts the result by 70–80%.
- **Aggressive:** +0.01 to +0.035R across every setting, t < 1.6. It is a flat plateau, but at zero.
- **Post-hoc only:** Balanced with "1H must agree" had 13 trades at +0.96R in 2013–22 (t 2.6). In 2023–26 it had 2
  trades, both losses. That is 15 trades in 14 years, and it was picked after looking. Not an edge.

## 6. Integrity tests: all pass (0 issues)
**Unit and plan checks** (`signal_tests_v2.cjs`, output in `v2/signal_tests.txt`):
- **Copied helpers.** sessionKeys, ema, atrRma, nyClock and hhmmToMin are byte-identical to the toolkit.
  trendSeries, htfCandles and htfPerBar are identical to V1.
- **1H/15M trend.** It matches the toolkit's readTrend on every prefix: 1,443 candles, 0 mismatches.
- **HTF candles.** 301 candles checked. OHLC is right, and none is used before its last 5m candle closed.
- **Presets.** The Conservative, Balanced and Aggressive presets give exactly the same signals as the selected
  configs (21 / 113 / 3,153 signals).
- **Entry, stop and target geometry,** checked on 13,163 signals (3 variations + 2 runs with all 10 models, R:R 1.5
  and 2.5, both stop types). Errors in every category: 0.
  - stop on the correct side
  - risk = entry − stop
  - 1R = entry ± risk
  - target = entry ± R:R × risk
  - stop on a 0.25 tick
  - entry = the signal candle's close
  - risk between 8 ticks and 3 ATR
  - inside 09:35–15:30 New York
- **One plan at a time.** No overlapping plans and no two signals on one candle.
- **Plan endings.** Every stop, target, break-even and session-end was re-computed independently from closed
  candles and matches the indicator: 0 mismatches. One plan is unfinished, the last one in the data.
- **Mirror test.** Prices were flipped upside down. BUY and SELL swap 1:1 with the same model and risk: 117/117 for
  Aggressive and 968/968 with all models on.

**Repaint test** (`sigtest2.cjs`, results in `v2/repaint/`):
- **Method.** The indicator is re-run on every prefix of the data, with the last candle treated as still forming.
  Every signal, price, plan line, ending and dashboard reading must match the full run. Each signal must first
  appear on the exact candle it is drawn on.
- **Windows:**
  - Mar 2025 and Oct 2025, around the US/EU daylight-saving switches
  - synthetic CME hours with the daily halt
- **Timeframes:** 5m, 15m, 1h and 4h.
- **Settings:** Balanced, Conservative, Aggressive, and all 10 models with mixed filters and half + break-even.
- **Result: 48 runs, 106,104 prefix re-runs, 2,605 signals, 0 issues.**
  - No signal disappeared, moved or changed its price, and none appeared early or late.
  - Every signal was first seen on the candle after its signal candle closed.
  - Signals per setting: all models 2,458, Aggressive 138, Balanced 6, Conservative 3. Balanced and Conservative
    rarely fire in 6-week windows. Their sweep model is the same code that is covered in the other two settings.
  - On 1h/4h charts there is no 15M reading, so the "15M must not be against" setting gives no signals there.
    V2 is meant for a 5m chart.

What these tests can't prove: that the data is NQ (it is the CFD), that fills at the open are achievable in fast
markets, or that the future looks like the past.

## 7. Recommendation
Scoring each variation on frequency, expectancy, reliability, drawdown, stop distance and consistency:
- **Aggressive** gives the frequency you asked for (about 225 trades a year, ~1 a day). But expectancy is ≈ 0R, it
  loses with micro costs, and it has a 50R drawdown. In money, with MNQ at $50 risk per trade, that is about −$90 a year
  expected (−$280 at 2x costs) with a 68R ($3,400) drawdown along the way. Frequency without an edge just means paying
  costs more often.
- **Balanced** looked best on development (+0.28R). It then lost the untouched test (−0.30R, 4 losing years in a row)
  and the walk-forward, and it sits on a sensitivity spike. That is the classic shape of a lucky pick.
- **Conservative** has too few trades (1–2 a year) to know anything. Its stops are now around 70 points, which is
  $1,400 on NQ and $140 on MNQ.

**So, honestly: no credible positive edge. Do not trade any of the three, not even small, and don't size up on
any of them.** The pattern is the same as V1, the toolkit tests and the SMC research: the sweep idea is the only
one that is ever positive, and it doesn't hold up out of sample.

If you want to keep using V2, use it for what it is good at:
- watching how these setups play out live
- practising reading structure
- logging paper trades (Balanced is the cleanest to watch, about 6–8 signals a year)

If paper results over ~50 signals beat the backtest, that is new evidence worth testing again. A good month is not.

## 8. Installation (Quant Terminal on Svens-PC)
1. It is already installed as `C:\Claudes Workspace\quant-terminal\custom\nq1-signal-prototype-v2.js`. V1 and the
   toolkit are unchanged next to it.
2. Restart Quant Terminal if it is running (or reload the page), then open an NQ chart on **5 minutes**.
3. Click **Indicators**, open **Custom**, and add **"NQ1! Signal Prototype V2 — Higher Frequency"**.
4. Pick the **Variation**: Balanced is the default. Choose Custom to use your own model toggles, 1H filter, stop
   type and exit plan.
5. On a fresh copy: put `nq_signal_prototype_v2.js` into `custom/` under any file name ending in `.js`. The panel
   position option needs the V1 `chart.js` patch. Without it, the panel shows top-right.
6. Re-run the tests (from `tv-indicators/quant-terminal/audit`, with `NDX_DIR` pointing at the 5m data folder):
   - `node signal_tests_v2.cjs`
   - `node sigtest2.cjs oct25 15m balanced` (windows: mar25 | oct25 | cme; timeframes: 5m | 15m | 1h | 4h;
     settings: balanced | conservative | aggressive | all_models_be)
   - `node detail2.cjs`

Trials in this round:
- 60 dev configs × 4 exits
- 3 variations
- 7 walk-forward years
- 20 sensitivity runs
- 1 post-hoc run
