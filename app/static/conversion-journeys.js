/* Delayed conversion uses existing analysis results, with no additional AI calls. */
const JOURNEY_LABELS={immediate:'В первом звонке',delayed:'Успешная конверсия позже',open:'Ожидает результата',expired:'Без конверсии за период'};
const JOURNEY_METHODS={same_call:'Первый звонок',callback:'Задача обратного звонка',phone:'Номер и период',manual:'Ручная связь'};
function journeyLink(id){return id?callHref(id,'#'+id):'—'}
const journeyBooleanBase=callBoolean;
callBoolean=function(c,key){const result=journeyBooleanBase(c,key);if(key!=='conversion_success'||!c.journey)return result;return result+`<br><span class="tag good">${c.journey.status==='delayed'?'Конверсия позже':'Закрывающий звонок'}</span> ${journeyLink(c.journey.related_call_id)}`};
function journeyMetrics(t){return `<div class="metrics"><div class="metric"><label>Обращений</label><strong>${t.appeals}</strong></div><div class="metric"><label>Конверсия сразу</label><strong>${t.immediate}</strong></div><div class="metric"><label>Конверсия позже</label><strong>${t.delayed}</strong></div><div class="metric"><label>Итого успешных${t.rate===null?'':' · конверсия'}</label><strong>${t.converted}${t.rate===null?'':' · '+t.rate+'%'}</strong></div><div class="metric"><label>Среднее время до успеха</label><strong>${t.mean_hours} ч</strong></div></div>`}
const journeyConversionBase=conversionPage;
conversionPage=async function(query=location.search.slice(1)){
 await journeyConversionBase(query);
 const section=document.createElement('section');section.id='journeySection';section.className='card';section.style.marginTop='20px';
 section.innerHTML=`<h3>Итоговая конверсия обращений</h3><p class="hint">Один успешный звонок закрывает одно обращение. Таблица выше показывает результаты отдельных входящих звонков. Здесь используются свои фильтры периода, оператора и результата; фильтры тем и конверсии звонка сверху к обращениям не применяются.</p><div class="filter-grid"><label>Дата от<input id="journeyFrom" type="date"></label><label>Дата до<input id="journeyTo" type="date"></label><label>Период<select id="journeyBasis"><option value="source">По дате обращения</option><option value="conversion">По дате конверсии</option></select></label><label>Принявший оператор<select id="journeyOperator"><option value="">Все</option></select></label><label>Результат<select id="journeyStatus"><option value="">Все</option>${Object.entries(JOURNEY_LABELS).map(([v,t])=>`<option value="${v}">${t}</option>`).join('')}</select></label></div><div class="filter-actions"><button class="primary" onclick="loadJourneys()">Применить</button><button class="outline" onclick="exportJourneys()">Скачать CSV</button></div><div id="journeyResults" aria-live="polite"></div>`;
 $('#content').append(section);
 const p=new URLSearchParams(query),d=await api('/api/dashboard');
 $('#journeyFrom').value=p.get('date_from')||'';$('#journeyTo').value=p.get('date_to')||'';
 $('#journeyOperator').insertAdjacentHTML('beforeend',(d.operators||[]).map(o=>`<option value="${o.id}">${esc(o.name)}</option>`).join(''));
 $('#journeyOperator').value=p.get('operator')||'';
 await loadJourneys();
};
function journeyParams(page=1){return new URLSearchParams({date_from:$('#journeyFrom').value,date_to:$('#journeyTo').value,date_basis:$('#journeyBasis').value,operator:$('#journeyOperator').value||'0',status:$('#journeyStatus').value,group_id:GROUP_ID||'0',page:String(page)})}
async function loadJourneys(page=1){
 const box=$('#journeyResults');if(!box)return;box.innerHTML='<p>Считаем обращения…</p>';
 try{const x=await api('/api/conversion/journeys?'+journeyParams(page));if(!box.isConnected)return;
 box.innerHTML=`<p class="hint">Период связывания: ${x.window_days} дн. ${x.date_basis==='conversion'?'Показаны только состоявшиеся конверсии; процент здесь не рассчитывается.':'Открытые обращения ещё могут завершиться продажей; итог периода может изменяться.'}</p>${journeyMetrics(x.totals)}<div style="overflow-x:auto"><table><thead><tr><th>Обращение</th><th>Клиент</th><th>Итог</th><th>Закрывающий звонок</th><th>Принял</th><th>Закрыл</th><th>Время до успеха</th></tr></thead><tbody>${x.items.map(r=>`<tr><td>${journeyLink(r.source_call_id)}<br><small>${esc(new Date(r.source_at).toLocaleString('ru-RU'))}</small></td><td>${esc(r.phone)}</td><td><span class="tag ${r.converted_at?'good':''}">${JOURNEY_LABELS[r.status]}</span><br><small>${JOURNEY_METHODS[r.method]||''}</small></td><td>${journeyLink(r.closing_call_id)}</td><td>${esc(r.source_operator)}</td><td>${esc(r.closing_operator)}</td><td>${r.hours_to_conversion===null?'—':r.hours_to_conversion+' ч'}</td></tr>`).join('')||'<tr><td colspan="7">Нет обращений за выбранный период.</td></tr>'}</tbody></table></div><div class="filter-actions"><button onclick="loadJourneys(${x.page-1})" ${x.page<=1?'disabled':''}>Назад</button><span>${x.page} / ${x.pages}</span><button onclick="loadJourneys(${x.page+1})" ${x.page>=x.pages?'disabled':''}>Далее</button></div><h3>Участие операторов</h3><table><thead><tr><th>Оператор</th><th>Принял обращений</th><th>Из них успешных</th><th>Закрыл обращений</th></tr></thead><tbody>${x.operators.map(o=>`<tr><td>${esc(o.name)}</td><td>${o.received}</td><td>${o.converted}</td><td>${o.closed}</td></tr>`).join('')}</tbody></table>`;
 }catch(e){if(e.name!=='AbortError')box.innerHTML=`<p role="alert">${esc(e.message)}</p>`}
}
function exportJourneys(){const p=journeyParams();p.set('export','true');window.location.assign('/api/conversion/journeys?'+p)}

