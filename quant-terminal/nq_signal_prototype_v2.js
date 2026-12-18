// NQ1! Signal Prototype V2 — Higher Frequency. For Quant Terminal. PAPER TRADING / LEARNING ONLY: never places orders.
//
// Separate from V1 (custom/nq1-signal-prototype.js) and the toolkit; neither is changed. Meant for a 5-minute
// chart. Every signal is decided on a CLOSED candle and sits on that candle (the moment it became known).
// 1H and 15M readings come from complete higher-timeframe candles built from the chart's closed candles.
//
// Entry models (each can be switched on/off; "Variation" picks a tested preset, "Custom" uses your toggles):
//   Sweep → break     a previous day/session high/low is swept (wick through, close back), then a close through
//                     the latest confirmed swing within 2 hours (the V1 setup)
//   CHoCH reversal    first close through a confirmed swing against the current 5m structure
//   BOS continuation  close through a confirmed swing in the direction of the current 5m structure
//   FVG retrace       price comes back into a fresh 3-candle gap and closes back out of it in the gap's direction
//   EMA pullback      EMA 9 above 21 (and 21 rising): a candle dips to the EMA 21 and closes back above the EMA 9
//   VWAP reclaim      6 closes below VWAP, then a strong close back above it
//   VWAP bounce       6 closes above VWAP, a candle dips to VWAP and closes back above it
//   Level rejection   a candle tags the previous day/session low (within 0.15 ATR or through it) and closes in
//                     its top third, back above the level
//   OR breakout       first close above the 15-minute opening range high (until 11:30 New York)
//   OR retest         after an OR breakout, a candle comes back to the OR high and closes back above it
//   (SELL = the exact mirror of each.)
//
// Stops are structural (beyond the swing / gap / pullback / level that defines the setup, plus 0.1 ATR) or a plain
// ATR stop. A signal needs a stop between 8 ticks and the max distance, else there is no signal.
// Only one plan at a time: no new signal while the previous plan (stop / target / session end) is still running.
//
// Test results: audit/V2_REPORT.md. Copied helpers are checked against the toolkit / V1 by audit/signal_tests_v2.cjs.

const on = (v) => v === 'On' || Number(v) === 1;
const T = (key, label, def = 'On') => ({ key, label, type: 'select', options: ['On', 'Off'], default: def });
const MODES = ['Must agree', 'Must not be against', 'Ignore'];

// ---------- copied verbatim from nq_toolkit.js (do not edit here) ----------
function sessionKeys(bars, startMinutesNY) {
  // Day key in New York time, where a "day" starts at startMinutesNY (570 = 9:30, 1080 = 18:00).
  const fmt = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', hour12: false });
  return bars.map((b) => {
    const ms = b.time > 1e12 ? b.time : b.time * 1000;
    const shifted = new Date(ms - startMinutesNY * 60 * 1000 + (startMinutesNY >= 720 ? 24 * 3600 * 1000 : 0));
    const parts = fmt.formatToParts(shifted);
    const get = (t) => parts.find((x) => x.type === t).value;
    return `${get('year')}-${get('month')}-${get('day')}`;
  });
}

function ema(src, len) {
  const out = new Array(src.length).fill(null);
  const k = 2 / (len + 1);
  let prev = null;
  for (let i = 0; i < src.length; i++) {
    prev = prev === null ? src[i] : src[i] * k + prev * (1 - k);
    out[i] = i >= len - 1 ? prev : null;
  }
  return out;
}

function atrRma(bars, len) {
  const out = new Array(bars.length).fill(null);
  let prev = null, sum = 0;
  for (let i = 0; i < bars.length; i++) {
    const b = bars[i], pc = i > 0 ? bars[i - 1].close : b.close;
    const tr = Math.max(b.high - b.low, Math.abs(b.high - pc), Math.abs(b.low - pc));
    if (i < len) { sum += tr; if (i === len - 1) prev = sum / len; }
    else prev = (prev * (len - 1) + tr) / len;
    out[i] = prev;
  }
  return out;
}

function nyClock(bars) {
  const fmt = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
  return bars.map((b) => {
    const parts = fmt.formatToParts(new Date((b.time > 1e12 ? b.time : b.time * 1000)));
    const get = (t) => parts.find((x) => x.type === t).value;
    return { date: `${get('year')}-${get('month')}-${get('day')}`, min: (Number(get('hour')) % 24) * 60 + Number(get('minute')) };
  });
}

const hhmmToMin = (v) => { const x = Math.max(0, Math.round(Number(v) || 0)); return Math.floor(x / 100) * 60 + (x % 100); };
// ---------- end of copied helpers; trendSeries / htfCandles / htfPerBar are the same as in V1 ----------

