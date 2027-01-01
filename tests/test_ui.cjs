// Unit-level UI checks with a minimal DOM stub; no browser session or visual QA.
const fs=require('node:fs'), vm=require('node:vm'), assert=require('node:assert/strict');
const html=fs.readFileSync('src/investigator/web/index.html','utf8');
class Element {
 constructor(tag){this.tag=tag;this.children=[];this.value='';this.dataset={};this.disabled=false;this.checked=false;this.textContent='';this.style={};this.events={};this.selectedOptions=[{textContent:'Week ending on date'}];}
 append(...items){this.children.push(...items);}
 replaceChildren(...items){this.children=items;}
 setAttribute(key,value){this[key]=value;}
 addEventListener(name,fn){this.events[name]=fn;}
 querySelector(){return null;}
 click(){}
}
const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element(m[1])]));
Object.assign(elements.day,{value:'2026-09-14'});elements.period.value='day';elements.shift.value='2';elements.scope.value='shift';elements.mode.value='offline';
const document={getElementById:id=>{assert.ok(elements[id],`Unknown control ${id}`);return elements[id];},createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),querySelectorAll:()=>[]};
const context={document,fetch:async()=>({ok:true,json:async()=>({days:['2026-09-01','2026-09-30'],token:'test',landing:{day:'2026-09-30',shift:2,url:'/corr/1/day/2026-09-30/shift/2'},evals:{badge:'160/160 golden · 12 ms p50',ran_at:'2026-11-09T19:21Z',commit:'abc1234'}})}),window:{addEventListener(){}},console,setTimeout,URL,URLSearchParams,Blob,AbortController};
vm.createContext(context);vm.runInContext(fs.readFileSync('src/investigator/web/trail.js','utf8'),context);vm.runInContext(fs.readFileSync('src/investigator/web/resolved.js','utf8'),context);vm.runInContext(fs.readFileSync('src/investigator/web/app.js','utf8'),context);   // trail.js and resolved.js first, as index.html loads them
// the resolved line under the Period control (issue #87): empty until /api/config has loaded, then the selection's days
vm.runInContext('config=undefined;updateScope()',context);assert.equal(elements.resolved.textContent,'');assert.equal(elements['resolved-compare'].textContent,'');
const CALENDAR=JSON.parse(fs.readFileSync('tests/ui_fixtures/config_calendar.json','utf8'));   // the calendar and days of the server's /api/config (tests/test_resolved.py)
vm.runInContext(`config=${JSON.stringify({...CALENDAR,token:'test'})}`,context);
vm.runInContext('updateScope()',context);assert.equal(elements.resolved.textContent,'Mon 14 Sep 2026 · shift 2 (15:00–23:00)');assert.equal(elements['resolved-compare'].textContent,'compared with the previous production day, Fri 11 Sep');assert.equal(elements.looking.textContent,'Looking at shift 2 on Mon 14 Sep 2026');
elements.scope.value='day';vm.runInContext('updateScope()',context);assert.equal(elements.resolved.textContent,'Mon 14 Sep 2026 · all three shifts');assert.equal(elements.looking.textContent,'Looking at all shifts on Mon 14 Sep 2026');
elements.scope.value='shift';vm.runInContext('updateScope()',context);assert.match(elements.resolved.textContent,/shift 2/);
elements.mode.value='openai';vm.runInContext('updateScope()',context);assert.equal(elements['key-label'].hidden,false);
// A week, month or 4-4-5 period keeps the question box, the agent select and the live key: the period tools answer
// questions about the selected window; the deterministic report moves to its own button.
elements.period.value='month';elements.period.events.change();assert.equal(elements.mode.value,'openai');assert.equal(elements['key-label'].hidden,false);
elements.period.value='week';vm.runInContext('updateScope()',context);assert.equal(elements.question.disabled,false);assert.equal(elements.mode.disabled,false);assert.equal(elements.report.hidden,false);assert.equal(elements.submit.textContent,'Ask');assert.match(elements['mode-help'].textContent,/^Ask about the selected week/);
elements.period.value='day';vm.runInContext('updateScope()',context);assert.equal(elements.question.disabled,false);assert.equal(elements.report.hidden,true);
elements.mode.value='offline';
// Anthropic locally: the key label and badge follow the selected provider, and the key travels under its own header name.
elements.mode.value='anthropic';vm.runInContext('updateScope()',context);assert.equal(elements['key-label'].hidden,false);assert.match(elements['key-label-text'].textContent,/^Anthropic API key/);assert.match(elements['mode-badge'].textContent,/Anthropic selected/);
elements.mode.value='openai';vm.runInContext('updateScope()',context);assert.match(elements['key-label-text'].textContent,/^OpenAI API key/);
assert.equal(vm.runInContext("JSON.stringify(Object.values(PROVIDERS).map(p=>p.header))",context),'["X-OpenAI-Key","X-Anthropic-Key"]');
// Public demo with only the Anthropic server key: the Agent control is offline-only and Anthropic is what "Ask the analyst" uses.
const options={openai:new Element('option'),anthropic:new Element('option')};for(const [v,o] of Object.entries(options)){o.value=v;o.removed=false;o.remove=()=>{o.removed=true;};}
elements.mode.querySelector=sel=>{const v=sel.match(/value="(\w+)"/)[1];return options[v]&&!options[v].removed?options[v]:null;};
vm.runInContext("config={public:true,live_modes:['anthropic'],live_model_available:true,days:['2026-09-01','2026-09-30'],token:'t'};applyPublicMode()",context);
assert.equal(elements.mode.value,'offline');/* issue #42: offline is the default even with a server key *//* issue #23: the model is a button on each answer, so both live options leave the control */assert.equal(options.anthropic.removed,true);assert.equal(options.openai.removed,true);assert.equal(elements.mode.disabled,true);assert.equal(elements['key-label'].hidden,true);assert.match(elements['mode-help'].textContent,/Ask the analyst.*Anthropic/);assert.equal(vm.runInContext('analystMode()',context),'anthropic');
elements.mode.querySelector=()=>null;
// Public demo: with the server's model available the default stays offline (issue #42) and the model is a choice; without it the OpenAI option is gone and offline is forced.
vm.runInContext("config={public:true,live_model_available:true,days:['2026-09-01','2026-09-30'],token:'t'};applyPublicMode()",context);assert.equal(elements.mode.value,'offline');assert.equal(elements['key-label'].hidden,true);assert.match(elements['mode-badge'].textContent,/model available/);
elements.mode.value='openai';vm.runInContext("config={public:true,live_model_available:false,days:['2026-09-01','2026-09-30'],token:'t'};applyPublicMode()",context);assert.equal(elements.mode.value,'offline');assert.equal(elements.mode.disabled,true);
// the owner's bands as /api/config serves them (targets.client_config): a tile whose row has no band is read against them
const TARGETS=Object.fromEntries(JSON.parse(fs.readFileSync('src/investigator/targets.json','utf8')).bands.map(b=>[b.id,{home_run:b.home_run,target:b.target,flag:b.flag,unit:b.unit}]));
vm.runInContext(`config={days:['2026-09-01','2026-09-30'],token:'test',targets:${JSON.stringify(TARGETS)}}`,context);elements.mode.disabled=false;elements.mode.value='offline';
const row={observed_shift_fpm:600,speed_to_target_pct:75,valid_setups:60,paper_changes:30,maintenance_pct:3,operator_pct:1,dry_end_pct:1.2,trim_pct:2,shear_pct:.5,throughput_in:94,lineal_per_setup:4800};
context.result={run_id:'test',session_id:'session',production_day:'2026-09-14',selected_shifts:[2],mode:'offline',status:'complete',context:{shift:2},usage:{tool_calls:1,model_calls:0},trace:[{tool:'get_shift_kpis',ok:true,elapsed_ms:1,data:{shift:2,coverage:'complete',rows:[row]}}],tables:[{title:'get_shift_notes',shift:2,coverage:'complete',rows:[{notes:'<script>untrusted</script>'}]}],charts:[{title:'Output heatmap',type:'calendar_heatmap',coverage:'complete',unit:'estimated good sq ft',rows:[{day:'2026-09-14',available:true,estimated_good_sqft:1000000,gross_sqft:1020000,speed_to_target_pct:75,downtime_pct:4,maintenance_pct:3,operator_pct:1,dry_end_pct:1.2,trim_pct:2,shear_pct:.5,paper_changes:27,valid_setups:60,heavy_hitter:'Upper knife / Knife jam',heavy_hitter_minutes:12,heavy_hitter_stops:3}]},{shift:2,coverage:'complete',unit:'ft/min',x:'wet_end_id',y:'actual_fpm',rows:[{wet_end_id:'W2-01',actual_fpm:600,target_fpm:800,speed_to_target_pct:75,grade:'200-C'}]}]};
const first=context.result.charts[0].rows[0];
context.result.charts[0].rows.push({...first,day:'2026-09-15',estimated_good_sqft:1500000},{...first,day:'2026-09-16',estimated_good_sqft:2000000},{day:'2026-09-17',available:false});
vm.runInContext('showResult(result)',context);assert.equal(elements.metrics.children.length,7);assert.equal(elements.tables.children.length,1);assert.equal(elements.charts.children.length,1);
// issue #63: the eleven numbers of the KPI row sit on seven tiles, one row of the card (value, unit, and a second number beneath)
assert.deepEqual(elements.metrics.children.map(t=>[t.children[0].textContent,t.children[1].children.map(c=>c.textContent).join(' '),t.children[2].textContent]),[['Speed','600.0 ft/min','75.0% of target'],['Maintenance','3.00 %','flag: over 2.5%'],['Operator','1.00 %','on target (2.5% or under)'],['Dry-end waste','1.20 %','of yield · over the 1% target, under the 1.25% flag'],['Trim','2.00 %','shear 0.50%'],['Setups','60','30 paper changes'],['Throughput','94.0 in','4,800 ft / setup']]);
assert.deepEqual(elements.metrics.children.filter(t=>/flag/.test(t.children[2].className)).map(t=>t.children[0].textContent),['Speed','Maintenance','Dry-end waste']);   // under target, over 2.5%, over the 1% target
vm.runInContext('showResult(result)',context);assert.equal(elements.charts.children.length,1);assert.equal(elements.tables.children.length,1);assert.equal(elements.trace.children.length,1);   // a second answer replaces the first one's evidence, never stacks on it
const heatmap=elements.heatmaps.children[0];
const cells=heatmap.children.find(e=>e.className==='heatmap-grid').children.filter(e=>e.tag==='button');
assert.deepEqual(cells.slice(0,3).map(e=>e.style.backgroundColor),['rgba(8, 127, 117, 0.220)','rgba(8, 127, 117, 0.610)','rgba(8, 127, 117, 1.000)']);
assert.equal(cells[3].style.backgroundColor,undefined);assert.match(cells[3].className,/missing/);
// issue #36: the day number flips to white only on cells deep enough for white to read better than black (alpha 1 here, not .61).
assert.deepEqual(cells.slice(0,3).map(e=>/\bdeep\b/.test(e.className)),[false,false,true]);
assert.ok(vm.runInContext('heatLuminance(.96)',context)>.179&&vm.runInContext('heatLuminance(.965)',context)<.179);   // the flip sits where both inks clear 4.5:1
for(const phrase of ['estimated good','gross','speed','downtime','maintenance','operator','dry-end','trim','shear','27 paper changes','Dry-end setups: 60','heavy hitter Upper knife / Knife jam'])assert.ok(cells[0].title.includes(phrase),phrase);
assert.equal(cells[0]['aria-label'],cells[0].title);
const tip=heatmap.children.find(e=>e.className==='heatmap-tip');
for(const event of ['mouseenter','focus','click']){cells[1].events[event]();assert.equal(tip.textContent,cells[1].title);}
assert.ok(heatmap.children.some(e=>e.className==='heatmap-legend'));
assert.ok(html.indexOf('id="heatmaps"')<html.indexOf('id="metrics"'));
context.result.charts[0].rows=[first];vm.runInContext('showResult(result)',context);
assert.equal(elements.heatmaps.children.length,1);
assert.equal(elements.heatmaps.children[0].children.find(e=>e.className==='heatmap-grid').children.find(e=>e.tag==='button').style.backgroundColor,'rgba(8, 127, 117, 1.000)');
vm.runInContext('reset()',context);assert.equal(elements['card-foot'].hidden,true);assert.equal(elements.tables.children.length,0);   // no answer, no exports: the footer is hidden, never a disabled button
assert.equal(elements.heatmaps.children.length,0);

// ---- The resolved line (issue #87): each period's window in words, with what the answer compares with or its absence.
const days=['2026-08-03','2026-08-04','2026-09-11','2026-09-14','2026-09-30'];
const resolvedLine=state=>vm.runInContext(`Resolved.line(Resolved.calendar(${JSON.stringify(CALENDAR)}),${JSON.stringify(state)})`,context);
const lineOf=(day,period,scope,shift)=>{ const r=resolvedLine({day,period,scope,shift}); return [r.text,r.compare]; };
assert.deepEqual(lineOf('2026-09-14','day','shift',2),['Mon 14 Sep 2026 · shift 2 (15:00–23:00)','compared with the previous production day, Fri 11 Sep']);
assert.deepEqual(lineOf('2026-09-14','day','day',3),['Mon 14 Sep 2026 · all three shifts','compared with the previous production day, Fri 11 Sep']);
assert.deepEqual(lineOf('2026-09-14','week','shift',1),['Mon 14 – Fri 18 Sep 2026 · 5 production days · shift 1 only, across the week','compared with the previous week, Mon 7 – Fri 11 Sep']);
assert.deepEqual(lineOf('2026-09-02','week','day',1),['Mon 31 Aug – Fri 4 Sep 2026 · 5 production days · 15 shifts','compared with the previous week, Mon 24 – Fri 28 Aug']);
assert.deepEqual(lineOf('2026-09-14','month','shift',2),['September 2026 · 22 production days · shift 2 only, across the month','compared with the previous month, August 2026']);
assert.deepEqual(lineOf('2025-01-15','month','shift',2),['January 2025 · 23 production days · shift 2 only, across the month','no earlier month in the data: nothing to compare with']);
assert.deepEqual(lineOf('2025-01-01','day','shift',2),['Wed 1 Jan 2025 · shift 2 (15:00–23:00)','no earlier production day in the data: nothing to compare with']);
assert.deepEqual(lineOf('2025-01-02','week','shift',2)[1],'no earlier week in the data: nothing to compare with');
assert.deepEqual(lineOf('2026-09-14','accounting','shift',2),['P2 FY27 · 4 weeks · Mon 31 Aug – Fri 25 Sep 2026 · shift 2 only','compared with the previous period, P1 FY27 · Mon 3 Aug – Fri 28 Aug']);
assert.deepEqual(lineOf('2026-01-05','week','day',2),['Mon 5 – Fri 9 Jan 2026 · 5 production days · 15 shifts','compared with the previous week, Mon 29 Dec 2025 – Fri 2 Jan 2026']);   // a previous window in another year names it
assert.deepEqual(lineOf('2026-09-30','week','day',2),['Mon 28 Sep – Fri 2 Oct 2026 · 3 of 5 production days in the data · 9 shifts','compared with the previous week, Mon 21 – Fri 25 Sep']);   // the data ends on the Wednesday
// shift 3 runs past midnight: its hours say so (the coordinator's review of PR #197, fix 3)
assert.equal(lineOf('2026-09-14','day','shift',3)[0],'Mon 14 Sep 2026 · shift 3 (23:00–07:00 next day)');
// At 390 px the resolved line fits on two lines (issue #87; the coordinator's review of PR #197, fix 2): a length budget over
// every anchor, period and shift of the golden calendar and of one whose data ends inside a 4-4-5 period that crosses a
// year (as the live window does on 31 Dec 2026), so every coverage (whole, past the data's first day, past its last) is in
// it. 110 characters of these lines wrap to two lines of the 336 px rail sheet at 12 px in headless Chromium; the PR body
// has the measurement of the longest.
{const LINE_BUDGET=110, weekdayList=(a,b)=>{const out=[];for(let d=new Date(a+'T00:00:00Z');d<=new Date(b+'T00:00:00Z');d=new Date(d.getTime()+864e5))if(d.getUTCDay()%6)out.push(d.toISOString().slice(0,10));return out;};
 let worst={length:0};
 for(const days of [CALENDAR.days,weekdayList('2025-01-01','2026-12-31')]){
  const cal=JSON.stringify({calendar:CALENDAR.calendar,days});
  const longest=vm.runInContext(`(()=>{const c=Resolved.calendar(${cal});let w='';for(const day of c.days)for(const period of ['day','week','month','accounting'])for(const [scope,shift] of [['day',2],['shift',1],['shift',2],['shift',3]]){const t=Resolved.line(c,{day,period,scope,shift}).text;if(t.length>w.length)w=t;}return w;})()`,context);
  if(longest.length>worst.length)worst=longest;
 }
 assert.ok(worst.length<=LINE_BUDGET,`the longest resolved line is ${worst.length} characters, over the two-line budget of ${LINE_BUDGET}: ${worst}`);
 assert.equal(worst,'P6 FY25 · 5 weeks · Mon 30 Dec 2024 – Fri 31 Jan 2025 · 23 of 25 production days in the data · shift 1 only');}   // the data's first 4-4-5 period, one shift: no fact dropped

// ---- Weekend rejection: the reason names the weekday, the accepted day is restored, the note is shown.
assert.match(vm.runInContext(`dayRejection('2026-09-12',${JSON.stringify(days)})`,context),/^Saturday 12 Sep 2026 is a Saturday: the plant is down at weekends.*Monday to Friday, 3 Aug 2026 to 30 Sep 2026/);
assert.match(vm.runInContext(`dayRejection('2026-10-05',${JSON.stringify(days)})`,context),/outside the record store/);
assert.equal(vm.runInContext(`dayRejection('2026-09-14',${JSON.stringify(days)})`,context),null);
vm.runInContext(`config={days:${JSON.stringify(days)},first_day:'2026-08-03',last_day:'2026-09-30',token:'t',calendar:${JSON.stringify(CALENDAR.calendar)}};acceptedDay='2026-09-14'`,context);
elements.day.value='2026-09-13';const rejection=elements.day.events.change();
assert.match(rejection,/Sunday 13 Sep 2026 is a Sunday/);assert.equal(elements.day.value,'2026-09-14');assert.equal(elements['day-note'].hidden,false);assert.equal(elements['day-note'].textContent,rejection);
elements.day.value='2026-09-11';assert.equal(elements.day.events.change(),null);assert.equal(elements['day-note'].hidden,true);assert.match(elements.resolved.textContent,/^Fri 11 Sep 2026/);
elements.day.value='2026-09-14';elements.day.events.change();

// ---- Segmented buttons mirror the hidden selects; the canned questions are a short list plus "More questions".
vm.runInContext('renderSegments();renderQuestionChips()',context);
const pressed=group=>elements[group+'-seg'].children.filter(b=>b['aria-pressed']==='true').map(b=>b.dataset.value);
assert.deepEqual(elements['period-seg'].children.map(b=>b.dataset.value),['day','week','month','accounting']);
assert.deepEqual(elements['shift-seg'].children.map(b=>b.textContent),['1 · 7–3','2 · 3–11','3 · 11–7','All']);   // the rail's shift buttons carry the hours (#63)
assert.deepEqual(pressed('period'),['day']);assert.deepEqual(pressed('shift'),['2']);
elements['shift-seg'].children.find(b=>b.dataset.value==='all').events.click();assert.equal(elements.scope.value,'day');assert.deepEqual(pressed('shift'),['all']);
elements['shift-seg'].children.find(b=>b.dataset.value==='1').events.click();assert.equal(elements.scope.value,'shift');assert.equal(elements.shift.value,'1');
elements['shift-seg'].children.find(b=>b.dataset.value==='2').events.click();
elements['period-seg'].children.find(b=>b.dataset.value==='month').events.click();assert.equal(elements.period.value,'month');assert.equal(elements.question.disabled,false);
// Under a period the questions follow the window word and the per-shift matrices are hidden; under Day everything shows.
const chipList=()=>[...elements.examples.children,...elements['examples-more'].children];
assert.ok(chipList().some(b=>b.textContent==='Costliest reason this month'&&b.dataset.question==='Which downtime reason cost the most minutes this month?'&&!b.hidden));
assert.ok(chipList().some(b=>b.textContent==='This month vs last'&&b.dataset.question==='How did this month go versus the previous one?'));
assert.deepEqual(chipList().filter(b=>b.hidden).map(b=>b.textContent),['Setup matrix','Read notes','Compare shifts','Rank losses','Orders + quantities']);
assert.equal(chipList().filter(b=>b.disabled).length,0);
assert.equal(elements.report.hidden,false);
elements['period-seg'].children.find(b=>b.dataset.value==='accounting').events.click();assert.ok(chipList().some(b=>b.dataset.question==='Stops per day this period'));
elements['period-seg'].children.find(b=>b.dataset.value==='day').events.click();assert.equal(elements.period.value,'day');assert.equal(chipList().filter(b=>b.hidden).length,0);assert.ok(chipList().some(b=>b.textContent==='Costliest reason this week'));
assert.deepEqual(elements.examples.children.map(b=>b.textContent),['Why was this shift slow?','Where is the money?','Speed to target','Dry-end waste','Costliest reason this week','This week vs last','Summary + charts']);   // the short list (#31b: the money question second, "Bond or warp?" into the fold so the rail still fits 1280x720); the other ten sit under "More questions"
assert.equal(elements['examples-more'].children.length,10);
const chips=chipList();
for(const q of ['How did September go versus August?','Which downtime reason cost the most minutes this week?','Is it bond or warp?','Stops per day this week','Trend of trim over eight weeks','Compare all shifts','Show orders and quantities'])assert.ok(chips.some(b=>b.dataset.question===q),q);
assert.equal(chips.find(b=>b.dataset.question==='Compare all shifts').dataset.scope,'day');

// ---- KPI tiles from a get_period_kpis envelope: change -> class, previous value, more, withheld.
const walk=(el,out=[])=>{for(const c of el.children||[]){out.push(c);walk(c,out);}return out;};
const kpiRow=(metric,label,unit,current,previous,delta,better,change)=>({metric,label,unit,current,previous,delta,better,change});
const kpiRows=[kpiRow('volume_msf','Volume','MSF',2252.2,2366.5,-114.3,'higher','worse'),kpiRow('downtime_pct','Downtime','% of scheduled minutes',2.11,1.48,0.63,'lower','worse'),kpiRow('shear_pct','Shear','% of gross',0.63,0.67,-0.04,'lower','better'),kpiRow('stops','Stops','count',7,7,0,'lower','same'),kpiRow('setups','Setup records','count',60,58,2,'neutral','neutral'),
 ...['speed_run_fpm','speed_all_fpm','minutes_per_stop','trim_pct','dry_end_pct','bale_pct','maintenance_pm_pct','operator_pct','lineal_ft','downtime_minutes','bond_pct'].map(m=>kpiRow(m,m,m==='dry_end_pct'?'% of yield after trim and shear':'% of gross',1,1,m==='dry_end_pct'?-0.03:0,'lower',m==='dry_end_pct'?'better':'same'))];
const envelope=(comparison)=>({tool:'get_period_kpis',window:{label:'2026-09-14 (Mon)',coverage:'complete'},previous_window:{label:'2026-09-11 (Fri)',coverage:'complete'},shift:2,coverage:'complete',comparison,rows:kpiRows,trace:{sql:'SELECT 1',parameters:[[1]]}});
context.result={run_id:'r',session_id:'s',production_day:'2026-09-14',selected_shifts:[],mode:'offline',status:'complete',context:{},usage:{tool_calls:2,model_calls:0},sections:[],trace:[{tool:'get_period_kpis',arguments:{window:{period:'day',anchor:'2026-09-14'},compare:true,shift:2},ok:true,elapsed_ms:3,data:envelope('complete')}],tables:[],charts:[]};
vm.runInContext('showResult(result)',context);
const tiles=walk(elements.kpis).filter(e=>/^tile\b/.test(e.className));
assert.equal(tiles.length,16);assert.equal(tiles.filter(t=>t.className.includes('extra')).length,4);
assert.equal(tiles[0].children[0].textContent,'Volume');   // priority order: volume first
const chipOf=t=>walk(t).find(e=>/^delta\b/.test(e.className));
const byLabel=Object.fromEntries(tiles.map(t=>[t.children[0].textContent,t]));
assert.match(chipOf(byLabel.Volume).className,/\bworse\b/);assert.equal(chipOf(byLabel.Volume).textContent,'▼ −114.3 MSF');
assert.match(chipOf(byLabel.Downtime).className,/\bworse\b/);assert.equal(chipOf(byLabel.Downtime).textContent,'▲ +0.63 pts');
assert.match(chipOf(byLabel.Shear).className,/\bbetter\b/);assert.match(byLabel.Shear.className,/\bbetter\b/);
assert.match(chipOf(byLabel.Stops).className,/\bsame\b/);assert.match(chipOf(byLabel['Setup records']).className,/\bneutral\b/);
assert.equal(walk(byLabel.Volume).find(e=>e.className==='prev').textContent,'prev 2,366.5 MSF');
// issue #177: a percent of any denominator reads as % on a tile and its change as points, so the chip fits a phone-width tile
// ("▼ −0.03 % of yield after trim and shear" ran 113 px past the card at 390 px); the tile's title names the denominator
assert.equal(chipOf(byLabel.dry_end_pct).textContent,'▼ −0.03 pts');assert.equal(walk(byLabel.dry_end_pct).find(e=>e.className==='prev').textContent,'prev 1 %');
assert.equal(walk(byLabel.Volume).find(e=>e.className==='v').children.map(c=>c.textContent).join(' '),'2,252.2 MSF');
const more=walk(elements.kpis).find(e=>/\bmore\b/.test(e.className));assert.equal(more.textContent,'Show 4 more');more.events.click();assert.equal(more.textContent,'Show fewer');
context.result.trace[0].data=envelope('withheld: a window is incomplete or unavailable');context.result.trace[0].data.rows=kpiRows.map(r=>({...r,delta:null,change:null}));
vm.runInContext('showResult(result)',context);
const withheld=walk(elements.kpis).filter(e=>/^delta\b/.test(e.className));
assert.equal(withheld.length,16);assert.ok(withheld.every(c=>c.className.includes('withheld')&&c.textContent==='withheld'));
assert.ok(walk(elements.kpis).some(e=>e.className==='warning-note'&&/Deltas withheld/.test(e.textContent)));
assert.ok(walk(elements.trace).some(e=>e.className==='tool'&&e.textContent==='get_period_kpis'));   // the trail row names the tool

// ---- Chart node counts from sample specs: paired bars when y2 is present, a line with partial weeks.
elements.charts.replaceChildren();
vm.runInContext(`showChart({type:'bar',title:'paired',coverage:'complete',unit:'per row: see unit',x:'label',y:'current',y2:'previous',rows:[{label:'Volume',unit:'MSF',current:10,previous:8,change:'better'},{label:'Trim',unit:'% of gross',current:3,previous:2.5},{label:'Stops',unit:'count',current:5,previous:null}]})`,context);
let marks=walk(elements.charts);
assert.equal(marks.filter(e=>e.class==='bar cur').length,3);assert.equal(marks.filter(e=>e.class==='bar prev').length,2);
assert.ok(marks.some(e=>e.className==='lg'));
elements.charts.replaceChildren();
vm.runInContext(`showChart({type:'line',title:'trend',coverage:'partial',unit:'% of gross',x:'week_start',y:'value',rows:[{week_start:'2026-08-24',value:2.9,partial:false,production_days:5},{week_start:'2026-08-31',value:3.0,partial:false,production_days:5},{week_start:'2026-09-07',value:3.1,partial:false,production_days:5},{week_start:'2026-09-14',value:3.15,partial:true,production_days:3}]})`,context);
marks=walk(elements.charts);
assert.equal(marks.filter(e=>e.class==='line').length,1);assert.equal(marks.filter(e=>/^dot\b/.test(e.class)).length,4);assert.equal(marks.filter(e=>e.class==='dot partial').length,1);
assert.ok(marks.some(e=>e.tag==='text'&&e.textContent==='partial'));
elements.charts.replaceChildren();
vm.runInContext(`showChart({type:'bar',title:'pareto',coverage:'complete',unit:'minutes',x:'category',y:'minutes',y2:'previous_minutes',rows:[{category:'Other',stops:11,minutes:140.9,share_pct:44,cumulative_pct:44,previous_minutes:157},{category:'Order change',stops:37,minutes:46.7,share_pct:14.6,cumulative_pct:58.6,previous_minutes:33.3}]})`,context);
marks=walk(elements.charts);
assert.equal(marks.filter(e=>e.class==='bar vital').length,2);assert.ok(marks.some(e=>e.tag==='text'&&e.textContent==='141 · 44% · cum 44%'));
elements.charts.replaceChildren();
vm.runInContext(`showChart({type:'bar',title:'waste',coverage:'complete',unit:'% of gross',x:'label',y:'pct_of_gross',y2:'previous_pct_of_gross',rows:[{category:'trim',label:'Side trim',pct_of_gross:3.1,previous_pct_of_gross:3.0},{category:'bond',label:'Dry-end: bond',pct_of_gross:0.4,previous_pct_of_gross:0.4},{category:'warp',label:'Dry-end: warp',pct_of_gross:0.33,previous_pct_of_gross:0.47},{category:'misalignment',label:'Dry-end: misalignment',pct_of_gross:0.3,previous_pct_of_gross:0.3},{category:'moisture',label:'Dry-end: moisture',pct_of_gross:0.06,previous_pct_of_gross:0.05},{category:'other',label:'Dry-end: other (cracking, handling, paper, print)',pct_of_gross:0.1,previous_pct_of_gross:0.1}]})`,context);
marks=walk(elements.charts);
assert.equal(marks.filter(e=>/^seg s[1-5]$/.test(e.class)).length,10);  // two stacked bars x five segments (bond, warp, misalignment, moisture, other)
assert.equal(marks.filter(e=>e.class==='bar cur').length,1);           // the non-dry-end categories paired beneath
elements.charts.replaceChildren();
const wetEnds=Array.from({length:12},(_,i)=>({wet_end_id:'WE'+i,actual_fpm:400+i*30,target_fpm:800,speed_to_target_pct:50+i*3,grade:'200-C'}));
vm.runInContext(`showChart({shift:2,coverage:'complete',unit:'ft/min',x:'wet_end_id',y:'actual_fpm',rows:${JSON.stringify(wetEnds)}})`,context);
marks=walk(elements.charts);
assert.equal(marks.filter(e=>e.class==='bar cur').length,10);          // five best and five worst of twelve
const toggle=marks.find(e=>e.tag==='button');assert.equal(toggle.textContent,'Show all 12');toggle.events.click();
assert.equal(walk(elements.charts).filter(e=>e.class==='bar cur').length,12);
assert.ok(walk(elements.charts).some(e=>/Includes downtime\./.test(e.textContent||'')));   // elapsed wet-end speed includes downtime
// Speed by grade (issue #74) charts speed without stops against each grade target: same marks, its own wording.
elements.charts.replaceChildren();
vm.runInContext(`showChart({type:'bar',title:'Speed by grade vs target (ft/min without stops): week',shift:2,coverage:'complete',unit:'ft/min',x:'grade',y:'speed_run_fpm',rows:[{grade:'32-C',speed_run_fpm:828.4,target_fpm:900,speed_to_target_pct:92},{grade:'275-BC',speed_run_fpm:449.6,target_fpm:500,speed_to_target_pct:89.9}]})`,context);
marks=walk(elements.charts);
assert.equal(marks.filter(e=>e.class==='bar cur').length,2);assert.equal(marks.filter(e=>e.class==='target').length,2);
assert.ok(marks.some(e=>e.textContent==='Value = ft/min without stops / % of target; the mark is the grade target.'));
assert.ok(marks.some(e=>e['aria-label']==='32-C: 828.4 ft/min; target 900.0; 92.0% of target. Without stops.'));
assert.ok(!marks.some(e=>/Includes downtime/.test((e.textContent||'')+(e['aria-label']||''))));

// Speed variance (issue #92): a waterfall from the reference speed through each bucket to the speed with stops;
// a loss bar steps left in the warm series, an offset right in the cool one, and the two ends are level marks.
elements.charts.replaceChildren();
vm.runInContext(`showChart({type:'waterfall',title:'Speed gap by contributor (ft/min): week against shift 1 (shift 3)',shift:3,coverage:'complete',unit:'ft/min',x:'label',y:'gap_fpm',start:615.8,end:571.2,gap:44.62,start_label:'Shift 1',end_label:'Shift 3',rows:[{bucket:'below_baseline',label:'Below baseline',gap_fpm:60.15,share_of_gap_pct:134.8,top_item:'275-BC',top_item_fpm:12.79},{bucket:'mix',label:'Grade mix',gap_fpm:27.37,share_of_gap_pct:61.3,top_item:'275-BC',top_item_fpm:14.22},{bucket:'setups',label:'Setups',gap_fpm:-2.33,share_of_gap_pct:-5.2,top_item:'32-C',top_item_fpm:-1.1},{bucket:'stops',label:'Stops',gap_fpm:-40.57,share_of_gap_pct:-90.9,top_item:'Planned maintenance',top_item_fpm:-33.5}]})`,context);
marks=walk(elements.charts);
assert.equal(marks.filter(e=>e.class==='bar loss').length,2);assert.equal(marks.filter(e=>e.class==='bar offset').length,2);
assert.equal(marks.filter(e=>e.class==='level').length,2);assert.equal(marks.filter(e=>e.class==='connector').length,5);
assert.ok(marks.some(e=>e.tag==='text'&&e.textContent==='615.8 ft/min'));assert.ok(marks.some(e=>e.tag==='text'&&e.textContent==='571.2 ft/min'));
assert.ok(marks.some(e=>e.tag==='text'&&e.textContent==='−60.1 · 135%'));assert.ok(marks.some(e=>e.tag==='text'&&e.textContent==='+40.6 · -91%'));
assert.ok(marks.some(e=>e['aria-label']==='Shift 1: 615.8 ft/min'));assert.ok(marks.some(e=>e['aria-label']==='Stops: +40.6 ft/min, -90.9% of the gap; largest Planned maintenance, 33.5 ft/min.'));
assert.ok(marks.some(e=>/^Losses of 44\.6 ft\/min from the reference.*does not start at zero/.test(e.textContent||'')));   // the caption's gap is the tool's gap_fpm
assert.ok(marks.some(e=>e.className==='lg'));

// ---- Messages: consecutive reported-note lines fold into one disclosure.
elements.messages.replaceChildren();
vm.runInContext(`message('Investigator',['Shift 2: 600 ft/min.','Shift 2, ST1 - reported note (synthetic, unverified): a','Shift 2, ST2 - reported note (synthetic, unverified): b','Done.'])`,context);
const msg=elements.messages.children[0];
assert.equal(msg.children.length,4);   // label, paragraph, one note group, paragraph
assert.equal(msg.children[2].className,'note-group');assert.equal(msg.children[2].children[0].textContent,'2 reported notes (synthetic, unverified — observations, not causes)');
console.log('UI unit checks passed: resolved line, weekend rejection, segments, chip groups, KPI tiles, charts, trail row, note folding, heatmap, PDF state.');

