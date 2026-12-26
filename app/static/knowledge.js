// Shared knowledge base. Mutations are authorized by the server.
if (!document.getElementById('knowledgeStyles')) {
 const styles=document.createElement('link');
 styles.id='knowledgeStyles'; styles.rel='stylesheet'; styles.href='/static/knowledge.css?v=9';
 document.head.appendChild(styles);
}
let knowledgeTab='chat', knowledgeConversation=null, knowledgeConfig=null;
let knowledgeRefreshTimer=null, knowledgeBusy=false, knowledgePageVersion=0;
let knowledgeOwner=null, knowledgeGeneration=0, knowledgeFolder='';
let knowledgeFindingsHidden=false;
function knowledgeReset(){knowledgeDeepLinkOpened=false;knowledgeGeneration++;knowledgePageVersion++;clearTimeout(knowledgeRefreshTimer);knowledgeConversation=null;knowledgeBusy=false;knowledgeOwner=null;knowledgeTab='chat';knowledgeFolder='';knowledgeConfig=null}
const knowledgeApi='/api/knowledge';
const knowledgeManage=()=>['admin','supervisor'].includes(ME?.role);
const knowledgeLabels={queued:'В очереди',processing:'Обработка',ready:'Готов',error:'Ошибка',deleted:'Удалён',expired:'Срок истёк'};
function knowledgeTabOpen(tab){knowledgeTab=tab;return knowledgePage()}
async function knowledgePage(){
 if(knowledgeOwner!==ME?.id){knowledgeReset();knowledgeOwner=ME?.id}
 const version=++knowledgePageVersion;
 clearTimeout(knowledgeRefreshTimer);
 header('База знаний','Общая база документов и правил компании','knowledge');
 const config=await api(knowledgeApi+'/status');
 if(version!==knowledgePageVersion||!$('#content'))return;
 knowledgeConfig=config;
 if(!knowledgeManage()&&['sources','conflicts'].includes(knowledgeTab))knowledgeTab='chat';
 const tabs=[['chat','Чат'],['history','История'],...(knowledgeManage()?[['sources','Источники'],['conflicts','Проверка базы']]:[])];
 $('#content').innerHTML=`<section class="knowledge-ui">
 <nav class="knowledge-tabs" aria-label="Разделы базы знаний">${tabs.map(([k,n])=>`<button type="button" class="${knowledgeTab===k?'is-active':''}" aria-current="${knowledgeTab===k?'page':'false'}" onclick="knowledgeTabOpen('${k}')">${n}</button>`).join('')}</nav>
 ${!config.configured?'<div class="notice">AnythingLLM не настроен. Обратитесь к администратору сервера.</div>':''}
 <div id="knowledgePane"></div></section>`;
 if(knowledgeTab==='sources')return knowledgeSources();
 if(knowledgeTab==='conflicts')return knowledgeConflicts(version);
 if(knowledgeTab==='history')return knowledgeHistory(version);
 await knowledgeChat();
 const sourceId=new URLSearchParams(location.search).get('source');
 if(sourceId&&/^\d+$/.test(sourceId)&&knowledgeManage()&&!knowledgeDeepLinkOpened){
   knowledgeDeepLinkOpened=true;await knowledgeOpen(Number(sourceId));
 }
}
let knowledgeDeepLinkOpened=false;
async function knowledgeSources(){
 $('#knowledgePane').innerHTML=`<section class="knowledge-panel"><div class="knowledge-heading"><div><h3>Источники знаний</h3><p>Документы и текстовые записи для ответов ИИ</p></div>
 <div class="knowledge-actions"><button class="primary" onclick="knowledgeUpload()">＋ Загрузить документ</button>
 <button class="outline" onclick="knowledgeEdit()">＋ Добавить текст</button>
 <button class="outline" onclick="knowledgeArchive()">Импорт ZIP / RAR</button>
 <button class="outline" onclick="knowledgeAddFolder()">＋ Папка</button></div></div>
 <form class="knowledge-search" onsubmit="event.preventDefault();knowledgeFind()"><label for="knowledgeQuery">Поиск по названию и тексту</label>
 <div><input id="knowledgeQuery" placeholder="Например, правила возврата"><button class="outline">Найти</button></div></form>
 <div id="knowledgeRows"></div></section>`;
 await knowledgeFind();
}
async function knowledgeFind(){
 clearTimeout(knowledgeRefreshTimer);
 const q=$('#knowledgeQuery')?.value||'', [all,folders]=await Promise.all([api(knowledgeApi+'/sources?q='+encodeURIComponent(q)),api(knowledgeApi+'/folders')]);
 if(!$('#knowledgeRows')||($('#knowledgeQuery')?.value||'')!==q)return;
 const paths=[...folders,...all.map(r=>r.folder_path||'')],prefix=knowledgeFolder?knowledgeFolder+'/':'';
 const children=[...new Set(paths.filter(p=>p.startsWith(prefix)&&p!==knowledgeFolder).map(p=>prefix+p.slice(prefix.length).split('/')[0]))].sort();
 const rows=q?all:all.filter(r=>(r.folder_path||'')===knowledgeFolder);
 $('#knowledgeRows').innerHTML=`<div class="knowledge-actions"><button class="outline" onclick="knowledgeNavigate('')">Корень</button>
 ${knowledgeFolder?`<span>/ ${esc(knowledgeFolder)}</span><button class="outline" onclick="knowledgeUp()">↑ Вверх</button>`:''}</div>
 <div class="knowledge-folder-grid">${q?'':children.map(p=>`<div class="knowledge-folder-item"><button class="outline" data-path="${esc(p)}" onclick="knowledgeNavigate(this.dataset.path)">📁 ${esc(p.split('/').pop())}</button><button type="button" class="knowledge-remove" data-path="${esc(p)}" title="Удалить папку" aria-label="Удалить папку" onclick="knowledgeDeleteFolder(this.dataset.path)">×</button></div>`).join('')}</div>
 <p class="knowledge-count">Файлов: ${rows.length}</p><div class="knowledge-list">${rows.map(r=>`
 <article class="knowledge-source"><div class="knowledge-source-main"><div class="knowledge-source-title"><b>${esc(r.title)}</b>
 <span class="knowledge-badge">${r.kind==='file'?'Документ':'Текст'}</span><span class="knowledge-badge status-${esc(r.status)}">${esc(knowledgeLabels[r.status]||r.status)}</span></div>
 ${knowledgeSourcePath(r)}
 <p class="knowledge-preview">${esc(r.preview||'Текст пока отсутствует')}</p>
 <small>Версия ${r.revision} · ${esc(new Date(r.updated_at).toLocaleString('ru-RU'))} · ${r.valid_until?'До '+esc(r.valid_until):'Без срока'}</small>
 ${r.error?`<p class="knowledge-error">${esc(r.error)}</p>`:''}</div>
 <div class="knowledge-actions"><button class="outline" onclick="knowledgeOpen(${r.id})">Открыть</button>
 ${['ready','error','expired'].includes(r.status)?`<button type="button" class="knowledge-remove" title="Удалить файл" aria-label="Удалить источник" onclick="knowledgeDelete(${r.id})">×</button>`:''}
 <button class="outline" onclick="knowledgeMove(${r.id})">Переместить</button>
 ${r.status==='error'?`<button class="outline" onclick="knowledgeRetry(${r.id})">Повторить</button>`:''}</div></article>`).join('')||'<p class="knowledge-empty">Источники не найдены.</p>'}</div>`;
 if(rows.some(r=>['queued','processing'].includes(r.status)))knowledgeRefreshTimer=setTimeout(()=>{
   if($('#knowledgeRows')&&knowledgeTab==='sources')knowledgeFind().catch(()=>{});
 },5000);
}
function knowledgeSourcePath(r){
 const path='/'+[r.folder_path,r.title].filter(Boolean).join('/');
 return `<p class="knowledge-path">Путь: <a href="/app/knowledge?source=${Number(r.id)}" onclick="return knowledgeFollowSource(event,${Number(r.id)})">${esc(path)}</a></p>`;
}
function knowledgeFollowSource(event,id){
 if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return true;
 event.preventDefault();knowledgeOpen(id);return false;
}
async function knowledgeDeleteFolder(path){
 if(!confirm('Удалить папку «'+path+'»? Будут удалены все вложенные папки и файлы.'))return;
 await knowledgeAction(async()=>{
   await api(knowledgeApi+'/folders?path='+encodeURIComponent(path),{method:'DELETE'});
   await knowledgeFind();
 });
}
function knowledgeNavigate(path){knowledgeFolder=path;return knowledgeFind()}
function knowledgeUp(){return knowledgeNavigate(knowledgeFolder.split('/').slice(0,-1).join('/'))}
async function knowledgeAddFolder(){const name=prompt('Имя новой папки');if(!name?.trim())return;
 await knowledgeAction(async()=>{await api(knowledgeApi+'/folders',{method:'POST',body:JSON.stringify({path:[knowledgeFolder,name.trim()].filter(Boolean).join('/')})});await knowledgeFind()})}