// Same rules as the toolkit's readTrend(), but one pass that records the reading after every candle
// (readTrend(hb.slice(0, m + 1)) === trendSeries(hb)[m]; checked in audit/signal_tests.cjs).
function trendSeries(hb, L) {
  const out = new Array(hb.length);
  const c = hb.map((b) => b.close), e9 = ema(c, 9), e21 = ema(c, 21), a = atrRma(hb, 14);
  let lastH = null, lastL = null, hType = '', lType = '', hLevel = null, lLevel = null, hBroken = true, lBroken = true;
  for (let i = 0; i < hb.length; i++) {
    const j = i - L;
    if (j >= L) {
      let isH = true, isL = true;
      for (let k = j - L; k <= j + L; k++) {
        if (k === j) continue;
        if (hb[k].high >= hb[j].high) isH = false;
        if (hb[k].low <= hb[j].low) isL = false;
      }
      if (isH) { hType = lastH === null || hb[j].high > lastH ? 'HH' : 'LH'; lastH = hb[j].high; hLevel = lastH; hBroken = false; }
      if (isL) { lType = lastL === null || hb[j].low > lastL ? 'HL' : 'LL'; lastL = hb[j].low; lLevel = lastL; lBroken = false; }
    }
    if (!hBroken && hb[i].close > hLevel) hBroken = true;
    if (!lBroken && hb[i].close < lLevel) lBroken = true;
    const res = { structure: 'NEUTRAL', ema: 'NEUTRAL', bias: 'NEUTRAL', note: '' };
    if (i + 1 < 2 * L + 2) { res.note = `need ${2 * L + 2} candles`; out[i] = res; continue; }
    if (hType && lType) {
      if (hType === 'HH' && lType === 'HL') res.structure = lBroken ? 'TRANSITIONING' : 'BULLISH';
      else if (hType === 'LH' && lType === 'LL') res.structure = hBroken ? 'TRANSITIONING' : 'BEARISH';
      else res.structure = 'TRANSITIONING';
    }
    const m = i;
    if (e9[m] != null && e21[m] != null) {
      const dead = 0.1 * (a[m] || 0), sg = (k) => (e9[k] - e21[k] > dead ? 1 : e9[k] - e21[k] < -dead ? -1 : 0);
      const now = sg(m);
      let flipped = false;
      for (let k = Math.max(21, m - 2); k < m; k++) if (e9[k] != null && sg(k) !== 0 && sg(k) !== now) flipped = true;
      res.ema = flipped ? 'TRANSITIONING' : now > 0 ? 'BULLISH' : now < 0 ? 'BEARISH' : 'NEUTRAL';
    }
    const s = res.structure, e = res.ema;
    if ((s === 'BULLISH' && e === 'BEARISH') || (s === 'BEARISH' && e === 'BULLISH')) res.bias = 'TRANSITIONING';
    else if (s === 'BULLISH' || s === 'BEARISH') res.bias = s;
    else if (s === 'TRANSITIONING') res.bias = 'TRANSITIONING';
    else res.bias = e === 'BULLISH' || e === 'BEARISH' ? e : 'NEUTRAL';
    out[i] = res;
  }
  return out;
}

// Higher-timeframe candles from CLOSED chart candles. doneI = the chart candle at whose close the
// higher-timeframe candle is known to be complete: its last candle (when it ends exactly at the bucket
// end) or the first closed candle of a later bucket (after a gap). Incomplete candles are never used.
function htfCandles(bars, nClosed, step, sec) {
  const out = [];
  let cur = null;
  for (let i = 0; i < nClosed; i++) {
    const b = bars[i], k = Math.floor(b.time / sec);
    if (!cur || k !== cur.key) {
      if (cur && cur.doneI == null) cur.doneI = i;
      cur = { key: k, time: k * sec, first: b.time, open: b.open, high: b.high, low: b.low, close: b.close, doneI: null };
      out.push(cur);
    } else { cur.high = Math.max(cur.high, b.high); cur.low = Math.min(cur.low, b.low); cur.close = b.close; }
    if (b.time + step >= (k + 1) * sec) cur.doneI = i;
  }
  if (out.length && out[0].first > out[0].time) out.shift(); // data starts inside this candle: incomplete
  return out.filter((c) => c.doneI != null);
}

// Reading of a higher timeframe for every chart candle (null where it can't be known yet).
function htfPerBar(bars, nClosed, step, sec, L) {
  const n = bars.length, per = new Array(n).fill(null);
  if (!(step > 0) || step > sec) return { per, why: 'n/a on this chart' };
  const hc = htfCandles(bars, nClosed, step, sec), st = trendSeries(hc, L);
  let ptr = -1;
  for (let i = 0; i < nClosed; i++) {
    while (ptr + 1 < hc.length && hc[ptr + 1].doneI <= i) ptr++;
    per[i] = ptr >= 0 ? st[ptr] : null;
  }
  return { per, why: 'warming up' };
}

const fmtNY = new Intl.DateTimeFormat('en-GB', { timeZone: 'America/New_York', hour: '2-digit', minute: '2-digit', hour12: false });
const hm = (sec) => fmtNY.format(new Date(sec * 1000));

