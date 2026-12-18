const { execFileSync } = require('child_process');
const [v, ov] = [process.argv[2], process.argv[3]];
const o = JSON.parse(ov); const rr = o.rr || 2; delete o.rr;
const r = JSON.parse(execFileSync('node', ['combo2.cjs', v, '2013', '2022', String(rr), JSON.stringify(o)], { maxBuffer: 1e8 }).toString());
console.log(JSON.stringify({ v, ov, fixed: r.exits.fixed.NQ, be: r.exits.be.NQ }));
