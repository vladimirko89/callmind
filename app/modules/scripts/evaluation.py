"""Automatic script evaluation within the existing call-analysis transaction."""
import json
import os
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.database import release_db_connection
from app.modules.settings.service import getset
from app.modules.calls.models import Call
from .models import Script, ScriptScore

class ScriptEvaluator:
    def __init__(self, *, company_context):
        self.company_context = company_context

    async def evaluate_script_internal(self,s:Session, sc:Script, call:Call):
        crit=json.loads(sc.criteria_json or '[]'); key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY','')); details=[]; score=0
        if key and call.transcript:
            ctx=self.company_context(s); model=getset(s,'deepseek_model','deepseek-v4-flash')
            prompt=f'''Оцени соблюдение скрипта по каждому критерию 0-10. Учитывай смысл фраз, а не дословное совпадение. Контекст компании: {ctx['type']}; {ctx['description']}. Верни JSON {{"score":0,"details":[{{"criterion":"","score":0,"comment":""}}]}}. Критерии:{json.dumps(crit,ensure_ascii=False)} Транскрипт:{call.transcript}'''
            try:
                release_db_connection(s)
                async with httpx.AsyncClient(timeout=45) as c:
                    r=await deepseek_budget.tracked_post(c,'evaluate_script_internal',call.id,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}'},json={'model':model,'messages':[{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}); r.raise_for_status(); a=json.loads(r.json()['choices'][0]['message']['content']); score=float(a.get('score',0) or 0); details=a.get('details',[])
            except Exception: pass
        if not details:
            details=[{'criterion':x.get('name','Критерий'),'score':0,'comment':'Требуется оценка ИИ.'} for x in crit]; score=0
        old=s.scalar(select(ScriptScore).where(ScriptScore.script_id==sc.id,ScriptScore.call_id==call.id))
        if old: old.score=score; old.details_json=json.dumps(details,ensure_ascii=False); old.conversion_success=bool(call.conversion_success)
        else: s.add(ScriptScore(script_id=sc.id,call_id=call.id,score=score,details_json=json.dumps(details,ensure_ascii=False),conversion_success=bool(call.conversion_success)))
