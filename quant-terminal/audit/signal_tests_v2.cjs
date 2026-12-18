// Unit / integrity checks for nq_signal_prototype_v2.js (V2). Run: node signal_tests_v2.cjs
//  1 copied helpers identical to the toolkit and V1     5 one plan at a time, no BUY+SELL same candle, no repeats
//  2 1H/15M readings = toolkit readTrend, complete HTF  6 plan endings re-computed independently from closed candles
//  3 presets = the rule-selected configs                7 session window, risk limits, cooldown
//  4 entry/stop/1R/target geometry on every signal      8 mirror test (flip prices: BUY <-> SELL)
const fs = require('fs'), L = require('./load.cjs'), B = require('./bt.cjs');
const res = {}; const fails = [];
const grab = (src, name) => { const a = src.indexOf(name); const next = src.slice(a + 1).search(/\n(function |const |\/\/ )/); return src.slice(a, a + 1 + next).trim(); };
const tk = fs.readFileSync('../nq_toolkit.js', 'utf8'), v1 = fs.readFileSync('../nq_signal_prototype.js', 'utf8'), v2 = fs.readFileSync('../nq_signal_prototype_v2.js', 'utf8');
res['1 helpers same as toolkit'] = ['function sessionKeys(', 'function ema(', 'function atrRma(', 'function nyClock(', 'const hhmmToMin'].map((n) => [n, grab(tk, n) === grab(v2, n)]);
res['1 HTF helpers same as V1'] = ['function trendSeries(', 'function htfCandles(', 'function htfPerBar('].map((n) => [n, grab(v1, n) === grab(v2, n)]);
const t = L.loadModule('../nq_signal_prototype_v2.js'), T = L.loadModule('../nq_toolkit.js');
const all = L.loadNDX(L.DATA);
const h1 = L.resample(all.filter((b) => b.time >= Date.UTC(2024, 0, 1) / 1000 && b.time < Date.UTC(2024, 3, 1) / 1000), 3600);
const ser = t.__h.trendSeries(h1, 5); let bad = 0;
for (let m = 0; m < h1.length; m++) { const a = T.__h.readTrend(h1.slice(0, m + 1), 5), b = ser[m]; if (a.structure !== b.structure || a.ema !== b.ema || a.bias !== b.bias) bad++; }
res['2 trendSeries vs readTrend'] = { candles: h1.length, mismatches: bad };
const m5 = all.filter((b) => b.time >= Date.UTC(2024, 0, 2, 14, 17) / 1000 && b.time < Date.UTC(2024, 0, 20) / 1000);
const hc = t.__h.htfCandles(m5, m5.length - 1, 300, 3600); let hbad = 0, early = 0;
for (const c of hc) { const ins = m5.filter((b) => b.time >= c.time && b.time < c.time + 3600); if (ins[0].open !== c.open || Math.max(...ins.map((b) => b.high)) !== c.high || Math.min(...ins.map((b) => b.low)) !== c.low || ins[ins.length - 1].close !== c.close) hbad++; if (m5[c.doneI].time < ins[ins.length - 1].time) early++; }
res['2 HTF candles'] = { candles: hc.length, wrongOHLC: hbad, usedBeforeComplete: early };

