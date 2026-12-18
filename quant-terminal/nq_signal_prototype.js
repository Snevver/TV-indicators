// NQ1! Signal Prototype for Quant Terminal. PAPER TRADING / LEARNING ONLY. It never places orders.
//
// Separate from the toolkit (custom/nq1-toolkit.js), which stays as it is. Run both on the same chart:
// the toolkit draws the context (VWAP, levels, structure, FVGs), this file only adds BUY/SELL setups,
// their planning levels (entry / stop / 1R-2R-3R) and a small signal dashboard (bottom-left).
//
// Meant for a 5-minute chart. 15M and 1H readings are built from the chart's CLOSED 5m candles, and a
// 15M or 1H candle is used only after it is complete. On a chart of 1h or more the 15M reading can't be
// built, so it shows "n/a" and (unless that check is set to Ignore) no signal is given: never faked.
//
// The setup (BUY; SELL is the exact mirror):
//   1. 1H bias (structure + EMA 9/21 on complete 1H candles) is not BEARISH      [setting: Must not be against]
//      ("Must agree" gave 3 trades in 14 years: right after a sweep of the lows the 1H is almost never bullish.)
//   2. 15M bias is not BEARISH                                                   [setting: Must not be against]
//   3. A closed 5m candle sweeps sell-side liquidity: trades below the previous day low (futures day,
//      18:00 New York), the previous US cash-session low (or equal lows, off by default) and CLOSES back
//      above it. A close below the level is a breakdown, not a sweep.
//   4. Within 24 candles (2 hours) a closed 5m candle closes above the latest CONFIRMED swing high
//      (3 candles each side; the toolkit uses 5, so not every BOS/CHoCH marker lines up), and price never closed back below the
//      swept level in between. The first break after a sweep is the only one checked.
//   5. A valid stop exists: below the lowest low since the sweep, minus 0.1 x ATR, at least 8 ticks and at
//      most 6 x ATR away. Otherwise: no signal.
//   6. Inside the US cash session (09:30-15:30 New York), no other BUY in the last 12 candles.
//   7. Confluence score (0-3, related things are grouped, not stacked) at least 1.5 = MODERATE, 2.5+ = HIGH.
// The signal sits on the candle whose CLOSE completed the setup; that's the moment it became known.
//
// TESTED (Nasdaq-100 5m, 2013-Nov 2026, audit/BACKTEST.md): about 4 signals a year, +0.24R per trade after
// costs over 56 trades (t 1.8), NEGATIVE in 2020-22. That is not a proven edge. Paper/learning only.
//
// Why the helpers below are copies: Quant Terminal loads every custom indicator as its own file and the
// toolkit only exports its default object, so its helper functions can't be imported without changing it.
// They are copied verbatim; audit/signal_tests.cjs fails if they ever differ from nq_toolkit.js.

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
// ---------- end of copied helpers ----------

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