// ---- issue #33: with a frame scheduler, tables and charts paint before the trace is built; a newer answer cancels a stale trace.
{
 const frames=[];
 context.requestAnimationFrame=f=>{frames.push(f);return frames.length;};
 vm.runInContext("result={run_id:'a',session_id:'s',production_day:'2026-09-14',selected_shifts:[2],mode:'offline',status:'complete',context:{},usage:{tool_calls:1,model_calls:0},sections:[],trace:[{tool:'get_shift_notes',ok:true,elapsed_ms:1,arguments:{shift:2},data:{shift:2,coverage:'complete',rows:[]}}],tables:[{title:'get_shift_notes',shift:2,coverage:'complete',rows:[{notes:'x'}]}],charts:[{shift:2,coverage:'complete',unit:'ft/min',x:'wet_end_id',y:'actual_fpm',rows:[{wet_end_id:'W2-01',actual_fpm:600,target_fpm:800,speed_to_target_pct:75,grade:'200-C'}]}]}",context);
 vm.runInContext('showResult(result)',context);
 assert.equal(elements.charts.children.length,1);assert.equal(elements.tables.children.length,1);
 assert.equal(elements.trace.children.length,0);              // not yet: first paint carries the evidence, not the trail
 const drain=()=>{while(frames.length)frames.shift()();};      // a rAF callback runs before its frame paints, so the trace is two frames deep
 assert.equal(frames.length,1);frames.shift()();
 assert.equal(elements.trace.children.length,0);              // first frame: still nothing, the paint happens after this callback
 assert.equal(frames.length,1);frames.shift()();
 assert.equal(elements.trace.children.length,1);              // second frame, after the paint: the trail is built
 vm.runInContext('showResult(result)',context);const stale=frames.shift();
 vm.runInContext('showResult(Object.assign({},result,{run_id:"newer"}))',context);const fresh=frames.shift();
 stale();drain();assert.equal(elements.trace.children.length,0);   // the stale chain sees a newer answer and does nothing
 fresh();drain();assert.equal(elements.trace.children.length,1);
 delete context.requestAnimationFrame;                         // later checks run synchronously again
 console.log('UI issue-33 checks passed: tables and charts paint before the trace; a stale frame is skipped.');
}

// ---- issue #40, reordered by #75: the query box, step 1 open, built in the first paint, is one line under the answer
// (`3 queries · 4 ms · Show SQL`) until it is opened; the per-step data ("What came back") stays below and keeps #33's
// two-frame deferral; the copy text is the SQL with its bound values; charts and tables link back to their query box;
// on a phone every box is one line with the SQL on tap.
{
 const at=id=>html.indexOf(`id="${id}"`);
 assert.ok(at('ask')<at('card-title')&&at('card-title')<at('messages')&&at('messages')<at('charts'),'the ask bar, the title line, then the headline and findings, then the charts (#75)');
 assert.ok(at('charts')<at('look')&&at('look')<at('queries')&&at('queries')<at('tables')&&at('tables')<at('trace'),'where to look, then the one-line query box, then the evidence, then the per-step data');
 assert.ok(html.includes('<details id="execution"><summary>What came back, per query'));
 const frames=[]; context.requestAnimationFrame=f=>{frames.push(f);return frames.length;};
 const copied=[]; context.navigator={clipboard:{writeText:async t=>{copied.push(t);}}};
 const sql='SELECT reason, sum(seconds)/60 AS minutes\nFROM stops WHERE shift = ?\nGROUP BY reason';
 vm.runInContext(`result={run_id:'q',session_id:'s',production_day:'2026-09-14',selected_shifts:[2],mode:'offline',status:'complete',context:{},usage:{tool_calls:3,model_calls:0},sections:['Shift 2 lost 14.9 minutes.'],
  trace:[{result_id:'r:1',tool:'get_downtime_breakdown',arguments:{shift:2,group_by:'reason',kind:null},ok:true,elapsed_ms:2.14,data:{shift:2,coverage:'complete',rows:[{category:'Order change',down_minutes:9.2},{category:'Knife jam',down_minutes:5.7}],trace:{sql:${JSON.stringify(sql)},parameters:[2]}}},
         {result_id:'r:2',tool:'get_shift_notes',arguments:{shift:2},ok:true,elapsed_ms:1.8,data:{shift:2,coverage:'complete',rows:[{notes:'n'}],trace:{sql:'SELECT notes FROM notes WHERE shift = ?',parameters:[2]}}},
         {result_id:'r:3',tool:'render_chart',arguments:{result_id:'r:1'},ok:true,elapsed_ms:0.05,data:{shift:2,coverage:'complete',rows:[{category:'Order change',down_minutes:9.2}],type:'bar',x:'category',y:'down_minutes',unit:'minutes',source_result_id:'r:1'}}],
  tables:[{title:'get_shift_notes',shift:2,coverage:'complete',source_result_id:'r:2',rows:[{notes:'n'}]}],
  charts:[{type:'bar',source_result_id:'r:1',shift:2,coverage:'complete',unit:'minutes',x:'category',y:'down_minutes',rows:[{category:'Order change',down_minutes:9.2},{category:'Knife jam',down_minutes:5.7}]}]}`,context);
 vm.runInContext('showResult(result)',context);
 const q=elements.queries.children, boxes=q.filter(e=>/^query\b/.test(e.className));
 assert.ok(walk(q[q.length-1]).some(e=>e.textContent==='3 queries · 4 ms in the tools'));   // the tools' own time; the title line carries the wall time (#63)
 assert.deepEqual(boxes.map(b=>b.id),['query-0','query-1','query-2']);       // one block per tool step, in order, right after the head
 assert.deepEqual(boxes.map(b=>b.open),[true,false,false]);                   // step 1 open; the others one line with the SQL on tap
 assert.equal(q[q.length-1].className,'queries-foot');
 boxes[1].open=true;boxes[1].events.toggle();assert.deepEqual(boxes.map(b=>b.open),[false,true,false]);boxes[1].open=false;boxes[0].open=true;boxes[0].events.toggle();   // one open at a time: at desktop width its SQL sits in the pane beside the list (#63)
 assert.equal(elements.trace.children.length,0);                              // first paint: the boxes are there, the per-step data is not (#33)
 assert.equal(elements.charts.children.length,1);
 assert.deepEqual(boxes[0].children[0].children.map(c=>c.textContent),['get_downtime_breakdown','(shift=2, group_by=reason)','· 2 rows · 2.1 ms']);
 assert.equal(boxes[0].children[1].className,'sql');
 const copyBtn=walk(boxes[0]).find(e=>e.tag==='button');assert.equal(copyBtn.textContent,'Copy SQL');copyBtn.events.click();
 assert.deepEqual(copied,[sql+'\n\n-- bound values\n[2]']);                   // the copy text equals the SQL with its bound values
 assert.equal(vm.runInContext("sqlText({ok:true,data:{trace:{sql:'SELECT a,\\n        b FROM t\\n        WHERE x = ?',parameters:[1]}}})",context),'SELECT a,\nb FROM t\nWHERE x = ?\n\n-- bound values\n[1]');   // the Python string's indentation is dropped, nothing else
 assert.deepEqual(boxes[2].children[0].children.map(c=>c.textContent).slice(0,2),['render_chart','(result_id=query 1)']);   // a result id reads as the query it names
 assert.equal(vm.runInContext("sqlText({ok:true,data:{daily_sql:'SELECT 1 WHERE shift = ?',daily_parameters:[2]}})",context),'SELECT 1 WHERE shift = ?\n\n-- bound values\n[2]');   // the period report's per-day query carries its bound values too
 assert.equal(walk(boxes[0]).find(e=>e.className==='came-back').href,'#step-0');
 assert.ok(walk(boxes[2]).some(e=>e.tag==='a'&&e.href==='#query-0'));          // a render_chart step names the query it drew
 assert.ok(walk(elements.charts).some(e=>e.className==='query-link'&&e.href==='#query-0'));   // the chart links back to its query box
 assert.ok(walk(elements.tables).some(e=>e.className==='query-link'&&e.href==='#query-1'));   // so does the table
 vm.runInContext("showTable({title:'get_rankings',shift:2,coverage:'incomplete',source_result_id:'r:2',rows:[]})",context);   // an empty (withheld) table still links back
 assert.ok(walk(elements.tables.children[elements.tables.children.length-1]).some(e=>e.className==='query-link'&&e.href==='#query-1'));
 // a Pareto table names its split as a string (group_by:'reason'); the semantic title must not treat it as a list, or every
 // period Pareto page throws before it paints (data.group_by.join is not a function, found on main after #148)
 {const before=elements.tables.children.length;
  vm.runInContext("showTable({title:'get_downtime_pareto',shift:2,group_by:'reason',coverage:'complete',source_result_id:'r:1',rows:[{category:'Stacker',stops:3,minutes:5.5}]})",context);
  assert.equal(elements.tables.children.length,before+1);
  vm.runInContext("showTable({title:'semantic_query',label:'Downtime minutes',group_by:['grade','shift'],coverage:'complete',rows:[{grade:'26-C',shift:2,value:5}]})",context);
  assert.match(elements.tables.children[elements.tables.children.length-1].children[0].textContent,/Downtime minutes by grade and shift: semantic model rows/);}
 const copyAll=walk(q[q.length-1]).find(e=>e.textContent==='Copy all SQL');copyAll.events.click();
 assert.match(copied[1],/^-- query 1: get_downtime_breakdown\(shift=2, group_by=reason\)\nSELECT reason/);assert.match(copied[1],/\n\n-- query 2: get_shift_notes\(shift=2\)\nSELECT notes/);
 while(frames.length)frames.shift()();                                        // after the paint: the per-step rows exist, with the ids the boxes point at
 assert.deepEqual(elements.trace.children.map(e=>e.id),['step-0','step-1','step-2']);
 const byId=document.getElementById;document.getElementById=id=>id==='step-0'?elements.trace.children[0]:byId(id);
 elements.execution.open=false;walk(boxes[0]).find(e=>e.className==='came-back').events.click();
 assert.equal(elements.execution.open,true);assert.equal(elements.trace.children[0].open,true);   // "What came back" unfolds the trail and the step
 document.getElementById=byId;
 context.matchMedia=()=>({matches:true});vm.runInContext('showResult(result)',context);   // a phone: every box is one line
 assert.deepEqual(elements.queries.children.filter(e=>/^query\b/.test(e.className)).map(b=>b.open),[false,false,false]);
 assert.deepEqual(elements.queries.children.filter(e=>/^query\b/.test(e.className)).map(b=>!!b.hidden),[false,true,true]);   // the mockup's phone shows one query line; the rest fold behind "2 more queries" (#63)
 assert.ok(walk(elements.queries).some(e=>e.textContent==='2 more queries'));
 delete context.matchMedia;
 const phoneCss=fs.readFileSync('src/investigator/web/style.css','utf8');const phoneBlock=phoneCss.slice(phoneCss.indexOf('@media(max-width:850px)'));
 assert.ok(phoneBlock.includes('.query>summary .args{display:none}')&&phoneBlock.includes('.query>summary{flex-wrap:nowrap;overflow:hidden}'),'at 390 px each step is tool · rows · ms on one line; the SQL is on tap');
 // #63: more than four steps fold behind "N more queries"; the button shows them
 vm.runInContext('showResult(Object.assign({},result,{trace:[...result.trace,...result.trace].map((e,i)=>Object.assign({},e,{result_id:"x:"+i}))}))',context);
 const six=elements.queries.children.filter(e=>/^query\b/.test(e.className));assert.deepEqual(six.map(b=>!!b.hidden),[false,false,false,false,true,true]);
 const moreQ=walk(elements.queries).find(e=>e.textContent==='2 more queries');moreQ.events.click();assert.ok(six.every(b=>!b.hidden));assert.equal(moreQ.textContent,'Show fewer');assert.equal(moreQ['aria-expanded'],'true');
 vm.runInContext('reset()',context);assert.equal(elements.queries.children.length,0);
 delete context.requestAnimationFrame;delete context.navigator;
 console.log('UI issue-40 checks passed: query box built in the first paint with step 1 open; copy text is the SQL with bound values; links both ways; one line per step on a phone.');
}

// ---- issue #75: the answer shape. The server's sections carry two markers (`**figure**`, a leading `- `). The
// headline's figure is in display size with the rest of the line in the secondary ink; findings are a list, one bold
// figure each, its evidence a small link to the query box; a label line is small caps; a sixth bullet folds under
// "more"; where to look goes under the charts as links that ask their question offline; the text a reader sees is
// each section without its markers; the query box is one line (`N queries · M ms · Show SQL`) until it is opened.
{
 const textOf=e=>typeof e==='string'?e:(e.children&&e.children.length?e.children.map(textOf).join(''):(e.textContent||''));
 const strip=s=>(s.startsWith('- ')?s.slice(2):s).replace(/\*\*([^*]+)\*\*/g,'$1');
 elements.messages.replaceChildren();elements.look.replaceChildren();
 const bullets=['Order change: **6.37 min** of recorded downtime, the largest of 6 reasons (query 2 · row 0)','Knife / slitter jam: **4.65 min** (query 2 · row 1)',
  'Stacker: **2.28 min** (query 2 · row 2)','Raw material (roll): **1.65 min** (query 2 · row 3)','Glue / starch: **1.10 min** (query 2 · row 4)','Other: **0.50 min** (query 2 · row 5)'];
 const sections=['**89.0%** of grade target · 616.2 ft/min including downtime (query 1 · row 0)',...bullets.map(b=>'- '+b),'Reported sub-reasons','- Up warp (warp): **5,387.9 sq ft** (query 2 · detail 0)',
  'Stop minutes are allocated by interval overlap; a stop spanning two setups appears in both stop counts.','Where to look','- The setups on WE1, the slowest run → “Show the setup matrix”','- The same stops by equipment → “Show downtime by equipment”'];
 const asked=[];context.__asked=asked;vm.runInContext('var __ask=ask;ask=(q,o)=>{__asked.push([q,o]);return Promise.resolve();}',context);
 const rec={scope:{day:'2026-09-14',shift:2,scope:'shift',period:'day'},corrupt:false};context.__rec=rec;
 vm.runInContext(`message('',${JSON.stringify(sections)},'',__rec)`,context);
 const msg=elements.messages.children[0], [head,list,label,subs,more]=msg.children;
 assert.equal(head.className,'headline');assert.deepEqual(head.children.map(e=>[e.tag,e.className||'',e.textContent]),[['strong','figure','89.0%'],['span','clause',' of grade target · 616.2 ft/min including downtime'],['span','',' '],['a','ref','(query 1 · row 0)']]);
 assert.equal(head.children[3].href,'#query-0');                                                    // the evidence links to its query box
 assert.equal(list.tag,'ul');assert.equal(list.className,'findings');assert.equal(list.children.length,6);
 assert.ok(list.children.every(li=>li.children.filter(e=>e.className==='figure').length===1));    // exactly one bold figure per finding
 assert.deepEqual(list.children.map(li=>li.children.find(e=>e.className==='ref').href),['#query-1','#query-1','#query-1','#query-1','#query-1','#query-1']);
 assert.deepEqual(list.children.map(li=>!!li.hidden),[false,false,false,false,false,true]);        // five findings per card; the sixth folds under "more"
 assert.equal(label.className,'label');assert.equal(label.textContent,'Reported sub-reasons');      // a label line in small caps
 assert.ok(label.hidden&&subs.hidden,'a list with nothing left to show folds with its label: the fold is per card, not per list');
 assert.equal(more.textContent,'2 more');more.events.click();assert.ok(list.children.every(li=>!li.hidden)&&!label.hidden&&!subs.hidden);assert.equal(more.textContent,'Fewer');more.events.click();assert.ok(list.children[5].hidden&&subs.hidden);
 assert.equal(subs.children[0].children.find(e=>e.className==='ref').textContent,'(query 2 · detail 0)');
 const [caveat,lookLabel,lookList]=elements.look.children;
 assert.equal(caveat.className,'context-line');   // a plain line after the findings reads under the charts, so the chart follows the findings
 assert.equal(lookLabel.textContent,'Where to look');assert.equal(lookLabel.className,'label');assert.equal(lookList.className,'look-list');
 const link=lookList.children[0].children[2];assert.equal(link.className,'look-q');assert.equal(link.textContent,'“Show the setup matrix”');
 assert.ok(link.href.startsWith('/q?day=2026-09-14&shift=2&scope=shift&period=day&q=Show+the+setup+matrix'),link.href);   // an address: a modifier click opens it in a new tab
 link.events.click({preventDefault(){}});assert.deepEqual(asked.map(a=>[a[0],a[1].mode,a[1].scope]),[['Show the setup matrix','offline',rec.scope]]);   // a plain click asks it offline, in the card's scope
 // a card whose question moved the controls (the owner's downtime default, review of #111: asked on Monday, shift 2; answered
 // Friday, all shifts) asks its looks in the scope it answered, so "Show the shift notes for shift 2" opens Friday's notes
 assert.deepEqual(JSON.parse(JSON.stringify(vm.runInContext(`lookScope({scope:{day:'2026-09-14',shift:2,scope:'shift',period:'day'},result:{context:{production_day:'2026-09-11',shift:2,scope:'day'}}})`,context))),{day:'2026-09-11',shift:2,scope:'day',period:'day'});
 assert.deepEqual(JSON.parse(JSON.stringify(vm.runInContext(`lookScope({scope:{day:'2026-09-14',shift:2,scope:'shift',period:'day'},result:{context:{production_day:'2026-08-31',shift:2,scope:'shift',period:'fiscal'}}})`,context))),{day:'2026-08-31',shift:2,scope:'shift',period:'accounting'});
 assert.deepEqual(JSON.parse(JSON.stringify(vm.runInContext(`lookScope({scope:{day:'2026-09-14',shift:2,scope:'shift',period:'day'}})`,context))),{day:'2026-09-14',shift:2,scope:'shift',period:'day'});   // no answer yet: the asked scope
 // what a reader sees is the sections without their two markers, word for word and in order
 assert.deepEqual([textOf(head),...list.children.map(textOf),textOf(label),...subs.children.map(textOf),textOf(caveat),textOf(lookLabel),...lookList.children.map(textOf)],sections.map(strip));
 vm.runInContext('ask=__ask',context);
 // the query box: one line under the answer until it is opened; an evidence link opens it at its query
 vm.runInContext(`showResult({run_id:'s75',session_id:'s',production_day:'2026-09-14',selected_shifts:[2],mode:'offline',status:'complete',context:{},usage:{tool_calls:2,model_calls:0},sections:[],tables:[],charts:[],
  trace:[{result_id:'r:1',tool:'get_shift_kpis',arguments:{shift:2},ok:true,elapsed_ms:2.4,data:{shift:2,coverage:'complete',rows:[${JSON.stringify(row)}],trace:{sql:'SELECT 1',parameters:[2]}}},
         {result_id:'r:2',tool:'get_downtime_breakdown',arguments:{shift:2,group_by:'reason',kind:null},ok:true,elapsed_ms:1.4,data:{shift:2,coverage:'complete',rows:[],trace:{sql:'SELECT 2',parameters:[2]}}}]})`,context);
 const box=elements.queries, line=box.children[0], toggle=line.children[1];
 assert.equal(line.className,'queries-line');assert.equal(line.children[0].textContent,'2 queries · 4 ms');assert.equal(toggle.textContent,'Show SQL');
 assert.equal(box.className,'queries collapsed');assert.equal(toggle['aria-expanded'],'false');
 toggle.events.click();assert.equal(box.className,'queries');assert.equal(toggle.textContent,'Hide SQL');assert.equal(toggle['aria-expanded'],'true');
 toggle.events.click();assert.equal(box.className,'queries collapsed');
 const step=box.children.filter(e=>/^query\b/.test(e.className))[1];step.parentElement=box;const byId=document.getElementById;document.getElementById=id=>id==='query-1'?step:byId(id);
 vm.runInContext(`revealQuery({getAttribute:()=>'#query-1'})`,context);assert.equal(step.open,true);assert.equal(box.className,'queries');   // an evidence link opens the box at its query
 document.getElementById=byId;
 console.log('UI issue-75 checks passed: one headline with its display figure, findings with one bold figure and an evidence link each, small-caps labels, a sixth bullet folds, where to look asks offline, text equals the sections without markers, the query box is one line until opened.');
}

// ---- issue #36: light by default whatever the OS prefers; a pinned choice in localStorage wins; the toggle stays.
const themeSrc=fs.readFileSync('src/investigator/web/theme.js','utf8'), css=fs.readFileSync('src/investigator/web/style.css','utf8');
function visit({saved,osDark,withButton=true}={}){   // one page load: theme.js runs in <head>, then the header button exists
 const root=new Element('html'), button=new Element('button'), store=saved?{'csi-theme':saved}:{};
 const ctx={document:{documentElement:root,readyState:'complete',getElementById:id=>id==='theme'&&withButton?button:null,addEventListener(){}},
  localStorage:{getItem:k=>k in store?store[k]:null,setItem:(k,v)=>{store[k]=v;}},window:{matchMedia:()=>({matches:!!osDark})}};
 vm.createContext(ctx);vm.runInContext(themeSrc,ctx);return {root,button,store};
}
const fresh=visit({osDark:true});                                   // first visit with a dark OS theme renders light
assert.equal(fresh.root.dataset.theme,undefined);assert.equal(fresh.button.textContent,'Dark');assert.equal(fresh.button['aria-pressed'],'false');
fresh.button.events.click();                                        // toggling to dark pins it
assert.equal(fresh.root.dataset.theme,"dark");assert.equal(fresh.store["csi-theme"],"dark");assert.equal(fresh.button.textContent,"Light");assert.equal(fresh.button['aria-pressed'],'true');
const reload=visit({saved:'dark',osDark:false});                    // and a reload stays dark, even on a light OS
assert.equal(reload.root.dataset.theme,'dark');assert.equal(reload.button.textContent,'Light');
reload.button.events.click();assert.equal(reload.root.dataset.theme,'light');assert.equal(reload.store['csi-theme'],'light');
assert.equal(visit({saved:'light',osDark:true}).root.dataset.theme,'light');
assert.equal(visit({saved:'sepia',osDark:true}).root.dataset.theme,undefined);   // an unknown pinned value is ignored
assert.doesNotThrow(()=>visit({osDark:true,withButton:false}));     // the guide page without a button, or a page before the header, still loads
assert.ok(!css.includes('prefers-color-scheme'),'the stylesheet must not follow the OS theme');
assert.match(css,/:root\[data-theme="dark"\]\{/);                   // the dark tokens still exist for the pinned choice
assert.ok(html.includes('<script src="/theme.js"></script><meta charset'),'theme.js loads first in <head> so a pinned theme applies before first paint');
assert.match(html,/<button type="button" id="theme" class="theme-toggle"/);
assert.ok(/\.heatmap-scale\{[^}]*rgb\(8 127 117/.test(css)&&!css.includes('42 120 214'),'the legend ramp is the cell colour');
// Every light-theme series colour reads at 3:1 or better on the chart panel (WCAG 1.4.11), and chart text inks at 4.5:1.
// The panel is .chart's --surface-2, not the page surface: every chart SVG, legend swatch and heatmap cell is drawn on it.
const lightTokens=Object.fromEntries([...css.slice(css.indexOf(':root{'),css.indexOf(':root[data-theme="dark"]')).matchAll(/--([a-z0-9-]+):(#[0-9a-f]{6})/g)].map(m=>[m[1],m[2]]));
const lum=hex=>[1,3,5].map(i=>parseInt(hex.slice(i,i+2),16)/255).map(v=>v<=.03928?v/12.92:((v+.055)/1.055)**2.4).reduce((s,v,i)=>s+v*[.2126,.7152,.0722][i],0);
const contrast=(a,b)=>{const [hi,lo]=[lum(a),lum(b)].sort((x,y)=>y-x);return (hi+.05)/(lo+.05);};
assert.match(css,/\n\.chart\{[^}]*background:var\(--surface-2\)/,'chart marks are drawn on --surface-2');
const panel=lightTokens['surface-2'];
const onPanel=Object.fromEntries(['s1','s2','s3','s4','s5','prev','target','bar','bar-2','ink','ink-2'].map(k=>[k,Number(contrast(lightTokens[k],panel).toFixed(2))]));
for(const k of ['s1','s2','s3','s4','s5','prev','target','bar','bar-2'])assert.ok(contrast(lightTokens[k],panel)>=3,`${k} ${lightTokens[k]} is ${onPanel[k]}:1 on the chart panel ${panel}`);
for(const k of ['ink','ink-2'])assert.ok(contrast(lightTokens[k],panel)>=4.5,`${k} is ${onPanel[k]}:1`);   // chart labels, ticks, captions and legend text
for(const k of ['s1','s2'])assert.ok(contrast(lightTokens[k],lightTokens['surface-3'])>=3,`${k} on the target band ${lightTokens['surface-3']}`);   // range-chart bars run from zero across the --surface-3 band
assert.match(css,/\.chart \.inseg\{fill:#000;/);assert.match(css,/\.chart \.inseg\.s4\{fill:#fff\}/);   // segment labels: black on s1..s3, white on s4
for(const k of ['s1','s2','s3'])assert.ok(contrast(lightTokens[k],'#000000')>=4.5,`black segment label on ${k}`);assert.ok(contrast(lightTokens.s4,'#ffffff')>=4.5,'white segment label on s4');
const blend=(a,[r,g,b],bg)=>'#'+[r,g,b].map((v,i)=>Math.round(a*v+(1-a)*parseInt(bg.slice(1+2*i,3+2*i),16)).toString(16).padStart(2,'0')).join('');
for(const a of [.96,.965]){const cell=blend(a,[8,127,117],panel);assert.ok(contrast(cell,'#000000')>=4.5&&contrast(cell,'#ffffff')>=4.5,`heatmap inks at alpha ${a} on the chart panel`);}   // the ink flip holds on the panel too
assert.match(css,/\.chart \.tick\{[^}]*fill:var\(--ink-2\)/);assert.match(css,/\.chart \.muted,\.heatmap \.muted\{color:var\(--ink-2\)\}/);
console.log('light-theme contrast on the chart panel (--surface-2):',JSON.stringify(onPanel));
console.log('UI issue-36 checks passed: light by default, pinned theme wins, toggle present, heatmap ink flip.');

// ---- issue #23 / #67 in the shell: every question is answered offline first; "Ask the analyst" (the ask bar's button, or
// the one under an offline answer) opens its own card, which fills from the stream: the planned queries with their
// progress, the paragraphs as they are written, a withdrawn paragraph gone, then the validated result. A refused
// plan keeps the offline evidence on the analyst's card; a mid-stream error says so and fabricates nothing.
const analystChecks=(async()=>{
 await new Promise(r=>setTimeout(r,20));
 const flat=e=>[e.textContent||'',...(e.children||[]).map(flat)].join(' ');
 const find=(e,cls)=>((e.className||'').split(' ').includes(cls)?[e]:[]).concat(...(e.children||[]).map(c=>find(c,cls)));
 const step={ok:true,tool:'get_shift_notes',arguments:{shift:2},result_id:'run9:1',elapsed_ms:1.5,data:{rows:[],shift:2,coverage:'complete',excluded_records:[]}};
 const answer=(extra)=>({session_id:'s1',run_id:'r1',mode:'offline rule-based planner; no language model',status:'complete',production_day:'2026-09-14',selected_shifts:[2],sections:['Shift 2: evidence line.'],trace:[step],tables:[],charts:[],context:{},usage:{tool_calls:1,model_calls:0,cost_usd:0},narrative:[],narrative_status:'not_requested',url:'/corr/1/day/2026-09-14/shift/2?measure=notes',...extra});
 const bodies=[], keys=[], gets=[]; let events=[], gated=false; const releases=[];
 const ev=e=>JSON.stringify(e)+'\n';
 context.TextDecoder=TextDecoder;
 context.fetch=async(path,init)=>{
  if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'t'})};
  if(!init||!init.body){ gets.push({path,headers:init&&init.headers}); return {ok:true,status:200,json:async()=>answer({})}; }   // offline: a GET of the question's address (#20)
  const body=JSON.parse(init.body); bodies.push(body); keys.push(init.headers['X-Anthropic-Key']);
  const chunks=events.map(e=>new TextEncoder().encode(e)), split=[]; for(const c of chunks)for(let i=0;i<c.length;i+=3)split.push([c.slice(i,i+3),i+3>=c.length]);   // three bytes at a time: events split across reads, as on the wire
  let at=0;
  return {ok:true,status:200,body:{getReader:()=>({read:async()=>{ if(at>=split.length)return {done:true}; const [value,last]=split[at++]; if(gated&&last)await new Promise(r=>releases.push(r)); return {done:false,value}; }})}};
 };
 const tick=()=>new Promise(r=>setTimeout(r,0)), release=async n=>{ for(let i=0;i<n;i++){ while(!releases.length)await tick(); releases.shift()(); await tick(); } await tick(); };
 vm.runInContext("config={public:true,live_modes:['anthropic'],live_model_available:true,days:['2026-09-01','2026-09-30'],token:'t',demo_guards:{rate_limit_per_min:30}};reset()",context);
 elements.mode.value='anthropic';   // even a stale live value in the control cannot make a question a model call
 await vm.runInContext("ask('Why was this shift slow?')",context);
 assert.equal(bodies.length,0);assert.match(gets[0].path,/^\/q\?day=.*&q=Why\+was\+this\+shift\+slow%3F/);assert.equal(gets[0].headers['X-Anthropic-Key'],undefined);
 const offlineCard=()=>find(elements.messages,'analyst-ask');
 assert.equal(offlineCard().length,1);assert.equal(offlineCard()[0].textContent,'Ask the analyst');assert.match(flat(elements.messages),/Anthropic picks the queries in one call.*site's key under a spend cap/);
 const offlineQueries=elements.queries.children.length;
 // the analyst under the answer: its card fills from the stream, event by event
 const done=answer({session_id:'s2',url:undefined,mode:'Anthropic (claude-haiku-5-5) analyst: one planning call, calculated evidence, streamed narrative',usage:{tool_calls:1,model_calls:2,cost_usd:0.0004,first_token_ms:1200},narrative_status:'available',narrative:[{kind:'finding',text:'Shift 2 ran at 512.34 ft/min.',citations:['Shift 2, observed_shift_fpm, run9:1, row 0'],charts:[]}]});
 events=[ev({type:'start',mode:'anthropic',session_id:'s2'}),ev({type:'plan',steps:[{tool:'get_shift_notes',arguments:{shift:2}}]}),ev({type:'step',phase:'start',index:0,tool:'get_shift_notes',arguments:{shift:2}}),ev({type:'step',phase:'finish',index:0,tool:'get_shift_notes',arguments:{shift:2},ok:true,rows:4,ms:1.5,result_id:'run9:1'}),
  ev({type:'delta',paragraph:0,kind:'finding',text:'Shift 2 ran at '}),ev({type:'delta',paragraph:0,kind:'finding',text:'512.34 '}),ev({type:'delta',paragraph:1,kind:'hypothesis',text:'It lost '}),ev({type:'retract',paragraph:1,reason:'typed number'}),
  ev({type:'paragraph',paragraph:0,kind:'finding',text:'Shift 2 ran at 512.34 ft/min.',citations:[]}),ev({type:'done',result:done})];
 gated=true; offlineCard()[0].events.click();
 assert.equal(elements.card.className,'card answer skeleton');assert.match(elements['card-meta'].textContent,/^Shift 2 · .* · analyst · asking…$/);   // its own card, in the task of the click
 await tick();assert.equal(elements.card.className,'card answer streaming');assert.match(flat(elements.messages),/Planning the queries…/);   // the stream is open
 await release(2);   // start, plan
 assert.equal(elements.card.className,'card answer streaming');
 assert.match(flat(elements.queries),/Queries the analyst planned.*1 query · running.*get_shift_notes.*· queued/);
 await release(2);   // the step starts and finishes
 assert.match(flat(elements.queries),/· 4 rows · 1\.5 ms/);assert.match(flat(elements.messages),/Writing the interpretation…/);
 await release(3);   // two deltas of paragraph 0, one of paragraph 1
 assert.ok(find(elements.messages,'streaming').some(p=>p.textContent==='Finding: Shift 2 ran at 512.34 '));assert.match(flat(elements.messages),/Hypothesis: It lost/);
 await release(1);   // paragraph 1 withdrawn
 assert.ok(!/It lost/.test(flat(elements.messages)));
 gated=false; await release(0); while(releases.length)releases.shift()(); await new Promise(r=>setTimeout(r,30));
 assert.equal(bodies[0].mode,'anthropic');assert.equal(bodies[0].session_id,null);assert.equal(keys[0],undefined);   // public: never a visitor key
 const text=flat(elements.messages);
 assert.equal(elements.card.className,'card answer');assert.match(elements['card-meta'].textContent,/ · analyst · 2 model calls · (\d+ ms|\d+\.\d s)$/);
 const textOf=e=>typeof e==='string'?e:(e.children&&e.children.length?e.children.map(textOf).join(''):(e.textContent||''));
 const finding=find(elements.messages,'analyst-p').find(e=>e.tag==='li');   // #75: the interpretation is a list, one bullet per paragraph
 assert.ok(finding&&textOf(finding).startsWith('Finding: Shift 2 ran at 512.34 ft/min.'),textOf(finding||{}));
 assert.deepEqual(finding.children.filter(e=>e.className==='figure').map(e=>e.textContent),['512.34 ft/min']);   // its figure bold, never the shift's own number
 assert.match(text,/Evidence: Shift 2, observed_shift_fpm, query 1, row 0/);assert.equal(finding.children[finding.children.length-1].className,'analyst-cites muted');   // the evidence small under it
 assert.ok(!/It lost/.test(text));assert.match(text,/2 model calls/);assert.match(text,/first words after 1\.2 s/);
 assert.equal(vm.runInContext('sessionId',context),'s2');assert.equal(vm.runInContext('latest.session_id',context),'s2');
 assert.equal(offlineCard().length,0);                                 // the analyst's card offers no second round
 elements.earlier.children[0].children[1].events.click();assert.equal(offlineCard().length,0);   // and the offline card has had its one
 // a refused plan: the notes are shown, and the offline evidence it was asked from stays on the analyst's card
 await vm.runInContext("ask('Why was this shift slow?')",context);
 const source=vm.runInContext('latest',context);
 const rejected=answer({session_id:'s3',url:undefined,status:'plan_rejected',trace:[],sections:['Investigation stopped: plan_rejected. Any results below are partial.',"The analyst's plan was rejected (it names \"run_sql\", which is not one of the permitted tools); no query was run for it. The offline answer stands on its own."],usage:{tool_calls:0,model_calls:1,cost_usd:0.0001}});
 events=[ev({type:'start',mode:'anthropic',session_id:'s3'}),ev({type:'done',result:rejected})];
 offlineCard()[0].events.click(); await new Promise(r=>setTimeout(r,30));
 assert.equal(vm.runInContext('latest',context),source);assert.equal(elements.queries.children.length,offlineQueries);
 assert.match(flat(elements.messages),/plan was rejected .*run_sql.*offline answer stands/);assert.ok(!/Investigation stopped/.test(flat(elements.messages)));
 assert.match(flat(elements.messages),/analyst · plan rejected · 1 model call(?!s)/);
 // issue #78: a plan over the step cap: the offline evidence plus one quiet line with the counts, no banner, nothing disabled
 await vm.runInContext("ask('What shift was fastest and why?')",context);
 const overCap=answer({session_id:'s3',url:undefined,status:'plan_rejected',trace:[],plan_rejection:{proposed:12,limit:9},sections:["The analyst's plan was rejected (it proposes more queries than the limit allows); no query was run for it. The offline answer stands on its own."],usage:{tool_calls:0,model_calls:1,cost_usd:0.0008}});
 events=[ev({type:'start',mode:'anthropic',session_id:'s3'}),ev({type:'done',result:overCap})];
 offlineCard()[0].events.click(); await new Promise(r=>setTimeout(r,30));
 assert.equal(elements.queries.children.length,offlineQueries);   // the offline card's evidence stays
 const analystNotes=find(elements.messages,'analyst-p');
 assert.equal(analystNotes.length,1);assert.equal(analystNotes[0].textContent,'The analyst proposed 12 queries; the limit is 9, so none ran.');
 assert.ok(!/warning-note/.test(analystNotes[0].className));assert.ok(!/Investigation stopped/.test(flat(elements.messages)));
 assert.match(flat(elements.messages),/analyst · plan rejected · 1 model call/);
 assert.deepEqual(Object.entries(elements).filter(([id,e])=>e.disabled&&!['mode','day-prev','day-next'].includes(id)).map(([id])=>id),[]);
 // a mid-stream error from the ask bar's analyst: the card fails, says nothing was fabricated, and no control is left disabled
 events=[ev({type:'start',mode:'anthropic',session_id:'s3'}),ev({type:'plan',steps:[{tool:'get_shift_notes',arguments:{shift:2}},{tool:'get_shift_kpis',arguments:{shift:2}}]}),ev({type:'error',error:'Investigation failed; no answer was fabricated'})];
 await assert.rejects(vm.runInContext("ask('Why slow, really?',{mode:'anthropic'})",context),/no answer was fabricated/);
 assert.equal(elements.card.className,'card answer failed');assert.match(flat(elements.messages),/no answer was fabricated.*offline answer stands/);
 assert.deepEqual(Object.entries(elements).filter(([id,e])=>e.disabled&&!['mode','day-prev','day-next'].includes(id)).map(([id])=>id),[]);
 // loopback: the provider beside the key field is the analyst, and the key travels with that one request only
 vm.runInContext("config={days:['2026-09-01','2026-09-30'],token:'test'}",context);
 elements.mode.value='offline';assert.equal(vm.runInContext('analystMode()',context),null);
 elements.mode.value='anthropic';elements['api-key'].value='sk-ant-visitor';events=[ev({type:'start',mode:'anthropic',session_id:'s3'}),ev({type:'done',result:rejected})];
 const sent=bodies.length;await vm.runInContext("ask('Why was this shift slow?')",context);assert.equal(bodies.length,sent);assert.equal(gets[gets.length-1].headers['X-Anthropic-Key'],undefined);assert.equal(elements['api-key'].value,'sk-ant-visitor');
 await vm.runInContext("ask('Why was this shift slow?',{mode:'anthropic'})",context);assert.equal(keys[keys.length-1],'sk-ant-visitor');assert.equal(elements['api-key'].value,'');
 elements.mode.value='offline';vm.runInContext('reset()',context);
 console.log('UI issue-23 checks passed: offline first, the analyst opens its own card, streamed plan/steps/narrative fill it, withdrawn paragraph gone, refused plan keeps the offline evidence, a stream error fabricates nothing.');
})().catch(error=>{console.error(error);process.exit(1);});

// ---- issue #17: post() refreshes /api/config once on a 403 and resends with the new token; a second 403 is returned, not retried forever.
const issue17=(async()=>{
 await analystChecks;
 await new Promise(r=>setTimeout(r,50));   // let init()'s own primeKpis() finish against the original fetch stub before swapping it
 const calls=[];
 const record=(path,init)=>{if(path==='/api/config'||(init&&init.body&&init.body.includes('probe-17')))calls.push([path,init&&init.headers?init.headers['X-Workbench-Token']:undefined]);};
 context.fetch=async(path,init)=>{
  record(path,init);
  if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'fresh',days:['2026-09-01','2026-09-30']})};
  const asks=calls.filter(c=>c[0]==='/api/ask').length;
  return asks===1?{ok:false,status:403,json:async()=>({error:'Missing session token'})}:{ok:true,status:200,json:async()=>({session_id:'s2',session_reset:true})};
 };
 vm.runInContext("config={token:'stale',days:['2026-09-01','2026-09-30']}",context);
 const response=await vm.runInContext("post('/api/ask',{question:'probe-17'})",context);
 assert.equal(response.status,200);
 assert.deepEqual(calls.map(c=>c[0]),['/api/ask','/api/config','/api/ask']);
 assert.deepEqual([calls[0][1],calls[2][1]],['stale','fresh']);
 assert.equal(vm.runInContext('config.token',context),'fresh');
 assert.equal(vm.runInContext('config.days.length',context),2);       // the refreshed config merges, it does not drop fields
 calls.length=0;
 context.fetch=async(path,init)=>{record(path,init);return path==='/api/config'?{ok:true,status:200,json:async()=>({token:'fresh2'})}:{ok:false,status:403,json:async()=>({error:'Origin not allowed'})};};
 const still=await vm.runInContext("post('/api/ask',{question:'probe-17'})",context);
 assert.equal(still.status,403);assert.deepEqual(calls.map(c=>c[0]),['/api/ask','/api/config','/api/ask']);   // one refresh, one resend, then the error stands
 // the resend carries the caller's extra headers (a loopback visitor key) even though ask() clears its own copy right after calling
 const seen=[];
 context.fetch=async(path,init)=>{if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'fresh3'})};seen.push(init.headers['X-OpenAI-Key']);return seen.length===1?{ok:false,status:403,json:async()=>({})}:{ok:true,status:200,json:async()=>({})};};
 await vm.runInContext("(()=>{const h={'X-OpenAI-Key':'sk-visitor'};const p=post('/api/ask',{question:'probe-17'},h);delete h['X-OpenAI-Key'];return p;})()",context);
 assert.deepEqual(seen,['sk-visitor','sk-visitor']);
 console.log('UI issue-17 checks passed: 403 refreshes the token once and resends.');
})();issue17.catch(error=>{console.error(error);process.exit(1);});

