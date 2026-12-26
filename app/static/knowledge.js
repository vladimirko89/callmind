// Shared knowledge base. Mutations are authorized by the server.
if (!document.getElementById('knowledgeStyles')) {
 const styles=document.createElement('link');
 styles.id='knowledgeStyles'; styles.rel='stylesheet'; styles.href='/static/knowledge.css?v=13';
 document.head.appendChild(styles);
}
let knowledgeTab='chat', knowledgeConversation=null, knowledgeConfig=null;
let knowledgeRefreshTimer=null, knowledgeBusy=false, knowledgePageVersion=0;
let knowledgeOwner=null, knowledgeGeneration=0, knowledgeFolder='';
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
 if(!knowledgeManage()&&knowledgeTab==='sources')knowledgeTab='chat';
 const tabs=[['chat','Чат'],['history','История'],...(knowledgeManage()?[['sources','Источники']]:[]),['guide','Как это работает.']];
 $('#content').innerHTML=`<section class="knowledge-ui">
 <nav class="knowledge-tabs" aria-label="Разделы базы знаний">${tabs.map(([k,n])=>`<button type="button" class="${knowledgeTab===k?'is-active':''}" aria-current="${knowledgeTab===k?'page':'false'}" onclick="knowledgeTabOpen('${k}')">${n}</button>`).join('')}</nav>
 ${!config.configured?'<div class="notice">AnythingLLM не настроен. Обратитесь к администратору сервера.</div>':''}
 <div id="knowledgePane"></div></section>`;
 if(knowledgeTab==='sources')return knowledgeSources();
 if(knowledgeTab==='history')return knowledgeHistory(version);
 if(knowledgeTab==='guide')return knowledgeGuide();
 await knowledgeChat();
 const sourceId=new URLSearchParams(location.search).get('source');
 if(sourceId&&/^\d+$/.test(sourceId)&&knowledgeManage()&&!knowledgeDeepLinkOpened){
   knowledgeDeepLinkOpened=true;await knowledgeOpen(Number(sourceId));
 }
}
let knowledgeDeepLinkOpened=false;
function knowledgeGuide(){
 $('#knowledgePane').innerHTML=`<article class="knowledge-panel knowledge-guide">
 <header><span class="knowledge-guide-label">Руководство</span><h2>Как работает база знаний</h2>
 <p>Документы вашей организации доступны для вопросов в чате.</p></header>
 <section><h3>От документов к ответам</h3>
 <p>Во вкладке «Источники» вы загружаете документы или создаёте текстовые записи. Они становятся базой знаний вашей организации.</p>
 <p>Чтобы понять, как поступить по правилам компании или что ответить клиенту, задайте вопрос в чате в свободной форме. Система найдёт подходящие положения и сформирует ответ на основе базы знаний.</p></section>
 <section><h3>Загрузка</h3><ol>
 <li>Загрузите документы или создайте текстовые записи во вкладке «Источники».</li>
 <li>Дождитесь обработки. Обычно стоит подождать 5–10 минут и проверить статус источников.</li>
 <li>Если регламенты изменились, откройте нужный источник и отредактируйте его отдельно.</li>
 </ol></section>
 <section><h3>Права доступа</h3>
 <p>В настройках системы руководитель или администратор может включить или отключить доступ к разделу «База знаний» для каждого пользователя.</p>
 <p>Пользователи с ролью «Аналитик» могут задавать вопросы и просматривать свою историю. Управление источниками доступно руководителю и администратору.</p></section>
 <section class="knowledge-guide-note"><h3>Расхождения в регламентах</h3>
 <p>Если найденные положения противоречат друг другу, чат постарается показать обе версии и указать источники. Проверьте актуальные документы перед принятием решения.</p></section>
 <button class="primary" onclick="knowledgeTabOpen('chat')">Перейти в чат</button></article>`;
}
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
 <div class="knowledge-document knowledge-markdown">${knowledgeMarkdown(r.body)}</div><div class="knowledge-actions">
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
// Render a small Markdown subset. Escape every text node before adding markup.
function knowledgeMarkdown(value){
 const inline=s=>esc(s).replace(/`([^`\n]+)`/g,'<code>$1</code>')
   .replace(/\*\*([^*\n]+)\*\*/g,'<strong>$1</strong>')
   .replace(/(^|\s)\*([^*\n]+)\*(?=\s|[.,;:!?]|$)/g,'$1<em>$2</em>');
 const lines=String(value||'').replace(/\r/g,'').split('\n'), out=[];
 const cells=s=>s.trim().replace(/^\||\|$/g,'').split('|').map(v=>v.trim());
 const tableRule=s=>/^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(s||'');
 const list=s=>s.match(/^\s*(?:([-*+])|(\d+)[.)])\s+(.+)$/);
 for(let i=0;i<lines.length;){
   const line=lines[i];
   if(!line.trim()){i++;continue}
   if(/^\s*```/.test(line)){
     const code=[];i++;
     while(i<lines.length&&!/^\s*```/.test(lines[i]))code.push(lines[i++]);
     i++;out.push('<pre><code>'+esc(code.join('\n'))+'</code></pre>');continue
   }
   const heading=line.match(/^\s*(#{1,6})\s+(.+)$/);
   if(heading){const n=Math.min(heading[1].length+2,6);out.push('<h'+n+'>'+inline(heading[2])+'</h'+n+'>');i++;continue}
   if(line.includes('|')&&tableRule(lines[i+1])){
     const head=cells(line);i+=2;const rows=[];
     while(i<lines.length&&lines[i].includes('|')&&lines[i].trim())rows.push(cells(lines[i++]));
     out.push('<div class="knowledge-table"><table><thead><tr>'+head.map(c=>'<th>'+inline(c)+'</th>').join('')+
       '</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(c=>'<td>'+inline(c)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>');continue
   }
   const first=list(line);
   if(first){
     const tag=first[2]?'ol':'ul', items=[];
     while(i<lines.length){const m=list(lines[i]);if(!m||(m[2]?'ol':'ul')!==tag)break;
       items.push('<li>'+inline(m[3])+'</li>');i++}
     out.push('<'+tag+'>'+items.join('')+'</'+tag+'>');continue
   }
   const para=[line];i++;
   while(i<lines.length&&lines[i].trim()&&!list(lines[i])&&!/^\s*(#{1,6}\s|```)/.test(lines[i])
     &&!(lines[i].includes('|')&&tableRule(lines[i+1])))para.push(lines[i++]);
   out.push('<p>'+para.map(inline).join('<br>')+'</p>');
 }
 return out.join('');
}
function knowledgeBubble(role,body,sources=[]){
 const user=role==='user';
 return `<div class="knowledge-message ${user?'is-user':'is-assistant'}"><span class="knowledge-avatar" aria-hidden="true">${user?'Я':'ИИ'}</span>
 <div class="knowledge-message-content"><small>${user?'Вы':'База знаний'}</small><div class="knowledge-bubble ${user?'':'knowledge-markdown'}">${user?esc(body):knowledgeMarkdown(body)}</div>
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
async function knowledgeStream(question,conversation,onDelta){
 const response=await fetch(knowledgeApi+'/chat/stream',{method:'POST',
   headers:{'Content-Type':'application/json'},body:JSON.stringify({question,conversation_id:conversation})});
 if(!response.ok){const data=await response.json().catch(()=>({}));if(response.status===401)showLogin();
   throw Error(data.detail||'Ошибка запроса')}
 const reader=response.body.getReader(), decoder=new TextDecoder();let buffer='',result=null;
 function consume(line){
   if(!line.trim())return;
   const event=JSON.parse(line);
   if(event.type==='delta')onDelta(event.text);
   else if(event.type==='error')throw Error(event.message);
   else if(event.type==='done')result=event.result;
 }
 while(true){const {value,done}=await reader.read();buffer+=decoder.decode(value||new Uint8Array(),{stream:!done});
   const lines=buffer.split('\n');buffer=lines.pop();lines.forEach(consume);
   if(done){if(buffer)consume(buffer);break}}
 if(!result)throw Error('Соединение прервано. Проверьте историю перед повтором.');
 return result;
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
 let partial=null, accumulated='';
 try{
   const r=await knowledgeStream(question,conversation,delta=>{
     if($('#knowledgeMessages')!==messages)return;
     accumulated+=delta;
     if(!partial){messages.querySelector('.knowledge-pending')?.remove();
       messages.insertAdjacentHTML('beforeend',knowledgeBubble('assistant',''));
       partial=messages.lastElementChild;}
     partial.querySelector('.knowledge-bubble').innerHTML=knowledgeMarkdown(accumulated);knowledgeScroll();
   });
   if(knowledgeConversation===conversation){
     knowledgeConversation=r.conversation_id;
     if($('#knowledgeMessages')===messages){
       messages.querySelector('.knowledge-pending')?.remove();
       partial?.remove();
       messages.insertAdjacentHTML('beforeend',knowledgeBubble('assistant',r.answer,r.sources||[]));knowledgeScroll();
     }
   }
 }catch(e){
   if(generation!==knowledgeGeneration)return;
   if(e.message==='Диалог не найден')knowledgeConversation=null;
   if($('#knowledgeMessages')===messages){
     messages.querySelector('.knowledge-pending')?.remove();
     if(partial){
       const status=document.createElement('small');status.className='knowledge-incomplete';
       status.textContent='Ответ не завершён и мог не сохраниться в истории.';
       partial.querySelector('.knowledge-message-content').appendChild(status);
     }
     const error=$('#knowledgeChatError');error.replaceChildren();
     const message=document.createElement('span');
     message.textContent=(!e.message||e.message==='Failed to fetch'?'Соединение прервано. Проверьте сеть.':e.message);
     const retry=document.createElement('button');retry.type='button';retry.className='outline';
     retry.textContent='Повторить запрос';
     retry.onclick=()=>{
       if(knowledgeBusy)return;
       input.value=question;error.replaceChildren();knowledgeAsk();
     };
     error.append(message,' ',retry);
     if(!input.value)input.value=question;
     knowledgeScroll();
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
