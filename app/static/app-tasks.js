// Callback task workspace.
// --- Simplified callback-task workspace ---
const TASK_VIEW_LABELS_V2={active:'Требуют контакта',review:'На проверке',closed:'Закрытые'};
const TASK_V2_FILTER_FIELDS={tk_q:'q',tk_operator:'operator',tk_age:'age',tk_auto_created:'auto_created'};
const TASK_V2_MUTATING=new Set();
let TASK_V2_ROWS=[];
let TASK_V2_BULK_MUTATING=false;

Object.assign(TASK_STATUS_LABELS,{
 active:'Требует контакта',
 pending_confirmation:'На проверке',
 cancel_requested:'На проверке',
 done:'Закрыта',
 cancelled:'Закрыта',
});

function taskIsManagerV2(){return !!ME&&['admin','supervisor'].includes(ME.role)}
function taskCanManageV2(){return !!ME&&(ME.role!=='analyst'||ME.permissions?.manage_tasks!==false)}
function taskCanDeleteV2(){return !!ME&&ME.role==='admin'}
function taskStateV2(status){
 if(['active','new','planned','in_progress'].includes(status))return 'active';
 if(['pending_confirmation','cancel_requested'].includes(status))return 'review';
 if(['done','cancelled'].includes(status))return 'closed';
 return 'active';
}
function taskHistoryStatusLabelV2(status){
 if(['active','new','planned','in_progress'].includes(status))return 'Требует контакта';
 return TASK_STATUS_LABELS[status]||status;
}
function taskNormalizeParamsV2(page=null){
 const source=new URLSearchParams(location.search),result=new URLSearchParams();
 let view=source.get('view');
 if(!TASK_VIEW_LABELS_V2[view]){
  const legacy=source.get('status');
  view=['pending_confirmation','cancel_requested'].includes(legacy)?'review':(['done','cancelled'].includes(legacy)?'closed':'active');
 }
 result.set('view',view);
 for(const key of ['q','operator','age','auto_created']){
  const value=source.get(key);if(value)result.set(key,value);
 }
 result.set('page',String(Math.max(1,Number(page??source.get('page')??1)||1)));
 result.set('page_size','25');
 return result;
}
function taskParamsFromControlsV2(){
 const p=taskNormalizeParamsV2(1);
 for(const [id,key] of Object.entries(TASK_V2_FILTER_FIELDS)){
  const value=$('#'+id)?.value||'';if(value)p.set(key,value);else p.delete(key);
 }
 return p;
}
function taskAgeLabelV2(seconds){
 const value=Math.max(0,Number(seconds)||0);
 if(value<3600)return 'Меньше часа';
 if(value<86400)return `${Math.floor(value/3600)} ч`;
 const days=Math.floor(value/86400);
 if(days===1)return '1 день';
 if(days<5)return `${days} дня`;
 return `${days} дней`;
}
function taskAgeHtmlV2(t){
 const closed=taskStateV2(t.status)==='closed';
 let seconds=Number(t.age_seconds);
 if(!Number.isFinite(seconds))seconds=Math.max(0,(Date.now()-new Date(t.created_at).getTime())/1000);
 const main=closed?`Закрыта ${taskDate(t.completed_at||t.updated_at)}`:`Открыта ${taskAgeLabelV2(seconds)}`;
 return `<div class="task-age"><b>${main}</b></div>`;
}
function taskStatusTagV2(t){
 const state=taskStateV2(t.status),tone=state==='closed'?'good':(state==='review'?'warning':'');
 const stateLabel={active:'Требует контакта',review:'На проверке',closed:'Закрыта'}[state]||'Требует контакта';
 let detail='';
 if(t.status==='pending_confirmation')detail='Сообщено о выполнении';
 if(t.status==='cancel_requested')detail='Запрошена отмена';
 return `<span class="tag task-status ${tone}">${stateLabel}</span>${detail?`<small class="task-substate">${detail}</small>`:''}`;
}
function taskClosureHtmlV2(t){
 if(taskStateV2(t.status)!=='closed')return '';
 let label=t.closure_label||'';
 if(!label)label=t.status==='cancelled'?'Неактуальна':(['system_call','historical_cleanup_call'].includes(t.completion_source)?'Состоялся последующий контакт':'Закрыта вручную');
 return `<small class="task-closure"><b>${esc(label)}</b></small>`;
}
function taskAuditMetaV2(t){
 const parts=[];
 if(t.analyst_comment)parts.push(`<small class="task-comment"><b>${esc(t.status_changed_by||'Комментарий')}:</b> ${esc(t.analyst_comment)}</small>`);
 if(t.completion_source==='analyst_completed'&&t.status_changed_by&&!t.analyst_comment)parts.push(`<small class="task-proof">Закрыл: ${esc(t.status_changed_by)}</small>`);
 if(t.completed_by_call_id)parts.push(`<small class="task-proof">Контакт подтверждён разговором <a href="/app/calls/${t.completed_by_call_id}" onclick="spaLink(event,'/app/calls/${t.completed_by_call_id}')">#${t.completed_by_call_id}</a>${t.completed_by_call_started_at?' · '+taskDate(t.completed_by_call_started_at):''}</small>`);
 else if(t.confirmed_by)parts.push(`<small class="task-proof">Подтвердил: ${esc(t.confirmed_by)}${t.confirmed_at?' · '+taskDate(t.confirmed_at):''}</small>`);
 return parts.join('');
}
function taskTabsHtmlV2(x,p){
 const current=p.get('view')||'active',counts=x.view_counts||{};
 return `<nav class="task-tabs" aria-label="Состояния задач">${Object.entries(TASK_VIEW_LABELS_V2).map(([key,label])=>`<button type="button" class="task-tab ${current===key?'active':''}" aria-pressed="${current===key}" onclick="taskSetViewV2('${key}')"><span>${label}</span><b>${Number(counts[key]??(current===key?x.total:0)).toLocaleString('ru-RU')}</b></button>`).join('')}</nav>`;
}
function taskFiltersHtmlV2(d,p){
 return `<div id="tk_filters" class="card section-filters tasks-filters"><h3>Поиск и фильтры</h3><div class="filter-grid task-filter-main"><label>Поиск<input id="tk_q" value="${esc(p.get('q')||'')}" placeholder="Обещание, описание или телефон"></label><label>Оператор<select id="tk_operator"><option value="">Все операторы</option>${operatorOptions(d.operators,p.get('operator'))}</select></label><label>Возраст задачи<select id="tk_age"><option value="">Любой</option><option value="0_1" ${p.get('age')==='0_1'?'selected':''}>До суток</option><option value="1_3" ${p.get('age')==='1_3'?'selected':''}>1–3 дня</option><option value="3_7" ${p.get('age')==='3_7'?'selected':''}>3–7 дней</option><option value="7_plus" ${p.get('age')==='7_plus'?'selected':''}>Больше недели</option></select></label><label>Источник<select id="tk_auto_created"><option value="">Все</option><option value="true" ${p.get('auto_created')==='true'?'selected':''}>Создана ИИ</option><option value="false" ${p.get('auto_created')==='false'?'selected':''}>Создана вручную</option></select></label></div><div class="filter-actions"><button type="button" class="primary" onclick="taskApplyFiltersV2(this)">Применить</button><button type="button" class="outline" onclick="taskResetFiltersV2()">Сбросить</button></div></div>`;
}
function taskBulkControlsV2(manager,view='active'){
 if(!manager)return '';
 let actions='';
 if(view==='closed')actions=`<button type="button" class="primary" onclick="bulkTaskStatusV2(this,'active')">Вернуть к исполнению</button>`;
 else if(view==='review')actions=`<span class="hint">Подтверждайте запросы по отдельности — причины у них могут различаться.</span><button type="button" class="outline" onclick="bulkTaskStatusV2(this,'active')">Вернуть к исполнению</button>`;
 else actions=`<button type="button" class="primary task-bulk-action" onclick="bulkTaskStatusV2(this,'done')">Закрыть</button><button type="button" class="outline task-bulk-action" onclick="bulkTaskDecisionV2()">Неактуальны</button>`;
 return `<div class="card task-bulk task-bulk-simple"><b>Выбранные задачи</b>${actions}<span id="taskSelectionCount" class="hint">Выбрано: 0</span></div>`;
}
function taskActionButtonsV2(t,manager){
 const state=taskStateV2(t.status),id=Number(t.id),buttons=[];
 if(manager){
  if(state==='active')buttons.push(`<button type="button" data-task-id="${id}" class="primary mini-action" onclick="taskDecisionV2(${id},'done',false)">Закрыть</button>`,`<button type="button" data-task-id="${id}" class="outline mini-action" onclick="taskDecisionV2(${id},'cancelled',true)">Неактуальна</button>`);
  if(t.status==='pending_confirmation')buttons.push(`<button type="button" data-task-id="${id}" class="primary mini-action" onclick="taskDecisionV2(${id},'done',false)">Подтвердить</button>`,`<button type="button" data-task-id="${id}" class="outline mini-action" onclick="taskStatusV2(this,${id},'active','Возвращаем…')">Вернуть</button>`);
  if(t.status==='cancel_requested')buttons.push(`<button type="button" data-task-id="${id}" class="primary mini-action" onclick="taskDecisionV2(${id},'cancelled',true)">Подтвердить</button>`,`<button type="button" data-task-id="${id}" class="outline mini-action" onclick="taskStatusV2(this,${id},'active','Возвращаем…')">Вернуть</button>`);
  if(state==='closed')buttons.push(`<button type="button" data-task-id="${id}" class="outline mini-action" onclick="taskStatusV2(this,${id},'active','Открываем…')">Открыть снова</button>`);
 }else if(state==='active'&&taskCanManageV2()){
  buttons.push(`<button type="button" data-task-id="${id}" class="primary mini-action" onclick="taskStatusV2(this,${id},'done','Закрываем…')">Контакт выполнен</button>`,`<button type="button" data-task-id="${id}" class="outline mini-action" onclick="taskDecisionV2(${id},'cancel_requested',true)">Неактуальна</button>`);
 }
 buttons.push(`<button type="button" data-task-id="${id}" class="ghost-btn mini-action" onclick="taskHistoryV2(this,${id})">История</button>`);
 if(taskCanDeleteV2())buttons.push(`<details class="task-more"><summary aria-label="Другие действия">⋯</summary><button type="button" data-task-id="${id}" class="danger mini-action" onclick="deleteTaskV2(this,${id})">Удалить</button></details>`);
 return `<div class="task-row-actions">${buttons.join('')}</div>`;
}
function taskRowV2(t,manager){
 const state=taskStateV2(t.status),id=Number(t.id),select=manager?`<td class="task-select"><input class="task-check" type="checkbox" value="${id}" aria-label="Выбрать задачу ${id}" onchange="updateTaskSelection()"></td>`:'';
 const phone=t.phone!=='Номер не определён'?`<a href="/app/clients/${encodeURIComponent(t.phone)}" onclick="event.preventDefault();go('/app/clients/${encodeURIComponent(t.phone)}')">${esc(t.phone)}</a>`:esc(t.phone);
 const source=t.call_id?`<a href="/app/calls/${t.call_id}" onclick="spaLink(event,'/app/calls/${t.call_id}')">Разговор #${t.call_id}</a><small>${taskDate(t.call_started_at)}</small>`:`<span>Ручная задача</span><small>${taskDate(t.created_at)}</small>`;
 return `<tr class="task-state-${state}">${select}<td class="task-client">${phone}<small>${t.auto_created?'Создана ИИ':'Создана вручную'}</small></td><td class="task-operator">${esc(t.operator)}</td><td class="task-promise"><b>${esc(t.title||'Связаться с клиентом')}</b>${t.description?`<small>${esc(t.description)}</small>`:''}${t.evidence?`<blockquote>${esc(t.evidence)}</blockquote>`:''}</td><td class="task-source">${source}</td><td class="task-age-cell">${taskAgeHtmlV2(t)}</td><td class="task-state-actions">${taskStatusTagV2(t)}${taskClosureHtmlV2(t)}${taskAuditMetaV2(t)}${taskActionButtonsV2(t,manager)}</td></tr>`;
}
function renderTaskPageV2(x,d,p){
 TASK_PAGE=Number(x.page||p.get('page')||1);TASK_V2_ROWS=x.items||[];OPS=d.operators||[];if($('#ncount'))$('#ncount').textContent=d.notifications??$('#ncount').textContent;
 const manager=taskIsManagerV2(),cols=manager?7:6,create=taskCanManageV2()?'<button type="button" class="primary" onclick="newTask()">＋ Создать задачу</button>':'';
 $('#content').innerHTML=`<div class="tasks-page"><div class="call-head"><p class="tasks-principle-hint">Задачи создаются автоматически, когда в разговоре зафиксирована обязанность компании повторно связаться с клиентом. Если позже состоялся содержательный звонок с этим клиентом от любого оператора, задача закрывается автоматически. Пользователь также может отметить её выполненной или запросить отмену; отмену подтверждает руководитель или администратор.</p>${create}</div>${taskTabsHtmlV2(x,p)}${taskFiltersHtmlV2(d,p)}<div class="card task-result-count"><b>Найдено задач: ${Number(x.total||0).toLocaleString('ru-RU')}</b></div>${taskBulkControlsV2(manager,p.get('view')||'active')}<div class="table-card tasks-table tasks-table-simple"><table><thead><tr>${manager?'<th class="task-select"><input type="checkbox" aria-label="Выбрать все задачи" onchange="toggleAllTasks(this.checked)"></th>':''}<th>Клиент</th><th>Оператор</th><th>Что обещано</th><th>Исходный разговор</th><th>Возраст</th><th>Состояние и действия</th></tr></thead><tbody>${TASK_V2_ROWS.map(t=>taskRowV2(t,manager)).join('')||`<tr><td colspan="${cols}" class="empty-state">Задач по выбранным условиям нет.</td></tr>`}</tbody></table></div>${numberedPagination(x,n=>`taskLoadPageV2(${n})`)}</div>`;
}
function setTaskTableLoadingV2(show){
 const page=$('.tasks-page'),tbody=$('.tasks-table tbody');if(!page||!tbody)return;
 if(show){
  const cols=taskIsManagerV2()?7:6;tbody.innerHTML=`<tr><td colspan="${cols}"><div class="tasks-table-loading"><span class="page-loader-spinner"></span><span><b>Загружаем задачи…</b><small>Применяем выбранные условия</small></span></div></td></tr>`;
  page.querySelectorAll('button').forEach(btn=>{btn.dataset.taskWasDisabled=btn.disabled?'1':'0';btn.disabled=true});
 }else page.querySelectorAll('button[data-task-was-disabled]').forEach(btn=>{btn.disabled=btn.dataset.taskWasDisabled==='1';delete btn.dataset.taskWasDisabled});
}
function setTaskLoadErrorV2(message){
 const tbody=$('.tasks-table tbody');if(!tbody)return;const cols=taskIsManagerV2()?7:6;
 tbody.innerHTML=`<tr><td colspan="${cols}"><div class="notice warning">Не удалось загрузить задачи: ${esc(message)}</div></td></tr>`;
}
async function taskLoadV2(p,historyMode='replace'){
 if(FILTER_CONTROLLER)FILTER_CONTROLLER.abort();const controller=new AbortController();FILTER_CONTROLLER=controller;
 if(historyMode==='push')history.pushState({},'',location.pathname+'?'+p.toString());else if(historyMode==='replace')history.replaceState({},'',location.pathname+'?'+p.toString());
 setTaskTableLoadingV2(true);
 try{
  const [x,d]=await Promise.all([api('/api/tasks?'+p.toString(),{signal:controller.signal}),cachedApi('/api/dashboard')]);
  if(FILTER_CONTROLLER!==controller)return false;
  if(Number(x.page)>0&&String(x.page)!==p.get('page')){p.set('page',String(x.page));history.replaceState({},'',location.pathname+'?'+p.toString())}
  renderTaskPageV2(x,d,p);return true;
 }catch(e){if(e?.name==='AbortError')return false;setTaskLoadErrorV2(e?.message||'Ошибка загрузки');return false}
 finally{if(FILTER_CONTROLLER===controller){FILTER_CONTROLLER=null;setTaskTableLoadingV2(false)}}
}
tasksPage=async function(page=null){
 header('Задачи','Контроль обязательных повторных контактов с клиентами','tasks');
 const p=taskNormalizeParamsV2(page);history.replaceState({},'',location.pathname+'?'+p.toString());
 const [x,d]=await Promise.all([api('/api/tasks?'+p.toString()),cachedApi('/api/dashboard')]);renderTaskPageV2(x,d,p);
};
async function taskSetViewV2(view){const p=taskNormalizeParamsV2(1);p.set('view',TASK_VIEW_LABELS_V2[view]?view:'active');return taskLoadV2(p,'push')}
async function taskApplyFiltersV2(){return taskLoadV2(taskParamsFromControlsV2(),'replace')}
async function taskResetFiltersV2(){const current=taskNormalizeParamsV2(1),p=new URLSearchParams({view:current.get('view')||'active',page:'1',page_size:'25'});return taskLoadV2(p,'replace')}
async function taskLoadPageV2(page){return taskLoadV2(taskNormalizeParamsV2(page),'push')}
async function taskReloadCurrentV2(){return taskLoadV2(taskNormalizeParamsV2(),null)}

