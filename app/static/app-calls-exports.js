// Exports and the expanded calls table.
let EXPORT_JOBS=[],EXPORT_CENTER_STARTED=false,EXPORT_READY_SEEN=new Set(),EXPORT_MODAL_CONTEXT=null,EXPORT_POLL_TIMER=null,EXPORT_LAST_LOAD=0;
function exportAccessAllowed(){return !!ME&&ME.role!=='analyst'}
function exportApiUrl(path){return path+(GROUP_ID?(path.includes('?')?'&':'?')+'group_id='+encodeURIComponent(GROUP_ID):'')}
function exportFilters(source){let p=['reports','custom_report'].includes(source)?new URLSearchParams(REPORT_QUERY||location.search.slice(1)):new URLSearchParams(location.search);p.delete('page');p.delete('page_size');return Object.fromEntries(p)}
function exportActionButton(source,reportId=0){return `<button class="outline excel-export-action" type="button" onclick="openExportModal('${source}',${reportId})"><span class="excel-mark">X</span> Выгрузить</button>`}
function installExportAction(selector,source,reportId=0){if(!exportAccessAllowed())return;let box=document.querySelector(selector);if(box&&!box.querySelector('.excel-export-action'))box.insertAdjacentHTML('beforeend',exportActionButton(source,reportId))}
function exportChips(items){return `<div class="export-filter-chips">${(items?.length?items:['Без дополнительных фильтров']).map(x=>`<span>${esc(x)}</span>`).join('')}</div>`}
async function openExportModal(source,reportId=0){
 if(!exportAccessAllowed())return;
 modal('<h2>Подготовка выгрузки</h2><div class="export-modal-loading"><span class="page-loader-spinner"></span><p>Считаем звонки по текущим фильтрам…</p></div>');
 try{
  let filters=exportFilters(source),preview=await api(exportApiUrl('/api/exports/preview'),{method:'POST',body:JSON.stringify({source_type:source,report_id:reportId,filters})});
  EXPORT_MODAL_CONTEXT={source,reportId,filters,preview};
  let warning=preview.large?`<div class="export-large-warning"><b>Большая выгрузка: ${Number(preview.row_count).toLocaleString('ru-RU')} звонков</b><p>Обычная выгрузка рассчитана на объём до ${Number(preview.large_limit).toLocaleString('ru-RU')}. Такой файл будет формироваться дольше и может медленно открываться в Excel.</p><label><input id="exportLargeConfirmed" type="checkbox" onchange="$('#createExportBtn').disabled=!this.checked"> Всё равно сформировать полный файл</label></div>`:'';
  modal(`<div class="export-modal"><div class="export-modal-head"><div><span class="excel-mark big">X</span><h2>${esc(preview.title)}</h2></div><button class="icon-danger" onclick="closeModal()">✕</button></div><p class="hint">В файл попадут структурированные показатели и таблица звонков по текущей выборке.</p><div class="export-tip"><b>Совет:</b> Чтобы сделать точечную выгрузку, сначала примените фильтры по датам, операторам и типу звонков → нажмите кнопку «Применить» → затем нажмите кнопку «Выгрузить».</div><div class="export-count"><span>Будет выгружено</span><strong>${Number(preview.row_count).toLocaleString('ru-RU')} звонков</strong></div><h3>Применённые фильтры</h3>${exportChips(preview.filters)}<div class="export-options export-options-compact"><label><input id="exportCriteria" type="checkbox"> Добавить отдельный лист с оценками по критериям</label></div><div class="export-privacy-note"><b>Не включаются:</b> транскрипты, краткие пересказы и аудиозаписи.</div>${warning}<div class="export-modal-actions"><button class="outline" onclick="closeModal()">Отмена</button><button id="createExportBtn" class="primary" ${preview.large?'disabled':''} onclick="createExportJob(this)">Сформировать файл</button></div></div>`);
 }catch(e){modal(`<h2>Не удалось подготовить выгрузку</h2><p>${esc(e.message)}</p><button class="outline" onclick="closeModal()">Закрыть</button>`) }
}
async function createExportJob(btn){
 if(!EXPORT_MODAL_CONTEXT)return;let c=EXPORT_MODAL_CONTEXT;
 await withButton(btn,'Добавляем в очередь…',async()=>{let job=await api(exportApiUrl('/api/exports'),{method:'POST',body:JSON.stringify({source_type:c.source,report_id:c.reportId,filters:c.filters,options:{include_criteria:!!$('#exportCriteria')?.checked},confirmed_large:!c.preview.large||!!$('#exportLargeConfirmed')?.checked})});closeModal();await loadExportJobs(true);openExportsCenter();showExportToast('Выгрузка добавлена в очередь','Можно продолжать работать — файл формируется в фоне.')})
}
function exportStatusLabel(job){return {queued:'В очереди',processing:'Формируется',ready:'Готово',failed:'Ошибка'}[job.status]||job.status}
function formatExportBytes(value){let n=+value||0;if(n<1024)return n+' Б';if(n<1048576)return (n/1024).toFixed(1)+' КБ';return (n/1048576).toFixed(1)+' МБ'}
function exportJobCard(job){let active=['queued','processing'].includes(job.status),created=new Date(job.created_at).toLocaleString('ru-RU',{timeZone:'Europe/Moscow'});return `<div class="export-job ${job.status}"><div class="export-job-title"><div><span class="excel-mark">X</span><b>${esc(job.title)}</b></div><span class="export-status">${exportStatusLabel(job)}</span></div><small>${Number(job.row_count).toLocaleString('ru-RU')} звонков · ${created}</small>${active?`<div class="export-progress"><i style="width:${Math.max(3,job.progress||0)}%"></i></div><p>${esc(job.stage||'Подготавливаем…')} · ${job.progress||0}%</p>`:''}${job.status==='ready'?`<div class="export-ready-row"><small>${formatExportBytes(job.file_size)} · хранится 24 часа</small><a class="primary" href="${job.download_url}">Скачать</a></div>`:''}${job.status==='failed'?`<p class="bad-text">${esc(job.error||'Не удалось сформировать файл')}</p>`:''}</div>`}
function ensureExportsCenter(){let panel=$('#exportsCenter');if(panel)return panel;panel=document.createElement('aside');panel.id='exportsCenter';panel.className='exports-center hidden';panel.innerHTML='<div class="exports-center-head"><div><h3>Выгрузки</h3><small>Файлы хранятся 24 часа</small><small class="exports-center-hint">Выгрузки можно создавать из разделов: Звонки, Конверсия, Отчеты и из Пользовательских Отчетов.</small></div><button class="icon-danger" onclick="closeExportsCenter()">✕</button></div><div id="exportsList" class="exports-list"></div>';document.body.appendChild(panel);return panel}
function renderExportJobs(){let list=$('#exportsList');if(list)list.innerHTML=EXPORT_JOBS.map(exportJobCard).join('')||'<div class="empty-export-list"><b>Выгрузок пока нет</b><p>Создайте файл кнопкой «Выгрузить» в нужном разделе.</p></div>';let active=EXPORT_JOBS.filter(x=>['queued','processing'].includes(x.status)).length,badge=$('#exportsActiveCount');if(badge){badge.textContent=active;badge.classList.toggle('hidden',!active)}}
async function loadExportJobs(announce=false){if(!exportAccessAllowed())return;try{let previous=new Map(EXPORT_JOBS.map(x=>[x.id,x.status]));EXPORT_JOBS=await api('/api/exports/recent');EXPORT_LAST_LOAD=Date.now();renderExportJobs();for(let job of EXPORT_JOBS){if(job.status==='ready'&&previous.get(job.id)&&previous.get(job.id)!=='ready'&&!EXPORT_READY_SEEN.has(job.id)){EXPORT_READY_SEEN.add(job.id);showExportToast('Выгрузка готова',`${Number(job.row_count).toLocaleString('ru-RU')} звонков — файл доступен в центре «Выгрузки».`)}}}catch(e){if(announce)console.warn(e)}}
function openExportsCenter(){ensureExportsCenter().classList.remove('hidden');loadExportJobs()}
function closeExportsCenter(){ensureExportsCenter().classList.add('hidden')}
function toggleExportsCenter(){let panel=ensureExportsCenter();if(panel.classList.contains('hidden'))openExportsCenter();else closeExportsCenter()}
function showExportToast(title,text){let toast=document.createElement('div');toast.className='export-toast';toast.innerHTML=`<b>${esc(title)}</b><span>${esc(text)}</span>`;document.body.appendChild(toast);requestAnimationFrame(()=>toast.classList.add('visible'));setTimeout(()=>{toast.classList.remove('visible');setTimeout(()=>toast.remove(),250)},5000)}
function startExportCenter(){if(!ME)return;let allowed=exportAccessAllowed(),button=$('#exportsCenterBtn');if(button)button.classList.toggle('hidden',!allowed);if(!allowed){let panel=$('#exportsCenter');if(panel)panel.classList.add('hidden');return}if(EXPORT_CENTER_STARTED)return;EXPORT_CENTER_STARTED=true;ensureExportsCenter();loadExportJobs();EXPORT_POLL_TIMER=setInterval(()=>{let active=EXPORT_JOBS.some(x=>['queued','processing'].includes(x.status)),open=!$('#exportsCenter')?.classList.contains('hidden');if(active||open||Date.now()-EXPORT_LAST_LOAD>=30000)loadExportJobs()},3000)}
setInterval(()=>{if(ME)startExportCenter()},500);

