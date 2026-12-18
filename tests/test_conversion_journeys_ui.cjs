const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const context={callBoolean:()=>'',callHref:(id)=>`<a>#${id}</a>`,esc:String,
 conversionPage:async()=>{},openCall:async()=>{},operatorPage:async()=>{},dashPage:async()=>{},
 SETTINGS_RENDERERS:{conversion:async()=>{}},ME:{role:'admin'},location:{pathname:'/app/calls/1'},
 api:async()=>({current_result:false,items:[{status:'open'}],days:2}),
 $:()=>null};
vm.createContext(context);
vm.runInContext(fs.readFileSync('app/static/conversion-journeys.js','utf8'),context);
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
 console.log('Conversion UI statuses and placement: passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
