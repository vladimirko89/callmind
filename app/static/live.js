let LIVE_TIMER=null;

async function livePage(){
  header('Помощник Live','Транскрипция разговора и подсказки из базы знаний','live');
  const active=await api('/api/live/active');
  let html=`<div class="card"><h3>Разговор сейчас</h3><p id="liveState" class="hint"></p><div class="live-columns"><div class="card"><h3>Транскрипция</h3><pre id="liveTranscript" class="live-transcript"></pre></div><div class="card"><h3>Подсказка оператору</h3><p id="liveAdvice"></p><p id="liveSources" class="hint"></p></div></div></div>`;
  html+=`<div class="card" style="margin-top:14px"><h3>Приложение для оператора</h3><p>Установите CallMind Live на ПК с Mango Contact Center или Mango Talker, войдите под своей учётной записью CallMind и выберите процесс приложения телефонии. Передача звука начнётся после получения CallMind события Connected от Mango. Если во время разговора остаётся «Ожидание звонка Mango», проверьте отправку events/call в API Коннекторе Mango и привязку учётной записи к сотруднику телефонии.</p><a class="outline" href="https://github.com/vladimirko89/callmind/releases/download/v3.5.2/CallMindLive.exe">Скачать CallMind Live для Windows</a></div>`;
  if(ME.role==='admin')html+=`<div class="card" style="margin-top:14px"><h3>База знаний</h3><p class="hint">TXT, MD, PDF или DOCX до 2 МБ. Подсказка появляется только при совпадении разговора с содержанием базы.</p><input id="liveFile" type="file" accept=".txt,.md,.pdf,.docx"><button class="primary" onclick="liveUpload()">Добавить документ</button><div id="liveDocs"></div></div><div class="card" style="margin-top:14px"><h3>Привязка учётных записей к Mango</h3><p class="hint">Каждой учётной записи оператора назначьте соответствующего сотрудника Mango.</p><div id="liveMappings"></div></div>`;
  $('#content').innerHTML=html;
  liveRender(active);
  if(ME.role==='admin')await Promise.all([liveLoadDocs(),liveLoadMappings()]);
  if(LIVE_TIMER)clearInterval(LIVE_TIMER);
  LIVE_TIMER=setInterval(async()=>{
    if(location.pathname!=='/app/live'){clearInterval(LIVE_TIMER);LIVE_TIMER=null;return}
    try{liveRender(await api('/api/live/active',{background:true}))}catch(e){let x=$('#liveState');if(x)x.textContent=e.message}
  },1500);
}

function liveRender(data){
  if(!$('#liveState'))return;
  $('#liveState').textContent=!data.mapped?'Учётная запись не привязана к сотруднику Mango. Администратор может настроить привязку ниже.':data.state==='connected'?`Идёт разговор с ${data.phone||'клиентом'}`:data.state==='onhold'?'Звонок на удержании':data.state==='disconnected'?'Разговор завершён':'Ожидание звонка Mango…';
  $('#liveTranscript').textContent=data.transcript||'Транскрипция появится после начала разговора.';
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
