/* Contextual user help. Text is local; opening help never calls an API. */
(() => {
 const sections={
 calls:['Звонки','Здесь собраны записи разговоров. Примените фильтры, затем откройте нужный звонок, чтобы прослушать запись, прочитать текст и посмотреть результаты анализа.'],
 analytics:['Операторы','Сравнивайте показатели сотрудников. Нажмите имя сотрудника, чтобы открыть его аналитику и список звонков. Заголовки показателей позволяют менять сортировку.'],
 operators:['Карточка сотрудника','Фильтры ограничивают список звонков и показатели сотрудника. Нажмите на разговор, чтобы открыть его подробности.'],
 charts:['Статистика','Выберите период и сотрудников. Нажатие на интерактивный показатель или элемент графика открывает соответствующую выборку звонков.'],
 conversion:['Конверсия','Главный показатель — доля успешных среди завершённых обращений. Связанные разговоры об одном запросе считаются одним обращением. Обращения в работе показаны отдельно и не входят в процент. Фильтры обращений относятся к первому звонку. У сотрудника отдельно показаны конверсия начатых им обращений и число лично завершённых успешно. Успех остаётся у завершающего звонка. Конверсия отдельных звонков — дополнительный показатель. Параметры цепочки после обещания перезвонить задаются в настройках Конверсии.'],
 tasks:['Задачи','Задачи помогают не забыть о повторном контакте с клиентом. Их можно создавать вручную; задачи также появляются по результатам анализа звонков. Статус показывает этап выполнения, срок — когда нужно связаться.'],
 reports:['Отчёты','Пользовательские отчёты объединяют звонки по описанному вами смысловому условию. Откройте отчёт, чтобы посмотреть подходящие разговоры, и уточните выборку фильтрами.'],
 favorites:['Избранное','Сохраняйте важные звонки и распределяйте их по папкам, чтобы быстро находить примеры и возвращаться к ним.'],
 scripts:['Скрипты','Задайте правила и этапы разговора, которые нужно проверять. Результаты зависят от распознанного текста и настроенных условий анализа.'],
 criteria:['Критерии качества','Опишите, что именно оценивать в разговоре. Эти критерии используются для оценки качества звонков и показателей сотрудников.'],
 notifications:['Уведомления','Здесь отображаются события, найденные по активным триггерам. Откройте связанный звонок, чтобы проверить контекст события. Фильтры помогают найти нужные уведомления.'],
 users:['Пользователи','Управляйте доступом к сервису: ролями, разрешёнными разделами и сотрудниками. Доступные действия зависят от роли пользователя.'],
 settings:['Настройки','Здесь настраиваются интеграция с телефонией, обработка записей, доступные сотрудники и правила анализа. Изменённые значения вступают в силу после сохранения.'],
 logs:['Логи','Журнал помогает узнать, какие действия выполнялись в сервисе. Используйте поиск, период и другие фильтры, чтобы найти нужное событие.'],
 search:['Поиск','Поиск по ключевым словам ищет совпадения в разговорах. Поиск по контексту помогает находить звонки по смыслу запроса и может занимать больше времени.'],
 clients:['Цепочка разговоров','Сравните краткие пересказы разговоров по номеру. Заметки находятся под таблицей.']
 };
 const help={
 'Полный текст разговора':'Текст распознан из записи. Канал 1 расположен справа, канал 2 — слева. Время указывает начало реплики. Если запись доступна, нажмите реплику, чтобы слушать с этого места. У старых записей разделения на каналы может не быть.',
 'Оценка по критериям качества':'Оценка складывается из настроенных критериев качества. Если звонок признан неполноценным или нецелевым для оценки, его результат может не учитываться в показателях сотрудника.',
 'Краткий пересказ':'Краткое содержание разговора, подготовленное ИИ. Для проверки деталей используйте полный текст и аудиозапись.',
 'Целевой / нецелевой':'Целевой звонок — обращение по деятельности компании согласно настроенным правилам. Причина отнесения к нецелевым показана в карточке.',
 'Эмоциональный анализ клиента':'Оценка эмоционального тона по результатам анализа разговора. Это автоматическая интерпретация: проверяйте спорные случаи по записи и контексту.',
 'Принято звонков':'Количество входящих звонков в выбранной выборке. Нажмите число сотрудника, чтобы открыть список.',
 'Всего звонков':'Количество звонков выбранного направления. По умолчанию учитываются входящие и исходящие. Нажмите число сотрудника, чтобы открыть список.',
 'Целевых звонков':'Количество звонков, определённых как целевые по правилам анализа. Нажатие открывает соответствующий список.',
 'Предложил допродажи':'Звонки, в которых анализ обнаружил предложение дополнительного товара или услуги. Это ещё не означает, что клиент согласился.',
 'Успешные допродажи':'Звонки, в которых анализ определил успешную дополнительную продажу. Откройте звонок, чтобы проверить обоснование.',
 'Общая сумма продажи':'Сумма продаж, определённая анализом разговоров в выбранной выборке. Это данные из звонков; для финансовой сверки проверяйте первичные документы.',
 'Правила расчёта столбцов':'Эти инструкции объясняют ИИ, как определять целевые звонки, конверсию, допродажи и сумму. Сохранение правил само по себе не пересчитывает уже обработанные звонки.',
 'Правила расчёта столбцов Конверсии':'Здесь задаются инструкции ИИ для показателей конверсии и продаж. Новые правила применяются при последующей обработке; старые звонки нужно пересчитать отдельно.',
 'Фильтры':'Выберите условия и нажмите «Применить». Несколько условий используются вместе. «Сбросить» возвращает исходную выборку раздела.',
 'Пересчитать ИИ':'Повторно обработать этот звонок и обновить результаты анализа по действующим правилам. Выполнение может занять время и расходовать ресурсы обработки.',
 'Переместить в папку':'Сохранить звонок в выбранной папке избранного, чтобы его было проще найти позднее.',
 'В избранное':'Добавить разговор в избранное для быстрого доступа.',
 'В избранном':'Этот разговор сохранён в избранном. Повторное нажатие снимает отметку.',
 'Активные триггеры':'Триггер — описанное вами условие, по которому система ищет важные события в разговорах и создаёт уведомления.',
 'Новый триггер':'Укажите название и опишите, при каком событии нужно уведомление. Старайтесь формулировать условие конкретно, чтобы уменьшить число случайных совпадений.',
 'Новый отчёт':'Задайте название и опишите, какие разговоры должны попадать в отчёт. Например: звонки с жалобой на доставку.',
 'Новая задача':'Создать задачу вручную: указать контакт, описание и срок следующего действия.',
 'Массовые действия':'Отметьте нужные задачи галочками, затем выберите действие. Оно применяется ко всем отмеченным задачам.',
 'ABC / конверсия':'Сравнение результатов по скрипту и сотрудникам. Показывает число проверенных звонков, конверсию и присвоенный класс в выбранной выборке.',
 'Заметка администратора':'Дополнительная заметка к разговору. После редактирования нажмите «Сохранить».',
 'Интеграция телефонии':'Выберите Mango, Ростелеком или Билайн. Для Билайна укажите токен, проверьте доступ к записям, сохраните подключение и загрузите сотрудников.',
 'Группы сотрудников Mango':'Определяет, какие группы и сотрудники участвуют в работе сервиса. Проверьте выбор перед сохранением.',
 'ИИ и транскрибация':'Параметры распознавания речи и анализа звонков. Изменение модели или правил может влиять на скорость обработки и результаты.',
 'Расход DeepSeek':'Статистика использования модели анализа и токенов. Расход зависит от объёма текста и числа запусков анализа, включая повторную обработку.'
 };
 let popup=null,opener=null;
 function close(){if(popup){popup.remove();popup=null}if(opener){opener.setAttribute('aria-expanded','false');opener=null}}
 function show(button,title,text){
  if(opener===button){close();return}close();opener=button;button.setAttribute('aria-expanded','true');
  popup=document.createElement('div');popup.className='cm-help-popup';popup.id='cm-help-popup';popup.setAttribute('role','dialog');popup.setAttribute('aria-label',title);
  const head=document.createElement('strong');head.textContent=title;
  const dismiss=document.createElement('button');dismiss.type='button';dismiss.className='cm-help-close';dismiss.textContent='×';dismiss.setAttribute('aria-label','Закрыть пояснение');dismiss.onclick=()=>{close();button.focus()};
  const body=document.createElement('p');body.textContent=text;popup.append(head,dismiss,body);document.body.append(popup);
  const r=button.getBoundingClientRect(),width=popup.offsetWidth,height=popup.offsetHeight;
  popup.style.left=Math.max(8,Math.min(r.left,window.innerWidth-width-8))+'px';
  popup.style.top=Math.max(8,r.bottom+height+12>window.innerHeight?r.top-height-8:r.bottom+8)+'px';dismiss.focus();
 }
 function add(node,title,text){
  if(node.querySelector(':scope > .cm-help'))return;
  const button=document.createElement('button');button.type='button';button.className='cm-help';button.textContent='?';button.setAttribute('aria-label','Пояснение: '+title);button.setAttribute('aria-expanded','false');button.setAttribute('aria-controls','cm-help-popup');button.title='Пояснение: '+title;
  button.onclick=e=>{e.preventDefault();e.stopPropagation();show(button,title,text)};
  node.append(button);
 }
 function label(node){return [...node.childNodes].filter(n=>n.nodeType===3).map(n=>n.textContent).join(' ').replace(/^[\s＋+↻☆★📁]+/u,'').trim()}
 function update(){
  const title=document.querySelector('#title'),part=location.pathname.split('/')[2];
  if(title){const key=location.pathname.match(/^\/app\/calls\/\d+/)?'detail':part,entry=key==='detail'?['Карточка разговора','Прослушайте запись, прочитайте расшифровку и проверьте результаты анализа. Нажатие на реплику в тексте переводит запись к её началу.']:sections[key];if(entry)add(title,...entry)}
  document.querySelectorAll('#content h2,#content h3,#content .metric > label,#content th,#content .filter-grid > label,#modalBody h2,#modalBody h3').forEach(node=>{const name=label(node);if(help[name])add(node,name,help[name])});
  document.querySelectorAll('#content button:not(.cm-help),.header-actions > button,#modalBody button:not(.cm-help)').forEach(node=>{
   const name=label(node);if(!help[name]||node.nextElementSibling?.classList.contains('cm-action-help'))return;
   const holder=document.createElement('span');holder.className='cm-action-help';node.after(holder);add(holder,name,help[name]);
  });
 }
 const style=document.createElement('style');style.textContent=`.cm-help{display:inline-flex!important;align-items:center;justify-content:center;width:18px;height:18px;min-width:18px;padding:0!important;margin:0 0 0 6px;border:1px solid #c5cad7!important;border-radius:50%!important;background:#f7f8fc!important;color:#626b82!important;font:600 12px/1 Arial!important;vertical-align:middle;cursor:pointer;box-shadow:none!important}.cm-help:hover,.cm-help[aria-expanded=true]{color:#5548ce!important;border-color:#9389e1!important;background:#efedff!important}.cm-help:focus-visible{outline:2px solid #635bff;outline-offset:3px}.cm-action-help{display:inline-flex;vertical-align:middle}.cm-help-popup{position:fixed;z-index:10000;width:340px;max-width:calc(100vw - 16px);max-height:calc(100vh - 16px);overflow:auto;box-sizing:border-box;background:white;border:1px solid #dfe3ee;border-radius:12px;padding:16px 38px 16px 16px;box-shadow:0 8px 30px #18213b26;color:#25304b;font:14px/1.5 system-ui,sans-serif}.cm-help-popup strong{display:block;font-size:14px}.cm-help-popup p{margin:8px 0 0}.cm-help-close{position:absolute;top:8px;right:8px;padding:0;border:0;background:transparent;color:#64748b;font-size:22px;width:26px;height:26px;cursor:pointer}`;document.head.append(style);
 document.addEventListener('click',e=>{if(popup&&!popup.contains(e.target)&&!opener?.contains(e.target))close()});
 document.addEventListener('keydown',e=>{if(e.key==='Escape'&&popup){const target=opener;close();target?.focus()}});
 window.addEventListener('resize',close);window.addEventListener('popstate',close);
 let queued=false;const observer=new MutationObserver(()=>{if(popup&&(!opener?.isConnected))close();if(!queued){queued=true;queueMicrotask(()=>{queued=false;update()})}});
 for(const id of ['content','title','modalBody']){const node=document.getElementById(id);if(node)observer.observe(node,{childList:true,subtree:true})}update();
})();
