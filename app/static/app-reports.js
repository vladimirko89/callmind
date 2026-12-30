// Reports and historical processing.
fillAnalyticsFilters=async function(prefix,data=null){
 let [d,cs]=data||await Promise.all([cachedApi('/api/dashboard'),cachedApi('/api/criteria')]);
 let t=$('#'+prefix+'_topic'),c=$('#'+prefix+'_criterion'),o=$('#'+prefix+'_operators');
 if(t)t.innerHTML='<option value="">Все темы</option>'+d.topics.map(x=>`<option>${esc(x.name)}</option>`).join('');
 if(c)c.innerHTML='<option value="">Все критерии</option>'+cs.map(x=>`<option>${esc(x.name)}</option>`).join('');
 if(o)o.innerHTML=d.operators.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join('');
 let p=new URLSearchParams(REPORT_QUERY),m={from:'date_from',to:'date_to',topic:'topic',emotion:'emotion',direction:'direction',target:'target',conversion:'conversion',criterion:'criterion',min:'min_score',max:'max_score'};
 Object.entries(m).forEach(([id,key])=>{let node=$('#'+prefix+'_'+id);if(node&&p.has(key))node.value=p.get(key)});
 let selected=new Set((p.get('operator_ids')||'').split(',').filter(Boolean));[...(o?.options||[])].forEach(x=>x.selected=selected.has(x.value));
};
reportsPage=async function(page=1){
 if(!REPORT_QUERY){let e=new Date(),b=new Date(Date.now()-29*86400000);REPORT_QUERY=new URLSearchParams({date_from:b.toISOString().slice(0,10),date_to:e.toISOString().slice(0,10)}).toString()}
 header('Отчёты','Пользовательские смысловые отчёты и сводная аналитика','reports');page=Math.max(1,+page||1);let q=REPORT_QUERY?'?'+REPORT_QUERY:'';
 let [rsp,a,d,cs]=await Promise.all([api('/api/reports?page='+page+'&page_size=10'),api('/api/reports/analytics'+q),cachedApi('/api/dashboard'),cachedApi('/api/criteria')]),rs=rsp.items||rsp,rp=rsp.page||1,rpages=rsp.pages||1,rtotal=rsp.total??rs.length;
 let owned=`<section class="owned-reports"><div class="owned-reports-head"><h3>Мои отчёты</h3>${['admin','supervisor'].includes(ME.role)?`<button class="primary" onclick="newReport()">＋ Создать отчёт</button>`:''}</div><div class="grid">${rs.map(r=>`<div class="report"><a class="report-card-link" href="/app/reports/${r.id}" onclick="spaLink(event,'/app/reports/${r.id}')"><span class="tag">Пользовательский</span><h3>${esc(r.name)}</h3><p>${esc(r.description)}</p><div class="report-call-count">звонков: <b>${r.count}</b></div></a>${['admin','supervisor'].includes(ME.role)?`<button class="danger report-delete-btn" onclick="delReport(${r.id})">Удалить</button>`:''}</div>`).join('')||'<div class="card">Отчётов пока нет.</div>'}</div>${rtotal>10?`<div class="pagination"><button class="outline" ${rp<=1?'disabled':''} onclick="reportsPage(${rp-1})">← Назад</button><span>Страница ${rp} из ${rpages} · Всего ${rtotal}</span><button class="outline" ${rp>=rpages?'disabled':''} onclick="reportsPage(${rp+1})">Вперёд →</button></div>`:''}</section>`;
 $('#content').innerHTML=`${owned}${analyticsFilterHtml('rf')}${filterResultCount(a.all_calls)}<div id="reportResults"><div class="metrics"><div class="metric click-metric" onclick="go(filteredCallsPath())"><label>Звонков по фильтру</label><strong>${a.all_calls}</strong></div><div class="metric click-metric" onclick="document.querySelector('.owned-reports')?.scrollIntoView()"><label>Создано отчётов</label><strong>${rtotal}</strong></div><div class="metric click-metric" onclick="go('/app/tasks')"><label>Задач</label><strong>${a.tasks.total}</strong></div><div class="metric click-metric" onclick="go('/app/notifications')"><label>Уведомлений</label><strong>${a.notifications.total}</strong></div></div>${clickableChart('Распределение по отчётам',a.reports,'reports')}<div class="two">${clickableChart('Темы звонков',a.topics,'topics')}${clickableChart('Статусы задач',a.tasks.statuses,'tasks')}</div><div class="two">${clickableChart('Эмоциональность',a.emotion,'emotion')}${clickableChart('Направление звонков',a.direction,'direction')}</div></div>`;
 await fillAnalyticsFilters('rf',[d,cs]);updateFilterResultCount('.analytics-filters',a.all_calls);installReportsExplanation();installExportAction('.analytics-filters .filter-actions','reports');
};
reportPage=async function(id,page=1){
 page=Math.max(1,+page||1);let q=REPORT_QUERY?'&'+REPORT_QUERY:'';
 let [cp,reports,d,cs]=await Promise.all([api(`/api/reports/${id}/calls?page=${page}&page_size=25${q}`),api('/api/reports'),cachedApi('/api/dashboard'),cachedApi('/api/criteria')]),rows=cp.items||cp,cpp=cp.page||1,cpages=cp.pages||1,ctotal=cp.total??rows.length,r=reports.find(x=>x.id===id)||{name:'Пользовательский отчёт'};
 header(r.name,'Звонки пользовательского отчёта','reports');$('#content').innerHTML=`<div class="call-head"><button class="outline" onclick="go('/app/reports')">← Все отчёты</button><span class="tag">${ctotal} звонков</span></div>${analyticsFilterHtml('rf')}${filterResultCount(ctotal)}<div id="reportResults">${reportCallsTable(rows)}${numberedPagination({page:cpp,pages:cpages,total:ctotal},n=>`reportPage(${id},${n})`)}</div>`;
 await fillAnalyticsFilters('rf',[d,cs]);updateFilterResultCount('.analytics-filters',ctotal);installExportAction('.analytics-filters .filter-actions','custom_report',id);
};

/* Paid low-priority historical reports. Keep these final overrides last. */
let HISTORICAL_QUOTE=null,HISTORICAL_QUOTE_TIMER=null,HISTORICAL_QUOTE_CONTROLLER=null,HISTORICAL_ORDER_KEY='',HISTORICAL_STATUS_TIMER=null,HISTORICAL_DETAIL_TIMER=null,HISTORICAL_REPORT_CACHE=new Map(),HISTORICAL_LOG_ROWS=new Map(),HISTORICAL_LOG_PAGE=1;
const HISTORICAL_ACTIVE_STATUSES=new Set(['queued','processing','running']);
const HISTORICAL_READY_STATUSES=new Set(['ready','completed','ready_partial','completed_partial']);