// ---- issue #63: the layout shell. A rail (scope, canned questions, rates, agent under a disclosure), an ask bar,
// one open answer card with a title line, earlier answers as one line each. A submit draws the skeleton card
// before the task yields; nothing is disabled while a question is out; the payload to /api/ask is unchanged.
const issue63=issue17.then(async()=>{
 const at=id=>html.indexOf(`id="${id}"`), text=e=>e.textContent;
 const order=['rail','day','shift-seg','period-seg','examples','rates-change','advanced','mode','reset','ask','question','submit','analyst','card','card-title','card-meta','messages','charts','look','queries','kpis','metrics','card-foot','earlier'];
 assert.deepEqual([...order].sort((a,b)=>at(a)-at(b)),order,'rail, then the ask bar, then the card (title line, the answer, charts, where to look, the one-line query box, tiles, footer), then the earlier answers');
 assert.ok(order.every(id=>at(id)>0));
 for(const phrase of ['Looking at','Ask in one click','Every canned question is a fixed query. No model, no wait.','Your rates','$55/MSF','$1,200/hr','not set','Show as'])assert.ok(html.includes(phrase),phrase);
 assert.match(html,/<button id="rates-change"[^>]*>Change rates<\/button>/);assert.doesNotMatch(html,/<button id="rates-change"[^>]*disabled/);          // #31b: the rates panel is live, no longer a placeholder
 assert.ok(html.indexOf('</details>',at('advanced'))>at('reset'),'agent choice and Advanced sit inside the disclosure');
 assert.match(html,/<select id="mode"><option value="offline">/);                                 // offline is the first option, so the default
 assert.ok(!/id="(examples-fold|scope-bar)"|class="grid"/.test(html),'the old form / help / examples block is gone');
 // the stylesheet: charts two-up and tiles seven-up at desktop width; on a phone the rail is a sheet behind the Questions button
 const desktopCss=css.slice(css.indexOf('@media(min-width:1180px)'),css.indexOf('}\n',css.indexOf('@media(min-width:1180px)')+200)+800);
 assert.ok(desktopCss.includes('#charts{grid-template-columns:repeat(2,minmax(0,1fr))}')&&desktopCss.includes('.metrics{grid-template-columns:repeat(7,minmax(0,1fr))}'));
 const phoneCss=css.slice(css.indexOf('@media(max-width:850px)'));
 assert.ok(phoneCss.includes('.rail{display:none}')&&phoneCss.includes('.rail.open{display:flex;position:fixed;inset:0'));
 assert.ok(/\n\.rail-toggle,\.rail-close\{display:none\}/.test(css)&&phoneCss.includes('.rail-toggle,.rail-close{display:inline-flex'));
 elements['rail-toggle'].events.click();assert.equal(elements.rail.className,'rail open');assert.equal(elements['rail-toggle']['aria-expanded'],'true');
 elements['rail-close'].events.click();assert.equal(elements.rail.className,'rail');

 const storeDays=['2026-09-11','2026-09-14','2026-09-15'];
 const answer=n=>({run_id:'run'+n,session_id:'s1',session_reset:false,mode:'offline rule-based planner; no language model',status:'complete',production_day:'2026-09-14',selected_shifts:[2],sections:[`Shift 2 answer ${n}.`],context:{},usage:{tool_calls:2,model_calls:0},report_markdown:'# r',
  trace:[{result_id:'a:1',tool:'get_shift_kpis',arguments:{shift:2},ok:true,elapsed_ms:3,data:{shift:2,coverage:'complete',rows:[row],trace:{sql:'SELECT 1',parameters:[2]}}},{result_id:'a:2',tool:'get_downtime_breakdown',arguments:{shift:2,group_by:'reason'},ok:true,elapsed_ms:2,data:{shift:2,coverage:'complete',rows:[{category:'Order change',down_minutes:6.4}]}}],tables:[],
  charts:[{type:'bar',source_result_id:'a:2',shift:2,coverage:'complete',unit:'minutes',x:'category',y:'down_minutes',rows:[{category:'Order change',down_minutes:6.4}]},{shift:2,coverage:'complete',unit:'ft/min',x:'wet_end_id',y:'actual_fpm',rows:[{wet_end_id:'W2-01',actual_fpm:600,target_fpm:800,speed_to_target_pct:75,grade:'200-C'}]}]});
 const bodies=[], gates=[]; let wall=1000;
 context.performance={now:()=>wall};
 // an offline question is a GET of its /q address (#20); a live one POSTs /api/ask. Each request waits on its gate.
 context.fetch=(path,init)=>new Promise(resolve=>{
  let body;if(init&&init.body)body=JSON.parse(init.body);else{const q=new URLSearchParams(path.split('?')[1]||'');body={get:path,question:q.get('q'),day:q.get('day'),shift:Number(q.get('shift')),corrupt:q.get('corrupt')==='1',after:q.getAll('after'),mode:'offline',scope:q.get('scope'),period:q.get('period')};}
  const n=bodies.push(body), url=body.get?`/corr/1/day/${body.day}/shift/${body.shift}?measure=m${n}`+body.after.map(x=>'&after='+x).join(''):undefined;   // the canonical url carries its priors unencoded, each with its own '?', as the server writes them
  gates.push({ok:()=>resolve(url?{ok:true,status:200,json:async()=>Object.assign(answer(n),{url})}:{ok:true,status:200,text:async()=>JSON.stringify({type:'start'})+'\n'+JSON.stringify({type:'done',result:answer(n)})+'\n'}),   // a live round is a stream (#67); no reader here, so its events arrive together
 fail:message=>resolve({ok:false,status:400,json:async()=>({error:message})})});});
 const tick=()=>new Promise(r=>setTimeout(r,0));
 vm.runInContext(`config={days:${JSON.stringify(storeDays)},first_day:'2026-09-11',token:'t',live_modes:[],demo_guards:{rate_limit_per_min:30}};acceptedDay='2026-09-14'`,context);   // a rate limit: no priming call
 elements.day.value='2026-09-14';elements.period.value='day';elements.scope.value='shift';elements.shift.value='2';elements.mode.value='offline';elements.corrupt.checked=false;
 vm.runInContext('renderQuestionChips();reset()',context);
 const card=elements.card, earlier=elements.earlier, canned=elements.examples.children.filter(b=>b.textContent!=='Where is the money?');   // the thread's own sequence: #31b's money question sits second in the list
 assert.equal(card.className,'card answer idle');assert.equal(elements['card-foot'].hidden,true);assert.equal(earlier.children.length,0);
 {const idle=elements.messages.children.map(c=>c.textContent);   // the landing's first line, then how to ask (owner, issue #162)
  assert.equal(idle[0],'How Corrugator 1 is running this period, what its waste costs and where the money is, from synthetic records you can check.');
  assert.match(idle[1],/^Pick a question on the left/);assert.match(idle[1],/every bold figure links to the query and row behind it/);
  assert.deepEqual(elements.messages.children.map(c=>c.className),['orient','empty']);
  assert.ok(html.includes(`<p class="orient">${idle[0]}</p><p class="empty">${idle[1]}</p>`),'the static page shows the same two lines before the script runs');}
 assert.equal(elements.analyst.hidden,true);                                   // no server key: Ask the analyst is not offered
 const disabled=()=>[...Object.entries(elements).filter(([,e])=>e.disabled).map(([id])=>id),...elements.examples.children.filter(b=>b.disabled).map(text)];

 // 1. A canned question: the skeleton is in the DOM in the same task as the click, before any answer exists.
 canned[0].events.click();
 assert.equal(card.className,'card answer skeleton');assert.equal(card['aria-busy'],'true');
 assert.equal(elements['card-title'].textContent,'Why was this shift slow?');
 assert.equal(elements['card-meta'].textContent,'Shift 2 · Mon 14 Sep 2026 · offline · asking…');
 assert.ok(walk(elements.queries).some(e=>/^skel\b/.test(e.className))&&elements.charts.children.length===2&&elements.charts.children.every(e=>/skel-chart/.test(e.className)));
 assert.deepEqual(disabled(),[]);                                              // nothing is disabled while the question is out
 await tick();
 assert.equal(bodies[0].get,'/q?day=2026-09-14&shift=2&scope=shift&period=day&q=Why+was+this+shift+slow%3F+Chart+downtime+by+reason.');   // an offline question is a GET of its address (#20)
 wall=1093;gates[0].ok();await tick();
 assert.equal(card.className,'card answer');assert.equal(card['aria-busy'],'false');
 assert.equal(elements['card-meta'].textContent,'Shift 2 · Mon 14 Sep 2026 · offline · 2 queries · 93 ms');   // the measured wall time, submit to rendered
 assert.equal(elements['card-meta'].title,'93 ms from submit to the rendered card in this browser; 5 ms of it in the queries on the server. Planner: offline rule-based planner; no language model.');   // the server's own time is on the tooltip
 assert.equal(elements.queries.children.filter(e=>/^query\b/.test(e.className)).length,2);
 assert.ok(walk(elements.messages).some(e=>e.textContent==='Shift 2 answer 1.'));
 assert.equal(elements.charts.children.length,2);assert.equal(elements.metrics.children.length,7);assert.equal(elements['card-foot'].hidden,false);assert.equal(elements.pdf.hidden,false);
 assert.match(walk(elements.charts.children[0]).find(e=>/^bar\b/.test(e.class||'')).class,/minutes/);   // downtime minutes take the second bar colour

 // 2. Two more in a row, the third clicked while the second is still out: three cards, one open, two collapsed.
 canned[1].events.click();
 elements.mode.value='anthropic';canned[2].events.click();elements.mode.value='offline';
 await tick();assert.equal(bodies.length,2);                                   // the third waits for the second: one request at a time, so each carries the session the last one left
 assert.deepEqual(bodies[1].after,['/corr/1/day/2026-09-14/shift/2?measure=m1']);   // the thread continues the conversation: the prior view rides as after=
 assert.equal(card.className,'card answer skeleton');assert.equal(elements['card-title'].textContent,'Dry-end waste');
 assert.deepEqual(earlier.children.map(l=>l.children[0].children.map(text)),[['Speed to target','Shift 2 · Mon 14 Sep 2026 · asking…'],['Why was this shift slow?','Shift 2 · Mon 14 Sep 2026 · 93 ms']]);
 assert.deepEqual(disabled(),[]);
 wall=1200;gates[1].ok();await tick();
 assert.equal(bodies.length,3);assert.deepEqual(bodies[2].after,['/corr/1/day/2026-09-14/shift/2?measure=m1','/corr/1/day/2026-09-14/shift/2?measure=m2']);assert.deepEqual(bodies.map(b=>b.mode),['offline','offline','offline']);   // a canned question never calls a model, whatever the agent select says
 assert.equal(card.className,'card answer skeleton');assert.equal(earlier.children[0].children[0].children[1].textContent,'Shift 2 · Mon 14 Sep 2026 · 107 ms');   // the collapsed line fills in while the open card is still out
 wall=1300;gates[2].ok();await tick();
 assert.equal(elements['card-title'].textContent,'Dry-end waste');assert.equal(card.className,'card answer');
 assert.ok(walk(elements.messages).some(e=>e.textContent==='Shift 2 answer 3.'));   // each card keeps its own answer, whatever order they landed in
 assert.deepEqual(earlier.children.map(l=>l.children[0].children.map(text)),[['Speed to target','Shift 2 · Mon 14 Sep 2026 · 107 ms'],['Why was this shift slow?','Shift 2 · Mon 14 Sep 2026 · 93 ms']]);   // newest on top
 assert.ok(earlier.children.every(l=>l.children[1].tag==='button'&&l.children[1].textContent==='Open'&&/^card earlier/.test(l.className)));
 assert.deepEqual(disabled(),[]);

 // 3. Open an earlier answer: it becomes the open card, the other two are the lines; an addressed answer offers its PDF by address.
 earlier.children[1].children[1].events.click();
 assert.equal(elements['card-title'].textContent,'Why was this shift slow?');assert.ok(walk(elements.messages).some(e=>e.textContent==='Shift 2 answer 1.'));
 assert.equal(elements['card-meta'].textContent,'Shift 2 · Mon 14 Sep 2026 · offline · 2 queries · 93 ms');
 assert.deepEqual(earlier.children.map(l=>l.children[0].children[0].textContent),['Dry-end waste','Speed to target']);
 assert.equal(elements.pdf.hidden,false);
 earlier.children[1].children[1].events.click();assert.equal(elements['card-title'].textContent,'Speed to target');assert.equal(elements.pdf.hidden,false);
 earlier.children[0].children[1].events.click();assert.equal(elements['card-title'].textContent,'Dry-end waste');assert.equal(elements.pdf.hidden,false);

 // 3b. An answer that lands while an earlier card is open leaves that card open.
 canned[3].events.click();earlier.children[0].children[1].events.click();assert.equal(elements['card-title'].textContent,'Dry-end waste');
 await tick();gates[3].ok();await tick();assert.equal(elements['card-title'].textContent,'Dry-end waste');assert.equal(elements.pdf.hidden,false);
 elements.question.value='  ';elements.ask.events.submit({preventDefault(){}});assert.equal(bodies.length,4);assert.equal(elements.status.textContent,'Type a question first');   // an empty Ask says so and sends nothing

 // 4. A scope change keeps the thread and starts a new server conversation; the new card carries its own scope.
 elements['shift-seg'].children.find(b=>b.dataset.value==='1').events.click();
 assert.equal(earlier.children.length,3);assert.equal(elements['card-title'].textContent,'Dry-end waste');
 elements.question.value='How many setups?';elements.ask.events.submit({preventDefault(){}});
 await tick();assert.equal(bodies[4].get,'/q?day=2026-09-14&shift=1&scope=shift&period=day&q=How+many+setups%3F');   // a new scope: a new conversation, no after=
 assert.equal(elements['card-title'].textContent,'How many setups?');assert.equal(elements['card-meta'].textContent,'Shift 1 · Mon 14 Sep 2026 · offline · asking…');
 wall=1350;gates[4].fail('That question is not supported');await tick();
 assert.equal(card.className,'card answer failed');assert.match(elements['card-meta'].textContent,/ · failed · 50 ms$/);assert.equal(elements['card-foot'].hidden,true);
 assert.ok(walk(elements.messages).some(e=>e.textContent==='That question is not supported'));
 assert.equal(earlier.children.length,4);                                      // a failed question is a card too; the others are untouched

 // 5. Ask the analyst is the live mode, offered only when the server has a key for one; Ask stays offline.
 vm.runInContext("config.live_modes=['anthropic'];updateScope()",context);assert.equal(elements.analyst.hidden,false);
 elements.question.value='Why slow?';elements.analyst.events.click();
 assert.match(elements['card-meta'].textContent,/ · analyst · asking…$/);await tick();assert.equal(bodies[5].mode,'anthropic');
 elements.analyst.events.click();await tick();assert.equal(bodies.length,6);   // a double click on the analyst is the card already waiting, not a second paid round
 assert.equal(earlier.children.filter(l=>l.children[0].children[0].textContent==='Why slow?').length,0);
 elements.ask.events.submit({preventDefault(){}});await tick();assert.equal(bodies.length,6);
 gates[5].ok();await tick();assert.equal(bodies[6].mode,'offline');assert.ok(bodies[6].get);
 const analystCard=()=>earlier.children.find(l=>l.children[0].children[0].textContent==='Why slow?');
 analystCard().children[1].events.click();assert.equal(elements.pdf.hidden,false);   // a model's answer is not an address: its PDF is offered while it is the session's latest run
 gates[6].ok();await tick();assert.equal(elements.pdf.hidden,true);                   // the offline answer that landed after it took that place
 // a provider picked under "Agent and advanced" does not turn Ask into a model call; the key stays for the analyst
 elements.mode.value='anthropic';elements['api-key'].value='sk-visitor';elements.question.value='Why slow again?';elements.ask.events.submit({preventDefault(){}});await tick();
 assert.equal(bodies[7].mode,'offline');assert.match(elements['card-meta'].textContent,/ · offline · asking…$/);assert.equal(elements['api-key'].value,'sk-visitor');
 gates[7].ok();await tick();elements.mode.value='offline';elements['api-key'].value='';
 vm.runInContext("config.live_modes=[];updateScope()",context);assert.equal(elements.analyst.hidden,true);elements.mode.value='openai';vm.runInContext('updateScope()',context);assert.equal(elements.analyst.hidden,false);elements.mode.value='offline';vm.runInContext('updateScope()',context);   // locally, a provider chosen with your key is what offers the analyst
 // a question that names its own window: the title line says what the query ran over, in the tool's own words
 const september={period:'month',anchor:'2026-09-01',start:'2026-09-01',end:'2026-09-30',label:'September 2026 (2026-09-01 to 2026-09-30)',coverage:'complete'};
 const windowed=w=>({mode:'offline',trace:[{result_id:'w:1',tool:'get_downtime_pareto',ok:true,elapsed_ms:2,data:{window:w,shift:w===september?null:1,coverage:'complete',rows:[]}}]});
 const s1={day:'2026-09-14',period:'day',shift:1,scope:'shift'};
 assert.equal(vm.runInContext(`entryLabel({scope:${JSON.stringify(s1)},answered:answeredScope(${JSON.stringify(s1)},${JSON.stringify(windowed(september))})})`,context),'All shifts · September 2026 (2026-09-01 to 2026-09-30)');   // the rail says shift 1, 14 Sep; the query ran all shifts over the month
 assert.equal(vm.runInContext(`entryLabel({scope:${JSON.stringify(s1)},answered:answeredScope(${JSON.stringify(s1)},${JSON.stringify(windowed({period:'day',anchor:'2026-09-14',start:'2026-09-14',end:'2026-09-14',label:'2026-09-14 (Mon)'}))})})`,context),'Shift 1 · Mon 14 Sep 2026');   // the rail's own window keeps the rail's wording
 const s2={...s1,shift:2};
 assert.equal(vm.runInContext(`entryLabel({scope:${JSON.stringify(s2)},answered:answeredScope(${JSON.stringify(s2)},${JSON.stringify({trace:[{ok:true,data:{window:september,shift:2,rows:[]}}]})})})`,context),'Shift 2 · September 2026 (2026-09-01 to 2026-09-30)');   // the review's case: the shift kept, only the window is the tool's
 const sm={...s1,period:'month'};
 assert.equal(vm.runInContext(`answeredScope(${JSON.stringify(sm)},${JSON.stringify(windowed(september))}).window`,context),null);   // a month on the rail is the same month the tool ran
 // issue #105: a day answer the question moved says the day and the shift its daily tools read, not the rail's
 const daily=(day,...shifts)=>({mode:'offline',trace:shifts.map((n,i)=>({result_id:`d:${i}`,tool:'get_shift_kpis',ok:true,elapsed_ms:1,data:{production_day:day,shift:n,coverage:'complete',rows:[]}}))});
 const sw={...s1,period:'week'};
 assert.equal(vm.runInContext(`entryLabel({scope:${JSON.stringify(sw)},answered:answeredScope(${JSON.stringify(sw)},${JSON.stringify(daily('2026-09-11',3,3))})})`,context),'Shift 3 · Fri 11 Sep 2026');   // "third shift yesterday" from shift 1, Week, Mon 14 Sep
 assert.equal(vm.runInContext(`entryLabel({scope:${JSON.stringify(s2)},answered:answeredScope(${JSON.stringify(s2)},${JSON.stringify(daily('2026-09-14',1))})})`,context),'Shift 1 · Mon 14 Sep 2026');   // "show shift 1" on shift 2
 assert.deepEqual(JSON.parse(vm.runInContext(`JSON.stringify(answeredScope(${JSON.stringify(s2)},${JSON.stringify(daily('2026-09-14',2))}))`,context)),{who:null,window:null});   // the rail's own day and shift
 const sd={...s1,scope:'day'};
 assert.equal(vm.runInContext(`entryLabel({scope:${JSON.stringify(sd)},answered:answeredScope(${JSON.stringify(sd)},${JSON.stringify(daily('2026-09-14',1,2,3))})})`,context),'All shifts · Mon 14 Sep 2026');   // a comparison of all three keeps the rail

 // 6. "Clear the thread" empties it.
 elements.reset.events.click();assert.equal(earlier.children.length,0);assert.equal(card.className,'card answer idle');assert.equal(elements['card-foot'].hidden,true);
 delete context.performance;
 // The analyst card (.message.analyst) holds several paragraphs; a bare `.analyst{display:inline-flex}` rule (the
 // ask-bar button's) once laid them out side by side, one character per line. The button rule must stay scoped.
 assert.ok(!/(^|[\s}])\.analyst\s*\{[^}]*inline-flex/.test(css), 'the inline-flex rule must be scoped to button.analyst, not .analyst');
 assert.match(css, /button\.analyst\s*\{[^}]*inline-flex/);
 console.log('UI issue-63 checks passed: shell order, skeleton in the same task as the submit, measured ms on the title line, three cards from three questions with nothing disabled, payload unchanged, offline default.');
}).catch(error=>{console.error(error);process.exit(1);});

// ---- issue #20: the address bar is the state. Offline questions are GETs of /q (the server redirects to the canonical
// URL and answers it), the page pushes that URL, back/forward re-render a shown view without a request, a pasted
// address sets the controls and fetches its .json, and the example chips are links to their /q address.
issue63.then(async()=>{   // after #63: both drive the same stub elements
 for(const [id,value] of [['day','2026-09-14'],['period','day'],['shift','2'],['scope','shift'],['mode','offline']])elements[id].value=value;elements.corrupt.checked=false;
 const guard=setTimeout(()=>{console.error('UI issue-20 checks did not finish: a promise never settled');process.exit(1);},8000);
 await new Promise(r=>setTimeout(r,80));
 const history=[], fetched=[];
 const location={pathname:'/',search:''};   // the home address: init() replaces it with the scope's own
 const win={history:{pushState(state,_,url){history.push(['push',url]);const [p,q='']=url.split('?');location.pathname=p;location.search=q?'?'+q:'';},
                      replaceState(state,_,url){history.push(['replace',url]);const [p,q='']=url.split('?');location.pathname=p;location.search=q?'?'+q:'';}},
            location,listeners:{},addEventListener(name,fn){this.listeners[name]=fn;}};
 const answer=(url,extra={})=>({run_id:'r-'+url,production_day:'2026-09-14',selected_shifts:[2],mode:'offline',status:'complete',url,sections:['Shift 2: 600.0 ft/min.'],context:{history:[]},usage:{tool_calls:2,model_calls:0},trace:[],tables:[],charts:[],report_markdown:'# x',...extra});
 const fetch20=async(path,init)=>{fetched.push([path,init&&init.headers&&init.headers.Accept]);   // this page's own stub: the shared context's fetch belongs to the other blocks
  if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'t',machine:'1',days:['2026-09-11','2026-09-14','2026-09-15'],first_day:'2026-08-03',last_day:'2026-09-30',demo_guards:{max_turns:4,rate_limit_per_min:0}})};
  if(path.startsWith('/q?')){const q=new URLSearchParams(path.slice(3));const url=`/corr/1/day/${q.get('day')}/shift/${q.get('shift')}?measure=${q.get('q').includes('slow')?'overview':'fpm'}`+q.getAll('after').map(a=>'&after='+encodeURIComponent(a)).join('');return {ok:true,status:200,url,json:async()=>answer(url)};}
  if(path.startsWith('/corr/')){const page=path.replace('.json','');if(page.includes('measure=kpis'))return {ok:true,status:200,json:async()=>answer(page,{trace:[]})};return {ok:true,status:200,json:async()=>answer(page)};}
  return {ok:false,status:404,json:async()=>({error:'no'})};
 };
 // a fresh page with the window stubs: init() replaces the home address with the bare scope address and primes the tiles
 const ctx2={...context,fetch:fetch20,window:win,document:context.document,location,requestAnimationFrame:undefined};delete ctx2.requestAnimationFrame;
 vm.createContext(ctx2);vm.runInContext(fs.readFileSync('src/investigator/web/trail.js','utf8'),ctx2);vm.runInContext(fs.readFileSync('src/investigator/web/resolved.js','utf8'),ctx2);vm.runInContext(fs.readFileSync('src/investigator/web/app.js','utf8'),ctx2);
 await new Promise(r=>setTimeout(r,80));
 assert.deepEqual(history,[['replace','/corr/1/day/2026-09-14/shift/2']]);
 assert.ok(fetched.some(f=>f[0]==='/corr/1/day/2026-09-14/shift/2.json?measure=kpis'&&f[1]==='application/json'),'the tiles are the kpis measure of the scope address: '+JSON.stringify(fetched));
 // chips are links to their /q address in the current scope, disabled ones say so
 const chip=elements.examples.children[0];
 assert.equal(chip.tag,'a');assert.equal(chip['role'],'button');
 assert.equal(chip.href,'/q?day=2026-09-14&shift=2&scope=shift&period=day&q=Why+was+this+shift+slow%3F+Chart+downtime+by+reason.');
 const compareChip=[...elements.examples.children,...elements['examples-more'].children].find(b=>b.dataset.question==='Compare all shifts');
 assert.equal(compareChip.href,'/q?day=2026-09-14&shift=2&scope=day&period=day&q=Compare+all+shifts');   // its own scope override
 // an offline question is a GET of /q with Accept: application/json; the answer's address is pushed and remembered
 fetched.length=0;history.length=0;
 const first=await vm.runInContext("ask('Why was this shift slow?')",ctx2);
 assert.equal(first.url,'/corr/1/day/2026-09-14/shift/2?measure=overview');
 assert.deepEqual(fetched[0],['/q?day=2026-09-14&shift=2&scope=shift&period=day&q=Why+was+this+shift+slow%3F','application/json']);
 assert.deepEqual(history,[['push','/corr/1/day/2026-09-14/shift/2?measure=overview']]);
 assert.equal(ctx2.location.search,'?measure=overview');
 assert.equal(elements.pdf.hidden,false);
 // the follow-up carries the prior view as after=, and the chips' links do too
 const second=await vm.runInContext("ask('Show speed to target')",ctx2);
 assert.equal(second.url,'/corr/1/day/2026-09-14/shift/2?measure=fpm&after=%2Fcorr%2F1%2Fday%2F2026-09-14%2Fshift%2F2%3Fmeasure%3Doverview');
 assert.ok(fetched.some(f=>f[0].startsWith('/q?')&&f[0].includes('q=Show+speed+to+target')&&f[0].includes('after=%2Fcorr%2F1%2Fday%2F2026-09-14%2Fshift%2F2%3Fmeasure%3Doverview')),JSON.stringify(fetched));
 assert.ok(chip.href.includes('after=%2Fcorr%2F1%2Fday%2F2026-09-14%2Fshift%2F2%3Fmeasure%3Doverview')&&chip.href.includes('after=%2Fcorr%2F1%2Fday%2F2026-09-14%2Fshift%2F2%3Fmeasure%3Dfpm'),chip.href);
 assert.equal(history.length,2);
 // the PDF of an addressed answer is the same address with format=pdf, no POST
 fetched.length=0;
 const links=[];context.document.createElement=tag=>{const e=new Element(tag);if(tag==='a')links.push(e);return e;};
 ctx2.document.createElement=context.document.createElement;
 await vm.runInContext("$('pdf').events.click()",ctx2);
 const pdfLink=links.find(l=>l.download&&l.download.endsWith('.pdf'));
 assert.ok(pdfLink&&pdfLink.href===second.url+'&format=pdf',pdfLink&&pdfLink.href);
 assert.equal(fetched.length,0);
 // Open on an earlier card of this scope puts its address in the bar, and the next question follows it (#63 merge)
 history.length=0;
 elements.earlier.children[0].children[1].events.click();
 assert.equal(elements['card-title'].textContent,'Why was this shift slow?');assert.deepEqual(history,[['push',first.url]]);
 assert.equal(vm.runInContext('JSON.stringify(conversation)',ctx2),JSON.stringify([first.url]));
 elements.earlier.children[0].children[1].events.click();assert.deepEqual(history.slice(-1),[['push',second.url]]);   // and back to the newest
 // back: the earlier view is restored from memory, the controls follow the address, no request is made
 fetched.length=0;
 location.pathname='/corr/1/day/2026-09-14/shift/2';location.search='?measure=overview';
 await win.listeners.popstate();await new Promise(r=>setTimeout(r,20));
 assert.equal(fetched.length,0,'a shown view is re-rendered without a request');
 assert.match(elements.status.textContent,/restored$/);
 assert.equal(elements['card-title'].textContent,'Why was this shift slow?');assert.equal(elements.card.className,'card answer');   // the card it was, opened again
 // forward to an address this page never showed: the controls follow it and its .json is fetched
 location.pathname='/corr/1/day/2026-09-15';location.search='?measure=fpm';
 await win.listeners.popstate();await new Promise(r=>setTimeout(r,20));
 assert.deepEqual(fetched.map(f=>f[0]),['/corr/1/day/2026-09-15?measure=fpm']);
 assert.equal(elements.day.value,'2026-09-15');assert.equal(elements.scope.value,'day');
 assert.equal(elements['card-title'].textContent,'/corr/1/day/2026-09-15?measure=fpm');assert.equal(elements.card.className,'card answer');   // a new card in the thread, through the same render entry
 assert.equal(vm.runInContext('JSON.stringify(conversation)',ctx2),JSON.stringify(['/corr/1/day/2026-09-15?measure=fpm']));   // the conversation is the new address's own, never the previous day's after= chain
 // an address that fails to load still leaves the conversation on its own priors (none here), so the next question is not refused
 const okFetch=ctx2.fetch; ctx2.fetch=async(path,init)=>{fetched.push([path]);if(path.startsWith('/corr/1/day/2026-09-11'))return {ok:false,status:429,json:async()=>({error:'too many questions, slow down'})};return okFetch(path,init);};
 location.pathname='/corr/1/day/2026-09-11';location.search='?measure=waste';
 await win.listeners.popstate();await new Promise(r=>setTimeout(r,20));
 assert.equal(elements.card.className,'card answer failed');assert.equal(vm.runInContext('JSON.stringify(conversation)',ctx2),JSON.stringify([]));
 ctx2.fetch=okFetch;
 // a bare scope address on popstate clears the view and primes; a control change pushes the new scope address
 fetched.length=0;history.length=0;
 location.pathname='/corr/1/week/2026-09-14/shift/1';location.search='';
 await win.listeners.popstate();await new Promise(r=>setTimeout(r,20));
 assert.equal(elements.period.value,'week');assert.equal(elements.shift.value,'1');assert.equal(history.length,0);
 assert.deepEqual(fetched.map(f=>f[0]),['/corr/1/week/2026-09-14/shift/1.json?measure=kpis']);
 vm.runInContext("selectShift('3')",ctx2);
 assert.deepEqual(history,[['push','/corr/1/week/2026-09-14/shift/3']]);
 // the period report is the report measure of the scope address
 fetched.length=0;
 await vm.runInContext("ask('Build week report',{report:true})",ctx2);
 assert.deepEqual(fetched[0],['/corr/1/week/2026-09-14/shift/3?measure=report','application/json']);
 // a fresh page opened on a pasted canonical address: the controls follow it and its .json is fetched on load (acceptance 1)
 fetched.length=0;history.length=0;
 const pasted={pathname:'/corr/1/month/2026-09-15/shift/3',search:'?measure=waste&corrupt=1'};
 const win3={history:win.history,location:pasted,listeners:{},addEventListener(name,fn){this.listeners[name]=fn;}};
 for(const [id,value] of [['day','2026-09-14'],['period','day'],['shift','2'],['scope','shift']])elements[id].value=value;elements.corrupt.checked=false;
 const ctx3={...context,fetch:fetch20,window:win3,location:pasted};delete ctx3.requestAnimationFrame;
 vm.createContext(ctx3);vm.runInContext(fs.readFileSync('src/investigator/web/trail.js','utf8'),ctx3);vm.runInContext(fs.readFileSync('src/investigator/web/resolved.js','utf8'),ctx3);vm.runInContext(fs.readFileSync('src/investigator/web/app.js','utf8'),ctx3);
 await new Promise(r=>setTimeout(r,80));
 assert.deepEqual(fetched.map(f=>f[0]).filter(f=>f!=='/api/config'),['/corr/1/month/2026-09-15/shift/3?measure=waste&corrupt=1']);   // the address itself, as JSON; no priming, no push
 assert.equal(history.length,0);
 assert.deepEqual([elements.day.value,elements.period.value,elements.shift.value,elements.scope.value,elements.corrupt.checked],['2026-09-15','month','3','shift',true]);
 assert.equal(elements['card-title'].textContent,'/corr/1/month/2026-09-15/shift/3?measure=waste&corrupt=1');assert.equal(elements.card.className,'card answer');
 assert.equal(elements.pdf.hidden,false);
 // Codex review on #62: a modifier click on a chip is left to the browser (it opens the link); a plain click asks here
 fetched.length=0;
 const anyChip=elements.examples.children[1]; let prevented=false;
 anyChip.events.click({ctrlKey:true,preventDefault(){prevented=true;}});await new Promise(r=>setTimeout(r,20));
 assert.equal(prevented,false);assert.equal(fetched.length,0);
 anyChip.events.click({preventDefault(){prevented=true;}});await new Promise(r=>setTimeout(r,40));
 assert.equal(prevented,true);assert.ok(fetched.some(f=>f[0].startsWith('/q?')));
 // the retained priors never exceed the grammar's eight, whatever DEMO_MAX_TURNS says
 vm.runInContext("config.demo_guards.max_turns=50",ctx3);assert.equal(vm.runInContext('maxPriors()',ctx3),8);
 vm.runInContext("config.demo_guards.max_turns=4",ctx3);assert.equal(vm.runInContext('maxPriors()',ctx3),3);
 // issue #105: an answer the question moved to another day ("last week") goes in the address bar, but it is no follow-up of
 // this conversation, whose views share one day: the next question still carries the conversation's own priors
 const before=vm.runInContext('JSON.stringify(conversation)',ctx3), viaFetch=ctx3.fetch; history.length=0;
 assert.notEqual(before,'[]');
 ctx3.fetch=async(path,init)=>{fetched.push([path]);if(path.startsWith('/q?'))return {ok:true,status:200,json:async()=>answer('/corr/1/week/2026-09-07/shift/1?measure=pareto')};return viaFetch(path,init);};
 const moved=await vm.runInContext("ask('How much downtime on first shift last week?')",ctx3);
 assert.equal(moved.url,'/corr/1/week/2026-09-07/shift/1?measure=pareto');assert.deepEqual(history.slice(-1),[['push',moved.url]]);
 assert.equal(vm.runInContext('JSON.stringify(conversation)',ctx3),before);
 assert.equal(vm.runInContext("sameDay('/corr/1/day/2026-09-15/shift/1?measure=overview',{day:'2026-09-15'})",ctx3),true);   // a shift move keeps the day: it follows
 ctx3.fetch=viaFetch;
 // a pasted alias is replaced in the address bar by the canonical url the server returns
 fetched.length=0;history.length=0;
 const alias={pathname:'/corr/1/week/2026-09-14',search:'?measure=downtime'};
 const win4={history:{pushState(state,_,url){history.push(['push',url]);},replaceState(state,_,url){history.push(['replace',url]);}},location:alias,listeners:{},addEventListener(name,fn){this.listeners[name]=fn;}};
 const ctx4={...context,window:win4,location:alias};delete ctx4.requestAnimationFrame;
 context.fetch=async(path,init)=>{fetched.push([path]);
  if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'t',machine:'1',days:['2026-09-14'],demo_guards:{max_turns:4,rate_limit_per_min:0}})};
  return {ok:true,status:200,json:async()=>answer('/corr/1/week/2026-09-14?measure=pareto')};};
 ctx4.fetch=context.fetch;
 vm.createContext(ctx4);vm.runInContext(fs.readFileSync('src/investigator/web/trail.js','utf8'),ctx4);vm.runInContext(fs.readFileSync('src/investigator/web/resolved.js','utf8'),ctx4);vm.runInContext(fs.readFileSync('src/investigator/web/app.js','utf8'),ctx4);
 await new Promise(r=>setTimeout(r,80));
 assert.deepEqual(history,[['replace','/corr/1/week/2026-09-14?measure=pareto']]);
 assert.equal(elements['card-title'].textContent,'/corr/1/week/2026-09-14?measure=pareto');
 clearTimeout(guard);
 console.log('UI issue-20 checks passed: /q GET, pushState, back/forward from memory, pasted address, chips as links, PDF by address.');
}).catch(error=>{console.error(error);process.exit(1);});

