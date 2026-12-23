"""Existing poll/webhook loops; startup is explicit and application-role controlled."""
import asyncio
import os
from datetime import datetime, timedelta
from sqlalchemy import select
from app.core.database import SessionLocal
from app.modules.settings.service import getset, setset
from app.modules.settings.integrations import telephony_provider
from app.modules.tasks.service import check_due_tasks
from .providers import beeline
from .models import MangoWebhookEvent, TelephonyWebhookEvent
from .beeline import poll_beeline_missed_once


def _last_operator_sync_ok(s):
    """Пора ли синхронизировать операторов из Mango (раз в сутки)."""
    import time
    try:
        last=int(getset(s,'mango_operators_last_sync','0') or 0)
    except Exception:
        last=0
    return last>0 and (time.time()-last)<86400

class TelephonyWorker:
    def __init__(self, mango, rostelecom, beeline_integration, *, sync_mango_operators, process_quota_backlog, session_factory=SessionLocal):
        self.mango = mango
        self.rostelecom = rostelecom
        self.beeline = beeline_integration
        self.sync_mango_operators = sync_mango_operators
        self.process_quota_backlog = process_quota_backlog
        self.session_factory = session_factory
        self._poll_task = None

    def _start_poll(self):
        if self._poll_task is None:
            self._poll_task = asyncio.create_task(self._poll_loop())

    async def _poll_loop(self):
        while True:
            try:
                s=self.session_factory()
                try:
                    if getset(s,'system_enabled','1')!='0' and telephony_provider(s)=='mango':
                        await self.mango.poll_mango_once(s)
                        # раз в сутки подтягиваем список операторов из Mango (смена организации и т.п.)
                        if not _last_operator_sync_ok(s):
                            try:
                                n=await self.sync_mango_operators(s)
                                import time
                                setset(s,'mango_operators_last_sync',int(time.time()))
                                s.commit()
                                print('Mango operators sync: обновлено',n,'операторов')
                            except Exception as e:
                                print('Mango operators sync error:',e)
                    elif getset(s,'system_enabled','1')!='0' and telephony_provider(s)=='beeline':
                        try:
                            await self.beeline.poll_beeline_once(s)
                            await self.process_quota_backlog(s)
                        except Exception as exc:
                            s.rollback()
                            error=str(exc) if isinstance(exc,beeline.BeelineError) else 'Ошибка синхронизации: '+type(exc).__name__
                            setset(s,'beeline_sync_error',error)
                            s.commit()
                            print('Beeline:',error)
                        try:
                            await self.beeline.sync.poll(s, history=True)
                        except Exception as exc:
                            s.rollback()
                            error=str(exc) if isinstance(exc,beeline.BeelineError) else 'Ошибка сверки истории: '+type(exc).__name__
                            setset(s,'beeline_reconcile_error',error)
                            s.commit()
                            print('Beeline reconciliation:',error)
                        try:
                            await poll_beeline_missed_once(s)
                        except Exception as exc:
                            s.rollback()
                            error=str(exc) if isinstance(exc,beeline.BeelineError) else 'Ошибка синхронизации пропущенных: '+type(exc).__name__
                            setset(s,'beeline_missed_sync_error',error)
                            s.commit()
                            print('Beeline missed:',error)
                    check_due_tasks(s)
                finally:
                    s.close()
            except Exception as e:
                print('Telephony poll error:',type(e).__name__)
            # интервал автопроверки из настроек (по умолчанию 3 мин)
            try:
                s2=self.session_factory()
                try:
                    iv=int(getset(s2,'poll_interval_min',os.getenv('POLL_INTERVAL_MIN','3')) or 3)
                finally:
                    s2.close()
            except Exception:
                iv=3
            await asyncio.sleep(max(1,iv)*60)

    async def _mango_webhook_worker(self):
        while True:
            s=self.session_factory()
            try: await self.mango._process_mango_webhook_batch(s)
            except asyncio.CancelledError: s.rollback();raise
            except Exception as exc:
                s.rollback();print('Mango webhook worker:',type(exc).__name__)
            finally:s.close()
            await asyncio.sleep(2)

    async def _rostelecom_webhook_worker(self):
        while True:
            s=self.session_factory(); event_id=None
            try:
                event=s.scalar(select(TelephonyWebhookEvent).where(TelephonyWebhookEvent.provider=='rostelecom',TelephonyWebhookEvent.status=='pending',TelephonyWebhookEvent.available_at<=datetime.utcnow()).order_by(TelephonyWebhookEvent.available_at,TelephonyWebhookEvent.id).with_for_update(skip_locked=True).limit(1))
                if not event: s.rollback(); await asyncio.sleep(2); continue
                event_id=event.id; event.status='processing'; s.commit()
                await self.rostelecom._process_rostelecom_webhook_event(s,event)
                event=s.get(TelephonyWebhookEvent,event_id); event.status='done'; event.last_error=''; s.commit()
            except asyncio.CancelledError: s.rollback(); raise
            except Exception as exc:
                s.rollback()
                event=s.get(TelephonyWebhookEvent,event_id) if event_id else None
                if event:
                    event.attempts+=1; event.last_error=f'{type(exc).__name__}: {exc}'[:500]
                    event.available_at=datetime.utcnow()+timedelta(seconds=min(1800,10*2**min(event.attempts-1,8)))
                    event.status='failed' if event.attempts>=48 else 'pending'
                    s.commit()
                print('Rostelecom webhook worker:',type(exc).__name__)
                await asyncio.sleep(2)
            finally: s.close()
