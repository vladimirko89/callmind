"""Beeline call import and missed-call polling using the existing client."""
from datetime import datetime, timedelta, timezone
from fastapi import Depends, HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from app.core.database import db, release_db_connection
from app.core.values import clean_phone
from app.modules.identity.auth import admin
from app.modules.settings.service import getset, setset
from app.modules.settings.integrations import telephony_provider
from app.modules.calls.models import Call, MissedCall
from app.modules.calls.service import store_missed_call
from app.modules.operators.models import Operator
from app.modules.operators.catalog import _beeline_operator
from app.modules.notifications import telegram as telegram_notifications
from app.modules.billing.transcription import reserve_transcription_usage, quota_block_message
from app.modules.billing.money import TranscriptionFundsError
from .providers import beeline
from .beeline_sync import BeelineSync


async def poll_beeline_missed_once(s):
    """Import completed inbound misses from CDR, independently of audio polling."""
    if telephony_provider(s)!='beeline' or getset(s,'system_enabled','1')=='0':
        return 0
    token=getset(s,'beeline_api_token')
    now=datetime.now(timezone.utc)
    last=getset(s,'beeline_missed_last_sync')
    from .beeline_sync import floor, utc
    previous=utc(last) if last else now
    start=max(floor(s,now),previous-timedelta(hours=48))
    end=min(now,previous+timedelta(days=1))
    rows=[]
    async with beeline.client(token) as api:
        for page in range(100):
            release_db_connection(s)
            batch=await beeline.statistics(api,start,end,page)
            rows.extend(batch)
            if len(batch)<100:
                break
        else:
            raise beeline.BeelineError('Слишком много строк статистики Билайна за период')
    if token!=getset(s,'beeline_api_token') or telephony_provider(s)!='beeline':
        return 0
    answered={beeline.statistic_key(r) for r in rows
        if str(r.get('direction')).upper()=='INBOUND' and str(r.get('status')).upper() in ('RECIEVED','RECEIVED')
          and beeline.statistic_key(r)}
    imported=0
    invalid=0
    for row in rows:
        if str(row.get('direction')).upper()!='INBOUND':
            continue
        key=beeline.statistic_key(row)
        if not key:
            invalid+=1
            continue
        if key in answered:
            s.query(MissedCall).filter(MissedCall.external_key=='beeline-'+key).delete(synchronize_session=False)
            continue
        if str(row.get('status')).upper()!='MISSED':
            continue
        try:
            started=datetime.fromtimestamp(int(row['startDate'])/1000,timezone.utc).replace(tzinfo=None)
        except (ValueError,TypeError,KeyError,OverflowError,OSError):
            continue
        subscriber=row.get('abonent') if isinstance(row.get('abonent'),dict) else {}
        uid=str(subscriber.get('userId') or '')
        op_id=s.scalar(select(Operator.id).where(Operator.beeline_user_id==uid)) if uid else None
        imported+=int(store_missed_call(s,'beeline',key,row.get('phone_from') or row.get('phone') or '',
            started,row.get('phone_to') or '',op_id))
    setset(s,'beeline_missed_last_sync',end.isoformat())
    setset(s,'beeline_missed_sync_error',f'Недостаточно данных в строках статистики: {invalid}' if invalid else '')
    s.commit()
    return imported

async def beeline_check(p:dict, u=Depends(admin), s:Session=Depends(db)):
    token = p.get('token') or getset(s, 'beeline_api_token')
    release_db_connection(s)
    now = datetime.now(timezone.utc)
    try:
        async with beeline.client(token) as api:
            await beeline.records(api, now - timedelta(minutes=5), now)
    except beeline.BeelineError as exc:
        raise HTTPException(422, str(exc)) from None
    return {'ok': True}

class BeelineIntegration:
    def __init__(self, *, enqueue_analysis):
        self.enqueue_analysis = enqueue_analysis
        self.sync = BeelineSync(import_record=self._import_beeline_record)

    async def poll_beeline_once(self, s):
        return await self.sync.poll(s)

    def _import_beeline_record(self,s, row, *, notify=True):
        fields = beeline.parse_record(row)
        # Serialize retries/backfills of the same recording across processes before
        # reserving money or creating a job. The unique external_id remains the guard.
        if s.get_bind().dialect.name == 'postgresql':
            s.execute(text('SELECT pg_advisory_xact_lock(341945, :key)'),
                      {'key': int(fields['recording_id']) % 2147483647})
        if s.scalar(select(Call.id).where(Call.external_id == fields['external_id'])):
            s.commit()
            return False
        operator = _beeline_operator(s, row.get('abonent'))
        phone = clean_phone(str(row.get('phone') or ''))
        if len(phone) == 10:
            phone = '7' + phone
        call = Call(**fields, phone=phone, operator_id=operator.id, status='processing')
        s.add(call)
        s.flush()
        if not notify:
            # Persist before the analysis job becomes visible. Applies to every retry.
            s.add(telegram_notifications.Seen(id=call.id, eligible=False))
        if not operator.analysis_enabled:
            call.status = 'operator_disabled'
            call.analysis_stage = 'Анализ отключён для сотрудника'
        else:
            try:
                reserve_transcription_usage(s, call)
            except TranscriptionFundsError as exc:
                call.status = 'quota_exhausted'
                call.admin_note = quota_block_message(exc.quota)
            else:
                # Commit the recording, reservation and job in the same transaction.
                self.enqueue_analysis(s, call)
        s.commit()
        return True