export default {
  name: 'NQ1! Signal Prototype (paper only)',
  overlay: true,
  inputs: [
    T('showBuy', 'BUY signals'),
    T('showSell', 'SELL signals'),
    // --- timeframe alignment ---
    { key: 'h1Mode', label: '1H bias', type: 'select', options: MODES, default: 'Must not be against' },
    { key: 'm15Mode', label: '15M bias', type: 'select', options: MODES, default: 'Must not be against' },
    { key: 'htfSwingLen', label: '1H / 15M swing sensitivity (bars each side)', type: 'int', default: 5, min: 1, max: 20 },
    // --- the setup ---
    T('reqSweep', 'Require liquidity sweep'),
    T('reqBreak', 'Require BOS/CHoCH after the sweep'),
    { key: 'sweepWindow', label: 'Break must come within (candles after the sweep)', type: 'int', default: 24, min: 1, max: 200 },
    { key: 'swingLen', label: 'Swing sensitivity, chart (bars each side)', type: 'int', default: 3, min: 1, max: 50 },
    T('usePD', 'Levels: previous day high/low'),
    T('usePS', 'Levels: previous cash session high/low'),
    T('useEQ', 'Levels: equal highs/lows', 'Off'),
    { key: 'eqTolTicks', label: 'Equal highs/lows tolerance (ticks)', type: 'int', default: 8, min: 0, max: 200 },
    // --- optional filters (Off = they only add to the score) ---
    T('reqVWAP', 'Require VWAP side (BUY above / SELL below)', 'Off'),
    T('reqEMA', 'Require EMA 9/21 alignment', 'Off'),
    T('reqVol', 'Require net volume in the trade direction', 'Off'),
    T('reqFVG', 'Require an FVG in the trade direction since the sweep', 'Off'),
    { key: 'minScore', label: 'Minimum score (0-3) for a signal', type: 'float', default: 1.5, min: 0, max: 3 },
    { key: 'fvgMinATR', label: 'FVG minimum size (x ATR)', type: 'float', default: 0.15, min: 0 },
    { key: 'fvgMinTicks', label: 'FVG minimum size (ticks)', type: 'int', default: 4, min: 0 },
    // --- risk (planning levels only) ---
    { key: 'stopRef', label: 'Stop beyond', type: 'select', options: ['Sweep extreme', 'Last confirmed swing'], default: 'Sweep extreme' },
    { key: 'stopATR', label: 'Stop buffer (x ATR)', type: 'float', default: 0.1, min: 0 },
    { key: 'minRiskTicks', label: 'Minimum stop distance (ticks)', type: 'int', default: 8, min: 1 },
    { key: 'maxRiskATR', label: 'Maximum stop distance (x ATR)', type: 'float', default: 6, min: 0.5 },
    { key: 'minRoomR', label: 'Min room to next opposite level (R, 0 = off)', type: 'float', default: 0, min: 0 },
    // --- timing ---
    T('sessionFilter', 'Only in the US cash session'),
    { key: 'cashOpen', label: 'US cash open, New York time (HHMM)', type: 'int', default: 930, min: 0, max: 2359 },
    { key: 'lastSignal', label: 'Last signal time, New York (HHMM)', type: 'int', default: 1530, min: 0, max: 2359 },
    { key: 'cashClose', label: 'US cash close / plan ends, New York (HHMM)', type: 'int', default: 1600, min: 0, max: 2359 },
    { key: 'cooldown', label: 'Cooldown after a signal (candles, same side)', type: 'int', default: 12, min: 0, max: 500 },
    // --- display ---
    { key: 'showLevels', label: 'Entry/stop/target lines for the last N signals', type: 'int', default: 3, min: 0, max: 50 },
    T('showPreview', 'Unconfirmed preview on the forming candle', 'Off'),
    T('showPanel', 'Signal dashboard'),
    { key: 'panelPos', label: 'Dashboard position', type: 'select', options: ['Bottom left', 'Bottom right', 'Top left', 'Top right'], default: 'Bottom left' },
    { key: 'atrLen', label: 'ATR length', type: 'int', default: 14, min: 1 },
    { key: 'tickSize', label: 'Tick size (NQ = 0.25)', type: 'float', default: 0.25, min: 0.0001 },
  ],
  // Entry price on the candle of a confirmed signal, NaN elsewhere: use these for alerts ("buy" > 0,
  // once per bar close). Drawn as nothing on the chart.
  outputs: [
    { key: 'buy', label: 'BUY signal (entry)', kind: 'line', color: '#00e676', lineWidth: 1 },
    { key: 'sell', label: 'SELL signal (entry)', kind: 'line', color: '#ff1744', lineWidth: 1 },
  ],

  calc(bars, p) {
    const n = bars.length;
    const nul = () => new Array(n).fill(NaN);
    const buyOut = nul(), sellOut = nul();
    const markers = [], segments = [];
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
    const openMin = hhmmToMin(p.cashOpen), closeMin = hhmmToMin(p.cashClose), lastMin = hhmmToMin(p.lastSignal);
    const vDay = sessionKeys(bars, openMin);
    const clock = nyClock(bars);
    const stepMin = Math.max(1, Math.round(step / 60) || 5);
    const atr = atrRma(bars, Math.max(1, Number(p.atrLen)));
    const e9 = ema(close, 9), e21 = ema(close, 21);

    // VWAP from the US cash open (the toolkit's default anchor), hlc3, blank before the first open.
    const vwap = new Array(n).fill(null);
    { let sPV = 0, sV = 0; for (let i = 0; i < n; i++) {
      if (i === 0 || vDay[i] !== vDay[i - 1]) { sPV = 0; sV = 0; }
      const b = bars[i], v = b.volume || 0; sPV += ((b.high + b.low + b.close) / 3) * v; sV += v;
      if (sV > 0 && i > 0 && vDay[i] === vDay[i - 1]) vwap[i] = sPV / sV;
    } }
    const vwapAt = (i) => { for (let k = i; k >= 0 && k > i - 400; k--) if (vwap[k] != null) return vwap[k]; return null; };
    // Estimated net volume per candle (same estimate as the toolkit: close position in the range).
    const netV = bars.map((b) => { const r = b.high - b.low; return r > 0 ? (b.volume || 0) * ((b.close - b.low) - (b.high - b.close)) / r : 0; });

    // Previous futures-day high/low (known from the first candle of the new day).
    const pdhRaw = new Array(n).fill(null), pdlRaw = new Array(n).fill(null);
    { let cH = -Infinity, cL = Infinity, pH = null, pL = null; for (let i = 0; i < n; i++) {
      if (i > 0 && day[i] !== day[i - 1]) { pH = cH; pL = cL; cH = bars[i].high; cL = bars[i].low; }
      else { cH = Math.max(cH, bars[i].high); cL = Math.min(cL, bars[i].low); }
      pdhRaw[i] = pH; pdlRaw[i] = pL;
    } }
    // US cash sessions (same loop as the toolkit): a session's high/low is known from the first candle after it.
    const sessionsDone = [];
    { let sess = null; for (let i = 0; i < n; i++) {
      const { date, min } = clock[i];
      const inCash = min + stepMin > openMin && min < closeMin;
      if (sess && (!inCash || date !== sess.date)) { sessionsDone.push({ hi: sess.hi, lo: sess.lo, endI: i }); sess = null; }
      if (inCash && !sess) sess = { date, hi: -Infinity, lo: Infinity };
      if (sess && i < nClosed) { sess.hi = Math.max(sess.hi, bars[i].high); sess.lo = Math.min(sess.lo, bars[i].low); }
    } }

    // 1H and 15M readings (complete candles only).
    const HL = Math.max(1, Number(p.htfSwingLen));
    const h1 = htfPerBar(bars, nClosed, step, 3600, HL), m15 = htfPerBar(bars, nClosed, step, 900, HL);
    const modeOK = (mode, st, dir) => {
      if (mode === 'Ignore') return true;
      if (!st || st.note) return false; // unknown is never treated as agreement
      const want = dir > 0 ? 'BULLISH' : 'BEARISH', against = dir > 0 ? 'BEARISH' : 'BULLISH';
      return mode === 'Must agree' ? st.bias === want : st.bias !== against;
    };
    const readOf = (x, i) => (x.per[i] ? (x.per[i].note ? 'warming up' : `${x.per[i].bias}${x.per[i].bias !== x.per[i].ema ? ` (EMA ${x.per[i].ema.toLowerCase()})` : ''}`) : x.why);

    // ===== one pass over CLOSED candles =====
    const L = Math.max(1, Number(p.swingLen));
    const W = Math.max(1, Number(p.sweepWindow));
    const tol = Math.max(0, Number(p.eqTolTicks)) * tick;
    const minFvg = (i) => Math.max(Number(p.fvgMinATR) * (atr[i] || 0), Math.max(0, Number(p.fvgMinTicks)) * tick);
    let lastSH = null, lastSL = null, shLevel = null, slLevel = null, shBroken = true, slBroken = true, trend = 0;
    const swingHighs = [], swingLows = [];
    const levels = [], eqQueue = [];
    let psPtr = 0;
    const fvgAt = { 1: [], '-1': [] };              // candle indexes where a gap in that direction was completed
    const pend = { 1: null, '-1': null };            // pending sweep per direction
    const lastSigI = { 1: -1e9, '-1': -1e9 };
    const signals = [], checks = [];
    const lastCheck = { 1: null, '-1': null };       // latest evaluated setup per side (for the dashboard)
    const states = audit ? new Array(n).fill(null) : null;
    let panelRows = null;
    const active = []; // signals whose plan is still running (closed candles decide stop / 3R / session end)

    const eqCheck = (list, side) => { // the toolkit's equal-high/low rule, for the newest swing
      const a = list.length - 1, cur = list[a];
      for (let b2 = a - 1; b2 >= Math.max(0, a - 6); b2--) {
        const prev = list[b2];
        if (Math.abs(cur.price - prev.price) > tol) continue;
        const lvl = side === 'high' ? Math.max(cur.price, prev.price) : Math.min(cur.price, prev.price);
        let intact = true;
        for (let k = prev.j + 1; k < cur.j; k++) if (side === 'high' ? bars[k].high > lvl : bars[k].low < lvl) { intact = false; break; }
        if (!intact) continue;
        eqQueue.push({ name: side === 'high' ? 'EQH' : 'EQL', side, price: lvl, fromTime: prev.time, active: cur.confirmI + 1 });
        return;
      }
    };
    const addLevel = (lv) => levels.push({ endI: null, status: 'ACTIVE', ...lv });
    const retire = (name, i) => levels.forEach((lv) => { if (lv.name === name && lv.status === 'ACTIVE') { lv.status = 'REPLACED'; lv.endI = i; } });

    // Conditions + score for a setup in direction dir completed at candle i (sw = the sweep, or null).
    const evaluate = (dir, i, sw, trigger) => {
      const b = bars[i], c = close[i], aI = atr[i] || 0;
      const D = dir > 0 ? 'BUY' : 'SELL';
      const fail = [];
      const h = h1.per[i], q = m15.per[i];
      if (!modeOK(p.h1Mode, h, dir)) fail.push(`1H ${h && !h.note ? h.bias.toLowerCase() : 'unknown'}`);
      if (!modeOK(p.m15Mode, q, dir)) fail.push(`15M ${q && !q.note ? q.bias.toLowerCase() : 'unknown'}`);
      const vw = vwapAt(i);
      const vwapOK = vw != null && (dir > 0 ? c > vw : c < vw);
      const emaOK = e9[i] != null && e21[i] != null && (dir > 0 ? e9[i] > e21[i] : e9[i] < e21[i]);
      const from = sw ? sw.s : Math.max(0, i - W + 1);
      let nv = 0; for (let k = from; k <= i; k++) nv += netV[k];
      const volOK = dir > 0 ? nv > 0 : nv < 0;
      const fvgOK = fvgAt[dir].some((k) => k >= from && k <= i);
      const q15 = q && !q.note && q.bias === (dir > 0 ? 'BULLISH' : 'BEARISH');
      const parts = [];
      let score = 0;
      const mom = (vwapOK ? 0.5 : 0) + (emaOK ? 0.5 : 0); score += mom; parts.push(`VWAP/EMA ${mom}`);
      if (fvgOK) { score += 1; parts.push('FVG 1'); }
      if (volOK) { score += 0.5; parts.push('vol 0.5'); }
      if (q15) { score += 0.5; parts.push('15M 0.5'); }
      if (on(p.reqVWAP) && !vwapOK) fail.push('VWAP side');
      if (on(p.reqEMA) && !emaOK) fail.push('EMA 9/21');
      if (on(p.reqVol) && !volOK) fail.push('net volume');
      if (on(p.reqFVG) && !fvgOK) fail.push('no FVG');
      const minS = Number(p.minScore);
      const grade = score >= Math.max(2.5, minS) ? 'HIGH' : score >= minS ? 'MODERATE' : null;
      if (!grade) fail.push(`score ${score}`);
      // stop
      let ref = null;
      if (p.stopRef === 'Last confirmed swing') {
        const list = dir > 0 ? swingLows : swingHighs;
        for (let k = list.length - 1; k >= 0; k--) if (list[k].confirmI <= i && (dir > 0 ? list[k].price < c : list[k].price > c)) { ref = list[k].price; break; }
      } else if (sw) ref = sw.ext;
      else { ref = dir > 0 ? Infinity : -Infinity; for (let k = from; k <= i; k++) ref = dir > 0 ? Math.min(ref, bars[k].low) : Math.max(ref, bars[k].high); }
      let stop = null, risk = null;
      if (ref != null && Number.isFinite(ref) && aI > 0) {
        stop = dir > 0 ? roundDn(ref - Number(p.stopATR) * aI) : roundUp(ref + Number(p.stopATR) * aI);
        risk = dir > 0 ? c - stop : stop - c;
        if (!(risk >= Number(p.minRiskTicks) * tick - 1e-9)) fail.push('stop too close');
        else if (risk > Number(p.maxRiskATR) * aI) fail.push('stop too far');
      } else fail.push('no valid stop');
      // room to the next opposite level
      let room = null;
      for (const lv of levels) if (lv.status === 'ACTIVE' && lv.active <= i && (dir > 0 ? lv.side === 'high' && lv.price > c : lv.side === 'low' && lv.price < c)) {
        const d = Math.abs(lv.price - c); if (room == null || d < room.d) room = { d, name: lv.name };
      }
      const roomR = room && risk > 0 ? room.d / risk : null;
      if (Number(p.minRoomR) > 0 && roomR != null && roomR < Number(p.minRoomR)) fail.push(`room ${roomR.toFixed(1)}R`);
      const { min } = clock[i];
      if (on(p.sessionFilter) && !(min >= openMin && min <= lastMin)) fail.push('outside session');
      if (i - lastSigI[dir] < Number(p.cooldown)) fail.push('cooldown');
      if (!on(dir > 0 ? p.showBuy : p.showSell)) fail.push(`${D} off`);
      return { dir, i, D, fail, grade, score, parts, stop, risk, roomR, room, trigger, sw, vwapOK, emaOK, volOK, fvgOK, entry: c };
    };

    for (let i = 0; i < nClosed; i++) {
      const b = bars[i];
      // --- swings (confirmed L candles later) ---
      const j = i - L;
      if (j >= L) {
        let isH = true, isL = true;
        for (let k = j - L; k <= j + L; k++) {
          if (k === j) continue;
          if (bars[k].high >= bars[j].high) isH = false;
          if (bars[k].low <= bars[j].low) isL = false;
        }
        if (isH) { lastSH = bars[j].high; shLevel = lastSH; shBroken = false; swingHighs.push({ price: bars[j].high, time: bars[j].time, j, confirmI: i }); if (on(p.useEQ)) eqCheck(swingHighs, 'high'); }
        if (isL) { lastSL = bars[j].low; slLevel = lastSL; slBroken = false; swingLows.push({ price: bars[j].low, time: bars[j].time, j, confirmI: i }); if (on(p.useEQ)) eqCheck(swingLows, 'low'); }
        if (swingHighs.length > 60) swingHighs.splice(0, swingHighs.length - 60);
        if (swingLows.length > 60) swingLows.splice(0, swingLows.length - 60);
      }
      let breakDir = 0, breakKind = '';
      if (!shBroken && close[i] > shLevel) { breakKind = trend === -1 ? 'CHoCH' : 'BOS'; breakDir = 1; shBroken = true; trend = 1; }
      if (!slBroken && close[i] < slLevel) { breakKind = trend === 1 ? 'CHoCH' : 'BOS'; breakDir = -1; slBroken = true; trend = -1; }

      // --- fair value gaps completed by this candle ---
      if (i >= 2) {
        const g = minFvg(i);
        if (b.low - bars[i - 2].high > 0 && b.low - bars[i - 2].high >= g) fvgAt[1].push(i);
        if (bars[i - 2].low - b.high > 0 && bars[i - 2].low - b.high >= g) fvgAt[-1].push(i);
        for (const d of [1, -1]) if (fvgAt[d].length > 50) fvgAt[d].shift();
      }

      // --- liquidity levels + sweeps (same rules as the toolkit) ---
      const swept = { 1: [], '-1': [] };
      if (i >= 1) {
        while (eqQueue.length && eqQueue[0].active <= i) {
          const lv = eqQueue.shift();
          if (!levels.some((x) => x.status === 'ACTIVE' && x.side === lv.side && Math.abs(x.price - lv.price) <= tol && /EQ/.test(x.name))) addLevel(lv);
        }
        while (psPtr < sessionsDone.length && sessionsDone[psPtr].endI <= i) {
          const s2 = sessionsDone[psPtr++];
          if (!on(p.usePS)) continue;
          retire('PSH', i); retire('PSL', i);
          addLevel({ name: 'PSH', side: 'high', price: s2.hi, active: s2.endI });
          addLevel({ name: 'PSL', side: 'low', price: s2.lo, active: s2.endI });
        }
        if (on(p.usePD) && pdhRaw[i] != null && pdhRaw[i] !== pdhRaw[i - 1]) {
          retire('PDH', i); retire('PDL', i);
          addLevel({ name: 'PDH', side: 'high', price: pdhRaw[i], active: i });
          addLevel({ name: 'PDL', side: 'low', price: pdlRaw[i], active: i });
        }
        for (const lv of levels) {
          if (lv.status !== 'ACTIVE' || lv.active > i) continue;
          if (lv.side === 'high') {
            if (b.close > lv.price) { lv.status = 'BROKEN'; lv.endI = i; }
            else if (b.high > lv.price) { lv.status = 'SWEPT'; lv.endI = i; swept[-1].push(lv); }
          } else {
            if (b.close < lv.price) { lv.status = 'BROKEN'; lv.endI = i; }
            else if (b.low < lv.price) { lv.status = 'SWEPT'; lv.endI = i; swept[1].push(lv); }
          }
        }
        if (levels.length > 200) levels.splice(0, levels.length - 200);
        for (const side of ['high', 'low']) {
          const act = levels.filter((x) => x.status === 'ACTIVE' && /EQ/.test(x.name) && x.side === side);
          for (let k = 0; k < act.length - 12; k++) { act[k].status = 'DROPPED'; act[k].endI = i; }
        }
      }

      // --- pending sweeps: new, updated, failed or expired ---
      for (const d of [1, -1]) {
        const ps = pend[d];
        if (ps) {
          if (i - ps.s > W) pend[d] = null;
          else if (d > 0 ? close[i] < ps.level : close[i] > ps.level) pend[d] = null; // closed back through: failed
          else ps.ext = d > 0 ? Math.min(ps.ext, b.low) : Math.max(ps.ext, b.high);
        }
        if (swept[d].length) {
          const names = [...new Set(swept[d].map((x) => x.name))].join('+');
          const level = d > 0 ? Math.min(...swept[d].map((x) => x.price)) : Math.max(...swept[d].map((x) => x.price));
          pend[d] = { s: i, ext: d > 0 ? b.low : b.high, names, level };
        }
      }

      // --- setups completed on this candle ---
      for (const d of [1, -1]) {
        let sw = null, trigger = null;
        if (on(p.reqSweep) && on(p.reqBreak)) { if (breakDir === d && pend[d]) { sw = pend[d]; trigger = `${sw.names} sweep → ${breakKind}`; } }
        else if (on(p.reqSweep)) { if (pend[d] && pend[d].s === i) { sw = pend[d]; trigger = `${sw.names} sweep`; } }
        else if (on(p.reqBreak)) { if (breakDir === d) trigger = breakKind; }
        if (!trigger) continue;
        const ev = evaluate(d, i, sw, trigger);
        if (sw) pend[d] = null; // one decision per sweep
        lastCheck[d] = ev;
        if (audit) checks.push({ i, dir: d, fail: ev.fail, score: ev.score, trigger });
        if (ev.fail.length) continue;
        lastSigI[d] = i;
        const r = ev.risk, e = ev.entry;
        const sig = { ...ev, time: b.time, tp: [1, 2, 3].map((k) => e + d * k * r), end: null, endWhy: null };
        signals.push(sig);
        active.push(sig);
        (d > 0 ? buyOut : sellOut)[i] = e;
      }

      // --- running plans: stop first, then 3R, then the end of the cash session (closed candles only) ---
      for (let k = active.length - 1; k >= 0; k--) {
        const s = active[k];
        if (i === s.i) continue;
        const d = s.dir, cl = clock[i];
        let why = null, endI = i;
        if (cl.date !== clock[s.i].date || cl.min >= closeMin) { why = 'session end'; endI = i - 1; }
        else if (d > 0 ? b.low <= s.stop : b.high >= s.stop) why = 'stop';
        else if (d > 0 ? b.high >= s.tp[2] : b.low <= s.tp[2]) why = '3R';
        if (why) { s.end = endI; s.endWhy = why; active.splice(k, 1); }
      }

      // --- dashboard state (last closed candle; every candle in audit mode) ---
      if ((audit && i >= (p.__stateFrom ?? 0)) || i === nClosed - 1) {
        const rows = [];
        rows.push({ label: 'Readings', value: `closed ${hm(b.time)} NY`, header: true });
        rows.push({ label: '1H bias', value: readOf(h1, i), color: '#d1d4dc' });
        rows.push({ label: '15M bias', value: readOf(m15, i), color: '#d1d4dc' });
        const pd = pend[1] && pend[-1] ? (pend[1].s >= pend[-1].s ? 1 : -1) : pend[1] ? 1 : pend[-1] ? -1 : 0;
        if (pd) rows.push({ label: 'Liquidity sweep', value: `${pd > 0 ? 'sell-side' : 'buy-side'} ${pend[pd].names}, ${i - pend[pd].s} candles ago: waiting for ${pd > 0 ? 'break up' : 'break down'}`, color: pd > 0 ? '#26a69a' : '#ef5350' });
        else rows.push({ label: 'Liquidity sweep', value: 'none pending', color: '#9598a1' });
        const vw = vwapAt(i);
        rows.push({ label: 'VWAP', value: vw == null ? 'n/a' : `${close[i] >= vw ? 'above' : 'below'} (${(close[i] - vw).toFixed(1)} pts)`, color: '#d1d4dc' });
        rows.push({ label: 'EMA 9 / 21', value: e9[i] == null || e21[i] == null ? 'n/a' : e9[i] > e21[i] ? '9 above 21' : '9 below 21', color: '#d1d4dc' });
        const from = pd ? pend[pd].s : Math.max(0, i - W + 1);
        let nv = 0, tv = 0; for (let k = from; k <= i; k++) { nv += netV[k]; tv += bars[k].volume || 0; }
        rows.push({ label: pd ? 'Net volume since sweep (est.)' : `Net volume last ${W} (est.)`, value: tv > 0 ? `${nv >= 0 ? '+' : ''}${((nv / tv) * 100).toFixed(0)}%` : 'n/a', color: '#d1d4dc' });
        const fb = fvgAt[1].some((k) => k >= from), fs = fvgAt[-1].some((k) => k >= from);
        rows.push({ label: pd ? 'FVG since sweep' : `FVG last ${W}`, value: fb && fs ? 'bull + bear' : fb ? 'bullish' : fs ? 'bearish' : 'none', color: '#d1d4dc' });
        if (pd) {
          const pre = evaluate(pd, i, pend[pd], 'preview');
          rows.push({ label: 'Setup score if it breaks now', value: `${pre.score} / 3 (${pre.parts.filter((x) => !/ 0$/.test(x)).join(', ') || 'nothing'})`, color: '#d1d4dc' });
        } else rows.push({ label: 'Setup score', value: 'no setup in progress', color: '#9598a1' });
        rows.push({ label: 'Signal', value: '', header: true });
        const last = signals[signals.length - 1];
        if (last) rows.push({ label: `Last: ${last.D} ${last.grade}`, value: `${hm(last.time)} NY, entry ${last.entry.toFixed(2)}, stop ${last.stop.toFixed(2)} (${last.risk.toFixed(1)} pts)${last.end != null ? `, ended: ${last.endWhy}` : last.i === i ? ', new' : ', running'}`, color: last.dir > 0 ? '#00e676' : '#ff1744' });
        const lc = [lastCheck[1], lastCheck[-1]].filter(Boolean).sort((a, c2) => c2.i - a.i)[0];
        if (lc && lc.fail.length) rows.push({ label: 'Last check', value: `${lc.D} ${hm(bars[lc.i].time)}: NO TRADE (${lc.fail.slice(0, 3).join(', ')})`, color: '#e0b341' });
        else if (!last) rows.push({ label: 'Status', value: 'NO TRADE: waiting for a setup', color: '#9598a1' });
        if (audit) states[i] = JSON.stringify(rows);
        if (i === nClosed - 1) panelRows = rows;
      }
    }

    // ===== drawing =====
    const lastTime = bars[n - 1].time;
    for (const s of signals) {
      const up = s.dir > 0;
      markers.push({ time: s.time, position: up ? 'belowBar' : 'aboveBar', shape: up ? 'arrowUp' : 'arrowDown', color: up ? '#00e676' : '#ff1744', text: `${s.D} ${s.grade === 'HIGH' ? 'H' : 'M'} · ${s.trigger.replace(' sweep → ', '→').replace(' sweep', ' sweep')}` });
    }
    const showN = Math.max(0, Number(p.showLevels));
    for (const s of showN > 0 ? signals.slice(-showN) : []) {
      const to = s.end != null ? bars[s.end].time : lastTime;
      segments.push({ from: s.time, to, price: s.entry, color: '#d1d4dc', dashed: false });
      segments.push({ from: s.time, to, price: s.stop, color: '#ff1744', dashed: false });
      s.tp.forEach((tpx, k) => segments.push({ from: s.time, to, price: tpx, color: k === 1 ? '#00e676' : 'rgba(0,230,118,0.55)', dashed: true }));
    }
    // Optional preview on the FORMING candle: grey, labelled, never counted as a signal.
    if (forming && on(p.showPreview)) {
      const lc = close[n - 1];
      if (pend[1] && !shBroken && lc > shLevel) markers.push({ time: bars[n - 1].time, position: 'belowBar', shape: 'circle', color: '#787b86', text: 'BUY? forming, not confirmed' });
      if (pend[-1] && !slBroken && lc < slLevel) markers.push({ time: bars[n - 1].time, position: 'aboveBar', shape: 'circle', color: '#787b86', text: 'SELL? forming, not confirmed' });
    }
    markers.sort((a, c) => a.time - c.time);
    const POS = { 'Bottom right': 'bottom-right', 'Bottom left': 'bottom-left', 'Top left': 'top-left', 'Top right': 'top-right' };
    const res = { buy: buyOut, sell: sellOut, markers, segments };
    if (on(p.showPanel) && panelRows) res.panel = { title: 'NQ1! signal prototype · paper only', position: POS[p.panelPos] || 'bottom-right', rows: panelRows };
    if (audit) {
      res._signals = signals.map((s) => ({ i: s.i, time: s.time, dir: s.dir, grade: s.grade, score: s.score, parts: s.parts, trigger: s.trigger, entry: s.entry, stop: s.stop, risk: s.risk, tp: s.tp, roomR: s.roomR, end: s.end, endWhy: s.endWhy, h1: h1.per[s.i] && h1.per[s.i].bias, m15: m15.per[s.i] && m15.per[s.i].bias, vwapOK: s.vwapOK, emaOK: s.emaOK, volOK: s.volOK, fvgOK: s.fvgOK, sweep: s.sw ? s.sw.names : null, atr: atr[s.i] }));
      res._states = states;
      res._nClosed = nClosed;
      res._checks = checks;
    }
    return res;
  },
};