// Entry models: key, label, short marker text, class (reversal models use the "reversal" 1H setting).
const MODELS = [
  ['sweep', 'Sweep → break', 'Sweep→break', 'rev'],
  ['choch', 'CHoCH reversal', 'CHoCH', 'rev'],
  ['level', 'Level rejection (PDH/PDL/PSH/PSL)', 'Level reject', 'rev'],
  ['vwapR', 'VWAP reclaim', 'VWAP reclaim', 'rev'],
  ['fvg', 'FVG retrace', 'FVG retrace', 'cont'],
  ['orb', 'Opening range breakout', 'OR break', 'cont'],
  ['orbR', 'Opening range retest', 'OR retest', 'cont'],
  ['bos', 'BOS continuation', 'BOS', 'cont'],
  ['ema', 'EMA 9/21 pullback', 'EMA pullback', 'cont'],
  ['vwapB', 'VWAP bounce', 'VWAP bounce', 'cont'],
];
// Presets, fixed from the 2013-2018 development results (audit/V2_REPORT.md). Custom = your own toggles.
// Variations = the rule-selected configs from audit/v2/SELECTION.md (picked on 2013-2018 only, then frozen).
// A variation overrides the model toggles, 1H filter per model, stop type, exit model and 15M filter.
// 'Custom' uses your own toggles instead. R:R, risk limits and session times stay yours in every variation.
const PRESETS = {
  // no model passed the strict dev bar (t >= 2): this is the V1-style sweep with a structure stop, NOT rule-selected
  Conservative: { models: { sweep: { h1: 'Must not be against', stop: 'Structure' } }, exitModel: 'Break-even after 1R', m15Mode: 'Ignore' },
  Balanced: { models: { sweep: { h1: 'Must not be against', stop: 'ATR' } }, exitModel: 'Fixed target', m15Mode: 'Ignore' },
  Aggressive: { models: { sweep: { h1: 'Must not be against', stop: 'ATR' }, orb: { h1: 'Must agree', stop: 'Structure' }, level: { h1: 'Ignore', stop: 'ATR' }, vwapR: { h1: 'Must not be against', stop: 'Structure' } }, exitModel: 'Fixed target', m15Mode: 'Ignore' },
};

