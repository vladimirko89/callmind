"""Report SQL access, row locks and snapshot writes; transactions belong to ReportService."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Sequence
from sqlalchemy import select, func, text, or_, insert, literal, Boolean
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.operators.models import Operator
from app.modules.billing.models import BillingTransaction, TranscriptionBillingAccount
from app.modules.identity.access import apply_user_call_filter
from app.modules.operators.policy import apply_group_filter
from app.modules.calls.queries import analysis_ready
from app.modules.analytics.queries import report_filtered_query
from app.modules.analytics.metrics import _report_analytics
from .models import DistributionResult, DistributionMatch, Report, ReportCall, HistoricalReportOrder, HistoricalReportOrderCall
from .constants import REPORTS_LIMIT_LOCK_ID
from .policy import _historical_source_stmt


@dataclass
class CatalogPage:
    rows: Sequence[Report]
    page: int
    page_size: int
    total: int
    pages: int
    counts: dict[int, int]
    latest_orders: dict[int, HistoricalReportOrder]


@dataclass
class CallsPage:
    rows: Sequence[tuple[Call, ReportCall]]
    page: int
    page_size: int
    total: int
    pages: int
    ops: dict[int, str]


@dataclass
class OrdersPage:
    rows: Sequence[HistoricalReportOrder]
    page: int
    page_size: int
    total: int
    pages: int


class ReportQueries:
    def report(self,s:Session,rid:int):
        return s.get(Report,rid)

    def locked_report(self,s:Session,rid:int):
        return s.scalar(select(Report).where(Report.id==rid).with_for_update())

    def report_by_creation_key(self,s:Session,creation_key:str):
        return s.scalar(select(Report).where(Report.creation_key==creation_key))

    def order_by_idempotency(self,s:Session,idempotency_key:str,*,lock=False):
        stmt=select(HistoricalReportOrder).where(HistoricalReportOrder.idempotency_key==idempotency_key)
        if lock:stmt=stmt.with_for_update()
        return s.scalar(stmt)

    def locked_account(self,s:Session):
        return s.scalar(select(TranscriptionBillingAccount).where(TranscriptionBillingAccount.id==1).with_for_update())

    def lock_creation_capacity(self,s:Session):
        if s.get_bind().dialect.name=='postgresql':
            s.execute(text('SELECT pg_advisory_xact_lock(:lock_id)'),{'lock_id':REPORTS_LIMIT_LOCK_ID})

    def latest_order(self,s:Session,rid:int):
        return s.scalar(select(HistoricalReportOrder).where(HistoricalReportOrder.report_id==rid).order_by(HistoricalReportOrder.created_at.desc(),HistoricalReportOrder.id.desc()).limit(1))

    def locked_orders(self,s:Session,rid:int):
        return s.scalars(select(HistoricalReportOrder).where(HistoricalReportOrder.report_id==rid).order_by(HistoricalReportOrder.id).with_for_update()).all()

    def last_call_id(self,s:Session):
        return int(s.scalar(select(func.coalesce(func.max(Call.id),0))) or 0)

    def catalog(self,s:Session,group_id=0,page=0,page_size=6,u=None):
        ids=apply_user_call_filter(apply_group_filter(select(Call.id).where(analysis_ready()),s,group_id),u)
        base=select(Report).where(Report.system==False).order_by(Report.id.desc())
        if page>0:
            total=s.scalar(select(func.count(Report.id)).where(Report.system==False)) or 0
            ps=max(1,min(page_size,100)); pages=max(1,(total+ps-1)//ps); p=min(max(1,page),pages)
            rows=s.scalars(base.offset((p-1)*ps).limit(ps)).all()
        else:
            rows=s.scalars(base).all(); total=len(rows); ps=page_size; pages=max(1,(total+max(1,page_size)-1)//max(1,page_size)); p=0
        report_ids=[row.id for row in rows]
        counts=dict(s.execute(select(ReportCall.report_id,func.count(ReportCall.id)).where(ReportCall.report_id.in_(report_ids),ReportCall.call_id.in_(ids)).group_by(ReportCall.report_id)).all()) if report_ids else {}
        latest_orders={}
        if report_ids:
            latest_ids=select(func.max(HistoricalReportOrder.id).label('id')).where(HistoricalReportOrder.report_id.in_(report_ids)).group_by(HistoricalReportOrder.report_id).subquery()
            latest_orders={order.report_id:order for order in s.scalars(select(HistoricalReportOrder).join(latest_ids,HistoricalReportOrder.id==latest_ids.c.id)).all()}
        return CatalogPage(rows,p,ps,total,pages,counts,latest_orders)

    def historical_statuses(self,s:Session,selected):
        latest_ids_stmt=select(func.max(HistoricalReportOrder.id).label('id')).where(HistoricalReportOrder.report_id.is_not(None))
        if selected: latest_ids_stmt=latest_ids_stmt.where(HistoricalReportOrder.report_id.in_(selected))
        latest_ids=latest_ids_stmt.group_by(HistoricalReportOrder.report_id).subquery()
        stmt=select(HistoricalReportOrder).join(latest_ids,HistoricalReportOrder.id==latest_ids.c.id)
        if not selected:
            recent=datetime.utcnow()-timedelta(hours=24)
            stmt=stmt.where(or_(HistoricalReportOrder.status.in_(['queued','processing']),HistoricalReportOrder.updated_at>=recent))
        rows=s.scalars(stmt.order_by(HistoricalReportOrder.id.desc())).all()
        return rows

    def calls(self,s:Session,rid:int,group_id=0,date_from='',date_to='',topic='',emotion='',direction='',operator_ids='',target='',conversion='',criterion='',min_score=-1,max_score=-1,page=0,page_size=20,u=None):
        stmt=select(Call,ReportCall).join(ReportCall,Call.id==ReportCall.call_id).where(ReportCall.report_id==rid).order_by(Call.started_at.desc())
        allowed=report_filtered_query(s,group_id,date_from,date_to,topic,emotion,direction,operator_ids,target,conversion,criterion,min_score,max_score,u); stmt=stmt.where(Call.id.in_(allowed))
        if page>0:
            total=s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
            ps=max(1,min(page_size,100)); pages=max(1,(total+ps-1)//ps); p=min(max(1,page),pages)
            rows=s.execute(stmt.offset((p-1)*ps).limit(ps)).all()
        else:
            rows=s.execute(stmt.limit(500)).all(); p=0; ps=page_size; pages=0; total=len(rows)
        ops={o.id:o.name for o in s.scalars(select(Operator)).all()}
        return CallsPage(rows,p,ps,total,pages,ops)

    def orders_page(self,s:Session,page=1,page_size=20):
        page=max(1,page); page_size=max(10,min(page_size,100)); total=s.scalar(select(func.count(HistoricalReportOrder.id))) or 0
        rows=s.scalars(select(HistoricalReportOrder).order_by(HistoricalReportOrder.created_at.desc(),HistoricalReportOrder.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
        return OrdersPage(rows,page,page_size,total,max(1,(total+page_size-1)//page_size))

    def snapshot_order_calls(self,s:Session,order:HistoricalReportOrder,quote:dict):
        snapshot=_historical_source_stmt(quote['from_utc'],quote['to_utc'],quote['cutoff_call_id']).order_by(None).subquery()
        snapshot_now=datetime.utcnow()
        snapshot_select=select(literal(order.id),snapshot.c.id,snapshot.c.id,snapshot.c.started_at,snapshot.c.duration,
            literal('queued'),literal(0),literal(snapshot_now),literal(None,type_=Boolean),literal(''),literal(''),literal(snapshot_now),literal(snapshot_now))
        snapshot_fields=['order_id','call_id','source_call_id','source_started_at','duration_seconds','status','attempts','available_at','matched','reason','last_error','created_at','updated_at']
        s.execute(insert(HistoricalReportOrderCall).from_select(snapshot_fields,snapshot_select))
        inserted_count,inserted_seconds=s.execute(select(func.count(HistoricalReportOrderCall.id),func.coalesce(func.sum(HistoricalReportOrderCall.duration_seconds),0)).where(HistoricalReportOrderCall.order_id==order.id)).one()
        return inserted_count,inserted_seconds

    def unpaid_calls(self,s:Session,start_id:int,reference_type:str):
        charged_ids=set(int(value) for value in s.scalars(select(BillingTransaction.reference_id).where(
            BillingTransaction.reference_type==reference_type,BillingTransaction.kind=='extra_report_call_charge')).all())
        candidates=s.scalars(select(Call).where(Call.id>=start_id,Call.status=='processed',Call.transcript!='').order_by(Call.id)).all()
        pending=[call for call in candidates if int(call.id) not in charged_ids]
        return pending

    def delete_report_links(self,s:Session,order_ids:list[int],rid:int):
        result_ids=select(DistributionResult.id).where(DistributionResult.report_id==rid)
        s.query(DistributionMatch).filter(DistributionMatch.result_id.in_(result_ids)).delete(synchronize_session=False)
        s.query(DistributionResult).filter(DistributionResult.report_id==rid).delete(synchronize_session=False)
        if order_ids:
            s.query(HistoricalReportOrderCall).filter(HistoricalReportOrderCall.order_id.in_(order_ids)).delete(synchronize_session=False)
        s.query(ReportCall).filter(ReportCall.report_id==rid).delete(synchronize_session=False)


    def analytics(self,s:Session,rid:int,group_id=0,date_from='',date_to='',topic='',emotion='',direction='',operator_ids='',target='',conversion='',criterion='',min_score=-1,max_score=-1,u=None):
        allowed_ids=report_filtered_query(s,group_id,date_from,date_to,topic,emotion,direction,operator_ids,target,conversion,criterion,min_score,max_score,u)
        ids=select(ReportCall.call_id).where(ReportCall.report_id==rid,ReportCall.call_id.in_(allowed_ids))
        report_total=s.scalar(select(func.count()).select_from(ids.subquery())) or 0
        analytics=_report_analytics(s,ids)
        total_all=s.scalar(select(func.count()).select_from(allowed_ids.subquery())) or 0
        # операторы внутри отчёта
        op_counts=dict(s.execute(select(Call.operator_id,func.count()).where(Call.id.in_(ids)).group_by(Call.operator_id)).all())
        ops={o.id:o.name for o in s.scalars(select(Operator)).all()}
        return report_total,analytics,total_all,op_counts,ops
