"""Durable Mango callbacks and the existing shared polling importer."""
from . import application, http
import asyncio
import os
from datetime import datetime, timedelta, timezone
from fastapi import Request
from sqlalchemy import select, or_
from sqlalchemy.orm import Session
from app.core.values import clean_phone
from app.modules.settings.service import getset
from app.modules.settings.integrations import telephony_provider
from app.modules.calls.models import Call, MissedCall
from app.modules.calls.service import store_missed_call, call_recording_exists
from app.modules.operators.catalog import _operator_lookup, _resolve_operator_id
from app.modules.operators.policy import operator_is_enabled
from app.modules.billing.transcription import quota_allows, quota_block_message, reserve_transcription_usage
from app.modules.billing.money import TranscriptionFundsError
from .models import MangoWebhookEvent
from .providers.mango import mango_sign, fetch_mango_stats
from app.modules.live_assistant.events import handle_live_mango_event

_MANGO_POLL_LOCK=asyncio.Lock()


async def mango_connection_check():
    return await http.mango_connection_check()


async def _authenticated_mango_payload(request,s):
    return await http._authenticated_mango_payload(request,s)


async def mango_event(request:Request,event_path:str='',s:Session=None):
    return await http.mango_event(request=request,event_path=event_path,s=s)


def mango_webhook_status(u=None,s:Session=None):
    return application.mango_webhook_status(u=u,s=s)


async def mango_service_result(request:Request,result_path:str,s:Session=None):
    return await http.mango_service_result(request=request,result_path=result_path,s=s)


