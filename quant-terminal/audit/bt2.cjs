// V2 fills + exit models. Same fill rules as bt.cjs, plus partial / break-even exits.
const B = require('./bt.cjs');
const TICK = 0.25;
const COSTS = { NQ: { comm: 4.5 / 20, slip: 1 }, MNQ: { comm: 1.24 / 2, slip: 1 }, NQx2: { comm: 9 / 20, slip: 2 }, NONE: { comm: 0, slip: 0 } };
function sim2(bars, clk, s, exitModel, rr = 2, cost = 'NQ', closeMin = 960) {
  const d = s.dir, i0 = s.gi + 1, day0 = clk(s.gi).date, SL = TICK * COSTS[cost].slip;
  if (i0 >= bars.length || clk(i0).date !== day0 || clk(i0).min >= closeMin) return null;
  const entry = bars[i0].open + d * SL;
  const risk = d * (entry - s.stop);
  const half = /half/.test(exitModel), be = /be/.test(exitModel);
  const r1 = entry + d * risk, tgt = entry + d * rr * risk;
  let stop = s.stop, legs = [], openFrac = 1, exitI = null, why = null;
  if (risk <= 0) { legs.push([1, bars[i0].open - d * SL]); exitI = i0; why = 'gap'; }
  let beArm = false;
  for (let j = i0; exitI == null && j < bars.length; j++) {
    const b = bars[j], c = clk(j);
    if (c.date !== day0 || c.min >= closeMin) { legs.push([openFrac, bars[j - 1].close - d * SL]); exitI = j - 1; why = 'time'; break; }
    if (beArm) stop = entry;                                   // break-even active from the candle after 1R was reached
    if (d > 0 ? b.low <= stop : b.high >= stop) { legs.push([openFrac, (d > 0 ? Math.min(b.open, stop) : Math.max(b.open, stop)) - d * SL]); exitI = j; why = stop === entry ? 'BE' : 'stop'; break; }
    const hit = (lvl) => (d > 0 ? b.high >= lvl : b.low <= lvl);
    const fill = (lvl) => (j > i0 && (d > 0 ? b.open > lvl : b.open < lvl) ? b.open : lvl);
    if (half && openFrac === 1 && hit(r1)) { legs.push([0.5, fill(r1)]); openFrac = 0.5; }
    if (hit(tgt)) { legs.push([openFrac, fill(tgt)]); exitI = j; why = 'target'; break; }
    if (be && hit(r1)) beArm = true;
  }
  if (exitI == null) { legs.push([openFrac, bars[bars.length - 1].close]); exitI = bars.length - 1; why = 'data end'; }
  const gross = legs.reduce((a, [f, px]) => a + f * d * (px - entry), 0);
  const pts = gross - COSTS[cost].comm;
  return { r: pts / Math.max(risk, TICK), pts, risk, exitI, why, entry };
}
// Run signals through the fill model, one trade at a time.
function trades(bars, clk, sigs, exitModel, rr, cost) {
  const out = []; let busyTo = -1;
  for (const s of sigs) {
    if (s.gi + 1 <= busyTo) continue;
    const sim = sim2(bars, clk, s, exitModel, rr, cost);
    if (!sim) continue;
    busyTo = sim.exitI; out.push({ ...s, sim, year: clk(s.gi).year, min: clk(s.gi).min, date: clk(s.gi).date });
  }
  return out;
}
function st(tr) {
  const n = tr.length; if (!n) return { n: 0 };
  const R = tr.map((x) => x.sim.r), w = R.filter((x) => x > 0), l = R.filter((x) => x <= 0);
  const mean = R.reduce((a, b) => a + b, 0) / n, sd = Math.sqrt(R.reduce((a, b) => a + (b - mean) ** 2, 0) / Math.max(1, n - 1));
  let eq = 0, pk = 0, dd = 0, run = 0, maxRun = 0; for (const r of R) { eq += r; pk = Math.max(pk, eq); dd = Math.max(dd, pk - eq); run = r <= 0 ? run + 1 : 0; maxRun = Math.max(maxRun, run); }
  const gw = w.reduce((a, b) => a + b, 0), gl = -l.reduce((a, b) => a + b, 0);
  const years = new Set(tr.map((x) => x.year)).size;
  // daily R series for Sharpe (trading days with trades only would overstate; use all days in range)
  const byDay = {}; for (const x of tr) byDay[x.date] = (byDay[x.date] || 0) + x.sim.r;
  const yrs = [...new Set(tr.map((x) => x.year))]; const nDays = Math.max(1, Math.round((Math.max(...yrs) - Math.min(...yrs) + 1) * 252));
  const dv = Object.values(byDay); const dm = dv.reduce((a, b) => a + b, 0) / nDays; const dsd = Math.sqrt((dv.reduce((a, b) => a + (b - dm) ** 2, 0) + (nDays - dv.length) * dm * dm) / nDays);
  return { n, perYr: +(n / Math.max(1, years)).toFixed(1), win: +(100 * w.length / n).toFixed(1), avgWinR: w.length ? +(gw / w.length).toFixed(2) : 0, avgLossR: l.length ? +(-gl / l.length).toFixed(2) : 0, rr: l.length && w.length ? +((gw / w.length) / (gl / l.length)).toFixed(2) : null, expR: +mean.toFixed(3), t: +(mean / (sd / Math.sqrt(n) || 1)).toFixed(2), pf: gl > 0 ? +(gw / gl).toFixed(2) : null, maxDDR: +dd.toFixed(1), maxLossRun: maxRun, sharpe: dsd > 0 ? +((dm / dsd) * Math.sqrt(252)).toFixed(2) : null, totalR: +eq.toFixed(1), avgRiskPts: +(tr.reduce((a, x) => a + x.sim.risk, 0) / n).toFixed(1) };
}
module.exports = { sim2, trades, st, COSTS };
