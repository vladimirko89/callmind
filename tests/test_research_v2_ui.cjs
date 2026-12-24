const appScripts=require('./app_scripts.cjs');
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const nodes=new Map();
const b={console,URLSearchParams,Date,Map,Set,location:{pathname:'/app/research/12',search:''},history:{replaceState:()=>{}},
  sessionStorage:{getItem:()=>''},window:{},setInterval:()=>0,setTimeout:()=>0,clearTimeout:()=>{},alert:()=>{},
  document:{querySelector:s=>nodes.get(s)||null,querySelectorAll:()=>[]}};
vm.createContext(b);appScripts.load(b);
vm.runInContext(fs.readFileSync('app/static/research.js','utf8'),b);
vm.runInContext("ME={role:'admin',features:{research:true}};header=()=>{};",b);
const report={id:12,pipeline_version:2,status:'ready',name:'Топ-10 услуг',question:'Какие услуги не оказываем?',date_from:'2026-12-01',date_to:'2026-12-20',eligible_call_count:10000,
 filters:{all_operators:true,target:'true',conversion:'false',min_duration:30},summary:{summary:'Подтверждённый ответ',findings:[],recommendations:[],limitations:[]},
 analytics:{version:2,processed:10000,relevant:400,irrelevant:9500,insufficient:100,failed:0,top_limit:10,category_count:1,
 categories:[{key:'a'.repeat(32),name:'МРТ сердца <script>',count:123,pct:30.75}],operators:[],weekly:[]},
 billing:{reserved_amount:100,captured_amount:100,price_per_minute:.11,eligible_seconds:1000}};
nodes.set('#content',{innerHTML:''});b.api=async()=>report;
(async()=>{
 await b.researchDetailPage(12);const html=nodes.get('#content').innerHTML;
 assert.match(html,/Ответ на исследовательский вопрос/);assert.match(html,/>Результаты</);
 assert.match(html,/Недостаточно доказательств/);assert.match(html,/Не относится к вопросу/);
 assert.match(html,/МРТ сердца &lt;script&gt;/);assert.doesNotMatch(html,/<script>/);
 assert.doesNotMatch(html,/Подтвердить и обработать|Распределение причин/);
 assert.match(html,/Целевой звонок/);assert.match(html,/Длительность от/);
 const form=b.researchExtraFilters([{name:'Диагностика'}]);
 for(const key of ['target','conversion','emotion','upsell_offered','upsell_success','min_duration','max_duration','q','topic']){
  assert.match(form,new RegExp('researchFilter_'+key));nodes.set('#researchFilter_'+key,{value:key==='conversion'?'false':''});
 }
 assert.equal(b.researchExtraFilterPayload().conversion,'false');assert.match(form,/oninput="resetResearchPreview/);
 assert.equal(b.researchBillingCost({status:'awaiting_categories',billing:{reserved_amount:100,captured_amount:0}}),100);
 assert.equal(b.researchBillingCost({status:'ready_partial',billing:{reserved_amount:100,captured_amount:60}}),60);
 const table=b.researchCallsTable({items:[{id:1,call_id:1,phone:'—',facts:[{name:'Услуга А',reason:'Подтверждено',evidence:'Точная цитата'},{name:'Услуга Б',reason:'Подтверждено',evidence:'Вторая цитата'}]}],page:1,pages:1,total:1},12);
 assert.match(table,/Услуга А/);assert.match(table,/Услуга Б/);
 if(process.env.RESEARCH_PREVIEW_PATH)fs.writeFileSync(process.env.RESEARCH_PREVIEW_PATH,html);
 console.log('Research v2 UI: answer, multiple evidence, filters, escaping, billing labels passed');
})().catch(e=>{console.error(e);process.exitCode=1});
