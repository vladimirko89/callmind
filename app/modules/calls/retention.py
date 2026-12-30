"""Existing call retention operations, invoked by the application polling loop."""
from datetime import datetime, timedelta
from sqlalchemy import select, text, delete
from sqlalchemy.orm import Session
from app import deepseek_budget
from app.core.config import DATABASE_URL
from app.modules.calls.models import Call, MissedCall
from app.modules.reports.models import ReportCall, ReportClassificationJob, DistributionResult, DistributionMatch
from app.modules.scripts.models import ScriptScore
from app.modules.notifications.models import Notification
from app.modules.tasks.models import Task
from app.modules.call_analysis.models import AnalysisJob
from app.modules.telephony.models import MangoWebhookEvent
from app.modules.settings.service import getset
from .storage import _purge_call_audio

def _delete_expired_call(s:Session,c:Call):
    """Полностью удаляет звонок и все связанные данные по истечении срока хранения."""
    _purge_call_audio(c)
    s.execute(deepseek_budget.cache.delete().where(deepseek_budget.cache.c.call_id==c.id))
    result_ids=select(DistributionResult.id).where(DistributionResult.call_id==c.id)
    s.execute(delete(DistributionMatch).where(DistributionMatch.result_id.in_(result_ids)))
    s.execute(delete(DistributionResult).where(DistributionResult.call_id==c.id))
    s.query(ReportCall).filter(ReportCall.call_id==c.id).delete(synchronize_session=False)
    s.query(ScriptScore).filter(ScriptScore.call_id==c.id).delete(synchronize_session=False)
    s.query(Notification).filter(Notification.call_id==c.id).delete(synchronize_session=False)
    s.query(Task).filter(Task.call_id==c.id).delete(synchronize_session=False)
    s.query(AnalysisJob).filter(AnalysisJob.call_id==c.id).delete(synchronize_session=False)
    s.query(ReportClassificationJob).filter(ReportClassificationJob.call_id==c.id).delete(synchronize_session=False)
    recording_parts=[x.strip() for x in str(c.recording_id or '').split(',') if x.strip()]
    if recording_parts: s.query(MangoWebhookEvent).filter(MangoWebhookEvent.recording_id.in_(recording_parts)).delete(synchronize_session=False)
    if DATABASE_URL.startswith('sqlite'):
        try: s.execute(text('DELETE FROM call_search_fts WHERE call_id=:id'),{'id':c.id})
        except Exception: pass
    s.delete(c)

def purge_expired_calls(s:Session):
    days=int(float(getset(s,'analytics_retention_days','365') or 365))
    if days<=0: return 0
    cutoff=datetime.utcnow()-timedelta(days=days)
    ids=s.scalars(select(Call.id).where(Call.started_at<cutoff,
        Call.status.notin_(['processing','reanalyzing']),
        Call.id.not_in(select(AnalysisJob.call_id).where(AnalysisJob.status=='processing'))
    ).order_by(Call.started_at,Call.id).limit(500)).all()
    for cid in ids:
        c=s.get(Call,cid)
        if c: _delete_expired_call(s,c)
    if ids: s.commit()
    return len(ids)

def purge_expired_missed_calls(s:Session):
    days=int(float(getset(s,'analytics_retention_days','365') or 365))
    if days<=0: return 0
    cutoff=datetime.utcnow()-timedelta(days=days)
    ids=s.scalars(select(MissedCall.id).where(MissedCall.started_at<cutoff)
        .order_by(MissedCall.started_at,MissedCall.id).limit(500)).all()
    if ids:
        s.query(MissedCall).filter(MissedCall.id.in_(ids)).delete(synchronize_session=False)
        s.commit()
    return len(ids)