newTask=async function(phone='',operatorId='',callId=null){
 if(!taskCanManageV2())return alert('Изменение задач отключено администратором');
 if(!OPS.length){try{const d=await cachedApi('/api/dashboard');OPS=d.operators||[]}catch(e){return alert(e.message)}}
 const selected=Number(operatorId)||0,options=OPS.map(o=>`<option value="${o.id}" ${Number(o.id)===selected?'selected':''}>${esc(o.name)}</option>`).join('');
 modal(`<h2>Новая задача</h2><p class="hint">Создайте обязательство связаться с клиентом.</p><div class="form task-manual-form"><label>Телефон клиента<input id="tp" value="${esc(phone)}" placeholder="Например, 79991234567" required></label><label>Оператор<select id="top" required><option value="">Выберите оператора</option>${options}</select></label><label>Что нужно сделать<textarea id="tdesc" placeholder="Например: сообщить клиенту результат согласования" required></textarea></label><input id="tcall" type="hidden" value="${callId?Number(callId):''}"><button class="primary" ${OPS.length?'':'disabled'} onclick="saveTask(this)">Создать задачу</button></div>`);
};
saveTask=async function(btn){
 const phone=$('#tp')?.value.trim()||'',operatorId=Number($('#top')?.value||0),description=$('#tdesc')?.value.trim()||'',callId=Number($('#tcall')?.value||0);
 if(!phone)return alert('Укажите номер клиента');if(!operatorId)return alert('Выберите оператора');if(!description)return alert('Опишите, что нужно сделать');
 await withButton(btn,'Создаём…',async()=>{try{
  await api('/api/tasks',{method:'POST',body:JSON.stringify({title:'Связаться с клиентом',phone,operator_id:operatorId,call_id:callId||null,description})});
  closeModal();const p=taskNormalizeParamsV2(1);p.set('view','active');await taskLoadV2(p,'replace');
 }catch(e){alert(e?.message||'Не удалось создать задачу')}});
};