// ---- issue #26: the /evals page. Every case is listed once, the score and trend come from the board, opening a case
// runs it through POST /api/evals/run and draws the trail with the main page's traceRow, and the page fetches nothing else.
(async()=>{
 const page=fs.readFileSync('src/investigator/web/evals.html','utf8'), src=fs.readFileSync('src/investigator/web/evals.js','utf8');
 const els=Object.fromEntries([...page.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element(m[1])]));
 const run=(id,mode,provider,last,recording)=>({id,mode,provider,last,...(provider?{recording}:{})});
 const kase=(id,type,runs,extra={})=>({id,type,mode:runs[0].mode,also_live:runs.length>1,question:'Why was this shift slow?',turns:['Why was this shift slow?'],call:null,day:'2026-09-14',scope:'shift',shift:2,period:'day',corrupt:false,note:null,known_defect:null,expected:['Ends with status "complete"','Calls get_downtime_breakdown for shift 2 by reason'],runs,...extra});
 const rec={provider:'anthropic',models:['claude-haiku-5-5'],recorded_status:'complete',recorded_cost_usd:0.0047,model_responses:2,stale:false};
 const hist=(ran_at,p50)=>({ran_at,commit:'abc1234',dataset:'d9143ff1d150',passed:4,failed:0,skipped:0,total:4,pass_rate_pct:100,p50_ms:p50,p95_ms:p50===null?null:50,recorded_cost_usd:0.04,models:['claude-haiku-5-5'],exit:0});
 const board={badge:'4/4 golden · 12 ms p50',dataset_hash:'d9143ff1d15029b5',counts:{cases:3,runs:4,by_type:{routing:2,value:1},recordings:2},thresholds:{offline_latency_ms:{p50:100,p95:250}},types:['routing','faithfulness','value'],
  history:[hist('2026-10-29T15:02Z',null),hist('2026-11-09T18:02Z',12.6),hist('2026-11-09T19:21Z',11.5)],last_run:hist('2026-11-09T19:21Z',11.5),
  cases:[kase('why-slow','routing',[run('why-slow','offline',null,{outcome:'pass',ms:11,note:''}),run('why-slow@anthropic','live','anthropic',{outcome:'pass',ms:40,note:''},rec)]),
   kase('live-why-slow','routing',[run('live-why-slow@anthropic','live','anthropic',null,rec)]),
   kase('value-kpis','value',[run('value-kpis','offline',null,{outcome:'fail',ms:300,note:''})],{question:null,turns:[],call:'get_period_kpis for all shifts over the month containing 2026-09-14'})]};
 const result=id=>({id,case:id.split('@')[0],type:'routing',mode:id.includes('@')?'live':'offline',provider:id.includes('@')?'anthropic':null,outcome:'pass',failures:[],note:'complete, 2 tool calls',ms:9.4,ran_at:'2026-11-09T20:00:00Z',model_called:false,
  turns:[{question:'Why was this shift slow?',status:'complete',mode:'offline',sections:['Shift 2: 600 ft/min.'],narrative:[],usage:{tool_calls:2,model_calls:0},trace:[{tool:'get_shift_kpis',ok:true,elapsed_ms:1,arguments:{shift:2},data:{shift:2,coverage:'complete',rows:[{}]}},{tool:'get_downtime_breakdown',ok:true,elapsed_ms:1,arguments:{shift:2,group_by:'reason'},data:{shift:2,coverage:'complete',rows:[]}}]}],
  ...(id.includes('@')?{recording:{...rec,exchanges:[{model:'claude-haiku-5-5',http_status:200,calls:[{tool:'get_shift_overview',arguments:{shift:2}}],text:''},{model:'claude-haiku-5-5',http_status:200,calls:[],text:'done'}]}}:{})});
 const calls=[], urls=[];
 let allOutcomes=null;   // run id -> outcome for the next Run all; null: value-kpis fails, the rest pass
 const fetchStub=async(path,init)=>{
  calls.push([init&&init.method||'GET',path,init&&init.body?JSON.parse(init.body):null,init&&init.headers?init.headers['X-Workbench-Token']:undefined]);
  if(path==='/evals.json')return {ok:true,status:200,json:async()=>board};
  if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'tok'})};
  const body=JSON.parse(init.body);
  if(body.all){
   const rows=board.cases.flatMap(c=>c.runs).map(r=>({id:r.id,case:r.id.split('@')[0],type:'routing',provider:r.provider,outcome:allOutcomes?allOutcomes[r.id]:r.id==='value-kpis'?'fail':'pass',failures:[],note:'',ms:10}));
   const count=o=>rows.filter(r=>r.outcome===o).length;
   return {ok:true,status:200,json:async()=>({ran_at:'2026-11-09T20:01:00Z',total:4,passed:count('pass'),failed:count('fail'),skipped:count('skip'),known_defects:count('xfail'),latency_ms:{p50:10,p95:40},model_called:false,cached:false,rows})};
  }
  return {ok:true,status:200,json:async()=>result(body.id)};
 };
 const doc={getElementById:id=>{assert.ok(els[id],`Unknown evals control ${id}`);return els[id];},createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag)};
 const ctx={document:doc,fetch:fetchStub,window:{innerWidth:390,location:{search:'?case=why-slow%40anthropic'},history:{replaceState:(a,b,url)=>urls.push(url)}},console,URLSearchParams};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync('src/investigator/web/trail.js','utf8'),ctx);vm.runInContext(src,ctx);
 await vm.runInContext('ready',ctx);
 const all=(el,out=[])=>{for(const c of el.children||[]){out.push(c);all(c,out);}return out;};
 // every case once, with the last tracked result on its chip
 assert.deepEqual(els.cases.children.map(d=>d.id),['case-why-slow','case-live-why-slow','case-value-kpis']);
 assert.match(els.summary.textContent,/^4\/4 golden · 12 ms p50 · 3 cases, 4 runs \(1 cases run both offline and against a recording\) · last tracked run 2026-11-09 19:21 UTC at commit abc1234 · dataset d9143ff1d150$/);
 assert.equal(els['case-count'].textContent,'3 of 3 cases');
 const chipTexts=d=>all(d.children[0]).filter(e=>/^outcome\b/.test(e.className)).map(e=>e.textContent);
 assert.deepEqual(chipTexts(els.cases.children[2]),['offline · fail · 300 ms']);
 assert.deepEqual(chipTexts(els.cases.children[1]),['anthropic replay · not in the last tracked run']);
 // the score table: a row per type that has cases, then the total over runs
 const scoreRows=els['score-table'].children[1].children.map(tr=>tr.children.map(td=>td.textContent));
 assert.deepEqual(scoreRows.map(r=>[r[0],r[2],r[3],r[4]]),[['routing','2','2/2','—'],['value','1','0/1','—'],['all','3','2/3','—']]);
 // the trend: one chart per measure; the run without a recorded p50 is left out of the latency line and said so
 const [rate,latency]=els['trend-charts'].children;
 assert.equal(all(rate).filter(e=>e.class==='dot').length,3);assert.equal(all(latency).filter(e=>e.class==='dot').length,2);
 assert.equal(all(rate).filter(e=>e.class==='line').length,1);assert.ok(all(latency).some(e=>e.tag==='text'&&e.textContent==='11.5 ms'));
 assert.ok(all(latency).some(e=>/1 earlier run did not record it/.test(e.textContent)));assert.equal(els['trend-note'].textContent,'3 tracked runs');
 // ?case=why-slow@anthropic opened that case on load and ran both of its rows here, with the token
 const first=els.cases.children[0];
 assert.equal(first.open,true);
 assert.deepEqual(calls.filter(c=>c[0]==='POST').map(c=>[c[1],c[2].id,c[3]]),[['/api/evals/run','why-slow','tok'],['/api/evals/run','why-slow@anthropic','tok']]);
 assert.equal(all(first).filter(e=>/^trace-step ok$/.test(e.className)).length,4);          // two trail rows per run, drawn by the main page's traceRow
 assert.ok(all(first).some(e=>e.className==='tool'&&e.textContent==='get_downtime_breakdown'));
 assert.ok(all(first).some(e=>/Calls get_downtime_breakdown for shift 2 by reason/.test(e.textContent)));   // expected, in plain words, beside it
 assert.ok(all(first).some(e=>/recorded cost \$0\.0047\. No model was called now/.test(e.textContent)));    // the recording and its cost
 assert.deepEqual(chipTexts(first),['offline · pass · 9 ms','anthropic replay · pass · 9 ms']);
 // opening a second case runs it once; reopening does not run it again; "Run again" does
 const second=els.cases.children[1];second.open=true;await second.events.toggle();await second.events.toggle();
 assert.equal(calls.filter(c=>c[2]&&c[2].id==='live-why-slow@anthropic').length,1);assert.equal(urls[urls.length-1],'/evals?case=live-why-slow');
 await all(second).find(e=>e.tag==='button'&&e.textContent==='Run again').events.click();
 assert.equal(calls.filter(c=>c[2]&&c[2].id==='live-why-slow@anthropic').length,2);
 // the type filter hides the other cases and is carried in the URL
 els['type-filter'].children.find(b=>b.dataset.value==='value').events.click();
 assert.deepEqual(els.cases.children.map(d=>d.hidden),[true,true,false]);assert.equal(els['case-count'].textContent,'1 of 3 cases');assert.equal(urls[urls.length-1],'/evals?type=value');
 els.search.value='nothing-matches';els.search.events.input();assert.equal(els['case-count'].textContent,'0 of 3 cases');
 els.search.value='';els['type-filter'].children[0].events.click();assert.equal(els['case-count'].textContent,'3 of 3 cases');
 // Run all: one POST, the chips and the "this server, now" column follow it
 await els['run-all'].events.click();
 assert.deepEqual(calls[calls.length-1].slice(0,3),['POST','/api/evals/run',{all:true}]);
 assert.match(els['run-status'].textContent,/3\/4 passed, 1 failed \(value-kpis\) · offline p50 10 ms, p95 40 ms · no model called$/);
 assert.deepEqual(els['score-table'].children[1].children.map(tr=>tr.children[4].textContent),['3/3','0/1','3/4']);
 assert.equal(els['run-all'].disabled,false);
 // the coordinator's review of e545dfb, item 3: a known defect (xfail) is shown as a known defect, never counted as a skip
 allOutcomes={'why-slow':'pass','why-slow@anthropic':'skip','live-why-slow@anthropic':'xfail','value-kpis':'xfail'};
 await els['run-all'].events.click();
 assert.match(els['run-status'].textContent,/: 1\/4 passed, 1 skipped, 2 known defects · offline p50 10 ms, p95 40 ms · no model called$/);
 allOutcomes={'why-slow':'pass','why-slow@anthropic':'pass','live-why-slow@anthropic':'pass','value-kpis':'xfail'};
 await els['run-all'].events.click();
 assert.match(els['run-status'].textContent,/: 3\/4 passed, 1 known defect · offline p50/);
 assert.ok(!/skipped/.test(els['run-status'].textContent));
 allOutcomes=null;
 // no model calls from the page: it talks to these three paths on its own origin and nothing else
 assert.deepEqual([...new Set(calls.map(c=>c[0]+' '+c[1]))].sort(),['GET /api/config','GET /evals.json','POST /api/evals/run']);
 assert.deepEqual([...new Set([...src.matchAll(/fetch\(([^,)]+)/g)].map(m=>m[1]))].sort(),["'/api/config'","'/api/evals/run'","'/evals.json'"]);
 assert.ok(!/https?:\/\//.test(src)||!/anthropic\.com|openai\.com/.test(src));assert.ok(!/X-(OpenAI|Anthropic)-Key/.test(src));
 // the page is built for a phone: a viewport meta, a 420-wide chart box under 850 px, single-column grids in the stylesheet
 assert.ok(page.includes('name="viewport" content="width=device-width, initial-scale=1"'));
 assert.ok(all(rate).some(e=>e.tag==='svg'&&e.viewBox==='0 0 420 200'));
 assert.match(css,/@media\(max-width:850px\)\{\s*#trend-charts,\.case-grid\{grid-template-columns:1fr\}/);
 // and the main page carries the badge
 assert.match(html,/<a id="evals-badge" class="evals-badge" href="\/evals" hidden><\/a>/);
 assert.equal(elements['evals-badge'].textContent,'160/160 golden · 12 ms p50 →');assert.equal(elements['evals-badge'].hidden,false);assert.equal(elements['evals-foot'].hidden,false);   // set by init() from /api/config
 assert.match(elements['evals-badge'].title,/last tracked run 2026-11-09T19:21Z at commit abc1234/);
 console.log('UI issue-26 checks passed: every case once, score table, trend, case run with the shared trail row, filter, Run all, no fetch beyond the three paths.');
})().catch(error=>{console.error(error);process.exit(1);});

// ---- issue #65: the reveal. The finished why-slow answer (tests/ui_fixtures/why_slow.json, the offline result of
// its golden URL; tests/test_ui_fixtures.py keeps it in step) lands, and the card reveals it in the order of the
// reasoning with a stubbed clock and frame scheduler: query lines tick in, the summary types word by word with its
// first figure at once, the charts bloom after the first sentence, a key ends it. The text it shows is the result's.
(async()=>{
 const whySlow=JSON.parse(fs.readFileSync('tests/ui_fixtures/why_slow.json','utf8'));
 // #75: the sections are the answer shape; what a reader sees is each section without its two markers (`**figure**`,
 // a leading `- `). The headline and the finding bullets type; the notes fold; where to look sits under the charts.
 const NOTE=/ - reported note \(synthetic, unverified\): /, LOOK='Where to look', strip=s=>(s.startsWith('- ')?s.slice(2):s).replace(/\*\*([^*]+)\*\*/g,'$1');
 const lookAt=whySlow.sections.indexOf(LOOK), body=whySlow.sections.slice(0,lookAt), looks=whySlow.sections.slice(lookAt+1).map(strip);
 // a plain line after the findings (the money's pricing, the rates) reads under the charts, in #look before where to look
 const firstBullet=body.findIndex(s=>s.startsWith('- ')), context=body.filter((s,i)=>i>firstBullet&&!s.startsWith('- ')&&!NOTE.test(s)&&!/data incomplete|withheld|unavailable/i.test(s));
 const visible=body.filter(s=>!NOTE.test(s)&&!context.includes(s)).map(strip), notes=body.filter(s=>NOTE.test(s));
 assert.ok(lookAt>0&&looks.length>=2&&whySlow.sections[0].startsWith('**')&&visible.length>=4,'the fixture is the why-slow shape: a headline, findings, notes, where to look');
 const textOf=e=>typeof e==='string'?e:(e.children&&e.children.length?e.children.map(textOf).join(''):(e.textContent||''));
 const setup=({reduced=false}={})=>{
  const els=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element(m[1])]));
  Object.assign(els.day,{value:'2026-09-14'});els.period.value='day';els.shift.value='2';els.scope.value='shift';els.mode.value='offline';
  const frames=[], listeners={}; let wall=0;
  const doc={getElementById:id=>{assert.ok(els[id],`Unknown control ${id}`);return els[id];},createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),querySelectorAll:()=>[],addEventListener:(name,fn)=>{listeners[name]=fn;}};
  let gate; const ctx={document:doc,fetch:()=>new Promise(resolve=>{gate=()=>resolve({ok:true,status:200,json:async()=>JSON.parse(JSON.stringify(whySlow))});}),window:{addEventListener(){}},console,setTimeout,URL,URLSearchParams,Blob,AbortController,
   performance:{now:()=>wall},requestAnimationFrame:f=>frames.push(f),matchMedia:q=>({matches:reduced&&q==='(prefers-reduced-motion: reduce)'})};
  vm.createContext(ctx);vm.runInContext(fs.readFileSync('src/investigator/web/trail.js','utf8'),ctx);vm.runInContext(fs.readFileSync('src/investigator/web/resolved.js','utf8'),ctx);vm.runInContext(fs.readFileSync('src/investigator/web/app.js','utf8'),ctx);
  vm.runInContext(`config={days:['2026-09-11','2026-09-14'],first_day:'2026-09-11',token:'t',live_modes:[],demo_guards:{rate_limit_per_min:30}};acceptedDay='2026-09-14'`,ctx);
  const at=async ms=>{ wall=ms; const due=frames.splice(0); for(const f of due)f(); await new Promise(r=>setTimeout(r,0)); };   // advance the clock and run one frame
  return {els,ctx,listeners,at,setWall:ms=>{wall=ms;},open:()=>gate()};
 };
 const tick=()=>new Promise(r=>setTimeout(r,0));
 const summaryOf=els=>els.messages.children.find(e=>/^message\b/.test(e.className));
 const typedText=els=>{ const out=[]; for(const e of summaryOf(els).children){ if(e.tag==='p')out.push(textOf(e)); else if(e.tag==='ul')for(const li of e.children)if(!li.hidden)out.push(textOf(li)); } return out; };
 const lookText=els=>els.look.children.flatMap(e=>e.tag==='ul'?e.children.map(textOf):[textOf(e)]);
 const queryLines=els=>els.queries.children.filter(e=>/^query\b/.test(e.className));
 const waiting=e=>/\bpace-wait\b/.test(e.className);
 const ask=async (t,land=40)=>{ t.setWall(0); const done=vm.runInContext(`ask('Why was this shift slow? Chart downtime by reason.')`,t.ctx);
  assert.equal(t.els.card.className,'card answer skeleton');   // 1. the skeleton is in the DOM in the task of the submit: within the first frame
  assert.ok(walk(t.els.messages).some(e=>/^skel\b/.test(e.className)),'a pulsing line where the first sentence goes');
  await tick(); t.setWall(land); t.open(); await done; };   // the offline answer is complete `land` ms after the submit (40 by default)

 // Paced: at 40 ms the answer is in the DOM, the title line carries the real 40 ms, and the reveal starts.
 let t=setup(); await ask(t);
 assert.equal(t.els['card-meta'].textContent,'Shift 2 · Mon 14 Sep 2026 · offline · 6 queries · 40 ms');   // the time to the complete result, not to the end of the animation
 assert.equal(t.els.card['data-reveal'],'running');
 assert.deepEqual(queryLines(t.els).map(waiting),[false,true,true,true,true,true]);   // 2. query lines tick in one at a time
 assert.ok(t.els.metrics.children.length===7&&!t.els.metrics.children.some(waiting));   // the tiles land at once, like a gauge
 assert.equal(t.els.tables.children.length,1);assert.ok(!waiting(t.els.tables.children[0]));   // tables appear at once
 assert.ok(t.els.charts.children.length===2&&t.els.charts.children.every(waiting));   // 4. the charts wait for the first sentence
 assert.deepEqual(typedText(t.els),visible.map(()=>''));   // one empty line per visible section, nothing typed yet
 assert.ok(t.els.look.children.length===context.length+2&&t.els.look.children.every(waiting),'the lines under the charts and where to look arrive with the last word');
 await t.at(40+120);assert.deepEqual(queryLines(t.els).map(waiting),[false,false,true,true,true,true]);   // 80 ms apart
 // 3. the first figure of the first sentence is on screen within 400 ms of the submit (the bar is the 400 ms of the issue)
 await t.at(40+170);
 const firstFigure=/\d[\d,.]*/.exec(visible[0])[0];
 assert.ok(t.els.messages&&typedText(t.els)[0].includes(firstFigure)&&visible[0].startsWith(typedText(t.els)[0]),`the first figure "${firstFigure}" by 400 ms: "${typedText(t.els)[0]}"`);
 const measured=/\d[\d,]*\.\d+/.exec(visible[0])[0];assert.ok(typedText(t.els)[0].includes(measured),`the first measured figure "${measured}" too, not only the shift number`);
 assert.ok(typedText(t.els)[0].length<visible[0].length,'and the rest is still typing');
 // word-chunked: what is on screen always ends at a word boundary of the paragraph, never mid-word
 for(const ms of [300,450,600,800]){ await t.at(ms); typedText(t.els).forEach((s,i)=>{ assert.ok(visible[i].startsWith(s)); if(s&&s.length<visible[i].length)assert.match(visible[i][s.length],/\s/); }); }
 assert.ok(!t.els.charts.children.some(waiting)&&t.els.charts.children.every(e=>/\bbloom\b/.test(e.className)),'the charts bloomed once the first sentence was down');
 assert.equal(summaryOf(t.els).children.find(e=>e.tag==='details').className,'note-group pace-wait');   // the folded notes arrive with the last word
 // 5. the full summary is there by 1.5 s; the typed text equals the result's sections verbatim
 await t.at(1500);
 assert.equal(t.els.card['data-reveal'],'done');
 assert.deepEqual(typedText(t.els),visible);
 assert.deepEqual(summaryOf(t.els).children.find(e=>e.tag==='details').children.slice(1).map(e=>e.textContent),notes);
 const details=summaryOf(t.els).children.find(e=>e.tag==='details');
 assert.deepEqual([...typedText(t.els),...details.children.slice(1).map(textOf),...lookText(t.els)],whySlow.sections.map(strip));   // every section, in order, nothing added or paraphrased: only the two markers are gone
 assert.deepEqual(lookText(t.els),[...context.map(strip),LOOK,...looks]);
 const head=summaryOf(t.els).children[0];assert.equal(head.className,'headline');assert.equal(head.children.filter(e=>e.className==='figure').length,1);   // one headline, its figure in display size (#75)
 const items=summaryOf(t.els).children.find(e=>e.tag==='ul').children;assert.ok(items.length>=3&&items.length<=5&&items.every(li=>li.children.filter(e=>e.className==='figure').length===1&&li.children.some(e=>e.className==='ref')),'three to five findings, each with exactly one bold figure and its evidence link');
 assert.ok(!t.els.look.children.some(waiting));
 assert.ok(![...queryLines(t.els),...t.els.charts.children,...walk(t.els.messages)].some(waiting));
 assert.ok(!walk(t.els.messages).some(e=>/\btyping\b/.test(e.className)));
 assert.equal(t.els['card-meta'].textContent,'Shift 2 · Mon 14 Sep 2026 · offline · 6 queries · 40 ms');   // the animation never moved the measured time

 // The 400 ms bar is from the submit, not the land: an answer that lands at 300 ms still has its first figure on
 // screen by 400 ms (frames every 16 ms from the land), and one that lands after the bar shows it on its first frame.
 const leadIn=els=>{ const s=typedText(els)[0]; return s.includes(firstFigure)&&s.includes(measured)&&visible[0].startsWith(s); };
 t=setup(); await ask(t,300);
 assert.equal(t.els['card-meta'].textContent,'Shift 2 · Mon 14 Sep 2026 · offline · 6 queries · 300 ms');
 assert.equal(typedText(t.els)[0],'','nothing typed on the land frame: 100 ms of the bar remain');
 let landedAt=null; for(let ms=316;ms<=400&&landedAt===null;ms+=16){ await t.at(ms); if(leadIn(t.els))landedAt=ms; }
 assert.ok(landedAt!==null&&landedAt<=400,`landed at 300 ms: the first figure by 400 ms from the submit (at ${landedAt} ms): "${typedText(t.els)[0]}"`);
 assert.ok(typedText(t.els)[0].length<visible[0].length,'and the rest still types');
 await t.at(1800); assert.equal(t.els.card['data-reveal'],'done'); assert.deepEqual(typedText(t.els),visible);
 t=setup(); await ask(t,500);
 assert.ok(leadIn(t.els),`landed at 500 ms: the first figure is there on the land frame: "${typedText(t.els)[0]}"`);
 assert.equal(t.els.card['data-reveal'],'running');

 // A keypress completes it immediately (and a click: the same handler on pointerdown).
 t=setup(); await ask(t); await t.at(40+100);
 assert.ok(typedText(t.els).join('').length<visible.join('').length);
 t.listeners.keydown({key:'x'});
 assert.deepEqual(typedText(t.els),visible);assert.equal(t.els.card['data-reveal'],'done');
 assert.ok(![...queryLines(t.els),...t.els.charts.children].some(waiting));
 assert.ok(!t.els.charts.children.some(e=>/\bbloom\b/.test(e.className)),'a skip shows the charts drawn: no bloom left to run');
 assert.equal(typeof t.listeners.pointerdown,'function');
 // Reopening a card shows it settled; it is revealed once.
 vm.runInContext('renderCard()',t.ctx);assert.deepEqual(typedText(t.els),visible);assert.notEqual(t.els.card['data-reveal'],'running');

 // Races: a pointerdown skips; a new question during a reveal settles the first card; it reopens settled, verbatim.
 t=setup(); await ask(t); await t.at(40+100);
 t.listeners.pointerdown({});assert.deepEqual(typedText(t.els),visible);assert.equal(t.els.card['data-reveal'],'done');
 t=setup(); await ask(t); await t.at(40+100);
 const firstCard=vm.runInContext('openId',t.ctx);
 t.setWall(200); const second=vm.runInContext("ask('Why was this shift slow?')",t.ctx); await tick();   // a second question while the first is still typing
 t.open(); await second;
 vm.runInContext(`openCard(thread.find(r=>r.id===${firstCard}))`,t.ctx);
 assert.deepEqual(typedText(t.els),visible);assert.notEqual(t.els.card['data-reveal'],'running');
 assert.ok(![...queryLines(t.els),...t.els.charts.children,...walk(t.els.messages)].some(waiting));
 // a card that landed while another was open opens settled too
 t=setup(); vm.runInContext("ask('Why was this shift slow? Chart downtime by reason.')",t.ctx); await tick();
 const background=vm.runInContext('openId',t.ctx); vm.runInContext("openId=null;renderCard()",t.ctx);
 t.setWall(40); t.open(); await vm.runInContext(`thread.find(r=>r.id===${background}).done`,t.ctx);
 vm.runInContext(`openCard(thread.find(r=>r.id===${background}))`,t.ctx);
 assert.deepEqual(typedText(t.els),visible);assert.notEqual(t.els.card['data-reveal'],'running');

 // prefers-reduced-motion: everything is present at the first frame.
 t=setup({reduced:true}); await ask(t);
 assert.deepEqual(typedText(t.els),visible);assert.equal(t.els.card['data-reveal'],undefined);
 assert.ok(![...queryLines(t.els),...t.els.charts.children,...walk(t.els.messages)].some(waiting));
 assert.equal(t.els.charts.children.length,2);
 console.log('UI issue-65 checks passed: skeleton in the submit task, query lines tick in, first figure by 400 ms from the submit (lands at 40, 300 and 500 ms), word-chunked typing, charts bloom after the first sentence, full summary by 1.5 s and verbatim, a key skips, reduced motion shows all at once, measured ms unchanged.');
})().catch(error=>{console.error(error);process.exit(1);});

