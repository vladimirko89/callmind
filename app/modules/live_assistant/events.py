"""Translate Mango call-state events for the existing live assistant."""
from datetime import datetime
from sqlalchemy import select
from sqlalchemy.orm import Session
from . import protocol as live_assistant
from .models import LiveSession
from app.modules.operators.models import Operator
from app.core.values import clean_phone
from .policy import live_enabled


def handle_live_mango_event(s:Session,d:dict):
    if not live_enabled(s): return {'ok':True,'ignored':True}
    parsed=live_assistant.mango_state(d)
    if not parsed: return {'ok':True,'ignored':True}
    state,call_id,entry_id,seq=parsed
    extension,phone=live_assistant.mango_parties(d)
    operator=s.scalar(select(Operator).where(Operator.extension==extension)) if extension else None
    row=s.scalar(select(LiveSession).where(LiveSession.call_id==call_id).with_for_update())
    if not operator and not row: return {'ok':True,'ignored':True}
    if row and seq<=row.sequence: return {'ok':True,'duplicate':True}
    if not row:
        if state!='connected': return {'ok':True,'ignored':True}
        row=LiveSession(entry_id=entry_id,call_id=call_id,operator_id=operator.id,
                        phone=clean_phone(phone),state=state,sequence=seq)
        s.add(row)
    else:
        row.state=state; row.sequence=seq; row.updated_at=datetime.utcnow()
        if operator: row.operator_id=operator.id
    s.commit()
    return {'ok':True,'session_id':row.id,'state':row.state}
