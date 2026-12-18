// Backtest of nq_signal_prototype.js on Dukascopy Nasdaq-100 5m bars (2013 - Nov 2026).
// The indicator itself finds the signals (same code as on the chart); this file only simulates fills.
// Fills: entry at the NEXT candle's open + 1 tick slippage; stop = stop-market, filled at the stop (or the
// open if it gapped through) - 1 tick; target = limit at the target price; stop wins if one candle touches
// both; flat at the close of the last candle before the cash close (16:00 New York) - 1 tick.
// Costs: $4.50 round trip per NQ contract (commission + exchange fees), NQ = $20 per point, tick 0.25.
const L = require('./load.cjs');
const TICK = 0.25, PV = 20, COMM = 4.5;
const fmt = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false, weekday: 'short' });
function nyc(sec) { const p = Object.fromEntries(fmt.formatToParts(new Date(sec * 1000)).map((x) => [x.type, x.value])); return { date: `${p.year}-${p.month}-${p.day}`, min: (Number(p.hour) % 24) * 60 + Number(p.minute), wd: p.weekday, year: +p.year }; }

function signalsFor(t, bars, params, years) {
  const out = [];
  for (const Y of years) {
    const a = Date.UTC(Y, 0, 1) / 1000, warm = a - 45 * 86400, b = Date.UTC(Y + 1, 0, 1) / 1000;
    const lo = lowerBound(bars, warm), mid = lowerBound(bars, a), hi = lowerBound(bars, b);
    if (mid >= hi) continue;
    const chunk = bars.slice(lo, hi);
    const r = t.calc(chunk, { ...params, __audit: true, __now: 4e9 });
    for (const s of r._signals) if (s.time >= a) out.push({ ...s, gi: lo + s.i });
    out.checks = (out.checks || 0) + r._checks.filter((c) => bars[lo + c.i].time >= a).length;
  }
  return out;
}
function lowerBound(bars, t) { let l = 0, h = bars.length; while (l < h) { const m = (l + h) >> 1; if (bars[m].time < t) l = m + 1; else h = m; } return l; }

// Simulate one trade. Returns { r: {1,2,3}, pts: {1,2,3} } in R and points after costs, per target.
function simulate(bars, clk, s, closeMin = 960) {
  const d = s.dir, i0 = s.gi + 1;
  if (i0 >= bars.length || clk(i0).date !== clk(s.gi).date || clk(i0).min >= closeMin) return null;
  const entry = bars[i0].open + d * TICK;
  const risk = d * (entry - s.stop);
  const res = { r: {}, pts: {}, risk, entry, why: {} };
  for (const k of [1, 2, 3]) {
    const tp = entry + d * k * Math.max(risk, TICK);
    let exit = null, why = null;
    if (risk <= 0) { exit = bars[i0].open - d * TICK; why = 'gap'; }
    for (let j = i0; exit == null && j < bars.length; j++) {
      const b = bars[j], c = clk(j);
      if (c.date !== clk(s.gi).date || c.min >= closeMin) { const pb = bars[j - 1]; exit = pb.close - d * TICK; why = 'time'; break; }
      if (d > 0 ? b.low <= s.stop : b.high >= s.stop) { exit = (d > 0 ? Math.min(b.open, s.stop) : Math.max(b.open, s.stop)) - d * TICK; why = 'stop'; break; }
      if (d > 0 ? b.high >= tp : b.low <= tp) { exit = j > i0 && (d > 0 ? b.open > tp : b.open < tp) ? b.open : tp; why = 'target'; break; }
    }
    if (exit == null) { exit = bars[bars.length - 1].close; why = 'data end'; }
    const pts = d * (exit - entry) - COMM / PV;
    res.pts[k] = pts; res.r[k] = pts / Math.max(risk, TICK); res.why[k] = why;
  }
  return res;
}

function stats(trades, k = 2) {
  const n = trades.length; if (!n) return { n: 0 };
  const R = trades.map((x) => x.sim.r[k]), P = trades.map((x) => x.sim.pts[k] * PV);
  const wins = P.filter((x) => x > 0), losses = P.filter((x) => x <= 0);
  const mean = R.reduce((a, b) => a + b, 0) / n, sd = Math.sqrt(R.reduce((a, b) => a + (b - mean) ** 2, 0) / Math.max(1, n - 1));
  let eq = 0, peak = 0, dd = 0; for (const x of P) { eq += x; peak = Math.max(peak, eq); dd = Math.max(dd, peak - eq); }
  const gw = wins.reduce((a, b) => a + b, 0), gl = -losses.reduce((a, b) => a + b, 0);
  return { n, wins: wins.length, losses: losses.length, winPct: +(100 * wins.length / n).toFixed(1), avgWin: wins.length ? Math.round(gw / wins.length) : 0, avgLoss: losses.length ? -Math.round(gl / losses.length) : 0, pf: gl > 0 ? +(gw / gl).toFixed(2) : null, net: Math.round(eq), maxDD: Math.round(dd), avgR: +mean.toFixed(3), t: +(mean / (sd / Math.sqrt(n) || 1)).toFixed(2), avgRiskPts: +(trades.reduce((a, x) => a + x.sim.risk, 0) / n).toFixed(1) };
}
module.exports = { signalsFor, simulate, stats, nyc, lowerBound, TICK };
