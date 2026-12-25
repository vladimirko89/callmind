"""Research access and source-cohort filters."""
from datetime import datetime
from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.operators.models import Operator
from app.modules.identity.models import User
from app.modules.settings.service import getset
from .constants import RESEARCH_MAX_CALLS
from app.modules.operators.policy import apply_group_filter

def research_enabled(s:Session):
    return getset(s,'research_enabled','0')=='1'

def research_max_calls(s:Session):
    try:
        value=int(getset(s,'research_max_calls',str(RESEARCH_MAX_CALLS)))
        return value if 1<=value<=100000 else RESEARCH_MAX_CALLS
    except (TypeError,ValueError):
        return RESEARCH_MAX_CALLS

def validate_research_max_calls(value):
    if isinstance(value,bool) or not str(value).strip().isascii() or not str(value).strip().isdigit() or len(str(value).strip())>6:
        raise HTTPException(422,'Лимит звонков должен быть целым числом от 1 до 100 000')
    value=int(str(value).strip())
    if not 1<=value<=100000:
        raise HTTPException(422,'Лимит звонков должен быть целым числом от 1 до 100 000')
    return value

def require_research_access(s:Session,u:User):
    if u.role not in ('admin','supervisor'): raise HTTPException(403,'Раздел исследований доступен только руководителю и администратору')
    if not research_enabled(s): raise HTTPException(404,'Раздел исследований отключён администратором')

def _research_filters(p:dict):
    direction=str(p.get('direction') or '').strip()
    if direction not in ('','incoming','outgoing'): raise HTTPException(422,'Неверный тип направления звонка')
    try: group_id=max(0,int(p.get('group_id') or 0))
    except (TypeError,ValueError): raise HTTPException(422,'Неверная группа')
    raw_ids=p.get('operator_ids') or []
    if isinstance(raw_ids,str): raw_ids=[x for x in raw_ids.split(',') if x.strip()]
    if not isinstance(raw_ids,list): raise HTTPException(422,'Неверный список операторов')
    try: operator_ids=sorted(set(int(x) for x in raw_ids if int(x)>0))
    except (TypeError,ValueError): raise HTTPException(422,'Неверный список операторов')
    if len(operator_ids)>500: raise HTTPException(422,'Выбрано слишком много операторов')
    filters={'group_id':group_id,'operator_ids':operator_ids,'direction':direction}
    for key in ('target','conversion','upsell_offered','upsell_success'):
        value=str(p.get(key) or '').strip().lower()
        if value not in ('','true','false'): raise HTTPException(422,'Неверное значение фильтра '+key)
        filters[key]=value
    emotion=str(p.get('emotion') or '').strip()
    if emotion not in ('','negative','neutral','positive'): raise HTTPException(422,'Неверная эмоциональность')
    filters['emotion']=emotion
    for key in ('min_duration','max_duration'):
        try: value=int(p.get(key) or 0)
        except (ValueError,TypeError): raise HTTPException(422,'Неверная длительность')
        if value<0 or value>86400: raise HTTPException(422,'Длительность должна быть от 0 до 86400 секунд')
        filters[key]=value
    if filters['max_duration'] and filters['min_duration']>filters['max_duration']: raise HTTPException(422,'Неверный диапазон длительности')
    for key,limit in (('topic',120),('q',200)):
        value=str(p.get(key) or '').strip()
        if len(value)>limit: raise HTTPException(422,'Слишком длинное значение фильтра')
        filters[key]=value
    return filters

def _research_source_stmt(s:Session,from_utc:datetime,to_utc:datetime,filters:dict,cutoff_call_id=0):
    stmt=select(Call.id.label('id'),Call.started_at.label('started_at'),Call.operator_id.label('operator_id'),
        func.coalesce(Operator.name,'').label('operator_name'),Call.direction.label('direction'),Call.duration.label('duration')).outerjoin(Operator,Operator.id==Call.operator_id).where(
        Call.status=='processed',Call.analysis_progress==100,Call.analysis_version>=2,
        Call.transcript.isnot(None),func.length(func.trim(Call.transcript))>0,Call.started_at>=from_utc,Call.started_at<to_utc)
    stmt=apply_group_filter(stmt,s,filters.get('group_id',0))
    if filters.get('operator_ids'): stmt=stmt.where(Call.operator_id.in_(filters['operator_ids']))
    if filters.get('direction'): stmt=stmt.where(Call.direction==filters['direction'])
    for key,column in (('target',Call.target),('conversion',Call.conversion_success),('upsell_offered',Call.upsell_offered),('upsell_success',Call.upsell_success)):
        if filters.get(key) in ('true','false'): stmt=stmt.where(column==(filters[key]=='true'))
    if filters.get('emotion')=='negative': stmt=stmt.where(Call.emotion_score<0)
    elif filters.get('emotion')=='neutral': stmt=stmt.where(Call.emotion_score==0)
    elif filters.get('emotion')=='positive': stmt=stmt.where(Call.emotion_score>0)
    if filters.get('min_duration'): stmt=stmt.where(Call.duration>=filters['min_duration'])
    if filters.get('max_duration'): stmt=stmt.where(Call.duration<=filters['max_duration'])
    if filters.get('topic'): stmt=stmt.where(Call.topic==filters['topic'])
    if filters.get('q'): stmt=stmt.where(Call.transcript.contains(filters['q'],autoescape=True))
    if cutoff_call_id: stmt=stmt.where(Call.id<=cutoff_call_id)
    return stmt.order_by(Call.started_at,Call.id)
