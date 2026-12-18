// node abl.cjs <variantName...>  -> results/<name>.json (trades with sims, all years 2013-2026)
const fs = require('fs'), L = require('./load.cjs'), B = require('./bt.cjs'), VAR = require('./variants.cjs');
const t = L.loadModule('../nq_signal_prototype.js'); const bars = L.loadNDX(L.DATA); const def = L.defaults(t);
const cache = new Map(); const clk = (i) => { let c = cache.get(i); if (!c) { c = B.nyc(bars[i].time); cache.set(i, c); } return c; };
fs.mkdirSync('results', { recursive: true });
const YEARS = Array.from({ length: 14 }, (_, k) => 2013 + k);
for (const name of process.argv.slice(2)) {
  const sigs = B.signalsFor(t, bars, { ...def, ...VAR[name] }, YEARS);
  const trades = [];
  for (const s of sigs) { const sim = B.simulate(bars, clk, s); if (sim) trades.push({ ...s, sim, year: clk(s.gi).year, min: clk(s.gi).min }); }
  // random-timing baseline: same direction and stop distance (in ATR), random cash-session candle of the same year, 20 copies
  let seed = 12345; const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const rand = [];
  for (const tr of trades) for (let c = 0; c < 20; c++) {
    const a = B.lowerBound(bars, Date.UTC(tr.year, 0, 1) / 1000), b = B.lowerBound(bars, Date.UTC(tr.year + 1, 0, 1) / 1000);
    for (let tries = 0; tries < 50; tries++) {
      const gi = a + 20 + Math.floor(rnd() * (b - a - 40)); const c2 = clk(gi);
      if (c2.min < 570 || c2.min > 930) continue;
      let atr = 0; for (let k = gi - 13; k <= gi; k++) atr += bars[k].high - bars[k].low; atr /= 14; // simple ATR for scaling
      const risk = tr.risk / tr.atr * atr; const stop = bars[gi].close - tr.dir * risk;
      const sim = B.simulate(bars, clk, { gi, dir: tr.dir, stop });
      if (sim) { rand.push({ year: tr.year, sim }); break; }
    }
  }
  fs.writeFileSync(`results/${name}.json`, JSON.stringify({ name, params: VAR[name], trades, rand: rand.map((x) => ({ year: x.year, r: x.sim.r })) }));
  console.log(name, trades.length);
}
