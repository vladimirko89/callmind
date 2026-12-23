"""Shared section and operator access policy."""
import json
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.operators.models import Operator
from app.modules.tasks.models import Task
from .models import User

ANALYST_SECTION_KEYS=('calls','operators','charts','conversion','tasks','reports','favorites','scripts','criteria','notifications')
DEFAULT_ANALYST_PERMISSIONS={'operator_ids':[],'sections':{k:True for k in ANALYST_SECTION_KEYS},'listen_audio':True,'manage_tasks':True,'manage_favorites':True}

def user_permissions(u:User):
    if u.role!='analyst': return {'operator_ids':[],'sections':{k:True for k in ANALYST_SECTION_KEYS},'listen_audio':True,'manage_tasks':True,'manage_favorites':True}
    try: raw=json.loads(u.permissions_json or '{}')
    except Exception: raw={}
    sections=dict(DEFAULT_ANALYST_PERMISSIONS['sections']); sections.update(raw.get('sections') or {})
    try: operator_ids=list(dict.fromkeys(int(x) for x in (raw.get('operator_ids') or []) if int(x)>0))
    except (TypeError,ValueError): operator_ids=[]
    return {'operator_ids':operator_ids,'sections':{k:bool(sections.get(k,True)) for k in ANALYST_SECTION_KEYS},'listen_audio':bool(raw.get('listen_audio',True)),'manage_tasks':bool(raw.get('manage_tasks',True)),'manage_favorites':bool(raw.get('manage_favorites',True))}

def require_section(u:User,key:str):
    if u.role=='analyst' and not user_permissions(u)['sections'].get(key,False): raise HTTPException(403,'Раздел недоступен для вашей роли')

def user_operator_ids(u:User): return set(user_permissions(u)['operator_ids']) if u.role=='analyst' else set()

def normalized_analyst_permissions(value,s:Session):
    raw=value if isinstance(value,dict) else {}
    valid_ids={x for x in s.scalars(select(Operator.id)).all()}
    try: operator_ids=list(dict.fromkeys(int(x) for x in (raw.get('operator_ids') or []) if int(x) in valid_ids))
    except (TypeError,ValueError): raise HTTPException(422,'Неверный список операторов')
    raw_sections=raw.get('sections') if isinstance(raw.get('sections'),dict) else {}
    sections={k:bool(raw_sections.get(k,True)) for k in ANALYST_SECTION_KEYS}
    return {'operator_ids':operator_ids,'sections':sections,'listen_audio':bool(raw.get('listen_audio',True)),'manage_tasks':bool(raw.get('manage_tasks',True)),'manage_favorites':bool(raw.get('manage_favorites',True))}

def apply_user_call_filter(stmt,u:User,call_model=Call):
    ids=user_operator_ids(u)
    return stmt.where(call_model.operator_id.in_(ids)) if ids else stmt

def ensure_call_access(s:Session,u:User,c:Call):
    ids=user_operator_ids(u)
    if ids and c.operator_id not in ids: raise HTTPException(403,'Нет доступа к этому оператору')
    return c

def ensure_task_access(u:User,t:Task):
    ids=user_operator_ids(u)
    if ids and t.operator_id not in ids: raise HTTPException(403,'Нет доступа к задаче этого оператора')
    return t