const def = L.defaults(t);
const CUSTOM = {
  Conservative: { variation: 'Custom', models: { sweep: { h1: 'Must not be against', stop: 'Structure' } }, exitModel: 'Break-even after 1R', m15Mode: 'Ignore' },
  Balanced: { variation: 'Custom', models: { sweep: { h1: 'Must not be against', stop: 'ATR' } }, exitModel: 'Fixed target', m15Mode: 'Ignore' },
  Aggressive: { variation: 'Custom', models: { sweep: { h1: 'Must not be against', stop: 'ATR' }, orb: { h1: 'Must agree', stop: 'Structure' }, level: { h1: 'Ignore', stop: 'ATR' }, vwapR: { h1: 'Must not be against', stop: 'Structure' } }, exitModel: 'Fixed target', m15Mode: 'Ignore' },
};
const years = []; for (let y = 2013; y <= 2026; y++) years.push(y);
const key = (s) => `${s.time}|${s.dir}|${s.model}|${s.stop}|${s.target}|${s.end}|${s.endWhy}`;
const sets = {};
for (const v of Object.keys(CUSTOM)) {
  const a = B.signalsFor(t, all, { ...def, variation: v }, years), b = B.signalsFor(t, all, { ...def, ...CUSTOM[v] }, years);
  const A = a.map(key).join('\n'), Bk = b.map(key).join('\n');
  res[`3 preset ${v} = selected config`] = { signals: a.length, identical: A === Bk };
  sets[v] = a;
}
// a permissive Custom run with every model on, so the plan checks see every model and both stop types
const allOn = Object.fromEntries(['sweep', 'choch', 'level', 'vwapR', 'fvg', 'orb', 'orbR', 'bos', 'ema', 'vwapB'].map((m, k) => [m, { h1: 'Ignore', stop: k % 2 ? 'ATR' : 'Structure' }]));
sets.allModels_BE = B.signalsFor(t, all, { ...def, variation: 'Custom', models: allOn, m15Mode: 'Ignore', exitModel: 'Break-even after 1R', rr: 2.5, cooldown: 0 }, [2016, 2020, 2024]);
sets.allModels_fixed_rr15 = B.signalsFor(t, all, { ...def, variation: 'Custom', models: allOn, m15Mode: 'Ignore', exitModel: 'Fixed target', rr: 1.5, cooldown: 0 }, [2017, 2025]);
const clk = (i) => B.nyc(all[i].time); const TICK = 0.25;
const onTick = (x) => Math.abs(x / TICK - Math.round(x / TICK)) < 1e-6;
for (const [name, S] of Object.entries(sets)) {
  const rr = name.includes('rr15') ? 1.5 : name.includes('BE') ? 2.5 : 2, be = /BE|Conservative/.test(name);
  const c = { signals: S.length, wrongSide: 0, riskMismatch: 0, r1Wrong: 0, targetWrong: 0, stopNotOnTick: 0, entryNotSignalClose: 0, riskTooSmall: 0, riskTooBig: 0, outsideWindow: 0, overlapping: 0, sameCandleTwice: 0, endMismatch: 0, unfinished: 0 };
  const byModel = {};
  let prevEnd = -1, prevI = -1;
  for (const s of S) {
    byModel[s.model] = (byModel[s.model] || 0) + 1;
    const d = s.dir, g = s.gi, risk = d * (s.entry - s.stop);
    if (risk <= 0) c.wrongSide++;
    if (Math.abs(risk - s.risk) > 1e-9) c.riskMismatch++;
    if (Math.abs(s.r1 - (s.entry + d * s.risk)) > 1e-9) c.r1Wrong++;
    if (Math.abs(s.target - (s.entry + d * rr * s.risk)) > 1e-9) c.targetWrong++;
    if (!onTick(s.stop)) c.stopNotOnTick++;
    if (s.entry !== all[g].close) c.entryNotSignalClose++;
    if (s.risk < 8 * TICK - 1e-9) c.riskTooSmall++;
    if (s.risk > 3 * s.atr + 1e-9) c.riskTooBig++;
    const k = clk(g); if (k.min < 575 || k.min > 930) c.outsideWindow++;
    if (g === prevI) c.sameCandleTwice++;
    if (prevEnd >= 0 && g <= prevEnd - 0 && g < prevEnd) c.overlapping++;   // a new signal may come on the candle the last plan ended, not before
    prevI = g;
    // independent re-computation of how the plan ended (closed candles, stop first, BE from the candle after 1R)
    let stop = s.stop, why = null, end = null;
    for (let j = g + 1; j < all.length; j++) {
      const b = all[j], q = clk(j);
      if (q.date !== k.date || q.min >= 960) { why = 'session end'; end = j - 1; break; }
      if (d > 0 ? b.low <= stop : b.high >= stop) { why = stop === s.entry ? 'break-even' : 'stop'; end = j; break; }
      if (d > 0 ? b.high >= s.target : b.low <= s.target) { why = `${rr}R target`; end = j; break; }
      if (be && (d > 0 ? b.high >= s.r1 : b.low <= s.r1)) stop = s.entry;
    }
    if (s.end == null) c.unfinished++;
    else if (s.gi - s.i + s.end !== end || s.endWhy !== why) { c.endMismatch++; if (c.endMismatch < 3) fails.push([name, s.time, s.endWhy, why, s.gi - s.i + s.end, end]); }
    prevEnd = s.end == null ? -1 : s.gi - s.i + s.end;
  }
  c.byModel = byModel;
  res[`4-7 plan checks: ${name}`] = c;
}
// 8 mirror
const K = 60000, win = all.filter((b) => b.time >= Date.UTC(2022, 0, 1) / 1000 && b.time < Date.UTC(2022, 6, 1) / 1000);
const mir = win.map((b) => ({ time: b.time, open: K - b.open, high: K - b.low, low: K - b.high, close: K - b.close, volume: b.volume }));
for (const [nm, P0] of [['Aggressive', { variation: 'Aggressive' }], ['all models', { variation: 'Custom', models: allOn, m15Mode: 'Ignore', cooldown: 0 }]]) {
  const P = { ...def, ...P0, __audit: true, __now: 4e9, tickSize: 0.01 };
  const a = t.calc(win, P)._signals, b = t.calc(mir, P)._signals;
  const k1 = (s, f) => `${s.time}|${f ? -s.dir : s.dir}|${s.model}|${s.risk.toFixed(1)}`;
  const A = new Set(a.map((s) => k1(s, false)));
  res[`8 mirror ${nm}`] = { signals: a.length, mirrored: b.length, matched: b.filter((s) => A.has(k1(s, true))).length };
}
res.endMismatchExamples = fails;
console.log(JSON.stringify(res, null, 1));