export default {
  name: 'NQ1! Signal Prototype V2 — Higher Frequency',
  overlay: true,
  inputs: [
    { key: 'variation', label: 'Variation', type: 'select', options: ['Conservative', 'Balanced', 'Aggressive', 'Custom'], default: 'Balanced' },
    T('showBuy', 'BUY signals'),
    T('showSell', 'SELL signals'),
    // --- Custom only: entry models ---
    ...MODELS.map(([k, label]) => T(`m_${k}`, `Custom: ${label}`, k === 'sweep' ? 'On' : 'Off')),
    { key: 'h1Rev', label: 'Custom: 1H bias for reversal models', type: 'select', options: MODES, default: 'Must not be against' },
    { key: 'h1Cont', label: 'Custom: 1H bias for continuation models', type: 'select', options: MODES, default: 'Must agree' },
    { key: 'm15Mode', label: 'Custom: 15M bias (all models)', type: 'select', options: MODES, default: 'Ignore' },
    { key: 'stopMode', label: 'Custom: stop', type: 'select', options: ['Structure', 'ATR'], default: 'Structure' },
    { key: 'exitModel', label: 'Custom: exit plan', type: 'select', options: ['Fixed target', 'Half at 1R, rest at target', 'Break-even after 1R', 'Half at 1R + break-even'], default: 'Fixed target' },
    // --- risk / plan (all variations) ---
    { key: 'rr', label: 'Target (R multiple)', type: 'float', default: 2, min: 0.5, max: 10 },
    { key: 'atrStop', label: 'ATR stop distance (x ATR), if stop = ATR', type: 'float', default: 1, min: 0.2 },
    { key: 'stopBuf', label: 'Structure stop buffer (x ATR)', type: 'float', default: 0.1, min: 0 },
    { key: 'minRiskTicks', label: 'Minimum stop distance (ticks)', type: 'int', default: 8, min: 1 },
    { key: 'maxRiskATR', label: 'Maximum stop distance (x ATR)', type: 'float', default: 3, min: 0.5 },
    { key: 'maxRiskPts', label: 'Maximum stop distance (points, 0 = off)', type: 'float', default: 0, min: 0 },
    // --- setup details ---
    { key: 'swingLen', label: 'Swing sensitivity (bars each side)', type: 'int', default: 3, min: 1, max: 20 },
    { key: 'htfSwingLen', label: '1H / 15M swing sensitivity', type: 'int', default: 5, min: 1, max: 20 },
    { key: 'sweepWindow', label: 'Sweep → break window (candles)', type: 'int', default: 24, min: 1, max: 200 },
    { key: 'fvgMinATR', label: 'FVG minimum size (x ATR)', type: 'float', default: 0.15, min: 0 },
    { key: 'fvgMaxAge', label: 'FVG retrace: max age (candles)', type: 'int', default: 36, min: 2, max: 500 },
    { key: 'orMinutes', label: 'Opening range (minutes)', type: 'int', default: 15, min: 5, max: 120 },
    { key: 'cooldown', label: 'Cooldown per model (candles)', type: 'int', default: 6, min: 0, max: 200 },
    // --- timing ---
    { key: 'cashOpen', label: 'US cash open, New York (HHMM)', type: 'int', default: 930, min: 0, max: 2359 },
    { key: 'firstSignal', label: 'First signal, New York (HHMM)', type: 'int', default: 935, min: 0, max: 2359 },
    { key: 'lastSignal', label: 'Last signal, New York (HHMM)', type: 'int', default: 1530, min: 0, max: 2359 },
    { key: 'cashClose', label: 'Plans end at, New York (HHMM)', type: 'int', default: 1600, min: 0, max: 2359 },
    // --- display ---
    { key: 'showLevels', label: 'Entry/stop/target lines for the last N signals', type: 'int', default: 3, min: 0, max: 50 },
    T('showPanel', 'Dashboard'),
    { key: 'panelPos', label: 'Dashboard position', type: 'select', options: ['Bottom left', 'Bottom right', 'Top left', 'Top right'], default: 'Bottom left' },
    { key: 'tickSize', label: 'Tick size (NQ = 0.25)', type: 'float', default: 0.25, min: 0.0001 },
  ],
  outputs: [
    { key: 'buy', label: 'BUY signal (entry)', kind: 'line', color: '#00e676', lineWidth: 1 },
    { key: 'sell', label: 'SELL signal (entry)', kind: 'line', color: '#ff1744', lineWidth: 1 },
  ],

  calc(bars, p0) {
    const preset = PRESETS[p0.variation];
    const p = preset ? { ...p0, ...preset } : p0;
    const n = bars.length;
    const nul = () => new Array(n).fill(NaN);
    const buyOut = nul(), sellOut = nul(), markers = [], segments = [];
    const audit = !!p.__audit;
    if (n < 3) return { buy: buyOut, sell: sellOut, markers, segments };

    let step = 0;
    for (let k = Math.max(1, n - 50); k < n; k++) { const g = bars[k].time - bars[k - 1].time; if (g > 0 && (step === 0 || g < step)) step = g; }
    const forming = step > 0 && bars[n - 1].time + step > (p.__now ?? Date.now() / 1000);
    const nClosed = forming ? n - 1 : n;
    const tick = Math.max(1e-9, Number(p.tickSize) || 0.25);
    const roundDn = (x) => Math.floor(x / tick + 1e-9) * tick, roundUp = (x) => Math.ceil(x / tick - 1e-9) * tick;
    const close = bars.map((b) => b.close);
    const day = sessionKeys(bars, 18 * 60);
    const openMin = hhmmToMin(p.cashOpen), closeMin = hhmmToMin(p.cashClose);
    const firstMin = hhmmToMin(p.firstSignal), lastMin = hhmmToMin(p.lastSignal);
    const vDay = sessionKeys(bars, openMin);
    const clock = nyClock(bars);
    const stepMin = Math.max(1, Math.round(step / 60) || 5);
    const atr = atrRma(bars, 14);
    const e9 = ema(close, 9), e21 = ema(close, 21);

    const vwap = new Array(n).fill(null);
    { let sPV = 0, sV = 0; for (let i = 0; i < n; i++) {
      if (i === 0 || vDay[i] !== vDay[i - 1]) { sPV = 0; sV = 0; }
      const b = bars[i], v = b.volume || 0; sPV += ((b.high + b.low + b.close) / 3) * v; sV += v;
      if (sV > 0 && i > 0 && vDay[i] === vDay[i - 1]) vwap[i] = sPV / sV;
    } }
    const pdhRaw = new Array(n).fill(null), pdlRaw = new Array(n).fill(null);
    { let cH = -Infinity, cL = Infinity, pH = null, pL = null; for (let i = 0; i < n; i++) {
      if (i > 0 && day[i] !== day[i - 1]) { pH = cH; pL = cL; cH = bars[i].high; cL = bars[i].low; }
      else { cH = Math.max(cH, bars[i].high); cL = Math.min(cL, bars[i].low); }
      pdhRaw[i] = pH; pdlRaw[i] = pL;
    } }
    // cash sessions (previous session high/low) + opening range (known from the candle after it is complete)
    const sessionsDone = [], orAt = new Array(n).fill(null);
    { let sess = null, orHi = -Infinity, orLo = Infinity, orReady = -1; const orEnd = openMin + Math.max(1, Number(p.orMinutes));
      for (let i = 0; i < n; i++) {
        const { date, min } = clock[i];
        const inCash = min + stepMin > openMin && min < closeMin;
        if (sess && (!inCash || date !== sess.date)) { sessionsDone.push({ hi: sess.hi, lo: sess.lo, endI: i }); sess = null; }
        if (inCash && !sess) { sess = { date, hi: -Infinity, lo: Infinity }; orHi = -Infinity; orLo = Infinity; orReady = -1; }
        if (sess && i < nClosed) {
          sess.hi = Math.max(sess.hi, bars[i].high); sess.lo = Math.min(sess.lo, bars[i].low);
          if (min >= openMin && min < orEnd) { orHi = Math.max(orHi, bars[i].high); orLo = Math.min(orLo, bars[i].low); if (min + stepMin >= orEnd) orReady = i; }
          if (orReady >= 0 && i > orReady) orAt[i] = { hi: orHi, lo: orLo, date };
        }
      } }

    const HL = Math.max(1, Number(p.htfSwingLen));
    const h1 = htfPerBar(bars, nClosed, step, 3600, HL), m15 = htfPerBar(bars, nClosed, step, 900, HL);
    const modeOK = (mode, st, dir) => {
      if (mode === 'Ignore') return true;
      if (!st || st.note) return false;
      const want = dir > 0 ? 'BULLISH' : 'BEARISH', against = dir > 0 ? 'BEARISH' : 'BULLISH';
      return mode === 'Must agree' ? st.bias === want : st.bias !== against;
    };

    const L = Math.max(1, Number(p.swingLen)), W = Math.max(1, Number(p.sweepWindow));
    let shLevel = null, slLevel = null, shBroken = true, slBroken = true, trend = 0;
    const swingHighs = [], swingLows = [], levels = [];
    let psPtr = 0;
    const gaps = { 1: [], '-1': [] };
    const pend = { 1: null, '-1': null };
    const orDone = {};                                  // `${date}|${model}|${dir}` -> true (once per day)
    const orBroke = {};                                 // `${date}|${dir}` -> candle index of the OR breakout
    const lastModelI = {};
    const signals = [], checks = [];
    const states = audit ? new Array(n).fill(null) : null;
    let active = null, panelRows = null;
    // A preset sets each model's own 1H rule and stop; Custom uses the class-wide settings.
    const enabled = Object.fromEntries(MODELS.map(([k]) => [k, p.models ? !!p.models[k] : on(p[`m_${k}`])]));
    const cls = Object.fromEntries(MODELS.map(([k, , , c]) => [k, c]));
    const mcfg = (m) => (p.models && p.models[m]) || { h1: cls[m] === 'rev' ? p.h1Rev : p.h1Cont, stop: p.stopMode };
    const shortName = Object.fromEntries(MODELS.map(([k, , s]) => [k, s]));
    const retire = (name, i) => levels.forEach((lv) => { if (lv.name === name && lv.status === 'ACTIVE') { lv.status = 'REPLACED'; lv.endI = i; } });
    const lastSwingBeyond = (dir, price) => { // most recent confirmed swing low below (BUY) / high above (SELL) price
      const list = dir > 0 ? swingLows : swingHighs;
      for (let k = list.length - 1; k >= 0; k--) if (dir > 0 ? list[k].price < price : list[k].price > price) return list[k].price;
      return null;
    };
    const extreme = (dir, from, to) => { let x = dir > 0 ? Infinity : -Infinity; for (let k = Math.max(0, from); k <= to; k++) x = dir > 0 ? Math.min(x, bars[k].low) : Math.max(x, bars[k].high); return x; };

    for (let i = 0; i < nClosed; i++) {
      const b = bars[i], c = close[i], aI = atr[i] || 0, cl = clock[i];
      // --- swings + BOS/CHoCH (closes through confirmed swings) ---
      const j = i - L;
      if (j >= L) {
        let isH = true, isL = true;
        for (let k = j - L; k <= j + L; k++) { if (k === j) continue; if (bars[k].high >= bars[j].high) isH = false; if (bars[k].low <= bars[j].low) isL = false; }
        if (isH) { shLevel = bars[j].high; shBroken = false; swingHighs.push({ price: bars[j].high, j }); if (swingHighs.length > 40) swingHighs.shift(); }
        if (isL) { slLevel = bars[j].low; slBroken = false; swingLows.push({ price: bars[j].low, j }); if (swingLows.length > 40) swingLows.shift(); }
      }
      let brk = 0, brkKind = '';
      if (!shBroken && c > shLevel) { brkKind = trend === -1 ? 'CHoCH' : 'BOS'; brk = 1; shBroken = true; trend = 1; }
      if (!slBroken && c < slLevel) { brkKind = trend === 1 ? 'CHoCH' : 'BOS'; brk = -1; slBroken = true; trend = -1; }

      // --- liquidity levels: sweeps (wick through, close back) and touches ---
      const swept = { 1: [], '-1': [] }, touched = { 1: [], '-1': [] };
      if (i >= 1) {
        while (psPtr < sessionsDone.length && sessionsDone[psPtr].endI <= i) {
          const s2 = sessionsDone[psPtr++]; retire('PSH', i); retire('PSL', i);
          levels.push({ name: 'PSH', side: 'high', price: s2.hi, active: s2.endI, status: 'ACTIVE' });
          levels.push({ name: 'PSL', side: 'low', price: s2.lo, active: s2.endI, status: 'ACTIVE' });
        }
        if (pdhRaw[i] != null && pdhRaw[i] !== pdhRaw[i - 1]) {
          retire('PDH', i); retire('PDL', i);
          levels.push({ name: 'PDH', side: 'high', price: pdhRaw[i], active: i, status: 'ACTIVE' });
          levels.push({ name: 'PDL', side: 'low', price: pdlRaw[i], active: i, status: 'ACTIVE' });
        }
        const zone = 0.15 * aI;
        for (const lv of levels) {
          if (lv.status !== 'ACTIVE' || lv.active > i) continue;
          if (lv.side === 'high') {
            if (c > lv.price) { lv.status = 'BROKEN'; continue; }
            if (b.high > lv.price) { lv.status = 'SWEPT'; swept[-1].push(lv); }
            if (b.high >= lv.price - zone && !lv.touched) { lv.touched = true; touched[-1].push(lv); }
          } else {
            if (c < lv.price) { lv.status = 'BROKEN'; continue; }
            if (b.low < lv.price) { lv.status = 'SWEPT'; swept[1].push(lv); }
            if (b.low <= lv.price + zone && !lv.touched) { lv.touched = true; touched[1].push(lv); }
          }
        }
        if (levels.length > 60) levels.splice(0, levels.length - 60);
      }
      for (const d of [1, -1]) {
        const ps = pend[d];
        if (ps) { if (i - ps.s > W || (d > 0 ? c < ps.level : c > ps.level)) pend[d] = null; else ps.ext = d > 0 ? Math.min(ps.ext, b.low) : Math.max(ps.ext, b.high); }
        if (swept[d].length) pend[d] = { s: i, ext: d > 0 ? b.low : b.high, names: [...new Set(swept[d].map((x) => x.name))].join('+'), level: d > 0 ? Math.min(...swept[d].map((x) => x.price)) : Math.max(...swept[d].map((x) => x.price)) };
      }

      // --- candidates on this candle: { model, dir, ref (structure stop reference), why } ---
      const cands = [];
      const bodyUp = c > b.open, bodyDn = c < b.open, rng = b.high - b.low;
      // sweep → break, CHoCH, BOS
      if (brk) {
        const d = brk;
        if (pend[d]) { cands.push({ model: 'sweep', dir: d, ref: pend[d].ext, why: `${pend[d].names} sweep → ${brkKind}` }); pend[d] = null; }
        const sw = lastSwingBeyond(d, c);
        if (brkKind === 'CHoCH') cands.push({ model: 'choch', dir: d, ref: sw, why: 'CHoCH' });
        else cands.push({ model: 'bos', dir: d, ref: sw, why: 'BOS' });
      }
      // level rejection
      for (const d of [1, -1]) for (const lv of touched[d]) {
        const top3 = d > 0 ? c >= b.low + (2 / 3) * rng : c <= b.high - (2 / 3) * rng;
        if (rng > 0 && top3 && (d > 0 ? bodyUp && c > lv.price : bodyDn && c < lv.price)) { cands.push({ model: 'level', dir: d, ref: d > 0 ? b.low : b.high, why: `${lv.name} rejection` }); break; }
      }
      // FVG retrace (gap must be fresh; first close back out of it after price came into it)
      if (i >= 2) {
        const g0 = Math.max(Number(p.fvgMinATR) * aI, 4 * tick);
        for (const d of [1, -1]) {
          gaps[d] = gaps[d].filter((g) => {
            if (i - g.i > Number(p.fvgMaxAge)) return false;
            if (d > 0 ? c < g.bottom : c > g.top) return false;                 // closed through: invalid
            const inside = d > 0 ? b.low <= g.top : b.high >= g.bottom;
            if (inside && i > g.i) {
              if (d > 0 ? bodyUp && c > g.top - (g.top - g.bottom) * 0.5 : bodyDn && c < g.bottom + (g.top - g.bottom) * 0.5) {
                cands.push({ model: 'fvg', dir: d, ref: d > 0 ? Math.min(b.low, g.bottom) : Math.max(b.high, g.top), why: 'FVG retrace' });
                return false;                                                     // one entry per gap
              }
            }
            return true;
          });
        }
        if (b.low - bars[i - 2].high >= g0 && b.low > bars[i - 2].high) gaps[1].push({ i, top: b.low, bottom: bars[i - 2].high });
        if (bars[i - 2].low - b.high >= g0 && bars[i - 2].low > b.high) gaps[-1].push({ i, top: bars[i - 2].low, bottom: b.high });
        for (const d of [1, -1]) if (gaps[d].length > 10) gaps[d].shift();
      }
      // EMA 9/21 pullback
      if (i >= 3 && e21[i - 3] != null && aI > 0) {
        for (const d of [1, -1]) {
          const up = (k) => (d > 0 ? e9[k] > e21[k] : e9[k] < e21[k]);
          if (up(i) && up(i - 1) && up(i - 2) && (d > 0 ? e21[i] > e21[i - 3] : e21[i] < e21[i - 3])
            && (d > 0 ? b.low <= e21[i] + 0.1 * aI && c > e9[i] && bodyUp : b.high >= e21[i] - 0.1 * aI && c < e9[i] && bodyDn))
            cands.push({ model: 'ema', dir: d, ref: extreme(d, i - 2, i), why: 'EMA 9/21 pullback' });
        }
      }
      // VWAP reclaim / bounce (same cash session)
      if (i >= 7 && vwap[i] != null) {
        let below = 0, above = 0;
        for (let k = i - 6; k < i; k++) { if (vwap[k] == null || vDay[k] !== vDay[i]) { below = above = -99; break; } if (close[k] < vwap[k]) below++; if (close[k] > vwap[k]) above++; }
        if (below === 6 && c > vwap[i] && bodyUp) cands.push({ model: 'vwapR', dir: 1, ref: extreme(1, i - 6, i), why: 'VWAP reclaim' });
        if (above === 6 && c < vwap[i] && bodyDn) cands.push({ model: 'vwapR', dir: -1, ref: extreme(-1, i - 6, i), why: 'VWAP lost' });
        if (above === 6 && b.low <= vwap[i] && c > vwap[i] && bodyUp) cands.push({ model: 'vwapB', dir: 1, ref: b.low, why: 'VWAP bounce' });
        if (below === 6 && b.high >= vwap[i] && c < vwap[i] && bodyDn) cands.push({ model: 'vwapB', dir: -1, ref: b.high, why: 'VWAP rejection' });
      }
      // opening range breakout / retest (until 11:30 / 12:00 New York)
      const orx = orAt[i];
      if (orx && orx.date === cl.date) {
        for (const d of [1, -1]) {
          const edge = d > 0 ? orx.hi : orx.lo, key = `${cl.date}|${d}`;
          if (orBroke[key] == null && (d > 0 ? c > edge : c < edge)) {
            orBroke[key] = i;
            if (cl.min < 690) cands.push({ model: 'orb', dir: d, ref: d > 0 ? orx.lo : orx.hi, why: 'OR breakout' });
          } else if (orBroke[key] != null && i > orBroke[key] && !orDone[`${key}|r`] && cl.min < 720) {
            if (d > 0 ? b.low <= edge + 0.1 * aI && c > edge && bodyUp : b.high >= edge - 0.1 * aI && c < edge && bodyDn) {
              orDone[`${key}|r`] = true; cands.push({ model: 'orbR', dir: d, ref: d > 0 ? Math.min(b.low, edge) : Math.max(b.high, edge), why: 'OR retest' });
            }
          }
        }
      }

      // --- running plan: stop first, then target, then session end (closed candles only) ---
      if (active && i > active.i) {
        const s = active, d = s.dir;
        let why = null, endI = i;
        if (cl.date !== clock[s.i].date || cl.min >= closeMin) { why = 'session end'; endI = i - 1; }
        else if (d > 0 ? b.low <= s.curStop : b.high >= s.curStop) why = s.curStop === s.entry ? 'break-even' : 'stop';
        else if (d > 0 ? b.high >= s.target : b.low <= s.target) why = `${Number(p.rr)}R target`;
        else if (s.be && (d > 0 ? b.high >= s.r1 : b.low <= s.r1)) s.curStop = s.entry;   // from the next candle on
        if (why) { s.end = endI; s.endWhy = why; active = null; }
      }

      // --- pick a signal: filters, then the first model in priority order ---
      const inWindow = cl.min >= firstMin && cl.min <= lastMin;
      const picked = [];
      for (const cd of cands) {
        const fail = [];
        if (!enabled[cd.model]) continue;
        if (!on(cd.dir > 0 ? p.showBuy : p.showSell)) continue;
        const h = h1.per[i], q = m15.per[i];
        if (!modeOK(mcfg(cd.model).h1, h, cd.dir)) fail.push(`1H ${h && !h.note ? h.bias.toLowerCase() : 'unknown'}`);
        if (!modeOK(p.m15Mode, q, cd.dir)) fail.push(`15M ${q && !q.note ? q.bias.toLowerCase() : 'unknown'}`);
        if (!inWindow) fail.push('outside session');
        if (i - (lastModelI[`${cd.model}|${cd.dir}`] ?? -1e9) < Number(p.cooldown)) fail.push('cooldown');
        if (active) fail.push('plan running');
        let stop = null;
        if (aI > 0) {
          if (mcfg(cd.model).stop === 'ATR') stop = cd.dir > 0 ? roundDn(c - Number(p.atrStop) * aI) : roundUp(c + Number(p.atrStop) * aI);
          else if (cd.ref != null && Number.isFinite(cd.ref)) stop = cd.dir > 0 ? roundDn(cd.ref - Number(p.stopBuf) * aI) : roundUp(cd.ref + Number(p.stopBuf) * aI);
        }
        const risk = stop == null ? null : cd.dir > 0 ? c - stop : stop - c;
        if (risk == null) fail.push('no stop');
        else if (risk < Number(p.minRiskTicks) * tick - 1e-9) fail.push('stop too close');
        else if (risk > Number(p.maxRiskATR) * aI || (Number(p.maxRiskPts) > 0 && risk > Number(p.maxRiskPts))) fail.push('stop too far');
        if (audit) checks.push({ i, model: cd.model, dir: cd.dir, fail });
        if (!fail.length) picked.push({ ...cd, stop, risk });
      }
      const dirs = new Set(picked.map((x) => x.dir));
      if (picked.length && dirs.size === 1) {               // BUY and SELL on the same candle: no signal
        const s0 = picked[0], d = s0.dir, rr = Number(p.rr);
        const be = /break-even/i.test(p.exitModel), half = /^Half/.test(p.exitModel);
        const sig = { ...s0, i, time: b.time, entry: c, r1: c + d * s0.risk, target: c + d * rr * s0.risk, curStop: s0.stop, be, half, end: null, endWhy: null, others: picked.slice(1).map((x) => x.model) };
        signals.push(sig); active = sig;
        for (const x of picked) lastModelI[`${x.model}|${x.dir}`] = i;
        (d > 0 ? buyOut : sellOut)[i] = c;
      }

      // --- dashboard (last closed candle; every candle in audit mode) ---
      if ((audit && i >= (p.__stateFrom ?? 0)) || i === nClosed - 1) {
        const rows = [];
        const rd = (x) => (x.per[i] ? (x.per[i].note ? 'warming up' : x.per[i].bias) : x.why);
        rows.push({ label: 'Context', value: `closed ${hm(b.time)} NY`, header: true });
        rows.push({ label: '1H / 15M bias', value: `${rd(h1)} / ${rd(m15)}`, color: '#d1d4dc' });
        rows.push({ label: '5m structure', value: trend > 0 ? 'up (last break up)' : trend < 0 ? 'down (last break down)' : 'n/a', color: '#d1d4dc' });
        const vw = vwap[i];
        rows.push({ label: 'VWAP / EMA 9-21', value: `${vw == null ? 'n/a' : c >= vw ? 'above' : 'below'} / ${e9[i] == null ? 'n/a' : e9[i] > e21[i] ? '9 > 21' : '9 < 21'}`, color: '#d1d4dc' });
        const orx2 = orAt[i];
        rows.push({ label: 'Opening range', value: orx2 && orx2.date === cl.date ? `${orx2.lo.toFixed(2)} - ${orx2.hi.toFixed(2)}` : 'not formed', color: '#d1d4dc' });
        const act = levels.filter((x) => x.status === 'ACTIVE' && x.active <= i);
        const up = act.filter((x) => x.price > c).sort((a2, b2) => a2.price - b2.price)[0], dn = act.filter((x) => x.price < c).sort((a2, b2) => b2.price - a2.price)[0];
        rows.push({ label: 'Nearest levels', value: `${up ? `${up.name} +${(up.price - c).toFixed(1)}` : '-'} / ${dn ? `${dn.name} -${(c - dn.price).toFixed(1)}` : '-'}`, color: '#d1d4dc' });
        rows.push({ label: 'Plan', value: '', header: true });
        if (active) rows.push({ label: `Running: ${active.dir > 0 ? 'BUY' : 'SELL'} ${shortName[active.model]}`, value: `entry ${active.entry.toFixed(2)}, stop ${active.curStop.toFixed(2)}, target ${active.target.toFixed(2)}`, color: active.dir > 0 ? '#00e676' : '#ff1744' });
        const last = signals[signals.length - 1];
        if (last && last !== active) rows.push({ label: `Last: ${last.dir > 0 ? 'BUY' : 'SELL'} ${hm(last.time)}`, value: `${last.why}, ${last.risk.toFixed(1)} pts risk, ended: ${last.endWhy}`, color: '#9598a1' });
        if (!active && !last) rows.push({ label: 'Status', value: 'no plan yet', color: '#9598a1' });
        if (audit) states[i] = JSON.stringify(rows);
        if (i === nClosed - 1) panelRows = rows;
      }
    }

    // ===== drawing =====
    const lastTime = bars[n - 1].time;
    for (const s of signals) {
      const up = s.dir > 0;
      markers.push({ time: s.time, position: up ? 'belowBar' : 'aboveBar', shape: up ? 'arrowUp' : 'arrowDown', color: up ? '#00e676' : '#ff1744', text: `${up ? 'BUY' : 'SELL'} · ${s.why}` });
    }
    const showN = Math.max(0, Number(p.showLevels));
    for (const s of showN > 0 ? signals.slice(-showN) : []) {
      const to = s.end != null ? bars[s.end].time : lastTime;
      segments.push({ from: s.time, to, price: s.entry, color: '#d1d4dc', dashed: false });
      segments.push({ from: s.time, to, price: s.stop, color: '#ff1744', dashed: false });
      segments.push({ from: s.time, to, price: s.r1, color: 'rgba(0,230,118,0.55)', dashed: true });
      segments.push({ from: s.time, to, price: s.target, color: '#00e676', dashed: true });
    }
    markers.sort((a, c) => a.time - c.time);
    const POS = { 'Bottom right': 'bottom-right', 'Bottom left': 'bottom-left', 'Top left': 'top-left', 'Top right': 'top-right' };
    const res = { buy: buyOut, sell: sellOut, markers, segments };
    if (on(p.showPanel) && panelRows) {
      const onModels = MODELS.filter(([k]) => enabled[k]).map(([, , s]) => s).join(', ');
      res.panel = { title: `NQ1! signals V2 · ${p0.variation} · paper only`, position: POS[p.panelPos] || 'bottom-left', rows: [{ label: 'Models', value: onModels || 'none', color: '#9598a1' }, { label: 'Target / exit', value: `${Number(p.rr)}R, ${p.exitModel}${p.models ? '' : `, stop: ${p.stopMode}`}`, color: '#9598a1' }, ...panelRows] };
    }
    if (audit) {
      res._signals = signals.map((s) => ({ i: s.i, time: s.time, dir: s.dir, model: s.model, why: s.why, entry: s.entry, stop: s.stop, risk: s.risk, r1: s.r1, target: s.target, end: s.end, endWhy: s.endWhy, others: s.others, atr: atr[s.i], h1: h1.per[s.i] && h1.per[s.i].bias, m15: m15.per[s.i] && m15.per[s.i].bias }));
      res._checks = checks; res._states = states; res._nClosed = nClosed;
    }
    return res;
  },
};
