"""Activity recording used by API modules."""
from datetime import datetime, timedelta
from fastapi import Depends, HTTPException, Request
from . import queries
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
        ip_address=activity_ip(request)
    except Exception as exc:
        s.rollback(); print('Activity log warning:',type(exc).__name__)
        return
    return record_activity(s,u,action,ip_address,section,entity_type,entity_id,path)


def record_activity(s:Session,u:User,action:str,ip_address:str,section='',entity_type='',entity_id='',path=''):
    try:
        queries.add(s,ActivityLog(user_id=u.id,user_name=u.name,user_email=u.email,user_role=u.role,action=action[:40],section=section[:40],entity_type=entity_type[:40],entity_id=str(entity_id)[:120],path=(path or '')[:500],ip_address=ip_address))
        s.commit()
    except Exception as exc:
        s.rollback(); print('Activity log warning:',type(exc).__name__)


def activity_view(request:Request,p:dict,u:User=Depends(current_user),s:Session=Depends(db)):
    from . import http
    return http.activity_view(request,p,u,s)


def view_details(p):
    path=str(p.get('path') or '')[:500]
    if not path.startswith('/app/'): raise HTTPException(422,'Некорректный путь')
    return (path,*activity_from_path(path))

def activity_logs(page:int=1,page_size:int=50,user_id:int=0,action:str='',section:str='',date_from:str='',date_to:str='',q:str='',u:User=None,s:Session=None):
    page_size=max(10,min(page_size,100)); page=max(1,page)
    try:
        since=datetime.fromisoformat(date_from) if date_from else None
        until=datetime.fromisoformat(date_to)+timedelta(days=1) if date_to else None
    except ValueError: raise HTTPException(422,'Неверный формат даты')
    rows,total,pages,page=queries.activity_page(s,page=page,page_size=page_size,user_id=user_id,
        action=action,section=section,since=since,until=until,q=q)
    users=[{'id':x.id,'name':x.name,'email':x.email} for x in queries.users(s,with_email_order=True)]
    return {'items':[{'id':x.id,'user_id':x.user_id,'user_name':x.user_name,'user_email':x.user_email,'user_role':x.user_role,'action':x.action,'section':x.section,'entity_type':x.entity_type,'entity_id':x.entity_id,'path':x.path,'ip_address':x.ip_address,'created_at':msk_iso(x.created_at)} for x in rows],'users':users,'page':page,'page_size':page_size,'total':total,'pages':pages,'retention_days':60}
