'use strict';
// ---- The resolved window (issue #87). The rail's three controls are one selection: an anchor day, a scope (one shift or
// all three) and a period around the anchor. This file says which days that selection means, in the rail's resolved line
// under the Period control, in the sentence at the top of the main column and on every card's title line, so a card
// scrolled up from the past still says what it was about. It is arithmetic on /api/config, never a request.
//
// The rule is periods.window's (the week, the month and the 4-4-5 period that hold the anchor, and the window before each)
// and record_store.previous_window's (the production day before a day): this file holds no date and no calendar constant.
// Its parameters come from /api/config's `calendar` (periods.client_calendar: the 4-4-5 year's first Monday and its
// quarters' weeks, the production weekdays, the shifts a day holds) and its `days` (every production day in the data).
// tests/test_resolved.py runs this file under node and holds it to periods.resolve on random anchors, every period.
// A fiscal year is named by the calendar year its last day falls in (FY27 is the year from the configured first Monday
// of August 2026), as periods.fiscal_year_label names it.
const Resolved=(()=>{
 const WD=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
 const MON=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
 const MONTH=['January','February','March','April','May','June','July','August','September','October','November','December'];
 const SHIFT_HOURS={1:'07:00–15:00',2:'15:00–23:00',3:'23:00–07:00 next day'};   // shift 3 ends on the next calendar day
 const NOUN={day:'production day',week:'week',month:'month',accounting:'period'};
 const utc=s=>new Date(s+'T00:00:00Z'), iso=d=>d.toISOString().slice(0,10), add=(d,n)=>new Date(d.getTime()+n*86400000);
 const weekday=d=>(d.getUTCDay()+6)%7;   // Monday 0 … Sunday 6, as Python's date.weekday()
 const valid=s=>typeof s==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(s)&&!Number.isNaN(utc(s).getTime());
 // The calendar a page resolves with: /api/config's `calendar` and `days`, or null until it has loaded (the line is then
 // empty, and a card's title line names a 4-4-5 period by its anchor only).
 function calendar(config){
  const c=config&&config.calendar, days=config&&Array.isArray(config.days)&&config.days.length?config.days:null;
  if(!c||!days||!valid(c.fiscal_start)||!Array.isArray(c.fiscal_weeks)||!c.fiscal_weeks.length||!Array.isArray(c.production_weekdays))return null;
  return {fiscalStart:utc(c.fiscal_start),fiscalWeeks:c.fiscal_weeks.map(Number),weekdays:new Set(c.production_weekdays.map(Number)),
   shifts:Number(c.shifts_per_day)||3,days,first:days[0],last:days[days.length-1]};
 }
 // record_store.fiscal_period: a fiscal year is four quarters of the configured weeks (4, 4, 5: 52 weeks, twelve periods),
 // year 0 from the configured Monday, year -1 the one before it.
 function fiscal(cal,d){
  const shape=cal.fiscalWeeks, quarter=shape.reduce((a,b)=>a+b,0), yearWeeks=4*quarter, periods=4*shape.length;
  const weeks=Math.floor(Math.round((d-cal.fiscalStart)/86400000)/7), year=Math.floor(weeks/yearWeeks), week=weeks-yearWeeks*year;
  const yearStart=add(cal.fiscalStart,7*yearWeeks*year), yearEnd=add(yearStart,7*yearWeeks-1);
  for(let n=0,first=0;n<periods;first+=shape[n%shape.length],n++){
   const len=shape[n%shape.length];
   if(week<first+len){ const start=add(yearStart,7*first); return {start,end:add(start,7*len-1),year,number:n+1,weeks:len,yearStart,fy:`FY${String(yearEnd.getUTCFullYear()).slice(-2)}`}; }
  }
  return null;
 }
 // [start, end] calendar dates of the window of `period` that holds the date d, as periods.window gives them (a week is
 // Monday to Friday); the 4-4-5 period needs the calendar.
 function span(cal,d,period){
  if(period==='week'){ const monday=add(d,-weekday(d)); return [monday,add(monday,4)]; }
  if(period==='month')return [new Date(Date.UTC(d.getUTCFullYear(),d.getUTCMonth(),1)),new Date(Date.UTC(d.getUTCFullYear(),d.getUTCMonth()+1,0))];
  if(period==='accounting'){ if(!cal)return null; const f=fiscal(cal,d); return [f.start,f.end]; }
  return [d,d];
 }
 // The window before it: the same kind of window ending the day before (record_store.previous_window). A day's is the
 // production weekday before it (resolve calls this only with the calendar).
 function before(cal,start,period){
  if(period==='day'){ let p=add(start,-1); for(let i=0;i<7&&!cal.weekdays.has(weekday(p));i++)p=add(p,-1); return [p,p]; }
  if(period==='week')return [add(start,-7),add(start,-3)];
  return span(cal,add(start,-1),period);
 }
 function production(cal,a,b){ const out=[]; for(let d=a;d<=b;d=add(d,1))if(cal.weekdays.has(weekday(d)))out.push(iso(d)); return out; }
 function inData(cal,a,b){ const lo=iso(a), hi=iso(b); return cal.days.filter(x=>x>=lo&&x<=hi); }
 // Everything the rail says about a selection, as data: the window, the one before it, how many of their production
 // days the calendar holds and the data holds, the 4-4-5 period's number, weeks and fiscal year. periods.resolve is the
 // server's side of the same record; tests/test_resolved.py compares the two.
 function resolve(cal,day,period){
  if(!cal||!valid(day)||!(period in NOUN))return null;
  const d=utc(day), [start,end]=span(cal,d,period), [ps,pe]=before(cal,start,period);
  const days=production(cal,start,end), held=inData(cal,start,end), prior=production(cal,ps,pe), priorHeld=inData(cal,ps,pe);
  const out={period,anchor:day,start:iso(start),end:iso(end),previous_start:iso(ps),previous_end:iso(pe),
   production_days:days.length,in_data:held.length,first_production_day:days[0]||null,last_production_day:days[days.length-1]||null,
   previous_production_days:prior.length,previous_in_data:priorHeld.length,
   previous_first_production_day:prior[0]||null,previous_last_production_day:prior[prior.length-1]||null,fiscal:null,previous_fiscal:null};
  if(period==='accounting'){ const f=fiscal(cal,d), p=fiscal(cal,ps); out.fiscal={number:f.number,weeks:f.weeks,year:f.year,fy:f.fy}; out.previous_fiscal={number:p.number,weeks:p.weeks,year:p.year,fy:p.fy}; }
  return out;
 }
 // Where ‹ or › moves the anchor under a window: the first production day in the data of the next window that holds one,
 // or of the previous one; under Day the next or previous production day in the data. null at the ends of the data.
 function step(cal,day,period,direction){
  if(!cal||!valid(day))return null;
  const days=cal.days;
  if(period==='day'){ const i=days.indexOf(day), j=i<0?(direction>0?0:days.length-1):i+direction; return j>=0&&j<days.length?days[j]:null; }
  const range=span(cal,utc(day),period); if(!range)return null;
  const [first,last]=range.map(iso);
  if(direction>0)return days.find(x=>x>last)||null;
  const earlier=days.filter(x=>x<first); if(!earlier.length)return null;
  const start=iso(span(cal,utc(earlier[earlier.length-1]),period)[0]);
  return days.find(x=>x>=start)||null;
 }
 // ---- Words
 const dayWords=(d,year=true)=>`${WD[d.getUTCDay()]} ${d.getUTCDate()} ${MON[d.getUTCMonth()]}${year?' '+d.getUTCFullYear():''}`;   // Wed 26 Aug 2026
 // Mon 24 – Fri 28 Aug 2026; Mon 31 Aug – Fri 4 Sep 2026; Mon 30 Dec 2024 – Fri 3 Jan 2025. `full` names both months;
 // `year` false drops the year the reader already has.
 function range(a,b,{full=false,year=true}={}){
  const y=a.getUTCFullYear()!==b.getUTCFullYear();
  const left=y?dayWords(a):(!full&&a.getUTCMonth()===b.getUTCMonth()?`${WD[a.getUTCDay()]} ${a.getUTCDate()}`:dayWords(a,false));
  return `${left} – ${dayWords(b,year||y)}`;
 }
 // 24–28 Aug 2026; 31 Aug – 4 Sep 2026; 30 Dec 2024 – 3 Jan 2025: the top sentence's short form.
 function shortRange(a,b){
  const one=d=>`${d.getUTCDate()} ${MON[d.getUTCMonth()]}`;
  if(a.getUTCFullYear()!==b.getUTCFullYear())return `${one(a)} ${a.getUTCFullYear()} – ${one(b)} ${b.getUTCFullYear()}`;
  if(a.getUTCMonth()===b.getUTCMonth())return `${a.getUTCDate()}–${b.getUTCDate()} ${MON[b.getUTCMonth()]} ${b.getUTCFullYear()}`;
  return `${one(a)} – ${one(b)} ${b.getUTCFullYear()}`;
 }
 const who=s=>s.scope==='day'?'all three shifts':`shift ${s.shift} (${SHIFT_HOURS[s.shift]||''})`;
 function count(n,held,noun='production days'){ return held===n?`${n} ${noun}`:`${held} of ${n} ${noun} in the data`; }
 // The resolved line under the Period control, and its muted second line (what the answer compares with):
 //   Day      Wed 26 Aug 2026 · shift 2 (15:00–23:00)          | compared with the previous production day, Tue 25 Aug
 //   Week     Mon 24 – Fri 28 Aug 2026 · 5 production days · 15 shifts   | compared with the previous week, Mon 17 – Fri 21 Aug
 //   Month    August 2026 · 21 production days                 | compared with the previous month, July 2026
 //   4-4-5    P1 FY27 · 4 weeks · Mon 3 Aug – Fri 28 Aug 2026  | compared with the previous period, P12 FY26 · Mon 29 Jun – Fri 31 Jul
 // A window that runs past the data says how much of it the data holds ("3 of 5 production days in the data"); under a
 // week or a month one shift reads "shift 2 only, across the week", under a 4-4-5 period "shift 2 only".
 function line(cal,s){
  const r=resolve(cal,s.day,s.period); if(!r)return {text:'',compare:''};
  const d=utc(s.day), a=r.first_production_day?utc(r.first_production_day):utc(r.start), b=r.last_production_day?utc(r.last_production_day):utc(r.end);
  const only=s.scope==='shift'?`shift ${s.shift} only, across the ${NOUN[s.period]}`:null, parts=[];
  if(s.period==='day')parts.push(dayWords(d),who(s));
  else if(s.period==='week')parts.push(range(a,b),count(r.production_days,r.in_data),only||`${r.in_data*cal.shifts} shifts`);
  else if(s.period==='month'){ parts.push(`${MONTH[d.getUTCMonth()]} ${d.getUTCFullYear()}`,count(r.production_days,r.in_data)); if(only)parts.push(only); }
  else { parts.push(`P${r.fiscal.number} ${r.fiscal.fy}`,`${r.fiscal.weeks} weeks`,range(a,b,{full:true})); if(r.in_data!==r.production_days)parts.push(count(r.production_days,r.in_data)); if(only)parts.push(`shift ${s.shift} only`); }   // the line names the period and its weeks first: "across the period" would repeat it, and the longest line (a period past the data, one shift) keeps to two lines at 390 px
  return {text:parts.join(' · '),compare:compareLine(cal,r,b)};
 }
 function compareLine(cal,r,shownEnd){
  const noun=NOUN[r.period];
  if(!r.previous_in_data)return `no earlier ${noun} in the data: nothing to compare with`;
  const a=utc(r.previous_first_production_day||r.previous_start), b=utc(r.previous_last_production_day||r.previous_end), year=b.getUTCFullYear()!==shownEnd.getUTCFullYear();
  let what;
  if(r.period==='day')what=dayWords(a,year);
  else if(r.period==='week')what=range(a,b,{year});
  else if(r.period==='month')what=`${MONTH[a.getUTCMonth()]} ${a.getUTCFullYear()}`;
  else what=`P${r.previous_fiscal.number} ${r.previous_fiscal.fy} · ${range(a,b,{full:true,year})}`;
  const partial=r.previous_in_data!==r.previous_production_days?` (${count(r.previous_production_days,r.previous_in_data)})`:'';
  return `compared with the previous ${noun}, ${what}${partial}`;
 }
 // The sentence at the top of the main column: "Looking at shift 2 on Wed 26 Aug 2026", "Looking at the week of
 // 24–28 Aug 2026, all shifts".
 function sentence(cal,s){
  if(!valid(s.day))return '';
  const d=utc(s.day), all=s.scope==='day';
  if(s.period==='day')return `Looking at ${all?'all shifts':`shift ${s.shift}`} on ${dayWords(d)}`;
  const tail=all?'all shifts':`shift ${s.shift} only`;
  if(s.period==='month')return `Looking at ${MONTH[d.getUTCMonth()]} ${d.getUTCFullYear()}, ${tail}`;
  const r=resolve(cal,s.day,s.period), [start,end]=span(cal,d,s.period)||[d,d];
  const a=r&&r.first_production_day?utc(r.first_production_day):start, b=r&&r.last_production_day?utc(r.last_production_day):(s.period==='week'?end:d);
  if(s.period==='week')return `Looking at the week of ${shortRange(a,b)}, ${tail}`;
  return r?`Looking at P${r.fiscal.number} ${r.fiscal.fy} (${shortRange(a,b)}), ${tail}`:`Looking at the 4-4-5 period of ${dayWords(d)}, ${tail}`;
 }
 // The window on a card's title line, fixed when the card is asked: "Wed 26 Aug 2026", "week of Mon 24 – Fri 28 Aug
 // 2026", "August 2026", "P1 FY27 · Mon 3 Aug – Fri 28 Aug 2026".
 function title(cal,s){
  if(!valid(s.day))return String(s.day);
  const d=utc(s.day);
  if(s.period==='month')return `${MONTH[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
  if(s.period==='week'){ const [a,b]=span(cal,d,'week'); return `week of ${range(a,b)}`; }
  if(s.period==='accounting'){
   const r=resolve(cal,s.day,s.period); if(!r)return `4-4-5 period of ${dayWords(d)}`;
   return `P${r.fiscal.number} ${r.fiscal.fy} · ${range(utc(r.first_production_day||r.start),utc(r.last_production_day||r.end),{full:true})}`;
  }
  return dayWords(d);
 }
 return {calendar,fiscal,span,before,resolve,step,line,sentence,title,range,shortRange,dayWords,SHIFT_HOURS,NOUN};
})();
if(typeof module!=='undefined'&&module.exports)module.exports=Resolved;
