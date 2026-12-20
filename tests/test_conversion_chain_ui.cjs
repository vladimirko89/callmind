const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const nodes=new Map();
const browser={sessionStorage:{getItem:()=>''},window:{},setInterval:()=>0,
 document:{querySelector:(selector)=>{if(!nodes.has(selector))nodes.set(selector,{innerHTML:'',value:'',insertAdjacentHTML:()=>{}});return nodes.get(selector);},querySelectorAll:()=>[]},
 URLSearchParams,location:{pathname:'/app/conversion',search:''},history:{replaceState:()=>{}},alert:()=>{}};
vm.createContext(browser);
vm.runInContext(fs.readFileSync('app/static/app.js','utf8'),browser);
vm.runInContext(fs.readFileSync('app/static/conversion-appeals.js','utf8'),browser);
vm.runInContext("header=()=>{};updateFilterResultCount=()=>{};installExportAction=()=>{};ME={role:'admin'};",browser);
vm.runInContext(fs.readFileSync('app/static/settings-pages.js','utf8'),browser);

(async()=>{
 browser.api=async(path)=>path.startsWith('/api/conversion')?{
  totals:{total_calls:2,target_calls:2,converted_calls:1,conversion_rate:50,sale_amount:1500},
  rows:[{operator_id:2,operator:'Закрывший',total_calls:1,target_calls:1,converted_calls:1,conversion_rate:100}],
  available_operators:[{id:2,name:'Закрывший'}]
 }:{operators:[],topics:[]};
 for(const direction of ['', 'incoming', 'outgoing']){
  await vm.runInContext(`conversionPage('date_from=2026-12-01&direction=${direction}')`,browser);
  const html=nodes.get('#content').innerHTML;
  assert.match(html,new RegExp(`<option value="${direction}" selected>`));
  const filters=encodeURIComponent(JSON.stringify({direction,date_from:'2026-12-01'}));
  const path=new URL(browser.conversionCallsPath(2,'conversion',filters),'https://example.test');
  assert.equal(path.searchParams.get('direction')||'',direction);
  assert.equal(path.searchParams.get('criterion'),'all');
  assert.equal(path.searchParams.get('conversion'),'true');
  assert.match(html,/Всего звонков/);
  assert.doesNotMatch(html,/только входящие|appeal_result|Конверсия позже/);
 }
 const phone='79991112233';
 browser.api=async()=>({phone,notes:[{id:1,note:'Заметка',created_at:'2026-12-19T10:00:00Z'}],calls:[{
  id:12345,operator_id:2,operator:'Закрывший',topic:'Запись',started_at:'2026-12-19T10:00:00Z',direction:'outgoing',
  summary:'Записался <script>alert(1)</script>',duration:75,status:'processed',analysis_version:4,conversion_success:true
 }]});
 await browser.clientPage(phone);
 const page=nodes.get('#content').innerHTML, table=nodes.get('#callsTable').innerHTML;
 assert.ok(page.indexOf('callsTable')<page.indexOf('Заметки по номеру'));
 assert.doesNotMatch(page,/class="two"/);
 assert.match(table,/<th>Краткий пересказ<\/th>/);
 assert.match(table,/Записался &lt;script&gt;/);
 assert.doesNotMatch(table,/<script>/);
 assert.match(table,/class="chain-call-link"/);
 assert.match(table,/tag good">Да/);

 browser.settingsCommon=async()=>({conversion_chain_days:1,conversion_chain_calls:2});
 browser.api=async()=>({prompts:{},prompt_meta:{}});
 const box={innerHTML:''};
 await browser.renderConversionSettings(box);
 assert.match(box.innerHTML,/id="conversion_chain_days"[^>]*value="1"/);
 assert.match(box.innerHTML,/id="conversion_chain_calls"[^>]*value="2"/);
 vm.runInContext("ME={role:'supervisor'}",browser);
 await browser.renderConversionSettings(box);
 assert.match(box.innerHTML,/id="conversion_chain_days"[^>]*disabled/);
 assert.match(box.innerHTML,/id="conversion_chain_calls"[^>]*disabled/);
 vm.runInContext("ME={role:'admin'}",browser);
 nodes.set('#conversion_chain_days',{value:'2'});
 nodes.set('#conversion_chain_calls',{value:'1'});
 nodes.set('#conversion_enabled',{checked:true});
 browser.document.querySelectorAll=()=>[{dataset:{key:'prompt_conversion'},value:'Custom'}];
 browser.withButton=async(btn,label,fn)=>fn();browser.settingsRefreshFeatures=async()=>{};
 const saved=[];
 browser.api=async(path,options)=>saved.push({path,body:JSON.parse(options.body)});
 await browser.saveConversionSettings({});
 assert.equal(saved.length,1);
 assert.equal(saved[0].body.conversion_chain_days,2);
 assert.equal(saved[0].body.conversion_chain_calls,1);
 assert.equal(saved[0].body.prompt_conversion,'Custom');
 const css=fs.readFileSync('app/static/app.css','utf8');
 assert.match(css,/\.call-detail-links a\{[^}]*min-height:48px/);
 assert.match(fs.readFileSync('app/static/app.js','utf8'),/👤 Цепочка разговоров/);
 console.log('Conversion directions, chain layout, escaping and admin settings: passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
