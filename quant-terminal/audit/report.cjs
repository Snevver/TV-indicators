const fs = require('fs'), B = require('./bt.cjs');
const P = { dev: [2013, 2019], oos: [2020, 2022], final: [2023, 2026], all: [2013, 2026] };
const only = process.argv[2] ? process.argv[2].split(',') : Object.keys(P);
const rows = [];
for (const f of fs.readdirSync('results').filter((f) => f.endsWith('.json') && !f.startsWith('detail_')).sort((a, b) => parseInt(a.slice(1)) - parseInt(b.slice(1)))) {
  const d = JSON.parse(fs.readFileSync('results/' + f));
  const row = { v: d.name };
  for (const per of only) {
    const [a, b] = P[per]; const tr = d.trades.filter((x) => x.year >= a && x.year <= b);
    const s = B.stats(tr, 2), r1 = B.stats(tr, 1), r3 = B.stats(tr, 3);
    const rr = d.rand.filter((x) => x.year >= a && x.year <= b).map((x) => x.r[2]);
    const rm = rr.length ? rr.reduce((x, y) => x + y, 0) / rr.length : null;
    row[per] = `n${s.n} ${s.n ? `win${s.winPct}% R2 ${s.avgR} (t${s.t}) R1 ${r1.avgR} R3 ${r3.avgR} rand ${rm == null ? '-' : rm.toFixed(3)} net$${s.net}` : ''}`;
  }
  rows.push(row);
}
for (const r of rows) { console.log(r.v); for (const k of only) console.log('   ', k.padEnd(5), r[k]); }
