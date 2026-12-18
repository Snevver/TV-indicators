// node grid2.cjs <from> <to> <combo...>   combo = model|h1mode|stopMode   -> v2/grid_<from>_<to>.jsonl (appends)
const fs = require('fs'), L = require('./load.cjs'), B = require('./bt.cjs'), B2 = require('./bt2.cjs');
const t = L.loadModule('../nq_signal_prototype_v2.js'); const bars = L.loadNDX(L.DATA); const def = L.defaults(t);
const cache = new Map(); const clk = (i) => { let c = cache.get(i); if (!c) { c = B.nyc(bars[i].time); cache.set(i, c); } return c; };
const [from, to] = process.argv.slice(2, 4).map(Number);
const years = []; for (let y = from; y <= to; y++) years.push(y);
const MODELS = ['sweep', 'choch', 'level', 'vwapR', 'fvg', 'orb', 'orbR', 'bos', 'ema', 'vwapB'];
const EXITS = ['fixed', 'half', 'be', 'half_be'];
for (const combo of process.argv.slice(4)) {
  const [model, h1, stop] = combo.split('|');
  const P = { ...def, variation: 'Custom', ...Object.fromEntries(MODELS.map((m) => [`m_${m}`, m === model ? 'On' : 'Off'])), h1Rev: h1, h1Cont: h1, m15Mode: 'Ignore', stopMode: stop };
  const sigs = B.signalsFor(t, bars, P, years);
  const row = { model, h1, stop, from, to, signals: sigs.length, exits: {} };
  for (const ex of EXITS) { const tr = B2.trades(bars, clk, sigs, ex, 2, 'NQ'); row.exits[ex] = B2.st(tr); if (ex === 'fixed') { row.mnq = B2.st(B2.trades(bars, clk, sigs, ex, 2, 'MNQ')); row.byYear = {}; for (const x of tr) { const y = row.byYear[x.year] = row.byYear[x.year] || { n: 0, s: 0, q: 0 }; y.n++; y.s += x.sim.r; y.q += x.sim.r * x.sim.r; } } }
  fs.appendFileSync(`v2/grid_${from}_${to}.jsonl`, JSON.stringify(row) + '\n');
  console.log(combo, row.exits.fixed.n, row.exits.fixed.expR);
}
