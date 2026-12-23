"""Durable Rostelecom events and call-info import."""
import hashlib
import hmac
import json
from datetime import datetime, timezone
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.database import db
from app.core.values import clean_phone
from app.modules.call_analysis.models import AnalysisJob
from app.modules.settings.service import getset
from app.modules.settings.integrations import telephony_provider
from app.modules.calls.models import Call
from app.modules.calls.service import store_missed_call
from app.modules.operators.catalog import _rostelecom_operator
from app.modules.operators.policy import operator_analysis_enabled
from app.modules.billing.transcription import quota_allows, quota_block_message, reserve_transcription_usage
from app.modules.billing.money import TranscriptionFundsError
from .models import TelephonyWebhookEvent
from .providers.rostelecom import rostelecom_sign, rostelecom_call_external_id, _rostelecom_api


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

async def _authenticated_rostelecom_payload(request:Request,s:Session):
    if telephony_provider(s)!='rostelecom': raise HTTPException(409,'Активный провайдер телефонии — не Ростелеком')
    client_id=getset(s,'rostelecom_client_id','').strip()
    signing_key=getset(s,'rostelecom_signing_key','').strip()
    if not client_id or not signing_key: raise HTTPException(503,'Интеграция Ростелеком не настроена')
    provided_id=request.headers.get('X-Client-ID','').strip()
    provided_sign=request.headers.get('X-Client-Sign','').strip().lower()
    raw=await request.body()
    try: data=json.loads(raw)
    except (ValueError,UnicodeDecodeError): raise HTTPException(400,'Некорректный JSON события Ростелекома')
    expected=rostelecom_sign(client_id,signing_key,raw)
    if not hmac.compare_digest(provided_id,client_id) or not hmac.compare_digest(provided_sign,expected):
        raise HTTPException(401,'Неверная подпись webhook Ростелекома')
    if not isinstance(data,dict): raise HTTPException(400,'Некорректные данные события Ростелекома')
    return data

async def rostelecom_connection_check():
    return {'ok':True}

async def rostelecom_call_event(request:Request,s:Session=Depends(db)):
    data=await _authenticated_rostelecom_payload(request,s)
    session_id=str(data.get('session_id') or '').strip()
    state=str(data.get('state') or '').strip().lower()
    call_type=str(data.get('type') or '').strip().lower()
    if not session_id or len(session_id)>255: raise HTTPException(400,'Отсутствует идентификатор сессии Ростелекома')
    if state not in ('new','calling','connected','disconnected','end'): raise HTTPException(400,'Неизвестное состояние вызова Ростелекома')
    if call_type not in ('incoming','outbound','outgoing','internal'): raise HTTPException(400,'Неизвестный тип вызова Ростелекома')
    if state!='end': return {'ok':True,'ignored':True}
    event_at=_rostelecom_datetime(data.get('timestamp'))
    digest=hashlib.sha256(('rostelecom\0end\0'+session_id).encode('utf-8')).hexdigest()
    if s.scalar(select(TelephonyWebhookEvent.id).where(TelephonyWebhookEvent.dedup_key==digest)):
        return {'ok':True,'duplicate':True}
    s.add(TelephonyWebhookEvent(dedup_key=digest,provider='rostelecom',external_id=session_id,event_type='end',event_at=event_at,payload_json=json.dumps(data,ensure_ascii=False,separators=(',',':'))))
    try: s.commit()
    except IntegrityError:
        s.rollback()
        if s.scalar(select(TelephonyWebhookEvent.id).where(TelephonyWebhookEvent.dedup_key==digest)):
            return {'ok':True,'duplicate':True}
        raise
    return {'ok':True,'accepted':True}

class RostelecomIntegration:
    def __init__(self, *, enqueue_analysis):
        self.enqueue_analysis = enqueue_analysis

    async def _process_rostelecom_webhook_event(self,s:Session,event:TelephonyWebhookEvent):
        session_id=event.external_id
        external_id=rostelecom_call_external_id(session_id)
        existing=s.scalar(select(Call).where(Call.external_id==external_id))
        if existing:
            if existing.status not in ('quota_exhausted','operator_disabled','processed') and not s.scalar(select(AnalysisJob.id).where(AnalysisJob.call_id==existing.id)):
                self.enqueue_analysis(s,existing)
            return
        payload=json.loads(event.payload_json or '{}')
        response=await _rostelecom_api(s,'call_info',{'session_id':session_id})
        info=response.get('info')
        if not isinstance(info,dict): raise RuntimeError('Ростелеком не вернул сведения о звонке')
        direction_code=str(info.get('direction') or '')
        direction={'1':'incoming','2':'outgoing','3':'internal'}.get(direction_code)
        if not direction:
            direction='outgoing' if str(payload.get('type') or '').lower() in ('outbound','outgoing') else str(payload.get('type') or 'incoming').lower()
        try: duration=max(0,int(float(info.get('duration') or 0)))
        except (TypeError,ValueError): duration=0
        if direction=='incoming' and duration==0 and not info.get('answering_pin') and not info.get('answering_sipuri'):
            store_missed_call(s,'rostelecom',session_id,
                info.get('orig_number') or payload.get('from_number') or '',
                _rostelecom_datetime(info.get('start_call_date'),event.event_at),
                info.get('dest_number') or payload.get('request_number') or '')
            s.commit()
            return
        record_flag=info.get('is_record')
        if not (record_flag is True or str(record_flag).strip().lower() in ('1','true','yes')):
            return
        if direction=='incoming':
            phone=clean_phone(info.get('orig_number') or payload.get('from_number') or '')
            pin=info.get('answering_pin') or payload.get('request_pin')
        elif direction=='outgoing':
            phone=clean_phone(info.get('dest_number') or payload.get('request_number') or '')
            pin=info.get('orig_pin') or payload.get('from_pin')
        else:
            phone=clean_phone(info.get('dest_number') or info.get('orig_number') or '')
            pin=info.get('answering_pin') or info.get('orig_pin') or payload.get('request_pin') or payload.get('from_pin')
        operator_id=_rostelecom_operator(s,pin)
        call=Call(external_id=external_id,recording_id=session_id,direction=direction,phone=phone,operator_id=operator_id,
                  started_at=_rostelecom_datetime(info.get('start_call_date'),event.event_at),duration=duration,status='processing')
        s.add(call); s.flush()
        if not operator_analysis_enabled(s,operator_id):
            call.status='operator_disabled'; call.analysis_stage='Анализ отключён для сотрудника'; s.commit(); return
        allowed,quota=quota_allows(s,duration)
        if not allowed:
            call.status='quota_exhausted'; call.admin_note=quota_block_message(quota); s.commit(); return
        try: reserve_transcription_usage(s,call); s.commit()
        except TranscriptionFundsError as exc:
            s.rollback(); call=s.scalar(select(Call).where(Call.external_id==external_id)); call.status='quota_exhausted'; call.admin_note=quota_block_message(exc.quota); s.commit(); return
        self.enqueue_analysis(s,call)
