const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const ctx={URLSearchParams,location:{search:'?direction=incoming&date_from=2026-12-19'},
 esc:s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
 numberedPagination:(data,action)=>action(2)};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync('app/static/conversion-appeals.js','utf8'),ctx);
const data={totals:{total_appeals:2,converted_appeals:1,closed_appeals:1,pending_appeals:1,appeal_conversion_rate:100},
 operators:[{operator_id:1,operator:'<script>bad</script>',total_appeals:2,pending_appeals:1,converted_appeals:1,appeal_conversion_rate:100,closed_by_operator:0}],
 items:[{id:1,source_call_id:1,started_at:'2026-12-19T10:00:00',direction:'incoming',source_operator:'<img onerror=bad>',call_ids:[1,2],status:'converted',closing_call_id:2,closing_operator:'Закрывший'}],state:'converted',page:1,pages:2,total:30};
const primary=ctx.renderAppealOverview(data),detail=ctx.renderAppealDetails(data);
assert.match(primary,/Основной показатель/);assert.match(primary,/100%/);assert.match(primary,/В работе/);
assert.match(detail,/Лично завершил успешно/);assert.match(detail,/Конверсия начатых/);
assert.match(detail,/href="\/app\/calls\/2"/);assert.doesNotMatch(detail,/<script>|<img/);
assert.match(detail,/conversionPage\(appealQuery\(2,'converted'\)\)/);
assert.equal(ctx.appealPercent(null),'—');assert.equal(ctx.appealPercent(0),'0%');
assert.equal(new URLSearchParams(ctx.appealQuery(2,'pending')).get('direction'),'incoming');
assert.equal(new URLSearchParams(ctx.appealQuery(2,'pending')).get('appeal_page'),'2');
console.log('Appeal UI: primary rate, pending, separate operator credit, drilldown, pagination and escaping passed');
