const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');

const nodes=new Map();
const ctx={sessionStorage:{getItem:()=>''},window:{},setInterval:()=>0,URLSearchParams,
 location:{pathname:'/app/calls',search:'?criterion=missed&date_from=2026-12-20&phone=7999&topic=Запись'},
 history:{replaceState:()=>{}},document:{querySelector:s=>{if(!nodes.has(s))nodes.set(s,{innerHTML:''});return nodes.get(s)},querySelectorAll:()=>[]}};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync('app/static/app.js','utf8'),ctx);
vm.runInContext("ME={role:'admin'}",ctx);

const params=ctx.mainCallsParams(1,false);
assert.equal(params.get('criterion'),'missed');
assert.equal(params.has('topic'),false);
assert.equal(ctx.mainCallsApiPath(params),'/api/missed-calls?page=1&page_size=100&date_from=2026-12-20&phone=7999');
ctx.renderMissedMainCalls({items:[{phone:'79991112233',started_at:'2026-12-20T13:40:00',operator:'—',callback_call_id:31,callback_minutes:20,callback_operator:'Оператор <script>'}],sync_error:''});
const html=nodes.get('#callsTable').innerHTML;
assert.match(html,/Пропущен/);
assert.match(html,/href="\/app\/clients\/79991112233"/);
assert.match(html,/href="\/app\/calls\/31"/);
assert.match(html,/Оператор &lt;script&gt;/);
assert.doesNotMatch(html,/<script>/);
assert.doesNotMatch(fs.readFileSync('app/static/app.js','utf8'),/direct\.splice\(1,0,\['\/app\/missed-calls'/);
console.log('Missed calls use the Calls status filter and render safely: passed');
