"""Existing active-session views for the browser and desktop client."""
import json
from datetime import datetime, timedelta
from fastapi import Depends, Request
from . import queries
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.models import User
from .auth import _live_agent_user
from .models import LiveSession


def _live_session_payload(row:LiveSession|None):
    if not row: return {'active':False}
    return {'active':row.state=='connected','id':row.id,'state':row.state,'phone':row.phone,
            'transcript':row.transcript,'advice':row.advice,'sources':json.loads(row.sources_json or '[]')}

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
    return {**_live_session_payload(row),'mapped':True}


def authorize_stream(credential,session_id,s):
    user=_live_agent_user('Bearer '+(credential or ''),s)
    row=queries.session(s,session_id)
    return bool(row and row.operator_id==user.operator_id and row.state=='connected')


def stream_connected(session_id,s):
    row=queries.session(s,session_id)
    return bool(row and row.state=='connected')


def append_final_transcript(session_id,channel,text_value,s):
    current=queries.session(s,session_id)
    if not current or current.state!='connected': return False
    current.transcript=(current.transcript+f'\n{channel}: {text_value}')[-20000:]
    current.updated_at=datetime.utcnow(); s.commit()
    return True
