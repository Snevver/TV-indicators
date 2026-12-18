// Shared loaders for the signal-prototype tests.
const fs = require('fs'), path = require('path');
function loadModule(file) { // ES module indicator -> CommonJS (test only)
  const src = fs.readFileSync(file, 'utf8').replace(/^export default/m, 'module.exports =') +
    '\nmodule.exports.__h = { ' + ['sessionKeys', 'ema', 'atrRma', 'nyClock', 'hhmmToMin', 'trendSeries', 'htfCandles', 'htfPerBar', 'readTrend', 'buildHTF'].map((f) => `${f}: typeof ${f} !== 'undefined' ? ${f} : null`).join(', ') + ' };\n';
  const out = path.join(require('os').tmpdir(), path.basename(file) + '.' + process.pid + '.cjs');
  fs.writeFileSync(out, src); delete require.cache[out];
  return require(out);
}
// Dukascopy Nasdaq-100 (USATECHIDXUSD) 5m bid bars -> [{time (s), open, high, low, close, volume}]
function loadNDX(dir) {
  const files = ['usatechidxusd-m5-bid-2013-01-01-2021-01-01.csv', 'usatechidxusd-m5-bid-2021-01-01-2026-12-01.csv'];
  const seen = new Set(), bars = [];
  for (const f of files) {
    const lines = fs.readFileSync(path.join(dir, f), 'utf8').split('\n');
    for (let k = 1; k < lines.length; k++) {
      const c = lines[k].split(','); if (c.length < 6) continue;
      const t = Math.round(Number(c[0]) / 1000); if (seen.has(t)) continue; seen.add(t);
      bars.push({ time: t, open: +c[1], high: +c[2], low: +c[3], close: +c[4], volume: +c[5] });
    }
  }
  return bars.sort((a, b) => a.time - b.time);
}
const resample = (bars, sec) => { const out = []; let cur = null; for (const b of bars) { const k = Math.floor(b.time / sec) * sec; if (!cur || cur.time !== k) { cur = { ...b, time: k }; out.push(cur); } else { cur.high = Math.max(cur.high, b.high); cur.low = Math.min(cur.low, b.low); cur.close = b.close; cur.volume += b.volume; } } return out; };
const defaults = (t) => Object.fromEntries(t.inputs.map((x) => [x.key, x.default]));
const DATA = process.env.NDX_DIR || '/mnt/user-data/uploads/tv-indicators/vwap-bot/data';
module.exports = { loadModule, loadNDX, resample, defaults, DATA };