// ---- issue #86: the chat flow. The page does not scroll; the transcript pane does, with the open (newest) card at its
// bottom and the ask bar pinned under it. While the open card fills, the pane follows it (its bottom at the pane's
// bottom while it fits, its title line at the top once it is taller); a reader who scrolls up more than 80 px stops
// that, a "↓ new" pill appears when more arrives, and clicking it or scrolling back down resumes. Earlier cards keep
// their whole card. Enter sends, Shift+Enter does not, "/" focuses the ask bar. The thread survives a reload as
// offline GETs of its cards' addresses, never /api/ask. The DOM stub has no layout, so the pane and the open card
// are given scroll and offset numbers by hand: layout(cardTop, cardHeight) with a 500-px-tall pane.
(async()=>{
 const tick=()=>new Promise(r=>setTimeout(r,0));
 const answer=(n,url)=>({run_id:'r'+n,session_id:'s',mode:'offline rule-based planner; no language model',status:'complete',production_day:'2026-09-14',selected_shifts:[2],url,sections:[`Answer ${n}: shift 2 ran 616.2 ft/min against a 692.4 target.`,`Second paragraph of answer ${n}.`],context:{},usage:{tool_calls:2,model_calls:0},report_markdown:'# r',
  trace:[{result_id:`a${n}:1`,tool:'get_shift_kpis',arguments:{shift:2},ok:true,elapsed_ms:3,data:{shift:2,coverage:'complete',rows:[row],trace:{sql:'SELECT 1',parameters:[2]}}},{result_id:`a${n}:2`,tool:'get_downtime_breakdown',arguments:{shift:2},ok:true,elapsed_ms:2,data:{shift:2,coverage:'complete',rows:[{category:'Order change',down_minutes:6.4}],trace:{sql:'SELECT 2',parameters:[2]}}}],tables:[],
  charts:[{type:'bar',source_result_id:`a${n}:2`,shift:2,coverage:'complete',unit:'minutes',x:'category',y:'down_minutes',rows:[{category:'Order change',down_minutes:6.4}]}]});
 const setup=async({store=null,location=null,limit=30}={})=>{
  const els=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element(m[1])]));
  Object.assign(els.day,{value:'2026-09-14'});els.period.value='day';els.shift.value='2';els.scope.value='shift';els.mode.value='offline';
  const focused=[]; els.question.focus=()=>focused.push('question'); els['card-title'].focus=()=>focused.push('card-title');
  Object.assign(els.transcript,{scrollTop:0,scrollHeight:360,clientHeight:500}); Object.assign(els.card,{offsetTop:0,offsetHeight:300});
  const frames=[], listeners={}, requests=[], held=[]; let wall=0, n=0, hold=false;
  const doc={getElementById:id=>els[id]||walk(els.earlier).find(e=>e.id===id)||assert.fail(`Unknown control ${id}`),createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),querySelectorAll:()=>[],addEventListener:(name,fn)=>{listeners[name]=fn;}};
  const respond=(path,init)=>{
   if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'t',machine:'1',days:['2026-09-11','2026-09-14','2026-09-15'],first_day:'2026-09-11',last_day:'2026-09-15',live_modes:['anthropic'],demo_guards:{max_turns:4,rate_limit_per_min:limit}})};
   const k=++n;
   if(path==='/api/ask')return {ok:true,status:200,text:async()=>JSON.stringify({type:'start'})+'\n'+JSON.stringify({type:'done',result:{...answer(k),mode:'anthropic',narrative_status:'available',narrative:[{kind:'finding',text:`Model reading ${k}.`,citations:[]}],usage:{tool_calls:2,model_calls:1,cost_usd:0.01}}})+'\n'};
   const q=new URLSearchParams(path.split('?')[1]||''), url=path.startsWith('/q?')?`/corr/1/day/${q.get('day')}/shift/${q.get('shift')}?measure=m${k}`:path;
   return {ok:true,status:200,json:async()=>answer(k,url)};
  };
  const fetch=(path,init)=>{ requests.push([init&&init.method||'GET',path,init&&init.headers&&init.headers.Accept||null]); if(hold&&path!=='/api/config')return new Promise(r=>held.push(()=>r(respond(path,init)))); return Promise.resolve(respond(path,init)); };
  const win=location?{history:{pushState(s,_,u){const i=u.indexOf('?');location.pathname=i<0?u:u.slice(0,i);location.search=i<0?'':u.slice(i);},replaceState(){}},location,addEventListener(){}}:{addEventListener(){}};
  const ctx={document:doc,fetch,window:win,console,setTimeout,URL,URLSearchParams,Blob,AbortController,performance:{now:()=>wall},requestAnimationFrame:f=>frames.push(f)};
  if(store)ctx.sessionStorage={getItem:k=>k in store?store[k]:null,setItem:(k,v)=>{store[k]=String(v);},removeItem:k=>{delete store[k];}};
  vm.createContext(ctx);vm.runInContext(fs.readFileSync('src/investigator/web/trail.js','utf8'),ctx);vm.runInContext(fs.readFileSync('src/investigator/web/resolved.js','utf8'),ctx);vm.runInContext(fs.readFileSync('src/investigator/web/app.js','utf8'),ctx);
  for(let i=0;i<6;i++)await tick();   // init(): config, then the stored thread and the address
  return {els,ctx,store,listeners,requests,focused,
   hold:on=>{hold=on;}, release:async ms=>{ await tick(); if(ms!==undefined)wall=ms; for(const f of held.splice(0))f(); for(let i=0;i<4;i++)await tick(); },
   frame:async ms=>{ if(ms!==undefined)wall=ms; for(const f of frames.splice(0))f(); await tick(); },
   layout:(top,height,below=60)=>{ els.card.offsetTop=top; els.card.offsetHeight=height; els.transcript.scrollHeight=top+height+below; }};
 };
 const css=fs.readFileSync('src/investigator/web/style.css','utf8');
 // The page: no page scroll, the rail beside, the transcript the one scroller, the ask bar after it on screen, earlier cards oldest at the top.
 assert.ok(/body\.shell-page\{[^}]*height:100dvh;overflow:hidden/.test(css),'the page itself does not scroll');
 assert.ok(/\.transcript\{order:1;[^}]*min-height:0;overflow-y:auto/.test(css)&&/\.composer\{order:2;/.test(css),'the transcript scrolls; the ask bar is pinned under it');
 assert.ok(/\.shell-page \.rail\{min-height:0;overflow-y:auto/.test(css),'the rail never moves with the transcript; its own scroll only if it is taller than the window');
 assert.ok(/\.earlier-list\{display:flex;flex-direction:column-reverse/.test(css)&&/\.transcript>#earlier\{order:-1\}/.test(css),'earlier cards stack above the open card, oldest at the top');
 assert.match(html,/<div class="composer"><button type="button" id="new-pill" class="new-pill" hidden[^>]*>↓ new<\/button>/);
 assert.match(html,/<textarea id="question" rows="1"/);assert.match(html,/interactive-widget=resizes-content/);   // on a phone the ask bar sits above the keyboard

 // 1. The first question: its skeleton is followed into view on the next frame, then the tall answer keeps its title line at the top.
 const t=await setup({store:{}}), {els}=t, target=()=>els.transcript.scrollTop;
 const ask=q=>{ els.question.value=q; els.ask.events.submit({preventDefault(){}}); };
 const disabled=()=>Object.entries(els).filter(([,e])=>e.disabled).map(([id])=>id);
 t.hold(true);
 ask('Why was this shift slow?');assert.equal(els.card.className,'card answer skeleton');
 t.layout(0,220);await t.frame(10);assert.equal(target(),0);assert.equal(els['new-pill'].hidden,true);
 await t.release(40);assert.equal(els.card['data-reveal'],'running');
 t.layout(0,900);await t.frame(56);assert.equal(target(),0,'a card taller than the pane: its title line stays at the top');
 // 2. A second question during the first one's reveal: nothing is disabled, the first card moves up whole (settled), the new one is at the bottom.
 assert.deepEqual(disabled(),[]);assert.equal(els.question.disabled,false);
 ask('Speed to target');
 const first=els.earlier.children[0], body1=first.children[2];
 assert.deepEqual(first.children[0].children.map(e=>e.textContent),['Why was this shift slow?','Shift 2 · Mon 14 Sep 2026 · 40 ms']);
 assert.equal(body1.className,'entry-body');assert.match(first.className,/^card earlier drawn/);
 assert.deepEqual(walk(body1).filter(e=>e.tag==='p'&&/^(Answer|Second)/.test(e.textContent)).map(e=>e.textContent),['Answer 1: shift 2 ran 616.2 ft/min against a 692.4 target.','Second paragraph of answer 1.'],'not collapsed: the whole answer, its reveal finished');
 assert.ok(walk(body1).some(e=>e.className==='metric')&&walk(body1).some(e=>e.className==='chart'),'its tiles and its chart moved up with it');
 assert.deepEqual(walk(body1).filter(e=>/^query (ok|failed)$/.test(e.className)).map(e=>e.id),['card-1-query-0','card-1-query-1']);   // its own ids: no clash with the open card's
 const link1=walk(body1).find(e=>e.className==='query-link');assert.equal(link1.href,'#card-1-query-1');
 const box1=walk(body1).find(e=>e.id==='card-1-query-1');box1.hidden=true;box1.open=false;link1.events.click();assert.equal(box1.hidden,false);assert.equal(box1.open,true);   // the link opens its own card's box
 assert.ok(walk(body1).filter(e=>e.className==='came-back').every(e=>e.hidden===true),'the per-step data stays with the open card; Open brings it back');
 t.layout(1000,220);await t.frame(70);assert.equal(target(),732,'the skeleton is at the bottom: its bottom at the pane bottom (1000 + 220 + 12 - 500)');
 // 3. The answer lands and reveals: the pane follows the growing card (it fits while it is under 500 - 2 x 12 px tall).
 await t.release(100);
 t.layout(1000,300);await t.frame(116);assert.equal(target(),812);
 t.layout(1000,320);await t.frame(132);assert.equal(target(),832);assert.equal(els.card['data-reveal'],'running');
 // 4. Scrolled up more than 80 px during the reveal: the pane stops following and the pill appears once more arrives; clicking it lands on the newest content.
 els.transcript.scrollTop=700;els.transcript.events.scroll();assert.equal(els['new-pill'].hidden,true);   // nothing new yet
 t.layout(1000,340);await t.frame(148);
 assert.equal(target(),700,'the reader scrolled up: the pane stays where they put it');assert.equal(els['new-pill'].hidden,false,'↓ new');
 t.focused.length=0;els['new-pill'].events.click();
 assert.equal(target(),852);assert.equal(els['new-pill'].hidden,true);assert.deepEqual(t.focused,['card-title']);
 t.layout(1000,360);await t.frame(164);assert.equal(target(),872,'following again');
 // 4b. A trackpad scrolls in steps of a few pixels, one or two per frame: each step up stops the pull at once (the pane is
 // never pulled back down under the reader), and the pill comes once the reader is more than 80 px away and more arrives.
 for(let k=1,h=360;k<=8;k++){ els.transcript.scrollTop-=15;els.transcript.events.scroll();t.layout(1000,h+=4);await t.frame(164+k*2);
  assert.equal(target(),872-15*k,`step ${k}: not pulled back`);assert.equal(els['new-pill'].hidden,872+4*k-(872-15*k)<=80,`step ${k}: the pill only past 80 px`); }
 // 5. Scrolling back down to within 80 px resumes it.
 els.transcript.scrollTop=850;els.transcript.events.scroll();assert.equal(els['new-pill'].hidden,true);   // within 80 px of the follow point (904)
 t.layout(1000,400);await t.frame(196);assert.equal(target(),912,'following again');
 els.transcript.scrollTop=870;els.transcript.events.scroll();t.layout(1000,420);await t.frame(212);assert.equal(target(),870,'a small move up is a stop too, not pulled back');assert.equal(els['new-pill'].hidden,true,'but no pill within 80 px');
 els.transcript.scrollTop=900;els.transcript.events.scroll();t.layout(1000,420);await t.frame(214);assert.equal(target(),932,'scrolling back down resumes');
 // 5b. The scroll event of the pane's own scroll arrives a frame late: a card that landed above meanwhile and moved the
 // follow point 800 px down is not the reader leaving, and neither is the browser's scroll anchoring (it only moves down).
 t.layout(1800,420);els.transcript.events.scroll();assert.equal(els['new-pill'].hidden,true);
 t.layout(1800,440);await t.frame(220);assert.equal(target(),1752,'still following (1800 + 440 + 12 - 500)');
 els.transcript.scrollTop=1800;els.transcript.events.scroll();t.layout(1800,440);await t.frame(222);assert.equal(target(),1800);assert.equal(els['new-pill'].hidden,true);
 // 6. The rule never scrolls up on its own: a reader below the follow point (reading the tiles) stays there.
 els.transcript.scrollTop=1900;els.transcript.events.scroll();t.layout(1800,460);await t.frame(228);assert.equal(target(),1900);
 // 7. Once the card is taller than the pane, the follow point is its title line, not its bottom.
 els['new-pill'].events.click();t.layout(1800,900);await t.frame(244);assert.equal(target(),1788,'the title line at the top (1800 - 12), not the bottom (2212)');
 for(let ms=260;ms<=2000;ms+=200)await t.frame(ms);assert.equal(els.card['data-reveal'],'done');
 // 8. Asking always brings the new card into view, even from a paused pane.
 els.transcript.scrollTop=300;els.transcript.events.scroll();
 ask('Dry-end waste');t.layout(2000,220);await t.frame(2050);assert.equal(target(),1732);assert.equal(els['new-pill'].hidden,true);
 await t.release(2100);t.hold(false);
 // 9. Keys: Shift+Enter is a new line and sends nothing; an IME's Enter is its own; Enter sends; "/" focuses the box from outside a field.
 const sent=()=>t.requests.filter(r=>r[1].startsWith('/q?')).length, before=sent(); let prevented=false;
 els.question.value='How many setups?';
 els.question.events.keydown({key:'Enter',shiftKey:true,preventDefault(){prevented=true;}});
 els.question.events.keydown({key:'Enter',isComposing:true,preventDefault(){prevented=true;}});
 await tick();assert.equal(prevented,false);assert.equal(sent(),before);
 const all=t.requests.length;t.focused.length=0;els.question.events.keydown({key:'Enter',preventDefault(){prevented=true;}});await t.release(2200);
 assert.equal(prevented,true);assert.equal(sent(),before+1);assert.equal(t.requests.length,all+1,'no new fetch on the hot path: the question is its one GET');assert.ok(t.requests.some(r=>r[1].includes('q=How+many+setups%3F')));
 assert.deepEqual(t.focused,[],'after send, focus stays in the ask bar');
 let stopped=false;
 t.listeners.keydown({key:'/',target:{tagName:'BODY'},preventDefault(){stopped=true;}});assert.equal(stopped,true);assert.deepEqual(t.focused,['question']);
 stopped=false;t.listeners.keydown({key:'/',target:{tagName:'INPUT'},preventDefault(){stopped=true;}});t.listeners.keydown({key:'/',target:{tagName:'TEXTAREA'},preventDefault(){stopped=true;}});
 t.listeners.keydown({key:'/',ctrlKey:true,target:{tagName:'BODY'},preventDefault(){stopped=true;}});assert.equal(stopped,false);assert.deepEqual(t.focused,['question']);   // a slash typed in a field is typing
 // 10. A card that settles while another is open is drawn once into its own containers; the open card's evidence and links are untouched.
 const lineOf=title=>els.earlier.children.find(l=>l.children[0].children[0].textContent===title);
 t.hold(true);ask('Bond or warp?');
 lineOf('Why was this shift slow?').children[1].events.click();assert.equal(els['card-title'].textContent,'Why was this shift slow?');
 await t.release(2300);t.hold(false);
 const bond=lineOf('Bond or warp?');assert.ok(/ ms$/.test(bond.children[0].children[1].textContent));
 assert.ok(walk(bond.children[2]).some(e=>e.tag==='p'&&/^Answer \d+: /.test(e.textContent)),'its whole answer');
 assert.ok(walk(bond.children[2]).filter(e=>/^query (ok|failed)$/.test(e.className)).every(e=>/^card-\d+-query-\d$/.test(e.id)));
 assert.equal(vm.runInContext("[...stepIndex.keys()].join()+' '+latest.run_id",t.ctx),'a1:1,a1:2 r1','the open card keeps its own evidence and links');
 assert.ok(walk(els.charts).some(e=>e.className==='query-link'&&e.href==='#query-1'));
 // 11. Ask the analyst on the open card: the analyst's card is kept as the offline answer it was asked from.
 walk(els.messages).find(e=>e.tag==='button'&&e.textContent==='Ask the analyst').events.click();for(let i=0;i<6;i++)await tick();
 assert.equal(t.requests.filter(r=>r[1]==='/api/ask').length,1);assert.match(els['card-meta'].textContent,/ · analyst · 1 model call/);
 const saved=JSON.parse(t.store['csi-thread']);
 assert.deepEqual(saved.map(c=>c.title),['Why was this shift slow?','Speed to target','Dry-end waste','How many setups?','Bond or warp?','Why was this shift slow?']);
 assert.ok(saved.every(c=>/^\/corr\/1\/day\/2026-09-14\/shift\/2\?measure=m\d+$/.test(c.url)),JSON.stringify(saved.map(c=>c.url)));
 assert.equal(saved[5].url,saved[0].url,'the analyst card is kept as the offline answer it was asked from');assert.deepEqual([saved[0].analysed,saved[5].analysed],[true,false]);
 assert.deepEqual([saved[0].ms,saved[5].ms],[40,null]);
 // 12. Reload on the address of "Bond or warp?": the thread above comes back from GETs of the cards' own addresses, in order, settled; /api/ask is not called.
 const store={...t.store, 'csi-thread':JSON.stringify([...saved,{url:'//elsewhere.example/corr/1',title:'x',question:'x',scope:saved[0].scope}])};   // a stored address that is not this site's own is never fetched
 const address=saved[4].url, i=address.indexOf('?'), r=await setup({store,location:{pathname:address.slice(0,i),search:address.slice(i)}});
 const replayed=r.requests.filter(q=>q[1]!=='/api/config');
 assert.equal(replayed.length,6);assert.ok(replayed.every(q=>q[0]==='GET'&&q[1].startsWith('/corr/')&&q[2]==='application/json'),JSON.stringify(replayed));
 assert.equal(r.requests.filter(q=>q[1]==='/api/ask'||q[1].includes('elsewhere')).length,0);
 assert.equal(r.els['card-title'].textContent,'Bond or warp?','the addressed card is the open one, under its own title');assert.equal(r.els.card.className,'card answer');
 assert.deepEqual(r.els.earlier.children.map(l=>l.children[0].children[0].textContent),['Why was this shift slow?','How many setups?','Dry-end waste','Speed to target','Why was this shift slow?']);   // newest first in the DOM: oldest at the top on screen
 assert.ok(r.els.earlier.children.every(l=>/^card earlier drawn/.test(l.className)&&l.children[2].className==='entry-body'),'each comes back whole');
 assert.equal(r.els.earlier.children[4].children[0].children[1].textContent,'Shift 2 · Mon 14 Sep 2026 · 40 ms','the time it was first answered in');
 const offers=r.els.earlier.children.map(l=>walk(l.children[2]).some(e=>e.tag==='button'&&e.textContent==='Ask the analyst'));
 assert.deepEqual([offers[0],offers[4]],[true,false],'the analyst card comes back as the offline answer with the analyst button; its source keeps its asked state');
 // 13. Each replay counts against the visitor's rate limit: with 8 a minute, a reload fetches the newest 2 cards above the
 // addressed one (a quarter of the limit); the 3 older ones come back as their title lines, and Open loads one, by GET.
 const lim=await setup({store,location:{pathname:address.slice(0,i),search:address.slice(i)},limit:8});
 assert.equal(lim.requests.filter(q=>q[1]!=='/api/config').length,3,JSON.stringify(lim.requests));
 const lines=lim.els.earlier.children;
 assert.deepEqual(lines.map(l=>[l.children[0].children[0].textContent,/\bdrawn\b/.test(l.className)]),[['Why was this shift slow?',true],['How many setups?',true],['Dry-end waste',false],['Speed to target',false],['Why was this shift slow?',false]]);
 assert.equal(lines[2].children[0].children[1].textContent,'Shift 2 · Mon 14 Sep 2026 · not reloaded: Open loads it');assert.equal(lines[2].children.length,2);
 lines[3].children[1].events.click();for(let k=0;k<6;k++)await tick();
 assert.equal(lim.els['card-title'].textContent,'Speed to target');assert.equal(lim.els.card.className,'card answer');
 assert.equal(lim.requests.filter(q=>q[1]!=='/api/config').length,4);assert.ok(lim.requests.every(q=>q[1]!=='/api/ask'));
 assert.equal(JSON.parse(lim.store['csi-thread']).length,6,'the cards not reloaded are still kept');
 console.log('UI issue-86 checks passed: no page scroll, follow while filling (bottom, then title line), stop on scroll-up with the ↓ new pill, resume on click or scroll-down, never up on its own, asking always shows the new card, earlier cards whole with their own ids, Enter / Shift+Enter / slash, nothing disabled, no new fetch on the hot path, small trackpad steps up never pulled back, reload replays the thread by GET without /api/ask within a share of the rate limit.');
})().catch(error=>{console.error(error);process.exit(1);});

// ---- issue #25: the narrative judge. The grading page lists the recorded narratives, saves one grade with the token,
// never fetches the judge's scores (the owner's grades stay unanchored), and /evals draws the judge's table.
(async()=>{
 class El extends Element{constructor(tag){super(tag);const cls=new Set();this.classList={add:c=>cls.add(c),has:c=>cls.has(c)};}insertBefore(item,ref){const i=this.children.indexOf(ref);this.children.splice(i<0?this.children.length:i,0,item);}}
 const page=fs.readFileSync('src/investigator/web/grade.html','utf8'), src=fs.readFileSync('src/investigator/web/grade.js','utf8');
 const els=Object.fromEntries([...page.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new El(m[1])]));
 for(const value of ['todo','all']){const b=new El('button');b.dataset.value=value;els['show-filter'].children.push(b);}
 const rubric=['grounded','recorded_not_proven','prescribes_nothing','unavailable_not_zero','comparisons_consistent'].map(key=>({key,name:key,criterion:'c '+key,steps:['s1','s2','Score 1 or Score 0']}));
 const item=(id,grade,stale=false)=>({id,run:id.split(':')[0],turn:1,source:'recorded anthropic',question:'Why was this shift slow?',scope:'production day 2026-09-14, shift 2',
  narrative:['Finding: Shift 2 ran at 89.04 of its speed target. (cites r1 row 0 speed_to_target_pct)','Check: Ask the crew whether the paper changes were planned.'],digest:'d-'+id,
  evidence:['r1 get_shift_overview(shift=2) -> {"rows":[{"speed_to_target_pct":89.0443}]}'],grade,stale});
 const done={id:'b@anthropic:1',digest:'d-b@anthropic:1',verdict:'good',grounded:true,recorded_not_proven:true,prescribes_nothing:true,unavailable_not_zero:true,note:'',graded_at:'2026-11-11T10:00:00Z'};
 const listing={rubric,target:20,target_text:'20 once the live recordings are re-recorded (#71)',graded:2,set_aside:1,file:'evals/judge_calibration.json',narratives:[item('a@anthropic:1',null),item('b@anthropic:1',done),item('c@anthropic:1',{...done,id:'c@anthropic:1',digest:'old'},true)]};
 const calls=[], gradedIds=new Set(['b@anthropic:1','c@anthropic:1']), staleIds=new Set(['c@anthropic:1']);
 const fetchStub=async(path,init)=>{
  calls.push([init&&init.method||'GET',path,init&&init.body?JSON.parse(init.body):null,init&&init.headers?init.headers['X-Workbench-Token']:undefined]);
  if(path==='/api/evals/narratives')return {ok:true,status:200,json:async()=>listing};
  if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'tok',public:false})};
  const body=JSON.parse(init.body);
  if(!body.note.trim())return {ok:false,status:400,json:async()=>({error:'Say why: the reason is what fixes the rubric when the judge disagrees'})};
  gradedIds.add(body.id); staleIds.delete(body.id);   // the server's counts: every saved grade, and those set aside
  return {ok:true,status:200,json:async()=>({saved:{...body,graded_at:'2026-11-11T20:00:00Z'},graded:gradedIds.size,set_aside:staleIds.size,target:20})};
 };
 const doc={getElementById:id=>{assert.ok(els[id],`Unknown grade control ${id}`);return els[id];},createElement:tag=>new El(tag)};
 const ctx={document:doc,fetch:fetchStub,window:{},console};
 vm.createContext(ctx);vm.runInContext(src,ctx);await vm.runInContext('ready',ctx);
 const all=(el,out=[])=>{for(const c of el.children||[]){out.push(c);all(c,out);}return out;};
 // every saved grade is counted, as /evals counts them; the stale one is set aside; the target waits on re-recording (#71)
 assert.equal(els.progress.textContent,'2 graded · target 20 once the live recordings are re-recorded (#71) · 3 narratives to choose from · 1 set aside (text changed, or not replayable now)');
 assert.equal(els.rubric.children.length,5);
 const [a,b,c]=els.items.children;
 assert.deepEqual([a.hidden,b.hidden,c.hidden],[false,true,false]);                  // "To grade" hides a current grade, keeps a stale one
 assert.ok(all(c).some(e=>/graded an earlier version of this text on 2026-11-11/.test(e.textContent)));
 els['show-filter'].children[1].events.click();assert.deepEqual(els.items.children.map(x=>x.hidden),[false,false,false]);
 assert.ok(all(a).some(e=>e.textContent==='Finding: Shift 2 ran at 89.04 of its speed target. (cites r1 row 0 speed_to_target_pct)'));
 assert.ok(all(a).some(e=>e.tag==='pre'&&/get_shift_overview/.test(e.textContent)));      // the evidence it was written from
 const boxes=all(a).filter(e=>e.tag==='input'), [good,bad]=all(a).find(e=>e.dataset&&e.children.length===2&&e.children[0].dataset.value==='good').children;
 const save=all(a).find(e=>e.tag==='button'&&e.textContent==='Save grade'), note=all(a).find(e=>e.tag==='textarea');
 assert.equal(boxes.length,5);
 boxes.forEach(x=>{x.checked=false;}); good.events.click(); assert.ok(boxes.every(x=>x.checked));   // good ticks every line
 bad.events.click(); boxes[2].checked=false; await save.events.click();
 assert.match(all(a).find(e=>e.className==='muted'&&/Say why/.test(e.textContent)).textContent,/^Say why/);   // refused without a reason
 note.value='It tells the crew what to compare.'; await save.events.click();
 const posted=calls.filter(x=>x[0]==='POST');
 assert.deepEqual(posted[posted.length-1],['POST','/api/evals/grade',{id:'a@anthropic:1',digest:'d-a@anthropic:1',verdict:'bad',note:'It tells the crew what to compare.',grounded:true,recorded_not_proven:true,prescribes_nothing:false,unavailable_not_zero:true,comparisons_consistent:true},'tok']);
 assert.match(els.progress.textContent,/^3 graded · target 20 once .* · 1 set aside/);
 // regrading a stale one clears its "earlier version" warning; the card stays in view until the filter is applied again
 const staleNote=all(c).find(e=>/graded an earlier version/.test(e.textContent)); assert.equal(Boolean(staleNote.hidden),false);
 all(c).find(e=>e.tag==='textarea').value='Re-read after the re-record: still fine.'; await all(c).find(e=>e.tag==='button'&&e.textContent==='Save grade').events.click();
 assert.equal(staleNote.hidden,true); assert.ok(c.classList.has('graded')); assert.ok(!/set aside/.test(els.progress.textContent));
 els['show-filter'].children[0].events.click(); assert.deepEqual(els.items.children.map(x=>x.hidden),[true,true,true]);
 // the page reads the narratives and saves grades; it never asks for the judge's scores
 assert.deepEqual([...new Set(calls.map(x=>x[0]+' '+x[1]))].sort(),['GET /api/config','GET /api/evals/narratives','POST /api/evals/grade']);
 assert.deepEqual([...new Set([...src.matchAll(/fetch\(([^,)]+)/g)].map(m=>m[1]))].sort(),["'/api/config'","'/api/evals/grade'","'/api/evals/narratives'"]);
 assert.ok(!/evals\.json/.test(src));
 // /evals: the judge's table, line by line, beside the agreement; the grading link only on the local workbench
 const epage=fs.readFileSync('src/investigator/web/evals.html','utf8'), esrc=fs.readFileSync('src/investigator/web/evals.js','utf8');
 const eels=Object.fromEntries([...epage.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new El(m[1])]));
 const scored=(s)=>Object.fromEntries(rubric.map((r,i)=>[r.key,s[i]]));
 const judge={rubric,rubric_digest:'f2643a949682',target:20,bar_pct:90,graded:2,
  last:{ran_at:'2026-11-12T09:00Z',commit:'abc1234',metric:'GEval',model:'claude-haiku-5-5',narratives:2,judged:2,cost_per_case_usd:0.00112,rubric_current:true,
   criteria:{grounded:{pass:2,fail:0,error:0},recorded_not_proven:{pass:2,fail:0,error:0},prescribes_nothing:{pass:1,fail:1,error:0},unavailable_not_zero:{pass:1,fail:0,error:1},comparisons_consistent:{pass:1,fail:1,error:0}}},
  rows:[{id:'a@anthropic:1',scores:scored([1,1,0,1,1]),reasons:scored(['ok','ok','It tells the crew what to compare.','ok','ok'])},{id:'b@anthropic:1',scores:scored([1,1,1,null,0]),reasons:scored(['ok','ok','ok','judge error: bad JSON','467.45 is below the 500.00 target'])}],
  agreement:{graded:2,matched:2,unmatched:0,target:20,bar_pct:90,criteria:{grounded:{n:2,agree:2,pct:100,kappa:null,ok:true},recorded_not_proven:{n:2,agree:2,pct:100,kappa:null,ok:true},prescribes_nothing:{n:2,agree:1,pct:50,kappa:0,ok:false},unavailable_not_zero:{n:1,agree:1,pct:100,kappa:null,ok:true},comparisons_consistent:{n:2,agree:1,pct:50,kappa:0,ok:false}},overall:{n:1,agree:1,pct:100,kappa:null,ok:true}}};
 const board={badge:'4/4 golden · 12 ms p50',dataset_hash:'d9143ff1d15029b5',counts:{cases:0,runs:0,by_type:{},recordings:0},thresholds:{offline_latency_ms:{p50:100,p95:250}},types:['routing'],history:[],last_run:null,cases:[],judge};
 for(const isPublic of [false,true]){
  const ectx={document:{getElementById:id=>{assert.ok(eels[id],`Unknown evals control ${id}`);return eels[id];},createElement:tag=>new El(tag),createElementNS:(_,tag)=>new El(tag)},
   fetch:async path=>path==='/evals.json'?{ok:true,status:200,json:async()=>board}:{ok:true,status:200,json:async()=>({token:'tok',public:isPublic})},
   window:{innerWidth:1200,location:{search:''},history:{replaceState(){}}},console,URLSearchParams};
  vm.createContext(ectx);vm.runInContext(fs.readFileSync('src/investigator/web/trail.js','utf8'),ectx);vm.runInContext(esrc,ectx);await vm.runInContext('ready',ectx);
  assert.equal(eels['grade-link'].hidden,isPublic);
 }
 assert.equal(eels['judge-summary'].textContent,'Last judged run 2026-11-12 09:00 UTC at commit abc1234: GEval with claude-haiku-5-5, 2 of 2 narratives scored, $0.0011 per judged case · agreement with the owner over 2 narratives graded as the same text (bar 90% per line)');
 const jrows=eels['judge-table'].children[1].children.map(tr=>tr.children.map(td=>td.textContent));
 assert.deepEqual(jrows.map(r=>[r[0],r[2],r[3]]),[['grounded','2/2','2/2 · 100% · κ undefined'],['recorded_not_proven','2/2','2/2 · 100% · κ undefined'],['prescribes_nothing','1/2','1/2 · 50% · κ 0.00'],['unavailable_not_zero','1/1 (1 unscored)','1/1 · 100% · κ undefined'],['comparisons_consistent','1/2','1/2 · 50% · κ 0.00'],['overall','—','1/1 · 100% · κ undefined']]);
 assert.equal(eels['judge-detail'].hidden,false);
 const nrows=eels['judge-rows'].children[1].children.map(tr=>tr.children.map(td=>td.textContent));
 assert.deepEqual(nrows,[['a@anthropic:1','1','1','0','1','1','prescribes_nothing: It tells the crew what to compare.'],['b@anthropic:1','1','1','1','—','0','unavailable_not_zero: judge error: bad JSON · comparisons_consistent: 467.45 is below the 500.00 target']]);
 // issue #187: with no reading score on the newest run the page says how to write one; with one, the line and every wording missed,
 // and apart, every wording asked in a stand-in window (the coordinator's review of 91e8b33, item 1: never counted as a pass)
 assert.equal(eels['reading-summary'].textContent,'No reading score is tracked with the newest run: python3 evals/run.py --track writes it.');
 assert.equal(eels['reading-detail'].hidden,true); assert.equal(eels['stand-in-detail'].hidden,true);
 const reading={read:1,of:4,owner_read:0,owner_of:1,examples:1,stand_in:2,page:{day:'2026-09-14',shift:2,scope:'shift'},
  misses:[{example:'top-maintenance-downtimes',text:'What are our top maintenance downtimes?',owner:true,window:'last_week',read_as:'downtime answer (the daily tools)'}],
  stand_ins:[{example:'top-maintenance-downtimes',text:'top maintenance downtime reasons this year',owner:false,window:'ytd',read_as:"refused: 'this year' is not a window"},
             {example:'top-maintenance-downtimes',text:'top 5 maintenance downtime reasons by minutes year to date',owner:false,window:'ytd',read_as:'semantic: downtime (min)'}]};
 const rctx={document:{getElementById:id=>{assert.ok(eels[id],`Unknown evals control ${id}`);return eels[id];},createElement:tag=>new El(tag),createElementNS:(_,tag)=>new El(tag)},
  fetch:async path=>path==='/evals.json'?{ok:true,status:200,json:async()=>({...board,reading})}:{ok:true,status:200,json:async()=>({token:'tok',public:true})},
  window:{innerWidth:1200,location:{search:''},history:{replaceState(){}}},console,URLSearchParams};
 vm.createContext(rctx);vm.runInContext(fs.readFileSync('src/investigator/web/trail.js','utf8'),rctx);vm.runInContext(esrc,rctx);await vm.runInContext('ready',rctx);
 assert.equal(eels['reading-summary'].textContent,'Verified examples read correctly: 1 of 4 wordings of 1 examples (the owner’s own words: 0 of 1), asked on 2026-09-14 with the page on shift 2 · 2 asked in a stand-in window, never counted as a pass: a window the model does not read yet is read in its interim');
 assert.equal(eels['reading-detail'].hidden,false);
 assert.equal(eels['reading-rows-title'].textContent,'Wordings read another way (1)');
 assert.deepEqual(eels['reading-rows'].children[1].children.map(tr=>tr.children.map(td=>td.textContent)),
  [['top-maintenance-downtimes','Owner: What are our top maintenance downtimes?','last_week','downtime answer (the daily tools)']]);
 assert.equal(eels['stand-in-detail'].hidden,false);
 assert.equal(eels['stand-in-rows-title'].textContent,'Wordings asked in a stand-in window, never a pass (2)');
 assert.deepEqual(eels['stand-in-rows'].children[1].children.map(tr=>tr.children.map(td=>td.textContent)),
  [['top-maintenance-downtimes','top maintenance downtime reasons this year','ytd',"refused: 'this year' is not a window"],
   ['top-maintenance-downtimes','top 5 maintenance downtime reasons by minutes year to date','ytd','semantic: downtime (min)']]);
 console.log('UI issue-25 checks passed: grading page lists, filters, refuses a bad grade without a reason, saves one with the token, never fetches the judge; /evals draws the judge table and agreement, and the verified examples\' reading score.');
})().catch(error=>{console.error(error);process.exit(1);});

