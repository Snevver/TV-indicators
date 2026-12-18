const L = require('./load.cjs'), B = require('./bt.cjs');
const t = L.loadModule('../nq_signal_prototype.js'); const bars = L.loadNDX(L.DATA); const def = L.defaults(t);
const yrs = [2013, 2014, 2015, 2016, 2017, 2018, 2019];
const V = JSON.parse(process.argv[2] || '{}');
const s = B.signalsFor(t, bars, { ...def, ...V }, yrs);
console.log(JSON.stringify(V), 'signals', s.length, 'setups checked', s.checks, 'per yr', (s.length / yrs.length).toFixed(1));
