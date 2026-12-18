// node combo2.cjs <variation> <from> <to> [rr] [overrides-json]  -> stats per exit model (NQ + MNQ)
const fs = require('fs'), L = require('./load.cjs'), B = require('./bt.cjs'), B2 = require('./bt2.cjs');
const t = L.loadModule(process.env.V2 || '../nq_signal_prototype_v2.js'); const bars = L.loadNDX(L.DATA); const def = L.defaults(t);
const cache = new Map(); const clk = (i) => { let c = cache.get(i); if (!c) { c = B.nyc(bars[i].time); cache.set(i, c); } return c; };
const VAR = {
  Conservative: { sweep: { h1: 'Must not be against', stop: 'Structure' } },
  Balanced: { sweep: { h1: 'Must not be against', stop: 'ATR' } },
  Aggressive: { sweep: { h1: 'Must not be against', stop: 'ATR' }, orb: { h1: 'Must agree', stop: 'Structure' }, level: { h1: 'Ignore', stop: 'ATR' }, vwapR: { h1: 'Must not be against', stop: 'Structure' } },
};
const [v, from, to] = process.argv.slice(2, 5); const rr = Number(process.argv[5] || 2); const ov = JSON.parse(process.argv[6] || '{}');
const years = []; for (let y = +from; y <= +to; y++) years.push(y);
const P = { ...def, variation: 'Custom', models: VAR[v], m15Mode: 'Ignore', rr, ...ov };
const sigs = B.signalsFor(t, bars, P, years);
const out = { v, from, to, rr, ov, exits: {} };
for (const ex of ['fixed', 'half', 'be', 'half_be']) out.exits[ex] = { NQ: B2.st(B2.trades(bars, clk, sigs, ex, rr, 'NQ')), MNQ: B2.st(B2.trades(bars, clk, sigs, ex, rr, 'MNQ')) };
if (process.env.SAVE) fs.writeFileSync(process.env.SAVE, JSON.stringify({ out, trades: B2.trades(bars, clk, sigs, process.env.EXIT || 'fixed', rr, 'NQ') }));
console.log(JSON.stringify(out));