// ---- issue #31b: the money on the card. The why-slow answer (tests/ui_fixtures/why_slow.json) lands with the cost
// model in /api/config; its money is its scope's money answer, fetched once (evals/client_money.json's get_shift_dollars,
// the shift's own losses at the post's rates). The card shows a dollar line under the headline, the opportunities panel,
// the arithmetic, dollars on the tiles and the priced chart; a rate edit re-prices all of it with no request and rides in
// the address; the units toggle relabels; money.js gives the stored client figures of the golden case.
(async()=>{
 const whySlow=JSON.parse(fs.readFileSync('tests/ui_fixtures/why_slow.json','utf8')), golden=JSON.parse(fs.readFileSync('evals/client_money.json','utf8'));
 const cfg=golden.cfg, Money=require('../src/investigator/web/money.js');
 // the client formula, from the stored quantities, gives the stored figures (evals/make_client_money.py wrote both)
 const again=Money.reprice('get_shift_dollars',golden.input,Money.effective(cfg,Money.parse(golden.rates,cfg)),cfg);
 assert.deepEqual(again.rows.map((r,i)=>Object.fromEntries(Object.keys(golden.output.rows[i]).map(k=>[k,r[k]]))),golden.output.rows,'money.js drifted from evals/client_money.json: rerun evals/make_client_money.py');
 // issue #135 on the ledger (issue #164): side trim's lever keeps its control through the re-price (targets.json's trim band
 // lever), stays ranked and in the total; every other lever is the crew's; the rows shown apart are outside the total
 assert.deepEqual(again.rows.filter(r=>!r.apart&&r.control!=='controllable').map(r=>[r.lever,r.control,typeof r.rank]),[['Side trim over the 3.1% target','schedule-driven','number']],'only side trim is schedule-driven, ranked');
 assert.deepEqual(golden.output.rows.filter(r=>!r.apart&&r.control!=='controllable').map(r=>[r.lever,r.control]),[['Side trim over the 3.1% target','schedule-driven']],'the client golden holds the tag');
 assert.equal(again.total_usd,Money.round(again.rows.filter(r=>!r.apart).reduce((s,r)=>s+r.usd,0),2),'the total adds every lever above standard, never a row apart');
 assert.equal(again.rows.filter(r=>!r.apart).length,6,'the six levers');
 for(const k of Object.keys(golden.output).filter(k=>k!=='rows'))assert.deepEqual(again[k],golden.output[k],k);
 // Python's rounding: a tie goes to the even digit, never upward as toFixed would
 assert.deepEqual([Money.fixed(4382.5,0),Money.fixed(4383.5,0),Money.fixed(0.125,2),Money.fixed(2.25,1),Money.fixed(1234567.891,2),Money.money(4382.5)],['4382','4384','0.12','2.2','1234567.89','$4,382']);
 assert.deepEqual([Money.short(5717620),Money.short(98229),Money.short(56407),Money.short(33)],['$5.72M','$98.2k','$56.4k','$33.00']);
 assert.throws(()=>Money.parse('paper:5.555',cfg),/two decimals/);assert.throws(()=>Money.parse('wage:3',cfg),/rates takes/);assert.throws(()=>Money.parse('trim:101',cfg),/at most 100/);
 assert.equal(Money.format({margin_usd_msf:40,paper_usd_msf:60},cfg),'paper:60,margin:40');   // the canonical order, as cost_model.format_rates

 const els=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element(m[1])]));
 Object.assign(els.day,{value:'2026-09-14'});els.period.value='day';els.shift.value='2';els.scope.value='shift';els.mode.value='offline';els.corrupt.checked=false;
 const history=[], fetched=[], location={pathname:'/corr/1/day/2026-09-14/shift/2',search:''};
 const win={history:{pushState(s,_,url){history.push(['push',url]);const [p,q='']=url.split('?');location.pathname=p;location.search=q?'?'+q:'';},replaceState(s,_,url){history.push(['replace',url]);const [p,q='']=url.split('?');location.pathname=p;location.search=q?'?'+q:'';}},location,addEventListener(){}};
 const money={run_id:'m',mode:'offline',status:'complete',production_day:'2026-09-14',selected_shifts:[2],url:'/corr/1/day/2026-09-14/shift/2?measure=dollars',sections:[],charts:[],tables:[],usage:{tool_calls:1,model_calls:0},context:{},
  trace:[{tool:'get_shift_dollars',ok:true,result_id:'m:1',arguments:{shift:2},elapsed_ms:9,data:golden.input}]};
 const fetch31=async(path,init)=>{ fetched.push(path);
  if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'t',machine:'1',days:['2026-09-11','2026-09-14'],first_day:'2026-08-03',last_day:'2026-09-30',live_modes:[],demo_guards:{max_turns:4,rate_limit_per_min:30},cost_model:cfg})};
  if(path.includes('measure=dollars'))return {ok:true,status:200,json:async()=>JSON.parse(JSON.stringify(money))};
  if(path.startsWith('/q?')){ const q=new URLSearchParams(path.slice(3)); const url='/corr/1/day/2026-09-14/shift/2?measure=overview'+(q.get('rates')?'&rates='+q.get('rates'):''); return {ok:true,status:200,json:async()=>({...JSON.parse(JSON.stringify(whySlow)),url})}; }
  return {ok:false,status:404,json:async()=>({error:'no'})};
 };
 const doc={getElementById:id=>{assert.ok(els[id],`Unknown control ${id}`);return els[id];},createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),querySelectorAll:()=>[],addEventListener(){}};
 const ctx={document:doc,fetch:fetch31,window:win,location,console,setTimeout,URL,URLSearchParams,Blob,AbortController,sessionStorage:{store:{},getItem(k){return this.store[k]??null;},setItem(k,v){this.store[k]=String(v);},removeItem(k){delete this.store[k];}}};
 vm.createContext(ctx);for(const f of ['trail.js','money.js','resolved.js','app.js'])vm.runInContext(fs.readFileSync('src/investigator/web/'+f,'utf8'),ctx);   // as index.html loads them
 const tick=()=>new Promise(r=>setTimeout(r,0));
 await tick();await tick();
 const textOf=e=>typeof e==='string'?e:(e.children&&e.children.length?e.children.map(textOf).join(''):(e.textContent||''));
 const walk=(el,out=[])=>{for(const c of el.children||[]){out.push(c);walk(c,out);}return out;};
 const all=el=>walk(el).map(textOf).join('\n');
 // the whole dollars a money ledger figure prints (`<key>_shown`, PR #168), as app.js reads them
 const S=(d,k='usd')=>d[k+'_shown']!==null&&d[k+'_shown']!==undefined?d[k+'_shown']:d[k];
 // Every set of parts a money card prints adds to the figure it prints, read from the card as drawn (the owner's top rule
 // on PR #168: no money jumping; the printed whole dollars, never the cents behind them): the chips to the dollar line,
 // the ownership lens's three parts to the waste recorded, paper and machine time to the arithmetic's total, each shift
 // to the day.
 const dollars=s=>Number(s.replace(/[$,]/g,'')), sumOf=xs=>xs.reduce((a,b)=>a+b,0);
 function addsUp(lineEl,ledgerEl,what){
  const lead=textOf(lineEl.children.find(c=>c.className==='dollar-lead')), head=dollars(/^≈ (\$[\d,]+)/.exec(lead)[1]);
  const chips=(lineEl.children.find(c=>c.className==='chips')||{children:[]}).children.map(c=>dollars(/(\$[\d,]+)$/.exec(textOf(c))[1]));
  assert.ok(chips.length,`${what}: the dollar line has chips`); assert.equal(sumOf(chips),head,`${what}: the chips ${chips.join(' + ')} add to ${head}`);
  const split=/ · (\$[\d,]+) at standard, (\$[\d,]+) above standard, (\$[\d,]+) with no band yet/.exec(lead);
  if(split)assert.equal(sumOf(split.slice(1).map(dollars)),head,`${what}: the ownership split adds to the waste recorded`);
  const ledger=walk(ledgerEl).filter(e=>e.tag==='p').map(textOf), find=re=>ledger.map(l=>re.exec(l)).find(Boolean);
  const paper=find(/^Paper .* = (\$[\d,]+)$/), machine=find(/^Machine time .* = (\$[\d,]+)$/), total=find(/^Total = (\$[\d,]+)/);
  assert.ok(paper&&machine&&total,`${what}: the arithmetic prints paper, machine time and a total`);
  assert.equal(dollars(total[1]),head,`${what}: the arithmetic's total is the dollar line's`);
  assert.equal(dollars(paper[1])+dollars(machine[1]),dollars(total[1]),`${what}: paper ${paper[1]} + machine time ${machine[1]} = ${total[1]}`);
  const own=find(/^Split (\$[\d,]+) at standard \+ (\$[\d,]+) above standard, the levers' figure \+ (\$[\d,]+) with no band yet/);
  if(own)assert.equal(sumOf(own.slice(1).map(dollars)),dollars(total[1]),`${what}: the arithmetic's split adds to its total`);
  const shifts=find(/^Total = \$[\d,]+ above standard [^(]*\(((?:shift \d \$[\d,]+(?: \+ )?)+)\)/);
  if(shifts)assert.equal(sumOf([...shifts[1].matchAll(/\$[\d,]+/g)].map(m=>dollars(m[0]))),dollars(total[1]),`${what}: the shifts add to the day`);
  return {head,chips:chips.length,shifts:!!shifts,owner:!!own};
 }
 // the rail: Show as minutes · % · $ ($ by default), each rate with its source, Change rates live
 assert.deepEqual(els['units-seg'].children.map(b=>[b.textContent,b['aria-pressed']]),[['minutes','false'],['%','false'],['$','true']]);
 assert.deepEqual(els['rates-list'].children.map(textOf),['Paper','$55/MSFpost','Machine','$1,200/hrpost','Margin','not setowner to set','Trim','3%owner, 2026-11-10']);   // the owner's trim target (issue #101)
 assert.equal(els['rates-change'].disabled,false);assert.equal(els['rates-panel'].hidden,false);

 const t0=fetched.length;
 await vm.runInContext("ask('Why was this shift slow?',{mode:'offline',title:'Why was this shift slow?'})",ctx);await tick();await tick();
 const after=fetched.slice(t0);
 assert.deepEqual(after,['/q?day=2026-09-14&shift=2&scope=shift&period=day&q=Why+was+this+shift+slow%3F','/corr/1/day/2026-09-14/shift/2.json?measure=dollars'],'the answer, then its scope\'s money answer once');
 const msgs=els.messages.children.find(e=>/^message\b/.test(e.className)), line=msgs.children.find(e=>e.className==='dollar-line');
 assert.ok(line&&msgs.children.indexOf(line)===msgs.children.findIndex(e=>/\bheadline\b/.test(e.className))+1,'the dollar line sits right under the headline');
 // the one money ledger (issue #164): the shift's dollars above standard; its only yearly figure is the machine's period to
 // date at this period's rate; everything recorded and the cost at standard beside it; "margin not set" is said in the rail
 const g=golden.input;
 assert.equal(textOf(line.children[0]),`≈ ${Money.money(S(g,'total_usd'))} above standard this shift · ${Money.short(g.ptd_usd_per_year)}/yr at this period's rate (${g.ptd_label}, all shifts) · ${Money.money(S(g,'all_in_usd'))} all recorded, ${Money.money(S(g,'at_standard_usd'))} of it at standard`);
 assert.equal(textOf(line.children[0]),"≈ $502 above standard this shift · $718k/yr at this period's rate (4-4-5 P2 FY27 to date through Mon 14 Sep, all shifts) · $7,898 all recorded, $6,998 of it at standard");   // the label names its end day (PR #168)
 assert.deepEqual(line.children[1].children.map(textOf),['Dry-end $228','Speed $199','Trim $75']);   // a chip per lever above standard, largest first; a lever inside its band adds none
 addsUp(line,els.ledger,'the shift card');
 // the opportunities panel: bars of the levers by dollars above standard, the rows shown apart after them, the formula, owner role and where to look on hover, a table flip
 const panel=els.money.children[0]; assert.match(panel.className,/money-panel/);
 const svg=walk(panel).find(e=>e.tag==='svg'), vals=walk(svg).filter(e=>/\bval\b/.test(e.class||''));
 assert.equal(vals.length,8);assert.equal(vals[0].textContent,'$228');assert.match(vals[0]['aria-label'],/^Dry end over the 1% target: \$228 · 0\.7 machine min · controllable\. [0-9,.]+ sq ft = [0-9.]+ MSF x \$55\/MSF paper.* · owner role: owner to set · look at: [a-z]+ rejects by grade/);
 const trimBar0=vals.find(v=>/^Side trim over the 3% target: /.test(v['aria-label'])); assert.ok(trimBar0&&/ · schedule-driven\. /.test(trimBar0['aria-label']),'side trim\'s bar says schedule-driven, from its row\'s control (issue #135)');
 assert.ok(vals.filter(v=>v!==trimBar0).every(v=>!/ · schedule-driven\. | · external\. /.test(v['aria-label'])),'no other lever of this shift is marked');
 assert.ok(vals.slice(6).every(v=>/ · shown apart: at-standard\. /.test(v['aria-label'])),'after the six levers, the cost at standard, shown apart');
 // each bar's formula is in cents, and it says what the bar prints when that is not the cents' nearest dollar (the review of 82c0994 on PR #168, item 1)
 for(const v of vals){ const label=v['aria-label'], cents=[...label.matchAll(/= \$([\d,]+\.\d\d)(?: at standard)?(?=;)/g)].pop(), printed=Number(v.textContent.replace(/[$,]/g,''));
  assert.ok(cents,'a bar\'s formula states its cents: '+label);
  const near=Money.nearestDollar(Money.toCents(Number(cents[1].replace(/,/g,''))));
  assert.equal(label.includes(`It prints ${v.textContent} (whole dollars that add up)`),near!==printed,label); }
 const flip=walk(panel).find(e=>e.tag==='button'&&e.textContent==='Table'); flip.events.click();
 const table=walk(panel).find(e=>e.tag==='table'); assert.equal(walk(table).filter(e=>e.tag==='tr').length,g.rows.length+1);   // every row of the ledger, and the header
 walk(panel).find(e=>e.tag==='button'&&e.textContent==='Bars').events.click();
 // the arithmetic: short lines with this card's numbers, the two speeds named apart (the owner's call 2), then the rates and their sources
 const ledger=all(els.ledger);
 assert.match(ledger,/Paper 5,246 sq ft of side trim, shear and dry end above their targets = 5\.2 MSF × \$55\/MSF = \$288/);   // $288.53 prints $288 so paper and machine time add to the $502 (PR #168)
 assert.match(ledger,/Machine time 10\.7 min \(downtime over its bands 0\.0 · speed under the grade baseline 10\.0 · waste run time 0\.7\) = 57\.7 MSF not made at the required run speed at 10% downtime, 675 ft\/min \(5\.4 MSF a minute\) × \$1,200\/hr = \$214/);
 assert.match(ledger,/At standard \$6,998 inside the bands this shift: the cost of the order mix and the process, shown apart, not in the total/);
 assert.match(ledger,/Total = \$502 above standard this shift · \$718,013\/yr at this period's rate \(4-4-5 P2 FY27 to date through Mon 14 Sep, all shifts: each shift's period-to-date dollars per production day × 257\.14 production days a year, added up\) · contribution: margin not set/);
 assert.match(ledger,/Rates: paper \$55\/MSF \(post\), machine time \$1,200\/hr \(post\), contribution margin not set \(assumption: owner to set\)/);
 assert.match(ledger,/they are not a real plant's figures/);
 // tiles: every tile that measures a loss shows its dollars, never a year (issue #164); in dollars its value is the dollars
 const tiles=els.metrics.children.map(t=>[t.children[0].textContent,textOf(t.children[1]),t.children[3]?t.children[3].textContent:null]);
 assert.deepEqual(tiles.map(t=>t[0]),['Speed','Maintenance','Operator','Dry-end waste','Trim','Setups','Throughput']);
 assert.deepEqual(tiles.slice(0,5).map(t=>t[1]),['$199','$173','$207','$1,755','$4,521']);   // the speed tile is the speed lever (the grade baseline); the trim tile all of side trim, as what trim costs prices it
 assert.equal(tiles[0][2],'under the grade baseline this shift · 657.6 ft/min');assert.equal(tiles[4][2],'all recorded this shift · 3.05 %');assert.equal(tiles[5][2],null);assert.equal(tiles[6][2],null);   // a count and a width are not losses
 // the priced chart is drawn in dollars, ranked by dollars; the speed chart has no dollar form and stays in ft/min
 const charts=els.charts.children; const down=charts.find(c=>/Recorded downtime/.test(textOf(c.children[0])));
 assert.match(all(down),/Dollars at your rates, ranked by dollars/);assert.equal(walk(down).find(e=>/\bval\b/.test(e.class||'')).textContent,'$115');   // a shift's row is never annualized (issue #164)
 assert.ok(charts.some(c=>/Wet-end speed/.test(textOf(c.children[0]))&&/ft\/min/.test(all(c))));
 // a second card of the same scope shares the money answer: no second fetch
 const t1=fetched.length; await vm.runInContext("ask('Show speed to target',{mode:'offline'})",ctx);await tick();
 assert.deepEqual(fetched.slice(t1).filter(p=>p.includes('measure=dollars')),[]);

 // a rate edit: applied as it is typed, every dependent dollar re-priced in this browser, no request, the address carries it
 els['rates-change'].events.click(); assert.equal(els['rates-form'].hidden,false);
 const inputs=els['rates-fields'].children.map(f=>f.children[1]); assert.deepEqual(inputs.map(i=>i.dataset.rate),['paper_usd_msf','machine_usd_hour','margin_usd_msf','trim_target_pct']);
 inputs[0].value='abc'; inputs[0].events.input(); assert.match(els['rates-fields'].children[0].children[2].textContent,/at most two decimals/); assert.equal(location.search,'?measure=overview');   // refused: nothing changes
 const t2=fetched.length, history2=history.length;
 inputs[1].value='1500'; inputs[1].events.input();
 assert.equal(fetched.length,t2,'a rate edit makes no request');
 assert.equal(location.search,'?measure=overview&rates=hour:1500');assert.equal(history.slice(history2).every(h=>h[0]==='replace'),true);
 const rates=Money.effective(cfg,{machine_usd_hour:1500}), moneyNow=Money.reprice('get_shift_dollars',golden.input,rates,cfg);
 const open=els.messages.children.find(e=>/^message\b/.test(e.className)), line2=open.children.find(e=>e.className==='dollar-line');
 assert.equal(textOf(line2.children[0]),`≈ ${Money.money(S(moneyNow,'total_usd'))} above standard this shift · ${Money.short(moneyNow.ptd_usd_per_year)}/yr at this period's rate (${moneyNow.ptd_label}, all shifts) · ${Money.money(S(moneyNow,'all_in_usd'))} all recorded, ${Money.money(S(moneyNow,'at_standard_usd'))} of it at standard`);
 assert.notEqual(moneyNow.ptd_usd_per_year,g.ptd_usd_per_year,'the period to date re-priced at the new rate');
 assert.ok(all(els.ledger).includes('× $1,500/hr = '+Money.money(S(moneyNow,'total_machine_time_usd'))));
 assert.equal(moneyNow.total_paper_usd,g.total_paper_usd,'the paper dollars do not use the machine rate: unchanged');
 assert.ok(all(els.ledger).split('\n').some(l=>l===`${Money.money(S(moneyNow,'total_paper_usd'))}`),'and print as their whole-dollar share of the total (PR #168)');
 addsUp(line2,els.ledger,'the shift card at $1,500/hr');
 assert.match(all(els.ledger),/machine time \$1,500\/hr \(yours\)/);
 assert.deepEqual(els['rates-list'].children.map(textOf).slice(2,4),['Machine','$1,500/hryours']);
 { const row=whySlow.trace[1].data.rows[0], now=Money.price('downtime',row.price_terms.quantity,rates,row.price_terms.gross_sqft,row.price_terms.minutes,cfg);
   assert.ok(all(els.trace).includes('"machine_time_usd": '+now.machine_time_usd)&&now.machine_time_usd!==row.machine_time_usd,'the trail is the queries at the rates in force (Codex on #109)'); }
 assert.equal(els['rates-reset'].textContent,"Reset to the post's rates");
 // the open card is the speed answer; its earlier card (why slow) re-priced too, prose included: the Order change bullet
 const earlierText=all(els.earlier);
 const downtimeRow=whySlow.trace[1].data.rows[0], again2=Money.price('downtime',downtimeRow.price_terms.quantity,rates,downtimeRow.price_terms.gross_sqft,downtimeRow.price_terms.minutes,cfg);
 assert.ok(earlierText.includes(`of recorded downtime, the largest of 6 reasons · ${Money.money(again2.usd)} (query`),'the prose figure is the row re-priced');
 assert.ok(!earlierText.includes('$115 (query') && again2.usd_per_year===null);
 // what a new question asks: the rates ride in its address, and in the canned questions' links
 assert.match(els.examples.children[0].href,/&rates=hour%3A1500&/);
 const t3=fetched.length; await vm.runInContext("ask('Why was this shift slow?',{mode:'offline',title:'again'})",ctx);await tick();
 assert.match(fetched[t3],/^\/q\?.*&rates=hour%3A1500&q=/);
 // the units: minutes and % relabel every priced tile and bar; nothing is fetched
 const t4=fetched.length;
 els['units-seg'].children[0].events.click(); assert.equal(els['units-seg'].children[0]['aria-pressed'],'true');
 assert.deepEqual(els.metrics.children.slice(0,5).map(t=>textOf(t.children[1])),['10.0min','8.7min','10.3min','5.5min','0.0min']);   // the speed under the grade baseline, the stops, the run time the dry-end rejects took; side trim takes none
 assert.match(all(els.money),/Ranked by machine minutes/);
 els['units-seg'].children[1].events.click();
 const valsOf=el=>walk(el).filter(e=>/\bval\b/.test(e.class||'')).map(e=>e.textContent);   // an svg value's own text, not its hover title
 assert.deepEqual(valsOf(els.money).slice(0,2),['2.08% of time','0.14% of gross']);   // the speed lever's share of the shift's minutes, the dry-end lever's of its gross: the levers first
 assert.equal(fetched.length,t4,'the units toggle makes no request');
 assert.deepEqual(els.metrics.children.slice(0,5).map(t=>textOf(t.children[1])),['657.6ft/min','1.80%','2.15%','1.15%','3.05%']);   // in % the tiles read as the tools report them (dry-end over the yield after trim and shear, issue #101)
 // reset: the post's rates, and the address without rates=
 els['units-seg'].children[2].events.click(); els['rates-reset'].events.click();
 assert.equal(location.search.includes('rates='),false);assert.match(all(els.ledger),/× \$1,200\/hr = \$214/);
 els['rates-form'].events.submit({preventDefault(){}}); assert.equal(els['rates-form'].hidden,true);assert.equal(els['rates-change'].hidden,false);

 // a margin and a trim target: the dollar line says the contribution beside the losses, never added; the arithmetic's trim line follows the target
 els['rates-change'].events.click(); const fields=els['rates-fields'].children.map(f=>f.children[1]);
 fields[2].value='40'; fields[2].events.input(); fields[3].value='3.1'; fields[3].events.input();   // 3% is the owner's default now (issue #101)
 assert.equal(location.search,'?measure=overview&rates=margin:40,trim:3.1');
 const m40=Money.reprice('get_shift_dollars',golden.input,Money.effective(cfg,{margin_usd_msf:40,trim_target_pct:3.1}),cfg);
 const lineNow=()=>textOf(els.messages.children.find(e=>/^message\b/.test(e.className)).children.find(e=>e.className==='dollar-line').children[0]);
 assert.ok(lineNow().endsWith('contribution '+Money.money(m40.total_contribution_usd)+' at $40/MSF, not added'),lineNow());
 assert.ok(all(els.money).includes('Side trim over the 3.1% target: '+Money.money(S(m40.rows.find(r=>r.key==='trim'&&!r.apart)))),'the trim lever names the target in force, and its dollars at it');
 assert.equal(m40.rows.find(r=>r.key==='trim'&&!r.apart).usd,0,'the shift\'s 3.05% is inside a 3.1% target: $0 above standard (over the owner\'s 3%, above)');
 els['rates-reset'].events.click(); assert.ok(!/contribution/.test(lineNow()),lineNow());

 // all three shifts (tests/ui_fixtures/money_day.json, the server's answer on corrupt data): the card reads the day's own
 // get_day_dollars, so the total, its $/yr, the chips and the arithmetic are the server's figures, not sums made here;
 // the incomplete shift 2 is not added in, and the line and the arithmetic say why
 const asShift=(n,extra={})=>({...golden.input,shift:n,...extra});
 const threeAnswer=JSON.parse(fs.readFileSync('tests/ui_fixtures/money_day.json','utf8')), dayTotal=threeAnswer.trace.find(e=>e.tool==='get_day_dollars').data;
 const before3=fetched.length;
 vm.runInContext(`thread.push({id:++seq,question:'q3',title:'All shifts',scope:{day:'2026-09-14',period:'day',shift:2,scope:'day'},answered:null,mode:'offline',report:false,corrupt:true,epoch:sessionEpoch,state:'done',t0:0,ms:5,result:${JSON.stringify(threeAnswer)},url:'/corr/1/day/2026-09-14?measure=dollars&corrupt=1',revealed:true});openId=seq;renderCard();`,ctx);
 assert.equal(fetched.length,before3,'an answer with its own get_day_dollars asks for no money answer');
 const three=els.messages.children.find(e=>/^message\b/.test(e.className)).children.find(e=>e.className==='dollar-line');
 assert.match(textOf(three.children[0]),/^Shift 2: data incomplete, not counted in these dollars/);
 assert.deepEqual(textOf(three.children[1]).split(' · ').slice(0,2),[`≈ ${Money.money(S(dayTotal,'total_usd'))} above standard this day`,`${Money.short(dayTotal.ptd_usd_per_year)}/yr at this period's rate (${dayTotal.ptd_label}, all shifts)`]);
 assert.deepEqual(three.children[2].children.map(c=>textOf(c)),dayTotal.buckets.filter(b=>Money.money(S(b))!=='$0').map(b=>`${b.bucket} ${Money.money(S(b))}`),'the chips are the server\'s buckets');
 assert.match(textOf(els.money.children[0].children[0]),/^Where the money went · Shifts 1 and 3 · /);
 const ledger3=all(els.ledger);
 assert.match(ledger3,/Shift 2: data incomplete, not counted/);
 assert.ok(ledger3.includes(`${Money.fmt(dayTotal.area_sqft,0)} sq ft of side trim, shear and dry end above their targets = ${Money.fmt(dayTotal.area_msf,1)} MSF`),ledger3);
 assert.ok(ledger3.includes(`${Money.fmt(dayTotal.machine_minutes,1)} min (downtime over its bands ${Money.fmt(dayTotal.stop_minutes,1)} · speed under the grade baseline ${Money.fmt(dayTotal.speed_minutes,1)} · waste run time ${Money.fmt(dayTotal.waste_run_minutes,1)}) = ${Money.fmt(dayTotal.msf_not_made,1)} MSF not made`),ledger3);
 assert.ok(ledger3.includes(`At standard ${Money.money(S(dayTotal,'at_standard_usd'))} inside the bands this day`),ledger3);
 // each counted shift's own dollars are its get_shift_dollars step, and they add to the day's (issue #164), re-priced with the day at a rate edit
 const shiftStep=n=>threeAnswer.trace.find(e=>e.tool==='get_shift_dollars'&&e.data.shift===n).data;
 assert.ok(ledger3.includes(`(shift 1 ${Money.money(S(shiftStep(1),'total_usd'))} + shift 3 ${Money.money(S(shiftStep(3),'total_usd'))})`),ledger3);
 assert.ok(Math.abs(shiftStep(1).total_usd+shiftStep(3).total_usd-dayTotal.total_usd)<=0.02,'the shifts add to the day');
 assert.equal(S(shiftStep(1),'total_usd')+S(shiftStep(3),'total_usd'),S(dayTotal,'total_usd'),'and their printed whole dollars add to the day\'s printed figure (PR #168)');
 els['rates-change'].events.click(); { const pf=els['rates-fields'].children.map(f=>f.children[1]); pf[0].value='60'; pf[0].events.input(); }
 const at60=Money.effective(cfg,{paper_usd_msf:60}), usd60=n=>Money.money(S(Money.reprice('get_shift_dollars',shiftStep(n),at60,cfg),'total_usd'));
 const ledger60=all(els.ledger), day60=Money.reprice('get_day_dollars',dayTotal,at60,cfg);
 assert.ok(ledger60.includes(`(shift 1 ${usd60(1)} + shift 3 ${usd60(3)})`),ledger60);
 assert.notEqual(usd60(1),Money.money(S(shiftStep(1),'total_usd')));
 assert.ok(ledger60.includes(`= ${Money.money(S(day60,'total_usd'))} above standard this day (shift 1 ${usd60(1)} + shift 3 ${usd60(3)}) · ${Money.money(day60.ptd_usd_per_year)}/yr at this period's rate`),ledger60);
 assert.ok(addsUp(els.messages.children.filter(e=>/^message\b/.test(e.className)).map(e=>e.children.find(c=>c.className==='dollar-line')).filter(Boolean).pop(),els.ledger,'the day card at $60/MSF').shifts,'the day card adds its shifts');
 els['rates-reset'].events.click();
 // one shift on incomplete data: the dollars are shown as the observed records only
 const partial={...money,trace:[{...money.trace[0],data:asShift(2,{coverage:'partial',excluded_records:[{record_id:'X',error:'bad trim'}]})}]};
 vm.runInContext(`thread.push({id:++seq,question:'qp',title:'Partial',scope:{day:'2026-09-14',period:'day',shift:2,scope:'shift'},answered:null,mode:'offline',report:false,corrupt:true,epoch:sessionEpoch,state:'done',t0:0,ms:5,result:${JSON.stringify(partial)},url:'/corr/1/day/2026-09-14/shift/2?measure=dollars&corrupt=1',revealed:true});openId=seq;renderCard();`,ctx);
 assert.match(textOf(els.messages.children.find(e=>/^message\b/.test(e.className)).children.find(e=>e.className==='dollar-line').children[0]),/^Incomplete data: 1 excluded record\. These dollars are the observed records only/);

 // a window: the levers of the week, its dollar line, the panel ranked by $/yr and the trim line of the levers
 const week=JSON.parse(fs.readFileSync('tests/ui_fixtures/money_week.json','utf8')), levers=week.trace[0].data;
 vm.runInContext(`thread.push({id:++seq,question:'Where is the money?',title:'Where is the money?',scope:{day:'2026-09-14',period:'week',shift:2,scope:'shift'},answered:null,mode:'offline',report:false,corrupt:false,epoch:sessionEpoch,state:'done',t0:0,ms:5,result:${JSON.stringify(week)},url:${JSON.stringify(week.url)},revealed:true});openId=seq;renderCard();`,ctx);
 const wline=els.messages.children.find(e=>/^message\b/.test(e.className)).children.find(e=>e.className==='dollar-line');
 assert.equal(textOf(wline.children[0]),`≈ ${Money.money(S(levers,'total_usd'))} above standard this week · ${Money.short(levers.total_usd_per_year)}/yr at this period's rate (shift 2's own) · ${Money.money(S(levers,'all_in_usd'))} all recorded, ${Money.money(S(levers,'at_standard_usd'))} of it at standard`);   // shift 2's week: its own period to date (PR #168, item 3)
 assert.ok(all(els.ledger).includes(`/yr at this period's rate (${levers.ptd_label}, shift 2's own: period-to-date dollars per production day`),all(els.ledger));
 assert.equal(els.charts.children.length,0,'the money tool\'s own chart is the panel');
 addsUp(wline,els.ledger,'the week card');
 // the same week for all shifts names no shift beside its yearly figure
 const week2={...week,trace:[{...week.trace[0],data:{...levers,shift:null,ptd_scope:'all shifts'}}]};
 vm.runInContext(`thread.push({id:++seq,question:'Where is the money?',title:'Where is the money?',scope:{day:'2026-09-14',period:'week',shift:2,scope:'shift'},answered:null,mode:'offline',report:false,corrupt:false,epoch:sessionEpoch,state:'done',t0:0,ms:5,result:${JSON.stringify(week2)},url:${JSON.stringify(week.url)},revealed:true});openId=seq;renderCard();`,ctx);
 const w2line=els.messages.children.find(e=>/^message\b/.test(e.className)).children.find(e=>e.className==='dollar-line');
 assert.ok(textOf(w2line.children[0]).includes(`/yr at this period's rate · `)&&!all(els.ledger).includes("'s own"),textOf(w2line.children[0]));
 vm.runInContext(`thread.push({id:++seq,question:'Where is the money?',title:'Where is the money?',scope:{day:'2026-09-14',period:'week',shift:2,scope:'shift'},answered:null,mode:'offline',report:false,corrupt:false,epoch:sessionEpoch,state:'done',t0:0,ms:5,result:${JSON.stringify(week)},url:${JSON.stringify(week.url)},revealed:true});openId=seq;renderCard();`,ctx);
 const wvals=walk(els.money.children[0]).filter(e=>/\bval\b/.test(e.class||'')).map(e=>e.textContent);
 assert.deepEqual(wvals.slice(0,2),levers.rows.slice(0,2).map(r=>`${Money.money(S(r))} · ${Money.short(r.usd_per_year)}/yr`));   // the levers by this week's dollars, each with its period-to-date rate a year
 // the owner's 3% trim target (issue #101): the shifts over it make the week's trim lever at the post's rates
 const atThree=levers.rows.find(r=>r.key==='trim'&&!r.apart);
 assert.ok(atThree.usd>0&&all(els.messages).includes(`Side trim over the 3% target: ${Money.money(S(atThree))} · ${Money.money(atThree.usd_per_year)} a year at this period's rate`),'the trim lever in the prose names the target and its dollars');
 // the prose of the money answer re-prices with its levers re-ranked, as the server would write it at those rates
 els['rates-change'].events.click(); const wf=els['rates-fields'].children.map(f=>f.children[1]); wf[3].value='3.25'; wf[3].events.input();
 const lever=Money.reprice('get_opportunities',levers,Money.effective(cfg,{trim_target_pct:3.25}),cfg).rows.find(r=>r.key==='trim'&&!r.apart);
 assert.ok(lever.usd<atThree.usd&&all(els.money).includes('Side trim over the 3.25% target: '+Money.money(S(lever))),'the panel\'s trim lever at the new target');   // the shifts over 3.25% (issue #100's records)
 assert.ok(all(els.messages).includes(`Side trim over the 3.25% target: ${Money.money(S(lever))} · ${Money.money(lever.usd_per_year)} a year at this period's rate`),'the trim lever in the prose names the new target and its dollars');
 els['rates-reset'].events.click();

 // issue #101: the two lenses on the month's levers (tests/ui_fixtures/money_<lens>.json, the server's answers). A rate
 // changed on each card re-ranks it as the server ranks it at those rates (tests/test_money_ui.py holds every figure and
 // line to the server's own): under the supervisor lens the schedule-driven levers stay after the ranked controllable
 // ones with no rank, however large; under the ownership lens all of side trim stays first, however small.
 // At $1/MSF paper and $5,000/hr machine time three downtime levers move into the supervisor's five beside the headline
 // (across its label), planned maintenance outweighs most ranked levers, and side trim is smaller than four others.
 for(const [lens,changes,over] of [['supervisor',[[0,'1'],[1,'5000']],{paper_usd_msf:1,machine_usd_hour:5000}],['ownership',[[0,'1'],[1,'5000']],{paper_usd_msf:1,machine_usd_hour:5000}]]){
  const lensed=JSON.parse(fs.readFileSync(`tests/ui_fixtures/money_${lens}.json`,'utf8')), data=lensed.trace.find(e=>e.tool==='get_opportunities').data;
  vm.runInContext(`thread.push({id:++seq,question:'q-${lens}',title:'${lens}',scope:{day:'2026-09-14',period:'month',shift:2,scope:'day'},answered:null,mode:'offline',report:false,corrupt:false,epoch:sessionEpoch,state:'done',t0:0,ms:5,result:${JSON.stringify(lensed)},url:${JSON.stringify(lensed.url)},revealed:true});openId=seq;renderCard();`,ctx);
  els['rates-change'].events.click(); const lf=els['rates-fields'].children.map(f=>f.children[1]);
  for(const [i,v] of changes){ lf[i].value=v; lf[i].events.input(); }
  const now=Money.reprice('get_opportunities',data,Money.effective(cfg,over),cfg), rows=now.rows, prose=all(els.messages);
  assert.equal(addsUp(els.messages.children.filter(e=>/^message\b/.test(e.className)).pop().children.find(c=>c.className==='dollar-line'),els.ledger,`the ${lens} lens at new rates`).owner,lens==='ownership');
  const allBars=walk(els.money.children[0]).find(e=>e.tag==='button'&&/^All \d+$/.test(e.textContent)); if(allBars)allBars.events.click();
  const bars=walk(els.money.children[0]).filter(e=>e.class==='lbl').map(e=>e.textContent), opens=(bar,lever)=>lever.startsWith(bar.replace(/…$/,''));
  if(lens==='supervisor'){
   // the ledger (issue #164): the controllable levers ranked by dollars; side trim (schedule-driven) and the rows shown apart after them, unranked
   const mine=rows.filter(r=>r.control==='controllable'&&!r.apart), rest=rows.filter(r=>!mine.includes(r));
   assert.deepEqual(rows,[...mine,...rest],'the controllable levers first, then the rest');
   assert.deepEqual(mine.map(r=>r.rank),mine.map((_,i)=>i+1)); assert.ok(rest.length&&rest.every(r=>r.rank===null),'nothing after them carries a rank');
   assert.ok(mine.every((r,i)=>!i||S(mine[i-1])>=S(r)),'the controllable levers by dollars above standard');
   const pm=rest.find(r=>r.apart==='schedule-driven');
   assert.ok(pm&&pm.usd>mine[mine.length-1].usd,'planned maintenance larger than a ranked lever stays after it, apart: the lens, not the dollars');
   assert.equal(now.controllable_usd_per_year,Money.round(mine.reduce((s,r)=>s+r.usd_per_year,0),0));
   assert.ok(prose.includes(`${Money.money(S(now,'controllable_usd'))} in controllable levers above standard across ${mine.length} levers`),'the headline at the new rates');
   assert.ok(prose.includes(`1. ${mine[0].lever}: ${Money.money(S(mine[0]))} · ${Money.money(mine[0].usd_per_year)} a year at this period's rate`),'the first ranked lever at the new rates');
   const at=mine.map(r=>prose.indexOf(`${r.rank}. ${r.lever}: ${Money.money(S(r))} · ${Money.money(r.usd_per_year)} a year`));
   assert.ok(at.every((x,i)=>x>=0&&(!i||at[i-1]<x)),'every controllable lever, numbered and in rank order, across the label');
   for(const r of rest){ assert.ok(prose.includes(`${r.lever}: ${Money.money(S(r))}`),r.lever); assert.ok(!new RegExp(`\\d+\\. ${r.lever.replace(/[()]/g,'\\$&')}`).test(prose),`${r.lever} is listed unranked`); }
   assert.ok(bars.slice(-rest.length).every((bar,i)=>opens(bar,rest[i].lever)),'the panel puts the rest last, in the lens\'s order: '+bars.join(' | '));
   // every lever line links to its own lever's rows at these rates, wherever the re-ranking put it (#151 review): the
   // server's receipt for the line that sat in that place opens another lever's rows
   const served=lensed.trace.find(e=>e.tool==='get_opportunities'), shown=vm.runInContext('viewOf(thread.find(r=>r.id===openId)).sections',ctx);
   let linked=0, elsewhere=0;
   for(const li of walk(els.messages).filter(e=>e.tag==='li'&&(e.children||[]).some(c=>c.className==='rows-link'))){
    const text=li.children.map(textOf).join(''), j=data.rows.findIndex(r=>text.replace(/^\d+\. /,'').startsWith(r.lever+':')); if(j<0)continue;
    const href=li.children.find(c=>c.className==='rows-link').href; assert.equal(href,served.source.rows.row[j],`${text.slice(0,70)}: its own lever's rows`); linked++;
    const at=shown.findIndex(x=>x.startsWith('- ')&&x.slice(2).replace(/\*\*([^*]+)\*\*/g,'$1')===text);
    if(at>=0&&lensed.receipts[at]&&lensed.receipts[at].url!==href)elsewhere++;
   }
   assert.equal(linked,data.rows.length,'every lever line has its rows link');
   assert.ok(elsewhere>=2,`the re-ranked lines that a receipt by position would send to another lever's rows: ${elsewhere}`);   // two of the ledger's levers trade places at these rates (issue #164; three of the old levers did)
  }else{
   assert.equal(rows[0].lever,'Side trim (all recorded)'); assert.equal(rows[0].rank,1);
   assert.ok(rows[0].usd<rows[1].usd,'side trim is no longer the largest at these rates, and stays first');
   // the rest by dollars, the dry-end kinds as one group (the tag scrap, the owner on PR #111) with no rank of their own
   const dry=rows.filter(r=>r.group==='dry_end'), first=rows.indexOf(dry[0]), sum=Money.round(dry.reduce((s,r)=>s+r.usd,0),2);
   assert.ok(dry.length===5&&rows.slice(first,first+5).every(r=>r.group==='dry_end')&&dry.every(r=>r.rank===null),'the dry-end kinds together, unranked');   // the taxonomy's five dry-end families (issue #100)
   assert.ok(dry.every((r,i)=>!i||S(dry[i-1])>=S(r)),'the kinds by dollars beneath the subtotal');
   assert.equal(now.dry_end_usd,sum); assert.equal(now.dry_end_rank,first+1);
   assert.equal(Money.round(now.dry_end_at_standard_usd+now.dry_end_above_standard_usd,2),now.dry_end_usd,'the subtotal split at its band (issue #164)');
   const sizes=[...rows.slice(1,first).map(r=>S(r)),S(now,'dry_end_usd'),...rows.slice(first+5).map(r=>S(r))];
   assert.ok(sizes.every((v,i)=>!i||sizes[i-1]>=v),'the groups by dollars: '+sizes.join(', '));
   assert.ok(prose.includes(`Side trim costs ${Money.money(S(rows[0]))} · ${Money.money(S(rows[0],'at_standard_usd'))} at standard and ${Money.money(S(rows[0],'above_standard_usd'))} above standard, ${rows[0].over_records}`),'the headline is side trim at the new rates, split at its band');
   const sub=prose.indexOf(`${now.dry_end_rank}. Dry-end waste (tag scrap), the 5 kinds below: ${Money.money(S(now,'dry_end_usd'))} · ${Money.money(S(now,'dry_end_at_standard_usd'))} at standard, ${Money.money(S(now,'dry_end_above_standard_usd'))} above standard`);
   const kinds=dry.map(r=>prose.indexOf(`${r.lever}: ${Money.money(S(r))} · ${Money.money(r.usd_per_year)} a year`));
   assert.ok(sub>=0&&kinds.every((x,i)=>x>(i?kinds[i-1]:sub)),'the subtotal at the new rates, each kind beneath it in order');
   assert.ok(!/\d+\. Dry-end: /.test(prose),'the kinds are not numbered on their own');
   assert.ok(opens(bars[0],rows[0].lever),'the panel puts side trim first: '+bars.join(' | '));
   // a rate that moves a group past the tag scrap: the subtotal line moves with its kinds and every line is renumbered
   const moved=JSON.parse(JSON.stringify(data)), unexplained=moved.rows.find(r=>r.lever.startsWith('Unexplained'));
   unexplained.price_terms.quantity=3e6;   // a remainder larger than all the dry-end waste, so at paper-heavy rates it ranks second
   const at=moved.display_terms.fields.indexOf('unexplained');   // its whole dollars are its cells' (cost_model.whole_dollars, PR #168)
   for(const row of moved.display_terms.cells)row[at]=3e6/moved.display_terms.cells.length;
   const heavy=Money.effective(cfg,{paper_usd_msf:100,machine_usd_hour:1}), after=Money.reprice('get_opportunities',moved,heavy,cfg);
   const step={tool:'get_opportunities',before:moved,after}, q=lensed.trace.findIndex(e=>e.tool==='get_opportunities');
   const lines=Money.repriceSections(lensed.sections,lensed.trace.map((e,i)=>i===q?step:null),heavy,cfg);
   const u=lines.findIndex(l=>l.startsWith('- 2. Unexplained')), d=lines.findIndex(l=>l.startsWith('- 3. Dry-end waste (tag scrap)'));
   assert.ok(u>=0&&d===u+1,'the remainder is second, the tag scrap third: '+lines.join(' | '));
   assert.ok(lines.slice(d+1,d+6).every(l=>l.startsWith('- Dry-end: ')),'its five kinds beneath it');
   assert.ok(lines[d+6].startsWith('- 4. Shear chops'),'then shear, fourth');
  }
  els['rates-reset'].events.click();
 }

 // the owner's ruling on PR #111 (tests/ui_fixtures/money_apart.json, Thursday's first shift): planned maintenance is on the
 // money card with its dollars, apart from the ranked losses; the line states the recorded losses and the all-in total, the
 // bar of the gap apart comes last, and a rate re-prices both totals without ranking the gap apart
 {
  const apart=JSON.parse(fs.readFileSync('tests/ui_fixtures/money_apart.json','utf8')), d=apart.trace.find(e=>e.tool==='get_shift_dollars').data;
  vm.runInContext(`thread.push({id:++seq,question:'q-apart',title:'apart',scope:{day:'2026-09-17',period:'day',shift:1,scope:'shift'},answered:null,mode:'offline',report:false,corrupt:false,epoch:sessionEpoch,state:'done',t0:0,ms:5,result:${JSON.stringify(apart)},url:${JSON.stringify(apart.url)},revealed:true});openId=seq;renderCard();`,ctx);
  const card=()=>els.messages.children.filter(e=>/^message\b/.test(e.className)).pop(), lineOf=()=>card().children.find(e=>e.className==='dollar-line');
  const pm=d.rows.find(r=>r.apart==='schedule-driven');
  assert.ok(pm&&pm.rank===null&&d.all_in_usd>d.total_usd,'planned maintenance apart, outside the total above standard');
  assert.equal(textOf(lineOf().children[0]),`≈ ${Money.money(S(d,'total_usd'))} above standard this shift · ${Money.short(d.ptd_usd_per_year)}/yr at this period's rate (${d.ptd_label}, all shifts) · ${Money.money(S(d,'all_in_usd'))} all recorded, ${Money.money(S(d,'at_standard_usd'))} of it at standard`);
  const bars=()=>walk(els.money.children[0]).filter(e=>e.class==='lbl').map(e=>e.textContent);
  const allBars=walk(els.money.children[0]).find(e=>e.tag==='button'&&/^All \d+$/.test(e.textContent)); if(allBars)allBars.events.click();
  const pmBar=bars().findIndex(b=>b.startsWith('Downtime: Planned')), leverBars=d.rows.filter(r=>!r.apart).map(r=>bars().findIndex(b=>r.lever.startsWith(b.replace(/…$/,''))));
  assert.ok(pmBar>Math.max(...leverBars),'the planned maintenance bar comes after every lever: '+bars().join(' | '));
  els['rates-change'].events.click(); const af=els['rates-fields'].children.map(f=>f.children[1]); af[1].value='5000'; af[1].events.input();
  const now=Money.reprice('get_shift_dollars',d,Money.effective(cfg,{machine_usd_hour:5000}),cfg), prose=all(els.messages);
  addsUp(lineOf(),els.ledger,'the planned maintenance card at $5,000/hr');
  const pmNow=now.rows.find(r=>r.apart==='schedule-driven');
  assert.ok(pmNow.rank===null&&now.rows.slice(0,now.rows.indexOf(pmNow)).every(r=>!r.apart||r.apart==='at-standard'),'at $5,000/hr planned maintenance is still apart, after every lever');
  assert.ok(pmNow.usd>now.rows[0].usd,'it now outweighs the first lever, and still has no rank');
  assert.equal(now.total_usd,Money.round(now.rows.filter(r=>!r.apart).reduce((s,r)=>s+r.usd,0),2));
  assert.ok(prose.includes(`${Money.money(S(now,'total_usd'))} above standard this shift · part of ${Money.money(S(now,'ptd_usd'))} above standard in ${d.ptd_label}, all shifts, ${d.ptd_days} production days · ${Money.money(now.ptd_usd_per_year)} a year at this period's rate`),'the headline at the new rates');
  assert.ok(prose.includes(`Downtime: Planned maintenance (scheduled): ${Money.money(S(pmNow))}`)&&!/\d+\. Downtime: Planned maintenance/.test(prose),'listed apart, unnumbered, as its reason and its kind (owner ruling (c) on PR #123)');
  assert.ok(prose.includes(`Everything recorded and priced: ${Money.money(S(now,'all_in_usd'))}`),'everything recorded at the new rates');
  // issue #135 on the ledger: side trim's lever stays ranked, tagged schedule-driven from its row's control (targets.json's trim
  // band lever); at $5,000/hr it is re-priced and keeps the tag on its line and on its bar, and still counts in the total
  const trimNow=now.rows.find(r=>r.key==='trim'&&!r.apart);
  assert.ok(trimNow.control==='schedule-driven'&&typeof trimNow.rank==='number','side trim keeps its control and its rank');
  assert.ok(prose.includes(`${trimNow.rank}. ${trimNow.lever}: ${Money.money(S(trimNow))} · ${trimNow.records} · schedule-driven · owner role: `),'the ranked trim line keeps the tag at the new rates');
  const q=apart.trace.findIndex(e=>e.tool==='get_shift_dollars'), lines=Money.repriceSections(apart.sections,apart.trace.map((e,i)=>i===q?{tool:e.tool,before:d,after:now}:null),Money.effective(cfg,{machine_usd_hour:5000}),cfg);
  assert.deepEqual(lines.filter(l=>/ · schedule-driven · owner role: /.test(l)).map(l=>l.slice(0,l.indexOf(':'))),[`- ${trimNow.rank}. Side trim over the 3% target`],'only the trim line is tagged, ranked: '+lines.join(' | '));
  const trimBar=walk(els.money.children[0]).find(e=>/\bval\b/.test(e.class||'')&&/^Side trim over the 3% target: /.test(e['aria-label']||''));
  assert.ok(trimBar&&/ · schedule-driven\. /.test(trimBar['aria-label']),'the trim bar says schedule-driven: '+(trimBar&&trimBar['aria-label']));
  { const again=walk(els.money.children[0]).find(e=>e.tag==='button'&&/^All \d+$/.test(e.textContent)); if(again)again.events.click(); }   // the panel drawn again at the new rates shows its top eight
  assert.ok(bars().findIndex(b=>b.startsWith('Side trim over'))>=0&&bars().findIndex(b=>b.startsWith('Side trim over'))<bars().findIndex(b=>b.startsWith('Downtime: Planned')),'and stays among the levers, before the rows apart: '+bars().join(' | '));
  els['rates-reset'].events.click();
 }

 // the analyst prices at the card's rates, and its interpretation is never rewritten: at other rates it says which it was written at
 vm.runInContext("config.live_modes=['anthropic'];",ctx);
 const posts=[]; const narr={kind:'finding',text:'Order change cost 127.33 this shift.',citations:['Shift 2, usd, r:2, row 0']};
 ctx.fetch=async(path,init)=>{ if(path==='/api/ask'){ posts.push(JSON.parse(init.body)); const result={...JSON.parse(JSON.stringify(whySlow)),mode:'anthropic analyst',narrative:[narr],narrative_status:'available',usage:{tool_calls:6,model_calls:2,cost_usd:0.001},session_id:'s',run_id:'r'};
   return {ok:true,status:200,text:async()=>JSON.stringify({type:'start'})+'\n'+JSON.stringify({type:'done',result})+'\n'}; } return fetch31(path,init); };
 els['rates-change'].events.click(); const af=els['rates-fields'].children.map(f=>f.children[1]); af[0].value='70'; af[0].events.input();
 await vm.runInContext("ask('Why was this shift slow?',{mode:'anthropic',title:'analyst'})",ctx); await tick(); await tick();
 assert.equal(posts.length,1); assert.equal(posts[0].rates,'paper:70');
 af[0].value='80'; af[0].events.input();
 const card=all(els.messages);
 assert.ok(card.includes('Order change cost 127.33 this shift.'),'the model\'s words are as written');
 assert.match(card,/Written at the rates it was asked at \(paper \$70\/MSF \(yours\)/);
 els['rates-reset'].events.click();

 // an analyst's answer about another day and shift than the rail's (#105): an analyst's card has no address of its own,
 // so its money is read off its own queries' production_day and shift, never the rail's 14 September shift 2 (the #31b review)
 {
  const other=JSON.parse(JSON.stringify(whySlow));
  for(const e of other.trace)if(e.data&&typeof e.data.production_day==='string'){ e.data.production_day='2026-09-30'; e.data.shift=1; }
  Object.assign(other,{production_day:'2026-09-30',selected_shifts:[1],mode:'anthropic analyst',narrative:[],narrative_status:'available',usage:{tool_calls:4,model_calls:2,cost_usd:0.001},session_id:'s2',run_id:'r2',
   context:{...other.context,production_day:'2026-09-14',shift:2,scope:'shift'}});   // a stale context: the queries decide
  delete other.url;
  ctx.fetch=async(path,init)=>{ if(path==='/api/ask')return {ok:true,status:200,text:async()=>JSON.stringify({type:'start'})+'\n'+JSON.stringify({type:'done',result:other})+'\n'}; return fetch31(path,init); };
  const from=fetched.length;
  await vm.runInContext("ask('Why was shift 1 slow on 30 September?',{mode:'anthropic',title:'analyst elsewhere'})",ctx); await tick(); await tick(); await tick();
  const rec=vm.runInContext("thread.find(r=>r.title==='analyst elsewhere'||r.question==='Why was shift 1 slow on 30 September?'&&r.mode==='anthropic')",ctx);
  assert.ok(rec&&rec.result&&!rec.url,'the analyst card has no address of its own');
  assert.equal(vm.runInContext("companionUrl(thread.find(r=>r.result&&r.result.run_id==='r2'))",ctx),'/corr/1/day/2026-09-30/shift/1.json?measure=dollars');
  assert.ok(fetched.slice(from).includes('/corr/1/day/2026-09-30/shift/1.json?measure=dollars'),'its money is asked for the answer\'s day and shift: '+fetched.slice(from).join(', '));
  // an analyst plan over all three shifts of a day: the day's money, all shifts
  const three=JSON.parse(JSON.stringify(other)); three.trace=[1,2,3].map(n=>({...JSON.parse(JSON.stringify(other.trace[0])),result_id:'k:'+n,data:{...other.trace[0].data,shift:n}})); three.run_id='r3';
  vm.runInContext(`thread.push({id:++seq,question:'qa3',title:'analyst three',scope:{day:'2026-09-14',period:'day',shift:2,scope:'shift'},answered:null,mode:'anthropic',report:false,corrupt:false,epoch:sessionEpoch,state:'done',t0:0,ms:5,result:${JSON.stringify(three)},revealed:true});`,ctx);
  assert.equal(vm.runInContext("companionUrl(thread[thread.length-1])",ctx),'/corr/1/day/2026-09-30.json?measure=dollars');
  // and over two of the three: those two shifts' money (shifts=), never the whole day's
  const two=JSON.parse(JSON.stringify(three)); two.trace=two.trace.filter(e=>e.data.shift!==2); two.run_id='r4';
  vm.runInContext(`thread.push({id:++seq,question:'qa2',title:'analyst two',scope:{day:'2026-09-14',period:'day',shift:2,scope:'shift'},answered:null,mode:'anthropic',report:false,corrupt:false,epoch:sessionEpoch,state:'done',t0:0,ms:5,result:${JSON.stringify(two)},revealed:true});`,ctx);
  assert.equal(vm.runInContext("companionUrl(thread[thread.length-1])",ctx),'/corr/1/day/2026-09-30.json?measure=dollars&shifts=1,3');
  ctx.fetch=fetch31;
 }

 // under INVESTIGATOR_RATES, clearing your rates goes back to the server's: the button says so (Codex on #109)
 vm.runInContext("config.cost_model=JSON.parse(JSON.stringify(config.cost_model));config.cost_model.rates[0].value=61;config.cost_model.rates[0].source='server';renderRates()",ctx);
 assert.equal(els['rates-reset'].textContent,"Reset to this server's rates");
 vm.runInContext("config.cost_model.rates[0].value=55;config.cost_model.rates[0].source='post';renderRates()",ctx);
 // the report's address keeps the rates; a link the server refuses is asked as it is, never rewritten to the defaults
 const out=vm.runInContext("withRates('/corr/1/week/2026-09-14/shift/2?measure=report&corrupt=1')",ctx); assert.equal(out,'/corr/1/week/2026-09-14/shift/2?measure=report&corrupt=1');
 af[1].value='1500'; af[1].events.input();
 assert.equal(vm.runInContext("withRates('/corr/1/week/2026-09-14/shift/2?measure=report&corrupt=1&after=/corr/1/week/2026-09-14/shift/2?measure=kpis')",ctx),'/corr/1/week/2026-09-14/shift/2?measure=report&rates=hour:1500&corrupt=1&after=/corr/1/week/2026-09-14/shift/2?measure=kpis');
 assert.equal(vm.runInContext("ratesOk('/corr/1/day/2026-09-14/shift/2?measure=dollars&rates=paper:5.555')",ctx),false);
 els['rates-reset'].events.click();
 // the money request goes out after the first paint: with a frame scheduler, the answer's card is drawn (dollar line
 // pending) before any money request, which waits for the next two frames
 {
  const els2=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element(m[1])]));
  Object.assign(els2.day,{value:'2026-09-14'});els2.period.value='day';els2.shift.value='2';els2.scope.value='shift';els2.mode.value='offline';els2.corrupt.checked=false;
  const frames=[], seen=[], loc={pathname:'/corr/1/day/2026-09-14/shift/2',search:''};
  const doc2={getElementById:id=>{assert.ok(els2[id],`Unknown control ${id}`);return els2[id];},createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),querySelectorAll:()=>[],addEventListener(){}};
  const ctx2={document:doc2,fetch:async(path,init)=>{seen.push(path);return fetch31(path,init);},window:{history:{pushState(){},replaceState(){}},location:loc,addEventListener(){}},location:loc,console,setTimeout,URL,URLSearchParams,Blob,AbortController,
   requestAnimationFrame:f=>frames.push(f),matchMedia:q=>({matches:q==='(prefers-reduced-motion: reduce)'})};
  vm.createContext(ctx2);for(const f of ['trail.js','money.js','resolved.js','app.js'])vm.runInContext(fs.readFileSync('src/investigator/web/'+f,'utf8'),ctx2);
  for(let i=0;i<20&&!seen.includes('/api/config');i++)await tick(); await tick();await tick();
  const runFrames=async()=>{ for(let n=0;n<4;n++){ const due=frames.splice(0); for(const f of due)f(); await tick(); } };
  await runFrames();
  const before=seen.length; await vm.runInContext("ask('Why was this shift slow?',{mode:'offline'})",ctx2); await tick();
  assert.deepEqual(seen.slice(before),['/q?day=2026-09-14&shift=2&scope=shift&period=day&q=Why+was+this+shift+slow%3F'],'only the answer before the paint');
  const pending=els2.messages.children.find(e=>/^message\b/.test(e.className)).children.find(e=>e.className==='dollar-line');
  assert.equal(textOf(pending),'Pricing this card at your rates…');
  await runFrames(); await tick();
  assert.deepEqual(seen.slice(before),['/q?day=2026-09-14&shift=2&scope=shift&period=day&q=Why+was+this+shift+slow%3F','/corr/1/day/2026-09-14/shift/2.json?measure=dollars'],'the money answer after the frames');
 }
 console.log('UI issue-31b checks passed: money.js gives the golden client figures with Python rounding, the dollar line under the headline with a chip per bucket, the opportunities bars and table, the arithmetic and its rates with the two speeds named apart, each window\'s own dollars on the loss tiles and never a year, priced charts in dollars, one money fetch per scope, a rate edit re-prices every card (prose included) with no request and rides in the address and the next questions, minutes and % relabel, reset, a margin and a trim target, all three shifts with an incomplete one and the shifts adding to the day, the levers of a window re-priced and re-ranked in the prose, the planned maintenance card with its rows apart, the analyst priced at the rates of its card and never rewritten, the report address keeping the rates, the money request only after the first paint.');
})().catch(error=>{console.error(error);process.exit(1);});

