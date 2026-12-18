const t=require(process.argv[2]);const {sessionKeys,nyClock}=t.__h;
const fmt=new Intl.DateTimeFormat('en-GB',{timeZone:'America/New_York',weekday:'short',month:'short',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
const bars=[];for(let x=Date.UTC(2026,2,4);x<Date.UTC(2026,2,12);x+=900)bars.push({time:x/1000});
for(const [nm,start] of [['VWAP 9:30',570],['PDH day 18:00',1080]]){const k=sessionKeys(bars,start);const ch=[];for(let i=1;i<bars.length;i++)if(k[i]!==k[i-1])ch.push(fmt.format(new Date(bars[i].time*1000)));console.log(nm,'resets at NY:',ch.join(' | '));}
const bars2=[];for(let x=Date.UTC(2026,9,29);x<Date.UTC(2026,10,5);x+=900)bars2.push({time:x/1000});
for(const [nm,start] of [['VWAP 9:30',570],['PDH day 18:00',1080]]){const k=sessionKeys(bars2,start);const ch=[];for(let i=1;i<bars2.length;i++)if(k[i]!==k[i-1])ch.push(fmt.format(new Date(bars2[i].time*1000)));console.log(nm,'Nov resets at NY:',ch.join(' | '));}
