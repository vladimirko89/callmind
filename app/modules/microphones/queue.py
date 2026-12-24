"""Durable jobs, provisional groups and legacy conversation backfill."""
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import DATABASE_URL
from app.modules.billing.microphones import microphone_price
from .models import MicrophonePoint, MicrophoneRecording, MicrophoneConversation, MicrophoneProcessingJob, MicrophoneConversationJob
from .policy import microphone_conversation_gap


def _schedule_microphone_conversation(s:Session,conversation:MicrophoneConversation,delay_seconds=None):
    delay=microphone_conversation_gap(s) if delay_seconds is None else max(0,int(delay_seconds))
    available=datetime.utcnow()+timedelta(seconds=delay)
    stmt=select(MicrophoneConversationJob).where(MicrophoneConversationJob.conversation_id==conversation.id)
    if DATABASE_URL.startswith('postgresql'): stmt=stmt.with_for_update()
    job=s.scalar(stmt)
    if job:
        if job.status!='processing': job.status='queued'
        job.available_at=available; job.updated_at=datetime.utcnow(); job.last_error=''
    else:
        job=MicrophoneConversationJob(conversation_id=conversation.id,status='queued',available_at=available); s.add(job)
    return job

def _microphone_recording_end(recording:MicrophoneRecording):
    return recording.started_at+timedelta(seconds=max(1,int(recording.duration or 0)))

def _refresh_microphone_conversation_window(conversation:MicrophoneConversation,recordings:list[MicrophoneRecording]):
    conversation.started_at=min(row.started_at for row in recordings)
    conversation.ended_at=max(_microphone_recording_end(row) for row in recordings)
    conversation.duration=max(1,int((conversation.ended_at-conversation.started_at).total_seconds()))
    conversation.fragment_count=len(recordings); conversation.updated_at=datetime.utcnow()

def attach_microphone_conversation(s:Session,point:MicrophonePoint,started_at:datetime,duration:int):
    gap=microphone_conversation_gap(s); fragment_end=started_at+timedelta(seconds=max(1,int(duration or 0)))
    stmt=(select(MicrophoneConversation)
          .where(MicrophoneConversation.point_id==point.id,MicrophoneConversation.status.in_(('collecting','transcribing','queued')))
          .order_by(MicrophoneConversation.ended_at.desc(),MicrophoneConversation.id.desc()).limit(1))
    if DATABASE_URL.startswith('postgresql'): stmt=stmt.with_for_update()
    conversation=s.scalar(stmt)
    if conversation and (started_at>conversation.ended_at+timedelta(seconds=gap) or fragment_end<conversation.started_at-timedelta(seconds=gap)):
        conversation=None
    if not conversation:
        conversation=MicrophoneConversation(point_id=point.id,started_at=started_at,ended_at=fragment_end,
            duration=max(1,int(duration or 0)),fragment_count=0,status='collecting',progress=3,stage='Собираем фрагменты',
            price_per_1000_characters=microphone_price(s),billing_status='pending')
        s.add(conversation); s.flush()
    else:
        conversation.started_at=min(conversation.started_at,started_at); conversation.ended_at=max(conversation.ended_at,fragment_end)
        conversation.duration=max(1,int((conversation.ended_at-conversation.started_at).total_seconds()))
        conversation.status='collecting'; conversation.progress=max(3,min(20,int(conversation.progress or 0)))
        conversation.stage='Собираем фрагменты'; conversation.error=''; conversation.updated_at=datetime.utcnow()
    conversation.fragment_count=int(conversation.fragment_count or 0)+1
    _schedule_microphone_conversation(s,conversation,gap)
    return conversation

def enqueue_microphone_recording(s:Session,recording:MicrophoneRecording):
    job=s.scalar(select(MicrophoneProcessingJob).where(MicrophoneProcessingJob.recording_id==recording.id).with_for_update())
    if job:
        if job.status=='processing': return job
        job.status='queued'; job.available_at=datetime.utcnow(); job.updated_at=datetime.utcnow(); job.last_error=''
    else:
        job=MicrophoneProcessingJob(recording_id=recording.id,status='queued'); s.add(job)
    recording.status='queued'; recording.progress=3; recording.stage='В очереди обработки'; recording.error=''; recording.updated_at=datetime.utcnow()
    s.commit(); return job

def backfill_microphone_conversations(s:Session):
    rows=s.scalars(select(MicrophoneRecording).where(MicrophoneRecording.conversation_id.is_(None)).order_by(MicrophoneRecording.id)).all()
    for recording in rows:
        end=recording.started_at+timedelta(seconds=max(1,int(recording.duration or 0)))
        terminal=recording.status in ('processed','awaiting_balance','error','no_speech')
        billing=recording.billing_status if recording.status in ('processed','awaiting_balance') else ('free' if terminal else 'pending')
        conversation=MicrophoneConversation(point_id=recording.point_id,started_at=recording.started_at,ended_at=end,
            duration=max(1,int(recording.duration or 0)),fragment_count=1,transcript=recording.transcript,
            segments_json=recording.segments_json,summary=recording.summary,topic='',sentiment=recording.sentiment,
            analysis_json=recording.analysis_json,status=recording.status if terminal else 'transcribing',progress=recording.progress,
            stage=recording.stage,error=recording.error,transcript_characters=recording.transcript_characters,
            analyzed_characters=recording.analyzed_characters,billable_characters=recording.billable_characters,
            price_per_1000_characters=recording.price_per_1000_characters,charged_amount=recording.charged_amount,
            billing_status=billing,created_at=recording.created_at,updated_at=recording.updated_at,processed_at=recording.processed_at)
        s.add(conversation); s.flush(); recording.conversation_id=conversation.id
        if not terminal: _schedule_microphone_conversation(s,conversation,microphone_conversation_gap(s))
    if rows: s.commit()
    return len(rows)