// ---- issue #125: the question log and feedback on a card. With config.question_log on (the hosted demo), the GET of an
// asked question carries a random line id and the tab's random session id and nothing else, an analyst round asked from
// a card reuses that card's line id, every answered card offers a thumbs up or down once, a thumbs down asks for an
// optional comment, and the footer says the questions are logged. Off (the loopback workbench), none of it is sent or shown.
(async()=>{
 const tick=()=>new Promise(r=>setTimeout(r,0));
 const textOf=e=>typeof e==='string'?e:(e.children&&e.children.length?e.children.map(textOf).join(''):(e.textContent||''));
 const page=async questionLog=>{
  const els=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element(m[1])]));
  Object.assign(els.day,{value:'2026-09-14'});els.period.value='day';els.shift.value='2';els.scope.value='shift';els.mode.value='offline';els.corrupt.checked=false;
  const sent=[], store=new Map(), loc={pathname:'/',search:''};
  const answer=url=>({run_id:'r',production_day:'2026-09-14',selected_shifts:[2],mode:'offline',status:'complete',url,sections:['Shift 2: 600.0 ft/min.'],context:{history:[]},usage:{tool_calls:1,model_calls:0},trace:[],tables:[],charts:[],report_markdown:'# x'});
  const doc={getElementById:id=>{assert.ok(els[id],`Unknown control ${id}`);return els[id];},createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),querySelectorAll:()=>[],addEventListener(){}};
  const fetchStub=async(path,init={})=>{ sent.push({path,method:init.method||'GET',headers:{...(init.headers||{})},body:init.body?JSON.parse(init.body):null});
   if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'t',machine:'1',days:['2026-09-14'],first_day:'2026-09-14',last_day:'2026-09-14',demo_guards:{max_turns:4,rate_limit_per_min:0},live_modes:['anthropic'],question_log:questionLog})};
   if(path==='/api/feedback')return {ok:true,status:200,json:async()=>({ok:true})};
   if(path==='/api/ask')return {ok:false,status:400,json:async()=>({error:'stubbed analyst'})};
   if(path.startsWith('/q?'))return {ok:true,status:200,json:async()=>answer('/corr/1/day/2026-09-14/shift/2?measure=overview')};
   return {ok:true,status:200,json:async()=>answer(path.replace('.json',''))};
  };
  const ctx={document:doc,fetch:fetchStub,window:{history:{pushState(){},replaceState(){}},location:loc,addEventListener(){}},location:loc,console,setTimeout,URL,URLSearchParams,Blob,AbortController,
   sessionStorage:{getItem:k=>store.has(k)?store.get(k):null,setItem:(k,v)=>store.set(k,String(v)),removeItem:k=>store.delete(k)}};
  vm.createContext(ctx);for(const f of ['trail.js','resolved.js','app.js'])vm.runInContext(fs.readFileSync('src/investigator/web/'+f,'utf8'),ctx);
  for(let i=0;i<20&&!sent.some(r=>r.path==='/api/config');i++)await tick(); for(let i=0;i<5;i++)await tick();
  const row=()=>els.messages.children.find(e=>e.className==='feedback-row');
  return {els,sent,store,ctx,row};
 };
 const on=await page(true);
 assert.equal(on.els['log-foot'].hidden,false);   // the disclosure in the footer
 await vm.runInContext("ask('How many setups did we run last week?')",on.ctx);
 const asked=on.sent.filter(r=>r.path.startsWith('/q?'));
 assert.equal(asked.length,1);
 assert.deepEqual(Object.keys(asked[0].headers).sort(),['Accept','X-Question-Line','X-Question-Session']);   // two random ids and nothing else
 const line=asked[0].headers['X-Question-Line'], session=asked[0].headers['X-Question-Session'];
 assert.match(line,/^[0-9a-f]{16}$/);assert.match(session,/^[0-9a-f]{16}$/);
 assert.equal(on.store.get('csi-log-session'),session);   // the session id lives in this tab's sessionStorage
 let row=on.row(); assert.ok(row,'an answered card offers feedback');
 assert.equal(row['role'],'group');
 let votes=row.children.filter(e=>/feedback-vote/.test(e.className||''));
 assert.deepEqual(votes.map(b=>b.textContent),['👍','👎']);assert.deepEqual(votes.map(b=>b['aria-label']),['Yes, this answered my question','No, this is not what I was looking for']);
 await votes[0].events.click();await tick();
 const up=on.sent.filter(r=>r.path==='/api/feedback');
 assert.equal(up.length,1);assert.equal(up[0].method,'POST');assert.deepEqual(up[0].body,{line,session,card:'answer',vote:'up'});
 assert.equal(up[0].headers['X-Workbench-Token'],'t');   // the same POST guard as /api/ask
 assert.equal(row.children.filter(e=>/feedback-vote/.test(e.className||'')).length,0,'shown once: the buttons are gone');
 assert.match(textOf(row),/Thanks: kept with this question, anonymously\./);
 // a second question gets its own line id; a thumbs down asks for an optional comment, sent with the same line id
 await vm.runInContext("ask('Show speed to target')",on.ctx);
 const second=on.sent.filter(r=>r.path.startsWith('/q?'))[1];
 assert.notEqual(second.headers['X-Question-Line'],line);assert.equal(second.headers['X-Question-Session'],session);
 row=on.row();votes=row.children.filter(e=>/feedback-vote/.test(e.className||''));
 await votes[1].events.click();await tick();
 const down=on.sent.filter(r=>r.path==='/api/feedback').slice(1);
 assert.deepEqual(down.map(r=>r.body),[{line:second.headers['X-Question-Line'],session,card:'answer',vote:'down'}]);   // the vote is kept even if no comment follows
 const form=row.children.find(e=>e.className==='feedback-form'), input=form.children[0];
 assert.equal(input.placeholder,'What were you looking for? (optional)');assert.equal(input.maxLength,300);
 input.value='the number of setups, not the MSF';input.events.input();
 await form.events.submit({preventDefault(){}});await tick();
 assert.deepEqual(on.sent.filter(r=>r.path==='/api/feedback').slice(2).map(r=>r.body),[{line:second.headers['X-Question-Line'],session,card:'answer',vote:'down',comment:'the number of setups, not the MSF'}]);
 assert.equal(row.children.some(e=>e.className==='feedback-form'),false);
 // "Ask the analyst" from a card is the same question: its POST carries that card's line id
 const offer=on.els.messages.children.find(e=>e.className==='analyst-row');
 await offer.children[0].events.click();for(let i=0;i<5;i++)await tick();
 const analyst=on.sent.find(r=>r.path==='/api/ask');
 assert.equal(analyst.headers['X-Question-Line'],second.headers['X-Question-Line']);assert.equal(analyst.headers['X-Question-Session'],session);
 // any other question asked from a card (a where-to-look line, "Where is the money?") is a question of its own: a fresh id
 const from=vm.runInContext("thread.find(r=>r.question==='Show speed to target')",on.ctx);
 await vm.runInContext("ask('Which downtime reason cost the most minutes this week?',{mode:'offline',scope:thread[1].scope,source:thread[1]})",on.ctx);
 const look=on.sent.filter(r=>r.path.startsWith('/q?')).pop();
 assert.ok(look.path.includes('Which+downtime+reason'));assert.match(look.headers['X-Question-Line'],/^[0-9a-f]{16}$/);
 assert.notEqual(look.headers['X-Question-Line'],from.line);assert.notEqual(look.headers['X-Question-Line'],line);
 // a pasted address, back/forward and a reload's replay are not questions asked: no ids, with the log on
 const before=on.sent.length;
 await vm.runInContext("restore('/corr/1/day/2026-09-14/shift/2?measure=quality')",on.ctx);
 await vm.runInContext("replayOne(Object.assign(thread[0],{askUrl:'/corr/1/day/2026-09-14/shift/2?measure=fpm'}))",on.ctx);
 const quiet=on.sent.slice(before).filter(r=>r.path.startsWith('/corr/')||r.path.startsWith('/q?'));
 assert.ok(quiet.length>=2,JSON.stringify(quiet));assert.ok(quiet.every(r=>!('X-Question-Line' in r.headers)&&!('X-Question-Session' in r.headers)),JSON.stringify(quiet));
 // with the log off, nothing of it
 const off=await page(false);
 assert.notEqual(off.els['log-foot'].hidden,false);   // index.html's hidden attribute stays: the stub has no attribute, so only 'not unhidden' is checked
 await vm.runInContext("ask('How many setups did we run last week?')",off.ctx);
 assert.deepEqual(Object.keys(off.sent.find(r=>r.path.startsWith('/q?')).headers),['Accept']);
 assert.equal(off.row(),undefined);assert.equal(off.sent.some(r=>r.path==='/api/feedback'),false);
 console.log('UI issue-125 checks passed: two random ids and nothing else on an asked question, the analyst from a card reuses its line id, a thumbs up or down once per card, an optional comment after a thumbs down, the footer disclosure, all of it off without the question log.');
})().catch(error=>{console.error(error);process.exit(1);});

// ---- issue #145: the site links to the repository. The main page's header carries a GitHub link between Docs and the
// eval badge, and the /evals page and every /docs page carry one beside their own navigation (the docs template lives
// in docsite.py; tests/test_docsite.py checks the built pages).
{
 const repo='https://github.com/justfetz/corrugator-shift-investigator';
 const github=new RegExp(`<a class="(top-link|nav-btn)" href="${repo.replace(/[./]/g,'\\$&')}"[^>]*>GitHub</a>`);
 const header=page=>page.split('</header>')[0];
 const main=header(html);
 assert.match(main,github,'the main page header links to the repository');
 const at=s=>main.indexOf(s);
 assert.ok(at('href="/docs">Docs</a>')<at(`href="${repo}"`)&&at(`href="${repo}"`)<at('id="evals-badge"'),'GitHub sits between Docs and the eval badge');
 const evals=header(fs.readFileSync('src/investigator/web/evals.html','utf8'));
 assert.match(evals,github,'the /evals header links to the repository');
 assert.ok(evals.indexOf('href="/docs">Docs</a>')<evals.indexOf(`href="${repo}"`),'beside Docs on /evals');
 const template=fs.readFileSync('src/investigator/docsite.py','utf8').split('TEMPLATE = """')[1].split('"""')[0];
 assert.match(header(template),/<a class="nav-btn" href="\{repo\}"[^>]*>GitHub<\/a>/,'the /docs header links to the repository');
 assert.match(fs.readFileSync('src/investigator/docsite.py','utf8'),new RegExp(`^REPO = '${repo.replace(/[./]/g,'\\$&')}'$`,'m'));
 console.log('UI issue-145 checks passed: a GitHub link in the header of the main page (between Docs and the eval badge), /evals and /docs.');
}