function historicalShiftMonths(iso,months){
 const p=String(iso||'').split('-').map(Number),day=p[2]||1,base=new Date(p[0],(p[1]||1)-1+months,1),last=new Date(base.getFullYear(),base.getMonth()+1,0).getDate();
 return historicalIsoDate(new Date(base.getFullYear(),base.getMonth(),Math.min(day,last)));
}
function historicalMoney(value){return Number(value||0).toLocaleString('ru-RU',{minimumFractionDigits:2,maximumFractionDigits:2})}
function historicalNumber(value,digits=2){return Number(value||0).toLocaleString('ru-RU',{minimumFractionDigits:0,maximumFractionDigits:digits})}
function historicalCardCreated(value){return value?new Date(value).toLocaleDateString('ru-RU',{timeZone:'Europe/Moscow'}):'—'}
function historicalStatusLabel(status){return {queued:'В очереди',processing:'Обрабатывается',running:'Обрабатывается',ready:'Готово',completed:'Готово',ready_partial:'Готово частично',completed_partial:'Готово частично',failed:'Ошибка',cancelled:'Отменено',refunded:'Остановлено, средства возвращены'}[status]||status||'В очереди'}
function historicalOrderOf(report){
 const raw=report?.historical_order||report?.history_order||report?.historical||{};
 const historical=report?.report_type==='historical'||report?.type==='historical'||!!report?.historical_order||!!report?.history_order;
 const eligible=raw.eligible_call_count??raw.call_count,matched=raw.matched_count??report?.count,reserved=raw.reserved_amount??raw.amount;
 return {historical,
  status:raw.status||report?.historical_status||'',
  progress:Number(raw.progress??report?.historical_progress??0),
  stage:raw.stage||report?.historical_stage||'',
  processed_count:raw.processed_count==null?null:Number(raw.processed_count),
  eligible_call_count:eligible==null?null:Number(eligible),
  matched_count:matched==null?null:Number(matched),
  date_from:raw.date_from||report?.historical_date_from||'',
  date_to:raw.date_to||report?.historical_date_to||'',
  minutes:raw.minutes==null?null:Number(raw.minutes),
  price_per_minute:raw.price_per_minute==null?null:Number(raw.price_per_minute),
  reserved_amount:reserved==null?null:Number(reserved),
  captured_amount:raw.captured_amount==null?null:Number(raw.captured_amount),
  refunded_amount:raw.refunded_amount==null?null:Number(raw.refunded_amount),
  error:raw.error||'',
   monitor_new_calls:raw.monitor_new_calls??raw.continue_new_calls??report?.monitor_new_calls??false};
}
function historicalOrderActive(report){let h=historicalOrderOf(report);return h.historical&&HISTORICAL_ACTIVE_STATUSES.has(h.status)}

let NEW_REPORT_INFO=null,NEW_REPORT_KEY='';
async function newReport(){
 modal('<h2>Обработка новых разговоров</h2><div class="historical-quote-loading"><span class="page-loader-spinner"></span><span>Проверяем лимит и тариф…</span></div>');
 try{
  const info=await api('/api/reports/creation-info');NEW_REPORT_INFO=info;NEW_REPORT_KEY=(crypto.randomUUID?crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2));
  const paid=!!info.over_limit,sufficient=info.sufficient!==false,price=historicalMoney(info.price_per_minute),estimate=historicalMoney(info.estimated_initial_cost),balance=historicalMoney(info.balance);
  const billing=paid?'<div class="historical-paid-warning extra-report-warning"><b>Лимит '+Number(info.reports_limit||0).toLocaleString('ru-RU')+' отчётов достигнут</b><p>Новый отчёт будет дополнительным. Каждый звонок, который он фактически проверит, тарифицируется по <strong>'+price+' ₽ за минуту</strong>, независимо от того, попадёт звонок в отчёт или нет. Повторная проверка того же звонка повторно не оплачивается.</p></div><div class="historical-cost-grid extra-report-cost"><div><span>Последних звонков</span><b>'+Number(info.call_count||0).toLocaleString('ru-RU')+'</b></div><div><span>Их длительность</span><b>'+historicalNumber(info.minutes,2)+' мин</b></div><div><span>Тариф</span><b>'+price+' ₽/мин</b></div><div class="historical-cost-total"><span>Оценка первых звонков</span><b>'+estimate+' ₽</b></div></div><div class="historical-balance-row '+(sufficient?'':'insufficient')+'"><span>Баланс: <b>'+balance+' ₽</b></span><span>После обработки: примерно <b>'+historicalMoney(info.balance_after)+' ₽</b></span></div>'+(!sufficient?'<div class="notice warning"><b>Недостаточно средств.</b> Пополните баланс, чтобы создать дополнительный отчёт.</div>':'')+'<label class="historical-continue historical-payment-consent"><input id="nr_paid_consent" type="checkbox" onchange="updateNewReportButton()"><span><b>Подтверждаю создание платного дополнительного отчёта</b><small>Я согласен со списанием по указанному тарифу за каждый фактически проверенный звонок.</small></span></label>':'<div class="notice">Отчёт входит в основной лимит. После создания система поставит в фоновую очередь до 100 последних обработанных разговоров с расшифровкой. Каждый новый звонок также будет проверяться автоматически.</div>';
  modal('<div class="historical-modal-head"><div><span class="tag '+(paid?'historical-paid-tag':'')+'">'+(paid?'Дополнительная услуга':'В основном лимите')+'</span><h2>Обработка новых разговоров</h2></div><button class="icon-danger" type="button" onclick="closeModal()">✕</button></div><div class="form extra-report-form"><label>Название отчёта<input id="rn" placeholder="Например: Недовольные клиенты"></label><label>Что нужно найти<textarea id="rd" placeholder="Опишите обычным языком, какие разговоры должны сюда попадать."></textarea></label>'+billing+'<div class="historical-modal-actions"><button class="outline" type="button" onclick="closeModal()">Отмена</button><button id="createNewReportBtn" class="primary" type="button" '+(paid?'disabled':'')+' onclick="saveReport(this)">'+(paid?'Подтвердите оплату':'Создать отчёт')+'</button></div></div>');
  updateNewReportButton();
 }catch(e){modal('<h2>Не удалось открыть создание отчёта</h2><div class="notice warning">'+esc(e.message||'Ошибка')+'</div><button class="outline" onclick="closeModal()">Закрыть</button>')}
}
function updateNewReportButton(){const button=$('#createNewReportBtn');if(!button||!NEW_REPORT_INFO?.over_limit)return;const consent=!!$('#nr_paid_consent')?.checked,sufficient=NEW_REPORT_INFO.sufficient!==false;button.disabled=!consent||!sufficient;button.textContent=!sufficient?'Недостаточно средств':!consent?'Подтвердите оплату':'Создать дополнительный отчёт'}
async function saveReport(btn){
 const name=$('#rn')?.value.trim()||'',description=$('#rd')?.value.trim()||'',paid=!!NEW_REPORT_INFO?.over_limit;
 if(!name)return alert('Введите название отчёта');if(!description)return alert('Опишите, какие разговоры нужно найти');
 if(paid&&!$('#nr_paid_consent')?.checked)return alert('Подтвердите создание платного дополнительного отчёта');
 await withButton(btn,'Создаём отчёт…',async()=>{try{let x=await api('/api/reports',{method:'POST',body:JSON.stringify({name,description,idempotency_key:NEW_REPORT_KEY,paid_service_consent:paid})});closeModal();if(x.paid){refreshHistoricalBalance();alert('Дополнительный отчёт создан. До '+Number(x.queued_calls??100)+' последних разговоров поставлены в очередь. Списание выполняется после успешной проверки каждого звонка по тарифу '+historicalMoney(x.price_per_minute)+' ₽/мин.')}else alert('Отчёт создан. Последние '+Number(x.queued_calls??100)+' разговоров поставлены в очередь на проверку.');await route()}catch(e){alert(e.message)}})
}

