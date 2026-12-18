# V2 selection from development 2013-2018 only (Fri Dec 18 15:10:50 UTC 2026)
Best config per model (fixed 2R, NQ costs, >= 30 dev trades), by dev t:
- sweep: 1H not against, ATR stop: n58, +0.275R, t 1.39  -> PASSES (t >= 1)
- orb: 1H must agree, structure stop: n90, +0.111R, t 0.84 -> exp > 0 only
- level: 1H ignore, ATR stop: n61, +0.105R, t 0.56 -> exp > 0 only
- vwapR: 1H not against, structure stop: n1160, +0.014R, t 0.38 -> exp > 0 only
- choch (t -0.43), ema (-1.53), fvg (-1.66), vwapB (-0.91), orbR (-1.6), bos (-2.22): negative -> out
Rule result: A Conservative (t >= 2) = NO model qualifies. B Balanced = {sweep}. C Aggressive = {sweep, orb, level, vwapR}.
Because A is empty, the indicator's Conservative preset = sweep -> break with the STRUCTURE stop (the V1-style
version, also in the dev grid: n11, +0.08R), labelled as not rule-selected. All three are tested on validation/final.
Exit models chosen on dev (best dev expectancy, NQ): Conservative = break-even after 1R; Balanced = fixed 2R; Aggressive = fixed 2R.
Final test (one look) run Fri Dec 18 15:14:22 UTC 2026
