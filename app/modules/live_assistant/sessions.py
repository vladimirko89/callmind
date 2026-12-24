"""Existing active-session views for the browser and desktop client."""
import json
from datetime import datetime, timedelta
from fastapi import Depends, Request
from . import queries
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.models import User
from .auth import _live_agent_user
from .policy import live_enabled
from .models import LiveSession
from app.modules.settings.service import getset, setset
from app.modules.settings.integrations import telephony_provider
from .mango_client import _live_mango_operator_map
import uuid
from fastapi import HTTPException


_LIVE_PARTIALS:dict[int,str]={}


def _live_session_payload(row:LiveSession|None):
    if not row: return {'active':False}
    transcript=row.transcript or ''
    if row.state=='connected':
        partial=_LIVE_PARTIALS.get(row.id,'')
        if partial: transcript=(transcript+f'\nКлиент: {partial}').strip()
    return {'active':row.state=='connected','id':row.id,'state':row.state,'phone':row.phone,
            'transcript':transcript,'advice':row.advice,'sources':json.loads(row.sources_json or '[]')}

def live_agent_active(request:Request,s:Session=Depends(db)):
    from . import http
    return http.live_agent_active(request,s)


def agent_active(authorization:str,s:Session):
    user=_live_agent_user(authorization,s)
    row=queries.latest_session(s,user.operator_id,datetime.utcnow()-timedelta(hours=4),desktop=True)
    return _live_session_payload(row)

def live_active(u:User=None,s:Session=None):
    if not u.operator_id: return {'active':False,'mapped':False}
    row=queries.latest_session(s,u.operator_id,datetime.utcnow()-timedelta(hours=4))
    if _stale(row): return {'active':False,'mapped':True}
    return {**_live_session_payload(row),'mapped':True}


def authorize_stream(credential,session_id,s):
    user=_live_agent_user('Bearer '+(credential or ''),s)
    row=queries.session(s,session_id)
    return bool(row and row.operator_id==user.operator_id and row.state=='connected')


def stream_connected(session_id,s):
    if not live_enabled(s): return False
    row=queries.session(s,session_id)
    return bool(row and row.state=='connected')


def append_final_transcript(session_id,channel,text_value,s):
    current=queries.session(s,session_id)
    if not current or current.state!='connected': return False
    current.transcript=(current.transcript+f'\n{channel}: {text_value}')[-20000:]
    current.updated_at=datetime.utcnow(); s.commit()
    return True


def _stale(row):
    return bool(row and ((row.call_id.startswith('client:') and row.updated_at<datetime.utcnow()-timedelta(seconds=15))
        or (row.call_id.startswith('local:') and row.updated_at<datetime.utcnow()-timedelta(seconds=20))))


def _live_apply_asr_event(session_id:int,data:dict,session_factory=None):
    from app.core.database import SessionLocal
    text_value=str(data.get('text') or '').strip()[:1000]
    if data.get('type')=='partial':
        _LIVE_PARTIALS[session_id]=text_value
        return False
    if data.get('type')!='final': return False
    _LIVE_PARTIALS.pop(session_id,None)
    if not text_value: return False
    with (session_factory or SessionLocal)() as dbs:
        if not live_enabled(dbs): return False
        current=dbs.get(LiveSession,session_id)
        if not current: return False
        connected=current.state=='connected'
        current.transcript=(current.transcript+f'\nКлиент: {text_value}')[-20000:]
        current.updated_at=datetime.utcnow(); dbs.commit()
        return connected

def live_agent_audio_activity(request:Request,p:dict,s:Session=None):
    """Recover a Live conversation when Mango does not report its call state."""
    user=_live_agent_user(request.headers.get('authorization',''),s)
    active=p.get('active')
    if not isinstance(active,bool): raise HTTPException(422,'active должен быть boolean')
    local=s.scalar(select(LiveSession).where(LiveSession.operator_id==user.operator_id,
        LiveSession.call_id.like('local:%'),LiveSession.state=='connected')
        .order_by(LiveSession.updated_at.desc()))
    if not active:
        if local:
            local.state='disconnected';local.sequence+=1;local.updated_at=datetime.utcnow()
            s.commit()
        return {'active':False}
    now=datetime.utcnow()
    if local and local.updated_at<now-timedelta(seconds=20):
        local.state='disconnected';local.sequence+=1
        local.updated_at=now;local=None
    current=s.scalar(select(LiveSession).where(LiveSession.operator_id==user.operator_id,
        LiveSession.state=='connected',LiveSession.updated_at>=now-timedelta(seconds=15))
        .order_by(LiveSession.updated_at.desc()))
    if current and current.call_id.startswith('client:'):
        s.commit()
        return {'active':True,'id':current.id,'source':'mango'}
    if local is None:
        local=LiveSession(entry_id='',call_id='local:'+uuid.uuid4().hex,
                          operator_id=user.operator_id,phone='',state='connected',sequence=1)
        s.add(local);s.flush()
    local.updated_at=now
    s.commit()
    return {'active':True,'id':local.id,'source':'audio'}


def live_mango_state_source(u=None,s:Session=None):
    return {'enabled':getset(s,'live_mango_client_enabled','0')=='1',
            'ready':bool(getset(s,'live_mango_client_token','').strip()),
            'operators':len(_live_mango_operator_map(s)),
            'last_ok':getset(s,'live_mango_client_last_ok',''),
            'error':getset(s,'live_mango_client_error','')}


def live_mango_state_source_update(p:dict,u=None,s:Session=None):
    enabled=p.get('enabled') is True
    if enabled:
        if telephony_provider(s)!='mango' or not getset(s,'mango_api_key','').strip():
            raise HTTPException(422,'Сначала настройте интеграцию Mango')
        if not _live_mango_operator_map(s):
            raise HTTPException(422,'Сначала привяжите учётную запись Live к сотруднику Mango')
    setset(s,'live_mango_client_enabled','1' if enabled else '0')
    setset(s,'live_mango_client_error','')
    s.commit()
    return {'enabled':enabled}
