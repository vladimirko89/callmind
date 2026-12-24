"""The existing bounded semantic reranker and provider request."""
import os
import json
import httpx
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.database import release_db_connection
from app.modules.calls.queries import normalize_topic
from app.modules.calls.models import Call
from app.modules.settings.service import getset
from app.modules.settings.company import company_context


async def semantic_filter_candidates(s:Session,q:str,candidates:list[Call],limit:int=30,batch_size:int=30,negated=False):
    """Deep semantic reranker over one small, locally selected batch."""
    key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
    if not key or not candidates: return [],{}
    ctx=company_context(s); model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
    selected=[]; meta={}; pool=candidates[:limit]
    for offset in range(0,len(pool),batch_size):
        batch=pool[offset:offset+batch_size]; compact=[]
        for call in batch:
            tr=(call.transcript or '').strip()
            if len(tr)>1800: tr=tr[:1050]+' ... '+tr[-650:]
            try: tags=json.loads(call.search_tags or '[]')
            except Exception: tags=[]
            compact.append({'id':call.id,'topic':normalize_topic(call.topic),'summary':(call.summary or '')[:450],'tags':tags,'transcript':tr})
        prompt=f'''Ты — движок семантического поиска по телефонным звонкам.
Контекст компании: {ctx['type']}; {ctx['description']}.
Запрос пользователя: {q}
Для КАЖДОГО звонка реши, соответствует ли он запросу ПО СМЫСЛУ. Не требуй точного совпадения слов. Учитывай категории и подкатегории (кола/вода/сок/лимонад являются напитками), синонимы, перефразирование, разговорную речь, отрицание, отсутствие действия, роли участников и результат разговора. Для запроса «не предложил напитки» совпадение есть только если предложение напитков было уместно по контексту, но оператор его не сделал. ОСОБОЕ ПРАВИЛО ДЛЯ ЗАПРОСОВ С ОТРИЦАНИЕМ: если запрос означает «ничего не было про ТЕМУ» / «без ТЕМЫ» / «ТЕМА не упоминалась» (например «покажи разговоры где ничего не было про напитки»), то match=true ТОЛЬКО когда тема ПОЛНОСТЬЮ ОТСУТСТВУЕТ в разговоре — ни по словам темы, ни по синонимам, ни по обсуждению. Если тема хоть как-то упоминается (предложение, вопрос, отказ клиента, обсуждение) — ЭТО match=false. Не путай «ничего не было про X» с «отказ от X»: отказ от напитков — это РАЗГОВОР ПРО НАПИТКИ, значит match=false. Не придумывай факты. Если данных недостаточно — match=false.
Верни ТОЛЬКО JSON: {{"matches":[{{"id":1,"match":true,"score":0.97,"reason":"краткая причина"}}]}}. score 0..1.
Звонки: {json.dumps(compact,ensure_ascii=False)}'''
        try:
            release_db_connection(s)
            async with httpx.AsyncClient(timeout=90) as client:
                r=await deepseek_budget.tracked_post(client,'semantic_filter_candidates',None,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':'Классифицируй строго по смыслу запроса. Возвращай JSON.'},{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}})
                r.raise_for_status(); data=json.loads(r.json()['choices'][0]['message']['content'])
            byid={c.id:c for c in batch}
            for item in data.get('matches',[]):
                try: cid=int(item.get('id')); score=float(item.get('score',0) or 0)
                except Exception: continue
                if cid in byid and item.get('match') and score>=0.55:
                    if cid not in meta: selected.append(byid[cid])
                    meta[cid]={'semantic_score':round(score,3),'semantic_reason':str(item.get('reason') or '')}
        except Exception as e:
            print('Semantic search batch warning:',offset,e)
    return selected,meta
