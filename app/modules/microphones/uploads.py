"""Streaming upload and existing file/transaction cleanup through explicit callbacks."""
import re
import uuid
from pathlib import Path
from typing import Protocol
from datetime import datetime, timezone
from fastapi import Depends, File, Form, HTTPException, UploadFile
from . import queries
from sqlalchemy.orm import Session
from app.core.config import MICROPHONE_UPLOADS
from app.core.database import db
from .auth import microphone_device
from .constants import MICROPHONE_MAX_UPLOAD_BYTES
from .models import MicrophonePoint, MicrophoneRecording, MicrophoneProcessingJob
from .queue import attach_microphone_conversation
from .payloads import _microphone_recording_payload


class RecordingStream(Protocol):
    filename: str | None

    async def read(self, size: int) -> bytes: ...


class MicrophoneUploads:
    def __init__(self, *, probe_audio_duration, rotate_audio_cache, upload_dir=MICROPHONE_UPLOADS):
        self.probe_audio_duration = probe_audio_duration
        self.rotate_audio_cache = rotate_audio_cache
        self.upload_dir = Path(upload_dir)

    async def microphone_upload(self,audio:UploadFile=File(...),external_id:str=Form(...),started_at:str=Form(''),duration:int=Form(0),
                                point:MicrophonePoint=Depends(microphone_device),s:Session=Depends(db)):
        return await self.receive_recording(audio,external_id,started_at,duration,point,s)

    async def receive_recording(self,audio:RecordingStream,external_id:str,started_at:str='',duration:int=0,point:MicrophonePoint=None,s:Session=None):
        """Accept an async readable file; independent of FastAPI multipart declarations."""
        external_id=str(external_id or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9._:-]{8,160}',external_id): raise HTTPException(422,'Некорректный идентификатор записи')
        existing=queries.device_recording(s,point.id,external_id)
        if existing: return {'ok':True,'replayed':True,'recording':_microphone_recording_payload(existing,point.name)}
        suffix=Path(audio.filename or '').suffix.lower()
        if suffix not in ('.wav','.mp3','.m4a','.ogg','.flac','.webm'): raise HTTPException(415,'Неподдерживаемый формат аудио')
        try:
            parsed_started=datetime.fromisoformat(started_at.replace('Z','+00:00')).astimezone(timezone.utc).replace(tzinfo=None) if started_at else datetime.utcnow()
        except ValueError: raise HTTPException(422,'Некорректное время начала записи')
        path=self.upload_dir/f'{point.id}-{uuid.uuid4().hex}{suffix}'; size=0
        try:
            with path.open('wb') as target:
                while True:
                    chunk=await audio.read(1024*1024)
                    if not chunk: break
                    size+=len(chunk)
                    if size>MICROPHONE_MAX_UPLOAD_BYTES: raise HTTPException(413,'Аудиофайл слишком большой')
                    target.write(chunk)
            actual_duration=self.probe_audio_duration(path); duration_value=actual_duration or max(0,int(duration or 0))
            if duration_value>14400: raise HTTPException(422,'Одна запись не должна превышать 4 часа')
            conversation=attach_microphone_conversation(s,point,parsed_started,duration_value)
            recording=MicrophoneRecording(point_id=point.id,conversation_id=conversation.id,external_id=external_id,started_at=parsed_started,duration=duration_value,
                audio_path=str(path),audio_size_bytes=size,status='queued',progress=3,stage='В очереди обработки',
                price_per_1000_characters=conversation.price_per_1000_characters,billing_status='conversation')
            queries.add_recording_job(s,recording); s.commit(); s.refresh(recording)
            self.rotate_audio_cache(s)
            return {'ok':True,'replayed':False,'recording':_microphone_recording_payload(recording,point.name)}
        except Exception:
            s.rollback(); path.unlink(missing_ok=True); raise