async function taskRefreshContextV2(){
 const match=location.pathname.match(/^\/app\/calls\/(\d+)$/);
 if(match)return openCall(Number(match[1]));
 return taskReloadCurrentV2();
}
async function taskMutationV2(btn,id,label,request){
 id=Number(id);if(TASK_V2_MUTATING.has(id))return false;TASK_V2_MUTATING.add(id);
 const buttons=[...document.querySelectorAll(`[data-task-id="${id}"]`)],states=buttons.map(x=>x.disabled);buttons.forEach(x=>x.disabled=true);
 let ok=false;
 try{await withButton(btn,label,async()=>{await request();await taskRefreshContextV2()});ok=true}catch(e){alert(e?.message||'Не удалось изменить задачу')}
 finally{TASK_V2_MUTATING.delete(id);buttons.forEach((x,i)=>{if(x.isConnected)x.disabled=states[i]})}
 return ok;
}
async function taskStatusV2(btn,id,status,label='Сохраняем…'){return taskMutationV2(btn,id,label,()=>api('/api/tasks/'+id,{method:'PATCH',body:JSON.stringify({status})}))}
function taskDecisionV2(id,status,required=false){
 const cancel=['cancel_requested','cancelled'].includes(status),title=cancel?(status==='cancel_requested'?'Запросить отмену':'Отметить задачу неактуальной'):'Закрыть задачу';
 const hint=status==='cancel_requested'?'Укажите причину. Запрос проверит руководитель.':(status==='cancelled'?'Укажите причину закрытия задачи как неактуальной.':'Комментарий необязателен; он сохранится в истории задачи.');
 modal(`<h2>${title}</h2><p class="hint">${hint}</p><div class="form"><textarea id="taskDecisionComment" maxlength="2000" placeholder="Комментарий${required?' (обязательно)':''}"></textarea><button class="primary" onclick="submitTaskDecisionV2(this,${Number(id)},'${status}',${required})">${cancel?'Подтвердить':'Закрыть задачу'}</button></div>`);
}
async function submitTaskDecisionV2(btn,id,status,required){
 const comment=$('#taskDecisionComment')?.value.trim()||'';if(required&&!comment)return alert('Добавьте комментарий');
 const ok=await taskMutationV2(btn,id,'Сохраняем…',()=>api('/api/tasks/'+id,{method:'PATCH',body:JSON.stringify({status,comment})}));if(ok)closeModal();
}
async function bulkTaskStatusV2(btn,status,comment=''){
 if(TASK_V2_BULK_MUTATING)return false;
 const ids=selectedTaskIds();if(!ids.length)return alert('Выберите хотя бы одну задачу');
 TASK_V2_BULK_MUTATING=true;document.querySelectorAll('.task-bulk button').forEach(x=>x.disabled=true);
 try{await withButton(btn,'Сохраняем…',async()=>{await api('/api/tasks/bulk',{method:'PATCH',body:JSON.stringify({ids,status,comment})});await taskReloadCurrentV2()});return true}
 catch(e){alert(e?.message||'Не удалось изменить задачи');return false}
 finally{TASK_V2_BULK_MUTATING=false;document.querySelectorAll('.task-bulk button').forEach(x=>x.disabled=false)}
}
function bulkTaskDecisionV2(){
 const ids=selectedTaskIds();if(!ids.length)return alert('Выберите хотя бы одну задачу');
 modal(`<h2>Отметить задачи неактуальными</h2><p class="hint">Причина сохранится в истории каждой задачи.</p><div class="form"><textarea id="bulkTaskComment" maxlength="2000" placeholder="Причина (обязательно)"></textarea><button class="primary" onclick="submitBulkTaskDecisionV2(this)">Подтвердить</button></div>`);
}
async function submitBulkTaskDecisionV2(btn){
 if(TASK_V2_BULK_MUTATING)return false;
 const comment=$('#bulkTaskComment')?.value.trim()||'';if(!comment)return alert('Добавьте причину');
 const ids=selectedTaskIds();TASK_V2_BULK_MUTATING=true;btn.disabled=true;
 try{await withButton(btn,'Сохраняем…',async()=>{await api('/api/tasks/bulk',{method:'PATCH',body:JSON.stringify({ids,status:'cancelled',comment})});closeModal();await taskReloadCurrentV2()});return true}
 catch(e){alert(e?.message||'Не удалось изменить задачи');return false}
 finally{TASK_V2_BULK_MUTATING=false;if(btn.isConnected)btn.disabled=false}
}
async function taskHistoryV2(btn,id){
 await withButton(btn,'Загрузка…',async()=>{try{
  const rows=await api('/api/tasks/'+id+'/history'),sources={ai_created:'Создано ИИ',manual_created:'Создано вручную',analyst:'Изменил аналитик',analyst_request:'Запрос аналитика',analyst_completed:'Закрыто аналитиком',analyst_cancel_request:'Запрос отмены',manager:'Изменил руководитель',manager_cancelled:'Закрыто руководителем',supervisor_confirmed:'Подтвердил руководитель',system_call:'Подтверждено последующим контактом',historical_cleanup:'Очистка истории',historical_cleanup_call:'Подтверждено по истории звонков',historical_cleanup_duplicate:'Объединение дублей',duplicate_updated:'Обновлено новым обещанием',manual_obligation_updated:'Обновлено вручную',ai_obligation_updated:'Обновлено новым обещанием'};
  modal(`<h2>История задачи #${Number(id)}</h2><div class="task-history">${rows.map(row=>`<div class="task-history-row"><div><b>${esc(row.actor||'Система')}</b><span>${taskDate(row.created_at)}</span></div><p>${row.from_status?`${esc(taskHistoryStatusLabelV2(row.from_status))} → `:''}<b>${esc(taskHistoryStatusLabelV2(row.to_status))}</b></p><small>${esc(sources[row.source]||row.source||'Изменение')}</small>${row.comment?`<blockquote>${esc(row.comment)}</blockquote>`:''}${row.related_call_id?`<a href="/app/calls/${row.related_call_id}" onclick="closeModal();spaLink(event,'/app/calls/${row.related_call_id}')">Открыть связанный разговор #${row.related_call_id}</a>`:''}</div>`).join('')||'<p class="hint">История пока пуста.</p>'}</div>`);
 }catch(e){alert(e?.message||'Не удалось загрузить историю')}});
}
async function deleteTaskV2(btn,id){
 if(!taskCanDeleteV2()||!confirm('Удалить задачу и всю её историю без возможности восстановления?'))return;
 await taskMutationV2(btn,id,'Удаляем…',()=>api('/api/tasks/'+id,{method:'DELETE'}));
}

