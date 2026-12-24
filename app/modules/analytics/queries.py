"""Shared report cohort filters, including the existing Moscow date boundaries."""
import re
from datetime import date, datetime, timedelta, timezone
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.identity.models import User
from app.modules.calls.queries import analysis_ready, normalize_topic
from app.modules.operators.policy import apply_group_filter
from app.modules.identity.access import apply_user_call_filter

def _report_filter_boundary(value,end:bool=False):
    raw=str(value or '').strip()
    if not raw:return None
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}',raw):
        day=date.fromisoformat(raw)+(timedelta(days=1) if end else timedelta())
        local=datetime.combine(day,datetime.min.time(),tzinfo=timezone(timedelta(hours=3)))
        return local.astimezone(timezone.utc).replace(tzinfo=None)
    parsed=datetime.fromisoformat(raw.replace('Z','+00:00'))
    return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed

def report_filtered_query(s:Session,group_id=0,date_from='',date_to='',topic='',emotion='',direction='',operator_ids='',target='',conversion='',criterion='',min_score=-1,max_score=-1,u:User=None):
    stmt=apply_group_filter(select(Call.id).where(analysis_ready()),s,group_id)
    if u: stmt=apply_user_call_filter(stmt,u)
    try:
        from_boundary=_report_filter_boundary(date_from)
        to_boundary=_report_filter_boundary(date_to,True)
        if from_boundary: stmt=stmt.where(Call.started_at>=from_boundary)
        if to_boundary: stmt=stmt.where(Call.started_at<to_boundary)
    except ValueError: raise HTTPException(422,'Неверный формат даты')
    if topic: stmt=stmt.where(Call.topic==normalize_topic(topic))
    if emotion=='negative': stmt=stmt.where(analysis_ready(),Call.emotion_score<0)
    elif emotion=='neutral': stmt=stmt.where(analysis_ready(),Call.emotion_score==0)
    elif emotion=='positive': stmt=stmt.where(analysis_ready(),Call.emotion_score>0)
    if direction: stmt=stmt.where(Call.direction==direction)
    if operator_ids:
        try: ids=[int(x) for x in operator_ids.split(',') if x]
        except ValueError: raise HTTPException(422,'Неверный список операторов')
        if ids: stmt=stmt.where(Call.operator_id.in_(ids))
    if target in ('true','false'): stmt=stmt.where(analysis_ready(),Call.target==(target=='true'))
    if conversion in ('true','false'): stmt=stmt.where(analysis_ready(),Call.conversion_success==(conversion=='true'))
    if criterion: stmt=stmt.where(Call.custom_details_json.ilike(f'%{criterion}%'))
    if min_score>=0: stmt=stmt.where(Call.custom_score>=min_score)
    if max_score>=0: stmt=stmt.where(Call.custom_score<=max_score)
    return stmt

def report_filtered_ids(s:Session,group_id=0,date_from='',date_to='',topic='',emotion='',direction='',operator_ids='',target='',conversion='',criterion='',min_score=-1,max_score=-1):
    stmt=report_filtered_query(s,group_id,date_from,date_to,topic,emotion,direction,operator_ids,target,conversion,criterion,min_score,max_score)
    return list(s.scalars(stmt).all())