function newHistoricalReport(){
 const today=historicalIsoDate(new Date()),from=historicalIsoDate(new Date(Date.now()-29*86400000)),minimum=historicalShiftMonths(today,-6);
 HISTORICAL_QUOTE=null;HISTORICAL_ORDER_KEY=(crypto.randomUUID?crypto.randomUUID():String(Date.now())+'-'+Math.random().toString(16).slice(2));
  modal('<div class="historical-report-modal"><div class="historical-modal-head"><div><span class="tag historical-paid-tag">Дополнительная услуга</span><h2>Обработать прошлые разговоры</h2></div><button class="icon-danger" type="button" onclick="closeHistoricalReportModal()">✕</button></div><div class="historical-paid-warning"><b>Стоимость будет списана с общего баланса</b><p>Система возьмёт уже обработанные разговоры за выбранный период, проверит каждый из них по вашему условию и соберёт подходящие звонки в отдельный отчёт. Обработка выполняется в фоне, без приоритета, поэтому можно продолжать работать с системой.</p></div><div class="form historical-report-form"><label>Название отчёта<input id="hr_name" placeholder="Например: Причины отказа за полгода"></label><label>Что нужно найти<textarea id="hr_description" placeholder="Опишите обычным языком, какие разговоры должны попасть в отчёт."></textarea></label><div class="historical-period-grid"><label>Период от<input id="hr_from" type="date" min="'+minimum+'" max="'+today+'" value="'+from+'" onchange="scheduleHistoricalQuote()"></label><label>Период до<input id="hr_to" type="date" min="'+minimum+'" max="'+today+'" value="'+today+'" onchange="scheduleHistoricalQuote()"></label></div><small class="hint">Можно выбрать период глубиной не более шести месяцев.</small><div id="historicalQuoteBox" class="historical-quote-box" aria-live="polite"></div><label class="historical-continue"><input id="hr_continue" type="checkbox"><span><b>После обработки прошлых звонков продолжать обработку новых звонков для этого отчёта</b><small>Если включить, после завершения истории каждый новый обработанный разговор также будет проверяться по этому условию.</small></span></label><label class="historical-continue historical-payment-consent"><input id="hr_paid_consent" type="checkbox" onchange="updateHistoricalCreateButton()"><span><b>Подтверждаю заказ платной услуги</b><small>Я согласен с рассчитанной стоимостью и списанием указанной суммы с баланса клиента.</small></span></label><div class="historical-modal-actions"><button class="outline" type="button" onclick="closeHistoricalReportModal()">Отмена</button><button id="createHistoricalReportBtn" class="primary" type="button" disabled onclick="saveHistoricalReport(this)">Рассчитать стоимость</button></div></div></div>');
 scheduleHistoricalQuote(0);
}
function closeHistoricalReportModal(){
 clearTimeout(HISTORICAL_QUOTE_TIMER);HISTORICAL_QUOTE_TIMER=null;
 if(HISTORICAL_QUOTE_CONTROLLER)HISTORICAL_QUOTE_CONTROLLER.abort();HISTORICAL_QUOTE_CONTROLLER=null;closeModal();
}
function historicalPeriodError(){
 const from=$('#hr_from')?.value||'',to=$('#hr_to')?.value||'',today=historicalIsoDate(new Date());
 if(!from||!to)return 'Выберите начало и окончание периода.';
 if(from>to)return 'Дата начала не может быть позже даты окончания.';
 if(to>today)return 'Нельзя выбрать будущую дату.';
 if(from<historicalShiftMonths(to,-6))return 'Период не может быть длиннее шести месяцев.';
 if(from<historicalShiftMonths(today,-6))return 'Начало периода не может быть глубже шести месяцев от текущей даты.';
 return '';
}
function scheduleHistoricalQuote(delay=250){
 clearTimeout(HISTORICAL_QUOTE_TIMER);HISTORICAL_QUOTE=null;
 const consent=$('#hr_paid_consent');if(consent)consent.checked=false;
 updateHistoricalCreateButton();
 HISTORICAL_QUOTE_TIMER=setTimeout(loadHistoricalQuote,delay);
}
function updateHistoricalCreateButton(){
 const button=$('#createHistoricalReportBtn');if(!button)return;
 if(!HISTORICAL_QUOTE){button.disabled=true;button.textContent='Рассчитать стоимость';return}
 const hasCalls=Number(HISTORICAL_QUOTE.call_count||0)>0,balanceAfter=HISTORICAL_QUOTE.balance_after??(Number(HISTORICAL_QUOTE.balance||0)-Number(HISTORICAL_QUOTE.amount||0)),sufficient=HISTORICAL_QUOTE.sufficient!==false&&Number(balanceAfter)>=0,consent=!!$('#hr_paid_consent')?.checked;
 button.disabled=!hasCalls||!sufficient||!consent;
 button.textContent=!hasCalls?'Нет разговоров за период':!sufficient?'Недостаточно средств':!consent?'Подтвердите списание':'Заказать за '+historicalMoney(HISTORICAL_QUOTE.amount)+' ₽';
}
async function loadHistoricalQuote(){
 const box=$('#historicalQuoteBox');if(!box)return;HISTORICAL_QUOTE=null;
 const error=historicalPeriodError();if(error){box.innerHTML='<div class="notice warning">'+esc(error)+'</div>';return}
 if(HISTORICAL_QUOTE_CONTROLLER)HISTORICAL_QUOTE_CONTROLLER.abort();let controller=new AbortController();HISTORICAL_QUOTE_CONTROLLER=controller;
 box.innerHTML='<div class="historical-quote-loading"><span class="page-loader-spinner"></span><span>Считаем длительность звонков и стоимость…</span></div>';
 try{
  const from=$('#hr_from').value,to=$('#hr_to').value,q=await api('/api/reports/historical/quote',{method:'POST',body:JSON.stringify({date_from:from,date_to:to}),signal:controller.signal});
  if(HISTORICAL_QUOTE_CONTROLLER!==controller||!box.isConnected)return;
   const balanceAfter=q.balance_after??(Number(q.balance||0)-Number(q.amount||0));
   HISTORICAL_QUOTE={...q,balance_after:balanceAfter};let sufficient=q.sufficient!==false&&Number(balanceAfter)>=0;
   box.innerHTML='<div class="historical-cost-grid"><div><span>Разговоров</span><b>'+Number(q.call_count||0).toLocaleString('ru-RU')+'</b></div><div><span>Минут</span><b>'+historicalNumber(q.minutes,2)+'</b></div><div><span>Стоимость минуты</span><b>'+historicalMoney(q.price_per_minute)+' ₽</b></div><div class="historical-cost-total"><span>Стоимость отчёта</span><b>'+historicalMoney(q.amount)+' ₽</b></div></div><div class="historical-balance-row '+(sufficient?'':'insufficient')+'"><span>Баланс: <b>'+historicalMoney(q.balance)+' ₽</b></span><span>После заказа: <b>'+historicalMoney(balanceAfter)+' ₽</b></span></div>'+(sufficient?'':'<div class="notice warning"><b>Недостаточно средств.</b> Пополните баланс или выберите более короткий период.</div>');
   updateHistoricalCreateButton();
 }catch(e){if(e?.name==='AbortError')return;if(box.isConnected)box.innerHTML='<div class="notice warning">Не удалось рассчитать стоимость: '+esc(e.message)+'</div>'}
 finally{if(HISTORICAL_QUOTE_CONTROLLER===controller)HISTORICAL_QUOTE_CONTROLLER=null}
}
async function saveHistoricalReport(btn){
 const name=$('#hr_name')?.value.trim()||'',description=$('#hr_description')?.value.trim()||'',date_from=$('#hr_from')?.value||'',date_to=$('#hr_to')?.value||'';
 if(!name)return alert('Введите название отчёта');if(!description)return alert('Опишите, какие разговоры нужно найти');
 if(!$('#hr_paid_consent')?.checked)return alert('Подтвердите согласие на оказание платной услуги и списание рассчитанной суммы с баланса');
 const periodError=historicalPeriodError();if(periodError)return alert(periodError);
 if(!HISTORICAL_QUOTE||HISTORICAL_QUOTE.date_from!==date_from||HISTORICAL_QUOTE.date_to!==date_to){await loadHistoricalQuote();if(!HISTORICAL_QUOTE)return}
 const payload={name,description,date_from,date_to,continue_new_calls:!!$('#hr_continue')?.checked,paid_service_consent:true,idempotency_key:HISTORICAL_ORDER_KEY,quote_hash:HISTORICAL_QUOTE.quote_hash};
 let refreshQuote=false;
 await withButton(btn,'Оформляем заказ…',async()=>{try{let result=await api('/api/reports/historical',{method:'POST',body:JSON.stringify(payload)}),order=result.order||{};refreshHistoricalBalance(order.balance_after??HISTORICAL_QUOTE.balance_after);closeHistoricalReportModal();alert('Исторический отчёт создан. С баланса списано '+historicalMoney(order.reserved_amount??order.amount??HISTORICAL_QUOTE.amount)+' ₽. Обработка прошлых разговоров выполняется в фоне и займёт некоторое время.');REPORT_QUERY='';await reportsPage(1)}catch(e){let message=String(e?.message||'');if(/Количество звонков|Состав звонков|стоимост(?:ь|и).*измен/i.test(message))refreshQuote=true;else alert(message||'Не удалось создать исторический отчёт')}});
 if(refreshQuote&&$('#historicalQuoteBox')&&!$('#modal')?.classList.contains('hidden')){
  const consent=$('#hr_paid_consent');if(consent)consent.checked=false;btn.disabled=true;btn.textContent='Обновляем расчёт…';await loadHistoricalQuote();
  if(HISTORICAL_QUOTE)alert('Расчёт обновлён. Проверьте и подтвердите новую сумму.');
 }
}