// Compatibility for older inline handlers that may remain in cached markup.
taskStatus=async function(id,status){return taskStatusV2(null,id,status)};
deleteTask=async function(id){return deleteTaskV2(null,id)};
bulkTaskStatus=async function(){const status=$('#bulkTaskStatus')?.value;return bulkTaskStatusV2(null,status)};
bulkDeleteTasks=async function(){if(!taskCanDeleteV2())return;const ids=selectedTaskIds();if(!ids.length)return alert('Выберите хотя бы одну задачу');if(!confirm(`Удалить выбранные задачи (${ids.length})?`))return;try{await api('/api/tasks/bulk',{method:'DELETE',body:JSON.stringify({ids})});await taskReloadCurrentV2()}catch(e){alert(e?.message||'Не удалось удалить задачи')}};

function callAutoTaskCardHtml(t){
 const state=taskStateV2(t.status),sourceChanged=Number(t.call_id)!==Number(t.origin_call_id);
 const taskPath='/app/tasks?view='+encodeURIComponent(state)+'&q='+encodeURIComponent(t.phone||'');
 return `<div class="card call-auto-task task-state-${state}" data-task-id="${Number(t.id)}"><div class="call-auto-task-head"><div class="call-auto-task-heading"><h3>По разговору создана задача</h3><p>Задача #${Number(t.id)} создана автоматически по результатам анализа разговора.</p></div><div class="call-auto-task-status">${taskStatusTagV2(t)}</div></div><div class="call-auto-task-main"><b>${esc(t.title||'Связаться с клиентом')}</b>${t.description?`<p>${esc(t.description)}</p>`:''}${t.evidence?`<blockquote class="call-auto-task-evidence">${esc(t.evidence)}</blockquote>`:''}<small>Клиент: <a href="/app/clients/${encodeURIComponent(t.phone)}" onclick="event.preventDefault();go('/app/clients/${encodeURIComponent(t.phone)}')">${esc(t.phone)}</a> · Оператор: ${esc(t.operator||'—')}</small>${sourceChanged?`<small>Задача позже обновлена разговором <a href="/app/calls/${Number(t.call_id)}" onclick="spaLink(event,'/app/calls/${Number(t.call_id)}')">#${Number(t.call_id)}</a>.</small>`:''}<div class="call-auto-task-details">${taskClosureHtmlV2(t)}${taskAuditMetaV2(t)}${taskAgeHtmlV2(t)}</div></div><a class="call-auto-task-link" href="${taskPath}" onclick="spaLink(event,'${taskPath}')">Открыть задачу в разделе «Задачи» →</a></div>`;
}
const openCallBeforeAutoTaskCard=openCall;
openCall=async function(id){
 const taskRequest=ME.features?.tasks===false?Promise.resolve(null):api('/api/calls/'+Number(id)+'/auto-task',{background:true}).catch(()=>null);
 await openCallBeforeAutoTaskCard(id);
 const task=await taskRequest;
 if(!task||location.pathname!=='/app/calls/'+Number(id))return;
 const quality=[...document.querySelectorAll('#content .card h3')].find(x=>x.textContent.trim().startsWith('Оценка по критериям качества'))?.closest('.card');
 if(quality&&!document.querySelector('.call-auto-task'))quality.insertAdjacentHTML('beforebegin',callAutoTaskCardHtml(task));
};