// ---- issue #142: the data browser. /data lists the tables (/data.json); /data/<table> renders the schema (type, unit,
// the contract's meaning and a link to its row), the rows newest first with cells that link to a filter or to the row
// they name, and the filters of its own address; a receipt on an answer links to the rows its step declared. The
// payloads are the server's own answers for the golden window (tests/ui_fixtures/data_*.json; test_datapages.py keeps
// them in step).
(async()=>{
 const dataHtml=fs.readFileSync('src/investigator/web/data.html','utf8');
 const load=async(pathname,search,payload,status=200)=>{
  const els=Object.fromEntries([...dataHtml.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element(m[1])]));
  const fetched=[], assigned=[], replaced=[];
  const doc={getElementById:id=>{assert.ok(els[id],`Unknown element ${id}`);return els[id];},createElement:tag=>new Element(tag),title:''};
  const ctx={document:doc,console,location:{pathname,search,assign:u=>assigned.push(u)},history:{replaceState:(a,b,u)=>replaced.push(u)},
   fetch:async(url,init)=>{fetched.push([url,init&&init.headers&&init.headers.Accept]);return {ok:status===200,status,json:async()=>JSON.parse(JSON.stringify(payload))};}};
  vm.createContext(ctx);vm.runInContext(fs.readFileSync('src/investigator/web/data.js','utf8'),ctx);
  await new Promise(r=>setTimeout(r,0));await new Promise(r=>setTimeout(r,0));
  return {els,doc,fetched,assigned,replaced};
 };
 const walkAll=e=>[e,...(e.children||[]).flatMap(walkAll)];
 const textOf=e=>typeof e==='string'?e:(e.children&&e.children.length?e.children.map(textOf).join(''):(e.textContent||''));
 // /data: one row per table, its meaning, rows in the window, first and last day, and a link to its page
 const index=JSON.parse(fs.readFileSync('tests/ui_fixtures/data_index.json','utf8'));
 let p=await load('/data','',index);
 assert.deepEqual(p.fetched,[['/data.json','application/json']]);
 const table=walkAll(p.els['data-body']).find(e=>e.tag==='table'), body=table.children.find(e=>e.tag==='tbody');
 assert.deepEqual(table.children[0].children[0].children.map(th=>th.textContent),['Table','What it is','Rows in the window','First day','Last day','Columns']);
 assert.equal(body.children.length,index.tables.length);
 const stops=body.children[index.tables.findIndex(t=>t.name==='stops')];
 assert.equal(stops.children[0].children[0].href,'/data/stops');assert.equal(stops.children[0].children[0].textContent,'stops');
 assert.ok(textOf(stops.children[1]).startsWith(index.tables.find(t=>t.name==='stops').meaning));
 assert.equal(stops.children[2].textContent,index.tables.find(t=>t.name==='stops').rows.toLocaleString('en-US'));
 assert.deepEqual([stops.children[3].textContent,stops.children[4].textContent],['2025-01-01','2026-09-30']);
 assert.equal(p.doc.title,'Data · Shift Investigator');
 // /data/stops?day=…&shift=…: the schema with its contract links, the rows below it (newest first), the query that ran
 const page=JSON.parse(fs.readFileSync('tests/ui_fixtures/data_stops.json','utf8'));
 p=await load('/data/stops','?shift=2&day=2026-09-14',page);
 assert.deepEqual(p.fetched,[['/data/stops.json?shift=2&day=2026-09-14','application/json']]);
 assert.deepEqual(p.replaced,['/data/stops?day=2026-09-14&shift=2']);   // the canonical spelling replaces the typed one
 assert.equal(p.els['data-title'].textContent,'The downtime log');assert.equal(p.els['data-lede'].textContent,page.meaning);
 const [schemaCard,rowsCard,sqlCard]=p.els['data-body'].children;
 const chips=walkAll(rowsCard).filter(e=>e.className==='chip');
 assert.deepEqual(chips.map(c=>c.children[0].textContent),['day = 2026-09-14','shift = 2']);
 assert.equal(chips[1].children[1].href,'/data/stops?day=2026-09-14');   // × drops that filter, back on page 1
 const grid=walkAll(rowsCard).find(e=>e.tag==='table'), heads=grid.children[0].children[0].children.map(th=>th.textContent), rows=grid.children[1].children;
 assert.deepEqual(heads,page.columns.map(c=>c.name));assert.equal(rows.length,page.rows.length);assert.equal(rows.length,page.count);
 const col=name=>heads.indexOf(name);
 assert.equal(rows[0].children[col('stop_id')].children[0].href,`/data/stops?day=2026-09-14&shift=2&stop_id=${page.rows[0].stop_id}`);   // a cell is a filter
 assert.equal(rows[0].children[col('setup_id')].children[0].href,`/data/setups?setup_id=${page.rows[0].setup_id}`);   // a key opens the row it names
 assert.equal(rows[0].children[col('reason')].children[0].href,`/data/stops?day=2026-09-14&shift=2&reason=${encodeURIComponent(page.rows[0].reason)}`);
 assert.equal(rows[0].children[col('comment')].children.length,0);assert.equal(rows[0].children[col('comment')].className,page.rows[0].comment===''?'text':'text');
 assert.match(textOf(rowsCard),new RegExp(`${page.count} rows match · showing 1–${page.count}, newest first · page 1 of 1`));
 const actions=walkAll(rowsCard).filter(e=>e.className==='nav-btn').map(a=>[a.textContent,a.href]);
 assert.deepEqual(actions,[['CSV (up to 10,000 rows)','/data/stops.csv?day=2026-09-14&shift=2'],['JSON','/data/stops.json?day=2026-09-14&shift=2']]);
 // the add-filter form navigates to the address with the filter set, in the server's order
 const form=walkAll(rowsCard).find(e=>e.tag==='form'), [pick,input]=form.children;
 assert.deepEqual(pick.children.map(o=>o.value),page.filterable);
 pick.value='reason';input.value='Missed splice';form.events.submit({preventDefault(){}});
 assert.deepEqual(p.assigned,['/data/stops?day=2026-09-14&shift=2&reason=Missed%20splice']);
 // the schema: every column with its type, unit, meaning and the contract row it links to
 const schema=walkAll(schemaCard).find(e=>e.tag==='table').children[1].children;
 assert.equal(schema.length,page.columns.length);
 const kind=schema[page.columns.findIndex(c=>c.name==='kind')];
 assert.deepEqual(kind.children.slice(1,4).map(td=>td.textContent),['VARCHAR',page.columns.find(c=>c.name==='kind').unit,page.columns.find(c=>c.name==='kind').meaning]);
 assert.equal(kind.children[4].children[0].href,'/docs/record-contract#col-stops-kind');
 assert.equal(walkAll(schemaCard).find(e=>e.textContent==='the record contract ↗').href,'/docs/record-contract#col-stops');
 assert.ok(textOf(sqlCard).includes(page.sql.split(';\n')[0])&&textOf(sqlCard).includes('-- bound: ["2026-09-14",2,50,0]')&&textOf(sqlCard).includes(page.count_sql));
 // a span page (where a period receipt lands): a day's cell opens that day alone, never a day inside the span (#142 review)
 p=await load('/data/stops','?from=2026-09-01&to=2026-09-30&shift=2',{...page,filters:{from:'2026-09-01',to:'2026-09-30',shift:2},url:'/data/stops?from=2026-09-01&to=2026-09-30&shift=2'});
 const spanGrid=walkAll(p.els['data-body'].children[1]).find(e=>e.tag==='table');
 assert.equal(spanGrid.children[1].children[0].children[col('production_date')].children[0].href,'/data/stops?day=2026-09-14&shift=2');
 assert.ok(!walkAll(p.els['data-body']).some(e=>e.className==='muted data-bound'));   // within the bound: no note
 // a filter past the bound (a month of dry-end rejects, a baseline year of setups): the page says the pages and the CSV
 // stop at 10,000 rows while a figure read from the filter counts all of them (#151 re-review)
 p=await load('/data/stops','?from=2025-09-19&to=2026-09-18',{...page,filters:{from:'2025-09-19',to:'2026-09-18'},count:15418,pages:309,url:'/data/stops?from=2025-09-19&to=2026-09-18'});
 const bound=walkAll(p.els['data-body']).find(e=>e.className==='muted data-bound');
 assert.equal(bound.textContent,'This filter selects 15,418 rows. A figure read from them counts every one, but the pages stop at page 200 and the CSV at 10,000 rows, the newest 10,000: add a day, a shift or another filter to reach the rest.');
 // a filter given more than once matches any of its values: a chip per value, and × drops that value alone
 p=await load('/data/stops','?reason=Stacker&reason=Missed%20splice',{...page,filters:{reason:['Missed splice','Stacker']},url:'/data/stops?reason=Missed%20splice&reason=Stacker'});
 const listChips=walkAll(p.els['data-body'].children[1]).filter(e=>e.className==='chip');
 assert.deepEqual(listChips.map(c=>[c.children[0].textContent,c.children[1].href]),[['reason = Missed splice','/data/stops?reason=Stacker'],['reason = Stacker','/data/stops?reason=Missed%20splice']]);
 // a page filtered to a list of shifts (where a day's money over two shifts lands): its links keep the list as one
 // parameter, as the server writes it, and × drops one shift
 p=await load('/data/stops','?day=2026-09-14&shift=3,1',{...page,filters:{day:'2026-09-14',shift:[1,3]},url:'/data/stops?day=2026-09-14&shift=1,3'});
 const shiftChips=walkAll(p.els['data-body'].children[1]).filter(e=>e.className==='chip');
 assert.deepEqual(shiftChips.map(c=>[c.children[0].textContent,c.children[1].href]),[['day = 2026-09-14','/data/stops?shift=1,3'],['shift = 1','/data/stops?day=2026-09-14&shift=3'],['shift = 3','/data/stops?day=2026-09-14&shift=1']]);
 const shiftGrid=walkAll(p.els['data-body'].children[1]).find(e=>e.tag==='table');
 assert.equal(shiftGrid.children[1].children[0].children[col('reason')].children[0].href,`/data/stops?day=2026-09-14&shift=1,3&reason=${encodeURIComponent(page.rows[0].reason)}`);
 const shiftForm=walkAll(p.els['data-body'].children[1]).find(e=>e.tag==='form');shiftForm.children[0].value='shift';shiftForm.children[1].value='3,2';shiftForm.events.submit({preventDefault(){}});
 assert.deepEqual(p.assigned,['/data/stops?day=2026-09-14&shift=2,3']);
 // a refused address shows the server's reason
 p=await load('/data/stops','?shift=9',{error:'shift is 1, 2 or 3'},400);
 assert.equal(walkAll(p.els['data-body']).find(e=>e.className==='warning-note').textContent,'shift is 1, 2 or 3');
 // a receipt on an answer: the why-slow answer's steps declare their rows; each figure's receipt links to its row's rows
 const whySlow=JSON.parse(fs.readFileSync('tests/ui_fixtures/why_slow.json','utf8'));
 const els=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element(m[1])]));
 Object.assign(els.day,{value:'2026-09-14'});els.period.value='day';els.shift.value='2';els.scope.value='shift';els.mode.value='offline';
 const ctx={document:{getElementById:id=>els[id],createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),querySelectorAll:()=>[]},
  fetch:async()=>({ok:true,json:async()=>({days:['2026-09-14'],token:'t'})}),window:{addEventListener(){}},console,setTimeout,URL,URLSearchParams,Blob,AbortController};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync('src/investigator/web/trail.js','utf8'),ctx);vm.runInContext(fs.readFileSync('src/investigator/web/resolved.js','utf8'),ctx);vm.runInContext(fs.readFileSync('src/investigator/web/app.js','utf8'),ctx);
 ctx.__rec={scope:{day:'2026-09-14',shift:2,scope:'shift',period:'day'},corrupt:false,result:whySlow};
 vm.runInContext(`message('',__rec.result.sections,'',__rec)`,ctx);
 const msg=els.messages.children[els.messages.children.length-1];
 const bullet=msg.children.find(e=>e.tag==='ul').children[0], link=bullet.children.find(e=>e.className==='rows-link');
 const cited=/\(query (\d+) · row (\d+)\)/.exec(textOf(bullet)), step=whySlow.trace[Number(cited[1])-1];
 assert.equal(link.href,step.source.rows.row[Number(cited[2])]);assert.match(link.href,/^\/data\/stops\?day=2026-09-14&shift=2&reason=/);
 assert.equal(link.target,'_blank');assert.equal(link.rel,'noopener');assert.equal(link.textContent,'');   // no text of its own: the card still reads the answer word for word
 assert.equal(textOf(bullet),whySlow.sections.find(s=>s.startsWith('- ')).slice(2).replace(/\*\*([^*]+)\*\*/g,'$1'));
 const head=msg.children.find(e=>e.className==='headline');assert.equal(head.children.find(e=>e.className==='rows-link').href,'/data/shift_kpis?day=2026-09-14&shift=2&corrupt=false');
 // the server's receipt for a section wins over its step's rows (#151 review): the shift summary's "Other" line opens that
 // reason's stops, its reject line the family's dry-end lines, its runs line the shift's setups, not the KPI row the step read
 const summary=JSON.parse(fs.readFileSync('tests/ui_fixtures/summary.json','utf8')), lead=summary.trace[0].source.rows.row[0];
 const summaryLinks=result=>{ ctx.__sum={scope:{day:'2026-09-14',shift:2,scope:'shift',period:'day'},corrupt:false,result}; vm.runInContext(`message('',__sum.result.sections,'',__sum)`,ctx);
  const card=els.messages.children[els.messages.children.length-1]; return card.children.find(e=>e.tag==='ul').children.map(li=>[textOf(li).split(':')[0],li.children.find(e=>e.className==='rows-link').href]); };
 assert.deepEqual(summaryLinks(summary),[['Other','/data/stops?day=2026-09-14&shift=2&reason=Other'],['WARP','/data/rejects?day=2026-09-14&shift=2&family=WARP&counted_in=dry_end'],
  ['Wet-end runs below their grade target','/data/setups?day=2026-09-14&shift=2'],['Downtime',lead],['Dry-end waste',lead],['Good output',lead]]);
 assert.equal(lead,'/data/shift_kpis?day=2026-09-14&shift=2&corrupt=false');
 // receipts that do not line up with the sections are not used: each line falls back to the rows its step read
 assert.ok(summaryLinks({...summary,receipts:summary.receipts.slice(1)}).every(([,href])=>href===lead));
 // a step without rows of its own (render_chart) or without a declaration gets no link; a link outside /data is never drawn
 assert.equal(vm.runInContext(`rowsHref({url:'https://evil.example/x'})`,ctx),null);assert.equal(vm.runInContext('rowsHref(null)',ctx),null);
 assert.equal(vm.runInContext(`rowsHref({url:'/data/stops',rows:{row:['/data/stops?reason=Other']}},'row',0)`,ctx),'/data/stops?reason=Other');
 // and the query box: each step's foot links to the rows it read
 vm.runInContext('renderQueries(__rec.result)',ctx);
 const foot=els.queries.children.find(e=>e.id==='query-1').children.find(e=>e.className==='query-foot');
 assert.deepEqual(foot.children.filter(e=>/rows-step/.test(e.className)).map(a=>[a.textContent,a.href]),[['Rows: stops ↗','/data/stops?day=2026-09-14&shift=2']]);
 const notesFoot=els.queries.children.find(e=>e.id==='query-3').children.find(e=>e.className==='query-foot');   // the notes also read the shift record
 assert.deepEqual(notesFoot.children.filter(e=>/rows-step/.test(e.className)).map(a=>[a.textContent,a.href]),[['Rows: stops ↗','/data/stops?day=2026-09-14&shift=2'],['Also: shifts ↗','/data/shifts?day=2026-09-14&shift=2']]);
 console.log('UI issue-142 checks passed: /data lists the tables, a table page shows its schema with contract links, then its rows newest first with filters from the address (a day replaces a span, a repeated filter is any of its values), and its query; a list of shifts stays one parameter; a receipt links to the rows behind its own figure, the server receipt per section when it lines up, and a repriced lever line to the rows of its own lever.');
})().catch(error=>{console.error(error);process.exit(1);});

// ---- issue #137: a fresh page lands on the server's landing (the store's last production day, shift 1, Window Day; the
// markup holds no date of its own), and under Week, Month or 4-4-5 the day field is greyed (disabled, aria-disabled, out
// of the tab order) while its label names the window and ‹ › step by the window; Day gives the field back.
(async()=>{
 const tick=()=>new Promise(r=>setTimeout(r,0));
 const weekdays=(from,to)=>{ const out=[]; for(let d=new Date(from+'T00:00:00Z');d<=new Date(to+'T00:00:00Z');d=new Date(d.getTime()+86400000))if(d.getUTCDay()%6)out.push(d.toISOString().slice(0,10)); return out; };
 const firstOption=id=>html.match(new RegExp(`<select id="${id}"[^>]*><option value="([^"]+)"`))[1];
 assert.doesNotMatch(html,/<input id="day"[^>]*value=/);assert.doesNotMatch(html,/<option value="\d" selected>/);   // no day and no shift of the page's own
 const page=async({days,landing,location={pathname:'/',search:''}})=>{
  const els=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element(m[1])]));
  for(const id of ['period','shift','scope','mode'])els[id].value=firstOption(id);   // what the browser shows before the script: the first option, an empty day
  const history=[], fetched=[], move=u=>{const i=u.indexOf('?');location.pathname=i<0?u:u.slice(0,i);location.search=i<0?'':u.slice(i);};
  const win={history:{pushState(s,_,u){history.push(['push',u]);move(u);},replaceState(s,_,u){history.push(['replace',u]);move(u);}},location,addEventListener(){}};
  const fetch=async path=>{ fetched.push(path);
   if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'t',machine:'1',days,first_day:days[0],last_day:days[days.length-1],calendar:CALENDAR.calendar,...(landing?{landing}:{}),demo_guards:{max_turns:4,rate_limit_per_min:0}})};
   return {ok:true,status:200,json:async()=>({trace:[]})}; };
  const doc={getElementById:id=>els[id]||assert.fail(`Unknown control ${id}`),createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),querySelectorAll:()=>[]};
  const ctx={document:doc,fetch,window:win,location,console,setTimeout,URL,URLSearchParams,Blob,AbortController};
  vm.createContext(ctx);vm.runInContext(fs.readFileSync('src/investigator/web/trail.js','utf8'),ctx);vm.runInContext(fs.readFileSync('src/investigator/web/resolved.js','utf8'),ctx);vm.runInContext(fs.readFileSync('src/investigator/web/app.js','utf8'),ctx);
  for(let i=0;i<6;i++)await tick();
  return {els,ctx,history,fetched};
 };
 const days=weekdays('2026-07-27','2026-10-09');
 // the landing the server names (`/` redirects there; a page at an address the controls cannot read opens on it)
 const {els,ctx,history,fetched}=await page({days,landing:{day:'2026-10-09',shift:1,url:'/corr/1/day/2026-10-09/shift/1'}});
 assert.deepEqual(history,[['replace','/corr/1/day/2026-10-09/shift/1']]);
 assert.deepEqual([els.day.value,els.shift.value,els.scope.value,els.period.value],['2026-10-09','1','shift','day']);
 assert.ok(fetched.includes('/corr/1/day/2026-10-09/shift/1.json?measure=kpis'),JSON.stringify(fetched));   // the landing's own tiles
 assert.equal(els.resolved.textContent,'Fri 9 Oct 2026 · shift 1 (07:00–15:00)');
 const field=()=>[els.day.disabled,els.day['aria-disabled'],els.day.tabindex,els['day-label'].textContent,els['day-prev']['aria-label'],els['day-next']['aria-label']];
 assert.deepEqual(field(),[false,'false','0','Day','Previous production day','Next production day']);
 assert.equal(els['day-next'].disabled,true);assert.equal(els['day-prev'].disabled,false);   // the last day of the store
 // without a landing in the config (an older server), the last day of the store, shift 1
 const bare=await page({days:['2026-09-11','2026-09-14']});
 assert.deepEqual(bare.history,[['replace','/corr/1/day/2026-09-14/shift/1']]);assert.equal(bare.els.shift.value,'1');
 const choose=value=>els['period-seg'].children.find(b=>b.dataset.value===value).events.click();
 const prev=()=>els['day-prev'].events.click(), next=()=>els['day-next'].events.click(), last=()=>history[history.length-1];
 // Week: greyed, labelled the anchor day; the resolved line names the week (#87); ‹ › step a week to its first production day
 choose('week');
 assert.deepEqual(field(),[true,'true','-1','Anchor day','Previous week','Next week']);
 assert.equal(els.resolved.textContent,'Mon 5 – Fri 9 Oct 2026 · 5 production days · shift 1 only, across the week');
 assert.deepEqual(last(),['push','/corr/1/week/2026-10-09/shift/1']);
 assert.equal(els['day-next'].disabled,true);assert.equal(els['day-prev'].disabled,false);   // no production day after this week
 prev();assert.equal(els.day.value,'2026-09-28');assert.equal(els.resolved.textContent,'Mon 28 Sep – Fri 2 Oct 2026 · 5 production days · shift 1 only, across the week');assert.deepEqual(last(),['push','/corr/1/week/2026-09-28/shift/1']);
 assert.equal(els['day-next'].disabled,false);next();assert.equal(els.day.value,'2026-10-05');assert.match(els.resolved.textContent,/^Mon 5 – Fri 9 Oct 2026 · /);
 // Month: the resolved line is the month and how much of it the data holds, ‹ › step a month
 choose('month');
 assert.deepEqual(field(),[true,'true','-1','Anchor day','Previous month','Next month']);
 assert.equal(els.resolved.textContent,'October 2026 · 7 of 22 production days in the data · shift 1 only, across the month');
 prev();assert.deepEqual([els.day.value,els.resolved.textContent],['2026-09-01','September 2026 · 22 production days · shift 1 only, across the month']);assert.deepEqual(last(),['push','/corr/1/month/2026-09-01/shift/1']);
 prev();assert.deepEqual([els.day.value,els.resolved.textContent],['2026-08-03','August 2026 · 21 production days · shift 1 only, across the month']);
 prev();assert.deepEqual([els.day.value,els.resolved.textContent],['2026-07-27','July 2026 · 5 of 23 production days in the data · shift 1 only, across the month']);
 assert.equal(els['day-prev'].disabled,true);prev();assert.equal(els.day.value,'2026-07-27');   // the store's first month: nothing earlier
 // 4-4-5: the period's number in its fiscal year (record_store.fiscal_period), ‹ › step a period
 choose('accounting');
 assert.deepEqual(field(),[true,'true','-1','Anchor day','Previous 4-4-5 period','Next 4-4-5 period']);
 assert.equal(els.resolved.textContent,'P12 FY26 · 5 weeks · Mon 29 Jun – Fri 31 Jul 2026 · 5 of 25 production days in the data · shift 1 only');   // 29 Jun – 2 Aug 2026
 assert.equal(els['day-prev'].disabled,true);
 const named=()=>els.resolved.textContent.split(' · ').slice(0,2).join(' · ');
 next();assert.deepEqual([els.day.value,named()],['2026-08-03','P1 FY27 · 4 weeks']);assert.deepEqual(last(),['push','/corr/1/period/2026-08-03/shift/1']);
 next();assert.deepEqual([els.day.value,named()],['2026-08-31','P2 FY27 · 4 weeks']);
 next();assert.deepEqual([els.day.value,named()],['2026-09-28','P3 FY27 · 5 weeks']);   // 28 Sep – 1 Nov, five weeks
 assert.equal(els.resolved.textContent,'P3 FY27 · 5 weeks · Mon 28 Sep – Fri 30 Oct 2026 · 10 of 25 production days in the data · shift 1 only');
 assert.equal(els['day-next'].disabled,true);
 prev();assert.deepEqual([els.day.value,named()],['2026-08-31','P2 FY27 · 4 weeks']);
 const name=(day,period)=>vm.runInContext(`(r=>r.fiscal?'P'+r.fiscal.number+' '+r.fiscal.fy:null)(Resolved.resolve(railCalendar(),${JSON.stringify(day)},${JSON.stringify(period)}))`,ctx);
 assert.deepEqual(['2026-08-30','2026-09-27','2026-11-01','2026-11-02','2025-08-04','2025-01-02','2024-12-30'].map(d=>name(d,'accounting')),
  ['P1 FY27','P2 FY27','P3 FY27','P4 FY27','P1 FY26','P6 FY25','P6 FY25']);   // docs/METRICS.md's calendar: the prior year FY26, the one before FY25
 const title=(day,period)=>vm.runInContext(`windowText({day:${JSON.stringify(day)},period:${JSON.stringify(period)}})`,ctx);
 assert.deepEqual([title('2026-09-16','week'),title('2026-09-16','month'),title('2026-09-16','day'),title('2026-09-16','accounting')],['week of Mon 14 – Fri 18 Sep 2026','September 2026','Wed 16 Sep 2026','P2 FY27 · Mon 31 Aug – Fri 25 Sep 2026']);
 // Day gives the field back, and ‹ › step a production day again
 choose('day');
 assert.deepEqual(field(),[false,'false','0','Day','Previous production day','Next production day']);
 assert.equal(els.resolved.textContent,'Mon 31 Aug 2026 · shift 1 (07:00–15:00)');
 prev();assert.equal(els.day.value,'2026-08-28');assert.deepEqual(last(),['push','/corr/1/day/2026-08-28/shift/1']);
 console.log('UI issue-137 checks passed: a fresh page lands on the server\'s landing (last production day, shift 1, Day) with no day in the markup; Week, Month and 4-4-5 grey the day (disabled, aria-disabled, out of the tab order, labelled Anchor day) while the resolved line names the window ("Mon 5 – Fri 9 Oct 2026", "October 2026", "P1 FY27", #87) and ‹ › step by it; Day re-enables the field.');
})().catch(error=>{console.error(error);process.exit(1);});

// ---- issue #87: the Looking at rail says which week, month or 4-4-5 period the anchor day resolves to, with the calendar
// and days of the /api/config the server sends (tests/ui_fixtures/config_calendar.json, kept in step and held to
// periods.resolve by tests/test_resolved.py) and no request of its own; ‹ › step by the period; the sentence at the top of
// the main column restates the selection; a card keeps the window it was asked about.
(async()=>{
 const tick=()=>new Promise(r=>setTimeout(r,0));
 const served=JSON.parse(fs.readFileSync('tests/ui_fixtures/config_calendar.json','utf8'));
 const GRAINS={day:'day',week:'week',month:'month',accounting:'period'};
 const page=async pathname=>{
  const els=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element(m[1])]));
  for(const id of ['period','shift','scope','mode'])els[id].value=html.match(new RegExp(`<select id="${id}"[^>]*><option value="([^"]+)"`))[1];
  const location={pathname,search:''}, history=[], fetched=[], move=u=>{const i=u.indexOf('?');location.pathname=i<0?u:u.slice(0,i);location.search=i<0?'':u.slice(i);};
  const win={history:{pushState(s,_,u){history.push(['push',u]);move(u);},replaceState(s,_,u){history.push(['replace',u]);move(u);}},location,addEventListener(){}};
  const answer=(url,day)=>({run_id:'r',mode:'offline rule-based planner; no language model',status:'complete',production_day:day,selected_shifts:[1,2,3],sections:['An answer.'],context:{},usage:{tool_calls:0,model_calls:0},trace:[],tables:[],charts:[],url});
  const fetch=async path=>{ fetched.push(path);
   if(path==='/api/config')return {ok:true,status:200,json:async()=>({token:'t',machine:'1',...served,demo_guards:{max_turns:4,rate_limit_per_min:0}})};
   if(path.startsWith('/q?')){ const q=new URLSearchParams(path.slice(3)); return {ok:true,status:200,json:async()=>answer(`/corr/1/${GRAINS[q.get('period')]}/${q.get('day')}?measure=n${fetched.length}`,q.get('day'))}; }
   if(/\?measure=report/.test(path))return {ok:true,status:200,json:async()=>answer(path,'2026-08-26')};
   return {ok:true,status:200,json:async()=>({trace:[]})}; };
  const doc={getElementById:id=>els[id]||assert.fail(`Unknown control ${id}`),createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),querySelectorAll:()=>[]};
  const ctx={document:doc,fetch,window:win,location,console,setTimeout,URL,URLSearchParams,Blob,AbortController};
  vm.createContext(ctx);for(const f of ['trail.js','resolved.js','app.js'])vm.runInContext(fs.readFileSync('src/investigator/web/'+f,'utf8'),ctx);   // as index.html loads them
  for(let i=0;i<6;i++)await tick();
  return {els,ctx,history,fetched};
 };
 // the page loads the module before app.js, and the server serves it (tests/test_resolved.py fetches it)
 assert.ok(html.indexOf('src="/resolved.js"')>0&&html.indexOf('src="/resolved.js"')<html.indexOf('src="/app.js"'));
 // item 2: the labels say what the controls mean; the period's four options are short, the resolved line carries the detail
 assert.match(html,/<span class="field-label" id="period-label">Period<\/span>/);
 assert.match(html,/<select id="period"[^>]*><option value="day">Day<\/option><option value="week">Week<\/option><option value="month">Month<\/option><option value="accounting">4-4-5<\/option><\/select>/);
 assert.doesNotMatch(html,/Week ending on date|full 24-hour day/);
 const {els,ctx,history,fetched}=await page('/corr/1/day/2026-08-26');
 const choose=value=>els['period-seg'].children.find(b=>b.dataset.value===value).events.click();
 const shift=value=>els['shift-seg'].children.find(b=>b.dataset.value===value).events.click();
 const read=()=>[els.resolved.textContent,els['resolved-compare'].textContent,els.looking.textContent,els['day-label'].textContent];
 const prev=()=>els['day-prev'].events.click(), next=()=>els['day-next'].events.click(), last=()=>history[history.length-1];
 assert.deepEqual([els.day.value,els.scope.value,els.period.value],['2026-08-26','day','day']);
 assert.deepEqual(read(),['Wed 26 Aug 2026 · all three shifts','compared with the previous production day, Tue 25 Aug','Looking at all shifts on Wed 26 Aug 2026','Day']);
 shift('2');assert.deepEqual(read().slice(0,3),['Wed 26 Aug 2026 · shift 2 (15:00–23:00)','compared with the previous production day, Tue 25 Aug','Looking at shift 2 on Wed 26 Aug 2026']);
 shift('all');
 // item 1 and the acceptance: Week, Month and 4-4-5 in turn with the day on 2026-08-26 (the counts are periods.window's and the store's)
 const before=fetched.length;
 choose('week');
 assert.deepEqual(read(),['Mon 24 – Fri 28 Aug 2026 · 5 production days · 15 shifts','compared with the previous week, Mon 17 – Fri 21 Aug','Looking at the week of 24–28 Aug 2026, all shifts','Anchor day']);
 assert.deepEqual([els['day-prev']['aria-label'],els['day-next']['aria-label']],['Previous week','Next week']);
 choose('month');
 assert.deepEqual(read(),['August 2026 · 21 production days','compared with the previous month, July 2026','Looking at August 2026, all shifts','Anchor day']);
 choose('accounting');
 assert.deepEqual(read(),['P1 FY27 · 4 weeks · Mon 3 Aug – Fri 28 Aug 2026','compared with the previous period, P12 FY26 · Mon 29 Jun – Fri 31 Jul','Looking at P1 FY27 (3–28 Aug 2026), all shifts','Anchor day']);
 // no new request on the hot path: the lines are arithmetic on /api/config; a period change fetches only the scope's own KPI tiles, as before
 assert.deepEqual(fetched.slice(before),['/corr/1/week/2026-08-26.json?measure=kpis','/corr/1/month/2026-08-26.json?measure=kpis','/corr/1/period/2026-08-26.json?measure=kpis']);
 {const n=fetched.length;vm.runInContext('updateScope()',ctx);await tick();assert.equal(fetched.length,n);}
 assert.equal(fetched.filter(p=>p==='/api/config').length,1);
 // item 5: one shift under a window is that shift only, across the window
 choose('week');shift('2');
 assert.deepEqual(read().slice(0,3),['Mon 24 – Fri 28 Aug 2026 · 5 production days · shift 2 only, across the week','compared with the previous week, Mon 17 – Fri 21 Aug','Looking at the week of 24–28 Aug 2026, shift 2 only']);
 choose('month');assert.equal(els.resolved.textContent,'August 2026 · 21 production days · shift 2 only, across the month');
 choose('accounting');assert.equal(els.resolved.textContent,'P1 FY27 · 4 weeks · Mon 3 Aug – Fri 28 Aug 2026 · shift 2 only');
 shift('all');
 // the steppers move by the period, to the first production day of the next or previous window; the address is the new anchor's scope address
 choose('week');next();
 assert.deepEqual([els.day.value,last(),els.resolved.textContent],['2026-08-31',['push','/corr/1/week/2026-08-31'],'Mon 31 Aug – Fri 4 Sep 2026 · 5 production days · 15 shifts']);
 assert.equal(els.looking.textContent,'Looking at the week of 31 Aug – 4 Sep 2026, all shifts');
 prev();assert.deepEqual([els.day.value,last()],['2026-08-24',['push','/corr/1/week/2026-08-24']]);
 choose('month');next();
 assert.deepEqual([els.day.value,last(),els.resolved.textContent],['2026-09-01',['push','/corr/1/month/2026-09-01'],'September 2026 · 22 production days']);
 choose('accounting');
 assert.deepEqual([els.resolved.textContent,els['resolved-compare'].textContent],['P2 FY27 · 4 weeks · Mon 31 Aug – Fri 25 Sep 2026','compared with the previous period, P1 FY27 · Mon 3 Aug – Fri 28 Aug']);
 next();assert.deepEqual([els.day.value,last()],['2026-09-28',['push','/corr/1/period/2026-09-28']]);
 assert.equal(els.resolved.textContent,'P3 FY27 · 5 weeks · Mon 28 Sep – Fri 30 Oct 2026 · 3 of 25 production days in the data');   // the window runs past the data
 assert.equal(els['day-next'].disabled,true);
 prev();prev();assert.deepEqual([els.day.value,els.resolved.textContent],['2026-08-03','P1 FY27 · 4 weeks · Mon 3 Aug – Fri 28 Aug 2026']);
 // item 3 and the acceptance: every card's title line carries the window it was asked about, and keeps it when the controls move
 choose('day');els.day.value='2026-08-26';els.day.events.change();choose('week');
 assert.equal(els.looking.textContent,'Looking at the week of 24–28 Aug 2026, all shifts');
 els.question.value='How many stops this week?';els.ask.events.submit({preventDefault(){}});
 assert.equal(els['card-meta'].textContent,'All shifts · week of Mon 24 – Fri 28 Aug 2026 · offline · asking…');
 for(let i=0;i<4;i++)await tick();
 assert.match(els['card-meta'].textContent,/^All shifts · week of Mon 24 – Fri 28 Aug 2026 · offline · 0 queries · \d+ ms$/);
 choose('month');
 assert.match(els['card-meta'].textContent,/^All shifts · week of Mon 24 – Fri 28 Aug 2026 · /);   // the open card still says the week
 assert.equal(els.looking.textContent,'Looking at August 2026, all shifts');
 els.question.value='How many stops this month?';els.ask.events.submit({preventDefault(){}});
 for(let i=0;i<4;i++)await tick();
 assert.match(els['card-meta'].textContent,/^All shifts · August 2026 · offline · /);
 const lines=()=>els.earlier.children.map(l=>l.children[0].children.map(e=>e.textContent));
 assert.equal(lines().length,1);assert.equal(lines()[0][0],'How many stops this week?');
 assert.match(lines()[0][1],/^All shifts · week of Mon 24 – Fri 28 Aug 2026 · \d+ ms$/);   // scrolled up from the past, it still says the week
 choose('accounting');
 assert.match(lines()[0][1],/^All shifts · week of Mon 24 – Fri 28 Aug 2026 · /);assert.match(els['card-meta'].textContent,/^All shifts · August 2026 · /);
 // item 6 (held on main): the period report is a card in the transcript like any answer, never a separate area
 els.report.events.click();
 assert.equal(els['card-title'].textContent,'4-4-5 period report');assert.match(els['card-meta'].textContent,/^All shifts · P1 FY27 · Mon 3 Aug – Fri 28 Aug 2026 · offline · asking…$/);
 for(let i=0;i<4;i++)await tick();
 assert.ok(fetched.includes('/corr/1/period/2026-08-26?measure=report'),JSON.stringify(fetched.slice(-3)));
 assert.equal(els.card.className,'card answer');assert.deepEqual(lines().map(l=>l[0]),['How many stops this month?','How many stops this week?']);
 // the acceptance: a window that runs past the data says so in the resolved line before any question is asked
 const edge=await page('/corr/1/week/'+served.first_day);
 assert.deepEqual([edge.els.resolved.textContent,edge.els['resolved-compare'].textContent],['Mon 30 Dec 2024 – Fri 3 Jan 2025 · 3 of 5 production days in the data · 9 shifts','no earlier week in the data: nothing to compare with']);
 assert.equal(edge.els.looking.textContent,'Looking at the week of 30 Dec 2024 – 3 Jan 2025, all shifts');
 assert.ok(!edge.fetched.some(p=>p.startsWith('/q?')||p==='/api/ask'));
 // the second week of the data compares with a partial one, and says how much of it the data holds
 edge.els['day-next'].events.click();
 assert.equal(edge.els['resolved-compare'].textContent,'compared with the previous week, Mon 30 Dec 2024 – Fri 3 Jan 2025 (3 of 5 production days in the data)');
 console.log('UI issue-87 checks passed: the resolved line for Day, Week, Month and 4-4-5 with the server\'s calendar (the week of 24–28 Aug 2026: 5 production days, 15 shifts; August 2026: 21; P1 FY27: 4 weeks), its comparison, one shift under a window, partial coverage before any question, the labels Day / Anchor day / Period, ‹ › by the period to the new anchor\'s address, the top sentence, a card\'s window kept when the controls move, the report as a card, no new request.');
})().catch(error=>{console.error(error);process.exit(1);});
