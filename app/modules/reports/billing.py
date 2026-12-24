"""Report prices, reservations, per-call charging and refunds."""
import hashlib
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.dates import _shift_calendar_months
from app.core.values import msk_iso
from app.modules.calls.models import Call
from app.modules.billing.models import BillingTransaction, TranscriptionBillingAccount
from app.modules.settings.service import getset
from .models import Report, HistoricalReportOrder, HistoricalReportOrderCall
from .policy import reports_limit, reports_count, initial_report_calls, _historical_source_stmt
from .constants import EXTRA_REPORT_PRICE_DEFAULT
from .dependencies import ReportBillingDependencies

class ReportBilling:
    def __init__(self, dependencies: ReportBillingDependencies):
        self.dependencies = dependencies

    def extra_report_price(self,s:Session):
        value=self.dependencies.decimal(getset(s,'extra_report_price_per_minute',str(EXTRA_REPORT_PRICE_DEFAULT)),str(EXTRA_REPORT_PRICE_DEFAULT))
        return self.dependencies.money(value if value>=0 else EXTRA_REPORT_PRICE_DEFAULT)

    def extra_report_creation_info(self,s:Session):
        limit=reports_limit(s); used=reports_count(s); calls=initial_report_calls(s)
        seconds=sum(max(0,int(call.duration or 0)) for call in calls); price=self.extra_report_price(s)
        amount=self.dependencies.money(Decimal(seconds)*price/Decimal(60)); account=s.get(TranscriptionBillingAccount,1)
        balance=self.dependencies.money(account.balance) if account else Decimal('0')
        return {'reports_limit':limit,'reports_count':used,'reports_remaining':max(0,limit-used),'over_limit':used>=limit,
                'call_count':len(calls),'seconds':seconds,'minutes':round(seconds/60.0,2),'price_per_minute':price,
                'estimated_initial_cost':amount,'balance':balance,'balance_after':self.dependencies.money(balance-amount),'sufficient':amount<=balance}

    def charge_extra_report_call(self,s:Session,report:Report,call:Call):
        """Charge one paid report evaluation exactly once after successful classification."""
        if not bool(report.paid_over_limit): return True
        reference_type=f'report:{int(report.id)}'; key=f'extra-report:{int(report.id)}:call:{int(call.id)}'
        account=self.dependencies.account(s,lock=True)
        existing=s.scalar(select(BillingTransaction).where(BillingTransaction.idempotency_key==key))
        if existing:
            if report.active:
                report.billing_status='active'; report.billing_error=''
            return True
        seconds=max(0,int(call.duration or 0)); price=self.dependencies.money(report.price_per_minute)
        amount=self.dependencies.money(Decimal(seconds)*price/Decimal(60)); before=self.dependencies.money(account.balance)
        if amount>before:
            report.active=False; report.billing_status='paused'
            pause_id=max(1,int(call.id or 0)); current=max(0,int(report.billing_pause_call_id or 0))
            report.billing_pause_call_id=min(current,pause_id) if current else pause_id
            report.billing_error=f'Недостаточно средств: требуется {float(amount):.2f} ₽, доступно {float(before):.2f} ₽'
            return False
        after=self.dependencies.money(before-amount); account.balance=after; account.updated_at=datetime.utcnow()
        s.add(BillingTransaction(account_id=account.id,idempotency_key=key,kind='extra_report_call_charge',category='extra_report',
            effective_day=self.dependencies.today(),reference_type=reference_type,reference_id=int(call.id),amount_delta=-amount,
            balance_before=before,balance_after=after,created_by_user_id=report.created_by_user_id,
            description=f'Дополнительный отчёт #{int(report.id)}: звонок #{int(call.id)}, {seconds} сек. × {float(price):.6f} ₽/мин'))
        report.billing_status='active'; report.billing_error=''
        return True

    def charge_extra_reports_for_call(self,s:Session,call:Call,reports:list[Report]):
        return [report for report in reports if self.charge_extra_report_call(s,report,call)]

    def historical_report_price(self,s:Session):
        value=self.dependencies.decimal(getset(s,'historical_report_price_per_minute','0.15'),'0.15')
        return self.dependencies.money(value if value>=0 else Decimal('0.15'))

    def historical_report_period(self,date_from_value,date_to_value):
        try:
            start=date.fromisoformat(str(date_from_value or '').strip()); finish=date.fromisoformat(str(date_to_value or '').strip())
        except ValueError: raise HTTPException(422,'Укажите корректный период исторического отчёта')
        if start>finish: raise HTTPException(422,'Дата начала не может быть позже даты окончания')
        if finish>self.dependencies.today(): raise HTTPException(422,'Исторический отчёт нельзя создавать за будущий период')
        if start<_shift_calendar_months(self.dependencies.today(),-6): raise HTTPException(422,'Можно обработать разговоры не глубже последних 6 месяцев')
        if start<_shift_calendar_months(finish,-6): raise HTTPException(422,'Глубина исторического отчёта не может превышать 6 месяцев')
        msk=timezone(timedelta(hours=3))
        from_utc=datetime.combine(start,datetime.min.time(),tzinfo=msk).astimezone(timezone.utc).replace(tzinfo=None)
        to_utc=datetime.combine(finish+timedelta(days=1),datetime.min.time(),tzinfo=msk).astimezone(timezone.utc).replace(tzinfo=None)
        return start,finish,from_utc,to_utc

    def historical_report_quote_data(self,s:Session,date_from_value,date_to_value):
        start,finish,from_utc,to_utc=self.historical_report_period(date_from_value,date_to_value)
        source=_historical_source_stmt(from_utc,to_utc).order_by(None).subquery()
        count_value,seconds_value,cutoff=s.execute(select(func.count(),func.coalesce(func.sum(source.c.duration),0),func.coalesce(func.max(source.c.id),0))).one()
        count_value=int(count_value or 0); seconds_value=max(0,int(seconds_value or 0)); cutoff=int(cutoff or 0)
        price=self.historical_report_price(s); amount=self.dependencies.money(Decimal(seconds_value)*price/Decimal(60))
        raw=f'{start.isoformat()}|{finish.isoformat()}|{count_value}|{seconds_value}|{price:.6f}|{cutoff}'
        quote_hash=hashlib.sha256(raw.encode()).hexdigest()
        account=s.get(TranscriptionBillingAccount,1)
        balance=self.dependencies.money(account.balance) if account else Decimal('0')
        balance_after=max(Decimal('0'),self.dependencies.money(balance-amount))
        return {'date_from':start,'date_to':finish,'from_utc':from_utc,'to_utc':to_utc,'call_count':count_value,
                'seconds':seconds_value,'minutes':round(seconds_value/60.0,2),'price_per_minute':price,'amount':amount,
                'cutoff_call_id':cutoff,'quote_hash':quote_hash,'balance':balance,'balance_after':balance_after,'sufficient':amount<=balance}

    def historical_order_payload(self,order:HistoricalReportOrder,include_financials:bool=False):
        total=max(0,int(order.eligible_call_count or 0)); processed=max(0,int(order.processed_count or 0))
        progress=100 if order.status in ('ready','ready_partial','failed','cancelled') else (round((processed+max(0,int(order.failed_count or 0)))/max(total,1)*100) if total else 0)
        generic_stage={'queued':'В очереди','processing':'Выполняется фоновая обработка','ready':'Готово','ready_partial':'Готово частично','failed':'Обработка завершилась ошибкой','cancelled':'Отменено'}.get(order.status,'Обновление статуса')
        result={'id':order.id,'report_id':order.report_id or int(order.report_id_snapshot or 0) or None,'report_exists':bool(order.report_id),
                'status':order.status,'progress':progress,'stage':generic_stage,
                'date_from':order.date_from.isoformat(),'date_to':order.date_to.isoformat(),
                'continue_new_calls':bool(order.continue_new_calls),'monitor_new_calls':bool(order.continue_new_calls),
                'created_at':msk_iso(order.created_at),'started_at':msk_iso(order.started_at),'finished_at':msk_iso(order.finished_at),'updated_at':msk_iso(order.updated_at)}
        if include_financials:
            result.update({'name':order.report_name_snapshot,'description':order.report_description_snapshot,'stage':order.stage,
                           'report_name':order.report_name_snapshot,'report_description':order.report_description_snapshot,'error':order.error,
                           'call_count':total,'eligible_call_count':total,'seconds':int(order.eligible_seconds or 0),'eligible_seconds':int(order.eligible_seconds or 0),
                           'minutes':round(int(order.eligible_seconds or 0)/60.0,2),'price_per_minute':float(self.dependencies.money(order.price_per_minute)),
                           'amount':float(self.dependencies.money(order.reserved_amount)),'reserved_amount':float(self.dependencies.money(order.reserved_amount)),'processed_count':processed,
                           'matched_count':int(order.matched_count or 0),'failed_count':int(order.failed_count or 0),
                           'captured_amount':float(self.dependencies.money(order.captured_amount)),'refunded_amount':float(self.dependencies.money(order.refunded_amount)),
                           'balance_before':float(self.dependencies.money(order.balance_before)),'balance_after':float(self.dependencies.money(order.balance_after)),
                           'requested_by':{'id':order.requested_by_user_id,'name':order.requested_by_name,'email':order.requested_by_email,'role':order.requested_by_role}})
        return result

    def _refund_historical_order(self,s:Session,order:HistoricalReportOrder,reason:str):
        order=s.scalar(select(HistoricalReportOrder).where(HistoricalReportOrder.id==order.id).with_for_update())
        if not order:return
        done_seconds=int(s.scalar(select(func.coalesce(func.sum(HistoricalReportOrderCall.duration_seconds),0)).where(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status=='done')) or 0)
        order.captured_amount=min(self.dependencies.money(order.reserved_amount),self.dependencies.money(Decimal(done_seconds)*self.dependencies.money(order.price_per_minute)/Decimal(60)))
        refundable=max(Decimal('0'),self.dependencies.money(self.dependencies.money(order.reserved_amount)-self.dependencies.money(order.captured_amount)-self.dependencies.money(order.refunded_amount)))
        key=f'historical-report:{order.id}:refund'
        if refundable>0:
            existing=s.scalar(select(BillingTransaction).where(BillingTransaction.idempotency_key==key).with_for_update())
            if existing:
                order.refunded_amount=max(self.dependencies.money(order.refunded_amount),max(Decimal('0'),self.dependencies.money(existing.amount_delta)))
                order.balance_after=self.dependencies.money(existing.balance_after); refundable=Decimal('0')
        if refundable>0:
            account=s.scalar(select(TranscriptionBillingAccount).where(TranscriptionBillingAccount.id==1).with_for_update())
            if not account: raise RuntimeError('Не найден баланс для возврата исторического отчёта')
            before=self.dependencies.money(account.balance); after=self.dependencies.money(before+refundable); account.balance=after; account.updated_at=datetime.utcnow()
            s.add(BillingTransaction(account_id=1,idempotency_key=key,kind='historical_report_refund',category='historical',effective_day=self.dependencies.today(),reference_type='historical_report_order',reference_id=order.id,amount_delta=refundable,balance_before=before,balance_after=after))
            order.refunded_amount=self.dependencies.money(order.refunded_amount)+refundable; order.balance_after=after
        now=datetime.utcnow()
        s.query(HistoricalReportOrderCall).filter(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status.in_(['queued','processing'])).update({'status':'cancelled','last_error':reason[:2000],'updated_at':now,'finished_at':now},synchronize_session=False)
        done_count=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status=='done')) or 0
        failed_count=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status.in_(['failed','cancelled']))) or 0
        matched_count=s.scalar(select(func.count(HistoricalReportOrderCall.id)).where(HistoricalReportOrderCall.order_id==order.id,HistoricalReportOrderCall.status=='done',HistoricalReportOrderCall.matched==True)) or 0
        order.processed_count=done_count; order.failed_count=failed_count; order.matched_count=matched_count
        order.status='ready_partial' if done_seconds>0 else 'failed'; order.error=reason[:2000]
        order.stage=('Обработка завершена частично, стоимость необработанных звонков возвращена' if done_seconds>0 else 'Ошибка обработки, стоимость возвращена на баланс')
        order.finished_at=now; order.updated_at=now

    def extra_report_payload(self,s:Session,report:Report):
        paid=bool(report.paid_over_limit)
        result={'paid_over_limit':paid,'billing_status':str(report.billing_status or ('active' if paid else 'included'))}
        if not paid:return result
        reference_type=f'report:{int(report.id)}'
        amount=self.dependencies.money(-(s.scalar(select(func.coalesce(func.sum(BillingTransaction.amount_delta),0)).where(
            BillingTransaction.reference_type==reference_type,BillingTransaction.kind=='extra_report_call_charge')) or 0))
        processed=int(s.scalar(select(func.count(BillingTransaction.id)).where(
            BillingTransaction.reference_type==reference_type,BillingTransaction.kind=='extra_report_call_charge')) or 0)
        result.update({'price_per_minute':float(self.dependencies.money(report.price_per_minute)),'billing_error':str(report.billing_error or ''),
                       'charged_amount':float(amount),'charged_calls':processed})
        return result
