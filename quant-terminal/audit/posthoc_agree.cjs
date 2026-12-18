// POST-HOC (seen after the final test): Balanced with "1H must agree" instead of "not against". Not a selection input.
const L = require('./load.cjs'), B = require('./bt.cjs'), B2 = require('./bt2.cjs');
const t = L.loadModule('../nq_signal_prototype_v2.js'); const bars = L.loadNDX(L.DATA); const def = L.defaults(t);
const clk = (i) => B.nyc(bars[i].time); const ys=[]; for (let y=2013;y<=2026;y++) ys.push(y);
const s = B.signalsFor(t, bars, { ...def, variation: 'Custom', models: { sweep: { h1: 'Must agree', stop: 'ATR' } }, m15Mode: 'Ignore' }, ys);
const tr = B2.trades(bars, clk, s, 'fixed', 2, 'NQ');
for (const [a,b] of [[2013,2022],[2023,2026],[2013,2026]]) console.log(a,b, JSON.stringify(B2.st(tr.filter(x=>x.year>=a&&x.year<=b))));
