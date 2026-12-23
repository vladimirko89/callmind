"""Activity recording used by API modules."""
from datetime import datetime, timedelta
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select, func, or_
from app.core.database import db
from app.core.values import msk_iso
from .auth import current_user, admin
from sqlalchemy.orm import Session
from .models import ActivityLog, User

ACTIVITY_SECTION_ALIASES={'analytics':'operators','operators':'operators','clients':'calls','search':'calls','laarc':'calls'}
ACTIVITY_ENTITY_SECTIONS={'calls':'call','operators':'operator','reports':'report','research':'research','favorites':'folder','clients':'client'}

def activity_from_path(path:str):
    clean=(path or '').split('?',1)[0][:500]
    parts=[x for x in clean.replace('/app/','',1).split('/') if x]
    raw_section=parts[0] if parts else 'calls'
    section=ACTIVITY_SECTION_ALIASES.get(raw_section,raw_section)
    entity_type=ACTIVITY_ENTITY_SECTIONS.get(raw_section,'') if len(parts)>1 else ''
    entity_id='/'.join(parts[1:])[:120] if entity_type else ''
    if raw_section=='analytics' and len(parts)>2 and parts[1] in ('operator','topic'):
        entity_type=parts[1]; entity_id='/'.join(parts[2:])[:120]
    action='open_'+entity_type if entity_type and entity_id else 'open_section'
    return action,section,entity_type,entity_id

def activity_ip(request:Request):
    forwarded=(request.headers.get('x-forwarded-for') or '').split(',',1)[0].strip()
    return (forwarded or (request.client.host if request.client else ''))[:64]

def add_activity(s:Session,u:User,action:str,request:Request,section='',entity_type='',entity_id='',path=''):
    try:
        s.add(ActivityLog(user_id=u.id,user_name=u.name,user_email=u.email,user_role=u.role,action=action[:40],section=section[:40],entity_type=entity_type[:40],entity_id=str(entity_id)[:120],path=(path or '')[:500],ip_address=activity_ip(request)))
        s.commit()
    except Exception as exc:
        s.rollback(); print('Activity log warning:',type(exc).__name__)


def activity_view(request:Request,p:dict,u:User=Depends(current_user),s:Session=Depends(db)):
    path=str(p.get('path') or '')[:500]
    if not path.startswith('/app/'): raise HTTPException(422,'Некорректный путь')
    action,section,entity_type,entity_id=activity_from_path(path)
    add_activity(s,u,action,request,section,entity_type,entity_id,path)
    return {'ok':True}

def activity_logs(page:int=1,page_size:int=50,user_id:int=0,action:str='',section:str='',date_from:str='',date_to:str='',q:str='',u:User=Depends(admin),s:Session=Depends(db)):
    page_size=max(10,min(page_size,100)); page=max(1,page)
    stmt=select(ActivityLog)
    if user_id: stmt=stmt.where(ActivityLog.user_id==user_id)
    if action: stmt=stmt.where(ActivityLog.action==action)
    if section: stmt=stmt.where(ActivityLog.section==section)
    try:
        if date_from: stmt=stmt.where(ActivityLog.created_at>=datetime.fromisoformat(date_from))
        if date_to: stmt=stmt.where(ActivityLog.created_at<datetime.fromisoformat(date_to)+timedelta(days=1))
    except ValueError: raise HTTPException(422,'Неверный формат даты')
    if q:
        term=f'%{q.strip()}%'
        stmt=stmt.where(or_(ActivityLog.user_name.ilike(term),ActivityLog.user_email.ilike(term),ActivityLog.path.ilike(term),ActivityLog.entity_id.ilike(term),ActivityLog.ip_address.ilike(term)))
    total=s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    pages=max(1,(total+page_size-1)//page_size); page=min(page,pages)
    rows=s.scalars(stmt.order_by(ActivityLog.created_at.desc(),ActivityLog.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
    users=[{'id':x.id,'name':x.name,'email':x.email} for x in s.scalars(select(User).order_by(User.name,User.email)).all()]
    return {'items':[{'id':x.id,'user_id':x.user_id,'user_name':x.user_name,'user_email':x.user_email,'user_role':x.user_role,'action':x.action,'section':x.section,'entity_type':x.entity_type,'entity_id':x.entity_id,'path':x.path,'ip_address':x.ip_address,'created_at':msk_iso(x.created_at)} for x in rows],'users':users,'page':page,'page_size':page_size,'total':total,'pages':pages,'retention_days':60}
