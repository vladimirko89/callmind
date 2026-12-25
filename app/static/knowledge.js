// Shared knowledge base. All mutations are authorized by the server.
let knowledgeTab='chat', knowledgeConversation=null, knowledgeConfig=null;
const knowledgeApi='/api/knowledge';
const knowledgeManage=()=>['admin','supervisor'].includes(ME?.role);
const knowledgeLabels={queued:'В очереди',processing:'Обработка',ready:'Готов',error:'Ошибка',deleted:'Удалён'};
let knowledgeRefreshTimer=null;
function knowledgeTabOpen(tab){knowledgeTab=tab;knowledgePage()}
async function knowledgePage(){
 header('База знаний','Общая база документов и правил компании','knowledge');
 knowledgeConfig=await api(knowledgeApi+'/status');
 if(!knowledgeManage()&&knowledgeTab==='sources')knowledgeTab='chat';
 const tabs=[['chat','Чат'],['history','История'],...(knowledgeManage()?[['sources','Источники']]:[])];
 $('#content').innerHTML=`<div class="toolbar">${tabs.map(([k,n])=>`<button class="${knowledgeTab===k?'primary':'outline'}" onclick="knowledgeTabOpen('${k}')">${n}</button>`).join('')}</div>
 ${!knowledgeConfig.configured?'<div class="notice">AnythingLLM не настроен. Обратитесь к администратору сервера.</div>':''}<div id="knowledgePane"></div>`;
 if(knowledgeTab==='sources')return knowledgeSources();
 if(knowledgeTab==='history')return knowledgeHistory();
 return knowledgeChat();
}
async function knowledgeSources(){
 $('#knowledgePane').innerHTML=`<div class="card"><h3>Источники знаний</h3>
 <div class="toolbar"><button class="primary" onclick="knowledgeUpload()">＋ Загрузить документ</button>
 <button class="outline" onclick="knowledgeEdit()">＋ Добавить текст</button></div>
 <form onsubmit="event.preventDefault();knowledgeFind()"><div class="toolbar"><input id="knowledgeQuery" placeholder="Поиск по названию и тексту"><button class="outline">Найти</button></div></form>
 <div id="knowledgeRows"></div></div>`;
 await knowledgeFind();
}
async function knowledgeFind(){
 clearTimeout(knowledgeRefreshTimer);
 let q=$('#knowledgeQuery')?.value||'', rows=await api(knowledgeApi+'/sources?q='+encodeURIComponent(q));
 if(!$('#knowledgeRows'))return;
 $('#knowledgeRows').innerHTML=`<p class="hint">Документы: ${rows.filter(r=>r.kind==='file').length}${q?' найдено':' из 10'}</p><div class="list">${rows.map(r=>`
 <div class="listitem"><div><b>${esc(r.title)}</b> <span class="tag">${r.kind==='file'?'Документ':'Текст'}</span>
 <span class="tag">${esc(knowledgeLabels[r.status]||r.status)}</span><p class="hint">Версия ${r.revision} · ${esc(new Date(r.updated_at).toLocaleString('ru-RU'))}</p>
 ${r.excerpt?'<p>'+esc(r.excerpt)+'</p>':''}${r.error?'<p>'+esc(r.error)+'</p>':''}</div>
 <div class="toolbar"><button class="outline" onclick="knowledgeOpen(${r.id})">Открыть</button>
 ${r.status==='error'?`<button class="outline" onclick="knowledgeRetry(${r.id})">Повторить</button>`:''}
 </div></div>`).join('')||'<p class="hint">Источники не найдены.</p>'}</div>`;
 if(rows.some(r=>['queued','processing'].includes(r.status)))knowledgeRefreshTimer=setTimeout(()=>{
   if($('#knowledgeRows')&&knowledgeTab==='sources')knowledgeFind().catch(()=>{});
 },5000);
}
function knowledgeUpload(id=null){
 modal(`<h2>${id?'Новая редакция документа':'Загрузить документ'}</h2><form onsubmit="event.preventDefault();knowledgeSendFile(${id||'null'})">
 <label>PDF, DOCX, TXT, MD до 20 МБ<input id="knowledgeFile" type="file" accept=".pdf,.docx,.txt,.md" required></label>
 <button class="primary">Сохранить</button></form>`);
}
async function knowledgeSendFile(id){
 const form=new FormData();form.append('file',$('#knowledgeFile').files[0]);
 await knowledgeAction(async()=>{await api(id?knowledgeApi+'/sources/'+id+'/document':knowledgeApi+'/documents',{method:'POST',body:form});closeModal();await knowledgePage()});
}
async function knowledgeOpen(id){
 await knowledgeAction(async()=>{
 const [r,versions]=await Promise.all([api(knowledgeApi+'/sources/'+id),api(knowledgeApi+'/sources/'+id+'/revisions')]);
 modal(`<h2>${esc(r.title)}</h2><p class="hint">Версия ${r.revision} · ${esc(knowledgeLabels[r.status])}</p>
 <div style="max-height:35vh;overflow:auto;white-space:pre-wrap">${esc(r.body)}</div>
 <div class="toolbar">${r.status==='ready'?`<button class="primary" onclick="knowledgeEdit(${id})">Редактировать текст</button>
 ${r.kind==='file'?`<button class="outline" onclick="knowledgeUpload(${id})">Заменить файл</button>`:''}
 `:''}${['ready','error'].includes(r.status)?`<button class="danger" onclick="knowledgeDelete(${id})">Удалить</button>`:''}</div>
 <h3>История версий</h3>${versions.map(v=>`<p>Версия ${v.revision} · ${esc(new Date(v.created_at).toLocaleString('ru-RU'))}
 ${v.revision!==r.revision&&r.status==='ready'?`<button class="outline" onclick="knowledgeRestore(${id},${v.revision})">Восстановить</button>`:''}</p>`).join('')}`);
 });
}
async function knowledgeEdit(id=null){
 let r=id?await api(knowledgeApi+'/sources/'+id):{title:'',body:''};
 modal(`<h2>${id?'Редактировать запись':'Добавить текст'}</h2><form onsubmit="event.preventDefault();knowledgeSaveText(${id||'null'})">
 <label>Название<input id="knowledgeTitle" maxlength="255" required value="${esc(r.title)}"></label>
 <label>Текст<textarea id="knowledgeBody" rows="12" required>${esc(r.body)}</textarea></label><button class="primary">Сохранить</button></form>`);
}
async function knowledgeSaveText(id){
 await knowledgeAction(async()=>{await api(id?knowledgeApi+'/sources/'+id+'/content':knowledgeApi+'/texts',{method:id?'PATCH':'POST',
 body:JSON.stringify({title:$('#knowledgeTitle').value,body:$('#knowledgeBody').value})});closeModal();await knowledgePage()});
}
async function knowledgeDelete(id){if(!confirm('Удалить источник из базы знаний?'))return;
 await knowledgeAction(async()=>{await api(knowledgeApi+'/sources/'+id,{method:'DELETE'});closeModal();await knowledgePage()})}
