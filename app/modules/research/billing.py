"""Research quotes, order snapshots, capture/refund and explicit legacy purchase."""
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.dates import _shift_calendar_months
from app.core.values import msk_iso
from app.modules.identity.models import User
from app.modules.operators.models import MangoGroup
from app.modules.billing.models import TranscriptionBillingAccount, BillingTransaction
from app.modules.settings.service import getset
from app.modules.operators.policy import group_operator_ids, selected_operator_ids
from .models import ResearchReport, ResearchReportOrder, ResearchReportCall
from .policy import _research_filters, _research_source_stmt
from .payloads import research_report_payload
from .queue import _sync_research_order
from .dependencies import ResearchBillingDependencies

class ResearchBilling:
    def __init__(self, dependencies: ResearchBillingDependencies):
        self.dependencies = dependencies

    def research_report_price(self,s:Session):
        value=self.dependencies.decimal(getset(s,'research_report_price_per_minute','0.15'),'0.15')
        return self.dependencies.money(value if value>=0 else Decimal('0.15'))

    def research_period(self,date_from_value,date_to_value):
        try:
            start=date.fromisoformat(str(date_from_value or '').strip()); finish=date.fromisoformat(str(date_to_value or '').strip())
        except ValueError: raise HTTPException(422,'Укажите корректный период исследования')
        if start>finish: raise HTTPException(422,'Дата начала не может быть позже даты окончания')
        if finish>self.dependencies.today(): raise HTTPException(422,'Нельзя включать в исследование будущий период')
        if start<_shift_calendar_months(self.dependencies.today(),-6) or start<_shift_calendar_months(finish,-6):
            raise HTTPException(422,'Период одного исследования не может превышать 6 месяцев')
        msk=timezone(timedelta(hours=3))
        from_utc=datetime.combine(start,datetime.min.time(),tzinfo=msk).astimezone(timezone.utc).replace(tzinfo=None)
        to_utc=datetime.combine(finish+timedelta(days=1),datetime.min.time(),tzinfo=msk).astimezone(timezone.utc).replace(tzinfo=None)
        return start,finish,from_utc,to_utc

    def research_preview_data(self,s:Session,p:dict):
        start,finish,from_utc,to_utc=self.research_period(p.get('date_from'),p.get('date_to')); filters=_research_filters(p)
        groups=s.scalar(select(func.count(MangoGroup.id))) or 0
        allowed=group_operator_ids(s,filters['group_id']) if groups else selected_operator_ids(s)
        if set(filters['operator_ids'])-allowed: raise HTTPException(422,'Выбран неизвестный, отключённый или недоступный оператор')
        source=_research_source_stmt(s,from_utc,to_utc,filters).order_by(None).subquery()
        count_value,seconds_value,cutoff=s.execute(select(func.count(),func.coalesce(func.sum(source.c.duration),0),func.coalesce(func.max(source.c.id),0))).one()
        count_value=int(count_value or 0); seconds_value=max(0,int(seconds_value or 0)); cutoff=int(cutoff or 0)
        normalized={'date_from':start.isoformat(),'date_to':finish.isoformat(),**filters,'call_count':count_value,'seconds':seconds_value,'cutoff_call_id':cutoff}
        scope_hash=hashlib.sha256(json.dumps(normalized,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        price=self.research_report_price(s); amount=self.dependencies.money(Decimal(seconds_value)*price/Decimal(60))
        raw=f'{scope_hash}|{count_value}|{seconds_value}|{price:.6f}|{cutoff}'
        quote_hash=hashlib.sha256(raw.encode()).hexdigest()
        account=s.get(TranscriptionBillingAccount,1); balance=self.dependencies.money(account.balance) if account else Decimal('0')
        balance_after=max(Decimal('0'),self.dependencies.money(balance-amount))
        return {'date_from':start,'date_to':finish,'from_utc':from_utc,'to_utc':to_utc,'filters':filters,'call_count':count_value,
                'seconds':seconds_value,'minutes':round(seconds_value/60,2),'cutoff_call_id':cutoff,'scope_hash':scope_hash,
                'price_per_minute':price,'amount':amount,'balance':balance,'balance_after':balance_after,'sufficient':amount<=balance,'quote_hash':quote_hash}

    def research_order_payload(self,order:ResearchReportOrder,report:Optional[ResearchReport]=None):
        status=report.status if report else order.status; total=max(0,int(order.eligible_call_count or 0))
        processed=max(0,int(report.processed_count if report else order.processed_count or 0)); failed=max(0,int(report.failed_count if report else order.failed_count or 0))
        terminal=status in ('ready','ready_partial','failed','cancelled'); progress=100 if terminal else round((processed+failed)/max(total,1)*100)
        can_retry=bool(report) and status in ('failed','ready_partial') and self.dependencies.money(order.refunded_amount)<=0
        return {'id':order.id,'research_report_id':order.research_report_id or order.research_report_id_snapshot,
                'report_exists':bool(report),'name':order.research_name_snapshot,'question':order.research_question_snapshot,'status':status,'progress':progress,
                'can_retry':can_retry,
                'stage':report.stage if report else order.stage,'error':report.error if report else order.error,
                'date_from':order.date_from.isoformat(),'date_to':order.date_to.isoformat(),'eligible_call_count':total,
                'seconds':int(order.eligible_seconds or 0),'eligible_seconds':int(order.eligible_seconds or 0),'minutes':round(int(order.eligible_seconds or 0)/60.0,2),
                'price':float(self.dependencies.money(order.price_per_minute)),'price_per_minute':float(self.dependencies.money(order.price_per_minute)),'amount':float(self.dependencies.money(order.reserved_amount)),
                'reserved_amount':float(self.dependencies.money(order.reserved_amount)),'captured_amount':float(self.dependencies.money(order.captured_amount)),
                'refunded_amount':float(self.dependencies.money(order.refunded_amount)),'balance_before':float(self.dependencies.money(order.balance_before)),
                'balance_after':float(self.dependencies.money(order.balance_after)),'processed_count':processed,
                'relevant_count':int(report.relevant_count if report else order.relevant_count or 0),'failed_count':failed,
                'requested_by':{'id':order.requested_by_user_id,'name':order.requested_by_name,'email':order.requested_by_email,'role':order.requested_by_role},
                'created_at':msk_iso(order.created_at),'started_at':msk_iso(report.started_at if report else order.started_at),
                'finished_at':msk_iso(report.finished_at if report else order.finished_at),'updated_at':msk_iso(report.updated_at if report else order.updated_at)}

    def _research_payload_with_order(self,s:Session,report:ResearchReport,order:Optional[ResearchReportOrder]=None):
        if order is None:
            order=s.scalar(select(ResearchReportOrder).where(ResearchReportOrder.research_report_id==report.id))
        result=research_report_payload(report)
        billing=self.research_order_payload(order,report) if order else None
        result['order']=billing; result['billing']=billing
        result['can_retry']=report.status in ('failed','ready_partial') and (not order or self.dependencies.money(order.refunded_amount)<=0)
        return result

    def _research_orders_page(self,s:Session,page:int=1,page_size:int=20):
        page=max(1,page); page_size=max(10,min(page_size,100))
        total=s.scalar(select(func.count(ResearchReportOrder.id))) or 0
        pages=max(1,(total+page_size-1)//page_size); page=min(page,pages)
        orders=s.scalars(select(ResearchReportOrder).order_by(
            ResearchReportOrder.created_at.desc(),ResearchReportOrder.id.desc()
        ).offset((page-1)*page_size).limit(page_size)).all()
        report_ids=[row.research_report_id for row in orders if row.research_report_id]
        reports={row.id:row for row in s.scalars(select(ResearchReport).where(ResearchReport.id.in_(report_ids))).all()} if report_ids else {}
        return {'items':[self.research_order_payload(row,reports.get(row.research_report_id)) for row in orders],
                'page':page,'page_size':page_size,'total':total,'pages':pages}

    def _settle_research_order(self,s:Session,report:ResearchReport,status_override:str=''):
        order=s.scalar(select(ResearchReportOrder).where(ResearchReportOrder.research_report_id==report.id).with_for_update())
        if not order:return None
        terminal=status_override or report.status
        if terminal not in ('ready','ready_partial','failed','cancelled'):
            _sync_research_order(order,report,terminal); return order
        done_seconds=max(0,int(s.scalar(select(func.coalesce(func.sum(ResearchReportCall.duration_seconds),0)).where(
            ResearchReportCall.research_report_id==report.id,ResearchReportCall.status=='done')) or 0))
        captured=self.dependencies.money(order.reserved_amount) if terminal=='ready' else min(self.dependencies.money(order.reserved_amount),self.dependencies.money(Decimal(done_seconds)*self.dependencies.money(order.price_per_minute)/Decimal(60)))
        order.captured_amount=captured
        refundable=max(Decimal('0'),self.dependencies.money(self.dependencies.money(order.reserved_amount)-captured-self.dependencies.money(order.refunded_amount)))
        refund_key=f'research-report:{order.id}:refund'
        if refundable>0:
            existing=s.scalar(select(BillingTransaction).where(BillingTransaction.idempotency_key==refund_key).with_for_update())
            if existing:
                order.refunded_amount=max(self.dependencies.money(order.refunded_amount),max(Decimal('0'),self.dependencies.money(existing.amount_delta)))
                order.balance_after=self.dependencies.money(existing.balance_after); refundable=Decimal('0')
        if refundable>0:
            account=s.scalar(select(TranscriptionBillingAccount).where(TranscriptionBillingAccount.id==1).with_for_update())
            if not account:raise RuntimeError('Не найден баланс для возврата исследования')
            before=self.dependencies.money(account.balance); after=self.dependencies.money(before+refundable); account.balance=after; account.updated_at=datetime.utcnow()
            s.add(BillingTransaction(account_id=1,idempotency_key=refund_key,kind='research_report_refund',category='research',effective_day=self.dependencies.today(),reference_type='research_report_order',
                reference_id=order.id,amount_delta=refundable,balance_before=before,balance_after=after))
            order.refunded_amount=self.dependencies.money(order.refunded_amount)+refundable; order.balance_after=after
        _sync_research_order(order,report,terminal)
        return order

    def backfill_ready_research_purchase(self,s:Session,research_id:int):
        """Idempotently charge one legacy ready research. Intended only for an explicit one-off admin operation."""
        report=s.scalar(select(ResearchReport).where(ResearchReport.id==int(research_id)).with_for_update())
        if not report:raise RuntimeError('Исследование не найдено')
        if report.status!='ready':raise RuntimeError('Разовое списание разрешено только для готового исследования')
        existing=s.scalar(select(ResearchReportOrder).where(ResearchReportOrder.research_report_id==report.id).with_for_update())
        if existing:return {'replayed':True,'order':self.research_order_payload(existing,report)}
        ledger_key=f'research-report:{report.id}:backfill-charge'
        if s.scalar(select(BillingTransaction.id).where(BillingTransaction.idempotency_key==ledger_key)):
            raise RuntimeError('Проводка legacy-исследования уже существует без связанного заказа')
        account=s.scalar(select(TranscriptionBillingAccount).where(TranscriptionBillingAccount.id==1).with_for_update())
        if not account:raise RuntimeError('Баланс клиента не настроен')
        count_value,seconds_value=s.execute(select(func.count(ResearchReportCall.id),func.coalesce(func.sum(ResearchReportCall.duration_seconds),0)).where(
            ResearchReportCall.research_report_id==report.id)).one()
        count_value=int(count_value or 0); seconds_value=max(0,int(seconds_value or 0)); price=self.research_report_price(s)
        amount=self.dependencies.money(Decimal(seconds_value)*price/Decimal(60)); before=self.dependencies.money(account.balance)
        if amount>before:raise RuntimeError(f'Недостаточно средств: требуется {float(amount):.2f} ₽, доступно {float(before):.2f} ₽')
        user=s.get(User,report.created_by_user_id) if report.created_by_user_id else None; after=self.dependencies.money(before-amount)
        order=ResearchReportOrder(idempotency_key=f'research-backfill:{report.id}',research_report_id=report.id,research_report_id_snapshot=report.id,
            request_hash=hashlib.sha256(f'legacy-ready:{report.id}'.encode()).hexdigest(),
            requested_by_user_id=report.created_by_user_id,requested_by_name=report.created_by_name or str(getattr(user,'name','') or ''),
            requested_by_email=str(getattr(user,'email','') or ''),requested_by_role=str(getattr(user,'role','') or ''),
            research_name_snapshot=report.name,research_question_snapshot=report.question,status='ready',stage=report.stage,
            date_from=report.date_from,date_to=report.date_to,eligible_call_count=count_value,eligible_seconds=seconds_value,
            price_per_minute=price,reserved_amount=amount,captured_amount=amount,balance_before=before,balance_after=after,
            processed_count=int(report.processed_count or 0),relevant_count=int(report.relevant_count or 0),failed_count=int(report.failed_count or 0),
            error=report.error or '',created_at=report.created_at,updated_at=datetime.utcnow(),started_at=report.started_at,finished_at=report.finished_at)
        s.add(order); s.flush(); account.balance=after; account.updated_at=datetime.utcnow()
        s.add(BillingTransaction(account_id=1,idempotency_key=ledger_key,kind='research_report_backfill_charge',category='research',effective_day=self.dependencies.today(),reference_type='research_report_order',
            reference_id=order.id,amount_delta=-amount,balance_before=before,balance_after=after))
        try:s.commit()
        except IntegrityError:
            s.rollback(); existing=s.scalar(select(ResearchReportOrder).where(ResearchReportOrder.research_report_id==report.id))
            if existing:return {'replayed':True,'order':self.research_order_payload(existing,s.get(ResearchReport,report.id))}
            raise
        s.refresh(order); return {'replayed':False,'order':self.research_order_payload(order,report)}
