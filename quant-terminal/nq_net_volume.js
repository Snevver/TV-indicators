// NQ1! Net Volume for Quant Terminal (own pane). Visual tool only.
// TradingView's version splits each bar using 1-minute data. This format only gets the chart's
// own bars, so net volume is ESTIMATED from where the bar closed inside its range:
//   close at the high = all buying, close at the low = all selling, middle = 0.
// "Bar colour" uses the simpler rule: green bar = +volume, red bar = -volume.

export default {
  name: 'NQ1! Net Volume (estimate)',
  overlay: false,
  inputs: [
    { key: 'mode', label: 'Estimate from', type: 'select', options: ['Close in range', 'Bar colour'], default: 'Close in range' },
    { key: 'showSession', label: 'Session running total', type: 'select', options: ['On', 'Off'], default: 'Off' },
    { key: 'resetHour', label: 'Session start hour, New York (18 = CME)', type: 'int', default: 18, min: 0, max: 23 },
  ],
  outputs: [
    { key: 'delta', label: 'Net volume', kind: 'histogram', color: '#26a69a' },
    { key: 'session', label: 'Session total', kind: 'line', color: '#b2b5be' },
  ],
  calc(bars, p) {
    const n = bars.length;
    const delta = new Array(n).fill(null), colors = new Array(n).fill('#26a69a'), session = new Array(n).fill(null);
    const fmt = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' });
    const dayOf = (t) => fmt.format(new Date((t > 1e12 ? t : t * 1000) + (24 - p.resetHour) * 3600 * 1000));
    let run = 0, prevDay = null;
    for (let i = 0; i < n; i++) {
      const b = bars[i], v = b.volume || 0, range = b.high - b.low;
      let d;
      if (p.mode === 'Bar colour') d = b.close > b.open ? v : b.close < b.open ? -v : 0;
      else d = range > 0 ? v * ((b.close - b.low) - (b.high - b.close)) / range : 0;
      delta[i] = d;
      colors[i] = d >= 0 ? '#26a69a' : '#ef5350';
      const day = dayOf(b.time);
      if (day !== prevDay) { run = 0; prevDay = day; }
      run += d;
      if (p.showSession === 'On') session[i] = run;
    }
    return { delta, session, colors };
  },
};
