const appScripts=require('./app_scripts.cjs');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');

const nodes=new Map(),requests=[];
const ctx={URLSearchParams,sessionStorage:{getItem:()=>''},window:{},setInterval:()=>0,
 location:{pathname:'/app/conversion',search:''},history:{state:{},replaceState:()=>{}},
 document:{querySelector:selector=>{if(!nodes.has(selector))nodes.set(selector,{innerHTML:'',insertAdjacentHTML:()=>{}});return nodes.get(selector)},querySelectorAll:()=>[]}};
vm.createContext(ctx);
appScripts.load(ctx);
vm.runInContext(fs.readFileSync('app/static/conversion-ui.js','utf8'),ctx);
vm.runInContext('header=()=>{};updateFilterResultCount=()=>{};installExportAction=()=>{};ME={role:"admin"}',ctx);
ctx.api=async path=>{requests.push(path);return path.startsWith('/api/conversion')?{
 totals:{total_calls:2,target_calls:2,converted_calls:1,conversion_rate:50,sale_amount:0},
 rows:[{operator_id:2,operator:'Сотрудник',total_calls:2,target_calls:2,converted_calls:1,conversion_rate:50,upsell_offered:0,upsell_success:0,sale_amount:0}],
 available_operators:[{id:2,name:'Сотрудник'}]
}:{operators:[],topics:[]}};

(async()=>{
 await ctx.conversionPage('date_from=2026-12-01&direction=incoming');
 const html=nodes.get('#content').innerHTML;
 assert.match(html,/class="conversion-help-trigger"[^>]*onclick="showCallConversionHelp\(\)"/);
 assert.match(html,/<div class="metrics conversion-metrics">/);
 assert.equal((html.match(/<div class="metric">/g)||[]).length,5);
 assert.match(html,/<label>Средняя конверсия<\/label><strong>50%<\/strong>/);
 assert.ok(html.indexOf('<label>Средняя конверсия</label>')<html.indexOf('<label>Сумма продаж</label>'));
 assert.match(html,/Конверсия звонков <span class="new-sticker">new<\/span> <span aria-hidden="true">ⓘ<\/span>/);
 assert.match(ctx.navItemHtml(['/app/conversion','💰','Конверсия','conversion']),/<span>Конверсия<\/span><span class="new-sticker">new<\/span>/);
 assert.doesNotMatch(html,/<h3>Конверсия звонков<\/h3>|Готовые целевые звонки выбранного периода|<div class="card filter-result-count"/);
 assert.doesNotMatch(html,/Основной показатель|Обращения по сотрудникам|Обращения ·/);
 assert.ok(requests.some(path=>path.includes('include_appeals=false')));
 let popup='';ctx.modal=value=>popup=value;
 ctx.showCallConversionHelp();
 assert.match(popup,/успешные целевые звонки ÷ все целевые звонки × 100%/);
 assert.match(popup,/повторном контакте/);
 assert.match(popup,/50%/);
 assert.equal(ctx.conversionPercent(50),'50%');
 console.log('Conversion page shows five metrics and explains call conversion: passed');
})().catch(error=>{console.error(error);process.exitCode=1});
