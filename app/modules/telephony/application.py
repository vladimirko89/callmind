"""Telephony operations on decoded data; owns durable receipt transactions."""
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.database import release_db_connection
from app.modules.settings.service import getset
from app.modules.live_assistant.events import handle_live_mango_event
from .providers import beeline
from . import queries

def _rostelecom_datetime(value,default=None):
    fallback=default or datetime.utcnow()
    raw=str(value or '').strip()
    if not raw: return fallback
    try:
        number=float(raw)
        parsed=datetime.fromtimestamp(number,timezone.utc).replace(tzinfo=None)
    except (TypeError,ValueError,OverflowError,OSError):
        try:
            parsed=datetime.fromisoformat(raw.replace('Z','+00:00'))
            if parsed.tzinfo: parsed=parsed.astimezone(timezone.utc).replace(tzinfo=None)
        except ValueError: return fallback
    return parsed if 2000<=parsed.year<=datetime.utcnow().year+1 else fallback


def accept_mango_event(data:dict,event_path:str='',s:Session=None):
    d=data.get('data',data)
    if not isinstance(d,dict): raise HTTPException(400,'Некорректные данные события')
    kind=event_path.rstrip('/') or 'recording'
    if kind=='call':
        return handle_live_mango_event(s,d)
    state=str(d.get('recording_state') or d.get('record_status') or '').upper()
    # Intermediate/failed recordings and unrelated events must never create a call.
    ready=kind=='record/added' or (kind=='recording' and state in ('COMPLETED','AVAILABLE'))
    if not ready: return {'ok':True,'ignored':True}
    if kind=='recording' and str(d.get('completion_code',1000))!='1000':
        return {'ok':True,'ignored':True}
    if kind=='recording' and str(d.get('recipient','Cloud')).lower()=='mail':
        return {'ok':True,'ignored':True}
    rid=d.get('recording_id') or d.get('record_id')
    if not isinstance(rid,str) or not rid.strip() or len(rid)>255:
        raise HTTPException(400,'Отсутствует идентификатор записи')
    rid=rid.strip();now=datetime.utcnow()
    try:
        stamp=float(d.get('timestamp') or time.time())
        event_at=datetime.fromtimestamp(stamp,timezone.utc).replace(tzinfo=None)
        if event_at.year<2000 or event_at>now+timedelta(minutes=10): raise ValueError()
    except (TypeError,ValueError,OverflowError,OSError):
        raise HTTPException(400,'Некорректное время события')
    digest=hashlib.sha256((kind+'\0'+rid).encode()).hexdigest()
    exists=queries.mango_event_id(s,digest)
    if exists: return {'ok':True,'duplicate':True}
    queries.add_mango_event(s,dedup_key=digest,recording_id=rid,event_type=kind,event_at=event_at)
    try: s.commit()
    except IntegrityError:
        s.rollback()
        if queries.mango_event_id(s,digest):
            return {'ok':True,'duplicate':True}
        raise
    # No outbound API, audio or AI work in the HTTP request: acknowledge after durable storage.
    return {'ok':True,'accepted':True}


def mango_webhook_status(u=None,s:Session=None):
    last,counts=queries.mango_status(s)
    return {'last_received_at':last.isoformat()+'Z' if last else None,'events':counts}


def accept_rostelecom_event(data:dict,s:Session=None):
    session_id=str(data.get('session_id') or '').strip()
    state=str(data.get('state') or '').strip().lower()
    call_type=str(data.get('type') or '').strip().lower()
    if not session_id or len(session_id)>255: raise HTTPException(400,'Отсутствует идентификатор сессии Ростелекома')
    if state not in ('new','calling','connected','disconnected','end'): raise HTTPException(400,'Неизвестное состояние вызова Ростелекома')
    if call_type not in ('incoming','outbound','outgoing','internal'): raise HTTPException(400,'Неизвестный тип вызова Ростелекома')
    if state!='end': return {'ok':True,'ignored':True}
    event_at=_rostelecom_datetime(data.get('timestamp'))
    digest=hashlib.sha256(('rostelecom\0end\0'+session_id).encode('utf-8')).hexdigest()
    if queries.rostelecom_event_id(s,digest):
        return {'ok':True,'duplicate':True}
    queries.add_rostelecom_event(s,dedup_key=digest,provider='rostelecom',external_id=session_id,event_type='end',event_at=event_at,payload_json=json.dumps(data,ensure_ascii=False,separators=(',',':')))
    try: s.commit()
    except IntegrityError:
        s.rollback()
        if queries.rostelecom_event_id(s,digest):
            return {'ok':True,'duplicate':True}
        raise
    return {'ok':True,'accepted':True}


async def beeline_check(p:dict, u=None, s:Session=None):
    token = p.get('token') or getset(s, 'beeline_api_token')
    release_db_connection(s)
    now = datetime.now(timezone.utc)
    try:
        async with beeline.client(token) as api:
            await beeline.records(api, now - timedelta(minutes=5), now)
    except beeline.BeelineError as exc:
        raise HTTPException(422, str(exc)) from None
    return {'ok': True}

