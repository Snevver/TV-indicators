// Unit checks for nq_signal_prototype.js: copied helpers unchanged, 1H/15M readings = toolkit readTrend on
// complete candles only, mirror symmetry of BUY/SELL, nothing on the forming candle.
const fs = require('fs'), L = require('./load.cjs');
const res = {};
// 1. copied helpers identical to the toolkit's
const grab = (src, name) => { const a = src.indexOf(name); const next = src.slice(a + 1).search(/\n(function |const |\/\/ )/); return src.slice(a, a + 1 + next).trim(); };
const tk = fs.readFileSync('../nq_toolkit.js', 'utf8'), sp = fs.readFileSync('../nq_signal_prototype.js', 'utf8');
res.copiedHelpersIdentical = ['function sessionKeys(', 'function ema(', 'function atrRma(', 'function nyClock(', 'const hhmmToMin'].map((n) => [n, grab(tk, n) === grab(sp, n)]);
// 2. trendSeries == readTrend on every prefix (real 1h candles from the Nasdaq data)
const t = L.loadModule('../nq_signal_prototype.js'), T = L.loadModule('../nq_toolkit.js');
const all = L.loadNDX(L.DATA);
const h1 = L.resample(all.filter((b) => b.time >= Date.UTC(2024, 0, 1) / 1000 && b.time < Date.UTC(2024, 3, 1) / 1000), 3600);
const ser = t.__h.trendSeries(h1, 5); let bad = 0;
for (let m = 0; m < h1.length; m++) { const a = T.__h.readTrend(h1.slice(0, m + 1), 5), b = ser[m]; if (a.structure !== b.structure || a.ema !== b.ema || a.bias !== b.bias) bad++; }
res.trendSeriesVsReadTrend = { candles: h1.length, mismatches: bad };
// 3. HTF candles from 5m = complete hours only, each known only after its last 5m candle closed
const m5 = all.filter((b) => b.time >= Date.UTC(2024, 0, 2, 14, 17) / 1000 && b.time < Date.UTC(2024, 0, 20) / 1000); // starts mid-hour
const hc = t.__h.htfCandles(m5, m5.length - 1, 300, 3600);
let hbad = 0, early = 0;
for (const c of hc) {
  const inside = m5.filter((b) => b.time >= c.time && b.time < c.time + 3600);
  const o = inside[0], hi = Math.max(...inside.map((b) => b.high)), lo = Math.min(...inside.map((b) => b.low)), cl = inside[inside.length - 1].close;
  if (o.open !== c.open || hi !== c.high || lo !== c.low || cl !== c.close) hbad++;
  if (m5[c.doneI].time < inside[inside.length - 1].time) early++;
}
res.htfCandles = { candles: hc.length, wrongOHLC: hbad, usedBeforeComplete: early, firstCandleStarts: new Date(hc[0].time * 1000).toISOString(), dataStarts: new Date(m5[0].time * 1000).toISOString() };
// 4. mirror test: flip prices (p -> K - p), BUY <-> SELL must swap 1:1 with the same risk
const K = 60000, win = all.filter((b) => b.time >= Date.UTC(2022, 0, 1) / 1000 && b.time < Date.UTC(2022, 6, 1) / 1000);
const mir = win.map((b) => ({ time: b.time, open: K - b.open, high: K - b.low, low: K - b.high, close: K - b.close, volume: b.volume }));
const P = { ...L.defaults(t), h1Mode: 'Ignore', m15Mode: 'Ignore', minScore: 0, sessionFilter: 'Off', cooldown: 0, maxRiskATR: 50, __audit: true, __now: 4e9 };
const a = t.calc(win, P)._signals, b = t.calc(mir, P)._signals;
const swap = (x) => x.replace(/[HL](?=[ +])/g, (c) => (c === 'H' ? 'L' : 'H')).replace(/(PD|PS|EQ)([HL])$/g, (m, a2, c) => a2 + (c === 'H' ? 'L' : 'H'));
const key = (s, flip) => `${s.time}|${flip ? -s.dir : s.dir}|${s.risk.toFixed(2)}|${s.score}|${flip ? swap(s.trigger) : s.trigger}`;
const A = new Set(a.map((s) => key(s, false))), Bm = b.map((s) => key(s, true));
res.mirror = { signals: a.length, mirrored: b.length, unmatched: Bm.filter((k) => !A.has(k)).length + a.length - Bm.filter((k) => A.has(k)).length };
const P2 = { ...P, h1Mode: 'Must not be against', m15Mode: 'Must not be against', minScore: 1.5 };
const a2 = t.calc(win, P2)._signals, b2 = t.calc(mir, P2)._signals;
res.mirrorDefaults = { signals: a2.length, mirrored: b2.length, sameTimes: a2.filter((s) => b2.some((x) => x.time === s.time && x.dir === -s.dir)).length };
console.log(JSON.stringify(res, null, 1));
