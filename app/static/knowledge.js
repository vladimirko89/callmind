// Shared knowledge base. Mutations are authorized by the server.
if (!document.getElementById('knowledgeStyles')) {
 const styles=document.createElement('link');
 styles.id='knowledgeStyles'; styles.rel='stylesheet'; styles.href='/static/knowledge.css?v=2';
 document.head.appendChild(styles);
}
let knowledgeTab='chat', knowledgeConversation=null, knowledgeConfig=null;
let knowledgeRefreshTimer=null, knowledgeBusy=false, knowledgePageVersion=0;
const knowledgeApi='/api/knowledge';
const knowledgeManage=()=>['admin','supervisor'].includes(ME?.role);
const knowledgeLabels={queued:'В очереди',processing:'Обработка',ready:'Готов',error:'Ошибка',deleted:'Удалён'};
function knowledgeTabOpen(tab){knowledgeTab=tab;return knowledgePage()}
async function knowledgePage(){
 const version=++knowledgePageVersion;
 clearTimeout(knowledgeRefreshTimer);
 header('База знаний','Общая база документов и правил компании','knowledge');
 const config=await api(knowledgeApi+'/status');
 if(version!==knowledgePageVersion||!$('#content'))return;
 knowledgeConfig=config;
 if(!knowledgeManage()&&knowledgeTab==='sources')knowledgeTab='chat';
 const tabs=[['chat','Чат'],['history','История'],...(knowledgeManage()?[['sources','Источники']]:[])];
 $('#content').innerHTML=`<section class="knowledge-ui">
 <nav class="knowledge-tabs" aria-label="Разделы базы знаний">${tabs.map(([k,n])=>`<button type="button" class="${knowledgeTab===k?'is-active':''}" aria-current="${knowledgeTab===k?'page':'false'}" onclick="knowledgeTabOpen('${k}')">${n}</button>`).join('')}</nav>
 ${!config.configured?'<div class="notice">AnythingLLM не настроен. Обратитесь к администратору сервера.</div>':''}
 <div id="knowledgePane"></div></section>`;
 if(knowledgeTab==='sources')return knowledgeSources();
 if(knowledgeTab==='history')return knowledgeHistory(version);
 return knowledgeChat();
}
async function knowledgeSources(){
 $('#knowledgePane').innerHTML=`<section class="knowledge-panel"><div class="knowledge-heading"><div><h3>Источники знаний</h3><p>Документы и текстовые записи для ответов ИИ</p></div>
 <div class="knowledge-actions"><button class="primary" onclick="knowledgeUpload()">＋ Загрузить документ</button>
 <button class="outline" onclick="knowledgeEdit()">＋ Добавить текст</button></div></div>
 <form class="knowledge-search" onsubmit="event.preventDefault();knowledgeFind()"><label for="knowledgeQuery">Поиск по названию и тексту</label>
 <div><input id="knowledgeQuery" placeholder="Например, правила возврата"><button class="outline">Найти</button></div></form>
 <div id="knowledgeRows"></div></section>`;
 await knowledgeFind();
}
async function knowledgeFind(){
 clearTimeout(knowledgeRefreshTimer);
 const q=$('#knowledgeQuery')?.value||'', rows=await api(knowledgeApi+'/sources?q='+encodeURIComponent(q));
 if(!$('#knowledgeRows')||($('#knowledgeQuery')?.value||'')!==q)return;
 $('#knowledgeRows').innerHTML=`<p class="knowledge-count">Найдено: ${rows.length}</p><div class="knowledge-list">${rows.map(r=>`
 <article class="knowledge-source"><div class="knowledge-source-main"><div class="knowledge-source-title"><b>${esc(r.title)}</b>
 <span class="knowledge-badge">${r.kind==='file'?'Документ':'Текст'}</span><span class="knowledge-badge status-${esc(r.status)}">${esc(knowledgeLabels[r.status]||r.status)}</span></div>
 <p class="knowledge-preview">${esc(r.preview||'Текст пока отсутствует')}</p>
 <small>Версия ${r.revision} · ${esc(new Date(r.updated_at).toLocaleString('ru-RU'))}</small>
 ${r.error?`<p class="knowledge-error">${esc(r.error)}</p>`:''}</div>
 <div class="knowledge-actions"><button class="outline" onclick="knowledgeOpen(${r.id})">Открыть</button>
 ${r.status==='error'?`<button class="outline" onclick="knowledgeRetry(${r.id})">Повторить</button>`:''}</div></article>`).join('')||'<p class="knowledge-empty">Источники не найдены.</p>'}</div>`;
 if(rows.some(r=>['queued','processing'].includes(r.status)))knowledgeRefreshTimer=setTimeout(()=>{
   if($('#knowledgeRows')&&knowledgeTab==='sources')knowledgeFind().catch(()=>{});
 },5000);
}
function knowledgeDialog(title,content){
 modal(`<section class="knowledge-dialog"><h2>${title}</h2>${content}</section>`);
}
function knowledgeUpload(id=null){
 knowledgeDialog(id?'Новая редакция документа':'Загрузить документ',`<form onsubmit="event.preventDefault();knowledgeSendFile(${id||'null'})">
 <label>Файл<input id="knowledgeFile" type="file" accept=".pdf,.docx,.txt,.md" required></label>
 <small>PDF, DOCX, TXT или MD, до 20 МБ</small>
 <div class="knowledge-actions"><button type="button" class="outline" onclick="closeModal()">Отмена</button><button class="primary">Сохранить</button></div></form>`);
}
async function knowledgeSendFile(id){
 const form=new FormData();form.append('file',$('#knowledgeFile').files[0]);
 await knowledgeAction(async()=>{await api(id?knowledgeApi+'/sources/'+id+'/document':knowledgeApi+'/documents',{method:'POST',body:form});closeModal();await knowledgePage()});
}
async function knowledgeOpen(id){
 await knowledgeAction(async()=>{
 const [r,versions]=await Promise.all([api(knowledgeApi+'/sources/'+id),api(knowledgeApi+'/sources/'+id+'/revisions')]);
 knowledgeDialog(esc(r.title),`<p class="knowledge-count">Версия ${r.revision} · ${esc(knowledgeLabels[r.status]||r.status)}</p>
 <div class="knowledge-document">${esc(r.body)}</div><div class="knowledge-actions">
 ${r.status==='ready'?`<button class="primary" onclick="knowledgeEdit(${id})">Редактировать текст</button>
 ${r.kind==='file'?`<button class="outline" onclick="knowledgeUpload(${id})">Заменить файл</button>`:''}`:''}
 ${['ready','error'].includes(r.status)?`<button class="danger" onclick="knowledgeDelete(${id})">Удалить</button>`:''}</div>
 <h3>История версий</h3><div class="knowledge-versions">${versions.map(v=>`<div><span>Версия ${v.revision} · ${esc(new Date(v.created_at).toLocaleString('ru-RU'))}</span>
 ${v.revision!==r.revision&&r.status==='ready'?`<button class="outline" onclick="knowledgeRestore(${id},${v.revision})">Восстановить</button>`:''}</div>`).join('')}</div>`);
 });
}
async function knowledgeEdit(id=null){
 await knowledgeAction(async()=>{
 const r=id?await api(knowledgeApi+'/sources/'+id):{title:'',body:''};
 knowledgeDialog(id?'Редактировать запись':'Добавить текст',`<form onsubmit="event.preventDefault();knowledgeSaveText(${id||'null'})">
 <label>Название<input id="knowledgeTitle" maxlength="255" required value="${esc(r.title)}"></label>
 <label>Текст<textarea id="knowledgeBody" rows="12" required>${esc(r.body)}</textarea></label>
 <div class="knowledge-actions"><button type="button" class="outline" onclick="closeModal()">Отмена</button><button class="primary">Сохранить</button></div></form>`);
 });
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
function knowledgeNewChat(){if(knowledgeBusy)return;knowledgeConversation=null;return knowledgeTabOpen('chat')}
function knowledgeScroll(){const el=$('#knowledgeMessages');if(el)el.scrollTop=el.scrollHeight}
function knowledgeBubble(role,body,sources=[]){
 const user=role==='user';
 return `<div class="knowledge-message ${user?'is-user':'is-assistant'}"><span class="knowledge-avatar" aria-hidden="true">${user?'Я':'ИИ'}</span>
 <div class="knowledge-message-content"><small>${user?'Вы':'База знаний'}</small><div class="knowledge-bubble">${esc(body)}</div>
 ${sources.length?`<div class="knowledge-citations"><small>Источники</small>${sources.map(s=>knowledgeManage()?`<button type="button" class="outline" onclick="knowledgeOpen(${Number(s.id)})">${esc(s.title)} · v${Number(s.revision)}</button>`:`<span class="knowledge-badge">${esc(s.title)} · v${Number(s.revision)}</span>`).join('')}</div>`:''}</div></div>`;
}
function knowledgeMessage(r){return knowledgeBubble('user',r.question)+knowledgeBubble('assistant',r.answer,r.sources||[])}
function knowledgeKeydown(event){
 if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing&&event.keyCode!==229){
   event.preventDefault();knowledgeAsk();
 }
}
async function knowledgeChat(){
 $('#knowledgePane').innerHTML=`<section class="knowledge-chat"><div class="knowledge-heading"><div><h3>Чат с базой знаний</h3><p>Задайте вопрос по документам компании</p></div>
 <button class="outline" id="knowledgeNew" ${knowledgeBusy?'disabled':''} onclick="knowledgeNewChat()">＋ Новый чат</button></div>
 <div id="knowledgeMessages" class="knowledge-messages" role="log" aria-live="polite"></div>
 <form class="knowledge-composer" onsubmit="event.preventDefault();knowledgeAsk()">
 <label class="knowledge-sr" for="knowledgeQuestion">Ваш вопрос</label>
 <div><textarea id="knowledgeQuestion" rows="2" maxlength="4000" required placeholder="Напишите вопрос…" onkeydown="knowledgeKeydown(event)"></textarea>
 <button class="primary" id="knowledgeSend" ${knowledgeBusy?'disabled':''}>Отправить</button></div>
 <small>Enter — отправить · Shift + Enter — новая строка</small><p id="knowledgeChatError" class="knowledge-error" role="alert"></p></form></section>`;
 const id=knowledgeConversation;
 if(id){
   const rows=await api(knowledgeApi+'/history');
   if($('#knowledgeMessages')&&knowledgeConversation===id){
     $('#knowledgeMessages').innerHTML=rows.filter(r=>r.conversation_id===id).map(knowledgeMessage).join('');
     knowledgeScroll();
   }
 }else if(!knowledgeBusy){
   $('#knowledgeMessages').innerHTML='<div class="knowledge-welcome"><span class="knowledge-avatar">ИИ</span><h3>Чем помочь?</h3><p>Спросите о правилах, процедурах или условиях из базы знаний.</p></div>';
 }
}
async function knowledgeAsk(){
 const input=$('#knowledgeQuestion'),button=$('#knowledgeSend');
 if(!input||knowledgeBusy)return;
 const question=input.value.trim();if(!question)return;
 const conversation=knowledgeConversation, messages=$('#knowledgeMessages');
 knowledgeBusy=true;button.disabled=true;button.textContent='Поиск…';input.value='';
 $('#knowledgeNew').disabled=true;
 $('#knowledgeChatError').textContent='';
 if(messages.querySelector('.knowledge-welcome'))messages.innerHTML='';
 messages.insertAdjacentHTML('beforeend',knowledgeBubble('user',question)+'<div class="knowledge-pending">Ищем ответ в базе знаний…</div>');
 knowledgeScroll();
 try{
   const r=await api(knowledgeApi+'/chat',{method:'POST',body:JSON.stringify({question,conversation_id:conversation})});
   if(knowledgeConversation===conversation){
     knowledgeConversation=r.conversation_id;
     if($('#knowledgeMessages')===messages){
       messages.querySelector('.knowledge-pending')?.remove();
       messages.insertAdjacentHTML('beforeend',knowledgeBubble('assistant',r.answer,r.sources||[]));knowledgeScroll();
     }
   }
 }catch(e){
   if($('#knowledgeMessages')===messages){
     messages.querySelector('.knowledge-pending')?.remove();
     messages.lastElementChild?.remove();
     if(!input.value)input.value=question;
     $('#knowledgeChatError').textContent=e.message;
   }
 }finally{
   knowledgeBusy=false;
   if($('#knowledgeNew'))$('#knowledgeNew').disabled=false;
   const current=$('#knowledgeSend');if(current){current.disabled=false;current.textContent='Отправить'}
   if($('#knowledgeMessages')&&$('#knowledgeMessages')!==messages&&knowledgeTab==='chat')knowledgeChat().catch(()=>{});
 }
}
async function knowledgeHistory(version){
 const rows=await api(knowledgeApi+'/history');
 if(version!==knowledgePageVersion||!$('#knowledgePane'))return;
 $('#knowledgePane').innerHTML=`<section class="knowledge-panel"><div class="knowledge-heading"><div><h3>Мои диалоги</h3><p>Вернитесь к предыдущим вопросам</p></div></div>
 <div class="knowledge-list">${rows.slice().reverse().map(r=>`<article class="knowledge-source"><div class="knowledge-source-main"><b>${esc(r.question)}</b>
 <p class="knowledge-preview">${esc(r.answer)}</p></div><button class="outline" data-id="${esc(r.conversation_id)}" onclick="knowledgeResume(this.dataset.id)">Продолжить</button></article>`).join('')||'<p class="knowledge-empty">История пуста.</p>'}</div></section>`;
}
async function knowledgeResume(id){knowledgeConversation=id;return knowledgeTabOpen('chat')}
