# NQ1! signal prototype: backtest and condition tests (18 Dec 2026)

**Verdict: not a proven edge.** About 4 signals a year. Over 14 years: 56 trades, +0.24R per trade after costs, t 1.8.
It lost money in 2020–22, and the result is out of 23 variants. Treat it as paper/learning only.

## Data
- No real NQ futures history is available (not on Svens-PC, and the cloud can't download it).
- Used instead: **Dukascopy Nasdaq-100 index CFD (USATECHIDXUSD), 5-minute bid candles, Jan 2013 – Nov 2026**
  (841,701 candles), already on the PC in `tv-indicators\vwap-bot\data`. It follows NQ tick for tick in shape. The
  price level is a bit lower (no futures basis), and volume is tick volume, not contracts.
- Hours: about 18:00–16:15 New York, with a break until 18:00. CME closes at 17:00, so the last 45 minutes of the
  futures day are missing. Previous-day high/low uses the same 18:00 New York day as the chart.
- Periods: **development 2013–2019**, **out-of-sample 2020–2022**, **final 2023–Nov 2026**. Honest caveat: 2023–26 Nasdaq
  5m was already used in earlier sweep/FVG tests (ACY SMC, 17 Dec), so it is not a pristine never-seen period.

## How the test works (`bt.cjs`, `abl.cjs`)
- **Signals:** the indicator file itself (same code as the chart), run per calendar year with 45 days of warm-up.
- **Entry:** the NEXT candle's open, plus 1 tick of slippage.
- **Stop:** a stop-market order at the indicator's stop, minus 1 tick. If the market gaps through it, the fill is the
  open. If a candle touches both stop and target, the stop counts first.
- **Target:** a limit order at 1R, 2R or 3R (2R is the main one).
- **Exit:** otherwise flat at the last candle before 16:00 New York, minus 1 tick.
- **Costs:** $4.50 round trip per contract. NQ is $20 a point, tick 0.25.
- **Random-timing baseline:** for each trade, 20 copies with the same direction and the same stop size (in ATR),
  entered at a random cash-session candle of the same year.

## Selected configuration (now the defaults)
The rule was fixed before looking at 2020+: pick the highest development t-stat among variants with at least 20
development trades. That picked V5: 1H "must not be against", swing 3, max stop 6 ATR, score ≥ 1.5. See `SELECTION.txt`.

| Period | Trades | W / L | Win % | Avg win | Avg loss | Profit factor | Max DD | Avg R at 2R (t) | Net after costs | Avg R at 1R / 3R |
|---|---|---|---|---|---|---|---|---|---|---|
| dev 2013–19 | 30 | 17 / 13 | 56.7% | $572 | −$192 | 3.88 | $803 | +0.35 (t 2.27) | +$7,216 | +0.24 / +0.36 |
| OOS 2020–22 | 11 | 4 / 7 | 36.4% | $3,082 | −$2,676 | 0.66 | $7,569 | **−0.25** (t −0.75) | −$6,402 | −0.09 / −0.25 |
| final 2023–26 | 15 | 9 / 6 | 60.0% | $3,360 | −$1,442 | 3.50 | $5,225 | +0.36 (t 1.24) | +$21,588 | +0.21 / +0.48 |
| all 2013–26 | 56 | 30 / 26 | 53.6% | $1,743 | −$1,149 | 1.75 | $8,373 | +0.24 (t 1.8) | +$22,402 | +0.17 / +0.27 |

- Dollar figures are for **1 NQ contract** at $20 a point.
- The average stop is **75 points, which is $1,500 per NQ contract**. Some stops were 300+ points. At €5k that is
  only possible with MNQ ($2 a point, so about $150 risk).
- Dollars swing with the stop size: 2025 is +$19.8k mostly from one trade with a 311-point stop. Judge it in R.
- Average reward/risk achieved: average win $1,743 vs average loss $1,149, about 1.5. The 2R target was hit only
  4 times in 56. 38 trades ended at the 16:00 time exit, 14 at the stop.

**Per year (avg R):**

| Year | Trades | Avg R |
|---|---|---|
| 2013 | 2 | +1.34 |
| 2014 | 3 | +0.06 |
| 2015 | 5 | +0.71 |
| 2016 | 6 | +0.16 |
| 2017 | 4 | +0.37 |
| 2018 | 7 | +0.42 |
| 2019 | 3 | −0.41 |
| 2020 | 2 | −0.30 |
| 2021 | 4 | −0.47 |
| 2022 | 5 | −0.04 |
| 2023 | 4 | +0.32 |
| 2024 | 3 | +0.82 |
| 2025 | 4 | +0.90 |
| 2026 | 4 | −0.48 |

**Splits (all years, 2R).** Every group is too small to mean anything. Shown so nothing is hidden.

| Split | Group | Trades | Avg R (t) | Net |
|---|---|---|---|---|
| Direction | Long | 32 | +0.44 (t 2.8) | +$20,121 |
| Direction | Short | 24 | −0.04 (t −0.2) | +$2,281 |
| Grade | HIGH | 24 | +0.10 | |
| Grade | MODERATE | 32 | +0.34 | |
| Trend | Above 50-day average | 39 | +0.18 | |
| Trend | Below 50-day average | 16 | +0.30 | |
| Prior-day range | Busy | 19 | +0.32 | |
| Prior-day range | Quiet | 36 | +0.16 | |
| Time of day (NY) | 09:30–10:30 | 10 | +0.11 | |
| Time of day (NY) | 10:30–12:00 | 28 | +0.44 | |
| Time of day (NY) | 12:00–14:00 | 13 | +0.08 | |
| Time of day (NY) | 14:00–15:30 | 5 | −0.23 | |
| 1H bias at signal | TRANSITIONING | 48 | +0.10 | |
| 1H bias at signal | BULLISH | 6 | (all wins) | |
| 1H bias at signal | BEARISH | 2 | (all wins) | |

- HIGH did *worse* than MODERATE, so the score does not sort good from bad trades.
- There's no proof that longs are better than shorts either: Nasdaq rose about 8x over the period, so any
  intraday long rule looks better than its mirror.

## Individual conditions (ablation): 23 variants, all pre-registered in `variants.cjs`

| Variant | dev n | dev R | OOS n | OOS R | final n | final R | all n | all R (t) | random timing |
|---|---|---|---|---|---|---|---|---|---|
| Structure break alone (every 5m BOS/CHoCH in session) | 4000 | −0.06 | 1886 | −0.04 | 2284 | −0.04 | 8170 | **−0.05 (t −4.1)** | −0.03 |
| 1H trend + structure break | 842 | −0.05 | 370 | +0.03 | 441 | −0.09 | 1653 | −0.04 (t −1.6) | −0.02 |
| 1H trend + VWAP + EMA + structure | 536 | −0.02 | 255 | 0.00 | 299 | −0.06 | 1090 | −0.03 (t −0.9) | −0.01 |
| Sweep alone (enter on the sweep candle) | 274 | 0.00 | 132 | −0.08 | 168 | +0.10 | 574 | +0.01 (t 0.2) | −0.11 |
| 1H trend + sweep | 51 | +0.10 | 22 | +0.29 | 26 | −0.11 | 99 | +0.09 (t 0.6) | −0.11 |
| Sweep + structure, no 1H/15M, no score | 52 | −0.16 | 14 | +0.22 | 31 | −0.12 | 97 | −0.09 (t −0.9) | −0.01 |
| Built default (1H must agree, swing 5, max 4 ATR) | 1 | | 0 | | 1 | | **2 in 14 years** | | |
| 1H must agree (swing 3) | 2 | | 0 | | 1 | | 3 | | |
| V3: 1H not against + swing 3 | 13 | +0.44 | 3 | −0.18 | 10 | +0.17 | 26 | +0.27 (t 1.3) | −0.02 |
| V3 without the 1H/15M checks | 27 | −0.01 | 8 | +0.01 | 18 | +0.08 | 53 | +0.02 (t 0.2) | −0.06 |
| V3 without the 15M check | 20 | +0.23 | 5 | +0.09 | 12 | +0.28 | 37 | +0.22 (t 1.3) | −0.07 |
| V3 without the score (min 0) | 24 | +0.09 | 7 | +0.10 | 14 | −0.01 | 45 | +0.06 (t 0.4) | −0.04 |
| V3 + require VWAP | 7 | +0.53 | 3 | −0.18 | 6 | +0.11 | 16 | +0.24 | +0.05 |
| V3 + require EMA | 5 | +0.25 | 2 | +0.24 | 6 | −0.01 | 13 | +0.13 | +0.03 |
| V3 + require VWAP + EMA | 5 | +0.25 | 2 | +0.24 | 4 | −0.49 | 11 | −0.02 | −0.05 |
| V3 + require net volume | 13 | +0.44 | 3 | −0.18 | 9 | +0.14 | 25 | +0.26 | −0.02 |
| V3 + require FVG | 12 | +0.36 | 2 | +0.24 | 10 | +0.17 | 24 | +0.27 | +0.03 |
| V3 + room to next level ≥ 2R | 7 | +0.35 | 0 | | 6 | +0.58 | 13 | +0.46 | +0.05 |
| V3 + equal highs/lows as levels | 277 | −0.04 | 39 | +0.04 | 66 | −0.05 | 382 | −0.03 (t −0.6) | −0.02 |
| V3 without the session filter | 16 | +0.20 | 6 | +0.21 | 17 | −0.32 | 39 | −0.02 | −0.03 |
| **V5 = V3 + max stop 6 ATR (selected)** | 30 | +0.35 | 11 | −0.25 | 15 | +0.36 | 56 | +0.24 (t 1.8) | −0.06 |

R is per trade at the 2R target, after costs.

What this says, honestly:
- **On their own, structure breaks, the 1H trend, VWAP/EMA and sweeps are worth nothing after costs.** Each one
  sits at or below random timing, with thousands of trades, so that conclusion is solid.
- **Only the combination (sweep, then structure break, with the 1H not against it) comes out mildly positive.**
  It does so in 3 of 4 period views. But that's 26–56 trades in 14 years, and the best of 23 variants. At that
  sample size, +0.2R is well within luck: a t-stat of 1.8 after 23 tries is not evidence.
- **The 1H check is what turns ~0R into ~+0.25R (V3 vs V3 without the 1H/15M checks).** But that's the difference
  between 53 and 26 trades. It's the most defensible filter, and it's still unproven.
- **Required VWAP, EMA, net volume and FVG filters don't earn their place.** They either change nothing (volume,
  FVG are almost always true after a sweep and a break) or just cut trades with no consistent gain (VWAP, EMA).
  They stay **optional and Off**. They only count toward the score, and the score itself did not separate good
  trades (HIGH did worse than MODERATE).
