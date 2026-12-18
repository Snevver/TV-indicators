# V2 research rules, written before any V2 result was looked at (Fri Dec 18 15:07:56 UTC 2026)
Periods: development 2013-2018, validation 2019-2022, final test 2023-Nov 2026 (one look, nothing chosen on it).
Fills: next candle open + 1 tick; stop-market -1 tick (gap: open); targets = limit; stop first if both in one candle;
flat at the last candle before 16:00 NY. Costs NQ: $4.50 round trip (0.225 pt). Also reported with MNQ costs
($1.24 round trip per micro = 0.62 pt, $2/pt). One trade at a time.
Step 1 (dev only): each entry model alone x 1H mode (Must agree / Must not be against / Ignore) x stop (Structure /
ATR 1.0) = 60 runs; exits computed per trade: fixed 2R, half at 1R + rest 2R, break-even after 1R, half + BE.
Per model pick the config with the best dev t-stat (fixed 2R, NQ costs) among configs with >= 30 dev trades.
A model PASSES dev if that config has expectancy > 0 and t >= 1.0.
Variations: A Conservative = passing models with dev t >= 2.0; B Balanced = passing models (t >= 1.0);
C Aggressive = every model with dev expectancy > 0 at its best config (any t).
Exit model per variation = best dev expectancy of the combined variation (dev only). rr = 2 fixed.
Validation 2019-2022 checks A/B/C unchanged. Walk-forward: same selection rules re-run each year 2016-2022 on all
data before that year (expanding), trading the next year. Final test 2023-2026 run once for A/B/C.
Pass bar for "credible edge": positive expectancy after NQ costs in validation AND final test, overall t >= 3,
walk-forward positive, survives 2x costs, plateau in sensitivity.
