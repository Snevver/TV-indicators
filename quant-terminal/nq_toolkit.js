// NQ1! Toolkit for Quant Terminal (port of pine/nq_toolkit.pine). Visual tool only, not a tested edge.
// Everything on the price chart. Net volume lives in nq_net_volume.js (its own pane).
// Toggles are On/Off dropdowns.
//
// What changed vs the Pine version (the format only has lines + markers):
//   - FVG boxes  -> filled zones via the `boxes` result (needs the BoxLayer patch in Quant Terminal's
//                   public/js/chart.js, added 18 Dec 2026; without it the zones just don't show).
//   - BOS/CHoCH  -> dotted line from the broken swing to the breaking candle + marker (`segments`).
//   - Dashboard  -> `panel` (top-right), needs the same chart.js patch. Readings, not signals.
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

export default {
  name: 'NQ1! Toolkit',
  overlay: true,
  inputs: [
    T('showVWAP', 'Show VWAP'),
    { key: 'vwapAnchor', label: 'VWAP starts at', type: 'select', options: ['US cash open (15:30 NL)', 'Futures session (00:00 NL)'], default: 'US cash open (15:30 NL)' },
    { key: 'band1', label: 'VWAP band 1 x stdev (0 = off)', type: 'float', default: 1, min: 0 },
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
    { key: 'fvgMinATR', label: 'FVG minimum size (x ATR)', type: 'float', default: 0.1, min: 0 },
    { key: 'fvgMaxBars', label: 'FVG max length in bars (0 = until filled)', type: 'int', default: 0, min: 0 },
    T('fvgKeepFilled', 'Keep filled FVGs (faded)', 'Off'),
    { key: 'fvgMaxOpen', label: 'Max open FVGs per side', type: 'int', default: 10, min: 1, max: 50 },
    T('fvgMarkers', 'FVG text markers', 'Off'),
    T('showPanel', 'Show dashboard'),
    { key: 'atrLen', label: 'ATR length (for FVG filter)', type: 'int', default: 14, min: 1 },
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
  ],

  calc(bars, p) {
    const n = bars.length;
    const nul = () => new Array(n).fill(null);
    const close = bars.map((b) => b.close);
    const day = sessionKeys(bars, 18 * 60); // futures session, for PDH/PDL
    const vDay = p.vwapAnchor === 'Futures session (00:00 NL)' ? day : sessionKeys(bars, 9 * 60 + 30);
    const markers = [];
    // Is the newest bar still forming? (its period hasn't ended yet). Swings, BOS/CHoCH and new FVGs
    // only use CLOSED bars, so nothing appears on the live candle and then vanishes.
    const step = n > 1 ? bars[n - 1].time - bars[n - 2].time : 0;
    const forming = n > 0 && step > 0 && bars[n - 1].time + step > Date.now() / 1000;
    const nClosed = forming ? n - 1 : n;
    const BULL = '#26a69a', BEAR = '#ef5350';

    // --- VWAP (hlc3) + stdev bands, reset each session ---
    const vwap = nul(), up = [nul(), nul(), nul()], lo = [nul(), nul(), nul()];
    const mults = [p.band1, p.band2, p.band3].map(Number);
    let sPV = 0, sV = 0, sP2V = 0;
    for (let i = 0; i < n; i++) {
      if (i === 0 || vDay[i] !== vDay[i - 1]) { sPV = 0; sV = 0; sP2V = 0; }
      const b = bars[i], src = (b.high + b.low + b.close) / 3, v = b.volume || 0;
      sPV += src * v; sV += v; sP2V += src * src * v;
      // First bar of a session stays blank so the line doesn't draw a vertical jump from yesterday.
      if (!on(p.showVWAP) || sV === 0 || i === 0 || vDay[i] !== vDay[i - 1]) continue;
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
      if (i > 0 && day[i] !== day[i - 1]) {
        prevH = curH; prevL = curL;
        curH = bars[i].high; curL = bars[i].low;
        continue; // blank on the session's first bar: a clean step, no diagonal
      }
      curH = Math.max(curH, bars[i].high); curL = Math.min(curL, bars[i].low);
      if (on(p.showPDH)) pdh[i] = prevH;
      if (on(p.showPDL)) pdl[i] = prevL;
    }

    // --- Swings, HH/HL/LH/LL, BOS/CHoCH ---
    // A swing at bar j is confirmed at bar j+L (L bars each side), so we only use it from then on.
    const L = Math.max(1, Number(p.swingLen));
    let lastSH = null, lastSL = null, shLevel = null, slLevel = null, shBroken = true, slBroken = true, trend = 0;
    let shTime = null, slTime = null, lastHighType = '', lastLowType = '', lastBreak = null;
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
        }
        if (isL) {
          const hl = lastSL === null || bars[j].low > lastSL;
          if (on(p.showMS)) markers.push({ time: bars[j].time, position: 'belowBar', shape: 'circle', color: hl ? BULL : BEAR, text: hl ? 'HL' : 'LL' });
          lastSL = bars[j].low; slLevel = lastSL; slTime = bars[j].time; slBroken = false; lastLowType = hl ? 'HL' : 'LL';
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

    // --- Fair Value Gaps: filled zones from the gap until price fills it ---
    const atr = atrRma(bars, Math.max(1, Number(p.atrLen)));
    const minFrac = Number(p.fvgMinATR);
    const maxBars = Math.max(0, Number(p.fvgMaxBars));
    const maxOpen = Math.max(1, Number(p.fvgMaxOpen));
    const FILL = { bull: 'rgba(38,166,154,0.18)', bear: 'rgba(239,83,80,0.18)' };
    const EDGE = { bull: 'rgba(38,166,154,0.45)', bear: 'rgba(239,83,80,0.45)' };
    const FADED = { bull: 'rgba(38,166,154,0.07)', bear: 'rgba(239,83,80,0.07)' };
    const openGaps = { bull: [], bear: [] };
    const closed = [];
    for (let i = 2; i < n; i++) {
      const b = bars[i], minGap = minFrac * (atr[i] || 0);
      for (const side of ['bull', 'bear']) {
        openGaps[side] = openGaps[side].filter((g) => {
          const filled = side === 'bull' ? b.low <= g.bottom : b.high >= g.top; // traded all the way through
          const tooOld = maxBars > 0 && i - g.start > maxBars;
          if (!filled && !tooOld) return true;
          if (on(p.fvgKeepFilled)) closed.push({ ...g, to: b.time, color: FADED[side] });
          return false;
        });
      }
      const bullGap = b.low - bars[i - 2].high, bearGap = bars[i - 2].low - b.high;
      const add = (side, top, bottom) => {
        openGaps[side].push({ side, from: bars[i - 2].time, start: i, top, bottom });
        if (openGaps[side].length > maxOpen) openGaps[side].shift();
      };
      const closedBar = i < nClosed; // candle 3 must have closed before a gap counts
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
    const boxes = [
      ...closed.slice(-100),
      ...openGaps.bull.map((g) => ({ ...g, to: lastTime, color: FILL.bull, borderColor: EDGE.bull })),
      ...openGaps.bear.map((g) => ({ ...g, to: lastTime, color: FILL.bear, borderColor: EDGE.bear })),
    ].map(({ from, to, top, bottom, color, borderColor }) => ({ from, to, top, bottom, color, ...(borderColor ? { borderColor } : {}) }));


    // --- Dashboard: each reading as bullish / bearish, with the distance in points and in ATR ---
    let panel;
    if (on(p.showPanel) && n > 2) {
      const i = n - 1, c = close[i], a = atr[i] || 0;
      const fmt = (x) => (x >= 0 ? '+' : '') + x.toFixed(2);
      const inAtr = (x) => (a > 0 ? ` (${(x / a >= 0 ? '+' : '') + (x / a).toFixed(1)} ATR)` : '');
      const side = (x) => (x > 0 ? BULL : x < 0 ? BEAR : '#9598a1');
      const word = (x) => (x > 0 ? 'Bull' : x < 0 ? 'Bear' : 'Flat');
      const rows = [];
      let bull = 0, bear = 0;
      const count = (x) => { if (x > 0) bull++; else if (x < 0) bear++; };
      const lastVwap = [...vwap].reverse().find((v) => v != null);
      if (lastVwap != null) {
        const d = c - lastVwap; count(d);
        rows.push({ label: 'Price vs VWAP', value: `${word(d)} ${fmt(d)} pts${inAtr(d)}`, color: side(d) });
      }
      if (e9[i] != null && e21[i] != null) {
        const d = e9[i] - e21[i]; count(d);
        rows.push({ label: 'EMA 9 vs 21', value: `${word(d)} ${fmt(d)} pts${inAtr(d)}`, color: side(d) });
      }
      if (prevH != null && prevL != null) {
        let d = 0, txt;
        if (c > prevH) { d = c - prevH; txt = `Above PDH ${fmt(d)} pts`; }
        else if (c < prevL) { d = c - prevL; txt = `Below PDL ${fmt(d)} pts`; }
        else txt = `Inside: PDH ${fmt(prevH - c)} / PDL ${fmt(prevL - c)}`;
        count(d);
        rows.push({ label: 'Day levels', value: txt, color: side(d) });
      }
      const ms = lastHighType === 'HH' && lastLowType === 'HL' ? 1 : lastHighType === 'LH' && lastLowType === 'LL' ? -1 : 0;
      count(ms);
      rows.push({ label: 'Structure', value: lastHighType && lastLowType ? `${lastHighType} + ${lastLowType}${ms ? '' : ' (mixed)'}` : 'Not enough swings', color: side(ms) });
      if (lastBreak) {
        const d = lastBreak.up ? 1 : -1; count(d);
        rows.push({ label: 'Last break', value: `${lastBreak.kind} ${lastBreak.up ? 'up' : 'down'}, ${n - 1 - lastBreak.i} bars ago`, color: side(d) });
      }
      // Net volume this session, estimated from where each bar closed in its range.
      let net = 0, tot = 0;
      for (let k = i; k >= 0 && vDay[k] === vDay[i]; k--) {
        const b = bars[k], r = b.high - b.low, v = b.volume || 0;
        tot += v; if (r > 0) net += v * ((b.close - b.low) - (b.high - b.close)) / r;
      }
      if (tot > 0) { count(net); rows.push({ label: 'Net volume (session)', value: `${word(net)} ${(net / tot * 100).toFixed(0)}% of volume`, color: side(net) }); }
      const nb = openGaps.bull.filter((g) => g.top <= c).sort((x, y) => y.top - x.top)[0];
      const ns = openGaps.bear.filter((g) => g.bottom >= c).sort((x, y) => x.bottom - y.bottom)[0];
      rows.push({ label: 'Nearest FVG', value: [nb ? `bull ${fmt(nb.top - c)}` : null, ns ? `bear ${fmt(ns.bottom - c)}` : null].filter(Boolean).join(' / ') || 'none open', color: '#d1d4dc' });
      if (a > 0) rows.push({ label: `ATR ${p.atrLen}`, value: `${a.toFixed(2)} pts`, color: '#d1d4dc' });
      rows.push({ label: 'Tally', value: `${bull} bull / ${bear} bear`, color: bull > bear ? BULL : bear > bull ? BEAR : '#9598a1' });
      panel = { title: 'NQ1! readings (not signals)', rows };
    }

    markers.sort((a, b) => a.time - b.time);
    return {
      vwap, up1: up[0], lo1: lo[0], up2: up[1], lo2: lo[1], up3: up[2], lo3: lo[2],
      ema9: on(p.showEMA9) ? e9 : nul(), ema21: on(p.showEMA21) ? e21 : nul(),
      pdh, pdl,
      boxes,
      segments,
      ...(panel ? { panel } : {}),
      markers,
    };
  },
};
