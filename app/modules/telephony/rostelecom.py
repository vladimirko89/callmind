"""Durable Rostelecom events and call-info import."""
from . import application, http
import json
from datetime import datetime, timezone
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session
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
    return application._rostelecom_datetime(value,default=default)


async def _authenticated_rostelecom_payload(request:Request,s:Session):
    return await http._authenticated_rostelecom_payload(request,s)


async def rostelecom_connection_check():
    return await http.rostelecom_connection_check()


async def rostelecom_call_event(request:Request,s:Session=None):
    return await http.rostelecom_call_event(request=request,s=s)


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
