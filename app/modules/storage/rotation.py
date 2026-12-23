"""Bounded audio rotation with the existing process and PostgreSQL locks."""
import threading
from pathlib import Path
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from app.core.config import DATABASE_URL
from app.modules.calls.models import Call
from app.modules.calls.storage import _call_audio_bytes, _purge_call_audio
from app.modules.call_analysis.models import AnalysisJob
from app.modules.microphones.models import MicrophoneRecording, MicrophoneProcessingJob
from app.modules.microphones.retention import _purge_microphone_audio
from .constants import _AUDIO_ROTATION_BATCH_SIZE, _AUDIO_ROTATION_RECHECK_EVERY, _AUDIO_ROTATION_ADVISORY_LOCK
from .policy import _configured_audio_storage_limit_gb, _audio_storage_total


class AudioStorage:
    def __init__(self, *, database_url=DATABASE_URL, batch_size=_AUDIO_ROTATION_BATCH_SIZE,
                 recheck_every=_AUDIO_ROTATION_RECHECK_EVERY):
        self.lock = threading.Lock()
        self.database_url = database_url
        self.batch_size = batch_size
        self.recheck_every = recheck_every

    def rotate_audio_cache(self,s:Session):
        """Delete at most one small batch of oldest audio while continuously honoring the DB limit."""
        if not self.lock.acquire(blocking=False): return 0
        removed=0
        try:
            if self.database_url.startswith('postgresql'):
                acquired=bool(s.scalar(text('SELECT pg_try_advisory_xact_lock(:key)'),{'key':_AUDIO_ROTATION_ADVISORY_LOCK}))
                if not acquired:
                    s.rollback(); return 0
            limit_gb=_configured_audio_storage_limit_gb(s)
            if limit_gb is None:
                print('Audio rotation skipped: storage_gb_limit is missing or invalid')
                s.rollback(); return 0
            if limit_gb<=0:
                s.rollback(); return 0
            limit_bytes=int(limit_gb*(1024**3)); total=_audio_storage_total(s)
            if total<=limit_bytes:
                s.rollback(); return 0
            ids=s.scalars(select(Call.id).where(Call.audio_path!='',Call.status.notin_(['processing','reanalyzing']),
                Call.id.not_in(select(AnalysisJob.call_id).where(AnalysisJob.status=='processing'))
            ).order_by(Call.started_at,Call.id).limit(self.batch_size)).all()
            for index,cid in enumerate(ids):
                if index%self.recheck_every==0:
                    current_limit=_configured_audio_storage_limit_gb(s)
                    if current_limit is None or current_limit<=0: break
                    limit_bytes=int(current_limit*(1024**3))
                if total<=limit_bytes: break
                c=s.get(Call,cid)
                if not c: continue
                size=_call_audio_bytes(c)
                if size<=0: continue
                if not _purge_call_audio(c): continue
                total-=size; removed+=1
            remaining=max(0,self.batch_size-removed)
            if total>limit_bytes and remaining:
                microphone_ids=s.scalars(select(MicrophoneRecording.id).where(
                    MicrophoneRecording.audio_path!='',MicrophoneRecording.status.notin_(['queued','processing']),
                    MicrophoneRecording.id.not_in(select(MicrophoneProcessingJob.recording_id).where(MicrophoneProcessingJob.status=='processing'))
                ).order_by(MicrophoneRecording.started_at,MicrophoneRecording.id).limit(remaining)).all()
                for rid in microphone_ids:
                    if total<=limit_bytes: break
                    recording=s.get(MicrophoneRecording,rid)
                    if not recording: continue
                    size=int(recording.audio_size_bytes or 0)
                    if size<=0:
                        try: size=Path(recording.audio_path).stat().st_size
                        except OSError: size=0
                    if size<=0 or not _purge_microphone_audio(recording): continue
                    total-=size; removed+=1
            if removed:
                s.commit()
                print(f'Audio rotation removed {removed} file(s); batch limit={self.batch_size}')
            else: s.rollback()
            return removed
        except Exception:
            s.rollback(); raise
        finally:
            self.lock.release()

