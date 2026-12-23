"""Existing profile worker: FIFO claims, analysis priority, retries and generation checks."""
import asyncio
from datetime import datetime, timedelta
from sqlalchemy import select, func
from app.core.database import SessionLocal
from app.modules.call_analysis.models import AnalysisJob
from .models import OperatorProfile, OperatorProfileJob
from .profiles import OperatorProfiles, operator_profile_enabled, operator_profile_selected_ids

async def run_operator_profile_worker(service: OperatorProfiles, *, session_factory=SessionLocal):
    while True:
        s=session_factory(); job=None; generation=0
        try:
            if not operator_profile_enabled(s): s.rollback(); await asyncio.sleep(5); continue
            busy=s.scalar(select(func.count(AnalysisJob.id)).where(AnalysisJob.status.in_(['queued','processing']),AnalysisJob.priority>=0)) or 0
            if busy: s.rollback(); await asyncio.sleep(10); continue
            job=s.scalar(select(OperatorProfileJob).where(OperatorProfileJob.status=='queued',OperatorProfileJob.available_at<=datetime.utcnow()).order_by(OperatorProfileJob.created_at,OperatorProfileJob.id).with_for_update(skip_locked=True).limit(1))
            if not job: s.rollback(); await asyncio.sleep(5); continue
            if job.operator_id not in operator_profile_selected_ids(s): s.delete(job); s.commit(); continue
            job.status='processing'; job.attempts=(job.attempts or 0)+1; job.updated_at=datetime.utcnow(); generation=job.generation
            profile=s.scalar(select(OperatorProfile).where(OperatorProfile.operator_id==job.operator_id)); profile.status='processing'; profile.last_error=''; profile.updated_at=datetime.utcnow(); s.commit()
            await service._build_operator_profile(s,job,generation)
        except asyncio.CancelledError:
            s.rollback(); raise
        except Exception as exc:
            s.rollback(); details=f'{type(exc).__name__}: {exc}'[:2000]
            try:
                current=s.get(OperatorProfileJob,job.id) if job else None
                if current and current.generation==generation:
                    current.last_error=details; current.updated_at=datetime.utcnow()
                    profile=s.scalar(select(OperatorProfile).where(OperatorProfile.operator_id==current.operator_id))
                    if current.attempts<3:
                        current.status='queued'; current.available_at=datetime.utcnow()+timedelta(seconds=60*current.attempts)
                        if profile: profile.status='queued'
                    else:
                        current.status='failed'
                        if profile: profile.status='error'
                    if profile: profile.last_error=details; profile.updated_at=datetime.utcnow()
                    s.commit()
            except Exception: s.rollback()
            print('Operator profile worker warning:',getattr(job,'operator_id','?'),details)
            await asyncio.sleep(5)
        finally: s.close()
