"""Microphone-only cleanup; financial ledger entries are preserved."""
from pathlib import Path
from datetime import datetime, timedelta
from sqlalchemy import select, or_
from sqlalchemy.orm import Session
from .models import MicrophoneRecording, MicrophoneConversation, MicrophoneProcessingJob, MicrophoneConversationJob
from .policy import microphone_audio_retention_days, microphone_transcript_retention_days


def _purge_microphone_audio(recording:MicrophoneRecording):
    if recording.audio_path:
        try: Path(recording.audio_path).unlink(missing_ok=True)
        except OSError as exc:
            print(f'Microphone audio purge failed for recording {recording.id}: {type(exc).__name__}')
            return False
    recording.audio_path=''; recording.audio_size_bytes=0
    return True

def _microphone_data_is_busy(s:Session,conversation_ids,recording_ids):
    if conversation_ids:
        if s.scalar(select(MicrophoneConversation.id).where(
            MicrophoneConversation.id.in_(conversation_ids),MicrophoneConversation.status.in_(['processing','transcribing']))): return True
        if s.scalar(select(MicrophoneConversationJob.id).where(
            MicrophoneConversationJob.conversation_id.in_(conversation_ids),MicrophoneConversationJob.status=='processing')): return True
    if recording_ids and s.scalar(select(MicrophoneProcessingJob.id).where(
        MicrophoneProcessingJob.recording_id.in_(recording_ids),MicrophoneProcessingJob.status=='processing')): return True
    return False

def _delete_microphone_data(s:Session,conversation_ids,recording_ids):
    if recording_ids:
        recordings=s.scalars(select(MicrophoneRecording).where(MicrophoneRecording.id.in_(recording_ids))).all()
        for recording in recordings: _purge_microphone_audio(recording)
        s.query(MicrophoneProcessingJob).filter(MicrophoneProcessingJob.recording_id.in_(recording_ids)).delete(synchronize_session=False)
        s.query(MicrophoneRecording).filter(MicrophoneRecording.id.in_(recording_ids)).delete(synchronize_session=False)
    if conversation_ids:
        s.query(MicrophoneConversationJob).filter(MicrophoneConversationJob.conversation_id.in_(conversation_ids)).delete(synchronize_session=False)
        s.query(MicrophoneConversation).filter(MicrophoneConversation.id.in_(conversation_ids)).delete(synchronize_session=False)

def purge_microphone_retention(s:Session):
    """Apply microphone-only retention without touching billing or phone calls."""
    now=datetime.utcnow(); audio_cutoff=now-timedelta(days=microphone_audio_retention_days(s))
    audio_ids=s.scalars(select(MicrophoneRecording.id).where(
        MicrophoneRecording.started_at<audio_cutoff,MicrophoneRecording.audio_path!='',
        MicrophoneRecording.status.notin_(['queued','processing']),
        MicrophoneRecording.id.not_in(select(MicrophoneProcessingJob.recording_id).where(MicrophoneProcessingJob.status=='processing'))
    ).order_by(MicrophoneRecording.started_at,MicrophoneRecording.id).limit(500)).all()
    audio_removed=0
    for recording_id in audio_ids:
        recording=s.get(MicrophoneRecording,recording_id)
        if recording and _purge_microphone_audio(recording): audio_removed+=1

    transcript_cutoff=now-timedelta(days=microphone_transcript_retention_days(s))
    conversation_ids=s.scalars(select(MicrophoneConversation.id).where(
        MicrophoneConversation.ended_at<transcript_cutoff,
        MicrophoneConversation.status.notin_(['collecting','transcribing','queued','processing']),
        MicrophoneConversation.id.not_in(select(MicrophoneConversationJob.conversation_id).where(MicrophoneConversationJob.status=='processing')),
        or_(MicrophoneConversation.transcript!='',MicrophoneConversation.segments_json.notin_(['','[]']))
    ).order_by(MicrophoneConversation.ended_at,MicrophoneConversation.id).limit(500)).all()
    transcript_removed=0
    if conversation_ids:
        conversations=s.scalars(select(MicrophoneConversation).where(MicrophoneConversation.id.in_(conversation_ids))).all()
        for conversation in conversations:
            conversation.transcript=''; conversation.segments_json='[]'; conversation.updated_at=now
            transcript_removed+=1
        recordings=s.scalars(select(MicrophoneRecording).where(MicrophoneRecording.conversation_id.in_(conversation_ids))).all()
        for recording in recordings:
            recording.transcript=''; recording.segments_json='[]'; recording.updated_at=now
            if recording.status in ('transcribed','processed'):
                recording.stage='Транскрипт удалён по сроку хранения'
    if audio_removed or transcript_removed: s.commit()
    else: s.rollback()
    return {'audio_removed':audio_removed,'transcripts_removed':transcript_removed}
