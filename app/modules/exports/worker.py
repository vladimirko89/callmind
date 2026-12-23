"""Durable export queue consumer; claiming and cleanup semantics unchanged."""
import asyncio
import time
from datetime import datetime
from sqlalchemy import select
from .models import ExportJob
from .service import ExportService

async def run_export_worker(service: ExportService):
    last_cleanup=0.0
    while True:
        s=service.session_factory(); job_id=0
        try:
            stmt=select(ExportJob).where(ExportJob.status=='queued').order_by(ExportJob.created_at).limit(1)
            if service.database_url.startswith('postgresql'): stmt=stmt.with_for_update(skip_locked=True)
            job=s.scalar(stmt)
            if job:
                job.status='processing'; job.progress=2; job.stage='Подготавливаем выгрузку'; job.started_at=datetime.utcnow(); s.commit(); job_id=job.id
        except Exception as exc:
            s.rollback(); print('Export worker claim error:',type(exc).__name__)
        finally: s.close()
        if job_id: await asyncio.to_thread(service._run_export_job,job_id)
        else: await asyncio.sleep(2)
        if time.monotonic()-last_cleanup>3600:
            await asyncio.to_thread(service._cleanup_expired_exports); last_cleanup=time.monotonic()
