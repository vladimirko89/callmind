"""Durable classification queues and historical lease recovery."""
from datetime import datetime, timedelta
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.call_analysis.models import AnalysisJob
from .models import Report, ReportClassificationJob, HistoricalReportOrder, HistoricalReportOrderCall
from .constants import HISTORICAL_REPORT_LEASE_SECONDS

def enqueue_report_classification(s:Session, call:Call):
    job=s.scalar(select(ReportClassificationJob).where(ReportClassificationJob.call_id==call.id))
    if job:
        job.status='queued'; job.attempts=0; job.available_at=datetime.utcnow(); job.updated_at=datetime.utcnow(); job.last_error=''
    else:
        s.add(ReportClassificationJob(call_id=call.id,status='queued'))

def monitored_reports_for_call(s:Session,call:Call):
    """Live reports see requeued history; historical reports only see calls created after their paid snapshot."""
    reports=s.scalars(select(Report).where(Report.active==True,Report.monitor_new_calls==True).order_by(Report.id)).all()
    historical_ids=[report.id for report in reports if report.report_type=='historical']
    cutoffs={}
    if historical_ids:
        orders=s.scalars(select(HistoricalReportOrder).where(HistoricalReportOrder.report_id.in_(historical_ids)).order_by(HistoricalReportOrder.created_at.desc(),HistoricalReportOrder.id.desc())).all()
        for order in orders: cutoffs.setdefault(order.report_id,int(order.cutoff_call_id or 0))
    return [report for report in reports
            if (report.kind!='distribution' or call.id>report.monitor_after_call_id)
            and (report.report_type!='historical' or (report.id in cutoffs and call.id>cutoffs[report.id]))]

def _historical_live_queue_busy(s:Session):
    analysis=s.scalar(select(func.count(AnalysisJob.id)).where(AnalysisJob.status.in_(['queued','processing']),AnalysisJob.priority>=0)) or 0
    reports=s.scalar(select(func.count(ReportClassificationJob.id)).where(ReportClassificationJob.status.in_(['queued','processing']))) or 0
    return bool(analysis or reports)

def recover_historical_report_queue(s:Session):
    now=datetime.utcnow()
    items=s.query(HistoricalReportOrderCall).filter(HistoricalReportOrderCall.status=='processing').update({'status':'queued','available_at':now,'updated_at':now},synchronize_session=False)
    orders=s.query(HistoricalReportOrder).filter(HistoricalReportOrder.status=='processing').update({'status':'queued','stage':'Возобновляем после перезапуска','updated_at':now},synchronize_session=False)
    s.commit(); return orders,items

def recover_stale_historical_report_leases(s:Session,now:datetime):
    """Requeue abandoned processing leases; a live worker cannot call this while awaiting its own batch."""
    cutoff=now-timedelta(seconds=HISTORICAL_REPORT_LEASE_SECONDS)
    stale_order_ids=list(s.scalars(select(HistoricalReportOrder.id).where(HistoricalReportOrder.status=='processing',HistoricalReportOrder.updated_at<cutoff).with_for_update(skip_locked=True)).all())
    stale_item_order_ids=list(s.scalars(select(HistoricalReportOrderCall.order_id).where(HistoricalReportOrderCall.status=='processing',HistoricalReportOrderCall.updated_at<cutoff).with_for_update(skip_locked=True)).all())
    order_ids=set(stale_order_ids)|set(stale_item_order_ids)
    if not order_ids:return 0,0
    items=s.query(HistoricalReportOrderCall).filter(HistoricalReportOrderCall.order_id.in_(order_ids),HistoricalReportOrderCall.status=='processing',HistoricalReportOrderCall.updated_at<cutoff).update({'status':'queued','available_at':now,'updated_at':now,'last_error':'Возобновление после истечения lease обработки'},synchronize_session=False)
    orders=s.query(HistoricalReportOrder).filter(HistoricalReportOrder.id.in_(order_ids),HistoricalReportOrder.status=='processing').update({'status':'queued','stage':'Возобновляем зависшую обработку','updated_at':now},synchronize_session=False)
    s.commit(); return orders,items