async function knowledgeMove(id){await knowledgeAction(async()=>{
 const [folders,rows]=await Promise.all([api(knowledgeApi+'/folders'),api(knowledgeApi+'/sources')]);
 const paths=[...new Set(['',...folders,...rows.map(r=>r.folder_path||'')])].sort();
 knowledgeDialog('Переместить источник',`<form onsubmit="event.preventDefault();knowledgeMoveSave(${id})">
 <label>Папка<select id="knowledgeMovePath">${paths.map(p=>`<option value="${esc(p)}" ${p===(rows.find(r=>r.id===id)?.folder_path||'')?'selected':''}>${esc(p||'Корень')}</option>`).join('')}</select></label>
 <div class="knowledge-actions"><button type="button" class="outline" onclick="closeModal()">Отмена</button><button class="primary">Переместить</button></div></form>`);
})}
async function knowledgeMoveSave(id){await knowledgeAction(async()=>{
 await api(knowledgeApi+'/sources/'+id+'/folder',{method:'PATCH',body:JSON.stringify({path:$('#knowledgeMovePath').value})});closeModal();await knowledgeFind()
})}
function knowledgeDialog(title,content){
 modal(`<section class="knowledge-dialog"><h2>${title}</h2>${content}</section>`);
}
function knowledgeTransfer(url,form,label){
 const formEl=$('.knowledge-dialog form');
 const buttons=[...(formEl?.querySelectorAll('button')||[])];
 buttons.forEach(b=>b.disabled=true);
 const status=document.createElement('div');status.className='knowledge-transfer';status.setAttribute('role','status');
 status.innerHTML='<span></span><progress max="100"></progress>';
 status.querySelector('span').textContent=label+'…';
 formEl?.appendChild(status);
 return new Promise((resolve,reject)=>{
   const xhr=new XMLHttpRequest();xhr.open('POST',url);
   xhr.upload.onprogress=e=>{if(e.lengthComputable){const pct=Math.round(e.loaded/e.total*100);
     status.querySelector('progress').value=pct;status.querySelector('span').textContent=label+' · '+pct+'%'}};
   xhr.upload.onload=()=>{status.querySelector('progress').removeAttribute('value');status.querySelector('span').textContent='Обрабатываем на сервере…'};
   const finish=()=>{status.remove();buttons.forEach(b=>b.disabled=false)};
   xhr.onload=()=>{finish();let data;try{data=JSON.parse(xhr.responseText)}catch{reject(Error('Некорректный ответ сервера'));return}
     if(xhr.status>=200&&xhr.status<300)resolve(data);else{if(xhr.status===401)showLogin();reject(Error(data.detail||'Ошибка загрузки'))}};
   xhr.onerror=xhr.onabort=()=>{finish();reject(Error('Передача файла прервана'))};
   xhr.send(form);
 });
}
function knowledgeUpload(id=null){
 knowledgeDialog(id?'Новая редакция документа':'Загрузить документ',`<form onsubmit="event.preventDefault();knowledgeSendFile(${id||'null'})">
 <label>Файл<input id="knowledgeFile" type="file" accept=".pdf,.docx,.txt,.md" required></label>
 ${id?'':knowledgeDateField('')}
 <small>PDF, DOCX, TXT или MD, до ${knowledgeConfig.knowledge_file_mb} МБ</small>
 <div class="knowledge-actions"><button type="button" class="outline" onclick="closeModal()">Отмена</button><button class="primary">Сохранить</button></div></form>`);
}
async function knowledgeSendFile(id){
 const form=new FormData();form.append('file',$('#knowledgeFile').files[0]);
 if($('#knowledgeValidUntil'))form.append('valid_until',$('#knowledgeValidUntil').value);
 await knowledgeAction(async()=>{await knowledgeTransfer(id?knowledgeApi+'/sources/'+id+'/document':knowledgeApi+'/documents',form,'Загрузка файла');closeModal();await knowledgePage()});
}
function knowledgeDateField(value){
 return `<label>Срок действия<input id="knowledgeValidUntil" type="date" value="${esc(value||'')}"><small>Пусто — без срока. Источник действует до конца указанного дня по UTC.</small></label>`;
}
let knowledgeArchiveFile=null;
function knowledgeArchive(){
 knowledgeArchiveFile=null;
 knowledgeDialog('Импорт архива',`<form onsubmit="event.preventDefault();knowledgeArchivePreview()">
 <label>Архив ZIP или RAR<input id="knowledgeArchiveInput" type="file" accept=".zip,.rar" required></label>
 <small>ZIP до ${knowledgeConfig.knowledge_zip_mb} МБ, RAR до ${knowledgeConfig.knowledge_rar_mb} МБ. Внутри поддерживаются PDF, DOCX, TXT и MD.</small>
 <div class="knowledge-actions"><button type="button" class="outline" onclick="closeModal()">Отмена</button><button class="primary">Просмотреть</button></div></form>`);
}
async function knowledgeArchivePreview(){
 await knowledgeAction(async()=>{
 const file=$('#knowledgeArchiveInput').files[0];if(!file)return;
 const form=new FormData();form.append('file',file);
 const data=await knowledgeTransfer(knowledgeApi+'/archives/preview',form,'Загрузка архива для просмотра');
 knowledgeArchiveFile=file;
 knowledgeDialog('Содержимое архива',`<form onsubmit="event.preventDefault();knowledgeArchiveImport()">
 <div class="knowledge-document">${data.entries.map(e=>`<label class="knowledge-archive-row"><input type="checkbox" name="archiveEntry" value="${e.index}" ${e.supported?'checked':'disabled'}> <span>${esc(e.name)} ${e.reason?'· '+esc(e.reason):''}</span></label>`).join('')||'Архив пуст'}</div>
 ${knowledgeDateField('')}<small>Выберите документы для импорта. Каждый файл занимает один источник.</small>
 <div class="knowledge-actions"><button type="button" class="outline" onclick="knowledgeArchive()">Назад</button><button class="primary">Импортировать</button></div></form>`);
 });
}
async function knowledgeArchiveImport(){
 await knowledgeAction(async()=>{
 const indices=[...document.querySelectorAll('input[name="archiveEntry"]:checked')].map(e=>Number(e.value));
 if(!indices.length||!knowledgeArchiveFile)return;
 const form=new FormData();form.append('file',knowledgeArchiveFile);form.append('indices',JSON.stringify(indices));
 form.append('valid_until',$('#knowledgeValidUntil').value);
 const result=await knowledgeTransfer(knowledgeApi+'/archives/import',form,'Загрузка архива для импорта');
 if(result.skipped?.length)alert('Импортировано: '+result.imported.length+'\nПропущено: '+result.skipped.map(x=>x.name+' — '+x.reason).join('\n'));
 knowledgeArchiveFile=null;closeModal();await knowledgePage();
 });
}
async function knowledgeOpen(id){
 await knowledgeAction(async()=>{
 const [r,versions]=await Promise.all([api(knowledgeApi+'/sources/'+id),api(knowledgeApi+'/sources/'+id+'/revisions')]);
 knowledgeDialog(esc(r.title),`${knowledgeSourcePath(r)}<p class="knowledge-count">Версия ${r.revision} · ${esc(knowledgeLabels[r.status]||r.status)} · ${r.valid_until?'До '+esc(r.valid_until):'Без срока'}</p>
 <div class="knowledge-document">${esc(r.body)}</div><div class="knowledge-actions">
 ${['ready','expired'].includes(r.status)?`<button class="primary" onclick="knowledgeEdit(${id})">Редактировать текст</button>
 <button class="outline" onclick="knowledgeValidity(${id})">Изменить срок</button>
 ${r.kind==='file'?`<button class="outline" onclick="knowledgeUpload(${id})">Заменить файл</button>`:''}`:''}
 ${['ready','error','expired'].includes(r.status)?`<button class="danger" onclick="knowledgeDelete(${id})">Удалить</button>`:''}</div>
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
 ${knowledgeDateField(r.valid_until)}
 <div class="knowledge-actions"><button type="button" class="outline" onclick="closeModal()">Отмена</button><button class="primary">Сохранить</button></div></form>`);
 });
}
async function knowledgeSaveText(id){
 await knowledgeAction(async()=>{await api(id?knowledgeApi+'/sources/'+id+'/content':knowledgeApi+'/texts',{method:id?'PATCH':'POST',
 body:JSON.stringify({title:$('#knowledgeTitle').value,body:$('#knowledgeBody').value,valid_until:$('#knowledgeValidUntil').value})});closeModal();await knowledgePage()});
}
async function knowledgeValidity(id){
 await knowledgeAction(async()=>{
 const r=await api(knowledgeApi+'/sources/'+id);
 knowledgeDialog('Срок действия',`<form onsubmit="event.preventDefault();knowledgeSaveValidity(${id})">
 ${knowledgeDateField(r.valid_until)}<div class="knowledge-actions"><button type="button" class="outline" onclick="closeModal()">Отмена</button><button class="primary">Сохранить</button></div></form>`);
 });
}
async function knowledgeSaveValidity(id){
 await knowledgeAction(async()=>{await api(knowledgeApi+'/sources/'+id+'/validity',{method:'PATCH',
 body:JSON.stringify({valid_until:$('#knowledgeValidUntil').value})});closeModal();await knowledgePage()});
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
 $('#knowledgeMessages').innerHTML='<div class="knowledge-welcome"><span class="knowledge-avatar">ИИ</span><h3>Чем помочь?</h3><p>Спросите о правилах, процедурах или условиях из базы знаний.</p></div>';
 if(id){
   const rows=await api(knowledgeApi+'/history?conversation_id='+encodeURIComponent(id));
   if($('#knowledgeMessages')&&knowledgeConversation===id){
     if(!rows.length){knowledgeConversation=null;return}
     $('#knowledgeMessages').innerHTML=rows.map(knowledgeMessage).join('');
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
 const conversation=knowledgeConversation, messages=$('#knowledgeMessages'),generation=knowledgeGeneration;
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
   if(generation!==knowledgeGeneration)return;
   if(e.message==='Диалог не найден')knowledgeConversation=null;
   if($('#knowledgeMessages')===messages){
     messages.querySelector('.knowledge-pending')?.remove();
     messages.lastElementChild?.remove();
     if(!input.value)input.value=question;
     $('#knowledgeChatError').textContent=e.message;
   }
 }finally{
   if(generation!==knowledgeGeneration)return;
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
let knowledgeCandidateOffset=0, knowledgeCandidateFilter='likely';
async function knowledgeConflicts(version=knowledgePageVersion){
 const [data,candidates,summary]=await Promise.all([api(knowledgeApi+'/conflicts?grouped=true'),api(knowledgeApi+'/conflicts/candidates?grouped=true&offset='+knowledgeCandidateOffset+'&limit=100&category='+knowledgeCandidateFilter),api(knowledgeApi+'/conflicts/candidates/summary')]);
 if(version!==knowledgePageVersion||!$('#knowledgePane'))return;
 knowledgeConflictGroups=new Map(data.conflicts.map(c=>[c.id,c.members]));
 $('#knowledgePane').innerHTML=`<section class="knowledge-panel knowledge-check-panel ${knowledgeFindingsHidden?"knowledge-findings-hidden":""}"><div class="knowledge-heading"><div><h3>Проверка базы</h3>
 <p>Возможные противоречия требуют решения руководителя или администратора.</p></div>
 <button class="outline" onclick="knowledgeScan()" ${data.semantic_available?'':'disabled'}>Найти похожие положения</button></div>
 <div class="knowledge-check-controls">
 <button class="outline" onclick="knowledgeToggleFindings()">${knowledgeFindingsHidden?'Показать результаты':'Скрыть результаты'}</button>
 <button class="outline" onclick="knowledgePauseCheck(${!data.paused})">${data.paused?'▶ Продолжить':'Ⅱ Пауза'}</button>
 <button class="outline knowledge-reset-button" onclick="knowledgeResetCheck()">Сбросить проверку</button>
 <span class="knowledge-check-state">${data.paused?'На паузе':'Фоновая проверка включена'}</span></div>
 <label class="knowledge-mode">Режим проверки<select onchange="knowledgeSetCheckMode(this.value)">
 <option value="local" ${data.mode==='local'?'selected':''}>Только локально · AnythingLLM</option>
 <option value="cloud" ${data.mode==='cloud'?'selected':''}>AnythingLLM + облачная проверка</option></select></label>
 <p class="knowledge-count">AnythingLLM находит похожие положения. Сходство само по себе не подтверждает противоречие.</p>
 ${!data.semantic_available?'<p class="notice">AnythingLLM не настроен.</p>':''}
 ${data.mode==='cloud'&&!data.configured?'<p class="notice">Для облачной проверки подключите токен ИИ в настройках базы знаний.</p>':''}
 ${data.semantic_available?`<progress class="knowledge-progress" max="${Math.max(1,data.progress.total)}" value="${data.progress.done}"></progress><p class="knowledge-count">Проверено источников: ${data.progress.done} из ${data.progress.total} · В очереди: ${data.progress.queued+data.progress.waiting} · Ошибок: ${data.progress.errors}</p>
 ${data.scans.filter(s=>s.error).map(s=>`<p class="knowledge-error">Источник №${s.source_id}: ${esc(s.error)}</p>`).join('')}`:''}
 <h3>Отбор положений</h3>
 <div class="knowledge-triage">
 <label class="knowledge-mode">Показать<select onchange="knowledgeFilterCandidates(this.value)">
 ${[['priority','Приоритетные',summary.priority],['likely','Вероятные противоречия',summary.likely],['attention','Требуют внимания',summary.attention],['similar','Похожие положения',summary.similar],['related','Связь не установлена',summary.related],['duplicates','Повторные пары',summary.duplicates],['all','Все пары',summary.priority+summary.similar+summary.related+summary.duplicates]].map(([key,label,count])=>`<option value="${key}" ${knowledgeCandidateFilter===key?'selected':''}>${label} (${count})</option>`).join('')}</select></label>
 <button class="outline" onclick="knowledgeRebuildTriage()">Повторить локальный отбор</button>
 <small>${summary.pending_triage?'В очереди локального отбора: '+summary.pending_triage:'Локальный отбор завершён'}. Оценка предварительная.</small></div>
 <p class="knowledge-count">По умолчанию показаны вероятные противоречия. Неоднозначные пары доступны в разделе «Требуют внимания». Похожие, повторные пары и пары без установленной связи доступны в фильтре.</p>
 ${data.mode==='cloud'? `<button class="primary" onclick="knowledgeConfirmCandidates()" ${data.configured?'':'disabled'}>Подтвердить вероятные через ИИ</button>`:''}
 <div class="knowledge-list knowledge-findings">${candidates.map(c=>`<article class="knowledge-conflict">
 <div class="knowledge-actions">${['pending','error'].includes(c.status)?`
 <button class="knowledge-remove" title="Убрать пару" onclick="knowledgeRemoveCandidate(${c.id})">×</button>`:''}
 <span class="knowledge-badge">${esc(({likely:'Вероятное противоречие',attention:'Требует внимания',similar:'Похожее положение',related:'Связь не установлена'})[c.category]||'Требует внимания')}</span>
 ${c.members>1?`<button class="outline" onclick="knowledgeOpenRule('${c.rule_key}',0)">Источники (${c.members})</button>`:''}
 ${c.duplicate_of?`<span class="knowledge-badge">Повтор пары №${c.duplicate_of}</span>`:''}
 <span class="knowledge-badge">${esc(({pending:'Ожидает решения',queued:'В очереди',confirmed:'Есть противоречие',no_conflict:'Противоречие не подтверждено',error:'Ошибка'})[c.status]||c.status)}</span></div>
 <div class="knowledge-compare">${[c.a,c.b].map(r=>`<div><b>${esc(r.title)}</b><blockquote>${esc(r.quote)}</blockquote>
 <small>${esc(r.id===c.a.id?c.context_a:c.context_b)}</small><button class="outline" onclick="knowledgeOpen(${r.id})">Открыть источник</button></div>`).join('')}</div>
 ${c.reason?`<p class="knowledge-count">${esc(c.reason)}</p>`:''}
 ${data.mode==='cloud'&&data.configured&&c.triage_state==='done'&&!c.duplicate_of&&['pending','error'].includes(c.status)?`<button class="outline" onclick="knowledgeConfirmOne(${c.id})">Подтвердить через ИИ</button>`:''}
 ${c.error?`<p class="knowledge-error">${esc(c.error)}</p>`:''}</article>`).join('')||'<p class="knowledge-empty">Похожие положения пока не найдены.</p>'}</div>
 <div class="knowledge-actions">
 ${knowledgeCandidateOffset>0?'<button class="outline" onclick="knowledgeCandidatePage(-1)">← Назад</button>':''}
 <small>Страница ${Math.floor(knowledgeCandidateOffset/100)+1}</small>
 ${candidates.length===100?'<button class="outline" onclick="knowledgeCandidatePage(1)">Далее →</button>':''}</div>
 ${data.usage?`<p class="knowledge-count">Токены ИИ за всё время проверки · Запросов: ${Number(data.usage.requests).toLocaleString('ru-RU')} · Вход: ${Number(data.usage.prompt_tokens).toLocaleString('ru-RU')} токенов (из кеша: ${Number(data.usage.cache_hit_tokens).toLocaleString('ru-RU')}) · Выход: ${Number(data.usage.completion_tokens).toLocaleString('ru-RU')} токенов · Списано за базу знаний: ${Number(data.usage.charged_rub||0).toLocaleString('ru-RU',{style:'currency',currency:'RUB',maximumFractionDigits:6})} · Расход провайдера: ${data.usage.estimated_usd == null?'тариф не настроен':Number(data.usage.estimated_usd).toLocaleString('ru-RU',{style:'currency',currency:'USD',maximumFractionDigits:6})}</p>`:''}
 <div class="knowledge-list knowledge-findings">${data.conflicts.map(c=>`<article class="knowledge-conflict">
 <span class="knowledge-badge">${esc(({open:'Требует решения',dismissed:'Не противоречие',deferred:'Отложено',resolved:'Исправлено',obsolete:'Версии изменились'})[c.status]||c.status)}</span>
 ${c.members?.length>1?`<button class="outline" onclick="knowledgeConflictGroup(${c.id})">Источники (${c.members.length})</button>`:''}
 <p>${esc(c.explanation)}</p><div class="knowledge-compare">${[c.a,c.b].map(s=>`<div><b>${esc(s.title)}</b><blockquote>${esc(s.quote)}</blockquote>
 <button class="outline" onclick="knowledgeOpen(${s.id})">Открыть источник</button></div>`).join('')}</div>
 ${c.reason?`<p class="knowledge-count">Решение: ${esc(c.reason)} · №${c.reviewed_by||'—'} · ${esc(new Date(c.reviewed_at).toLocaleString('ru-RU'))}</p>`:''}
 <button class="outline" onclick="knowledgeDecisionHistory(${c.id})">История решений</button>
 ${['open','deferred'].includes(c.status)?`<div class="knowledge-actions">
 <button class="outline" data-id="${c.a.id}" data-quote="${esc(c.a.quote)}" onclick="knowledgeEditQuote(this)">Исправить первый</button>
 <button class="outline" data-id="${c.b.id}" data-quote="${esc(c.b.quote)}" onclick="knowledgeEditQuote(this)">Исправить второй</button>
 <button class="outline" onclick="knowledgeReview(${c.id},'dismissed')">Не противоречие</button>
 <button class="outline" onclick="knowledgeReview(${c.id},'deferred')">Отложить</button>
 <button class="primary" onclick="knowledgeReview(${c.id},'resolved')">Отметить исправленным</button></div>`:''}</article>`).join('')||'<p class="knowledge-empty">Проверенных конфликтов пока нет.</p>'}</div></section>`;
 if(!data.paused&&(summary.pending_triage||data.progress.queued||data.progress.waiting||candidates.some(c=>c.status==='queued')))knowledgeRefreshTimer=setTimeout(()=>{
   if(knowledgeTab==='conflicts'&&$('#knowledgePane'))knowledgeConflicts().catch(()=>{});
 },10000);
}
function knowledgeToggleFindings(){
 knowledgeFindingsHidden=!knowledgeFindingsHidden;
 return knowledgeConflicts();
}
async function knowledgePauseCheck(paused){
 await knowledgeAction(async()=>{await api(knowledgeApi+'/conflicts/pause',{method:'POST',body:JSON.stringify({paused})});await knowledgeConflicts()});
}
async function knowledgeResetCheck(){
 if(!confirm('Сбросить найденные пары и прогресс? Решения по противоречиям и учёт токенов сохранятся. Проверка останется на паузе.'))return;
 await knowledgeAction(async()=>{await api(knowledgeApi+'/conflicts/reset',{method:'POST'});await knowledgeConflicts()});
}
let knowledgeConflictGroups=new Map();
async function knowledgeOpenRule(key,offset=0){
 await knowledgeAction(async()=>{
 const rows=await api(knowledgeApi+'/conflicts/candidates?category=all&rule_key='+encodeURIComponent(key)+'&limit=100&offset='+offset);
 knowledgeDialog('Источники правила',rows.map(c=>`<div class="knowledge-conflict"><div class="knowledge-compare">${[c.a,c.b].map(r=>`<div><b>${esc(r.title)}</b><blockquote>${esc(r.quote)}</blockquote>
 <button class="outline" onclick="knowledgeOpen(${r.id})">Открыть источник</button></div>`).join('')}</div></div>`).join('')+
 `<div class="knowledge-actions">${offset?`<button class="outline" onclick="knowledgeOpenRule('${key}',${Math.max(0,offset-100)})">Назад</button>`:''}
 ${rows.length===100?`<button class="outline" onclick="knowledgeOpenRule('${key}',${offset+100})">Далее</button>`:''}</div>`);
 });
}
function knowledgeConflictGroup(id){
 const rows=knowledgeConflictGroups.get(id)||[];
 knowledgeDialog('Источники противоречия',rows.map(c=>`<div class="knowledge-conflict"><div class="knowledge-compare">${[c.a,c.b].map(r=>`<div><b>${esc(r.title)}</b><blockquote>${esc(r.quote)}</blockquote>
 <button class="outline" onclick="knowledgeOpen(${r.id})">Открыть источник</button></div>`).join('')}</div>
 <button class="outline" onclick="knowledgeDecisionHistory(${c.id})">История решений</button></div>`).join(''));
}
function knowledgeFilterCandidates(value){
 knowledgeCandidateFilter=value;knowledgeCandidateOffset=0;return knowledgeConflicts();
}
async function knowledgeRebuildTriage(){
 if(!confirm('Повторить локальный отбор непроверенных пар?'))return;
 await knowledgeAction(async()=>{await api(knowledgeApi+'/conflicts/triage/rebuild',{method:'POST'});await knowledgeConflicts()});
}
async function knowledgeConfirmOne(id){
 if(!confirm('Отправить эту пару внешнему ИИ? Это потребует токенов.'))return;
 await knowledgeAction(async()=>{await api(knowledgeApi+'/conflicts/candidates/confirm',{method:'POST',body:JSON.stringify({ids:[id]})});await knowledgeConflicts()});
}
function knowledgeCandidatePage(direction){
 knowledgeCandidateOffset=Math.max(0,knowledgeCandidateOffset+direction*100);return knowledgeConflicts();
}
async function knowledgeSetCheckMode(mode){
 await knowledgeAction(async()=>{await api(knowledgeApi+'/conflicts/mode',{method:'POST',body:JSON.stringify({mode})});await knowledgeConflicts()});
}
async function knowledgeRemoveCandidate(id){
 await knowledgeAction(async()=>{await api(knowledgeApi+'/conflicts/candidates/'+id,{method:'DELETE'});await knowledgeConflicts()});
}
async function knowledgeConfirmCandidates(){
 if(!confirm('Отправить все вероятные противоречия без дублей во внешний ИИ? Это потребует токенов.'))return;
 await knowledgeAction(async()=>{await api(knowledgeApi+'/conflicts/candidates/confirm-remaining?category=likely',{method:'POST'});await knowledgeConflicts()});
}
async function knowledgeDecisionHistory(id){
 await knowledgeAction(async()=>{
 const rows=await api(knowledgeApi+'/conflicts/'+id+'/decisions');
 const labels={dismissed:'Не противоречие',deferred:'Отложено',resolved:'Исправлено'};
 knowledgeDialog('История решений',`<div class="knowledge-versions">${rows.map(r=>`<div><span>
 <b>${esc(labels[r.status]||r.status)}</b> · №${r.reviewed_by||'—'} · ${esc(new Date(r.reviewed_at).toLocaleString('ru-RU'))}<br>
 ${esc(r.reason)}</span></div>`).join('')||'<p class="knowledge-empty">Решений пока нет.</p>'}</div>`);
 });
}
async function knowledgeEditQuote(button){
 await knowledgeEdit(Number(button.dataset.id));
 const field=$('#knowledgeBody');if(!field)return;
 const pos=field.value.indexOf(button.dataset.quote);
 if(pos>=0){field.focus();field.setSelectionRange(pos,pos+button.dataset.quote.length)}
}
async function knowledgeScan(){
 const pane=$('#knowledgePane');if(pane)pane.insertAdjacentHTML('afterbegin','<div class="notice" role="status"><progress class="knowledge-progress"></progress> Запускаем фоновую проверку…</div>');
 await knowledgeAction(async()=>{await api(knowledgeApi+'/conflicts/scan',{method:'POST'});if(knowledgeTab==='conflicts')await knowledgeConflicts()});
}
function knowledgeReview(id,status){
 const title=({dismissed:'Подтвердить отсутствие противоречия',deferred:'Отложить решение',resolved:'Отметить исправленным'})[status];
 knowledgeDialog(title,`<form onsubmit="event.preventDefault();knowledgeSaveReview(${id},'${status}')">
 <label>Причина<textarea id="knowledgeReviewReason" required maxlength="2000" rows="4"></textarea></label>
 <div class="knowledge-actions"><button type="button" class="outline" onclick="closeModal()">Отмена</button><button class="primary">Сохранить</button></div></form>`);
}
async function knowledgeSaveReview(id,status){
 await knowledgeAction(async()=>{await api(knowledgeApi+'/conflicts/'+id+'/review',{method:'POST',
 body:JSON.stringify({status,reason:$('#knowledgeReviewReason').value})});closeModal();await knowledgeConflicts()});
}
