"""Unchanged API views and conversation-relative offsets."""
import json
from datetime import datetime
from app.core.values import msk_iso
from app.modules.billing.money import _money
from .models import MicrophoneRecording, MicrophoneConversation
from .policy import clean_microphone_transcript


def _microphone_recording_payload(recording:MicrophoneRecording,point_name='',include_content=False):
    data={'id':recording.id,'point_id':recording.point_id,'conversation_id':recording.conversation_id,'point_name':point_name,'external_id':recording.external_id,
          'started_at':msk_iso(recording.started_at),'duration':recording.duration,'status':recording.status,
          'progress':recording.progress,'stage':recording.stage,'sentiment':recording.sentiment,
          'transcript_characters':recording.transcript_characters,'analyzed_characters':recording.analyzed_characters,
          'billable_characters':recording.billable_characters,'price_per_1000_characters':float(_money(recording.price_per_1000_characters)),
          'charged_amount':float(_money(recording.charged_amount)),'billing_status':recording.billing_status,
          'created_at':msk_iso(recording.created_at),'processed_at':msk_iso(recording.processed_at),'error':recording.error}
    if include_content:
        data.update({'transcript':recording.transcript,'segments':json.loads(recording.segments_json or '[]'),
                     'summary':recording.summary,'analysis':json.loads(recording.analysis_json or '{}'),
                     'audio_url':f'/api/microphones/recordings/{recording.id}/audio' if recording.audio_path else ''})
    return data

def _microphone_fragment_payload(recording:MicrophoneRecording,conversation_started:datetime):
    offset=max(0,int((recording.started_at-conversation_started).total_seconds()))
    return {'id':recording.id,'started_at':msk_iso(recording.started_at),'offset_seconds':offset,
            'duration':recording.duration,'status':recording.status,'stage':recording.stage,
            'transcript':clean_microphone_transcript(recording.transcript),'error':recording.error,
            'audio_url':f'/api/microphones/recordings/{recording.id}/audio' if recording.audio_path else ''}

def _microphone_canvas_payload(recording:MicrophoneRecording,point_name='',conversation=None):
    return {'id':recording.id,'point_id':recording.point_id,'point_name':point_name,
            'conversation_id':recording.conversation_id,'started_at':msk_iso(recording.started_at),
            'duration':recording.duration,'status':recording.status,'stage':recording.stage,
            'transcript':clean_microphone_transcript(recording.transcript),'error':recording.error,
            'sentiment':conversation.sentiment if conversation else recording.sentiment,
            'audio_url':f'/api/microphones/recordings/{recording.id}/audio' if recording.audio_path else ''}

def _microphone_conversation_payload(conversation:MicrophoneConversation,point_name='',include_content=False,fragments=None):
    data={'id':conversation.id,'point_id':conversation.point_id,'point_name':point_name,
          'started_at':msk_iso(conversation.started_at),'ended_at':msk_iso(conversation.ended_at),
          'duration':conversation.duration,'fragment_count':conversation.fragment_count,'status':conversation.status,
          'progress':conversation.progress,'stage':conversation.stage,'summary':conversation.summary,
          'sentiment':conversation.sentiment,'transcript_characters':conversation.transcript_characters,
          'analyzed_characters':conversation.analyzed_characters,'billable_characters':conversation.billable_characters,
          'price_per_1000_characters':float(_money(conversation.price_per_1000_characters)),
          'charged_amount':float(_money(conversation.charged_amount)),'billing_status':conversation.billing_status,
          'created_at':msk_iso(conversation.created_at),'processed_at':msk_iso(conversation.processed_at),
          'error':conversation.error}
    if include_content:
        data.update({'transcript':conversation.transcript,'segments':json.loads(conversation.segments_json or '[]'),
                     'summary':conversation.summary,'analysis':json.loads(conversation.analysis_json or '{}'),
                     'fragments':[_microphone_fragment_payload(row,conversation.started_at) for row in (fragments or [])]})
    return data

def microphoneDurationLabel(seconds:int):
    seconds=max(0,int(seconds or 0)); minutes,rest=divmod(seconds,60); hours,minutes=divmod(minutes,60)
    return f'{hours:02d}:{minutes:02d}:{rest:02d}' if hours else f'{minutes:02d}:{rest:02d}'
