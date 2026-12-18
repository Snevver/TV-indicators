// Full metrics for one variant: node detail.cjs V5_V3_max_risk_6ATR
const fs = require('fs'), L = require('./load.cjs'), B = require('./bt.cjs');
const d = JSON.parse(fs.readFileSync(`results/${process.argv[2]}.json`));
const bars = L.loadNDX(L.DATA);
// daily (futures day, 18:00 NY) closes and ranges for market-condition labels, known BEFORE the signal day
const fday = (t) => B.nyc(t + 6 * 3600).date;
const days = []; let cur = null;
for (const b of bars) { const k = fday(b.time); if (!cur || cur.k !== k) { cur = { k, h: b.high, l: b.low, c: b.close }; days.push(cur); } else { cur.h = Math.max(cur.h, b.high); cur.l = Math.min(cur.l, b.low); cur.c = b.close; } }
const idx = new Map(days.map((x, i) => [x.k, i]));
const cond = (t) => {
  const i = idx.get(fday(t)); if (i == null || i < 51) return { trend: '?', vol: '?' };
  const prev = days.slice(i - 50, i), sma = prev.reduce((a, x) => a + x.c, 0) / 50;
  const rng = days.slice(i - 20, i).map((x) => x.h - x.l).sort((a, b) => a - b), med = rng[10];
  return { trend: days[i - 1].c > sma ? 'uptrend (above 50d avg)' : 'downtrend (below 50d avg)', vol: days[i - 1].h - days[i - 1].l > med ? 'busy day before' : 'quiet day before' };
};
const per = { 'dev 2013-19': [2013, 2019], 'OOS 2020-22': [2020, 2022], 'final 2023-26': [2023, 2026], 'all 2013-26': [2013, 2026] };
const out = { variant: d.name, params: d.params, periods: {}, splits: {}, years: {}, trades: [] };
for (const [k, [a, b]] of Object.entries(per)) { const tr = d.trades.filter((x) => x.year >= a && x.year <= b); out.periods[k] = { t2R: B.stats(tr, 2), t1R: B.stats(tr, 1), t3R: B.stats(tr, 3) }; }
const all = d.trades;
const by = (name, f) => { const g = {}; for (const x of all) { const key = f(x); (g[key] = g[key] || []).push(x); } out.splits[name] = Object.fromEntries(Object.entries(g).map(([k, v]) => [k, B.stats(v, 2)])); };
by('direction', (x) => (x.dir > 0 ? 'long' : 'short'));
by('grade', (x) => x.grade);
by('trend', (x) => cond(x.time).trend);
by('volatility', (x) => cond(x.time).vol);
by('1H bias at signal', (x) => x.h1);
by('time of day (NY)', (x) => (x.min < 630 ? '09:30-10:30' : x.min < 720 ? '10:30-12:00' : x.min < 840 ? '12:00-14:00' : '14:00-15:30'));
by('swept level', (x) => x.sweep);
by('exit (2R)', (x) => x.sim.why[2]);
for (const x of all) { out.years[x.year] = out.years[x.year] || []; out.years[x.year].push(x); }
out.years = Object.fromEntries(Object.entries(out.years).map(([k, v]) => [k, B.stats(v, 2)]));
out.trades = all.map((x) => ({ date: B.nyc(x.time).date, ny: `${String(Math.floor(x.min / 60)).padStart(2, '0')}:${String(x.min % 60).padStart(2, '0')}`, dir: x.dir > 0 ? 'BUY' : 'SELL', grade: x.grade, score: x.score, trigger: x.trigger, riskPts: +x.sim.risk.toFixed(2), r2: +x.sim.r[2].toFixed(2), exit: x.sim.why[2], usd2R: Math.round(x.sim.pts[2] * 20) }));
fs.writeFileSync(`results/detail_${d.name}.json`, JSON.stringify(out, null, 1));
const show = (s) => `n ${s.n}, W/L ${s.wins}/${s.losses}, win ${s.winPct}%, avg win $${s.avgWin}, avg loss $${s.avgLoss}, PF ${s.pf}, maxDD $${s.maxDD}, avg ${s.avgR}R (t ${s.t}), net $${s.net}, avg risk ${s.avgRiskPts} pts`;
for (const [k, v] of Object.entries(out.periods)) console.log(k.padEnd(14), show(v.t2R), '| 1R', v.t1R.avgR, '3R', v.t3R.avgR);
for (const [k, v] of Object.entries(out.splits)) { console.log('--', k); for (const [a, s] of Object.entries(v)) console.log('   ', String(a).padEnd(26), show(s)); }
console.log('-- years'); for (const [k, s] of Object.entries(out.years)) console.log('   ', k, `n ${s.n} avg ${s.avgR}R net $${s.net}`);
