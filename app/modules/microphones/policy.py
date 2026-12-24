"""Feature policy, retention settings and transcript normalization."""
import re
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.modules.settings.service import getset, feature_enabled
from .constants import MICROPHONE_AUDIO_RETENTION_DAYS_DEFAULT, MICROPHONE_TRANSCRIPT_RETENTION_DAYS_DEFAULT, MICROPHONE_RETENTION_DAYS_MAX


def microphones_enabled(s:Session): return feature_enabled(s,'microphones_enabled')

def microphone_conversation_gap(s:Session):
    try: value=int(str(getset(s,'microphone_conversation_gap_seconds','300')).strip())
    except (TypeError,ValueError): value=300
    return max(30,min(value,600))

def microphone_speech_end_silence(s:Session):
    try: value=float(str(getset(s,'microphone_speech_end_silence_seconds','4')).replace(',','.').strip())
    except (TypeError,ValueError): value=4
    return max(1.0,min(value,15.0))

def _microphone_retention_days(value,label:str):
    try: days=int(str(value).strip())
    except (TypeError,ValueError): raise HTTPException(422,f'{label} должен быть целым числом дней')
    if not 1<=days<=MICROPHONE_RETENTION_DAYS_MAX:
        raise HTTPException(422,f'{label} должен быть от 1 до {MICROPHONE_RETENTION_DAYS_MAX} дней')
    return days

def microphone_audio_retention_days(s:Session):
    try: return _microphone_retention_days(getset(s,'microphone_audio_retention_days',str(MICROPHONE_AUDIO_RETENTION_DAYS_DEFAULT)),'Срок хранения аудиозаписей')
    except HTTPException: return MICROPHONE_AUDIO_RETENTION_DAYS_DEFAULT

def microphone_transcript_retention_days(s:Session):
    try: return _microphone_retention_days(getset(s,'microphone_transcript_retention_days',str(MICROPHONE_TRANSCRIPT_RETENTION_DAYS_DEFAULT)),'Срок хранения транскриптов')
    except HTTPException: return MICROPHONE_TRANSCRIPT_RETENTION_DAYS_DEFAULT

def clean_microphone_transcript(value:str):
    """Remove ASR service labels without changing phone-call transcripts."""
    text_value=str(value or '')
    text_value=re.sub(r'(?im)^\s*Общий\s+канал\s*:\s*','',text_value)
    return text_value.strip()


def microphone_status_group(status_value):
    status=str(status_value or '').strip().lower()
    groups={'ready':('processed','transcribed'),'processing':('collecting','queued','processing','transcribing'),
            'problem':('error','awaiting_balance'),'error':('error',),'awaiting_balance':('awaiting_balance',),'no_speech':('no_speech',)}
    if status and status not in groups: raise HTTPException(422,'Некорректный статус микрофона')
    return groups[status] if status else ()
