"""Existing manual/automatic lanes and gradual legacy feeder."""
import asyncio
import os
from sqlalchemy import select, func
from sqlalchemy.orm import load_only
from app.core.database import SessionLocal
from app.modules.calls.models import Call
from app.modules.calls.queries import is_analysis_ready
from app.modules.operators.policy import operator_analysis_enabled
from .models import AnalysisJob
from .constants import ANALYSIS_QUEUE_CYCLE
from .queue import claim_analysis_job, enqueue_analysis


class AnalysisWorkers:
    def __init__(self, processor, queue, *, pause_remaining, session_factory=SessionLocal):
        self.processor = processor
        self.queue = queue
        self.state = processor.state
        self.pause_remaining = pause_remaining
        self.session_factory = session_factory

    async def _analysis_worker(self,worker_no=0,manual_lane=False):
        suffix=str(worker_no).rsplit('-',1)[-1]
        turn=int(suffix) if suffix.isdigit() else 0
        while True:
            pause=self.pause_remaining()
            if pause:
                await asyncio.sleep(min(pause,5)); continue
            await self.state.lock.acquire()
            s=self.session_factory(); job_id=None
            try:
                pause=self.pause_remaining()
                if pause:
                    await asyncio.sleep(min(pause,5)); continue
                category=ANALYSIS_QUEUE_CYCLE[turn%len(ANALYSIS_QUEUE_CYCLE)]
                job=claim_analysis_job(s,manual_lane,category)
                if not job:
                    s.rollback(); await asyncio.sleep(2); continue
                turn+=1; job_id=job.id; self.state.active_jobs.add(job_id)
                call=s.get(Call,job.call_id)
                if not call: s.delete(job); s.commit(); continue
                if not operator_analysis_enabled(s,call.operator_id):
                    call.status='operator_disabled'; call.analysis_progress=0
                    call.analysis_stage='Анализ отключён для сотрудника'
                    s.delete(job); s.commit(); continue
                await self.processor._reanalyze_unlocked(s,call)
                s.refresh(call)
                if is_analysis_ready(call): s.delete(job); s.commit()
                else: self.queue.retry_analysis_job(s,job,call.analysis_stage)
            except asyncio.CancelledError:
                s.rollback(); raise
            except Exception as e:
                s.rollback(); print(f'Analysis worker {worker_no} error:',type(e).__name__)
                try:
                    job=s.get(AnalysisJob,job_id) if job_id else None
                    if job: self.queue.retry_analysis_job(s,job,'Ошибка обработки: '+type(e).__name__)
                except Exception:
                    s.rollback()
                await asyncio.sleep(3)
            finally:
                if job_id is not None: self.state.active_jobs.discard(job_id)
                s.close()
                self.state.lock.release()

    async def _legacy_reanalysis_feeder(self):
        """Gradually enqueue legacy calls without delaying manual or fresh Mango analysis."""
        await asyncio.sleep(10)
        while True:
            s=self.session_factory()
            try:
                repaired,missing=self.queue.repair_analysis_queue(s)
                if repaired or missing: print(f'Queue recovery: {repaired} stranded jobs, {missing} missing jobs')
                max_backlog=max(10,min(int(os.getenv('REANALYSIS_MAX_BACKLOG','40')),200))
                batch_size=max(1,min(int(os.getenv('REANALYSIS_BATCH_SIZE','10')),50))
                pending=s.scalar(select(func.count(AnalysisJob.id)).where(AnalysisJob.status.in_(['queued','processing']),AnalysisJob.priority<100)) or 0
                if pending<max_backlog:
                    busy_ids=select(AnalysisJob.call_id)
                    candidates=s.scalars(select(Call).options(load_only(
                        Call.id,Call.operator_id,Call.status,Call.analysis_progress,Call.analysis_stage
                    )).where(((Call.analysis_version<2)|(Call.status.in_(['error','queued','processing','reanalyzing']))),Call.id.not_in(busy_ids),Call.status.notin_(['quota_exhausted','storage_purged','analytics_expired','no_speech','operator_disabled']),((Call.transcript!='')|(Call.audio_path!='')|(Call.recording_id!=''))).order_by(Call.started_at.desc()).limit(min(batch_size,max_backlog-pending))).all()
                    for call in candidates: enqueue_analysis(s,call,priority=-10,manual=False)
                    if candidates: print(f'Legacy reanalysis: queued {len(candidates)}, backlog {pending+len(candidates)}/{max_backlog}')
            except asyncio.CancelledError:
                raise
            except Exception as e:
                s.rollback(); print('Legacy reanalysis feeder error:',e)
            finally: s.close()
            await asyncio.sleep(60)