class MangoIntegration:
    def __init__(self, *, enqueue_analysis, process_quota_backlog):
        self.enqueue_analysis = enqueue_analysis
        self.process_quota_backlog = process_quota_backlog

    async def poll_mango_once(self,s, date_from=None, date_to=None, observed_records=None, webhook=False, recording_filter=None):
        # Both entry points use one importer, keeping the same IDs, metadata and employee filters.
        async with _MANGO_POLL_LOCK:
            return await self._poll_mango_once_unlocked(s,date_from,date_to,observed_records,webhook,recording_filter)

    async def _poll_mango_once_unlocked(self,s,date_from=None,date_to=None,observed_records=None,webhook=False,recording_filter=None):
        """Опросить Mango за последние 25 минут и обработать новые записи (не более 30 за цикл)."""
        key=getset(s,'mango_api_key',os.getenv('MANGO_API_KEY',''))
        if not key: return 0
        if not webhook: await self.process_quota_backlog(s)
        now=datetime.now(timezone.utc)
        calls=await fetch_mango_stats(s, date_from or now-timedelta(minutes=60), date_to or now)
        answered_entries={c['entry_id'] for c in calls if c.get('entry_id') and c.get('answer')}
        for c in calls:
            entry=str(c.get('entry_id') or '').strip()
            if not entry or c.get('answer') or entry in answered_entries:
                continue
            if not c.get('start') or not c.get('from_num') or c.get('from_ext') or not (c.get('to_ext') or c.get('line')):
                continue
            store_missed_call(s,'mango',entry,c['from_num'],
                datetime.fromtimestamp(c['start'],tz=timezone.utc).replace(tzinfo=None),
                c.get('to_num') or c.get('line') or '')
        for entry in answered_entries:
            s.query(MissedCall).filter(MissedCall.external_key=='mango-'+str(entry)).delete(synchronize_session=False)
        # только новые и только с записью; свежие первыми, лимит 30
        fresh=[]
        seen=set()
        for c in calls:
            rid=c['recording_id'] or ''
            if not rid: continue
            if not c.get('answer') and str(c.get('entry_id') or '') not in answered_entries:
                continue
            if recording_filter is not None and not recording_filter.intersection(x.strip() for x in rid.split(',')): continue
            if rid in seen: continue  # дедуп: один звонок = несколько строк с тем же recording_id
            seen.add(rid)
            if call_recording_exists(s,rid): continue  # уже обработан
            fresh.append(c)
        fresh.sort(key=lambda x:x['start'])
        new=0
        sop_map=_operator_lookup(s)
        for c in fresh:
            await asyncio.sleep(0)
            from_op=sop_map.get(c.get('from_ext') or '') if sop_map else None
            to_op=sop_map.get(c.get('to_ext') or '') if sop_map else None
            if from_op and not to_op: direction='outgoing'; ext_field=c.get('from_ext') or ''
            elif to_op and not from_op: direction='incoming'; ext_field=c.get('to_ext') or ''
            else: direction='incoming'; ext_field=c.get('to_ext') or c.get('from_ext') or ''
            numeric=[clean_phone(c.get('from_num') or ''),clean_phone(c.get('to_num') or '')]
            phone=next((x for x in numeric if x), '')
            # определяем оператора по расширению звонка (внутренний номер или SIP)
            op_id=_resolve_operator_id(s,None,[ext_field,c.get('from_num'),c.get('to_num')]) if not sop_map else None
            if op_id is None and sop_map:
                op_id=sop_map.get(ext_field) or sop_map.get(phone)
                op_id=getattr(op_id,'id',op_id) if op_id else None
            if not operator_is_enabled(s,op_id):
                continue
            ext='mango-'+str(c['recording_id'])
            rec=Call(external_id=ext,recording_id=c['recording_id'],direction=direction,
                     phone=phone,operator_id=op_id,
                     started_at=datetime.fromtimestamp(c['start'],tz=timezone.utc).replace(tzinfo=None),
                     duration=max(0,c['finish']-c['start']),status='processing')
            s.add(rec); s.commit(); s.refresh(rec)
            allowed,q=quota_allows(s,rec.duration or 0)
            if not allowed:
                rec.status='quota_exhausted'; rec.admin_note=quota_block_message(q); s.commit(); continue
            try: reserve_transcription_usage(s,rec); s.commit()
            except TranscriptionFundsError as exc:
                s.rollback(); rec=s.scalar(select(Call).where(Call.external_id==ext)); rec.status='quota_exhausted'; rec.admin_note=quota_block_message(exc.quota); s.commit(); continue
            self.enqueue_analysis(s,rec); new+=1
        s.commit()
        if observed_records is not None:
            observed_records.update(part.strip() for c in calls for part in c['recording_id'].split(',') if part.strip())
        return new

    async def _process_mango_webhook_batch(self,s):
        if getset(s,'system_enabled','1')=='0' or telephony_provider(s)!='mango': return 0
        now=datetime.utcnow()
        events=s.scalars(select(MangoWebhookEvent).where(MangoWebhookEvent.status=='pending',MangoWebhookEvent.available_at<=now).order_by(MangoWebhookEvent.available_at,MangoWebhookEvent.id).limit(100)).all()
        if not events: return 0
        # Group bursts from the same hour, so notifications cannot trigger an unbounded history scan.
        anchor=events[0].event_at
        events=[e for e in events if abs((e.event_at-anchor).total_seconds())<=3600]
        ids=[e.id for e in events];observed=set()
        # A long call can start well before its recording-ready event.
        lookback=24 if any(e.attempts>=2 for e in events) else 1
        date_from=min(e.event_at for e in events).replace(tzinfo=timezone.utc)-timedelta(hours=lookback)
        date_to=max(e.event_at for e in events).replace(tzinfo=timezone.utc)+timedelta(minutes=5)
        error='Ожидание записи в статистике Mango'
        try:
            # Avoid repeated history scans for callbacks already imported by regular polling.
            wanted={e.recording_id for e in events}
            known_stmt=select(Call.recording_id).where(or_(*(Call.recording_id.contains(rid) for rid in wanted)))
            known=s.scalars(known_stmt).all()
            observed.update(part.strip() for rid in known for part in rid.split(',') if part.strip())
            if any(e.recording_id not in observed for e in events):
                await self.poll_mango_once(s,date_from,date_to,observed_records=observed,webhook=True,recording_filter={e.recording_id for e in events})
        except asyncio.CancelledError: s.rollback();raise
        except Exception as exc:
            s.rollback();error='Ошибка получения статистики: '+type(exc).__name__
        for event_id in ids:
            event=s.get(MangoWebhookEvent,event_id)
            if event.recording_id in observed:
                event.status='done';event.last_error=''
            else:
                event.attempts+=1;event.last_error=error
                event.available_at=datetime.utcnow()+timedelta(seconds=min(1800,10*2**min(event.attempts-1,8)))
                if event.attempts>=48:event.status='failed'
        s.commit()
        return len(ids)
