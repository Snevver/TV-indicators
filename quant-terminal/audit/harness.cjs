// Audit harness for nq_toolkit.js. Usage: node harness.cjs <module.cjs>
const t = require(process.argv[2]);
const H = t.__h;
const def = { ...Object.fromEntries(t.inputs.map((x) => [x.key, x.default])), fvgKeepFilled: 'On', fvgMaxHistory: 1e9 };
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
const resample = (bars, sec) => { const out = []; let cur = null; for (const b of bars) { const k = Math.floor(b.time / sec) * sec; if (!cur || cur.time !== k) { cur = { ...b, time: k }; out.push(cur); } else { cur.high = Math.max(cur.high, b.high); cur.low = Math.min(cur.low, b.low); cur.close = b.close; cur.volume += b.volume; } } return out; };

const COLOR_STATE = { 'rgba(38,166,154,0.18)': 'FRESH', 'rgba(239,83,80,0.18)': 'FRESH', 'rgba(38,166,154,0.09)': 'PARTIAL', 'rgba(239,83,80,0.09)': 'PARTIAL', 'rgba(38,166,154,0.05)': 'ENDED', 'rgba(239,83,80,0.05)': 'ENDED', 'rgba(150,150,150,0.07)': 'INVALIDATED' };
const RANK = { FRESH: 0, PARTIAL: 1, ENDED: 2, INVALIDATED: 2 };
const LINES = ['vwap', 'ema9', 'ema21', 'pdh', 'pdl', 'orh', 'orl', 'psh', 'psl', 'up1', 'lo1'];

function prefixTest(name, bars, params, every) {
  const full = t.calc(bars, params);
  const mk = (m) => `${m.time}|${m.text}|${m.position}`;
  const fullM = new Map(); full.markers.forEach((m) => fullM.set(mk(m), (fullM.get(mk(m)) || 0) + 1));
  const bkey = (b) => `${b.from}|${b.top.toFixed(5)}|${b.bottom.toFixed(5)}`;
  const fullB = new Map(full.boxes.map((b) => [bkey(b), b]));
  const segKey = (g) => `${g.from}|${g.price.toFixed(5)}|${g.color}`;
  const fullS = new Map(full.segments.map((g) => [segKey(g), g]));
  const issues = {}; const add = (k, ex) => { issues[k] = issues[k] || { n: 0, ex: [] }; issues[k].n++; if (issues[k].ex.length < 3) issues[k].ex.push(ex); };
  const byType = {};
  let runs = 0;
  for (let k = 60; k <= bars.length; k += every) {
    runs++;
    const r = t.calc(bars.slice(0, k), params);
    const lastT = bars[k - 1].time;
    for (const m of r.markers) {
      const type = m.text.startsWith('sweep') ? m.text : m.text; byType[type] = (byType[type] || 0) + 1;
      if (!fullM.has(mk(m))) add(`marker disappeared: ${type}`, [k, m.time]);
    }
    for (const b of r.boxes) {
      const f = fullB.get(bkey(b));
      const st = COLOR_STATE[b.color] || '?';
      byType[`FVG ${st}`] = (byType[`FVG ${st}`] || 0) + 1;
      if (!f) { add('FVG zone disappeared', [k, b.from, st]); continue; }
      const fst = COLOR_STATE[f.color];
      if (RANK[fst] < RANK[st]) add('FVG state went backwards', [k, b.from, st, '->', fst]);
      if (st === 'ENDED' || st === 'INVALIDATED') { if (f.to !== b.to || fst !== st) add('ended FVG changed later', [k, b.from, st, fst, b.to, f.to]); }
      else if (b.to !== lastT) add('open FVG not extended to last bar', [k, b.from]);
    }
    for (const g of r.segments) {
      const f = fullS.get(segKey(g));
      byType[`segment ${g.color.startsWith('rgba') ? 'EQ' : 'BOS/CHoCH'}`] = (byType[`segment ${g.color.startsWith('rgba') ? 'EQ' : 'BOS/CHoCH'}`] || 0) + 1;
      if (!f) { add(`segment disappeared: ${g.color.startsWith('rgba') ? 'EQ' : 'BOS/CHoCH'}`, [k, g.from, g.price]); continue; }
      if (g.to !== lastT && f.to !== g.to) add('finished segment changed end', [k, g.from, g.to, f.to]);
    }
    // closed-bar line values must match the full run (last bar of the prefix excluded: could be live in real use)
    for (const key of LINES) for (let i = 0; i < k - 1; i++) {
      const a = r[key][i], b = full[key][i];
      if (!(a == null && b == null) && !(a != null && b != null && Math.abs(a - b) < 1e-9)) { add(`line value changed: ${key}`, [k, i, a, b]); break; }
    }
  }
  // duplicates on one candle
  const perCandle = {}; full.markers.filter((m) => m.text.startsWith('sweep')).forEach((m) => { const key = `${m.time}|${m.position}`; (perCandle[key] = perCandle[key] || []).push(m.text); });
  const dup = Object.entries(perCandle).filter(([, v]) => v.length > 1);
  return { name, bars: bars.length, runs, issues, byType, sweepCandlesWithMultipleMarkers: dup.length, dupExamples: dup.slice(0, 3) };
}

