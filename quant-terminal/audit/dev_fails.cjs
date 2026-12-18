const L = require('./load.cjs'), B = require('./bt.cjs');
const t = L.loadModule('../nq_signal_prototype.js'); const bars = L.loadNDX(L.DATA); const def = L.defaults(t);
const V = JSON.parse(process.argv[2] || '{}');
const c = {}, combos = {}; let n = 0, sig = 0;
for (const Y of [2013, 2014, 2015, 2016, 2017, 2018, 2019]) {
  const a = Date.UTC(Y, 0, 1) / 1000, lo = B.lowerBound(bars, a - 45 * 86400), hi = B.lowerBound(bars, Date.UTC(Y + 1, 0, 1) / 1000);
  const r = t.calc(bars.slice(lo, hi), { ...def, ...V, __audit: true, __now: 4e9 });
  for (const k of r._checks) { if (bars[lo + k.i].time < a) continue; n++; const f = k.fail.map((x) => x.replace(/[\d.]+/g, '#')); for (const x of f) c[x] = (c[x] || 0) + 1; const key = f.join(' | ') || 'PASS'; combos[key] = (combos[key] || 0) + 1; }
}
console.log(JSON.stringify(V), 'setups', n); console.log(c); console.log(Object.entries(combos).sort((a, b) => b[1] - a[1]).slice(0, 12));
