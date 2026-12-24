"""Priority, lease recovery and counters shared by both research pipelines."""
from datetime import datetime, timedelta
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.modules.reports.queue import _historical_live_queue_busy
from app.modules.reports.models import HistoricalReportOrder
from app.modules.operators.models import OperatorProfileJob
from .models import ResearchReport, ResearchReportOrder, ResearchReportCall
from .constants import RESEARCH_LEASE_SECONDS

def _sync_research_order(order:ResearchReportOrder,report:ResearchReport,status_override:str=''):
    order.status=status_override or report.status; order.stage=report.stage; order.processed_count=int(report.processed_count or 0)
    order.relevant_count=int(report.relevant_count or 0); order.failed_count=int(report.failed_count or 0); order.error=report.error or ''
    order.started_at=report.started_at; order.finished_at=report.finished_at; order.updated_at=datetime.utcnow()

def _research_worker_busy(s:Session):
    if _historical_live_queue_busy(s): return True
    historical=s.scalar(select(func.count(HistoricalReportOrder.id)).where(HistoricalReportOrder.status.in_(['queued','processing']))) or 0
    profiles=s.scalar(select(func.count(OperatorProfileJob.id)).where(OperatorProfileJob.status.in_(['queued','processing']))) or 0
    return bool(historical or profiles)

def recover_stale_research_leases(s:Session,now:datetime):
    cutoff=now-timedelta(seconds=RESEARCH_LEASE_SECONDS)
    stale_reports=s.scalars(select(ResearchReport).where(ResearchReport.status.in_(['discovering','classifying','summarizing_processing']),ResearchReport.updated_at<cutoff).with_for_update(skip_locked=True)).all()
    report_ids=[]
    for report in stale_reports:
        report_ids.append(report.id)
        report.status={'discovering':'discovery_queued','classifying':'classification_queued','summarizing_processing':'summarizing'}[report.status]
        report.stage='Возобновляем обработку после перезапуска'; report.available_at=now; report.updated_at=now
    stale_items=s.query(ResearchReportCall).filter(ResearchReportCall.status=='processing',ResearchReportCall.updated_at<cutoff).update(
        {'status':'queued','available_at':now,'last_error':'Возобновление после истечения lease обработки','updated_at':now},synchronize_session=False)
    if report_ids or stale_items: s.commit()
    else: s.rollback()
    return len(report_ids),stale_items

def _research_update_counters(s:Session,report:ResearchReport):
    done=s.scalar(select(func.count(ResearchReportCall.id)).where(ResearchReportCall.research_report_id==report.id,ResearchReportCall.status=='done')) or 0
    failed=s.scalar(select(func.count(ResearchReportCall.id)).where(ResearchReportCall.research_report_id==report.id,ResearchReportCall.status=='failed')) or 0
    relevant=s.scalar(select(func.count(ResearchReportCall.id)).where(ResearchReportCall.research_report_id==report.id,ResearchReportCall.status=='done',ResearchReportCall.relevant==True)) or 0
    report.processed_count=int(done); report.failed_count=int(failed); report.relevant_count=int(relevant); report.updated_at=datetime.utcnow()