const journeyOpenCallBase=openCall;
openCall=async function(id){
 await journeyOpenCallBase(id);
 if(!location.pathname.endsWith('/calls/'+id))return;
 const x=await api(`/api/calls/${id}/journey`);
 if(!location.pathname.endsWith('/calls/'+id))return;
 const canManage=['admin','supervisor'].includes(ME.role);
 $('#content').insertAdjacentHTML('afterbegin',`<div class="card" style="margin-bottom:16px"><h3>Итог обращения</h3>${x.items.map(r=>`<p><span class="tag ${r.converted_at?'good':''}">${JOURNEY_LABELS[r.status]}</span> · Обращение ${journeyLink(r.source_call_id)} · Закрывающий звонок ${journeyLink(r.closing_call_id)}</p><p class="hint">Принял: ${esc(r.source_operator)}. Закрыл: ${esc(r.closing_operator)}. ${JOURNEY_METHODS[r.method]||''}</p>`).join('')||'<p class="hint">Звонок не связан с целевым входящим обращением.</p>'}${x.candidates.length?`<p>Несколько подходящих обращений: ${x.candidates.map(journeyLink).join(', ')}. Требуется выбор.</p>`:''}${canManage&&x.can_link?`<div class="filter-actions"><label>Номер исходного звонка<input id="journeySourceId" type="number" min="1" placeholder="Например, 100"></label><button onclick="saveJourneyLink(${id},'link')">Связать</button><button class="outline" onclick="saveJourneyLink(${id},'exclude')">Не связывать автоматически</button><button class="outline" onclick="saveJourneyLink(${id},'reset')">Вернуть автосвязь</button></div>`:''}<p class="hint">Окно связи: ${x.window_days} дн. Исходная оценка ИИ этого звонка сохраняется.</p></div>`);
};
async function saveJourneyLink(id,mode){
 const source=Number($('#journeySourceId')?.value);if(mode==='link'&&(!Number.isInteger(source)||source<1))return alert('Введите номер исходного входящего звонка');
 try{await api(`/api/calls/${id}/journey`,mode==='reset'?{method:'DELETE'}:{method:'PUT',body:JSON.stringify({source_call_id:mode==='link'?source:null})});await openCall(id)}catch(e){alert(e.message)}
}
const journeySettingsBase=SETTINGS_RENDERERS.conversion;
SETTINGS_RENDERERS.conversion=async function(box){
 await journeySettingsBase(box);
 const x=await api('/api/conversion/window');
 box.insertAdjacentHTML('afterbegin',`<div class="card"><h3>Отложенная конверсия</h3><p class="hint">Связывать успешный последующий звонок с исходным обращением в пределах этого срока. По умолчанию 3 дня (72 часа). Изменение применяется также к истории, без повторного анализа ИИ. Связь по номеру — предположение; её можно исправить в карточке успешного звонка.</p><label>Период связывания, дней<input id="conversionWindowDays" type="number" min="1" max="90" value="${x.days}" ${ME.role==='admin'?'':'disabled'}></label>${ME.role==='admin'?'<div class="settings-save-row"><button class="primary" onclick="saveJourneyWindow(this)">Сохранить период</button></div>':''}</div>`);
};
async function saveJourneyWindow(btn){await withButton(btn,'Сохраняем…',async()=>{try{await api('/api/conversion/window',{method:'PUT',body:JSON.stringify({days:Number($('#conversionWindowDays').value)})});alert('Период сохранён. Итоги обращений пересчитаются при открытии.')}catch(e){alert(e.message)}})}

async function appendJourneySummary(operator=0){
 if(ME.features?.conversion===false||(ME.role==='analyst'&&!analystSection('conversion')))return;
 const path=location.pathname;
 try{const x=await api('/api/conversion/journeys?'+new URLSearchParams({operator:String(operator),operator_role:'either',group_id:GROUP_ID||'0'}));if(location.pathname!==path)return;
 $('#content').insertAdjacentHTML('beforeend',`<div class="card" style="margin-top:16px"><h3>${operator?'Обращения с участием оператора':'Итоговая конверсия обращений'}</h3><p class="hint">За последние 30 дней по дате обращения. Период связи — ${x.window_days} дн. Показатели звонков выше сохраняют исходную оценку каждого разговора.</p>${journeyMetrics(x.totals)}<a href="/app/conversion" onclick="spaLink(event,'/app/conversion')">Подробнее в разделе «Конверсия»</a></div>`);
 }catch(e){if(e.name!=='AbortError')console.warn('Не удалось загрузить итоги обращений')}
}
const journeyOperatorBase=operatorPage;
operatorPage=async function(id){await journeyOperatorBase(id);await appendJourneySummary(id)};
const journeyDashboardBase=dashPage;
dashPage=async function(){await journeyDashboardBase();await appendJourneySummary()};
