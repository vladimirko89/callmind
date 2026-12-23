"""Storage maintenance schedule; domain retention keeps its existing rules."""
import asyncio
import time
from datetime import datetime, timedelta
from app.core.database import SessionLocal
from app.modules.identity.models import ActivityLog
from app.modules.live_assistant.models import LiveSession
from app.modules.analytics.daily import refresh_daily_call_stats
from app.modules.calls.retention import purge_expired_calls, purge_expired_missed_calls
from app.modules.microphones.retention import purge_microphone_retention
from .history import purge_service_history


class StorageMaintenance:
    def __init__(self, *, rotate_audio_cache, session_factory=SessionLocal):
        self.rotate_audio_cache = rotate_audio_cache
        self.session_factory = session_factory
        self.activity_cleanup_last = 0.0
        self.service_cleanup_last = 0.0
        self.microphone_retention_last = 0.0

    def _storage_maintenance_once(self):
        with self.session_factory() as s:
            result={'audio_removed':self.rotate_audio_cache(s),'calls_removed':purge_expired_calls(s),
                    'missed_calls_removed':purge_expired_missed_calls(s)}
            if time.monotonic()-self.microphone_retention_last>=21600:
                result['microphones']=purge_microphone_retention(s)
                self.microphone_retention_last=time.monotonic()
            if time.monotonic()-self.activity_cleanup_last>=21600:
                result['activity_removed']=s.query(ActivityLog).filter(ActivityLog.created_at<datetime.utcnow()-timedelta(days=60)).delete(synchronize_session=False)
                s.commit(); self.activity_cleanup_last=time.monotonic()
            if time.monotonic()-self.service_cleanup_last>=21600:
                result['webhook_events_removed']=purge_service_history(s)
                result['live_sessions_removed']=s.query(LiveSession).filter(
                    LiveSession.updated_at<datetime.utcnow()-timedelta(days=30)).delete(synchronize_session=False)
                s.commit()
                self.service_cleanup_last=time.monotonic()
            refresh_daily_call_stats(s); return result

    async def _storage_maintenance_worker(self):
        while True:
            await asyncio.sleep(60)
            try: await asyncio.to_thread(self._storage_maintenance_once)
            except asyncio.CancelledError: raise
            except Exception as e: print('Storage maintenance error:',type(e).__name__)

