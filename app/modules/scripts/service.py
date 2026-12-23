"""Script catalogue, uploads, deletion and manual call evaluation."""
import json
import os
import uuid
from pathlib import Path
import httpx
from fastapi import Depends, HTTPException, UploadFile, File, Form
from sqlalchemy import select
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.database import db
from app.modules.identity.auth import current_user, manager, admin
from app.modules.identity.access import require_section
from app.modules.settings.service import getset
from app.modules.calls.models import Call
from .models import Script, ScriptScore
from .documents import read_script

class ScriptService:
    def __init__(self, *, uploads: Path):
        self.uploads = uploads

    def scripts(self,u=Depends(current_user),s:Session=Depends(db)):
        require_section(u,'scripts')
        return [{'id':x.id,'name':x.name,'criteria':json.loads(x.criteria_json or '[]'),'created_at':x.created_at.isoformat()} for x in s.scalars(select(Script).order_by(Script.created_at.desc())).all()]

    async def script_add(self,file:UploadFile=File(...),name:str=Form(''),u=Depends(manager),s:Session=Depends(db)):
        path=self.uploads/f'script-{uuid.uuid4().hex}{Path(file.filename).suffix}'; path.write_bytes(await file.read()); text=read_script(path)
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
        criteria=[]
        if key:
            async with httpx.AsyncClient(timeout=90) as c:
                r=await deepseek_budget.tracked_post(c,'script_add',None,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}'},json={'model':getset(s,'deepseek_model','deepseek-v4-flash'),'messages':[{'role':'system','content':'Верни JSON {"criteria":[{"name":"","description":""}]}. Выдели 5-12 проверяемых требований из скрипта разговора.'},{'role':'user','content':text[:30000]}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}); criteria=json.loads(r.json()['choices'][0]['message']['content']).get('criteria',[])
        if not criteria: criteria=[{'name':'Приветствие','description':'Оператор представился и поприветствовал клиента.'},{'name':'Выявление запроса','description':'Оператор уточнил потребность клиента.'},{'name':'Следующий шаг','description':'Оператор зафиксировал конкретное дальнейшее действие.'}]
        x=Script(name=name or file.filename,text=text,criteria_json=json.dumps(criteria,ensure_ascii=False)); s.add(x); s.commit(); return {'id':x.id,'criteria':criteria}

    def script_delete(self,sid:int,u=Depends(admin),s:Session=Depends(db)):
        x=s.get(Script,sid)
        if not x: raise HTTPException(404,'Скрипт не найден')
        s.query(ScriptScore).filter(ScriptScore.script_id==sid).delete()
        s.delete(x); s.commit(); return {'ok':True}

    async def script_eval(self,sid:int,cid:int,u=Depends(admin),s:Session=Depends(db)):
        sc=s.get(Script,sid); call=s.get(Call,cid); crit=json.loads(sc.criteria_json or '[]'); details=[]
        # Use general DeepSeek endpoint if available; fallback deterministic demo
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
        if key:
            prompt=f'Оцени соблюдение скрипта по каждому критерию 0-10. Верни JSON {{"score":0,"details":[{{"criterion":"","score":0,"comment":""}}]}}. Критерии:{json.dumps(crit,ensure_ascii=False)} Транскрипт:{call.transcript}'
            async with httpx.AsyncClient(timeout=90) as c:
                r=await deepseek_budget.tracked_post(c,'script_eval',cid,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}'},json={'model':getset(s,'deepseek_model','deepseek-v4-flash'),'messages':[{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}); a=json.loads(r.json()['choices'][0]['message']['content']); score=a.get('score',0); details=a.get('details',[])
        else:
            details=[{'criterion':x['name'],'score':8 if i<2 else 6,'comment':'Демо-оценка по критерию.'} for i,x in enumerate(crit)]; score=sum(x['score'] for x in details)/len(details)
        old=s.scalar(select(ScriptScore).where(ScriptScore.script_id==sid,ScriptScore.call_id==cid))
        if old: old.score=score; old.details_json=json.dumps(details,ensure_ascii=False); old.conversion_success=bool(call.conversion_success)
        else:s.add(ScriptScore(script_id=sid,call_id=cid,score=score,details_json=json.dumps(details,ensure_ascii=False),conversion_success=bool(call.conversion_success)))
        s.commit(); return {'score':score,'details':details}