async function knowledgeRetry(id){await knowledgeAction(async()=>{await api(knowledgeApi+'/sources/'+id+'/retry',{method:'POST'});await knowledgePage()})}
async function knowledgeRestore(id,v){if(!confirm('Восстановить эту версию?'))return;
 await knowledgeAction(async()=>{await api(knowledgeApi+'/sources/'+id+'/restore/'+v,{method:'POST'});closeModal();await knowledgePage()})}
async function knowledgeAction(fn){try{await fn()}catch(e){if(e.name!=='AbortError')alert(e.message)}}
function knowledgeNewChat(){knowledgeConversation=null;knowledgeTabOpen('chat')}
async function knowledgeChat(){
 $('#knowledgePane').innerHTML=`<div class="card"><div class="toolbar"><h3>Чат с базой знаний</h3><button class="outline" onclick="knowledgeNewChat()">Новый чат</button></div>
 <div id="knowledgeMessages" aria-live="polite"></div><form onsubmit="event.preventDefault();knowledgeAsk()">
 <label>Вопрос<textarea id="knowledgeQuestion" rows="3" maxlength="4000" required placeholder="Спросите о правилах компании"></textarea></label>
 <button class="primary" id="knowledgeSend">Спросить</button></form></div>`;
 if(knowledgeConversation){
   const id=knowledgeConversation,rows=await api(knowledgeApi+'/history');
   if($('#knowledgeMessages')&&knowledgeConversation===id)
     $('#knowledgeMessages').innerHTML=rows.filter(r=>r.conversation_id===id).map(knowledgeMessage).join('');
 }
}
function knowledgeMessage(r){
 return `<div class="listitem"><div><b>Вы</b><p style="white-space:pre-wrap">${esc(r.question)}</p><b>База знаний</b>
 <p style="white-space:pre-wrap">${esc(r.answer)}</p>
 <small>Источники: ${(r.sources||[]).map(s=>knowledgeManage()?`<button class="outline" onclick="knowledgeOpen(${s.id})">${esc(s.title)} v${s.revision}</button>`:esc(s.title)+' v'+s.revision).join(' · ')||'не указаны'}</small></div></div>`;
}
async function knowledgeAsk(){
 const input=$('#knowledgeQuestion'),button=$('#knowledgeSend'),question=input.value.trim();if(!question)return;
 button.disabled=true;button.textContent='Поиск ответа…';
 try{let r=await api(knowledgeApi+'/chat',{method:'POST',body:JSON.stringify({question,conversation_id:knowledgeConversation})});
 knowledgeConversation=r.conversation_id;if($('#knowledgeMessages')){$('#knowledgeMessages').insertAdjacentHTML('beforeend',knowledgeMessage(r));input.value=''}}
 catch(e){alert(e.message)}finally{button.disabled=false;button.textContent='Спросить'}
}
async function knowledgeHistory(){
 let rows=await api(knowledgeApi+'/history');
 if(!$('#knowledgePane'))return;
 $('#knowledgePane').innerHTML=`<div class="card"><h3>Мои диалоги</h3>${rows.slice().reverse().map(r=>`<div class="listitem"><div><b>${esc(r.question)}</b><p>${esc(r.answer)}</p><button class="outline" onclick="knowledgeResume('${esc(r.conversation_id)}')">Продолжить</button></div></div>`).join('')||'<p>История пуста.</p>'}</div>`;
}
async function knowledgeResume(id){
 await knowledgeAction(async()=>{let rows=await api(knowledgeApi+'/history');knowledgeConversation=id;knowledgeTab='chat';await knowledgePage();
 if($('#knowledgeMessages'))$('#knowledgeMessages').innerHTML=rows.filter(r=>r.conversation_id===id).map(knowledgeMessage).join('')});
}
