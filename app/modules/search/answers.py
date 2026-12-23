"""Existing analytical answer and previous-period comparison."""
import os
import json
from datetime import datetime, timedelta
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.database import release_db_connection
from app.modules.calls.models import Call
from app.modules.calls.queries import normalize_topic, analysis_ready, is_analysis_ready
from app.modules.settings.service import getset
from app.modules.settings.company import company_context


async def explain_search_results(s:Session,q:str,rows:list[Call],plan:dict):
    if plan.get('intent')!='analysis': return ''
    key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
    compact=[{'date':c.started_at.isoformat(),'topic':normalize_topic(c.topic),'summary':c.summary,'emotion':c.emotion_score,'sentiment':c.sentiment,'target':c.target,'conversion':c.conversion_success,'upsell_offered':c.upsell_offered,'risks':c.risks} for c in rows[:160]]
    comparison=None
    if any(x in q.lower() for x in ['стало больше','стало меньше','сравни']) and plan.get('date_from') and plan.get('date_to'):
        try:
            cur_from=datetime.fromisoformat(str(plan['date_from']).replace('Z','+00:00')).replace(tzinfo=None); cur_to=datetime.fromisoformat(str(plan['date_to']).replace('Z','+00:00')).replace(tzinfo=None); span=max(cur_to-cur_from,timedelta(days=1)); prev_to=cur_from; prev_from=prev_to-span
            pst=select(Call).where(Call.started_at>=prev_from,Call.started_at<prev_to)
            if plan.get('sentiment')=='negative': pst=pst.where(analysis_ready(),(Call.sentiment=='negative')|(Call.emotion_score<0))
            prev=s.scalars(pst).all(); comparison={'current_count':len(rows),'previous_count':len(prev),'previous_from':prev_from.isoformat(),'previous_to':prev_to.isoformat(),'previous':[{'topic':normalize_topic(c.topic),'summary':c.summary,'emotion':c.emotion_score,'risks':c.risks} for c in prev[:100]]}
        except Exception: comparison=None
    if not key:
        neg=sum(1 for c in rows if is_analysis_ready(c) and (c.emotion_score<0 or c.sentiment=='negative')); extra=f" Предыдущий сопоставимый период: {comparison['previous_count']} звонков." if comparison else ''; return f'В выбранной выборке {len(rows)} звонков, негативных — {neg}.{extra} Для детального объяснения причин настройте DeepSeek API.'
    ctx=company_context(s); model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
    prompt=f'''Ответь на аналитический вопрос пользователя по агрегированным данным звонков. Не выдумывай причины, которых нет в данных. Дай 3-7 конкретных выводов и числа. Контекст компании: {ctx['type']}; {ctx['description']}. Вопрос: {q}. Данные текущего периода: {json.dumps(compact,ensure_ascii=False)}. Сравнение с предыдущим периодом: {json.dumps(comparison,ensure_ascii=False) if comparison else 'нет'}'''
    try:
        release_db_connection(s)
        async with httpx.AsyncClient(timeout=60) as c:
            r=await deepseek_budget.tracked_post(c,'explain_search_results',None,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':'Ты аналитик колл-центра. Отвечай кратко, фактами, на русском.'},{'role':'user','content':prompt}],'thinking':{'type':'disabled'}}); r.raise_for_status(); return r.json()['choices'][0]['message']['content']
    except Exception: return ''
