"""Script use cases and transaction boundaries, with a legacy upload adapter."""
import json
import os
import uuid
from pathlib import Path
from typing import Awaitable, Callable
import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.modules.identity.access import require_section
from app.modules.settings.service import getset
from .models import Script, ScriptScore
from .documents import read_script
from .queries import ScriptQueries

class ScriptService:
    def __init__(self, *, uploads: Path, queries: ScriptQueries | None = None):
        self.uploads = uploads
        self.queries = queries if queries is not None else ScriptQueries()

    def scripts(self,u=None,s:Session=None):
        require_section(u,'scripts')
        return [{'id':x.id,'name':x.name,'criteria':json.loads(x.criteria_json or '[]'),'created_at':x.created_at.isoformat()} for x in self.queries.catalog(s)]

    async def script_add(self,file,name:str='',u=None,s:Session=None):
        """Preserve the old main.py upload call; HTTP routes use add_script directly."""
        return await self.add_script(filename=file.filename,read_content=file.read,name=name,u=u,s=s)

    async def add_script(self,*,filename:str,read_content:Callable[[],Awaitable[bytes]],name:str='',u=None,s:Session=None):
        path=self.uploads/f'script-{uuid.uuid4().hex}{Path(filename).suffix}'; path.write_bytes(await read_content()); text=read_script(path)
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
        criteria=[]
        if key:
            async with httpx.AsyncClient(timeout=90) as c:
                r=await deepseek_budget.tracked_post(c,'script_add',None,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}'},json={'model':getset(s,'deepseek_model','deepseek-v4-flash'),'messages':[{'role':'system','content':'Верни JSON {"criteria":[{"name":"","description":""}]}. Выдели 5-12 проверяемых требований из скрипта разговора.'},{'role':'user','content':text[:30000]}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}); criteria=json.loads(r.json()['choices'][0]['message']['content']).get('criteria',[])
        if not criteria: criteria=[{'name':'Приветствие','description':'Оператор представился и поприветствовал клиента.'},{'name':'Выявление запроса','description':'Оператор уточнил потребность клиента.'},{'name':'Следующий шаг','description':'Оператор зафиксировал конкретное дальнейшее действие.'}]
        x=Script(name=name or filename,text=text,criteria_json=json.dumps(criteria,ensure_ascii=False)); s.add(x); s.commit(); return {'id':x.id,'criteria':criteria}

    def script_delete(self,sid:int,u=None,s:Session=None):
        x=self.queries.script(s,sid)
        if not x: raise HTTPException(404,'Скрипт не найден')
        self.queries.delete_scores(s,sid)
        s.delete(x); s.commit(); return {'ok':True}

    async def script_eval(self,sid:int,cid:int,u=None,s:Session=None):
        sc=self.queries.script(s,sid); call=self.queries.call(s,cid); crit=json.loads(sc.criteria_json or '[]'); details=[]
        # Use general DeepSeek endpoint if available; fallback deterministic demo
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
        if key:
            prompt=f'Оцени соблюдение скрипта по каждому критерию 0-10. Верни JSON {{"score":0,"details":[{{"criterion":"","score":0,"comment":""}}]}}. Критерии:{json.dumps(crit,ensure_ascii=False)} Транскрипт:{call.transcript}'
            async with httpx.AsyncClient(timeout=90) as c:
                r=await deepseek_budget.tracked_post(c,'script_eval',cid,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}'},json={'model':getset(s,'deepseek_model','deepseek-v4-flash'),'messages':[{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}); a=json.loads(r.json()['choices'][0]['message']['content']); score=a.get('score',0); details=a.get('details',[])
        else:
            details=[{'criterion':x['name'],'score':8 if i<2 else 6,'comment':'Демо-оценка по критерию.'} for i,x in enumerate(crit)]; score=sum(x['score'] for x in details)/len(details)
        old=self.queries.score(s,sid,cid)
        if old: old.score=score; old.details_json=json.dumps(details,ensure_ascii=False); old.conversion_success=bool(call.conversion_success)
        else:s.add(ScriptScore(script_id=sid,call_id=cid,score=score,details_json=json.dumps(details,ensure_ascii=False),conversion_success=bool(call.conversion_success)))
        s.commit(); return {'score':score,'details':details}
