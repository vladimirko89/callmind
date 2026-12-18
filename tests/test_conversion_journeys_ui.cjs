const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const context={callBoolean:()=>'',callHref:(id)=>`<a>#${id}</a>`,esc:String,
 conversionPage:async()=>{},openCall:async()=>{},operatorPage:async()=>{},dashPage:async()=>{},callsPageEnhanced:async()=>{},resetMainFilters:()=>{},
 SETTINGS_RENDERERS:{conversion:async()=>{}},ME:{role:'admin'},location:{pathname:'/app/calls/1'},
 api:async()=>({current_result:false,items:[{status:'open'}],days:2}),
 $:()=>null};
vm.createContext(context);
vm.runInContext(fs.readFileSync('app/static/conversion-journeys.js','utf8'),context);
context.URLSearchParams=URLSearchParams;
vm.runInContext(fs.readFileSync('app/static/app.js','utf8').match(/function conversionCallsPath\([\s\S]*?\n\}/)[0],context);
const sourceFilters=encodeURIComponent(JSON.stringify({date_from:'2026-12-01',conversion:'false',target:'false'}));
const delayedPath=new URL(context.conversionCallsPath(1,'delayed',sourceFilters),'https://example.test');
assert.equal(delayedPath.searchParams.get('appeal_result'),'delayed');
assert.equal(delayedPath.searchParams.get('conversion'),'false');
assert.equal(delayedPath.searchParams.get('target'),'false');
assert.equal(delayedPath.searchParams.get('criterion'),'all');
const card=(x)=>context.journeyCardHtml(x);
assert.match(card({current_result:true,items:[]}),/Результат: успешная конверсия в текущем разговоре/);
assert.match(card({current_result:false,items:[{status:'open'}]}),/В процессе определения/);
assert.doesNotMatch(card({current_result:false,items:[{status:'unsuccessful'}]}),/В процессе/);
assert.match(card({current_result:false,items:[{status:'delayed',confirmation_call_id:2}]}),/Итог: успешная конверсия, подтверждение <a>#2/);
assert.match(card({current_result:false,items:[{status:'expired',confirmation_call_id:1}]}),/Итог: не успешная конверсия, подтверждение <a>#1/);
assert.doesNotMatch(card({current_result:false,items:[]}),/<button|<input/);
(async()=>{
 let placement;
 context.$=(selector)=>selector==='#content .emotion-card'?{insertAdjacentHTML:(where,html)=>{placement=where;assert.match(html,/Итог обращения/);}}:null;
 await context.openCall(1);
 assert.equal(placement,'beforebegin');
 const feature={insertAdjacentHTML:(where,html)=>{placement=where;assert.match(html,/По умолчанию 2 дня/);}};
 await context.SETTINGS_RENDERERS.conversion({querySelector:()=>feature});
 assert.equal(placement,'afterend');
 const nodes=new Map();
 const browser={sessionStorage:{getItem:()=>''},window:{},setInterval:()=>0,
  document:{querySelector:(selector)=>{if(!nodes.has(selector))nodes.set(selector,{innerHTML:'',insertAdjacentHTML:()=>{}});return nodes.get(selector);}},
  URLSearchParams,location:{pathname:'/app/conversion',search:''},history:{replaceState:()=>{}},
  header:()=>{},updateFilterResultCount:()=>{}};
 vm.createContext(browser);
 // Load the complete bundle: catches top-level errors and overridden renderers.
 vm.runInContext(fs.readFileSync('app/static/app.js','utf8'),browser);
 vm.runInContext("header=()=>{};updateFilterResultCount=()=>{};installExportAction=()=>{};ME={role:'admin'};",browser);
 browser.api=async(path)=>path.startsWith('/api/conversion')?{
  totals:{total_calls:10,target_calls:8,immediate_calls:3,delayed_calls:2,converted_calls:5,conversion_rate:62.5},
  rows:[{operator_id:1,operator:'One',total_calls:10,target_calls:8,immediate_calls:3,delayed_calls:2,converted_calls:5,conversion_rate:62.5}],
  available_operators:[{id:1,name:'One'}]
 }:{operators:[],topics:[]};
 await vm.runInContext("conversionPage('date_from=2026-12-01&date_to=2026-12-02')",browser);
 const rendered=nodes.get('#content').innerHTML;
 assert.match(rendered,/<th>Успех сразу<\/th>/);
 assert.match(rendered,/<th>После перезвона<\/th>/);
 assert.match(rendered,/5 · 62.5%/);
 assert.match(rendered,/appeal_result=immediate/);
 assert.match(rendered,/appeal_result=delayed/);
 vm.runInContext(fs.readFileSync('app/static/settings-pages.js','utf8'),browser);
 browser.api=async()=>({analysis_context_enabled:'0',analysis_context_days:'5',prompt_previous_context:'CUSTOM CONTEXT <rules>'});
 const settingsBox={innerHTML:'',querySelector:selector=>browser.document.querySelector(selector)};browser.settingsBox=settingsBox;
 await vm.runInContext('renderPromptsSettings(settingsBox)',browser);
 assert.match(settingsBox.innerHTML,/только краткий пересказ/);
 assert.match(settingsBox.innerHTML,/id="analysis_context_days"[^>]*value="5"/);
 assert.doesNotMatch(settingsBox.innerHTML,/id="analysis_context_enabled"[^>]*checked/);
 assert.match(settingsBox.innerHTML,/id="field_prompt_previous_context"/);
 assert.match(settingsBox.innerHTML,/CUSTOM CONTEXT &lt;rules&gt;/);
 assert.equal(nodes.get('#field_prompt_previous_context').rows,14);
 assert.equal(nodes.get('#field_prompt_previous_context').maxLength,30000);
 browser.document.querySelector('#analysis_context_enabled').checked=true;
 browser.document.querySelector('#analysis_context_days').value='3';
 browser.document.querySelectorAll=()=>[{id:'field_prompt_intro',value:'Keep my prompt'},{id:'field_prompt_previous_context',value:'Edited context'}];
 let saved;
 browser.settingsPost=async(btn,payload)=>{saved=payload};
 await browser.savePromptSettings({});
 assert.equal(saved.analysis_context_enabled,'1');
 assert.equal(saved.analysis_context_days,'3');
 assert.equal(saved.prompt_intro,'Keep my prompt');
 assert.equal(saved.prompt_previous_context,'Edited context');
 vm.runInContext("ME={role:'supervisor'}",browser);
 await browser.renderPromptsSettings(settingsBox);
 assert.doesNotMatch(settingsBox.innerHTML,/id="field_prompt_previous_context"/);
 console.log('Conversion UI statuses and placement: passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
