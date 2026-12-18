// Repaint / prefix test for nq_signal_prototype_v2.js (V2; adapted from sigtest.cjs).
// node sigtest.cjs <window> <tf> <paramset>
//   window: mar25 (US DST 9 Mar, EU 30 Mar: 3 mismatch weeks) | oct25 (EU 26 Oct, US 2 Nov) | cme (synthetic CME hours,
//           daily 17:00-18:00 halt + weekends, Mar 2026 US DST) ; tf: 5m | 15m | 1h | 4h
// The indicator is re-run on EVERY prefix of the data, with the prefix's last candle treated as still FORMING
// (like live). Everything it showed about closed candles must be identical in the full run:
//   BUY/SELL markers (time + text), signal entry / stop / 1R / target / model / reason, plan lines (finished ones
//   keep their end), and the dashboard reading of the last closed candle. A signal must first appear in the
//   prefix whose last CLOSED candle is the signal candle (not earlier = no look-ahead, not later = no backdating).
const L = require('./load.cjs');
// CME-hours synthetic generator, copied from harness.cjs (which needs the toolkit module as argv)
const fmt = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', weekday: 'short', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
const ny = (sec) => { const p = Object.fromEntries(fmt.formatToParts(new Date(sec * 1000)).map((x) => [x.type, x.value])); return { wd: p.weekday, date: `${p.year}-${p.month}-${p.day}`, min: (Number(p.hour) % 24) * 60 + Number(p.minute) }; };
// CME NQ hours: Sun 18:00 - Fri 17:00 New York, daily halt 17:00-18:00.
const trading = (sec) => { const c = ny(sec); if (c.wd === 'Sat') return false; if (c.wd === 'Sun' && c.min < 1080) return false; if (c.wd === 'Fri' && c.min >= 1020) return false; return !(c.min >= 1020 && c.min < 1080); };
function make15m(startUTC, endUTC, seed) {
  let s = seed; const rnd = () => { s = (s * 16807) % 2147483647; return s / 2147483647; };
  const out = []; let px = 21000;
  for (let tt = Math.floor(startUTC / 1000); tt < endUTC / 1000; tt += 900) {
    if (!trading(tt)) continue;
    const c = ny(tt), cash = c.min >= 570 && c.min < 960;
    const o = px + (rnd() - 0.5) * 3; px = o + Math.sin(out.length / 90) * 2 + (rnd() - 0.5) * (cash ? 45 : 18);
    out.push({ time: tt, open: o, high: Math.max(o, px) + rnd() * (cash ? 14 : 5), low: Math.min(o, px) - rnd() * (cash ? 14 : 5), close: px, volume: (cash ? 3000 : 600) * (0.5 + rnd()) });
  }
  return out;
}
const H = { make15m };
const t = L.loadModule('../nq_signal_prototype_v2.js');
const [win, tf, ps] = process.argv.slice(2);
const SEC = { '5m': 300, '15m': 900, '1h': 3600, '4h': 14400 }[tf];
const allOn = Object.fromEntries(['sweep','choch','level','vwapR','fvg','orb','orbR','bos','ema','vwapB'].map((m,k)=>[m,{h1:k%3===0?'Ignore':k%3===1?'Must not be against':'Must agree',stop:k%2?'ATR':'Structure'}]));
const PS = {
  balanced: { variation: 'Balanced' },
  conservative: { variation: 'Conservative' },
  aggressive: { variation: 'Aggressive' },
  all_models_be: { variation: 'Custom', models: allOn, m15Mode: 'Must not be against', exitModel: 'Half at 1R + break-even', cooldown: 0, firstSignal: 0, lastSignal: 2359, maxRiskATR: 50 },
}[ps];
let bars;
if (win === 'cme') {
  // synthetic 5m bars on real CME hours (harness.make15m logic at 5m)
  const m = H.make15m(Date.UTC(2026, 1, 23), Date.UTC(2026, 2, 21), 7); // 15m, CME hours, DST 8 Mar
  bars = [];
  for (const b of m) for (let k = 0; k < 3; k++) { const o = k === 0 ? b.open : bars[bars.length - 1].close; const c = k === 2 ? b.close : o + (b.close - b.open) / 3 + (Math.sin(b.time + k) * 6); bars.push({ time: b.time + k * 300, open: o, high: Math.max(o, c) + Math.abs(Math.cos(b.time * (k + 1))) * 4, low: Math.min(o, c) - Math.abs(Math.sin(b.time * (k + 2))) * 4, close: c, volume: b.volume / 3 }); }
} else {
  const all = L.loadNDX(L.DATA);
  const W = { mar25: [Date.UTC(2025, 1, 24), Date.UTC(2025, 3, 5)], oct25: [Date.UTC(2025, 9, 13), Date.UTC(2025, 10, 15)] }[win];
  bars = all.filter((b) => b.time >= W[0] / 1000 && b.time < W[1] / 1000);
}
if (SEC > 300) bars = L.resample(bars, SEC);
const step = SEC;
const params = { ...L.defaults(t), ...PS, showLevels: 1e6, __audit: true };
const full = t.calc(bars, { ...params, __now: bars[bars.length - 1].time + step + 1 }); // everything closed
const issues = {}; const add = (k, ex) => { issues[k] = issues[k] || { n: 0, ex: [] }; issues[k].n++; if (issues[k].ex.length < 3) issues[k].ex.push(ex); };
const mk = (m) => `${m.time}|${m.text}`;
const fullM = new Set(full.markers.filter((m) => !/\?/.test(m.text)).map(mk));
const sk = (s) => `${s.time}|${s.dir}`;
const fullS = new Map(full._signals.map((s) => [sk(s), s]));
const firstSeen = new Map();
const segKey = (g) => `${g.from}|${g.price.toFixed(6)}|${g.color}`;
const fullG = new Map(full.segments.map((g) => [segKey(g), g]));
let runs = 0, statesChecked = 0, previews = 0;
const start = Math.min(300, Math.floor(bars.length / 3));
const t0 = Date.now();
for (let k = start; k <= bars.length; k++) {
  runs++;
  const pre = bars.slice(0, k);
  const r = t.calc(pre, { ...params, __now: pre[k - 1].time + step / 2, __stateFrom: k - 2 }); // last candle forming
  const lastClosed = k - 2;
  for (const m of r.markers) {
    if (/\?/.test(m.text)) { previews++; if (m.time !== pre[k - 1].time) add('preview not on forming candle', [k, m.time]); continue; }
    if (!fullM.has(mk(m))) add('signal marker disappeared/changed', [k, m.time, m.text]);
  }
  for (const s of r._signals) {
    if (s.i > lastClosed) add('signal on forming candle', [k, s.time]);
    const f = fullS.get(sk(s));
    if (!f) { add('signal disappeared', [k, s.time, s.dir]); continue; }
    for (const key of ['entry', 'stop', 'risk', 'r1', 'target', 'model', 'why']) if (f[key] !== s[key]) add(`signal ${key} changed`, [k, s.time, s[key], f[key]]);
    if (s.end != null && (f.end !== s.end || f.endWhy !== s.endWhy)) add('finished plan changed', [k, s.time, s.endWhy, f.endWhy]);
    if (!firstSeen.has(sk(s))) firstSeen.set(sk(s), pre[lastClosed].time);
  }
  for (const g of r.segments) {
    const f = fullG.get(segKey(g));
    if (!f) { add('plan line disappeared', [k, g.from, g.price]); continue; }
    if (g.to !== pre[k - 1].time && f.to !== g.to) add('finished plan line changed end', [k, g.from, g.to, f.to]);
  }
  if (lastClosed >= 0) { statesChecked++; if (r._states[lastClosed] !== full._states[lastClosed]) add('dashboard reading changed', [k, lastClosed, r._states[lastClosed], full._states[lastClosed]]); }
}
for (const s of full._signals) {
  const si = bars.findIndex((b) => b.time === s.time);
  if (si < start || si === bars.length - 1) continue; // the data's final candle is never 'closed' in any prefix (each prefix's last candle is forming)
  const fs2 = firstSeen.get(sk(s));
  if (fs2 == null) add('signal never seen live', [s.time]);
  else if (fs2 !== s.time) add('signal first appeared at a different candle (backdated/early)', [s.time, fs2]);
}
const byGrade = {}; full._signals.forEach((s) => { const key = `${s.dir > 0 ? 'BUY' : 'SELL'} ${s.model}`; byGrade[key] = (byGrade[key] || 0) + 1; });
console.log(JSON.stringify({ window: win, tf, params: ps, bars: bars.length, runs, signals: full._signals.length, byGrade, planLines: full.segments.length, statesChecked, previewMarkersSeen: previews, issues, secs: (Date.now() - t0) / 1000 }));
