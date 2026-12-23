"""Existing active-session views for the browser and desktop client."""
import json
from datetime import datetime, timedelta
from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.models import User
from app.modules.identity.auth import current_user
from .auth import _live_agent_user
from .models import LiveSession


def _live_session_payload(row:LiveSession|None):
    if not row: return {'active':False}
    return {'active':row.state=='connected','id':row.id,'state':row.state,'phone':row.phone,
            'transcript':row.transcript,'advice':row.advice,'sources':json.loads(row.sources_json or '[]')}

def live_agent_active(request:Request,s:Session=Depends(db)):
    user=_live_agent_user(request.headers.get('authorization',''),s)
    row=s.scalar(select(LiveSession).where(LiveSession.operator_id==user.operator_id,
                                           LiveSession.state.in_(['connected','onhold']),
                                           LiveSession.updated_at>=datetime.utcnow()-timedelta(hours=4))
                 .order_by(LiveSession.updated_at.desc()))
    return _live_session_payload(row)

def live_active(u:User=Depends(current_user),s:Session=Depends(db)):
    if not u.operator_id: return {'active':False,'mapped':False}
    row=s.scalar(select(LiveSession).where(LiveSession.operator_id==u.operator_id,
                                           LiveSession.updated_at>=datetime.utcnow()-timedelta(hours=4))
                 .order_by(LiveSession.updated_at.desc()))
    return {**_live_session_payload(row),'mapped':True}