function historicalReportStateHtml(report,detail=false){
 const h=historicalOrderOf(report);if(!h.historical)return '';
 const status=h.status||'queued',active=HISTORICAL_ACTIVE_STATUSES.has(status),ready=HISTORICAL_READY_STATUSES.has(status),failed=['failed','refunded','cancelled'].includes(status),hasCounts=Number.isFinite(h.eligible_call_count)&&h.eligible_call_count>0&&Number.isFinite(h.processed_count),total=hasCounts?Math.max(0,h.eligible_call_count):0,processed=hasCounts?Math.max(0,h.processed_count):0,progress=Math.max(0,Math.min(100,ready?100:(Number(h.progress)||(hasCounts?Math.round(processed/total*100):0)))),visibleCount=Number.isFinite(Number(report?.count))?Number(report.count):(Number.isFinite(h.matched_count)?h.matched_count:0),period=h.date_from&&h.date_to?new Date(h.date_from+'T00:00:00').toLocaleDateString('ru-RU')+' — '+new Date(h.date_to+'T00:00:00').toLocaleDateString('ru-RU'):'';
 let head='<div class="historical-state-head"><div>'+(active?'<span class="page-loader-spinner historical-report-spinner"></span>':(ready?'<span class="historical-ready-mark">✓</span>':'<span class="historical-failed-mark">!</span>'))+'<b>'+esc(historicalStatusLabel(status))+'</b></div>'+(period&&!(detail&&ready)?'<small>'+esc(period)+'</small>':'')+'</div>';
 let body='';
 if(active)body='<div class="historical-progress"><i style="width:'+Math.max(3,progress)+'%"></i></div><small>'+esc(h.stage||'Ожидает фоновой обработки')+(hasCounts?' · '+processed.toLocaleString('ru-RU')+' из '+total.toLocaleString('ru-RU'):'')+' · '+progress+'%</small>';
 else if(ready)body='<small>Найдено звонков: '+visibleCount.toLocaleString('ru-RU')+(h.monitor_new_calls?' · Новые разговоры продолжают проверяться':' · Обработка завершена')+(Number(h.refunded_amount)>0?' · Возвращено '+historicalMoney(h.refunded_amount)+' ₽':'')+'</small>';
 else body='<small class="bad-text">'+esc(h.error||'Не удалось завершить обработку')+(Number(h.refunded_amount)>0?' · Возвращено '+historicalMoney(h.refunded_amount)+' ₽':'')+'</small>';
 if(detail){let facts=[];if(ready&&period)facts.push('<span>Период: <b>'+esc(period)+'</b></span>');if(ready&&Number.isFinite(h.eligible_call_count))facts.push('<span>Звонков: <b>'+Math.max(0,h.eligible_call_count).toLocaleString('ru-RU')+'</b></span>');if(Number.isFinite(h.minutes))facts.push('<span>Минут: <b>'+historicalNumber(h.minutes,2)+'</b></span>');if(Number.isFinite(h.price_per_minute))facts.push('<span>Тариф: <b>'+historicalMoney(h.price_per_minute)+' ₽/мин</b></span>');let cost=active?h.reserved_amount:(h.captured_amount!=null?h.captured_amount:h.reserved_amount);if(Number.isFinite(cost))facts.push('<span>Стоимость: <b>'+historicalMoney(cost)+' ₽</b></span>');if(Number(h.refunded_amount)>0)facts.push('<span>Возвращено: <b>'+historicalMoney(h.refunded_amount)+' ₽</b></span>');if(facts.length)body+='<div class="historical-detail-facts">'+facts.join('')+'</div>'}
 return '<div class="historical-report-state '+(active?'active':ready?'ready':'failed')+'">'+head+body+'</div>';
}
function extraReportStateHtml(report,detail=false){
 if(!report?.paid_over_limit)return '';
 const paused=report.billing_status==='paused'||report.active===false,price=historicalMoney(report.price_per_minute),spent=historicalMoney(report.charged_amount||0),calls=Number(report.charged_calls||0);
 return '<div class="extra-report-state '+(paused?'paused':'active')+'"><div><span class="tag historical-paid-tag">Дополнительный</span><b>'+price+' ₽/мин</b></div><small>'+(paused?esc(report.billing_error||'Отчёт приостановлен из-за недостаточного баланса'):'Проверено и оплачено звонков: '+calls.toLocaleString('ru-RU')+' · списано '+spent+' ₽')+'</small>'+(detail&&paused?'<button class="primary small" onclick="resumeExtraReport('+Number(report.id)+',this)">Возобновить после пополнения</button>':'')+'</div>';
}
async function resumeExtraReport(id,btn){await withButton(btn,'Проверяем баланс…',async()=>{try{const result=await api('/api/reports/'+Number(id)+'/resume',{method:'POST'});refreshHistoricalBalance();alert(result.queued_calls?'Отчёт возобновлён. Пропущенные звонки поставлены в очередь: '+Number(result.queued_calls).toLocaleString('ru-RU')+'.':'Отчёт уже активен.');await route()}catch(e){alert(e.message)}})}
function historicalReportCardHtml(report){
 const h=historicalOrderOf(report),historical=h.historical,active=historicalOrderActive(report),count=Number.isFinite(Number(report.count))?Number(report.count):(Number.isFinite(h.matched_count)?h.matched_count:0),canDelete=['admin','supervisor'].includes(ME.role),path='/app/reports/'+Number(report.id);
 const paidPaused=report.paid_over_limit&&(report.billing_status==='paused'||report.active===false),actions=canDelete?'<div class="report-card-actions">'+(paidPaused?'<button class="primary" onclick="resumeExtraReport('+Number(report.id)+',this)">Возобновить</button>':'')+'<button class="danger report-delete-btn '+(active?'report-cancel-btn':'')+'" onclick="delReport('+Number(report.id)+','+(active?'true':'false')+')">'+(active?'Отменить и удалить':'Удалить')+'</button></div>':'';
 return '<div class="report '+(historical?'historical-report-card':'')+(report.paid_over_limit?' extra-report-card':'')+'" data-report-id="'+Number(report.id)+'"><a class="report-card-link" href="'+path+'" onclick="spaLink(event,\''+path+'\')"><span class="tag '+(historical?'historical-report-label':'')+'">'+(historical?'Пользовательский Исторический':report.paid_over_limit?'Пользовательский · дополнительный':'Пользовательский')+'</span><h3>'+esc(report.name)+'</h3><p>'+esc(report.description)+'</p>'+historicalReportStateHtml(report)+extraReportStateHtml(report)+'<div class="report-card-footer"><div class="report-call-count">звонков: <b>'+Number(count||0).toLocaleString('ru-RU')+'</b></div><div class="report-created-at">Создан: <b>'+esc(historicalCardCreated(report.created_at))+'</b></div></div></a>'+actions+'</div>';
}
function historicalReportActionsHtml(){
 if(!['admin','supervisor'].includes(ME.role))return '';
 const historical=ME.features?.historical_reports!==false?'<button class="outline historical-report-action" onclick="newHistoricalReport()">◷ Обработать прошлые разговоры</button>':'';
 return '<div class="owned-reports-actions"><button class="outline" onclick="newDistributionReport()">＋ Отчёт распределения</button><button class="primary" onclick="newReport()">＋ Создать обработку новых разговоров</button>'+historical+'</div>';
}
function stopHistoricalStatusPolling(){if(HISTORICAL_STATUS_TIMER){clearTimeout(HISTORICAL_STATUS_TIMER);HISTORICAL_STATUS_TIMER=null}}
async function loadHistoricalStatuses(){
 try{return await api('/api/reports/historical/statuses',{background:true})}
 catch(e){
  const active=[...HISTORICAL_REPORT_CACHE.values()].filter(historicalOrderActive);
  if(!active.length)throw e;
  let settled=await Promise.allSettled(active.map(r=>api('/api/reports/'+Number(r.id)+'/historical-status',{background:true})));
  let items=settled.filter(x=>x.status==='fulfilled').map(x=>x.value);if(!items.length)throw e;return {items};
 }
}
function startHistoricalStatusPolling(reports){
 stopHistoricalStatusPolling();HISTORICAL_REPORT_CACHE=new Map((reports||[]).map(r=>[Number(r.id),r]));
 if(!(reports||[]).some(historicalOrderActive))return;
 HISTORICAL_STATUS_TIMER=setTimeout(pollHistoricalStatuses,3000);
}
async function pollHistoricalStatuses(){
 if(location.pathname!=='/app/reports'){stopHistoricalStatusPolling();return}
 try{
  const response=await loadHistoricalStatuses(),items=response.items||response||[];let refreshBalance=false;
  for(const order of items){let id=Number(order.report_id||order.report?.id||0),report=HISTORICAL_REPORT_CACHE.get(id);if(!report)continue;if(historicalOrderActive(report)&&!HISTORICAL_ACTIVE_STATUSES.has(order.status))refreshBalance=true;report={...report,historical_order:order,report_type:'historical',monitor_new_calls:order.monitor_new_calls??order.continue_new_calls??report.monitor_new_calls};HISTORICAL_REPORT_CACHE.set(id,report);let card=document.querySelector('.report[data-report-id="'+id+'"]');if(card)card.outerHTML=historicalReportCardHtml(report)}
  if(refreshBalance)refreshHistoricalBalance();
 }catch(e){console.warn('historical report status',e.message)}
 if([...HISTORICAL_REPORT_CACHE.values()].some(historicalOrderActive))HISTORICAL_STATUS_TIMER=setTimeout(pollHistoricalStatuses,3000);else stopHistoricalStatusPolling();
}

