"""Fragment transcription, boundary decisions and whole-conversation processing."""
import json
from datetime import datetime
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.values import msk_iso
from app.modules.billing.microphones import charge_microphone_conversation
from .models import MicrophoneRecording, MicrophoneConversation
from .policy import clean_microphone_transcript, microphone_conversation_gap
from .payloads import microphoneDurationLabel
from .queue import _schedule_microphone_conversation, _microphone_recording_end, _refresh_microphone_conversation_window


class MicrophoneProcessor:
    def __init__(self, *, transcribe, boundary_decision, deep_analysis):
        self.transcribe = transcribe
        self.boundary_decision = boundary_decision
        self.deep_analysis = deep_analysis

    async def resolve_microphone_boundary(self,s:Session,recording:MicrophoneRecording):
        """Split a provisional time group unless AI confidently proves continuity."""
        conversation=s.get(MicrophoneConversation,recording.conversation_id) if recording.conversation_id else None
        if not conversation or conversation.status in ('processing','processed','awaiting_balance'): return conversation
        rows=s.scalars(select(MicrophoneRecording).where(MicrophoneRecording.conversation_id==conversation.id)
            .order_by(MicrophoneRecording.started_at,MicrophoneRecording.id)).all()
        current_key=(recording.started_at,recording.id)
        previous=[row for row in rows if (row.started_at,row.id)<current_key]
        if not previous: return conversation
        spoken=[row for row in previous if (row.transcript or '').strip()]
        if not spoken: return conversation
        previous_text='\n\n'.join(f'[{microphoneDurationLabel(max(0,int((row.started_at-conversation.started_at).total_seconds())))}] {row.transcript.strip()}' for row in spoken)[-8000:]
        previous_end=max(_microphone_recording_end(row) for row in previous)
        gap=max(0,int((recording.started_at-previous_end).total_seconds()))
        try:
            same,confidence,reason=await self.boundary_decision(s,previous_text,recording.transcript,gap)
        except Exception as exc:
            print(f'Microphone boundary classification failed for recording {recording.id}: {type(exc).__name__}')
            same,confidence,reason=False,0.0,'ИИ недоступен; безопасное разделение'
        # The classifier may only prevent a split. Time alone never joins customers.
        if same:
            conversation.status='collecting'; conversation.progress=max(20,int(conversation.progress or 0))
            conversation.stage=f'ИИ подтвердил продолжение ({confidence:.0%})'; conversation.error=''; conversation.updated_at=datetime.utcnow()
            _schedule_microphone_conversation(s,conversation,microphone_conversation_gap(s)); s.commit(); return conversation
        split_rows=[row for row in rows if (row.started_at,row.id)>=current_key]
        old_rows=[row for row in rows if (row.started_at,row.id)<current_key]
        if not split_rows or not old_rows: return conversation
        new_conversation=MicrophoneConversation(point_id=conversation.point_id,started_at=recording.started_at,
            ended_at=max(_microphone_recording_end(row) for row in split_rows),duration=max(1,int(recording.duration or 0)),
            fragment_count=len(split_rows),status='collecting',progress=20,stage='ИИ определил новый разговор',
            error='',price_per_1000_characters=conversation.price_per_1000_characters,billing_status='pending')
        s.add(new_conversation); s.flush()
        for row in split_rows: row.conversation_id=new_conversation.id; row.billing_status='conversation'
        _refresh_microphone_conversation_window(conversation,old_rows)
        conversation.status='queued'; conversation.progress=max(30,int(conversation.progress or 0)); conversation.stage='Граница разговора определена'; conversation.error=''; conversation.updated_at=datetime.utcnow()
        _refresh_microphone_conversation_window(new_conversation,split_rows)
        if reason: new_conversation.stage=f'Новый разговор: {reason}'[:240]
        _schedule_microphone_conversation(s,conversation,0)
        _schedule_microphone_conversation(s,new_conversation,microphone_conversation_gap(s))
        s.commit(); return new_conversation

    async def process_microphone_recording(self,s:Session,recording:MicrophoneRecording):
        recording.status='processing'; recording.progress=10; recording.stage='Транскрибация аудио'; recording.updated_at=datetime.utcnow(); s.commit()
        transcript,segments=await self.transcribe(s,recording.audio_path)
        transcript=clean_microphone_transcript(transcript)
        if not transcript: raise RuntimeError('Транскрипт пуст: речь не распознана')
        recording.transcript=transcript; recording.segments_json=json.dumps(segments or [],ensure_ascii=False)
        recording.transcript_characters=len(transcript); recording.analyzed_characters=0; recording.billable_characters=0
        recording.status='transcribed'; recording.progress=100; recording.stage='Фрагмент расшифрован'; recording.error=''
        recording.billing_status='conversation'; recording.processed_at=datetime.utcnow(); recording.updated_at=datetime.utcnow()
        conversation=s.get(MicrophoneConversation,recording.conversation_id) if recording.conversation_id else None
        if conversation and conversation.status not in ('processing','processed','awaiting_balance'):
            conversation.status='transcribing'; conversation.progress=max(20,int(conversation.progress or 0)); conversation.stage='Расшифровываем фрагменты'; conversation.updated_at=datetime.utcnow()
        s.commit()
        await self.resolve_microphone_boundary(s,recording)

    async def process_microphone_conversation(self,s:Session,conversation:MicrophoneConversation):
        fragments=s.scalars(select(MicrophoneRecording).where(MicrophoneRecording.conversation_id==conversation.id).order_by(MicrophoneRecording.started_at,MicrophoneRecording.id)).all()
        pending=[row for row in fragments if row.status in ('queued','processing')]
        if pending: raise RuntimeError('Фрагменты разговора ещё расшифровываются')
        spoken=[(row,clean_microphone_transcript(row.transcript)) for row in fragments if clean_microphone_transcript(row.transcript)]
        if not spoken:
            conversation.status='no_speech'; conversation.progress=0; conversation.stage='Речь не распознана'
            conversation.error='Ни в одном фрагменте разговора речь не распознана'; conversation.billing_status='free'
            conversation.updated_at=datetime.utcnow(); s.commit(); return
        conversation.status='processing'; conversation.progress=60; conversation.stage='Анализируем разговор целиком'; conversation.error=''; conversation.updated_at=datetime.utcnow()
        transcript_parts=[]; segments=[]
        for row,row_transcript in spoken:
            offset=max(0,int((row.started_at-conversation.started_at).total_seconds()))
            transcript_parts.append(f'[{microphoneDurationLabel(offset)}] {row_transcript}')
            segments.append({'recording_id':row.id,'started_at':msk_iso(row.started_at),'offset_seconds':offset,
                             'duration':row.duration,'text':row_transcript})
        transcript='\n\n'.join(transcript_parts)
        conversation.transcript=transcript; conversation.segments_json=json.dumps(segments,ensure_ascii=False)
        conversation.transcript_characters=sum(len(row_transcript) for row,row_transcript in spoken); s.commit()
        result,analyzed_characters=await self.deep_analysis(s,transcript,conversation.id)
        result.pop('topic',None)
        sentiment=str(result.get('sentiment') or 'neutral').strip().lower()
        conversation.summary=str(result.get('summary') or '').strip(); conversation.topic=''
        conversation.sentiment=sentiment if sentiment in ('positive','neutral','negative') else 'neutral'
        conversation.analysis_json=json.dumps(result,ensure_ascii=False); conversation.analyzed_characters=analyzed_characters
        conversation.billable_characters=analyzed_characters; conversation.progress=90; conversation.stage='Расчёт стоимости'; conversation.updated_at=datetime.utcnow()
        if charge_microphone_conversation(s,conversation):
            conversation.status='processed'; conversation.progress=100; conversation.stage='Готово'; conversation.error=''; conversation.processed_at=datetime.utcnow()
        s.commit()
