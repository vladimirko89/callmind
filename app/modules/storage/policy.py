"""Audio accounting and explicitly configured database limits."""
import math
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.microphones.models import MicrophoneRecording
from app.modules.settings.models import Setting

def _audio_storage_total(s):
    calls=int(s.scalar(select(func.coalesce(func.sum(Call.audio_size_bytes),0)).where(Call.audio_path!='')) or 0)
    microphones=int(s.scalar(select(func.coalesce(func.sum(MicrophoneRecording.audio_size_bytes),0)).where(MicrophoneRecording.audio_path!='')) or 0)
    return calls+microphones

def _configured_audio_storage_limit_gb(s:Session):
    """Return the database setting only; a missing/invalid value must never trigger deletion."""
    value=s.scalar(select(Setting.value).where(Setting.key=='storage_gb_limit'))
    if value is None: return None
    try: limit=float(str(value).strip())
    except (TypeError,ValueError): return None
    return limit if math.isfinite(limit) and limit>=0 else None

def audio_storage_status(s:Session):
    configured_limit=_configured_audio_storage_limit_gb(s)
    limit_gb=0 if configured_limit is None else configured_limit
    used_gb=_audio_storage_total(s)/(1024**3)
    return {'limit_gb':limit_gb,'used_gb':round(used_gb,3),'free_gb':None if limit_gb<=0 else round(max(0,limit_gb-used_gb),3),'configured':configured_limit is not None}