reportsPage=async function(page=1){
 stopHistoricalDetailPolling();
 if(!REPORT_QUERY){let e=new Date(),b=new Date(Date.now()-29*86400000);REPORT_QUERY=new URLSearchParams({date_from:historicalIsoDate(b),date_to:historicalIsoDate(e)}).toString()}
 header('Отчёты','Пользовательские смысловые отчёты и сводная аналитика','reports');page=Math.max(1,+page||1);let q=REPORT_QUERY?'?'+REPORT_QUERY:'';
 let [rsp,a,d,cs]=await Promise.all([api('/api/reports?page='+page+'&page_size=10'),api('/api/reports/analytics'+q),cachedApi('/api/dashboard'),cachedApi('/api/criteria')]),rs=rsp.items||rsp,rp=rsp.page||1,rpages=rsp.pages||1,rtotal=rsp.total??rs.length;
 let cards=rs.map(historicalReportCardHtml).join('')||'<div class="card">Отчётов пока нет.</div>';
 let owned='<section class="owned-reports"><div class="owned-reports-head"><h3>Мои отчёты</h3>'+historicalReportActionsHtml()+'</div><div class="grid">'+cards+'</div>'+(rtotal>10?'<div class="pagination"><button class="outline" '+(rp<=1?'disabled':'')+' onclick="reportsPage('+(rp-1)+')">← Назад</button><span>Страница '+rp+' из '+rpages+' · Всего '+rtotal+'</span><button class="outline" '+(rp>=rpages?'disabled':'')+' onclick="reportsPage('+(rp+1)+')">Вперёд →</button></div>':'')+'</section>';
 $('#content').innerHTML=owned+analyticsFilterHtml('rf')+filterResultCount(a.all_calls)+'<div id="reportResults"><div class="metrics"><div class="metric click-metric" onclick="go(filteredCallsPath())"><label>Звонков по фильтру</label><strong>'+a.all_calls+'</strong></div><div class="metric click-metric" onclick="document.querySelector(\'.owned-reports\')?.scrollIntoView()"><label>Создано отчётов</label><strong>'+rtotal+'</strong></div><div class="metric click-metric" onclick="go(\'/app/tasks\')"><label>Задач</label><strong>'+a.tasks.total+'</strong></div><div class="metric click-metric" onclick="go(\'/app/notifications\')"><label>Уведомлений</label><strong>'+a.notifications.total+'</strong></div></div>'+clickableChart('Распределение по отчётам',a.reports,'reports')+'<div class="two">'+clickableChart('Темы звонков',a.topics,'topics')+clickableChart('Статусы задач',a.tasks.statuses,'tasks')+'</div><div class="two">'+clickableChart('Эмоциональность',a.emotion,'emotion')+clickableChart('Направление звонков',a.direction,'direction')+'</div></div>';
 await fillAnalyticsFilters('rf',[d,cs]);updateFilterResultCount('.analytics-filters',a.all_calls);installReportsExplanation();installExportAction('.analytics-filters .filter-actions','reports');startHistoricalStatusPolling(rs);
};

