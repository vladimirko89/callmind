const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {paths} = require('./app_scripts.cjs');

const nodes = new Map(), timers = new Map(), loaded = [];
let serial=0, focus=false;
const element = id => { if(!nodes.has(id)) nodes.set(id,{innerHTML:'',value:'',checked:false,hidden:false,disabled:false,textContent:'',classList:{contains:()=>true},addEventListener(){}});return nodes.get(id) };
const c={console,URLSearchParams,Date,Map,Set,crypto:require('node:crypto').webcrypto,
 location:{pathname:'/app/reports/12',search:''},sessionStorage:{getItem:()=>''},history:{replaceState(){}},
 setInterval:()=>0,setTimeout:fn=>{timers.set(++serial,fn);return serial},clearTimeout:id=>timers.delete(id),
 alert:message=>{throw Error(message)},document:{
  querySelector:s=>s==='#distFilters :focus'?(focus?{}:null):element(s.replace('#','')),
  querySelectorAll:()=>[],getElementById:element,createElement:()=>({}),
  head:{appendChild(script){if(!script.src)return;const path='app/static/'+script.src.split('/').pop().split('?')[0];loaded.push(path);vm.runInContext(fs.readFileSync(path,'utf8'),c);script.onload()}}
 }};
c.window=c;vm.createContext(c);
for(const p of paths.slice(0,4))vm.runInContext(fs.readFileSync(p,'utf8'),c);

(async()=>{
 vm.runInContext("ME={id:1,role:'admin',features:{}};GROUP_ID='7'",c);
 await c.loadRouteScript('extended');await c.loadRouteScript('distribution');
 assert.deepEqual(loaded,['app/static/app-reports.js','app/static/app-distribution.js']);
 assert.match(c.historicalSettingsCardHtml({items:[],distribution_price_per_minute:0.4}),/value="0.4"/);
 assert.match(c.historicalReportActionsHtml(),/newDistributionReport/);
 c.api=async()=>({distribution_count:0});c.modal=html=>element('modalBody').innerHTML=html;
 await c.distributionNew();assert.equal(vm.runInContext('DIST_DRAFT.categories.length',c),2);
 for(let i=0;i<20;i++)c.distAddCategory();assert.equal(vm.runInContext('DIST_DRAFT.categories.length',c),15);
 assert.equal(element('distAddCategory').disabled,true);
 for(let i=0;i<20;i++)c.distRemoveCategory(0);assert.equal(vm.runInContext('DIST_DRAFT.categories.length',c),1);
 vm.runInContext('DIST_DRAFT.quote={sufficient:true,call_count:2,amount:0.3}',c);
 element('distSource').value='historical';element('distConsent').checked=true;c.distUpdateSubmit();assert.equal(element('distSubmit').disabled,false);
 c.distInvalidateQuote();assert.equal(element('distConsent').checked,false);assert.equal(element('distSubmit').disabled,true);
 const data={id:12,name:'Отчёт',mode:'multiple',categories:[{key:'1',name:'<script>bad</script>',color:'#635bff',count:1,pct:100}],states:{assigned:1},checked:1,
  total:1,page:1,pages:1,items:[],timeline:[{day:'2026-12-20',key:'1',count:1}],operators:[],monitor_new_calls:true,order:null};
 assert.ok(!c.distBars(data).includes('<script>'));assert.match(c.distBars(data),/distSelectCategory/);
 assert.match(c.distTimeline(data),/distSelectDay/);
 c.cachedApi=async()=>({operators:[]});c.header=()=>{};let requests=[];
 c.api=async url=>{requests.push(url);return data};
 await c.distributionPage(12);assert.match(requests[0],/group_id=7/);
 assert.match(element('content').innerHTML,/сумма долей может превышать 100%/);
 // A modal or focused filter postpones polling; it must not silently stop it.
 c.distScheduleRefresh(12,1,1);focus=true;
 let [id,fn]=timers.entries().next().value;timers.delete(id);fn();assert.equal(timers.size,1);
 c.location.pathname='/app/calls';[id,fn]=timers.entries().next().value;timers.delete(id);fn();assert.equal(timers.size,0);
 // A response arriving after logout must not render the former user's data.
 c.location.pathname='/app/reports/12';element('content').innerHTML='new-user';
 let finish;c.api=()=>new Promise(resolve=>finish=resolve);
 const pending=c.distributionPage(12);vm.runInContext('ME={id:2,role:"analyst"}',c);finish(data);await pending;
 assert.equal(element('content').innerHTML,'new-user');
 console.log('Distribution: fresh lazy load, 15 categories, paid consent, scoped charts, polling, stale-session protection passed');
})().catch(error=>{console.error(error);process.exitCode=1});