// brute-force session checks
function sessionCheck(bars, res) {
  let bad = { pdh: 0, psh: 0, or: 0 }, checked = { pdh: 0, psh: 0, or: 0 };
  const c = bars.map((b) => ny(b.time));
  // futures day key: date of (time + 6h) in NY
  const fday = bars.map((b) => ny(b.time + 6 * 3600).date);
  const dayHi = {}, dayLo = {};
  bars.forEach((b, i) => { dayHi[fday[i]] = Math.max(dayHi[fday[i]] ?? -Infinity, b.high); dayLo[fday[i]] = Math.min(dayLo[fday[i]] ?? Infinity, b.low); });
  const days = Object.keys(dayHi);
  for (let i = 1; i < bars.length; i++) {
    if (fday[i] === fday[i - 1] || res.pdh[i + 1] == null) continue;
    const prev = days[days.indexOf(fday[i]) - 1]; if (!prev) continue;
    checked.pdh++; if (Math.abs(res.pdh[i + 1] - dayHi[prev]) > 1e-9 || Math.abs(res.pdl[i + 1] - dayLo[prev]) > 1e-9) bad.pdh++;
  }
  const cashHi = {}, cashLo = {}, orHi = {}, orLo = {};
  bars.forEach((b, i) => { const x = c[i]; if (x.min >= 570 && x.min < 960) { cashHi[x.date] = Math.max(cashHi[x.date] ?? -Infinity, b.high); cashLo[x.date] = Math.min(cashLo[x.date] ?? Infinity, b.low); } if (x.min >= 570 && x.min < 585) { orHi[x.date] = Math.max(orHi[x.date] ?? -Infinity, b.high); orLo[x.date] = Math.min(orLo[x.date] ?? Infinity, b.low); } });
  for (let i = 1; i < bars.length - 1; i++) {
    const x = c[i];
    if (x.min === 600 && orHi[x.date] != null) { checked.or++; if (res.orh[i] !== orHi[x.date] || res.orl[i] !== orLo[x.date]) bad.or++; }
    if (c[i - 1].min < 960 && c[i - 1].min >= 570 && !(x.min >= 570 && x.min < 960) && res.psh[i + 1] != null) { checked.psh++; if (res.psh[i + 1] !== cashHi[c[i - 1].date] || res.psl[i + 1] !== cashLo[c[i - 1].date]) bad.psh++; }
  }
  return { checked, bad };
}
module.exports = { make15m, resample, prefixTest, sessionCheck, def, ny, trading };
if (require.main === module) {
  const out = [];
  // windows covering US DST start (8 Mar 2026), EU DST start (29 Mar), US DST end (1 Nov 2026)
  const W = [['Mar 2026 (US+EU DST start)', Date.UTC(2026, 1, 23), Date.UTC(2026, 3, 6)], ['Oct-Nov 2026 (DST end)', Date.UTC(2026, 9, 12), Date.UTC(2026, 10, 14)]];
  for (const [wn, a, b] of W) {
    const m15 = make15m(a, b, 99);
    for (const [tf, bars, every] of [['15m', m15, 29], ['1h', resample(m15, 3600), 11], ['4h', resample(m15, 14400), 3]]) {
      const htf = tf === '4h' ? '1D (futures day)' : tf === '1h' ? '4h' : '1h';
      const r = prefixTest(`${wn} ${tf}`, bars, { ...def, htf }, every);
      if (tf === '15m') r.session = sessionCheck(bars, t.calc(bars, def));
      out.push(r);
    }
  }
  console.log(JSON.stringify(out, null, 1));
}