let HISTORICAL_FILTER_REPORT_ID=0;
function stopHistoricalDetailPolling(){if(HISTORICAL_DETAIL_TIMER){clearTimeout(HISTORICAL_DETAIL_TIMER);HISTORICAL_DETAIL_TIMER=null}}
function startHistoricalDetailPolling(report,id,page){
 stopHistoricalDetailPolling();if(!historicalOrderActive(report))return;
 const poll=async()=>{if(location.pathname!=='/app/reports/'+id){stopHistoricalDetailPolling();return}try{let order;try{order=await api('/api/reports/'+Number(id)+'/historical-status',{background:true})}catch(e){let response=await api('/api/reports/historical/statuses',{background:true});order=(response.items||response||[]).find(x=>Number(x.report_id)===Number(id))}if(order){let updated={...report,report_type:'historical',historical_order:order},box=$('#historicalDetailState');if(box)box.innerHTML=historicalReportStateHtml(updated,true);if(HISTORICAL_ACTIVE_STATUSES.has(order.status))HISTORICAL_DETAIL_TIMER=setTimeout(poll,3000);else{refreshHistoricalBalance();if(HISTORICAL_READY_STATUSES.has(order.status))await reportPage(id,page)}}}catch(e){console.warn('historical detail status',e.message);HISTORICAL_DETAIL_TIMER=setTimeout(poll,5000)}};
 HISTORICAL_DETAIL_TIMER=setTimeout(poll,3000);
}
reportPage=async function(id,page=1){
 stopHistoricalStatusPolling();page=Math.max(1,+page||1);
 let r=await api('/api/reports/'+Number(id)+'?metadata_only=true'),h=historicalOrderOf(r);
 if(r.kind==='distribution'){stopHistoricalDetailPolling();await loadRouteScript('distribution');return distributionPage(Number(id),page)}
 if(h.historical&&(!REPORT_QUERY||HISTORICAL_FILTER_REPORT_ID!==Number(id))&&h.date_from&&h.date_to){REPORT_QUERY=new URLSearchParams({date_from:h.date_from,date_to:h.monitor_new_calls?historicalIsoDate(new Date()):h.date_to}).toString();HISTORICAL_FILTER_REPORT_ID=Number(id)}
 let q=REPORT_QUERY?'&'+REPORT_QUERY:'',[cp,d,cs]=await Promise.all([api('/api/reports/'+id+'/calls?page='+page+'&page_size=25'+q),cachedApi('/api/dashboard'),cachedApi('/api/criteria')]),rows=cp.items||cp,cpp=cp.page||1,cpages=cp.pages||1,ctotal=cp.total??rows.length;
 if(cp.report){r={...r,...cp.report};h=historicalOrderOf(r)}
 r={...r,count:ctotal};h=historicalOrderOf(r);
 header(r.name,h.historical?'Исторический пользовательский отчёт':'Звонки пользовательского отчёта','reports');
 $('#content').innerHTML='<div class="call-head"><button class="outline" onclick="go(\'/app/reports\')">← Все отчёты</button><span class="tag">'+Number(ctotal).toLocaleString('ru-RU')+' звонков</span></div>'+(h.historical?'<div id="historicalDetailState">'+historicalReportStateHtml(r,true)+'</div>':'')+extraReportStateHtml(r,true)+analyticsFilterHtml('rf')+filterResultCount(ctotal)+'<div id="reportResults">'+reportCallsTable(rows)+numberedPagination({page:cpp,pages:cpages,total:ctotal},n=>'reportPage('+id+','+n+')')+'</div>';
 await fillAnalyticsFilters('rf',[d,cs]);updateFilterResultCount('.analytics-filters',ctotal);installExportAction('.analytics-filters .filter-actions','custom_report',id);startHistoricalDetailPolling(r,id,page);
};

