const h=require('./harness.cjs');const t=require(process.argv[2]);const {buildHTF}=t.__h;
const m15=h.make15m(Date.UTC(2026,1,23),Date.UTC(2026,2,21),99);
// 1) HTF construction vs brute force (closed bars only, nClosed=n since all in past)
const step=900;const hb=buildHTF(m15,m15.length,step,'1h',null);
const brute={};m15.forEach(b=>{const k=Math.floor(b.time/3600);const c=brute[k];if(!c)brute[k]={o:b.open,h:b.high,l:b.low,c:b.close,first:b.time};else{c.h=Math.max(c.h,b.high);c.l=Math.min(c.l,b.low);c.c=b.close;}});
let bad=0;hb.forEach(c=>{const x=brute[c.key];if(!x||x.o!==c.open||x.h!==c.high||x.l!==c.low||x.c!==c.close)bad++;});
const pre=buildHTF(m15.slice(0,500),500,step,'1h',null);const lastPre=pre.at(-1);const lastBar=m15[499];
console.log('HTF 1h candles',hb.length,'mismatch vs brute force',bad,'| prefix ending at',new Date(lastBar.time*1000).toISOString().slice(11,16),'UTC: last 1h candle used starts',new Date(lastPre.time*1000).toISOString().slice(11,16), 'complete?', lastPre.key*3600+3600<=lastBar.time+900);
const startMid=buildHTF(m15.slice(1),m15.length-1,step,'1h',null);console.log('data starting mid-hour: first candle used starts',new Date(startMid[0].time*1000).toISOString().slice(0,16),'(first bar',new Date(m15[1].time*1000).toISOString().slice(0,16)+')');
// 2) mirror symmetry: flip prices around 21000, swap high/low
const mir=m15.map(b=>({time:b.time,open:42000-b.open,close:42000-b.close,high:42000-b.low,low:42000-b.high,volume:b.volume}));
const p={...h.def,fvgMaxHistory:1e9};const A=t.calc(m15,p),B=t.calc(mir,p);
const cnt=(r)=>{const c={};r.markers.forEach(m=>{c[m.text]=(c[m.text]||0)+1});r.boxes.forEach(b=>{const k=(b.color.includes('38,166')?'bull ':b.color.includes('239,83')?'bear ':'')+(b.color.endsWith('0.18)')?'FRESH':b.color.endsWith('0.09)')?'PARTIAL':b.color.endsWith('0.05)')?'ENDED':'INVALIDATED');c[k]=(c[k]||0)+1});return c;};
const ca=cnt(A),cb=cnt(B);
const swap=s=>s.replace(/HH/g,'§1').replace(/LL/g,'HH').replace(/§1/g,'LL').replace(/HL/g,'§2').replace(/LH/g,'HL').replace(/§2/g,'LH').replace(/EQH/g,'§3').replace(/EQL/g,'EQH').replace(/§3/g,'EQL').replace(/PDH/g,'§4').replace(/PDL/g,'PDH').replace(/§4/g,'PDL').replace(/PSH/g,'§5').replace(/PSL/g,'PSH').replace(/§5/g,'PSL').replace(/^bull/,'§6').replace(/^bear/,'bull').replace(/^§6/,'bear');
let asym=[];for(const k of new Set([...Object.keys(ca),...Object.keys(cb).map(swap)])){const a=ca[k]||0,b=cb[swap(k)]||0;if(a!==b)asym.push([k,a,b]);}
console.log('mirror test: items compared',Object.keys(ca).length,'asymmetries',asym.length?asym:'none');
// 3) forming candle right after the daily halt (step bug scenario)
const now=Math.floor(Date.now()/1000/900)*900;const ix=m15.findIndex((b,i)=>i>200&&b.time-m15[i-1].time>900);
const cut=m15.slice(0,ix+1);const shift=now-cut.at(-1).time;const live=cut.map(b=>({...b,time:b.time+shift}));
const r=t.calc(live,h.def);const full=t.calc(m15.slice(0,ix+5).map(b=>({...b,time:b.time+shift-86400*7})),h.def);
console.log('after-halt forming bar: markers on it',r.markers.filter(m=>m.time===live.at(-1).time).length,'| opening range row:',r.panel.rows.find(x=>x.label==='Opening range').value);
