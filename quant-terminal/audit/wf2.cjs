// Walk-forward of the V2 selection rules (expanding window), 2016-2022. Uses single-model yearly results
// (fixed 2R, NQ costs) from v2/grid_2013_2022.jsonl; combining models ignores the one-trade-at-a-time rule.
const rows = require('fs').readFileSync('v2/grid_2013_2022.jsonl', 'utf8').trim().split('\n').map(JSON.parse);
const agg = (r, y0, y1) => { let n = 0, s = 0, q = 0; for (let y = y0; y <= y1; y++) { const b = r.byYear[y]; if (b) { n += b.n; s += b.s; q += b.q; } } const m = n ? s / n : 0; const sd = n > 1 ? Math.sqrt((q - n * m * m) / (n - 1)) : 1; return { n, m, t: n > 1 ? m / (sd / Math.sqrt(n)) : 0, s }; };
const out = { B: [], C: [] };
for (let Y = 2016; Y <= 2022; Y++) {
  const best = {};
  for (const r of rows) { const a = agg(r, 2013, Y - 1); if (a.n < 30) continue; if (!best[r.model] || a.t > best[r.model].a.t) best[r.model] = { r, a }; }
  const B = Object.values(best).filter((x) => x.a.m > 0 && x.a.t >= 1), C = Object.values(best).filter((x) => x.a.m > 0);
  for (const [k, set] of [['B', B], ['C', C]]) {
    const yr = set.map((x) => agg(x.r, Y, Y)); const n = yr.reduce((a, b) => a + b.n, 0), s = yr.reduce((a, b) => a + b.s, 0);
    out[k].push({ Y, models: set.map((x) => `${x.r.model}(${({ 'Must agree': 'agree', 'Must not be against': 'notAgainst', Ignore: 'ignore' })[x.r.h1]}/${x.r.stop})`).join(' '), n, expR: n ? +(s / n).toFixed(3) : null, totalR: +s.toFixed(1) });
  }
}
for (const k of ['B', 'C']) { console.log(k); let N = 0, S = 0; for (const x of out[k]) { console.log(' ', x.Y, String(x.n).padStart(5), 'trades', String(x.expR).padStart(7), 'R/trade', String(x.totalR).padStart(7), 'R  ', x.models); N += x.n; S += x.totalR; } console.log('  all WF years:', N, 'trades', (S / N).toFixed(3), 'R/trade', S.toFixed(1), 'R'); }
require('fs').writeFileSync('v2/walkforward.json', JSON.stringify(out, null, 1));
