"""Local date/intent defaults and the existing AI query planner."""
import os
import re
import json
from datetime import datetime, timedelta, timezone
import httpx
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.database import release_db_connection
from app.modules.settings.service import getset
from app.modules.settings.company import company_context


def _search_date_range(q:str):
    q=(q or '').lower(); now=datetime.now(timezone(timedelta(hours=3))).replace(tzinfo=None)
    if 'сегодня' in q: return now.replace(hour=0,minute=0,second=0,microsecond=0), now
    if 'вчера' in q:
        d=(now-timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0); return d,d+timedelta(days=1)
    if 'этот месяц' in q or 'за месяц' in q or 'в этом месяце' in q: return now.replace(day=1,hour=0,minute=0,second=0,microsecond=0),now
    if 'эту неделю' in q or 'за неделю' in q:
        d=(now-timedelta(days=now.weekday())).replace(hour=0,minute=0,second=0,microsecond=0); return d,now
    return None,None

async def search_plan(s:Session,q:str):
    start,end=_search_date_range(q); low=q.lower()
    plan={'intent':'analysis' if any(x in low for x in ['почему','стало больше','стало меньше','динамик','сравни','причин']) else 'calls','retrieval_query':q,'semantic_scan':True,'terms':[],'concepts':[],'date_from':start.isoformat() if start else '', 'date_to':end.isoformat() if end else '', 'sentiment':'negative' if any(x in low for x in ['негативные звонки','негативных звонков','клиент недовол','клиенты недовол','плохие звонки']) else '', 'upsell_offered':False if ('не предлож' in low and any(x in low for x in ['допрод','напит','дополн'])) else None,'upsell_success':None,'conversion_success':None,'target':None,'quality_eligible':None}
    base=[x for x in re.findall(r'[0-9A-Za-zА-Яа-яЁё]{3,}',low) if x not in {'разговоры','разговор','говорили','говорил','говорит','где','которые','про','было','были','звонок','звонки','найти','покажи','сегодня','этот','месяц','почему'}]
    key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
    if not key: plan['terms']=list(dict.fromkeys(base))[:12]; return plan
    ctx=company_context(s); model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
    schema={'intent':'calls','retrieval_query':'','semantic_scan':True,'terms':[],'concepts':[],'date_from':'','date_to':'','sentiment':'','upsell_offered':None,'upsell_success':None,'conversion_success':None,'target':None,'quality_eligible':None,'negated':False}
    prompt=f'''Разбери человеческий поисковый запрос по телефонной аналитике в JSON {json.dumps(schema,ensure_ascii=False)}.
Контекст компании: {ctx['type']}; {ctx['description']}.
Текущее локальное время: {datetime.now(timezone(timedelta(hours=3))).isoformat()}.
intent=analysis если пользователь спрашивает почему, сравнение, динамику или просит объяснение; иначе calls.
retrieval_query = перепиши запрос в условие отбора КОНКРЕТНЫХ звонков, убрав вопросительную/аналитическую оболочку. Пример: «почему в этом месяце стало больше негативных звонков» → «звонки этого месяца с выраженным недовольством/негативной эмоцией клиента»; «почему клиенты отказываются от роллов» → «звонки, где клиент отказался или передумал покупать роллы/суши».
semantic_scan=true почти всегда для смысловых запросов; false только для чистого поиска номера/ID или точной фразы.
terms: 8-30 коротких смысловых слов/словосочетаний для локального поиска. Обязательно расширяй понятия гипонимами, синонимами и конкретными примерами с учётом бизнеса. Например «напитки» должно включать напиток, вода, кола, coca-cola, pepsi, sprite, фанта, сок, лимонад, чай, кофе и другие вероятные напитки; «роллы» — суши и конкретные типы роллов. concepts: 2-8 абстрактных смысловых понятий запроса. Не ограничивайся дословным совпадением. Для запроса «оператор не предложил напитки» upsell_offered=false только если это именно проверка факта предложения как допродажи. Для дат верни ISO.
Запрос: {q}'''
    try:
        release_db_connection(s)
        async with httpx.AsyncClient(timeout=45) as c:
            r=await deepseek_budget.tracked_post(c,'search_plan',None,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}})
            r.raise_for_status(); ai=json.loads(r.json()['choices'][0]['message']['content'])
            for k in schema:
                if k in ai and ai[k] not in ('',None,[]): plan[k]=ai[k]
            plan['terms']=list(dict.fromkeys(base+[str(x).lower().strip() for x in ai.get('terms',[]) if str(x).strip()]))[:30]; plan['concepts']=[str(x).lower().strip() for x in ai.get('concepts',[]) if str(x).strip()][:8]; plan['negated']=bool(plan.get('negated') or any(x in low for x in ['ничего не было про','не было про','не упомина','не обсужда','без ','ничего про','не было никаких']))
    except Exception: plan['terms']=list(dict.fromkeys(base))[:12]
    return plan
