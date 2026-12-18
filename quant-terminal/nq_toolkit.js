// NQ1! Toolkit for Quant Terminal (port of pine/nq_toolkit.pine). Visual tool only, not a tested edge.
// Everything on the price chart. Net volume lives in nq_net_volume.js (its own pane).
// Toggles are On/Off dropdowns.
//
// What changed vs the Pine version (the format only has lines + markers):
//   - FVG boxes  -> filled zones via the `boxes` result (needs the BoxLayer patch in Quant Terminal's
//                   public/js/chart.js, added 18 Dec 2026; without it the zones just don't show).
//   - BOS/CHoCH  -> dotted line from the broken swing to the breaking candle + marker (`segments`).
//   - Dashboard  -> `panel` (top-right), needs the same chart.js patch. Readings, not signals.
//     "Market Condition" combines 4 separate groups (structure x2, trend, VWAP, volume x0.5) plus a
//     consolidation check, all on the LAST CLOSED candle so it doesn't flicker. Rows marked (live)
//     move with the forming candle.
//   - 18 Dec 2026 additions: higher-timeframe reading, liquidity (equal highs/lows, PDH/PDL, previous
//     session H/L, sweeps), FVG lifecycle, US session opening range, Setup Conditions, sectioned dashboard.
//     Everything that can be "confirmed" uses CLOSED candles only (see comments at each block).
//   - VWAP resets at the US cash open (9:30 New York = 15:30 Amsterdam) by default, or at the
//     futures session start (18:00 New York = 00:00 Amsterdam). PDH/PDL use the futures session,
//     like TradingView's daily NQ1! bar.

const on = (v) => v === 'On' || Number(v) === 1;
const T = (key, label, def = 'On') => ({ key, label, type: 'select', options: ['On', 'Off'], default: def });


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

// New York wall clock per bar: date (YYYY-MM-DD) and minutes since midnight. Intl handles daylight saving.
function nyClock(bars) {
  const fmt = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
  return bars.map((b) => {
    const parts = fmt.formatToParts(new Date((b.time > 1e12 ? b.time : b.time * 1000)));
    const get = (t) => parts.find((x) => x.type === t).value;
    return { date: `${get('year')}-${get('month')}-${get('day')}`, min: (Number(get('hour')) % 24) * 60 + Number(get('minute')) };
  });
}
const hhmmToMin = (v) => { const x = Math.max(0, Math.round(Number(v) || 0)); return Math.floor(x / 100) * 60 + (x % 100); };

// Higher-timeframe candles built from the chart's CLOSED candles only. A higher-timeframe candle is
// used only once it is complete, so its readings never change afterwards (no repainting).
const HTF_SEC = { '30m': 1800, '1h': 3600, '2h': 7200, '4h': 14400 };
function buildHTF(bars, nClosed, step, htf, dayKeys) {
  const out = [];
  let cur = null, key = null;
  const keyOf = (i) => (htf === '1D (futures day)' ? dayKeys[i] : Math.floor(bars[i].time / HTF_SEC[htf]));
  for (let i = 0; i < nClosed; i++) {
    const k = keyOf(i), b = bars[i];
    if (k !== key) {
      cur = { key: k, time: b.time, open: b.open, high: b.high, low: b.low, close: b.close, lastI: i };
      out.push(cur); key = k;
    } else {
      cur.high = Math.max(cur.high, b.high); cur.low = Math.min(cur.low, b.low); cur.close = b.close; cur.lastI = i;
    }
  }
  // The oldest bucket is incomplete when the chart data starts after its start (or always, for futures days).
  if (out.length && (htf === '1D (futures day)' || bars[0].time > out[0].key * HTF_SEC[htf])) out.shift();
  // Drop the newest bucket unless it is finished: a later chart candle (even the forming one) is in a new
  // bucket, or (time-based buckets) the last closed chart candle ends exactly at the bucket's end.
  if (out.length) {
    const last = out[out.length - 1];
    const laterBarNewKey = nClosed < bars.length && keyOf(nClosed) !== last.key;
    const timeDone = htf !== '1D (futures day)' && bars[nClosed - 1].time + step >= (last.key + 1) * HTF_SEC[htf];
    if (!laterBarNewKey && !timeDone) out.pop();
  }
  return out;
}

// Structure + EMA reading of a set of (complete) candles. Same rules as the chart: L-left/L-right pivots,
// HH/HL/LH/LL, and a CLOSE beyond the last swing weakens it.
function readTrend(hb, L) {
  const res = { structure: 'NEUTRAL', ema: 'NEUTRAL', bias: 'NEUTRAL', note: '' };
  if (hb.length < 2 * L + 2) { res.note = `need ${2 * L + 2} candles`; return res; }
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
  }
  if (hType && lType) {
    if (hType === 'HH' && lType === 'HL') res.structure = lBroken ? 'TRANSITIONING' : 'BULLISH';
    else if (hType === 'LH' && lType === 'LL') res.structure = hBroken ? 'TRANSITIONING' : 'BEARISH';
    else res.structure = 'TRANSITIONING';
  }
  const c = hb.map((b) => b.close), e9 = ema(c, 9), e21 = ema(c, 21), a = atrRma(hb, 14);
  const m = hb.length - 1;
  if (e9[m] != null && e21[m] != null) {
    const dead = 0.1 * (a[m] || 0), sg = (k) => (e9[k] - e21[k] > dead ? 1 : e9[k] - e21[k] < -dead ? -1 : 0);
    const now = sg(m);
    let flipped = false;
    for (let k = Math.max(21, m - 2); k < m; k++) if (e9[k] != null && sg(k) !== 0 && sg(k) !== now) flipped = true;
    res.ema = flipped ? 'TRANSITIONING' : now > 0 ? 'BULLISH' : now < 0 ? 'BEARISH' : 'NEUTRAL';
  }
  const s = res.structure, e = res.ema;
  if ((s === 'BULLISH' && e === 'BEARISH') || (s === 'BEARISH' && e === 'BULLISH')) res.bias = 'TRANSITIONING';
  else if (s === 'BULLISH' || s === 'BEARISH') res.bias = s;               // structure leads; EMA neutral/transitioning doesn't flip it
  else if (s === 'TRANSITIONING') res.bias = 'TRANSITIONING';
  else res.bias = e === 'BULLISH' || e === 'BEARISH' ? e : 'NEUTRAL';      // no structure yet: fall back to EMA
  return res;
}

