// Full metrics for the three V2 variations, 2013-Nov 2026, each with its dev-chosen exit model.
const fs = require('fs'), L = require('./load.cjs'), B = require('./bt.cjs'), B2 = require('./bt2.cjs');
const t = L.loadModule('../nq_signal_prototype_v2.js'); const bars = L.loadNDX(L.DATA); const def = L.defaults(t);
const cache = new Map(); const clk = (i) => { let c = cache.get(i); if (!c) { c = B.nyc(bars[i].time); cache.set(i, c); } return c; };
const VAR = {
  Conservative: [{ sweep: { h1: 'Must not be against', stop: 'Structure' } }, 'be'],
  Balanced: [{ sweep: { h1: 'Must not be against', stop: 'ATR' } }, 'fixed'],
  Aggressive: [{ sweep: { h1: 'Must not be against', stop: 'ATR' }, orb: { h1: 'Must agree', stop: 'Structure' }, level: { h1: 'Ignore', stop: 'ATR' }, vwapR: { h1: 'Must not be against', stop: 'Structure' } }, 'fixed'],
};
// market condition labels from the futures day before the signal
const fday = (tm) => B.nyc(tm + 6 * 3600).date; const days = []; let cur = null;
for (const b of bars) { const k = fday(b.time); if (!cur || cur.k !== k) { cur = { k, h: b.high, l: b.low, c: b.close }; days.push(cur); } else { cur.h = Math.max(cur.h, b.high); cur.l = Math.min(cur.l, b.low); cur.c = b.close; } }
const idx = new Map(days.map((x, i) => [x.k, i]));
const cond = (tm) => { const i = idx.get(fday(tm)); if (i == null || i < 51) return { trend: '?', vol: '?' }; const sma = days.slice(i - 50, i).reduce((a, x) => a + x.c, 0) / 50; const rr = days.slice(i - 20, i).map((x) => (x.h - x.l) / x.c).sort((a, b) => a - b); const r20 = days.slice(i - 20, i); const chg = Math.abs(r20[19].c - r20[0].c) / r20.reduce((a, x) => a + (x.h - x.l), 0); return { trend: days[i - 1].c > sma ? 'above 50d avg' : 'below 50d avg', vol: (days[i - 1].h - days[i - 1].l) / days[i - 1].c > rr[10] ? 'high vol (busy prior day)' : 'low vol (quiet prior day)', regime: chg > 0.25 ? 'trending 20d' : 'ranging 20d' }; };
const years = []; for (let y = 2013; y <= 2026; y++) years.push(y);
const out = {};
for (const [v, [models, ex]] of Object.entries(VAR)) {
  const sigs = B.signalsFor(t, bars, { ...def, variation: 'Custom', models, m15Mode: 'Ignore' }, years);
  const tr = B2.trades(bars, clk, sigs, ex, 2, 'NQ');
  const per = (a, b, cost = 'NQ') => B2.st((cost === 'NQ' ? tr : B2.trades(bars, clk, sigs, ex, 2, cost)).filter((x) => x.year >= a && x.year <= b));
  const o = { exit: ex, periods: { 'dev 2013-18': per(2013, 2018), 'validation 2019-22': per(2019, 2022), 'test 2023-26': per(2023, 2026), 'all 2013-26': per(2013, 2026) }, costs: { 'MNQ costs': per(2013, 2026, 'MNQ'), '2x NQ costs': per(2013, 2026, 'NQx2'), 'no costs': per(2013, 2026, 'NONE') }, years: {}, splits: {} };
  for (const y of years) o.years[y] = B2.st(tr.filter((x) => x.year === y));
  const by = (name, f) => { const g = {}; for (const x of tr) (g[f(x)] = g[f(x)] || []).push(x); o.splits[name] = Object.fromEntries(Object.entries(g).map(([k, a]) => [k, B2.st(a)])); };
  by('direction', (x) => (x.dir > 0 ? 'long' : 'short'));
  by('model', (x) => x.model);
  by('trend', (x) => cond(x.time).trend);
  by('volatility', (x) => cond(x.time).vol);
  by('trending vs ranging', (x) => cond(x.time).regime);
  by('time (NY)', (x) => (x.min < 630 ? '09:35-10:30' : x.min < 720 ? '10:30-12:00' : x.min < 840 ? '12:00-14:00' : '14:00-15:30'));
  by('exit', (x) => x.sim.why);
  o.trades = tr.map((x) => ({ date: x.date, min: x.min, dir: x.dir, model: x.model, why: x.why, signalClose: x.entry, stop: x.stop, fillEntry: +x.sim.entry.toFixed(2), riskPts: +x.sim.risk.toFixed(2), r: +x.sim.r.toFixed(3), exit: x.sim.why }));
  out[v] = o;
}
fs.writeFileSync('v2/detail.json', JSON.stringify(out, null, 1));
const f = (s) => s.n ? `n ${s.n} (${s.perYr}/yr) win ${s.win}% avgW ${s.avgWinR}R avgL ${s.avgLossR}R rr ${s.rr} exp ${s.expR}R t ${s.t} PF ${s.pf} DD ${s.maxDDR}R maxLossRun ${s.maxLossRun} Sharpe ${s.sharpe} risk ${s.avgRiskPts}pt` : 'n 0';
for (const [v, o] of Object.entries(out)) { console.log('=====', v, 'exit', o.exit); for (const [k, s] of Object.entries({ ...o.periods, ...o.costs })) console.log(' ', k.padEnd(20), f(s)); console.log('  years:', Object.entries(o.years).map(([y, s]) => `${y}:${s.n ? s.expR : '-'}(${s.n})`).join(' ')); for (const [k, g] of Object.entries(o.splits)) { console.log('  --', k); for (const [a, s] of Object.entries(g)) console.log('    ', String(a).padEnd(26), f(s)); } }
