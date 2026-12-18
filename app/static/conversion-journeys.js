/* Call-level results remain unchanged; appeal outcomes use existing analysis. */
function journeyLink(id){return id?callHref(id,'#'+id,'journey-call-link'):'недоступно'}
const journeyBooleanBase=callBoolean;
callBoolean=function(c,key){const result=journeyBooleanBase(c,key);if(key!=='conversion_success'||!c.journey)return result;return result+`<br><span class="tag good">${c.journey.status==='delayed'?'Конверсия позже':'Закрывающий звонок'}</span> ${journeyLink(c.journey.related_call_id)}`};
function journeyMetrics(t){return `<div class="metrics"><div class="metric"><label>Обращений</label><strong>${t.appeals}</strong></div><div class="metric"><label>Конверсия сразу</label><strong>${t.immediate}</strong></div><div class="metric"><label>Конверсия позже</label><strong>${t.delayed}</strong></div><div class="metric"><label>Итого успешных${t.rate===null?'':' · конверсия'}</label><strong>${t.converted}${t.rate===null?'':' · '+t.rate+'%'}</strong></div><div class="metric"><label>Среднее время до успеха</label><strong>${t.mean_hours} ч</strong></div></div>`}
const journeyConversionBase=conversionPage;
conversionPage=async function(query=location.search.slice(1)){
 await journeyConversionBase(query);
 const section=document.createElement('section');section.id='journeySection';section.className='card';section.style.marginTop='20px';
 section.innerHTML=`<h3>Разговоры, ожидающие решения по конверсии</h3><div id="journeyExplanation" class="notice"></div><div class="filter-grid"><label>Дата обращения от<input id="journeyFrom" type="date"></label><label>Дата обращения до<input id="journeyTo" type="date"></label><label>Оператор<select id="journeyOperator"><option value="">Все</option></select></label></div><div class="filter-actions"><button class="primary" onclick="loadJourneys()">Применить</button></div><div id="journeyResults" aria-live="polite"></div>`;
 $('#content').append(section);
 const p=new URLSearchParams(query),d=await api('/api/dashboard');
 $('#journeyFrom').value=p.get('date_from')||'';$('#journeyTo').value=p.get('date_to')||'';
 $('#journeyOperator').insertAdjacentHTML('beforeend',(d.operators||[]).map(o=>`<option value="${o.id}">${esc(o.name)}</option>`).join(''));
 $('#journeyOperator').value=p.get('operator')||'';
 await loadJourneys();
};
function journeyParams(page=1){return new URLSearchParams({date_from:$('#journeyFrom').value,date_to:$('#journeyTo').value,date_basis:'source',operator:$('#journeyOperator').value||'0',status:'pending',group_id:GROUP_ID||'0',page:String(page)})}
function journeyDate(value){return new Date(value).toLocaleString('ru-RU',{timeZone:'Europe/Moscow'})}
function journeyDays(value){const n=Number(value);return `${n} ${{one:'дня',few:'дней',many:'дней',other:'дня'}[new Intl.PluralRules('ru').select(n)]}`}
async function loadJourneys(page=1){
 const box=$('#journeyResults');if(!box)return;box.innerHTML='<p>Загружаем разговоры…</p>';
 try{const x=await api('/api/conversion/journeys?'+journeyParams(page));if(!box.isConnected)return;
 $('#journeyExplanation').innerHTML=`<b>Как определяется итоговая конверсия</b><p>Только после целевого входящего звонка без подтверждённой покупки, записи или заказа, в котором оператор явно обещал перезвонить, система ожидает следующего контакта с клиентом в течение <b>${journeyDays(x.window_days)}</b>. Срок отсчитывается от начала этого звонка. Обещание должно исходить от оператора или компании. «Клиент перезвонит сам», обычное напоминание и отсутствие обещания не ставят звонок в ожидание. Раздел «Задачи» может быть отключён.</p><p>Успешный последующий входящий или исходящий звонок связывается по номеру клиента, в первую очередь — по сохранённой задаче обратного звонка. Сам перезвон может быть нецелевым. Один успешный звонок закрывает одно обращение; при нескольких возможных связях требуется уточнение.</p><p>Если успех найден, итог становится успешным. Если срок истёк без подтверждённого успеха — неуспешным. Завершённые обращения исчезают из этого списка; итог и ссылка остаются в карточке звонка.</p>`;
 box.innerHTML=`<p>Ожидают решения: <b>${x.totals.appeals}</b></p><div style="overflow-x:auto"><table><thead><tr><th>Разговор</th><th>Клиент</th><th>Оператор</th><th>Ожидание до</th><th>Статус</th></tr></thead><tbody>${x.items.map(r=>`<tr><td>${journeyLink(r.source_call_id)}<br><small>${esc(journeyDate(r.source_at))}</small></td><td>${esc(r.phone)}</td><td>${esc(r.source_operator)}</td><td>${esc(journeyDate(r.deadline_at))}</td><td>В процессе определения${r.status==='review'?'<br><small>Нужен выбор подтверждающего звонка</small>':''}${['admin','supervisor'].includes(ME.role)&&(r.candidate_call_ids||[]).length?`<br><button class="outline" onclick="chooseJourneyConfirmation(${r.source_call_id},'${r.candidate_call_ids.join(',')}')">Уточнить связь</button>`:''}</td></tr>`).join('')||'<tr><td colspan="5">Нет разговоров, ожидающих решения по выбранным фильтрам.</td></tr>'}</tbody></table></div><div class="filter-actions"><button onclick="loadJourneys(${x.page-1})" ${x.page<=1?'disabled':''}>Назад</button><span>${x.page} / ${x.pages}</span><button onclick="loadJourneys(${x.page+1})" ${x.page>=x.pages?'disabled':''}>Далее</button></div>`;
 }catch(e){if(e.name!=='AbortError')box.innerHTML=`<p role="alert">${esc(e.message)}</p>`}
}
function chooseJourneyConfirmation(source,ids){
 const options=ids.split(',').map(Number).filter(Number.isInteger);
 $('#modalBody').innerHTML=`<h3>Подтверждение обращения #${source}</h3><p>Прослушайте разговор и выберите подтверждение того же заказа.</p>${options.map(id=>`<p>${journeyLink(id)} <button onclick="confirmJourney(${source},${id})">Подтвердить связь</button></p>`).join('')}`;
 $('#modal').classList.remove('hidden');
}
async function confirmJourney(source,closing){try{await api(`/api/calls/${closing}/journey`,{method:'PUT',body:JSON.stringify({source_call_id:source})});closeModal();await loadJourneys()}catch(e){alert(e.message)}}
function journeyCardHtml(x){
 const r=x.items?.[0];
 let lines=x.current_result===null?'<p>В процессе определения</p>':`<p>Результат: ${x.current_result?'успешная':'не успешная'} конверсия в текущем разговоре</p>`;
 if(r?.status==='delayed')lines+=`<p class="good">Итог: успешная конверсия, подтверждение ${journeyLink(r.confirmation_call_id)}</p>`;
 else if(r?.status==='expired')lines+=`<p title="Период ожидания истёк; подтверждённая успешная конверсия не найдена. Ссылка ведёт на последний связанный разговор или исходный звонок.">Итог: не успешная конверсия, подтверждение ${journeyLink(r.confirmation_call_id)}</p>`;
 else if(x.current_result!==null&&['open','review'].includes(r?.status))lines+='<p>В процессе определения</p>';
 return `<div id="callJourneyResult" class="card" style="margin:14px 0"><h3>Итог обращения</h3>${lines}</div>`;
}
const journeyOpenCallBase=openCall;
openCall=async function(id){
 await journeyOpenCallBase(id);
 if(!location.pathname.endsWith('/calls/'+id))return;
 const x=await api(`/api/calls/${id}/journey`);
 if(!location.pathname.endsWith('/calls/'+id))return;
 const anchor=$('#content .emotion-card');
 if(anchor)anchor.insertAdjacentHTML('beforebegin',journeyCardHtml(x));
};
const journeySettingsBase=SETTINGS_RENDERERS.conversion;
SETTINGS_RENDERERS.conversion=async function(box){
 await journeySettingsBase(box);
 const x=await api('/api/conversion/window');
 const html=`<div class="card" id="delayedConversionSettings"><h3>Отложенная конверсия</h3><p class="hint">Период ожидания успешного продолжения только для обращений, в которых оператор явно обещал перезвонить. По умолчанию 2 дня (48 часов). Изменение применяется также к истории, без повторного анализа ИИ.</p><label>Период связывания, дней<input id="conversionWindowDays" type="number" min="1" max="90" value="${x.days}" ${ME.role==='admin'?'':'disabled'}></label>${ME.role==='admin'?'<div class="settings-save-row"><button class="primary" onclick="saveJourneyWindow(this)">Сохранить период</button></div>':''}</div>`;
 const feature=box.querySelector('.settings-feature-card');
 if(feature)feature.insertAdjacentHTML('afterend',html);else box.insertAdjacentHTML('afterbegin',html);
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

const appealCallsBase=callsPageEnhanced;
callsPageEnhanced=async function(){
 await appealCallsBase();
 const kind=new URLSearchParams(location.search).get('appeal_result');
 if(kind&&location.pathname==='/app/calls'){
  const label={immediate:'успех сразу',delayed:'успех после перезвона',all:'исходные обращения'}[kind]||'итог обращения';
  $('#content').insertAdjacentHTML('afterbegin',`<p id="appealResultNotice" class="notice">Выборка из раздела «Конверсия»: ${esc(label)}. Фильтр конверсии относится к итогу обращения; оценка самого разговора сохраняется. Кнопка «Сбросить» возвращает обычный список звонков.</p>`);
 }
};
const appealResetBase=resetMainFilters;
resetMainFilters=function(){$('#appealResultNotice')?.remove();return appealResetBase()};
