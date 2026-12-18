// NQ1! Toolkit for Quant Terminal (port of pine/nq_toolkit.pine). Visual tool only, not a tested edge.
// Everything on the price chart. Net volume lives in nq_net_volume.js (its own pane).
// Toggles are int inputs: 1 = on, 0 = off.
//
// What changed vs the Pine version (the format only has lines + markers):
//   - FVG boxes  -> two lines per side: top/bottom of the newest OPEN gap, plus a marker where it formed.
//   - BOS/CHoCH  -> marker on the breaking candle (no dashed line back to the swing).
//   - Dashboard  -> not possible here.
//   - PDH/PDL and VWAP reset at 18:00 New York (CME session), like NQ1! on TradingView.

const on = (v) => Number(v) === 1;

function sessionKeys(bars, resetHour) {
  // Day key in New York time, shifted so the day starts at resetHour (18 = CME session).
  const fmt = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', hour12: false });
  return bars.map((b) => {
    const ms = b.time > 1e12 ? b.time : b.time * 1000;
    const shifted = new Date(ms + (24 - resetHour) * 3600 * 1000);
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

export default {
  name: 'NQ1! Toolkit',
  overlay: true,
  inputs: [
    { key: 'showVWAP', label: 'Show VWAP (1/0)', type: 'int', default: 1 },
    { key: 'band1', label: 'VWAP band 1 x stdev (0 = off)', type: 'int', default: 1 },
    { key: 'band2', label: 'VWAP band 2 x stdev (0 = off)', type: 'int', default: 0 },
    { key: 'band3', label: 'VWAP band 3 x stdev (0 = off)', type: 'int', default: 0 },
    { key: 'showEMA9', label: 'Show EMA 9 (1/0)', type: 'int', default: 1 },
    { key: 'showEMA21', label: 'Show EMA 21 (1/0)', type: 'int', default: 1 },
    { key: 'showPDH', label: 'Show Previous Day High (1/0)', type: 'int', default: 1 },
    { key: 'showPDL', label: 'Show Previous Day Low (1/0)', type: 'int', default: 1 },
    { key: 'resetHour', label: 'Session start hour, New York (18 = CME)', type: 'int', default: 18 },
    { key: 'showMS', label: 'Show HH/HL/LH/LL (1/0)', type: 'int', default: 1 },
    { key: 'swingLen', label: 'Swing sensitivity (bars each side)', type: 'int', default: 5 },
    { key: 'showBOS', label: 'Show BOS (1/0)', type: 'int', default: 1 },
    { key: 'showCHoCH', label: 'Show CHoCH (1/0)', type: 'int', default: 1 },
    { key: 'showBullFVG', label: 'Show bullish FVG (1/0)', type: 'int', default: 1 },
    { key: 'showBearFVG', label: 'Show bearish FVG (1/0)', type: 'int', default: 1 },
    { key: 'fvgMinPct', label: 'FVG min size, % of ATR (10 = 0.1x)', type: 'int', default: 10 },
    { key: 'atrLen', label: 'ATR length (for FVG filter)', type: 'int', default: 14 },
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
    { key: 'bullFvgTop', label: 'Bull FVG top', kind: 'line', color: '#26a69a' },
    { key: 'bullFvgBot', label: 'Bull FVG bottom', kind: 'line', color: '#26a69a' },
    { key: 'bearFvgTop', label: 'Bear FVG top', kind: 'line', color: '#ef5350' },
    { key: 'bearFvgBot', label: 'Bear FVG bottom', kind: 'line', color: '#ef5350' },
  ],

  calc(bars, p) {
    const n = bars.length;
    const nul = () => new Array(n).fill(null);
    const close = bars.map((b) => b.close);
    const day = sessionKeys(bars, p.resetHour);
    const markers = [];
    const BULL = '#26a69a', BEAR = '#ef5350';

    // --- VWAP (hlc3) + stdev bands, reset each session ---
    const vwap = nul(), up = [nul(), nul(), nul()], lo = [nul(), nul(), nul()];
    const mults = [p.band1, p.band2, p.band3].map(Number);
    let sPV = 0, sV = 0, sP2V = 0;
    for (let i = 0; i < n; i++) {
      if (i === 0 || day[i] !== day[i - 1]) { sPV = 0; sV = 0; sP2V = 0; }
      const b = bars[i], src = (b.high + b.low + b.close) / 3, v = b.volume || 0;
      sPV += src * v; sV += v; sP2V += src * src * v;
      if (!on(p.showVWAP) || sV === 0) continue;
      const vw = sPV / sV, sd = Math.sqrt(Math.max(0, sP2V / sV - vw * vw));
      vwap[i] = vw;
      mults.forEach((m, k) => { if (m > 0) { up[k][i] = vw + sd * m; lo[k][i] = vw - sd * m; } });
    }

    // --- EMAs ---
    const e9 = ema(close, 9), e21 = ema(close, 21);

    // --- Previous session high/low (only known after that session ended: no look-ahead) ---
    const pdh = nul(), pdl = nul();
    let curH = -Infinity, curL = Infinity, prevH = null, prevL = null;
    for (let i = 0; i < n; i++) {
      if (i > 0 && day[i] !== day[i - 1]) { prevH = curH; prevL = curL; curH = -Infinity; curL = Infinity; }
      curH = Math.max(curH, bars[i].high); curL = Math.min(curL, bars[i].low);
      if (on(p.showPDH)) pdh[i] = prevH;
      if (on(p.showPDL)) pdl[i] = prevL;
    }

    // --- Swings, HH/HL/LH/LL, BOS/CHoCH ---
    // A swing at bar j is confirmed at bar j+L (L bars each side), so we only use it from then on.
    const L = Math.max(1, Number(p.swingLen));
    let lastSH = null, lastSL = null, shLevel = null, slLevel = null, shBroken = true, slBroken = true, trend = 0;
    for (let i = 0; i < n; i++) {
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
          lastSH = bars[j].high; shLevel = lastSH; shBroken = false;
        }
        if (isL) {
          const hl = lastSL === null || bars[j].low > lastSL;
          if (on(p.showMS)) markers.push({ time: bars[j].time, position: 'belowBar', shape: 'circle', color: hl ? BULL : BEAR, text: hl ? 'HL' : 'LL' });
          lastSL = bars[j].low; slLevel = lastSL; slBroken = false;
        }
      }
      if (!shBroken && close[i] > shLevel) {
        const choch = trend === -1;
        if ((choch && on(p.showCHoCH)) || (!choch && on(p.showBOS)))
          markers.push({ time: bars[i].time, position: 'belowBar', shape: 'arrowUp', color: BULL, text: choch ? 'CHoCH' : 'BOS' });
        shBroken = true; trend = 1;
      }
      if (!slBroken && close[i] < slLevel) {
        const choch = trend === 1;
        if ((choch && on(p.showCHoCH)) || (!choch && on(p.showBOS)))
          markers.push({ time: bars[i].time, position: 'aboveBar', shape: 'arrowDown', color: BEAR, text: choch ? 'CHoCH' : 'BOS' });
        slBroken = true; trend = -1;
      }
    }

    // --- Fair Value Gaps: newest open gap per side, dropped once filled ---
    const atr = atrRma(bars, Math.max(1, Number(p.atrLen)));
    const minFrac = Number(p.fvgMinPct) / 100;
    const bT = nul(), bB = nul(), sT = nul(), sB = nul();
    let bull = [], bear = [];
    for (let i = 2; i < n; i++) {
      const b = bars[i], minGap = minFrac * (atr[i] || 0);
      bull = bull.filter((g) => b.low > g.bot);   // fully traded through = filled
      bear = bear.filter((g) => b.high < g.top);
      if (on(p.showBullFVG) && b.low - bars[i - 2].high > 0 && b.low - bars[i - 2].high >= minGap) {
        bull.push({ top: b.low, bot: bars[i - 2].high });
        markers.push({ time: bars[i - 1].time, position: 'belowBar', shape: 'square', color: BULL, text: 'FVG' });
      }
      if (on(p.showBearFVG) && bars[i - 2].low - b.high > 0 && bars[i - 2].low - b.high >= minGap) {
        bear.push({ top: bars[i - 2].low, bot: b.high });
        markers.push({ time: bars[i - 1].time, position: 'aboveBar', shape: 'square', color: BEAR, text: 'FVG' });
      }
      if (bull.length) { const g = bull[bull.length - 1]; bT[i] = g.top; bB[i] = g.bot; }
      if (bear.length) { const g = bear[bear.length - 1]; sT[i] = g.top; sB[i] = g.bot; }
    }

    markers.sort((a, b) => a.time - b.time);
    return {
      vwap, up1: up[0], lo1: lo[0], up2: up[1], lo2: lo[1], up3: up[2], lo3: lo[2],
      ema9: on(p.showEMA9) ? e9 : nul(), ema21: on(p.showEMA21) ? e21 : nul(),
      pdh, pdl,
      bullFvgTop: bT, bullFvgBot: bB, bearFvgTop: sT, bearFvgBot: sB,
      markers,
    };
  },
};