export default {
  name: 'NQ1! Toolkit',
  overlay: true,
  inputs: [
    T('showVWAP', 'Show VWAP'),
    { key: 'vwapAnchor', label: 'VWAP starts at', type: 'select', options: ['US cash open (15:30 NL)', 'Futures session (00:00 NL)'], default: 'US cash open (15:30 NL)' },
    { key: 'band1', label: 'VWAP band 1 x stdev (0 = off)', type: 'float', default: 0, min: 0 },
    { key: 'band2', label: 'VWAP band 2 x stdev (0 = off)', type: 'float', default: 0, min: 0 },
    { key: 'band3', label: 'VWAP band 3 x stdev (0 = off)', type: 'float', default: 0, min: 0 },
    T('showEMA9', 'Show EMA 9'),
    T('showEMA21', 'Show EMA 21'),
    T('showPDH', 'Show Previous Day High'),
    T('showPDL', 'Show Previous Day Low'),
    T('showMS', 'Show HH / HL / LH / LL'),
    { key: 'swingLen', label: 'Swing sensitivity (bars each side)', type: 'int', default: 5, min: 1, max: 50 },
    T('showBOS', 'Show BOS'),
    T('showCHoCH', 'Show CHoCH'),
    T('showBullFVG', 'Show bullish FVGs'),
    T('showBearFVG', 'Show bearish FVGs'),
    { key: 'fvgMinATR', label: 'FVG minimum size (x ATR)', type: 'float', default: 0.15, min: 0 },
    { key: 'fvgMaxBars', label: 'FVG max length in bars (0 = until filled)', type: 'int', default: 0, min: 0 },
    T('fvgKeepFilled', 'Keep filled FVGs (faded)', 'Off'),
    { key: 'fvgMaxOpen', label: 'Max open FVGs per side', type: 'int', default: 5, min: 1, max: 50 },
    T('fvgMarkers', 'FVG text markers', 'Off'),
    T('showPanel', 'Show dashboard'),
    { key: 'consolLen', label: 'Consolidation: look-back (bars)', type: 'int', default: 20, min: 5, max: 200 },
    { key: 'consolRangeATR', label: 'Consolidation: max range (x ATR)', type: 'float', default: 3.5, min: 0.5 },
    { key: 'consolVwapCrosses', label: 'Consolidation: VWAP crosses (choppy at)', type: 'int', default: 4, min: 1 },
    { key: 'consolEmaCrosses', label: 'Consolidation: EMA 9/21 crosses (choppy at)', type: 'int', default: 2, min: 1 },
    { key: 'consolEmaFlatATR', label: 'Consolidation: EMA 21 flat if move < (x ATR)', type: 'float', default: 1.0, min: 0 },
    { key: 'neutralATR', label: 'Neutral zone around VWAP / EMA gap (x ATR)', type: 'float', default: 0.1, min: 0 },
    { key: 'volNeutralPct', label: 'Net volume neutral below (% of volume)', type: 'float', default: 10, min: 0 },
    { key: 'atrLen', label: 'ATR length (for FVG filter)', type: 'int', default: 14, min: 1 },
    { key: 'tickSize', label: 'Tick size (NQ = 0.25)', type: 'float', default: 0.25, min: 0.0001 },
    // --- Higher timeframe ---
    T('showHTF', 'Higher timeframe: show reading'),
    { key: 'htf', label: 'Higher timeframe', type: 'select', options: ['30m', '1h', '2h', '4h', '1D (futures day)'], default: '1h' },
    { key: 'htfSwingLen', label: 'Higher timeframe: swing sensitivity (bars each side)', type: 'int', default: 5, min: 1, max: 20 },
    // --- US session ---
    { key: 'cashOpen', label: 'US cash open, New York time (HHMM)', type: 'int', default: 930, min: 0, max: 2359 },
    { key: 'cashClose', label: 'US cash close, New York time (HHMM)', type: 'int', default: 1600, min: 0, max: 2359 },
    { key: 'orMinutes', label: 'Opening range length (minutes)', type: 'int', default: 15, min: 1, max: 240 },
    T('showORH', 'Show opening range high'),
    T('showORL', 'Show opening range low'),
    T('showPSH', 'Show previous session high'),
    T('showPSL', 'Show previous session low'),
    // --- Liquidity ---
    T('liqEQH', 'Liquidity: equal highs', 'Off'),
    T('liqEQL', 'Liquidity: equal lows', 'Off'),
    T('liqPD', 'Liquidity: previous day high/low'),
    T('liqPS', 'Liquidity: previous session high/low'),
    T('showSweeps', 'Show liquidity sweep markers'),
    { key: 'eqTolTicks', label: 'Equal highs/lows tolerance (ticks)', type: 'int', default: 8, min: 0, max: 200 },
    { key: 'sweepRecent', label: 'Sweep counts as recent for (bars)', type: 'int', default: 10, min: 1, max: 100 },
    // --- FVG lifecycle ---
    T('fvgOnlyFresh', 'FVG: show only fresh', 'Off'),
    T('fvgShowPartial', 'FVG: show partially mitigated'),
    { key: 'fvgMaxHistory', label: 'FVG: max historical (mitigated/invalidated) zones', type: 'int', default: 15, min: 0, max: 200 },
    { key: 'fvgMinTicks', label: 'FVG minimum size (ticks)', type: 'int', default: 4, min: 0 },
    // --- Setup conditions ---
    T('showSetup', 'Dashboard: setup conditions'),
  ],
  outputs: [
    { key: 'vwap', label: 'VWAP', kind: 'line', color: '#2962ff' },
    { key: 'up1', label: 'VWAP +1', kind: 'line', color: '#4caf50' },
    { key: 'lo1', label: 'VWAP -1', kind: 'line', color: '#4caf50' },
    { key: 'up2', label: 'VWAP +2', kind: 'line', color: '#808000' },
    { key: 'lo2', label: 'VWAP -2', kind: 'line', color: '#808000' },
    { key: 'up3', label: 'VWAP +3', kind: 'line', color: '#008080' },
    { key: 'lo3', label: 'VWAP -3', kind: 'line', color: '#008080' },
    { key: 'ema9', label: 'EMA 9', kind: 'line', color: '#9c27b0' },
    { key: 'ema21', label: 'EMA 21', kind: 'line', color: '#ff9800' },
    { key: 'pdh', label: 'PDH', kind: 'line', color: '#f23645' },
    { key: 'pdl', label: 'PDL', kind: 'line', color: '#00e676' },
    { key: 'orh', label: 'Opening range high', kind: 'line', color: '#e0b341' },
    { key: 'orl', label: 'Opening range low', kind: 'line', color: '#e0b341' },
    { key: 'psh', label: 'Previous session high', kind: 'line', color: '#ff8a80' },
    { key: 'psl', label: 'Previous session low', kind: 'line', color: '#69f0ae' },
  ],

  calc(bars, p) {
    const n = bars.length;
    const nul = () => new Array(n).fill(null);
    const close = bars.map((b) => b.close);
    const day = sessionKeys(bars, 18 * 60); // futures session, for PDH/PDL
    const vDay = p.vwapAnchor === 'Futures session (00:00 NL)' ? day : sessionKeys(bars, hhmmToMin(p.cashOpen));
    const markers = [];
    // Is the newest bar still forming? (its period hasn't ended yet). Swings, BOS/CHoCH and new FVGs
    // only use CLOSED bars, so nothing appears on the live candle and then vanishes.
    // Bar length = smallest gap between recent bars. (Just using the last two bars broke right after the
    // daily 17:00-18:00 halt and weekends: the gap looked like the bar length.)
    let step = 0;
    for (let k = Math.max(1, n - 50); k < n; k++) { const g = bars[k].time - bars[k - 1].time; if (g > 0 && (step === 0 || g < step)) step = g; }
    const forming = n > 0 && step > 0 && bars[n - 1].time + step > Date.now() / 1000;
    const nClosed = forming ? n - 1 : n;
    const BULL = '#26a69a', BEAR = '#ef5350';

    // --- VWAP (hlc3) + stdev bands, reset each session ---
    const vwap = nul(), vwapRaw = nul(), up = [nul(), nul(), nul()], lo = [nul(), nul(), nul()];
    const mults = [p.band1, p.band2, p.band3].map(Number);
    let sPV = 0, sV = 0, sP2V = 0;
    for (let i = 0; i < n; i++) {
      if (i === 0 || vDay[i] !== vDay[i - 1]) { sPV = 0; sV = 0; sP2V = 0; }
      const b = bars[i], src = (b.high + b.low + b.close) / 3, v = b.volume || 0;
      sPV += src * v; sV += v; sP2V += src * src * v;
      // First bar of a session stays blank so the line doesn't draw a vertical jump from yesterday.
      if (sV === 0 || i === 0 || vDay[i] !== vDay[i - 1]) continue;
      const vw = sPV / sV, sd = Math.sqrt(Math.max(0, sP2V / sV - vw * vw));
      vwapRaw[i] = vw; // used by the dashboard even when the VWAP line is hidden
      if (!on(p.showVWAP)) continue;
      vwap[i] = vw;
      mults.forEach((m, k) => { if (m > 0) { up[k][i] = vw + sd * m; lo[k][i] = vw - sd * m; } });
    }

    // --- EMAs ---
    const e9 = ema(close, 9), e21 = ema(close, 21);

    // --- Previous session high/low (only known after that session ended: no look-ahead) ---
    const pdh = nul(), pdl = nul(), pdhRaw = nul(), pdlRaw = nul(); // *Raw: always filled, for liquidity
    let curH = -Infinity, curL = Infinity, prevH = null, prevL = null;
    for (let i = 0; i < n; i++) {
      if (i > 0 && day[i] !== day[i - 1]) {
        prevH = curH; prevL = curL;
        curH = bars[i].high; curL = bars[i].low;
        pdhRaw[i] = prevH; pdlRaw[i] = prevL;
        continue; // blank on the session's first bar: a clean step, no diagonal
      }
      curH = Math.max(curH, bars[i].high); curL = Math.min(curL, bars[i].low);
      pdhRaw[i] = prevH; pdlRaw[i] = prevL;
      if (on(p.showPDH)) pdh[i] = prevH;
      if (on(p.showPDL)) pdl[i] = prevL;
    }

    // --- Swings, HH/HL/LH/LL, BOS/CHoCH ---
    // A swing at bar j is confirmed at bar j+L (L bars each side), so we only use it from then on.
    const L = Math.max(1, Number(p.swingLen));
    let lastSH = null, lastSL = null, shLevel = null, slLevel = null, shBroken = true, slBroken = true, trend = 0;
    let shTime = null, slTime = null, lastHighType = '', lastLowType = '', lastBreak = null;
    const swingHighs = [], swingLows = []; // { price, time, j, confirmI } for equal highs/lows
    let lastHHConfirm = -1, lastLLConfirm = -1; // bar where the newest HH / LL became known
    const segments = [];
    for (let i = 0; i < nClosed; i++) {
      const j = i - L;
      if (j >= L) {
        let isH = true, isL = true;
        for (let k = j - L; k <= j + L; k++) {
          if (k === j) continue;
          if (bars[k].high >= bars[j].high) isH = false;
          if (bars[k].low <= bars[j].low) isL = false;
        }
        if (isH) {
          const hh = lastSH === null || bars[j].high > lastSH;
          if (on(p.showMS)) markers.push({ time: bars[j].time, position: 'aboveBar', shape: 'circle', color: hh ? BULL : BEAR, text: hh ? 'HH' : 'LH' });
          lastSH = bars[j].high; shLevel = lastSH; shTime = bars[j].time; shBroken = false; lastHighType = hh ? 'HH' : 'LH';
          if (hh) lastHHConfirm = i;
          swingHighs.push({ price: bars[j].high, time: bars[j].time, j, confirmI: i });
        }
        if (isL) {
          const hl = lastSL === null || bars[j].low > lastSL;
          if (on(p.showMS)) markers.push({ time: bars[j].time, position: 'belowBar', shape: 'circle', color: hl ? BULL : BEAR, text: hl ? 'HL' : 'LL' });
          lastSL = bars[j].low; slLevel = lastSL; slTime = bars[j].time; slBroken = false; lastLowType = hl ? 'HL' : 'LL';
          if (!hl) lastLLConfirm = i;
          swingLows.push({ price: bars[j].low, time: bars[j].time, j, confirmI: i });
        }
      }
      if (!shBroken && close[i] > shLevel) {
        const choch = trend === -1;
        if ((choch && on(p.showCHoCH)) || (!choch && on(p.showBOS))) {
          markers.push({ time: bars[i].time, position: 'belowBar', shape: 'arrowUp', color: BULL, text: choch ? 'CHoCH' : 'BOS' });
          segments.push({ from: shTime, to: bars[i].time, price: shLevel, color: BULL, dashed: true });
        }
        lastBreak = { up: true, kind: choch ? 'CHoCH' : 'BOS', i, level: shLevel };
        shBroken = true; trend = 1;
      }
      if (!slBroken && close[i] < slLevel) {
        const choch = trend === 1;
        if ((choch && on(p.showCHoCH)) || (!choch && on(p.showBOS))) {
          markers.push({ time: bars[i].time, position: 'aboveBar', shape: 'arrowDown', color: BEAR, text: choch ? 'CHoCH' : 'BOS' });
          segments.push({ from: slTime, to: bars[i].time, price: slLevel, color: BEAR, dashed: true });
        }
        lastBreak = { up: false, kind: choch ? 'CHoCH' : 'BOS', i, level: slLevel };
        slBroken = true; trend = -1;
      }
    }

    // --- Fair Value Gaps (3-candle definition unchanged) with a lifecycle ---
    //   FRESH               price hasn't come back into the zone
    //   PARTIALLY MITIGATED price has traded into the zone, not through it (a wick counts; can't be undone)
    //   FULLY MITIGATED     price traded all the way through the zone, but the candle CLOSED back on its side
    //   INVALIDATED         a candle CLOSED beyond the far side (bull gap: close below bottom)
    // Full mitigation and invalidation are only decided on CLOSED candles, so a zone never ends on the live
    // candle and then comes back. Expired = older than "max length in bars".
    const atr = atrRma(bars, Math.max(1, Number(p.atrLen)));
    const tick = Math.max(1e-9, Number(p.tickSize) || 0.25);
    const minFrac = Number(p.fvgMinATR);
    const minTicksPts = Math.max(0, Number(p.fvgMinTicks)) * tick;
    const maxBars = Math.max(0, Number(p.fvgMaxBars));
    const maxOpen = Math.max(1, Number(p.fvgMaxOpen));
    const FILL = { bull: 'rgba(38,166,154,0.18)', bear: 'rgba(239,83,80,0.18)' };
    const EDGE = { bull: 'rgba(38,166,154,0.45)', bear: 'rgba(239,83,80,0.45)' };
    const PART = { bull: 'rgba(38,166,154,0.09)', bear: 'rgba(239,83,80,0.09)' };
    const FADED = { bull: 'rgba(38,166,154,0.05)', bear: 'rgba(239,83,80,0.05)' };
    const INVAL = 'rgba(150,150,150,0.07)';
    const openGaps = { bull: [], bear: [] };
    const closed = [];
    for (let i = 2; i < n; i++) {
      const b = bars[i], minGap = Math.max(minFrac * (atr[i] || 0), minTicksPts);
      const isClosed = i < nClosed;
      for (const side of ['bull', 'bear']) {
        openGaps[side] = openGaps[side].filter((g) => {
          let end = null;
          if (side === 'bull') {
            if (isClosed && b.close < g.bottom) end = 'INVALIDATED';
            else if (isClosed && b.low <= g.bottom) end = 'FULLY MITIGATED';
            else if (b.low <= g.top && g.status === 'FRESH') g.status = 'PARTIALLY MITIGATED';
          } else {
            if (isClosed && b.close > g.top) end = 'INVALIDATED';
            else if (isClosed && b.high >= g.top) end = 'FULLY MITIGATED';
            else if (b.high >= g.bottom && g.status === 'FRESH') g.status = 'PARTIALLY MITIGATED';
          }
          if (!end && isClosed && maxBars > 0 && i - g.start > maxBars) end = 'EXPIRED';
          if (!end) return true;
          g.status = end;
          if (on(p.fvgKeepFilled)) closed.push({ ...g, to: b.time, color: end === 'INVALIDATED' ? INVAL : FADED[side] });
          return false;
        });
      }
      const bullGap = b.low - bars[i - 2].high, bearGap = bars[i - 2].low - b.high;
      const add = (side, top, bottom) => {
        openGaps[side].push({ side, from: bars[i - 2].time, start: i, top, bottom, status: 'FRESH' });
        if (openGaps[side].length > maxOpen) { // oldest open zone ends here instead of vanishing from history
          const old = openGaps[side].shift(); old.status = 'EXPIRED';
          if (on(p.fvgKeepFilled)) closed.push({ ...old, to: b.time, color: FADED[side] });
        }
      };
      const closedBar = isClosed; // candle 3 must have closed before a gap counts
      if (closedBar && on(p.showBullFVG) && bullGap > 0 && bullGap >= minGap) {
        add('bull', b.low, bars[i - 2].high);
        if (on(p.fvgMarkers)) markers.push({ time: bars[i - 1].time, position: 'belowBar', shape: 'square', color: BULL, text: 'FVG' });
      }
      if (closedBar && on(p.showBearFVG) && bearGap > 0 && bearGap >= minGap) {
        add('bear', bars[i - 2].low, b.high);
        if (on(p.fvgMarkers)) markers.push({ time: bars[i - 1].time, position: 'aboveBar', shape: 'square', color: BEAR, text: 'FVG' });
      }
    }
    const lastTime = n ? bars[n - 1].time : 0;
    const showGap = (g) => g.status === 'FRESH' || (g.status === 'PARTIALLY MITIGATED' && on(p.fvgShowPartial) && !on(p.fvgOnlyFresh));
    const styleOf = (g) => (g.status === 'FRESH' ? { color: FILL[g.side], borderColor: EDGE[g.side] } : { color: PART[g.side] });
    const boxes = [
      ...(on(p.fvgOnlyFresh) ? [] : closed.slice(-Math.max(0, Number(p.fvgMaxHistory)))),
      ...[...openGaps.bull, ...openGaps.bear].filter(showGap).map((g) => ({ ...g, to: lastTime, ...styleOf(g) })),
    ].map(({ from, to, top, bottom, color, borderColor }) => ({ from, to, top, bottom, color, ...(borderColor ? { borderColor } : {}) }));


    // ===== Market reading (all on the LAST CLOSED candle, so nothing here repaints or flickers) =====
    // Structure state. shBroken / slBroken were set only by CLOSES beyond a CONFIRMED swing (loop above).
    //   HH + HL, last swing low not closed below      -> BULLISH            (+2)
    //   HH + HL, but a close below that last HL        -> WEAKENING BULLISH  ( 0)
    //   LH + LL, last swing high not closed above      -> BEARISH            (-2)
    //   LH + LL, but a close above that last LH        -> WEAKENING BEARISH  ( 0)
    //   anything else (HH+LL, LH+HL)                   -> TRANSITIONAL       ( 0)
    let structState = 'NOT ENOUGH SWINGS', S = 0;
    if (lastHighType && lastLowType) {
      if (lastHighType === 'HH' && lastLowType === 'HL') {
        if (slBroken) structState = 'WEAKENING BULLISH'; else { structState = 'BULLISH'; S = 2; }
      } else if (lastHighType === 'LH' && lastLowType === 'LL') {
        if (shBroken) structState = 'WEAKENING BEARISH'; else { structState = 'BEARISH'; S = -2; }
      } else structState = `TRANSITIONAL (${lastHighType} + ${lastLowType})`;
    }

    const ci = nClosed - 1; // last closed candle
    const aC = ci >= 0 ? atr[ci] || 0 : 0;
    const neutral = Number(p.neutralATR) * aC;
    const sgn = (x, dead) => (x > dead ? 1 : x < -dead ? -1 : 0);
    const lastDefined = (arr, upTo) => { for (let k = upTo; k >= 0; k--) if (arr[k] != null) return arr[k]; return null; };
    const sessionNet = (upTo) => {
      let net = 0, tot = 0;
      for (let k = upTo; k >= 0 && vDay[k] === vDay[upTo]; k--) {
        const b = bars[k], r = b.high - b.low, v = b.volume || 0;
        tot += v; if (r > 0) net += v * ((b.close - b.low) - (b.high - b.close)) / r;
      }
      return tot > 0 ? (net / tot) * 100 : null; // % of session volume, estimated
    };

    // Groups. Related readings (price vs VWAP, EMA 9 vs 21, price vs EMA) are NOT stacked: one vote per group.
    let T = 0, V = 0, VOL = 0;
    if (ci >= 1) {
      if (e9[ci] != null && e21[ci] != null) T = sgn(e9[ci] - e21[ci], neutral);
      const vwC = lastDefined(vwapRaw, ci);
      if (vwC != null) V = sgn(close[ci] - vwC, neutral);
      const nv = sessionNet(ci);
      if (nv != null) VOL = sgn(nv, Number(p.volNeutralPct));
    }

    // Consolidation (closed candles only). Needs a NARROW RANGE plus at least 2 of 3 chop signs,
    // so a normal pullback inside a trend (which usually still has range and a sloped EMA) doesn't count.
    const N = Math.max(5, Number(p.consolLen));
    let consolidating = false, consolWhy = 'not enough bars';
    if (ci >= N && aC > 0) {
      let hi = -Infinity, loV = Infinity, vwX = 0, emX = 0;
      for (let k = ci - N + 1; k <= ci; k++) {
        hi = Math.max(hi, bars[k].high); loV = Math.min(loV, bars[k].low);
        if (vwapRaw[k] != null && vwapRaw[k - 1] != null && Math.sign(close[k] - vwapRaw[k]) !== Math.sign(close[k - 1] - vwapRaw[k - 1])) vwX++;
        if (e9[k] != null && e9[k - 1] != null && Math.sign(e9[k] - e21[k]) !== Math.sign(e9[k - 1] - e21[k - 1])) emX++;
      }
      const rangeAtr = (hi - loV) / aC;
      const emaMove = e21[ci] != null && e21[ci - N + 1] != null ? Math.abs(e21[ci] - e21[ci - N + 1]) / aC : null;
      const narrow = rangeAtr <= Number(p.consolRangeATR);
      const chopVwap = vwX >= Number(p.consolVwapCrosses);
      const chopEma = emX >= Number(p.consolEmaCrosses) || (emaMove != null && emaMove < Number(p.consolEmaFlatATR));
      const noProgress = lastHHConfirm < ci - N + 1 && lastLLConfirm < ci - N + 1; // no new HH and no new LL in the window
      const signs = [chopVwap, chopEma, noProgress].filter(Boolean).length;
      consolidating = narrow && signs >= 2;
      consolWhy = `range ${rangeAtr.toFixed(1)} ATR, ${vwX} VWAP / ${emX} EMA crosses${noProgress ? ', no new HH/LL' : ''}`;
    }

    // Market Condition. Structure carries double weight; volume half (it's an estimate).
    const score = S + T + V + 0.5 * VOL; // range -4.5 .. +4.5
    let condition, why;
    if (consolidating) { condition = 'CONSOLIDATING'; why = 'sideways: narrow range + chop'; }
    else if (S === 2) {
      condition = score >= 3.5 ? 'STRONG BULLISH' : score >= 2.5 ? 'BULLISH' : 'CONSOLIDATING';
      why = condition === 'CONSOLIDATING' ? 'bull structure, but trend/VWAP disagree' : 'structure + others agree';
    } else if (S === -2) {
      condition = score <= -3.5 ? 'STRONG BEARISH' : score <= -2.5 ? 'BEARISH' : 'CONSOLIDATING';
      why = condition === 'CONSOLIDATING' ? 'bear structure, but trend/VWAP disagree' : 'structure + others agree';
    } else {
      // Structure weakening / transitional: never STRONG. Only BULLISH/BEARISH if trend, VWAP AND volume all
      // agree, and never in the direction the structure is cracking against:
      //   WEAKENING BULLISH (closed below the last HL) can become BEARISH, never BULLISH.
      //   WEAKENING BEARISH (closed above the last LH) can become BULLISH, never BEARISH.
      const others = T + V + VOL;
      const weakBull = structState === 'WEAKENING BULLISH', weakBear = structState === 'WEAKENING BEARISH';
      if (others === 3 && !weakBull) { condition = 'BULLISH'; why = weakBear ? 'bear structure broke, others all bullish' : 'structure unclear, others all bullish'; }
      else if (others === -3 && !weakBear) { condition = 'BEARISH'; why = weakBull ? 'bull structure broke, others all bearish' : 'structure unclear, others all bearish'; }
      else {
        condition = 'CONSOLIDATING';
        why = weakBull && others > 0 ? 'indicators bullish, but closed below last HL'
          : weakBear && others < 0 ? 'indicators bearish, but closed above last LH'
          : 'structure unclear, mixed signals';
      }
    }
    const condColor = /BULL/.test(condition) ? BULL : /BEAR/.test(condition) ? BEAR : '#e0b341';

    // ===== US cash session: opening range + previous session high/low (America/New_York, DST-safe) =====
    const clock = nyClock(bars);
    const stepMin = Math.max(1, Math.round(step / 60) || 15);
    const openMin = hhmmToMin(p.cashOpen), closeMin = hhmmToMin(p.cashClose), orEnd = openMin + Math.max(1, Number(p.orMinutes));
    const orh = nul(), orl = nul(), psh = nul(), psl = nul();
    let sess = null, prevSess = null, orHi = null, orLo = null, orReadyAt = -1;
    const sessionsDone = []; // { hi, lo, endI }
    for (let i = 0; i < n; i++) {
      const { date, min } = clock[i];
      const inCash = min + stepMin > openMin && min < closeMin; // candle overlaps the cash session
      if (sess && (!inCash || date !== sess.date)) {        // session over: known from this candle on
        prevSess = { hi: sess.hi, lo: sess.lo, endI: i };
        sessionsDone.push(prevSess);
        sess = null;
      }
      if (inCash && !sess) { sess = { date, hi: -Infinity, lo: Infinity }; orHi = -Infinity; orLo = Infinity; orReadyAt = -1; }
      if (sess) {
        if (i < nClosed) { sess.hi = Math.max(sess.hi, bars[i].high); sess.lo = Math.min(sess.lo, bars[i].low); }
        if (min < orEnd && i < nClosed) {
          orHi = Math.max(orHi, bars[i].high); orLo = Math.min(orLo, bars[i].low);
          if (min + stepMin >= orEnd) orReadyAt = i; // last opening-range candle has closed
        } else if (orReadyAt < 0 && min >= orEnd && Number.isFinite(orHi)) orReadyAt = i - 1;
        if (orReadyAt >= 0 && i > orReadyAt) { // drawn from the candle AFTER the range is complete
          if (on(p.showORH)) orh[i] = orHi;
          if (on(p.showORL)) orl[i] = orLo;
        }
      }
      if (prevSess && i !== prevSess.endI) { // one blank candle at the switch, no diagonal line
        if (on(p.showPSH)) psh[i] = prevSess.hi;
        if (on(p.showPSL)) psl[i] = prevSess.lo;
      }
    }
    const orKnown = sess && orReadyAt >= 0 && orReadyAt < nClosed ? { hi: orHi, lo: orLo } : null;

    // ===== Liquidity levels + sweeps (closed candles only) =====
    // Levels: equal highs/lows (two confirmed swings within the tolerance), previous day H/L, previous
    // session H/L. A level becomes active on the candle AFTER it is known.
    // Sweep = a closed candle trades beyond an active level AND closes back inside it. A close beyond
    // the level is a breakout (level retired, no marker), not a sweep.
    const tol = Math.max(0, Number(p.eqTolTicks)) * tick;
    const levels = []; // { name, side: 'high'|'low', price, fromTime, active: i, endI, status }
    const addLevel = (lv) => {
      levels.push({ endI: null, status: 'ACTIVE', ...lv });
    };
    const retireByName = (name, i) => levels.forEach((lv) => { if (lv.name === name && lv.status === 'ACTIVE') { lv.status = 'REPLACED'; lv.endI = i; } });
    const sweeps = []; // { i, dir: 'bull'|'bear', name }
    // equal highs/lows come from the chart's confirmed swings (collected in the swing loop)
    const eqFromSwings = (list, side) => {
      const out = [];
      for (let a = 1; a < list.length; a++) {
        const cur = list[a];
        for (let b2 = a - 1; b2 >= Math.max(0, a - 6); b2--) {
          const prev = list[b2];
          if (Math.abs(cur.price - prev.price) > tol) continue;
          // The earlier swing must still be intact: no candle between the two swings traded beyond the
          // pair's level (a wick through it already took that liquidity). Candles after the second swing
          // up to its confirmation are inside the pivot window, so they can't be beyond it.
          const lvl = side === 'high' ? Math.max(cur.price, prev.price) : Math.min(cur.price, prev.price);
          let intact = true;
          for (let k = prev.j + 1; k < cur.j; k++) if (side === 'high' ? bars[k].high > lvl : bars[k].low < lvl) { intact = false; break; }
          if (!intact) continue;
          out.push({ name: side === 'high' ? 'EQH' : 'EQL', side, price: lvl, fromTime: prev.time, active: cur.confirmI + 1 });
          break;
        }
      }
      return out;
    };
    const eqLevels = [
      ...(on(p.liqEQH) ? eqFromSwings(swingHighs, 'high') : []),
      ...(on(p.liqEQL) ? eqFromSwings(swingLows, 'low') : []),
    ].sort((x, y) => x.active - y.active);
    let eqPtr = 0, psPtr = 0;
    for (let i = 1; i < nClosed; i++) {
      while (eqPtr < eqLevels.length && eqLevels[eqPtr].active <= i) {
        const lv = eqLevels[eqPtr++];
        if (!levels.some((x) => x.status === 'ACTIVE' && x.side === lv.side && Math.abs(x.price - lv.price) <= tol && /EQ/.test(x.name))) addLevel(lv);
      }
      while (on(p.liqPS) && psPtr < sessionsDone.length && sessionsDone[psPtr].endI <= i) {
        const s2 = sessionsDone[psPtr++];
        retireByName('PSH', i); retireByName('PSL', i);
        addLevel({ name: 'PSH', side: 'high', price: s2.hi, fromTime: bars[s2.endI].time, active: s2.endI });
        addLevel({ name: 'PSL', side: 'low', price: s2.lo, fromTime: bars[s2.endI].time, active: s2.endI });
      }
      if (on(p.liqPD) && pdhRaw[i] != null && pdhRaw[i] !== pdhRaw[i - 1]) { // new futures day
        retireByName('PDH', i); retireByName('PDL', i);
        addLevel({ name: 'PDH', side: 'high', price: pdhRaw[i], fromTime: bars[i].time, active: i });
        addLevel({ name: 'PDL', side: 'low', price: pdlRaw[i], fromTime: bars[i].time, active: i });
      }
      const b = bars[i];
      for (const lv of levels) {
        if (lv.status !== 'ACTIVE' || lv.active > i) continue;
        if (lv.side === 'high') {
          if (b.close > lv.price) { lv.status = 'BROKEN'; lv.endI = i; }
          else if (b.high > lv.price) { lv.status = 'SWEPT'; lv.endI = i; sweeps.push({ i, dir: 'bear', name: lv.name }); }
        } else {
          if (b.close < lv.price) { lv.status = 'BROKEN'; lv.endI = i; }
          else if (b.low < lv.price) { lv.status = 'SWEPT'; lv.endI = i; sweeps.push({ i, dir: 'bull', name: lv.name }); }
        }
      }
      // keep memory small: forget long-finished levels, max 12 active equal highs/lows per side
      if (levels.length > 200) levels.splice(0, levels.length - 200);
      for (const side of ['high', 'low']) {
        const act = levels.filter((x) => x.status === 'ACTIVE' && /EQ/.test(x.name) && x.side === side);
        for (let k = 0; k < act.length - 12; k++) { act[k].status = 'DROPPED'; act[k].endI = i; }
      }
    }
    // Several levels swept by the same candle in the same direction are ONE event: one marker naming all.
    const sweepEvents = [];
    for (const s2 of sweeps) {
      const same = sweepEvents.find((e) => e.i === s2.i && e.dir === s2.dir);
      if (same) { if (!same.names.includes(s2.name)) same.names.push(s2.name); }
      else sweepEvents.push({ i: s2.i, dir: s2.dir, names: [s2.name] });
    }
    sweepEvents.forEach((e) => { e.name = e.names.join('+'); });
    if (on(p.showSweeps)) {
      for (const e of sweepEvents) {
        markers.push(e.dir === 'bull'
          ? { time: bars[e.i].time, position: 'belowBar', shape: 'arrowUp', color: BULL, text: `sweep ${e.name}` }
          : { time: bars[e.i].time, position: 'aboveBar', shape: 'arrowDown', color: BEAR, text: `sweep ${e.name}` });
      }
    }
    // equal highs/lows drawn as dotted lines (last 15), until swept/broken or up to now
    for (const lv of levels.filter((x) => /EQ/.test(x.name)).slice(-15)) {
      segments.push({ from: lv.fromTime, to: lv.endI != null ? bars[lv.endI].time : lastTime, price: lv.price, color: lv.side === 'high' ? 'rgba(239,83,80,0.7)' : 'rgba(38,166,154,0.7)', dashed: true });
    }
    const activeLevels = levels.filter((x) => x.status === 'ACTIVE');
    const recentSweep = sweepEvents.length && nClosed - 1 - sweepEvents[sweepEvents.length - 1].i < Number(p.sweepRecent) ? sweepEvents[sweepEvents.length - 1] : null;

    // ===== Higher timeframe (complete higher-timeframe candles only) =====
    let htfRead = null, htfNote = '';
    if (on(p.showHTF) || on(p.showSetup)) {
      const hSec = p.htf === '1D (futures day)' ? 86400 : HTF_SEC[p.htf] || 3600;
      if (!(step > 0) || hSec <= step) htfNote = 'pick a timeframe above the chart';
      else if (nClosed < 2) htfNote = 'no data';
      else {
        const hb = buildHTF(bars, nClosed, step, p.htf, day);
        htfRead = readTrend(hb, Math.max(1, Number(p.htfSwingLen)));
      }
    }

    // ===== Setup conditions (closed candle). Describes the environment; it is NOT a buy/sell signal. =====
    // Direction D comes from Market Condition. Points are only given for things that agree with D:
    //   structure agrees (BULLISH/BEARISH, not weakening) ........ +3
    //   higher timeframe bias agrees +3 / opposes -3 ............. (+3 / -3)
    //   liquidity sweep in D's direction in the last N bars ....... +2   (price action)
    //   price within 1 ATR of a fresh/partial FVG on D's side ...... +1
    //   trend group: VWAP and EMA 9/21 (related, so shared) ....... up to +1.5
    //   net volume agrees ......................................... +0.5
    //   volatility: ATR < 0.6x or > 2x its 100-bar median .......... -1
    // HIGH needs >= 8 AND structure agrees AND higher timeframe agrees. MODERATE >= 5, LOW >= 2.
    // Consolidating (D = 0): NO CLEAR SETUP, or LOW if a sweep just happened at the range edge.
    const D = /BULL/.test(condition) ? 1 : /BEAR/.test(condition) ? -1 : 0;
    const htfDir = htfRead ? (htfRead.bias === 'BULLISH' ? 1 : htfRead.bias === 'BEARISH' ? -1 : 0) : 0;
    const alignTxt = !htfRead ? (htfNote || 'off') : D === 0 ? `chart has no direction, ${p.htf} ${htfRead.bias}`
      : htfDir === D ? `ALIGNED with ${p.htf}` : htfDir === -D ? `AGAINST ${p.htf} (${htfRead.bias})` : `${p.htf} ${htfRead.bias}: unclear`;
    let setup = 'NO CLEAR SETUP', setupPts = 0, setupWhy = [];
    const cC = ci >= 0 ? close[ci] : null;
    let volState = 'normal';
    if (ci >= 1) {
      const hist = atr.slice(Math.max(0, ci - 99), ci + 1).filter((x) => x != null).sort((x, y) => x - y);
      const med = hist.length ? hist[Math.floor(hist.length / 2)] : 0;
      if (med > 0 && aC < 0.6 * med) volState = 'quiet'; else if (med > 0 && aC > 2 * med) volState = 'extreme';
    }
    const sweepDir = recentSweep ? (recentSweep.dir === 'bull' ? 1 : -1) : 0;
    if (D !== 0 && cC != null) {
      if (Math.sign(S) === D) { setupPts += 3; setupWhy.push('structure'); }
      if (htfDir === D) { setupPts += 3; setupWhy.push('HTF'); } else if (htfDir === -D) { setupPts -= 3; setupWhy.push('HTF against'); }
      if (sweepDir === D) { setupPts += 2; setupWhy.push('sweep'); }
      const nearFvg = [...openGaps.bull, ...openGaps.bear].some((g) => (g.side === 'bull' ? 1 : -1) === D && (D > 0 ? g.top <= cC && cC - g.top <= aC : g.bottom >= cC && g.bottom - cC <= aC));
      if (nearFvg) { setupPts += 1; setupWhy.push('FVG near'); }
      const tr = ((T === D ? 1 : 0) + (V === D ? 1 : 0)) * 0.75;
      if (tr) { setupPts += tr; setupWhy.push('VWAP/EMA'); }
      if (VOL === D) { setupPts += 0.5; setupWhy.push('volume'); }
      if (volState !== 'normal') { setupPts -= 1; setupWhy.push(`ATR ${volState}`); }
      setup = setupPts >= 8 && Math.sign(S) === D && htfDir === D ? 'HIGH CONFLUENCE' : setupPts >= 5 ? 'MODERATE CONFLUENCE' : setupPts >= 2 ? 'LOW CONFLUENCE' : 'NO CLEAR SETUP';
    } else if (recentSweep) { setup = 'LOW CONFLUENCE'; setupWhy.push('range + recent sweep'); }

    // --- Dashboard ---
    let panel;
    if (on(p.showPanel) && n > 2) {
      const i = n - 1, c = close[i], a = atr[i] || 0;
      const fmt = (x) => (x >= 0 ? '+' : '') + x.toFixed(2);
      const inAtr = (x) => (a > 0 ? ` (${(x / a >= 0 ? '+' : '') + (x / a).toFixed(1)} ATR)` : '');
      const side = (x) => (x > 0 ? BULL : x < 0 ? BEAR : '#9598a1');
      const word = (x) => (x > 0 ? 'BULLISH' : x < 0 ? 'BEARISH' : 'NEUTRAL');
      const tone = (w) => (/BULL/.test(w) ? BULL : /BEAR/.test(w) ? BEAR : '#e0b341');
      const live = forming ? ' (live)' : '';
      const rows = [];
      const H = (label) => rows.push({ label, value: '', header: true });

      H('MARKET CONTEXT');
      rows.push({ label: 'Market Condition', value: condition, color: condColor });
      rows.push({ label: '  why (closed candle)', value: `${why} (${score >= 0 ? '+' : ''}${score.toFixed(1)} of ±4.5)`, color: '#9598a1' });
      if (on(p.showHTF)) {
        if (htfRead) {
          rows.push({ label: `${p.htf} bias`, value: htfRead.bias + (htfRead.note ? ` (${htfRead.note})` : ''), color: tone(htfRead.bias) });
          rows.push({ label: `  ${p.htf} structure / EMA`, value: `${htfRead.structure} / ${htfRead.ema}`, color: '#9598a1' });
        } else rows.push({ label: `${p.htf} bias`, value: htfNote || 'n/a', color: '#9598a1' });
      }
      rows.push({ label: 'Structure', value: structState, color: S > 0 ? BULL : S < 0 ? BEAR : '#e0b341' });
      if (lastBreak) rows.push({ label: 'Last BOS/CHoCH', value: `${lastBreak.kind} ${lastBreak.up ? 'UP' : 'DOWN'}, ${nClosed - 1 - lastBreak.i} bars ago`, color: lastBreak.up ? BULL : BEAR });
      rows.push({ label: 'Consolidation', value: (consolidating ? 'YES: ' : 'no: ') + consolWhy, color: consolidating ? '#e0b341' : '#9598a1' });

      H('TREND');
      const lastVwap = lastDefined(vwapRaw, i);
      if (lastVwap != null) {
        const d = c - lastVwap, s = sgn(d, Number(p.neutralATR) * a);
        rows.push({ label: 'Price vs VWAP' + live, value: `${word(s)} ${fmt(d)} pts${inAtr(d)}`, color: side(s) });
      }
      if (e9[i] != null && e21[i] != null) {
        const d = e9[i] - e21[i], s = sgn(d, Number(p.neutralATR) * a);
        rows.push({ label: 'EMA 9 vs 21' + live, value: `${word(s)} ${fmt(d)} pts${inAtr(d)}`, color: side(s) });
      }
      const nvLive = sessionNet(i);
      if (nvLive != null) {
        const s = sgn(nvLive, Number(p.volNeutralPct));
        rows.push({ label: 'Net volume' + live, value: `${word(s)} ${nvLive >= 0 ? '+' : ''}${nvLive.toFixed(0)}% (est.)`, color: side(s) });
      }
      if (a > 0) rows.push({ label: `ATR ${p.atrLen}` + live, value: `${a.toFixed(2)} pts (${volState})`, color: '#d1d4dc' });

      H('KEY LEVELS');
      if (prevH != null && prevL != null) {
        let d = 0, txt;
        if (c > prevH) { d = c - prevH; txt = `ABOVE PDH ${fmt(d)}`; }
        else if (c < prevL) { d = c - prevL; txt = `BELOW PDL ${fmt(d)}`; }
        else txt = `INSIDE  H ${fmt(prevH - c)} / L ${fmt(prevL - c)}`;
        rows.push({ label: 'Prev day high/low', value: txt, color: side(d) });
      }
      if (prevSess) rows.push({ label: 'Prev session high/low', value: `H ${fmt(prevSess.hi - c)} / L ${fmt(prevSess.lo - c)}`, color: '#d1d4dc' });
      rows.push({ label: 'Opening range', value: orKnown ? `H ${fmt(orKnown.hi - c)} / L ${fmt(orKnown.lo - c)}` : sess ? 'forming...' : 'outside cash session', color: '#d1d4dc' });
      const above = activeLevels.filter((x) => x.price > c).sort((x, y) => x.price - y.price)[0];
      const below = activeLevels.filter((x) => x.price < c).sort((x, y) => y.price - x.price)[0];
      rows.push({ label: 'Nearest liquidity', value: [above ? `${above.name} ${fmt(above.price - c)}` : null, below ? `${below.name} ${fmt(below.price - c)}` : null].filter(Boolean).join(' / ') || 'none active', color: '#d1d4dc' });
      const gaps = [...openGaps.bull, ...openGaps.bear].filter(showGap);
      const nearest = gaps.map((g) => ({ g, d: g.top < c ? c - g.top : g.bottom > c ? g.bottom - c : 0 })).sort((x, y) => x.d - y.d)[0];
      rows.push({ label: 'Nearest FVG', value: nearest ? `${nearest.g.side === 'bull' ? 'Bullish' : 'Bearish'} ${nearest.d === 0 ? 'price inside' : (nearest.g.top < c ? '-' : '+') + nearest.d.toFixed(2)}, ${nearest.g.status.toLowerCase()}` : 'none open', color: nearest ? (nearest.g.side === 'bull' ? BULL : BEAR) : '#d1d4dc' });

      if (on(p.showSetup)) {
        H('SETUP CONDITIONS (not signals)');
        rows.push({ label: 'Setup quality', value: setup, color: /HIGH/.test(setup) ? (D > 0 ? BULL : BEAR) : /MODERATE/.test(setup) ? '#e0b341' : '#9598a1' });
        rows.push({ label: '  points', value: `${setupPts.toFixed(1)} of 11${setupWhy.length ? ': ' + setupWhy.join(', ') : ''}`, color: '#9598a1' });
        rows.push({ label: 'Timeframe alignment', value: alignTxt, color: htfDir && htfDir === D ? tone(htfRead.bias) : htfDir === -D && D ? '#e0b341' : '#9598a1' });
        rows.push({ label: 'Liquidity sweep', value: recentSweep ? `${recentSweep.dir === 'bull' ? 'BULLISH' : 'BEARISH'} sweep of ${recentSweep.name}, ${nClosed - 1 - recentSweep.i} bars ago` : `none in last ${p.sweepRecent} bars`, color: recentSweep ? (recentSweep.dir === 'bull' ? BULL : BEAR) : '#9598a1' });
      }
      // Tally = the 4 independent groups on the closed candle (structure, trend, VWAP, volume).
      const groups = [Math.sign(S), T, V, VOL];
      const tb = groups.filter((x) => x > 0).length, ts = groups.filter((x) => x < 0).length;
      rows.push({ label: 'Tally (4 groups)', value: `${tb} bullish / ${ts} bearish`, color: tb > ts ? BULL : ts > tb ? BEAR : '#9598a1' });
      panel = { title: 'NQ1! READINGS (NOT SIGNALS)', rows };
    }

    markers.sort((a, b) => a.time - b.time);
    return {
      vwap, up1: up[0], lo1: lo[0], up2: up[1], lo2: lo[1], up3: up[2], lo3: lo[2],
      ema9: on(p.showEMA9) ? e9 : nul(), ema21: on(p.showEMA21) ? e21 : nul(),
      pdh, pdl, orh, orl, psh, psl,
      boxes,
      segments,
      ...(panel ? { panel } : {}),
      markers,
    };
  },
};