let HISTORICAL_SETTINGS_TIMER=null;
function historicalLogDate(value){return value?new Date(value).toLocaleString('ru-RU',{timeZone:'Europe/Moscow'}):'—'}
function historicalLogStatus(item){return historicalStatusLabel(item.status)}
function historicalLogCreator(item){return item.requested_by||{id:item.created_by_user_id,name:item.created_by_name||item.user_name,email:item.created_by_email,role:item.created_by_role}}
function historicalLogContinues(item){return !!(item.continue_new_calls??item.monitor_new_calls)}
function historicalLogRowsHtml(data){
 const rows=data.items||[];HISTORICAL_LOG_ROWS=new Map(rows.map(x=>[Number(x.id),x]));
 if(!rows.length)return '<div class="empty-state historical-log-empty">Исторические отчёты ещё не создавались.</div>';
 return '<div class="historical-log-table"><table><thead><tr><th>Создан</th><th>Отчёт</th><th>Период</th><th>Объём</th><th>Стоимость</th><th>Статус</th><th></th></tr></thead><tbody>'+rows.map(x=>{let name=x.report_name||x.name||('Отчёт #'+Number(x.report_id||0)),minutes=x.minutes??(Number(x.seconds||0)/60),amount=x.captured_amount||x.reserved_amount||x.amount||0,creator=historicalLogCreator(x);return '<tr><td><b>'+historicalLogDate(x.created_at)+'</b><small>'+esc(creator.name||creator.email||'Система')+'</small></td><td><b>'+esc(name)+'</b><small>#'+Number(x.report_id||0)+(historicalLogContinues(x)?' · новые звонки включены':'')+'</small></td><td>'+esc(x.date_from||'—')+'<br>'+esc(x.date_to||'—')+'</td><td>'+Number(x.eligible_call_count??x.call_count??0).toLocaleString('ru-RU')+' звонков<small>'+historicalNumber(minutes,2)+' мин</small></td><td><b>'+historicalMoney(amount)+' ₽</b><small>'+historicalMoney(x.price_per_minute)+' ₽/мин</small></td><td><span class="tag historical-log-status '+esc(x.status||'')+'">'+esc(historicalLogStatus(x))+'</span><small>'+Number(x.progress||0)+'% · найдено '+Number(x.matched_count||0).toLocaleString('ru-RU')+'</small></td><td><button class="outline small" onclick="showHistoricalLogDetails('+Number(x.id)+')">Подробнее</button></td></tr>'}).join('')+'</tbody></table></div>';
}
function historicalLogPagination(data){
 const page=Number(data.page||1),size=Number(data.page_size||20),total=Number(data.total??(data.items||[]).length),pages=Math.max(1,Math.ceil(total/size));if(pages<=1)return '';
 return '<div class="pagination"><button class="outline" '+(page<=1?'disabled':'')+' onclick="loadHistoricalReportLog('+(page-1)+')">← Назад</button><span>Страница '+page+' из '+pages+' · Всего '+total+'</span><button class="outline" '+(page>=pages?'disabled':'')+' onclick="loadHistoricalReportLog('+(page+1)+')">Вперёд →</button></div>';
}
function historicalSettingsCardHtml(data){
 const admin=ME.role==='admin';
 return '<div class="card historical-settings" id="historicalReportSettings"><div class="call-head"><div><h3>Исторические отчёты</h3><p class="hint">'+(admin?'Настройте стоимость обработки прошлых разговоров.':'Стоимость доступна только для просмотра. Изменить её может администратор.')+' Ниже хранится журнал всех заказов, списаний, периодов и результатов.</p></div><button class="outline small" onclick="loadHistoricalReportLog('+Number(data.page||1)+')">Обновить журнал</button></div><div class="historical-price-setting '+(admin?'':'read-only')+'"><label>Стоимость исторического отчёта, ₽ за минуту<input id="historical_report_price_per_minute" type="number" min="0" step="0.01" value="'+esc(data.price_per_minute??0.15)+'" '+(admin?'':'disabled')+'></label>'+(admin?'<button class="primary" onclick="saveHistoricalReportPrice(this)">Сохранить стоимость</button>':'<span class="tag">Только администратор может изменить тариф</span>')+'</div><div class="historical-log-head"><h4>Журнал создания исторических отчётов</h4><span>Все суммы зафиксированы по тарифу на момент заказа</span></div><div id="historicalReportLog">'+historicalLogRowsHtml(data)+historicalLogPagination(data)+'</div></div>';
}
async function loadHistoricalReportLog(page=1){
 HISTORICAL_LOG_PAGE=Math.max(1,Number(page)||1);let box=$('#historicalReportLog');if(box)box.innerHTML='<div class="historical-quote-loading"><span class="page-loader-spinner"></span><span>Загружаем журнал…</span></div>';
 try{let data=await api('/api/historical-report-settings?page='+HISTORICAL_LOG_PAGE+'&page_size=20',{background:true});if($('#historical_report_price_per_minute')&&document.activeElement!==$('#historical_report_price_per_minute'))$('#historical_report_price_per_minute').value=data.price_per_minute??0.15;if(box&&box.isConnected)box.innerHTML=historicalLogRowsHtml(data)+historicalLogPagination(data);scheduleHistoricalSettingsRefresh(data.items||[])}catch(e){if(box&&box.isConnected)box.innerHTML='<div class="notice warning">Не удалось загрузить журнал: '+esc(e.message)+'</div>'}
}
function scheduleHistoricalSettingsRefresh(items){
 if(HISTORICAL_SETTINGS_TIMER){clearTimeout(HISTORICAL_SETTINGS_TIMER);HISTORICAL_SETTINGS_TIMER=null}
 if((items||[]).some(x=>HISTORICAL_ACTIVE_STATUSES.has(x.status)))HISTORICAL_SETTINGS_TIMER=setTimeout(()=>{HISTORICAL_SETTINGS_TIMER=null;if(['/app/settings','/app/settings/historical'].includes(location.pathname))return loadHistoricalReportLog(HISTORICAL_LOG_PAGE)},4000);
}
async function saveHistoricalReportPrice(btn){
 if(ME.role!=='admin')return alert('Изменить стоимость может только администратор');
 const price=Number($('#historical_report_price_per_minute')?.value);
 if(!Number.isFinite(price)||price<0)return alert('Укажите корректную стоимость минуты');
 await withButton(btn,'Сохраняем…',async()=>{try{let result=await api('/api/historical-report-settings',{method:'POST',body:JSON.stringify({price_per_minute:price})});$('#historical_report_price_per_minute').value=result.price_per_minute??price;alert('Стоимость исторического отчёта сохранена')}catch(e){alert(e.message)}});
}
function historicalDetailLine(label,value){return '<div><span>'+esc(label)+'</span><b>'+esc(value==null||value===''?'—':value)+'</b></div>'}
function showHistoricalLogDetails(id){
 const x=HISTORICAL_LOG_ROWS.get(Number(id));if(!x)return;
 const name=x.report_name||x.name||('Отчёт #'+Number(x.report_id||0)),minutes=x.minutes??(Number(x.seconds||0)/60),creator=historicalLogCreator(x);
 modal('<div class="historical-log-detail"><div class="historical-modal-head"><div><span class="tag historical-report-label">Пользовательский Исторический</span><h2>'+esc(name)+'</h2></div><button class="icon-danger" onclick="closeModal()">✕</button></div><p class="historical-log-prompt">'+esc(x.description||x.prompt||'Условие не указано')+'</p><div class="historical-detail-grid">'+historicalDetailLine('Номер заказа','#'+Number(x.id))+historicalDetailLine('Номер отчёта','#'+Number(x.report_id||0)+(x.report_exists===false?' (удалён)':''))+historicalDetailLine('Создал',(creator.name||creator.email||'Система')+(creator.email&&creator.name?' · '+creator.email:'')+(creator.role?' · '+creator.role:''))+historicalDetailLine('Создан',historicalLogDate(x.created_at))+historicalDetailLine('Период',(x.date_from||'—')+' — '+(x.date_to||'—'))+historicalDetailLine('Разговоров',Number(x.eligible_call_count??x.call_count??0).toLocaleString('ru-RU'))+historicalDetailLine('Минут',historicalNumber(minutes,6))+historicalDetailLine('Секунд',Number(x.seconds||0).toLocaleString('ru-RU'))+historicalDetailLine('Тариф',historicalMoney(x.price_per_minute)+' ₽/мин')+historicalDetailLine('Зарезервировано',historicalMoney(x.reserved_amount||x.amount||0)+' ₽')+historicalDetailLine('Списано',historicalMoney(x.captured_amount||0)+' ₽')+historicalDetailLine('Возвращено',historicalMoney(x.refunded_amount||0)+' ₽')+historicalDetailLine('Баланс до',historicalMoney(x.balance_before)+' ₽')+historicalDetailLine('Баланс после',historicalMoney(x.balance_after)+' ₽')+historicalDetailLine('Новые звонки',historicalLogContinues(x)?'Продолжать обработку':'Не обрабатывать')+historicalDetailLine('Статус',historicalLogStatus(x))+historicalDetailLine('Прогресс',Number(x.progress||0)+'% · '+Number(x.processed_count||0)+' из '+Number(x.eligible_call_count??x.call_count??0))+historicalDetailLine('Найдено',Number(x.matched_count||0).toLocaleString('ru-RU'))+historicalDetailLine('Этап',x.stage||'—')+historicalDetailLine('Начат',historicalLogDate(x.started_at))+historicalDetailLine('Завершён',historicalLogDate(x.finished_at))+'</div>'+(x.error?'<div class="notice warning"><b>Ошибка:</b> '+esc(x.error)+'</div>':'')+'<div class="historical-modal-actions"><button class="outline" onclick="closeModal()">Закрыть</button>'+(x.report_id&&x.report_exists!==false?'<button class="primary" onclick="closeModal();go(\'/app/reports/'+Number(x.report_id)+'\')">Открыть отчёт</button>':'')+'</div></div>');
}
const settingsWithHistoricalReports=settingsPage;
settingsPage=async function(){
 if(HISTORICAL_SETTINGS_TIMER){clearTimeout(HISTORICAL_SETTINGS_TIMER);HISTORICAL_SETTINGS_TIMER=null}
 await settingsWithHistoricalReports();
 if(!['admin','supervisor'].includes(ME.role)||!$('#content')||location.pathname!=='/app/settings')return;
 try{let data=await api('/api/historical-report-settings?page=1&page_size=20');if(!$('#content')||location.pathname!=='/app/settings')return;$('#content').insertAdjacentHTML('beforeend',historicalSettingsCardHtml(data));HISTORICAL_LOG_PAGE=Number(data.page||1);scheduleHistoricalSettingsRefresh(data.items||[])}catch(e){$('#content')?.insertAdjacentHTML('beforeend','<div class="notice warning">Не удалось загрузить настройки исторических отчётов: '+esc(e.message)+'</div>')}
};

