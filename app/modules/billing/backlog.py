"""Resume the existing quota-blocked call queue using explicit integration callbacks."""
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.calls.storage import _call_audio_bytes
from app.modules.operators.policy import operator_analysis_enabled
from app.modules.settings.integrations import telephony_provider
from .money import TranscriptionFundsError
from .transcription import quota_allows, quota_block_message, reserve_transcription_usage

class QuotaBacklog:
    def __init__(self, *, download_telephony_recording, enqueue_analysis):
        self.download_telephony_recording = download_telephony_recording
        self.enqueue_analysis = enqueue_analysis

    async def process_quota_backlog(self,s:Session):
        """После обновления месячного лимита пытается обработать звонки, остановленные по квоте."""
        pending=select(Call).where(Call.status=='quota_exhausted',Call.recording_id!='')
        is_beeline=Call.external_id.like('beeline-%')
        pending=pending.where(is_beeline if telephony_provider(s)=='beeline' else ~is_beeline)
        rows=s.scalars(pending.order_by(Call.started_at.asc()).limit(50)).all()
        done=0
        for rec in rows:
            if not operator_analysis_enabled(s,rec.operator_id):
                rec.status='operator_disabled'; rec.analysis_progress=0
                rec.analysis_stage='Анализ отключён для сотрудника'; s.commit()
                continue
            allowed,q=quota_allows(s,rec.duration or 0)
            if not allowed:
                rec.admin_note=quota_block_message(q); s.commit(); continue
            try:
                rec.audio_path=await self.download_telephony_recording(s,rec)
                if not rec.audio_path: continue
                rec.audio_size_bytes=_call_audio_bytes(rec)
                rec.status='processing'; rec.admin_note=''; s.commit()
                try: reserve_transcription_usage(s,rec); s.commit()
                except TranscriptionFundsError as exc:
                    s.rollback(); rec=s.get(Call,rec.id); rec.status='quota_exhausted'; rec.admin_note=quota_block_message(exc.quota); s.commit(); continue
                self.enqueue_analysis(s,rec); done+=1
            except Exception as e:
                rec.status='error'; rec.admin_note=f'Ошибка повторной обработки после обновления лимита: {e}'; s.commit()
        return done
