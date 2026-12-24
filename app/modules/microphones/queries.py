"""Microphone persistence and search queries; callers own transactions."""
from .policy import microphone_status_group
from sqlalchemy import select, func, or_
from .models import MicrophonePoint, MicrophoneRecording, MicrophoneConversation, MicrophoneProcessingJob


def point(s, point_id):
    return s.get(MicrophonePoint, point_id)


def recording(s, recording_id):
    return s.get(MicrophoneRecording, recording_id)


def conversation(s, conversation_id):
    return s.get(MicrophoneConversation, conversation_id)


def point_named(s, name, exclude_id=None):
    stmt = select(MicrophonePoint.id).where(func.lower(MicrophonePoint.name) == name.lower())
    if exclude_id is not None:
        stmt = stmt.where(MicrophonePoint.id != exclude_id)
    return s.scalar(stmt)


def activation_point(s, activation_hash):
    return s.scalar(select(MicrophonePoint).where(MicrophonePoint.activation_hash == activation_hash).with_for_update())


def token_point(s, token_id):
    return s.scalar(select(MicrophonePoint).where(MicrophonePoint.token_id == token_id))


def device_recording(s, point_id, external_id):
    return s.scalar(select(MicrophoneRecording).where(MicrophoneRecording.point_id == point_id, MicrophoneRecording.external_id == external_id))


def point_conversation_ids(s, point_id):
    return s.scalars(select(MicrophoneConversation.id).where(MicrophoneConversation.point_id == point_id)).all()


def point_recording_ids(s, point_id):
    return s.scalars(select(MicrophoneRecording.id).where(MicrophoneRecording.point_id == point_id)).all()


def conversation_recording_ids(s, conversation_id):
    return s.scalars(select(MicrophoneRecording.id).where(MicrophoneRecording.conversation_id == conversation_id)).all()


def conversation_fragments(s, conversation_id):
    return s.scalars(select(MicrophoneRecording).where(MicrophoneRecording.conversation_id == conversation_id).order_by(MicrophoneRecording.started_at, MicrophoneRecording.id)).all()


def point_overview(s):
    points=s.scalars(select(MicrophonePoint).order_by(MicrophonePoint.name,MicrophonePoint.id)).all()
    conversation_counts=dict(s.execute(select(MicrophoneConversation.point_id,func.count(MicrophoneConversation.id)).group_by(MicrophoneConversation.point_id)).all())
    fragment_counts=dict(s.execute(select(MicrophoneRecording.point_id,func.count(MicrophoneRecording.id)).group_by(MicrophoneRecording.point_id)).all())
    return points, conversation_counts, fragment_counts


def add(s, entity):
    s.add(entity)


def delete_point(s, point):
    s.delete(point)


def add_recording_job(s, recording):
    s.add(recording)
    s.flush()
    s.add(MicrophoneProcessingJob(recording_id=recording.id,status='queued'))


def _apply_microphone_status_filter(stmt,column,status_value):
    statuses=microphone_status_group(status_value)
    return stmt.where(column.in_(statuses)) if statuses else stmt


def recording_page(s, *, point_id, view_mode, from_utc, to_utc, include_no_speech, status, sentiment_value, min_duration, max_duration, search, page, page_size):
    recordings=[]; conversations=[]
    if view_mode=='canvas':
        stmt=select(MicrophoneRecording,MicrophoneConversation).outerjoin(MicrophoneConversation,MicrophoneConversation.id==MicrophoneRecording.conversation_id).where(MicrophoneRecording.point_id==point_id)
        if from_utc: stmt=stmt.where(MicrophoneRecording.started_at>=from_utc)
        if to_utc: stmt=stmt.where(MicrophoneRecording.started_at<to_utc)
        if not include_no_speech and status!='no_speech': stmt=stmt.where(MicrophoneRecording.status!='no_speech')
        stmt=_apply_microphone_status_filter(stmt,MicrophoneRecording.status,status)
        if sentiment_value: stmt=stmt.where(MicrophoneConversation.sentiment==sentiment_value)
        if min_duration: stmt=stmt.where(MicrophoneRecording.duration>=min_duration)
        if max_duration: stmt=stmt.where(MicrophoneRecording.duration<=max_duration)
        if search:
            pattern=f'%{search}%'; stmt=stmt.where(or_(MicrophoneRecording.transcript.ilike(pattern),MicrophoneRecording.stage.ilike(pattern),
                MicrophoneConversation.summary.ilike(pattern),MicrophoneConversation.analysis_json.ilike(pattern)))
        stmt=stmt.order_by(MicrophoneRecording.started_at.desc(),MicrophoneRecording.id.desc())
    else:
        stmt=select(MicrophoneConversation).where(MicrophoneConversation.point_id==point_id)
        if from_utc: stmt=stmt.where(MicrophoneConversation.started_at>=from_utc)
        if to_utc: stmt=stmt.where(MicrophoneConversation.started_at<to_utc)
        if not include_no_speech and status!='no_speech': stmt=stmt.where(MicrophoneConversation.status!='no_speech')
        stmt=_apply_microphone_status_filter(stmt,MicrophoneConversation.status,status)
        if sentiment_value: stmt=stmt.where(MicrophoneConversation.sentiment==sentiment_value)
        if min_duration: stmt=stmt.where(MicrophoneConversation.duration>=min_duration)
        if max_duration: stmt=stmt.where(MicrophoneConversation.duration<=max_duration)
        if search:
            pattern=f'%{search}%'
            fragment_matches=select(MicrophoneRecording.conversation_id).where(
                MicrophoneRecording.point_id==point_id,MicrophoneRecording.conversation_id.is_not(None),
                MicrophoneRecording.transcript.ilike(pattern))
            stmt=stmt.where(or_(MicrophoneConversation.transcript.ilike(pattern),MicrophoneConversation.summary.ilike(pattern),
                MicrophoneConversation.analysis_json.ilike(pattern),
                MicrophoneConversation.id.in_(fragment_matches)))
        stmt=stmt.order_by(MicrophoneConversation.started_at.desc(),MicrophoneConversation.id.desc())
    total=int(s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    pages=max(1,(total+page_size-1)//page_size); page=min(page,pages)
    if view_mode=='canvas': recordings=s.execute(stmt.offset((page-1)*page_size).limit(page_size)).all()
    else: conversations=s.scalars(stmt.offset((page-1)*page_size).limit(page_size)).all()
    return page, pages, total, recordings, conversations