const _excelCallsPage=callsPageEnhanced;
callsPageEnhanced=async function(){let result=await _excelCallsPage();installExportAction('.calls-filters .filter-actions','calls');return result};
const _excelConversionPage=conversionPage;
conversionPage=async function(query=location.search.slice(1)){let result=await _excelConversionPage(query);installExportAction('.conversion-filters .filter-actions','conversion');return result};
const _excelReportsPage=reportsPage;
function installReportsExplanation(){let head=document.querySelector('.owned-reports-head'),title=head?.querySelector(':scope > h3');if(!head||!title||head.querySelector('.owned-reports-copy'))return;let copy=document.createElement('div');copy.className='owned-reports-copy';title.replaceWith(copy);copy.appendChild(title);let text=document.createElement('p');text.textContent='Система анализирует содержание каждого обработанного звонка, сопоставляет его с заданным условием и автоматически добавляет подходящие разговоры в отчёт. Один звонок может одновременно соответствовать нескольким отчётам. Результаты будут обновляться по мере обработки новых звонков.';copy.appendChild(text)}
reportsPage=async function(page=1){let result=await _excelReportsPage(page);installReportsExplanation();installExportAction('.analytics-filters .filter-actions','reports');return result};
const _excelReportPage=reportPage;
reportPage=async function(id,page=1){let result=await _excelReportPage(id,page);installExportAction('.analytics-filters .filter-actions','custom_report',id);return result};

