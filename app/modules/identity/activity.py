"""Activity recording used by API modules."""
from fastapi import Request
from sqlalchemy.orm import Session
from app.models import ActivityLog, User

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
