"""Durable call-analysis queue, priorities, retries and recovery."""
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only
from app.modules.calls.models import Call
from app.modules.operators.policy import operator_analysis_enabled
from .models import AnalysisJob


def enqueue_analysis(s:Session, call:Call, priority=10, manual=False):
    if not operator_analysis_enabled(s,call.operator_id):
        call.status='operator_disabled'; call.analysis_progress=0
        call.analysis_stage='Анализ отключён для сотрудника'; s.commit()
        return None
    # Serialize inserts too: a webhook can arrive while a worker owns this call.
    s.scalar(select(Call.id).where(Call.id==call.id).with_for_update())
    job=s.scalar(select(AnalysisJob).where(AnalysisJob.call_id==call.id).with_for_update().execution_options(populate_existing=True))
    if job:
        if manual: job.priority=max(job.priority or 0,priority)
        if job.status=='processing' or (job.status=='queued' and not manual):
            s.commit(); return job
        job.status='queued'; job.available_at=datetime.utcnow(); job.updated_at=datetime.utcnow(); job.last_error=''
        job.attempts=0
    else:
        job=AnalysisJob(call_id=call.id,priority=priority,status='queued'); s.add(job)
    call.status='reanalyzing' if manual else 'queued'; call.analysis_progress=3; call.analysis_stage='В приоритетной очереди' if manual else 'В очереди анализа'
    s.commit(); return job

def analysis_job_query(manual_lane=False,category=None):
    now=datetime.utcnow()
    lane=AnalysisJob.priority>=100 if manual_lane else AnalysisJob.priority<100
    stmt=select(AnalysisJob).where(AnalysisJob.status=='queued',AnalysisJob.available_at<=now,lane)
    if not manual_lane:
        if category=='live': stmt=stmt.where(AnalysisJob.attempts==0,AnalysisJob.priority>=10)
        elif category=='fresh': stmt=stmt.where(AnalysisJob.attempts==0,AnalysisJob.priority>=0,AnalysisJob.priority<10)
        elif category=='backlog': stmt=stmt.where(AnalysisJob.attempts==0,AnalysisJob.priority<0)
        elif category=='retry': stmt=stmt.where(AnalysisJob.attempts>0)
    # FIFO within each category; fallback also ignores priority to prevent starvation.
    order=[AnalysisJob.priority.desc()] if manual_lane else []
    return stmt.order_by(*order,AnalysisJob.available_at,AnalysisJob.created_at,AnalysisJob.id).with_for_update(skip_locked=True).limit(1)

def claim_analysis_job(s,manual_lane=False,category=None):
    job=s.scalar(analysis_job_query(manual_lane,category))
    if not job and not manual_lane and category:
        job=s.scalar(analysis_job_query(category='live'))
        if not job: job=s.scalar(analysis_job_query())
    if job:
        job.status='processing'; job.attempts=(job.attempts or 0)+1
        job.updated_at=datetime.utcnow(); s.commit()
    return job


class AnalysisQueue:
    def __init__(self, *, pause_remaining, active_jobs):
        self.pause_remaining = pause_remaining
        self.active_jobs = active_jobs

    def retry_analysis_job(self,s,job,error):
        # Empty transcripts are usually silence, tones or unusable audio. Stop after
        # three automatic attempts; an administrator can still retry manually.
        attempts=job.attempts or 1
        job.last_error=str(error)[:2000]; job.updated_at=datetime.utcnow()
        call=s.get(Call,job.call_id)
        if 'Транскрипт пуст' in str(error) and attempts>=3:
            job.status='no_speech'; job.available_at=datetime.utcnow()
            if call:
                call.status='no_speech'; call.analysis_progress=0
                call.analysis_stage='Речь не распознана после 3 попыток'
                # No transcript means there was no semantic analysis. Clear model
                # defaults so this call cannot be counted as target/conversion/etc.
                call.target=False; call.non_target_reason=''; call.complete_conversation=False; call.quality_eligible=False
                call.conversion_success=False; call.upsell_offered=False; call.upsell_success=False; call.conversion_note=''; call.upsell_note=''; call.upsell_evidence=''; call.upsell_initiator='none'
                call.custom_score=0; call.custom_details_json='[]'; call.emotion_score=0; call.emotion_label='neutral'; call.emotion_note=''
            s.commit(); return
        error_text=str(error)
        ai_transient=any(marker in error_text for marker in ('DeepSeek','ReadTimeout','ConnectTimeout','PoolTimeout','RemoteProtocolError','HTTPStatusError','TimeoutError'))
        delay=(max(self.pause_remaining(),min(1800,60*2**min(attempts-1,5))) if ai_transient else (86400 if attempts>=12 else min(21600,30*2**min(attempts-1,10))))
        job.status='queued'
        job.available_at=datetime.utcnow()+timedelta(seconds=delay)
        if attempts>=3: job.priority=-20
        if call:
            if ai_transient:
                call.status='queued'; call.analysis_progress=3
                call.analysis_stage=f'ИИ временно недоступен. Автоповтор через {max(1,(delay+59)//60)} мин.'
            else:
                call.status='error'; call.analysis_progress=0
                call.analysis_stage=error_text[:2000]
        s.commit()

    def repair_analysis_queue(self,s):
        """Recover unfinished calls independently of backlog size (single app process)."""
        now=datetime.utcnow()
        stranded=s.scalars(select(AnalysisJob).where(
            (AnalysisJob.status=='failed')|((AnalysisJob.status=='processing')&(AnalysisJob.updated_at<now-timedelta(minutes=5))),
            AnalysisJob.id.not_in(list(self.active_jobs))
        ).order_by(AnalysisJob.updated_at).limit(20).with_for_update(skip_locked=True)).all()
        for job in stranded:
            job.status='queued'; job.available_at=max(job.available_at or now,now)
            job.updated_at=now
        s.commit()
        candidates=s.scalars(select(Call).options(load_only(
            Call.id,Call.operator_id,Call.status,Call.analysis_progress,Call.analysis_stage
        )).where(
            Call.status.in_(['error','queued','processing','reanalyzing']),
            Call.id.not_in(select(AnalysisJob.call_id)),
            ((Call.transcript!='')|(Call.audio_path!='')|(Call.recording_id!=''))
        ).order_by(Call.started_at,Call.id).limit(20)).all()
        for call in candidates: enqueue_analysis(s,call,priority=-10)
        return len(stranded),len(candidates)