async function newDistributionReport(){try{await loadRouteScript('distribution');await distributionNew()}catch(e){alert(e.message)}}
const distributionBaseReportCard=historicalReportCardHtml;
historicalReportCardHtml=function(r){let html=distributionBaseReportCard(r);if(r.kind==='distribution')html=html.replace('<h3>','<span class="tag">Распределение</span><h3>');return html};
const distributionBaseSettings=historicalSettingsCardHtml;
historicalSettingsCardHtml=function(data){const html=distributionBaseSettings(data);return html+`<div class="card" style="margin-top:16px"><h3>Отчёты распределения</h3><p class="hint">До 15 категорий. Три одновременно работающих отчёта для новых звонков включены бесплатно. Исторические отчёты не ограничены по количеству.</p><label>Историческое распределение, ₽ за минуту<input id="distributionPrice" type="number" min="0" step="0.01" value="${Number(data.distribution_price_per_minute??0.15)}" ${ME.role==='admin'?'':'disabled'}></label>${ME.role==='admin'?'<button class="primary" onclick="saveDistributionPrice(this)">Сохранить тариф</button>':''}</div>`};
async function saveDistributionPrice(btn){await withButton(btn,'Сохраняем…',async()=>{try{await api('/api/historical-report-settings',{method:'POST',body:JSON.stringify({distribution_price_per_minute:document.getElementById('distributionPrice').value})});alert('Тариф сохранён. Ранее созданные заказы не изменены.')}catch(e){alert(e.message)}})}
