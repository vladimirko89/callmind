"""Existing role-controlled startup with explicitly supplied workers."""
import asyncio
import os
import time
from sqlalchemy import select, or_
from app.core.database import SessionLocal
from app.modules.calls.models import Call
from app.modules.operators.models import Operator
from app.modules.reports.models import Report, ReportCall
from app.modules.reports.queue import recover_historical_report_queue
from app.modules.microphones.queue import backfill_microphone_conversations
from app.modules.tasks.service import complete_callback_tasks_backfill
from app.modules.identity.bootstrap import ensure_initial_admin
from app.modules.criteria.defaults import ensure_default_criteria
from app.modules.search.index import init_search_index
from app.modules.settings.integrations import telephony_provider
from app.modules.settings.service import setset
from app.modules.telephony.worker import _last_operator_sync_ok
from .schema import maintain_postgres_schema


class ApplicationLifecycle:
    def __init__(self, workers, *, session_factory=SessionLocal):
        self.workers = workers
        self.session_factory = session_factory

    async def seed(self):
        process_role=(os.getenv('PROCESS_ROLE','all') or 'all').strip().lower()
        s=self.session_factory()
        if process_role in ('all','worker'):
            maintain_postgres_schema(s)
            microphone_backfilled=backfill_microphone_conversations(s)
            if microphone_backfilled: print('Microphone conversations backfill:',microphone_backfilled)
            historical_recovered=recover_historical_report_queue(s)
            if any(historical_recovered): print('Historical report queue recovery:',historical_recovered)
            task_cleanup=complete_callback_tasks_backfill(s)
            if task_cleanup: print('Task workflow history cleanup:',task_cleanup)
        ensure_initial_admin(s)
        # Real provider operators must survive startup even with demo-like extensions.
        for ext in ('101','102','103'):
            op=s.scalar(select(Operator).where(Operator.extension==ext,
                or_(Operator.beeline_user_id.is_(None),Operator.beeline_user_id==''),
                or_(Operator.mango_user_id.is_(None),Operator.mango_user_id=='')))
            if op:
                s.query(Call).filter(Call.operator_id==op.id).update({'operator_id':None},synchronize_session=False)
                s.delete(op)
        s.commit()
        # стандартные отчёты больше не используются: оставляем только созданные пользователем
        system_ids=[r.id for r in s.scalars(select(Report).where(Report.system==True)).all()]
        if system_ids:
            s.query(ReportCall).filter(ReportCall.report_id.in_(system_ids)).delete(synchronize_session=False)
            s.query(Report).filter(Report.id.in_(system_ids)).delete(synchronize_session=False)
            s.commit()
        ensure_default_criteria(s)
        s.commit()
        init_search_index(s)
        s.close()
        if process_role not in ('all','worker'):
            print(f'Process role {process_role}: HTTP only; background workers are disabled')
            return
        print(f'Process role {process_role}: background workers are enabled')
        from app.modules.live_assistant.mango_client import _mango_live_state_worker
        asyncio.create_task(_mango_live_state_worker())
        self.workers._start_poll()
        # сразу при старте подтягиваем актуальный список операторов из Mango (смена организации и т.п.)
        async def _startup_op_sync():
            try:
                s=self.session_factory()
                try:
                    if telephony_provider(s)=='mango' and not _last_operator_sync_ok(s):
                        n=await self.workers.sync_mango_operators(s)
                        setset(s,'mango_operators_last_sync',int(time.time()))
                        s.commit()
                        print('Mango operators sync (startup): обновлено',n,'операторов')
                except Exception as e:
                    print('Mango operators sync error (startup):',e)
                finally:
                    s.close()
            except Exception as e:
                print('Mango operators sync error (startup):',e)
        asyncio.create_task(_startup_op_sync())
        asyncio.create_task(self.workers._backfill_existing_reports_once())
        # Separate lanes: manual recalculation never waits behind the automatic Mango backlog.
        asyncio.create_task(self.workers._analysis_worker('manual',manual_lane=True))
        for worker_no in range(max(1,min(int(os.getenv('ANALYSIS_WORKERS','4')),4))):
            asyncio.create_task(self.workers._analysis_worker(f'auto-{worker_no}',manual_lane=False))
        asyncio.create_task(self.workers._legacy_reanalysis_feeder())
        asyncio.create_task(self.workers._report_classification_worker())
        asyncio.create_task(self.workers._historical_report_worker())
        asyncio.create_task(self.workers._research_report_worker())
        asyncio.create_task(self.workers._operator_profile_worker())
        asyncio.create_task(self.workers._microphone_worker())
        asyncio.create_task(self.workers._microphone_conversation_worker())
        asyncio.create_task(self.workers._mango_webhook_worker())
        asyncio.create_task(self.workers._rostelecom_webhook_worker())
        asyncio.create_task(self.workers._storage_maintenance_worker())
        asyncio.create_task(self.workers._export_worker())

