"""Existing job claims, retries and terminal states; startup remains explicit."""
import asyncio
from datetime import datetime, timedelta
from sqlalchemy import select
from app.core.config import DATABASE_URL
from app.core.database import SessionLocal
from .models import MicrophoneRecording, MicrophoneConversation, MicrophoneProcessingJob, MicrophoneConversationJob


class MicrophoneWorkers:
    def __init__(self, processor, *, session_factory=SessionLocal):
        self.processor = processor
        self.session_factory = session_factory

    async def _microphone_worker(self):
        while True:
            s=self.session_factory(); job_id=None
            try:
                stmt=select(MicrophoneProcessingJob).where(MicrophoneProcessingJob.status=='queued',MicrophoneProcessingJob.available_at<=datetime.utcnow()).order_by(MicrophoneProcessingJob.id).limit(1)
                if DATABASE_URL.startswith('postgresql'): stmt=stmt.with_for_update(skip_locked=True)
                job=s.scalar(stmt)
                if not job: s.rollback(); await asyncio.sleep(2); continue
                job.status='processing'; job.attempts=int(job.attempts or 0)+1; job.updated_at=datetime.utcnow(); job_id=job.id; s.commit()
                recording=s.get(MicrophoneRecording,job.recording_id)
                if not recording: s.delete(job); s.commit(); continue
                await self.processor.process_microphone_recording(s,recording); s.delete(job); s.commit()
            except asyncio.CancelledError:
                s.rollback(); raise
            except Exception as exc:
                s.rollback(); job=s.get(MicrophoneProcessingJob,job_id) if job_id else None
                if job:
                    recording=s.get(MicrophoneRecording,job.recording_id); detail=str(exc).strip() or type(exc).__name__
                    if 'Транскрипт пуст' in detail and job.attempts>=3:
                        job.status='no_speech'
                        if recording: recording.status='no_speech'; recording.progress=0; recording.stage='Речь не распознана'; recording.error=detail
                    elif job.attempts>=5:
                        job.status='failed'
                        if recording: recording.status='error'; recording.progress=0; recording.stage='Ошибка обработки'; recording.error=detail[:2000]
                    else:
                        job.status='queued'; job.available_at=datetime.utcnow()+timedelta(seconds=min(300,15*2**max(0,job.attempts-1))); job.last_error=detail[:2000]
                        if recording: recording.status='queued'; recording.progress=0; recording.stage='Повторная попытка'; recording.error=detail[:2000]
                    job.updated_at=datetime.utcnow(); s.commit()
                await asyncio.sleep(2)
            finally: s.close()

    async def _microphone_conversation_worker(self):
        while True:
            s=self.session_factory(); job_id=None
            try:
                stmt=(select(MicrophoneConversationJob)
                      .where(MicrophoneConversationJob.status=='queued',MicrophoneConversationJob.available_at<=datetime.utcnow())
                      .order_by(MicrophoneConversationJob.id).limit(1))
                if DATABASE_URL.startswith('postgresql'): stmt=stmt.with_for_update(skip_locked=True)
                job=s.scalar(stmt)
                if not job: s.rollback(); await asyncio.sleep(2); continue
                job.status='processing'; job.attempts=int(job.attempts or 0)+1; job.updated_at=datetime.utcnow(); job_id=job.id; s.commit()
                conversation=s.get(MicrophoneConversation,job.conversation_id)
                if not conversation: s.delete(job); s.commit(); continue
                await self.processor.process_microphone_conversation(s,conversation); s.delete(job); s.commit()
            except asyncio.CancelledError:
                s.rollback(); raise
            except Exception as exc:
                s.rollback(); job=s.get(MicrophoneConversationJob,job_id) if job_id else None
                if job:
                    conversation=s.get(MicrophoneConversation,job.conversation_id); detail=str(exc).strip() or type(exc).__name__
                    if 'ещё расшифровываются' in detail:
                        job.status='queued'; job.available_at=datetime.utcnow()+timedelta(seconds=5); job.attempts=max(0,int(job.attempts or 1)-1)
                        if conversation: conversation.status='transcribing'; conversation.progress=max(15,int(conversation.progress or 0)); conversation.stage='Расшифровываем фрагменты'
                    elif job.attempts>=5:
                        job.status='failed'
                        if conversation: conversation.status='error'; conversation.progress=0; conversation.stage='Ошибка анализа разговора'; conversation.error=detail[:2000]
                    else:
                        job.status='queued'; job.available_at=datetime.utcnow()+timedelta(seconds=min(300,15*2**max(0,job.attempts-1))); job.last_error=detail[:2000]
                        if conversation: conversation.status='queued'; conversation.progress=50; conversation.stage='Повторная попытка анализа'; conversation.error=detail[:2000]
                    job.updated_at=datetime.utcnow(); s.commit()
                await asyncio.sleep(2)
            finally: s.close()