- **"1H must agree" is structurally almost impossible.** Right after price sweeps the previous day's low, the 1H
  has almost always just made a lower low, so it reads TRANSITIONING, not BULLISH. That's a contradiction in the
  idea itself, not a bug.
- **Adding equal highs/lows as levels gives many more trades (382), but they average −0.03R.**

Total variants tested in this round: 23 (+ the selection). Global trial count in the project is ~705k.

## What would make it testable
About 4 trades a year means **you'd need 10+ years of live paper trading to tell +0.25R from 0**.
The honest options:
1. Keep it as a chart-reading aid, and log every signal by hand in paper trading.
2. Loosen it until it trades often enough to test. But every loosened version above is about 0R or negative.

## Repaint audit (`sigtest.cjs`, results in `repaint/`)
How it works: the indicator is re-run on every prefix of the data, with the newest candle of each prefix treated
as still forming. Everything shown about closed candles must match the full run exactly. That covers:
- BUY/SELL markers
- entry, stop and 1R/2R/3R levels
- grade and score
- trigger text
- plan lines (a finished plan may not change its end)
- the dashboard reading

A signal must first appear when its own candle closes: not earlier (look-ahead) and not later (backdating).

| Window | What it covers | Timeframes | Parameter sets |
|---|---|---|---|
| mar25: real Nasdaq 5m, 24 Feb – 4 Apr 2025 | US DST 9 Mar; EU DST 30 Mar, so 3 mismatch weeks | 5m, 15m, 1h, 4h | default, permissive, sweep only, strict HTF (5m: default + permissive) |
| oct25: real Nasdaq 5m, 13 Oct – 14 Nov 2025 | EU DST end 26 Oct, US 2 Nov | same | same |
| cme: synthetic 5m on exact CME hours | daily 17:00–18:00 halt, weekends, US DST 8 Mar 2026 | same | same |

The "permissive" set switches off 1H/15M, score, session, cooldown and the max stop, and adds equal highs/lows, so
there are enough signals to test.

**Result: 42 runs, 67,622 prefix re-runs, 265 signals, 67,622 dashboard readings, 156 forming-candle previews: 0 issues.**
- The first pass had 2 hits, both on the very last candle of the synthetic data. That candle is never "closed" in
  any prefix, because each prefix's last candle is treated as forming. That was a test-harness edge case, not the
  indicator, and it's now excluded.
- On 1h and 4h charts the 15M reading can't be built, so with the 15M check on there are no signals. That's by
  design: it's never faked.

**Unit checks (`signal_tests.cjs`):**
- The copied helpers are identical to the toolkit's.
- 1H readings match the toolkit's own readTrend on 1,443 real 1h candles, with 0 mismatches.
- 1H candles built from 5m: 301 checked, 0 wrong OHLC, 0 used before complete. When the data starts mid-hour, that
  first hour is skipped.
- Mirror test (prices flipped): 17/17 BUY↔SELL matched with the same stop distance and score. With the defaults,
  4/4 matched.