// --- Fast page loading: one calls request, shared reference data and cancellable filters ---
const MAIN_CALL_FILTER_MAP={mc_q:'q',mc_from:'date_from',mc_to:'date_to',mc_direction:'direction',mc_phone:'phone',mc_topic:'topic',mc_min_duration:'min_duration',mc_max_duration:'max_duration',mc_target:'target',mc_conversion:'conversion',mc_emotion:'emotion'};
function mainMissedParams(p){let query=new URLSearchParams;['page','page_size','date_from','date_to','phone','q','direction','operator_ids'].forEach(k=>{if(p.get(k))query.set(k,p.get(k))});return query}
function mainCallsApiPath(p){return p.get('criterion')==='missed'?'/api/missed-calls?'+mainMissedParams(p):'/api/calls?'+p}
function renderMissedMainCalls(data){
 let rows=data.items||[],body=rows.map(c=>{let phone=esc(c.phone),path='/app/clients/'+encodeURIComponent(c.phone),callback=c.callback_call_id?`<a href="/app/calls/${Number(c.callback_call_id)}" onclick="spaLink(event,'/app/calls/${Number(c.callback_call_id)}')">Перезвонили через ${Number(c.callback_minutes)} мин · ${esc(c.callback_operator)}</a>`:'Перезвон за 24 часа не найден';return `<tr class="call-row incoming-row"><td>—</td><td><span class="call-meta-line"><time>${esc(String(c.started_at||'').slice(0,16).replace('T',' '))}</time><span class="tag dir-in">↙ входящий</span></span></td><td><a href="${path}" onclick="spaLink(event,'${path}')"><b>${phone}</b></a></td><td>${esc(c.operator||'—')}</td><td>—</td><td><span class="tag bad">Пропущен</span><br><small>${callback}</small></td><td>—</td><td>—</td></tr>`}).join('');
 $('#callsTable').innerHTML=`${data.sync_error?`<div class="notice warning">Синхронизация Билайна: ${esc(data.sync_error)}</div>`:''}<p class="hint">Пропущенные не анализируются ИИ и не входят в конверсию. Перезвоном считается первый записанный исходящий разговор за 24 часа. Фильтр группы сотрудников здесь не применяется.</p><div class="table-card"><table><thead><tr><th></th><th>Дата / направление</th><th>Клиент</th><th>Оператор</th><th>Тема</th><th>Статус</th><th>Конверсия звонков</th><th></th></tr></thead><tbody>${body||'<tr><td colspan="8" class="empty-state">Пропущенных звонков по выбранным фильтрам нет.</td></tr>'}</tbody></table></div>`
}
function toggleMainMissedControls(){let missed=$('#mc_criterion')?.value==='missed';['mc_topic','mc_min_duration','mc_max_duration','mc_target','mc_conversion','mc_emotion'].forEach(id=>{let node=$('#'+id);if(node){node.disabled=missed;if(missed)node.value=''}});let button=document.querySelector('.calls-filters .excel-export-action');if(button)button.style.display=missed?'none':'';document.querySelectorAll('#content > .metrics > .metric').forEach((card,index)=>{if(index)card.style.display=missed?'none':''})}
function renderMainCallsResult(data,p){let missed=p.get('criterion')==='missed';if(missed)renderMissedMainCalls(data);else renderCalls(data.items);renderPagination(data);let label=$('#callsTotalMetric')?.parentElement?.querySelector('label');if(label)label.textContent=missed?'Пропущенных':'Всего звонков';toggleMainMissedControls()}
function mainCallsParams(page=1,readControls=false){
 let p=new URLSearchParams(location.search);
 p.set('page',String(Math.max(1,+page||1)));p.set('page_size','100');
 ['min_score','max_score','favorite'].forEach(k=>p.delete(k));
 if(readControls){
  Object.entries(MAIN_CALL_FILTER_MAP).forEach(([id,key])=>{let value=$('#'+id)?.value||'';if(value)p.set(key,value);else p.delete(key)});
  let selected=mainSelectedOperatorIds();if(selected.length)p.set('operator_ids',selected.join(','));else p.delete('operator_ids');
  p.set('criterion',$('#mc_criterion')?.value||p.get('criterion')||'processed');
 }else if(!p.has('criterion'))p.set('criterion','processed');
 if(ME.role==='analyst'&&p.get('criterion')==='missed')p.set('criterion','processed');
 if(p.get('criterion')==='missed')for(const key of ['topic','min_duration','max_duration','target','conversion','emotion'])p.delete(key);
 return p;
}
function applyMainCallsState(p){
 Object.entries(MAIN_CALL_FILTER_MAP).forEach(([id,key])=>{let node=$('#'+id);if(node)node.value=p.get(key)||''});
 let selected=new Set((p.get('operator_ids')||'').split(',').filter(Boolean));
 document.querySelectorAll('.mc-operator-check').forEach(x=>x.checked=selected.has(x.value));
 if($('#mc_criterion'))$('#mc_criterion').value=p.get('criterion')||'processed';
 syncMainOperatorChecks();
}
callsPageEnhanced=async function(){
 if(FILTER_CONTROLLER){FILTER_CONTROLLER.abort();FILTER_CONTROLLER=null}
 header('Звонки','Все разговоры и результаты аналитики','calls');
 let p=mainCallsParams(+(new URLSearchParams(location.search).get('page')||1),false);
 history.replaceState({},'',location.pathname+'?'+p.toString());
 let [x,d]=await Promise.all([api(mainCallsApiPath(p)),cachedApi('/api/dashboard')]);
 CALLS_PAGE=x.page;CALLS=x.items;OPS=d.operators;$('#ncount').textContent=d.notifications;
 $('#content').innerHTML=`${searchBox()}<div class="metrics"><div class="metric"><label>Всего звонков</label><strong id="callsTotalMetric">${Number(x.total||0).toLocaleString('ru-RU')}</strong></div><div class="metric"><label>Средняя оценка</label><strong>${d.avg}</strong></div><div class="metric"><label>Операторов</label><strong>${d.operators.length}</strong></div><div class="metric"><label>Тем</label><strong>${d.topics.length}</strong></div></div><div class="card calls-filters"><h3>Фильтры и поиск по таблице</h3><div class="calls-filter-layout"><div class="calls-filter-main"><div class="filter-grid calls-filter-fields"><label>Поиск<input id="mc_q" placeholder="Номер, тема, текст разговора"></label><label>Дата от<input id="mc_from" type="date"></label><label>Дата до<input id="mc_to" type="date"></label><label>Направление<select id="mc_direction"><option value="">Все</option><option value="incoming">Входящие</option><option value="outgoing">Исходящие</option></select></label><label>Телефон<input id="mc_phone" placeholder="Номер клиента"></label><label>Тема<select id="mc_topic"><option value="">Все темы</option>${d.topics.map(t=>`<option value="${esc(t.name)}">${esc(t.name)} (${t.count})</option>`).join('')}</select></label><div class="duration-range"><label>Длительность от, сек<input id="mc_min_duration" type="number" min="0"></label><label>Длительность до, сек<input id="mc_max_duration" type="number" min="0"></label></div><label>Тип звонка<select id="mc_target"><option value="">Все</option><option value="true">Целевой</option><option value="false">Нецелевой</option></select></label><label>Конверсия<select id="mc_conversion"><option value="">Все</option><option value="true">Успешная</option><option value="false">Нет</option></select></label><label>Эмоциональность<select id="mc_emotion"><option value="">Любая</option><option value="negative">Негативная</option><option value="neutral">Нейтральная</option><option value="positive">Позитивная</option></select></label><label>Статус<select id="mc_criterion"><option value="all">Все</option><option value="processed">Все обработанные</option><option value="needs_reanalysis">В обработке</option><option value="no_speech">Речь не распознана</option><option value="excluded">Не учитывается</option><option value="scored">С оценкой</option></select></label></div><div class="filter-actions"><button class="primary" onclick="filterMainCalls(1)">Применить</button><button class="outline" onclick="resetMainFilters()">Сбросить</button></div></div><aside class="operators-filter-panel"><b>Операторы</b><label class="operator-check operator-check-all"><input id="mc_operators_all" type="checkbox" checked onchange="selectAllMainOperators(this.checked)"><span>Все операторы</span></label><div id="mc_operators" class="operator-checkbox-list">${d.operators.map(o=>`<label class="operator-check"><input class="mc-operator-check" type="checkbox" value="${o.id}" onchange="syncMainOperatorChecks()"><span>${esc(o.name)}</span><small>${o.count}</small></label>`).join('')}</div></aside></div></div><div id="callsTable" style="margin-top:14px"></div><div id="callsPagination"></div>`;
 let statusFilter=$('#mc_criterion');if(statusFilter){statusFilter.options[0].text='Все разговоры';if(['admin','supervisor'].includes(ME.role))statusFilter.insertAdjacentHTML('beforeend','<option value="missed">Пропущенные</option>');statusFilter.addEventListener('change',toggleMainMissedControls)}
 applyMainCallsState(p);renderMainCallsResult(x,p);installExportAction('.calls-filters .filter-actions','calls');toggleMainMissedControls();
};
filterMainCalls=async function(page=1){
 if(FILTER_CONTROLLER)FILTER_CONTROLLER.abort();let controller=new AbortController();FILTER_CONTROLLER=controller;
 let p=mainCallsParams(page,true);history.replaceState({},'',location.pathname+'?'+p.toString());setCallsTableLoading(true);
 try{let x=await api(mainCallsApiPath(p),{signal:controller.signal});if(FILTER_CONTROLLER!==controller)return;CALLS_PAGE=x.page;CALLS=x.items;renderMainCallsResult(x,p)}
 catch(e){if(e?.name!=='AbortError')throw e}
 finally{if(FILTER_CONTROLLER===controller){FILTER_CONTROLLER=null;setCallsTableLoading(false)}}
};
resetMainFilters=function(){
 document.querySelectorAll('.calls-filter-fields input,.calls-filter-fields select').forEach(x=>x.value='');
 document.querySelectorAll('.mc-operator-check').forEach(x=>x.checked=false);
 if($('#mc_operators_all'))$('#mc_operators_all').checked=true;if($('#mc_criterion'))$('#mc_criterion').value='processed';
 history.replaceState({},'',location.pathname+'?criterion=processed');return filterMainCalls(1);
};

