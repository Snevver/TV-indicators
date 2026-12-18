# NQ1 Toolkit audit tests (18 Dec 2026)

Build a CommonJS copy of the indicator, then run:

    sed 's/^export default/module.exports =/' ../nq_toolkit.js > /tmp/t.cjs
    echo "module.exports.__h={buildHTF,nyClock,readTrend,sessionKeys};" >> /tmp/t.cjs
    node run1.cjs /tmp/t.cjs mar 15m   # also: mar|nov x 15m|1h|4h
    node extra.cjs /tmp/t.cjs          # HTF vs brute force, mirror symmetry, after-halt forming candle
    node dst.cjs                       # (edit path) VWAP / futures-day resets across DST

run1 = prefix test: the indicator is re-run on EVERY prefix of the data (as if live at each candle);
anything it drew (markers of every type, FVG zones + state, BOS/CHoCH and equal-high/low lines,
VWAP/EMA/PDH/PDL/opening range/previous session lines on closed candles) must still be there, unchanged,
in the full run. Test data: synthetic NQ-like 15m candles on real CME hours (Sun 18:00 - Fri 17:00 NY,
daily 17:00-18:00 halt), Feb 23 - Mar 21 2026 (US DST start 8 Mar) and Oct 19 - Nov 14 2026 (DST end 1 Nov);
1h and 4h are resampled on UTC boundaries like Quant Terminal does.

## Signal prototype tests (nq_signal_prototype.js, 18 Dec 2026)

Needs the Dukascopy Nasdaq-100 5m CSVs (Svens-PC `tv-indicators\vwap-bot\data\usatechidxusd-m5-bid-*.csv`); point
`NDX_DIR` at the folder that holds them.

    node signal_tests.cjs                   # copied helpers = toolkit, 1H/15M readings = toolkit readTrend, HTF candles complete-only, mirror test
    node sigtest.cjs mar25 5m default       # prefix/repaint test; windows mar25 | oct25 | cme, tf 5m|15m|1h|4h,
                                            # params default | permissive | sweep_only | htf_strict (all jobs: repaint/jobs.txt)
    node abl.cjs <variant...>               # backtest variants from variants.cjs -> results/<name>.json
    node report.cjs dev,oos,final,all       # summary per period
    node detail.cjs V5_V3_max_risk_6ATR     # full metrics + splits for one variant

Results: BACKTEST.md (backtest + condition tests), repaint/*.json (prefix tests).

## V2 (nq_signal_prototype_v2.js): higher-frequency signal prototype
Report: `V2_REPORT.md` (verdict: no credible edge in any variation). Rules written before results: `v2/PREREGISTERED.md`.
- `node signal_tests_v2.cjs`: helper drift, presets = selected configs, entry/stop/1R/target geometry, plan endings
  re-computed independently, one plan at a time, mirror test.
- `node sigtest2.cjs <mar25|oct25|cme> <5m|15m|1h|4h> <balanced|conservative|aggressive|all_models_be>`: repaint test.
- `node detail2.cjs`: full stats per variation (periods, costs, years, long/short, market condition) -> `v2/detail.*`.
- `grid2.cjs` / `combo2.cjs` / `wf2.cjs` / `sens2.cjs`: dev grid, variations per period, walk-forward, sensitivity.
