let LIVE_TIMER=null;
let LIVE_STATUS_TICKS=0;
let LIVE_POLLING=false;

async function livePage(){
  header('Помощник Live','Речь клиента и подсказки из базы знаний','live');
  const active=await api('/api/live/active');
  let html=`<div class="card"><h3>Разговор сейчас</h3><p id="liveState" class="hint"></p><div class="live-columns"><div class="card"><h3>Речь клиента</h3><pre id="liveTranscript" class="live-transcript"></pre></div><div class="card"><h3>Подсказка оператору</h3><p id="liveAdvice"></p><p id="liveSources" class="hint"></p></div></div></div>`;
  html+=`<div class="card" style="margin-top:14px"><h3>Приложение для оператора</h3><p>Установите CallMind Live на ПК с Mango Contact Center или Mango Talker, войдите под своей учётной записью CallMind и выберите процесс приложения телефонии. Приложение распознаёт только речь клиента из звука Mango и запускается по состоянию звонка или звуку приложения.</p><a class="outline" href="/api/live/agent/download">Скачать CallMind Live для Windows</a></div>`;
  if(ME.role==='admin')html+=`<div class="card" style="margin-top:14px"><h3>Состояние звонков Mango для Помощника Live</h3><p class="hint">CallMind проверяет текущий звонок только у сотрудников, привязанных к учётным записям Live. Настройки отправки событий в iiko не меняются.</p><p id="liveMangoState" class="hint">Проверяю подключение…</p><button id="liveMangoToggle" class="outline" onclick="liveToggleMangoState()">Подключить</button></div>`;
  if(ME.role==='admin')html+=`<div class="card" style="margin-top:14px"><h3>База знаний</h3><p class="hint">TXT, MD, PDF или DOCX до 2 МБ. Подсказка появляется только при совпадении разговора с содержанием базы.</p><input id="liveFile" type="file" accept=".txt,.md,.pdf,.docx"><button class="primary" onclick="liveUpload()">Добавить документ</button><div id="liveDocs"></div></div><div class="card" style="margin-top:14px"><h3>Привязка учётных записей к Mango</h3><p class="hint">Каждой учётной записи оператора назначьте соответствующего сотрудника Mango.</p><div id="liveMappings"></div></div>`;
  $('#content').innerHTML=html;
  liveRender(active);
  if(ME.role==='admin')await Promise.all([liveLoadDocs(),liveLoadMappings(),liveLoadMangoState()]);
  if(LIVE_TIMER)clearInterval(LIVE_TIMER);
  LIVE_TIMER=setInterval(async()=>{
    if(location.pathname!=='/app/live'){clearInterval(LIVE_TIMER);LIVE_TIMER=null;return}
    if(LIVE_POLLING)return;
    LIVE_POLLING=true;
    try{liveRender(await api('/api/live/active',{background:true}))}catch(e){let x=$('#liveState');if(x)x.textContent=e.message}
    finally{LIVE_POLLING=false}
    if(ME.role==='admin'&&++LIVE_STATUS_TICKS%20===0)liveLoadMangoState().catch(()=>{});
  },750);
}

let LIVE_MANGO_ENABLED=false;
async function liveLoadMangoState(){
  const data=await api('/api/live/mango-state-source',{background:true});
  LIVE_MANGO_ENABLED=data.enabled;
  const last=data.last_ok?new Date(data.last_ok+'Z'):null;
  const fresh=last&&!Number.isNaN(last.getTime())&&Date.now()-last.getTime()<30000;
  const status=!data.enabled?'Отключено':data.error?'Ошибка подключения: '+data.error:fresh?'Подключено к Mango':'Подключение к Mango…';
  const el=$('#liveMangoState');if(el)el.textContent=`${status}. Привязанных операторов: ${data.operators}.`;
  const button=$('#liveMangoToggle');if(button)button.textContent=data.enabled?'Отключить':'Подключить';
}
async function liveToggleMangoState(){
  try{
    await api('/api/live/mango-state-source',{method:'POST',body:JSON.stringify({enabled:!LIVE_MANGO_ENABLED})});
    await liveLoadMangoState();
  }catch(e){alert(e.message)}
}

function liveRender(data){
  if(!$('#liveState'))return;
  $('#liveState').textContent=!data.mapped?'Учётная запись не привязана к сотруднику Mango. Администратор может настроить привязку ниже.':data.state==='connected'?`Идёт разговор с ${data.phone||'клиентом'}`:data.state==='onhold'?'Звонок на удержании':data.state==='disconnected'?'Разговор завершён':'Ожидание звонка Mango…';
  $('#liveTranscript').textContent=data.transcript||'Речь клиента появится после начала разговора.';
  $('#liveAdvice').textContent=data.advice||'Подсказка появится, когда разговор затронет тему из базы знаний.';
  $('#liveSources').textContent=(data.sources||[]).map(x=>x.name).filter((x,i,a)=>a.indexOf(x)===i).join(' · ');
}

async function liveLoadDocs(){
  const docs=await api('/api/live/knowledge');
  $('#liveDocs').innerHTML=docs.length?docs.map(d=>`<div class="live-doc"><span>${esc(d.name)} · ${d.characters.toLocaleString('ru-RU')} символов</span><button class="outline" onclick="liveDeleteDoc(${d.id})">Удалить</button></div>`).join(''):'<p class="hint">Документов пока нет.</p>';
}

async function liveUpload(){
  const file=$('#liveFile')?.files?.[0];if(!file)return alert('Выберите документ');
  const form=new FormData();form.append('file',file);
  try{await api('/api/live/knowledge',{method:'POST',body:form});$('#liveFile').value='';await liveLoadDocs()}catch(e){alert(e.message)}
}

async function liveDeleteDoc(id){
  if(!confirm('Удалить документ из базы знаний?'))return;
  try{await api('/api/live/knowledge/'+id,{method:'DELETE'});await liveLoadDocs()}catch(e){alert(e.message)}
}

async function liveLoadMappings(){
  const [users,dashboard]=await Promise.all([api('/api/users'),api('/api/dashboard')]);
  const options=dashboard.operators.map(o=>`<option value="${o.id}">${esc(o.name)}${o.extension?' · '+esc(o.extension):''}</option>`).join('');
  $('#liveMappings').innerHTML=users.map(u=>`<div class="live-doc"><span>${esc(u.name)} · ${esc(u.email)}</span><select id="liveMap${u.id}" onchange="liveSaveMapping(${u.id},this.value)"><option value="">Не назначен</option>${options}</select></div>`).join('');
  users.forEach(u=>{const el=$('#liveMap'+u.id);if(el)el.value=u.operator_id||''});
}

async function liveSaveMapping(id,value){
  try{await api('/api/users/'+id,{method:'PATCH',body:JSON.stringify({operator_id:value?Number(value):null})});await liveLoadMappings();liveRender(await api('/api/live/active'))}catch(e){alert(e.message);await liveLoadMappings()}
}
