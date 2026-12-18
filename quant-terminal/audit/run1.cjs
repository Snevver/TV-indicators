const [mod, win, tf] = process.argv.slice(2);
const h = require('./harness.cjs'); // uses module from argv[2]
const W = { mar: [Date.UTC(2026, 1, 23), Date.UTC(2026, 2, 21)], nov: [Date.UTC(2026, 9, 19), Date.UTC(2026, 10, 14)] };
const m15 = h.make15m(W[win][0], W[win][1], 99);
const bars = tf === '15m' ? m15 : h.resample(m15, tf === '1h' ? 3600 : 14400);
const htf = tf === '4h' ? '1D (futures day)' : tf === '1h' ? '4h' : '1h';
const every = 1;
const t0 = Date.now();
const r = h.prefixTest(`${win} ${tf}`, bars, { ...h.def, htf }, every);
if (tf === '15m') { const t = require(mod); r.session = h.sessionCheck(bars, t.calc(bars, h.def)); }
r.secs = (Date.now() - t0) / 1000;
console.log(JSON.stringify(r));
