"""Research SQL access and bulk writes; callers own transaction boundaries."""
from dataclasses import dataclass
from datetime import datetime
from sqlalchemy import select, func, insert, literal, Boolean, DateTime
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.operators.models import Operator
from app.modules.billing.models import TranscriptionBillingAccount
from .models import ResearchReport, ResearchReportOrder, ResearchReportCall, ResearchFinding, ResearchAnalysis
from .policy import _research_source_stmt


@dataclass
class ResearchPage:
    rows: list
    page: int
    page_size: int
    total: int
    pages: int
    related: dict


class ResearchQueries:
    def report(self,s:Session,rid:int):
        return s.get(ResearchReport,rid)

    def locked_report(self,s:Session,rid:int):
        return s.scalar(select(ResearchReport).where(ResearchReport.id==rid).with_for_update())

    def locked_account(self,s:Session):
        return s.scalar(select(TranscriptionBillingAccount).where(TranscriptionBillingAccount.id==1).with_for_update())

    def order_by_idempotency(self,s:Session,idempotency_key:str):
        return s.scalar(select(ResearchReportOrder).where(ResearchReportOrder.idempotency_key==idempotency_key))

    def report_id_by_idempotency(self,s:Session,idempotency_key:str):
        return s.scalar(select(ResearchReport.id).where(ResearchReport.idempotency_key==idempotency_key))

    def locked_order(self,s:Session,rid:int):
        return s.scalar(select(ResearchReportOrder).where(ResearchReportOrder.research_report_id==rid).with_for_update())

    def operator_names(self,s:Session,selected_ids):
        return [str(name or '').strip() for name in s.scalars(select(Operator.name).where(
            Operator.id.in_(selected_ids)).order_by(Operator.name)).all()] if selected_ids else []

    def catalog(self,s:Session,page=1,page_size=12):
        page=max(1,page); page_size=max(6,min(page_size,50))
        total=s.scalar(select(func.count(ResearchReport.id))) or 0; pages=max(1,(total+page_size-1)//page_size); page=min(page,pages)
        rows=s.scalars(select(ResearchReport).order_by(ResearchReport.created_at.desc(),ResearchReport.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
        report_ids=[row.id for row in rows]
        orders={row.research_report_id:row for row in s.scalars(select(ResearchReportOrder).where(ResearchReportOrder.research_report_id.in_(report_ids))).all()} if report_ids else {}
        return ResearchPage(rows,page,page_size,total,pages,orders)

    def snapshot_calls(self,s:Session,report:ResearchReport,quote:dict,now:datetime):
        source=_research_source_stmt(s,quote['from_utc'],quote['to_utc'],quote['filters'],quote['cutoff_call_id']).order_by(None).subquery()
        snapshot_select=select(literal(report.id),source.c.id,source.c.id,source.c.started_at,source.c.operator_id,
            func.coalesce(source.c.operator_name,''),source.c.direction,source.c.duration,literal('queued'),literal(0),literal(now),
            literal(None,type_=Boolean),literal(''),literal(''),literal(0.0),literal(''),literal(''),literal(''),literal(now),literal(now),literal(None,type_=DateTime))
        fields=['research_report_id','call_id','source_call_id','source_started_at','operator_id','operator_name','direction','duration_seconds',
                'status','attempts','available_at','relevant','category_key','category_name','confidence','reason','evidence','last_error','created_at','updated_at','finished_at']
        s.execute(insert(ResearchReportCall).from_select(fields,snapshot_select))
        inserted,inserted_seconds=s.execute(select(func.count(ResearchReportCall.id),func.coalesce(func.sum(ResearchReportCall.duration_seconds),0)).where(
            ResearchReportCall.research_report_id==report.id)).one()
        return inserted,inserted_seconds

    def calls(self,s:Session,report:ResearchReport,page=1,page_size=25,category_key="",relevant=""):
        rid=report.id
        page=max(1,page); page_size=max(10,min(page_size,100))
        stmt=select(ResearchReportCall,Call.phone).outerjoin(Call,Call.id==ResearchReportCall.call_id).where(
            ResearchReportCall.research_report_id==rid,ResearchReportCall.status=='done')
        if category_key:
            if report.pipeline_version==2: stmt=stmt.where(ResearchReportCall.id.in_(select(ResearchFinding.item_id).where(ResearchFinding.report_id==rid,ResearchFinding.label_key==category_key)))
            else: stmt=stmt.where(ResearchReportCall.category_key==category_key)
        if relevant in ('true','false'): stmt=stmt.where(ResearchReportCall.relevant==(relevant=='true'))
        total=s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0; pages=max(1,(total+page_size-1)//page_size); page=min(page,pages)
        rows=s.execute(stmt.order_by(ResearchReportCall.source_started_at.desc(),ResearchReportCall.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
        facts={}
        if report.pipeline_version==2 and rows:
            row_map={row.id:row.source_call_id for row,phone in rows}
            for fact in s.scalars(select(ResearchFinding).where(ResearchFinding.item_id.in_(row_map)).order_by(ResearchFinding.label)).all():
                facts.setdefault(row_map[fact.item_id],[]).append(fact)
        return ResearchPage(rows,page,page_size,total,pages,facts)

    def queue_pending(self,s:Session,rid:int,now:datetime):
        s.query(ResearchReportCall).filter(ResearchReportCall.research_report_id==rid,ResearchReportCall.status=='pending').update({'status':'queued','available_at':now,'updated_at':now},synchronize_session=False)

    def retry_failed(self,s:Session,rid:int,now:datetime):
        return s.query(ResearchReportCall).filter(ResearchReportCall.research_report_id==rid,ResearchReportCall.status=='failed').update(
            {'status':'queued','attempts':0,'available_at':now,'last_error':'','updated_at':now,'finished_at':None},synchronize_session=False)

    def cancel_pending(self,s:Session,rid:int,now:datetime):
        s.query(ResearchReportCall).filter(ResearchReportCall.research_report_id==rid,
            ResearchReportCall.status.in_(['pending','queued','processing'])).update(
            {'status':'cancelled','updated_at':now,'finished_at':now},synchronize_session=False)

    def delete_results(self,s:Session,rid:int):
        s.query(ResearchFinding).filter(ResearchFinding.report_id==rid).delete(synchronize_session=False)
        s.query(ResearchAnalysis).filter(ResearchAnalysis.item_id.in_(select(ResearchReportCall.id).where(ResearchReportCall.research_report_id==rid))).delete(synchronize_session=False)
        s.query(ResearchReportCall).filter(ResearchReportCall.research_report_id==rid).delete(synchronize_session=False)
