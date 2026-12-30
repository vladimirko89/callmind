"""Report use cases and transaction boundaries, independent of HTTP injection."""
import os
import json
import hashlib
import uuid
from datetime import datetime
from decimal import Decimal
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.modules.billing.models import BillingTransaction
from app.modules.identity.access import require_section
from app.modules.settings.service import getset, setset, require_feature
from .models import Report, HistoricalReportOrder
from .constants import REPORT_HISTORY_LIMIT
from . import distribution
from .policy import historical_reports_enabled, _validated_reports_limit, reports_limit, reports_count, require_report_capacity, initial_report_calls
from .queue import enqueue_report_classification
from .billing import ReportBilling
from .queries import ReportQueries, report_filtered_query  # Retain the previous query import for compatibility.
from .payloads import catalog_item, report_metadata, report_calls_payload, analytics_payload, creation_info_payload, historical_quote_payload

class ReportService:
    def __init__(self, billing: ReportBilling, *, queries: ReportQueries | None = None):
        self.billing = billing
        self.queries = queries if queries is not None else ReportQueries()

    def reports(self,group_id:int=0,page:int=0,page_size:int=6,u=None,s:Session=None):
        require_section(u,'reports')
        result=self.queries.catalog(s,group_id,page,page_size,u)
        items=[catalog_item(r,result.counts.get(r.id,0),self.billing.extra_report_payload(s,r),
            self.billing.historical_order_payload(result.latest_orders[r.id],u.role in ('admin','supervisor')) if r.id in result.latest_orders else None) for r in result.rows]
        if page<=0:return items
        return {'items':items,'page':result.page,'page_size':result.page_size,'total':result.total,'pages':result.pages}

    def report_creation_info(self,u=None,s:Session=None):
        return {**creation_info_payload(self.billing.extra_report_creation_info(s)),
                'distribution_limit':3,'distribution_count':distribution.live_count(s),'distribution_max_categories':15,
                'distribution_price_per_minute':float(getset(s,'distribution_price_per_minute','0.15'))}

    async def report_add(self,p:dict,u=None,s:Session=None):
        if p.get('kind')=='distribution':
            from .distribution_api import create_live
            return create_live(self,s,u,p)
        name=(p.get('name') or '').strip(); desc=(p.get('description') or '').strip()
        if not name or not desc: raise HTTPException(422,'Укажите название и условие отчёта')
        creation_key=str(p.get('idempotency_key') or '').strip(); request_hash=hashlib.sha256(json.dumps(
            {'name':name[:160],'description':desc},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        if creation_key:
            creation_key=self.billing.dependencies.validate_idempotency(creation_key)
            existing=self.queries.report_by_creation_key(s,creation_key)
            if existing:
                if existing.creation_hash!=request_hash: raise HTTPException(409,'Этот ключ создания уже использован с другими параметрами')
                return {'id':existing.id,'queued_calls':0,'history_limit':REPORT_HISTORY_LIMIT,'paid':bool(existing.paid_over_limit),'replayed':True}
        self.queries.lock_creation_capacity(s)
        limit=reports_limit(s); used=reports_count(s); paid=used>=limit
        if paid and p.get('paid_service_consent') is not True:
            raise HTTPException(422,'Лимит отчётов достигнут. Подтвердите создание платного дополнительного отчёта')
        if paid and not creation_key: raise HTTPException(422,'Обновите окно создания отчёта и повторите заказ')
        info=self.billing.extra_report_creation_info(s); price=info['price_per_minute'] if paid else Decimal('0')
        if paid:
            account=self.billing.dependencies.account(s,lock=True); available=self.billing.dependencies.money(account.balance)
            if info['estimated_initial_cost']>available:
                raise HTTPException(409,f"Недостаточно средств: для первых {info['call_count']} звонков потребуется примерно {float(info['estimated_initial_cost']):.2f} ₽, доступно {float(available):.2f} ₽")
        r=Report(name=name[:160],description=desc,system=False,report_type='live',monitor_new_calls=True,
            paid_over_limit=paid,price_per_minute=price,billing_status='active' if paid else 'included',
            creation_key=creation_key or None,creation_hash=request_hash,created_by_user_id=getattr(u,'id',None)); s.add(r); s.flush()
        calls=initial_report_calls(s)
        if paid and calls:r.billing_pause_call_id=min(int(call.id) for call in calls)
        for call in calls: enqueue_report_classification(s,call)
        try:s.commit()
        except IntegrityError:
            s.rollback(); existing=self.queries.report_by_creation_key(s,creation_key) if creation_key else None
            if existing and existing.creation_hash==request_hash:
                return {'id':existing.id,'queued_calls':0,'history_limit':REPORT_HISTORY_LIMIT,'paid':bool(existing.paid_over_limit),'replayed':True}
            raise HTTPException(409,'Отчёт с таким ключом уже создан')
        return {'id':r.id,'queued_calls':len(calls),'history_limit':REPORT_HISTORY_LIMIT,'paid':paid,'replayed':False,
                'price_per_minute':float(price),'estimated_initial_cost':float(info['estimated_initial_cost']) if paid else 0}

    def historical_report_quote(self,p:dict,u=None,s:Session=None):
        require_feature(s,'historical_reports_enabled','Исторические отчёты')
        quote=distribution.historical_quote(self.billing,s,p) if p.get('kind')=='distribution' else self.billing.historical_report_quote_data(s,p.get('date_from'),p.get('date_to'))
        return historical_quote_payload(quote,uuid.uuid4().hex)

    def historical_report_create(self,p:dict,u=None,s:Session=None):
        require_feature(s,'historical_reports_enabled','Исторические отчёты')
        dist=distribution.definition(p) if p.get('kind')=='distribution' else None
        get_quote=lambda: distribution.historical_quote(self.billing,s,p) if dist else self.billing.historical_report_quote_data(s,p.get('date_from'),p.get('date_to'))
        name=str(p.get('name') or '').strip(); description=str(p.get('description') or ('Распределение по категориям' if dist else '')).strip()
        idempotency_key=str(p.get('idempotency_key') or '').strip(); supplied_quote=str(p.get('quote_hash') or '').strip()
        continue_new=p.get('continue_new_calls') in (True,1,'1','true','on')
        paid_service_consent=p.get('paid_service_consent') is True
        if not name or not description: raise HTTPException(422,'Укажите название и условие отчёта')
        if not paid_service_consent: raise HTTPException(422,'Подтвердите согласие на оказание платной услуги и списание суммы с баланса')
        if not 16<=len(idempotency_key)<=80: raise HTTPException(422,'Обновите расчёт стоимости и повторите заказ')
        raw_date_from=str(p.get('date_from') or '').strip(); raw_date_to=str(p.get('date_to') or '').strip()
        request_hash=hashlib.sha256(json.dumps({'name':name[:160],'description':description,'date_from':raw_date_from,'date_to':raw_date_to,
            'continue_new_calls':continue_new,'paid_service_consent':paid_service_consent,'quote_hash':supplied_quote,**({'distribution':dist} if dist else {})},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        existing=self.queries.order_by_idempotency(s,idempotency_key)
        if existing:
            if existing.request_hash!=request_hash: raise HTTPException(409,'Этот ключ заказа уже использован с другими параметрами')
            return {'ok':True,'replayed':True,'report_id':existing.report_id,'order':self.billing.historical_order_payload(existing,True)}
        if not str(getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY','')) or '').strip():
            raise HTTPException(503,'Исторические отчёты временно недоступны: DeepSeek API key не настроен')
        get_quote()
        if dist and continue_new:distribution.require_capacity(s)
        account=self.queries.locked_account(s)
        if not account: raise HTTPException(409,'Баланс транскрибации ещё не настроен')
        existing=self.queries.order_by_idempotency(s,idempotency_key,lock=True)
        if existing:
            if existing.request_hash!=request_hash: raise HTTPException(409,'Этот ключ заказа уже использован с другими параметрами')
            return {'ok':True,'replayed':True,'report_id':existing.report_id,'order':self.billing.historical_order_payload(existing,True)}
        if not dist:require_report_capacity(s)
        quote=get_quote()
        if supplied_quote!=quote['quote_hash']:
            raise HTTPException(409,'Количество звонков или стоимость изменились. Обновите расчёт и подтвердите заказ повторно')
        if quote['call_count']<=0: raise HTTPException(422,'В выбранном периоде нет обработанных разговоров')
        before=self.billing.dependencies.money(account.balance)
        if quote['amount']>before: raise HTTPException(409,f"Недостаточно средств: требуется {float(quote['amount']):.2f} ₽, доступно {float(before):.2f} ₽")
        monitor_cutoff=self.queries.last_call_id(s)
        report=Report(name=name[:160],description=description,system=False,active=True,report_type='historical',monitor_new_calls=continue_new,created_by_user_id=getattr(u,'id',None),**(distribution.attributes(s,dist) if dist else {})); s.add(report); s.flush()
        after=self.billing.dependencies.money(before-quote['amount'])
        order=HistoricalReportOrder(idempotency_key=idempotency_key,request_hash=request_hash,report_id=report.id,report_id_snapshot=report.id,
            requested_by_user_id=getattr(u,'id',None),
            requested_by_name=str(getattr(u,'name','') or ''),requested_by_email=str(getattr(u,'email','') or ''),requested_by_role=str(getattr(u,'role','') or ''),
            report_name_snapshot=report.name,report_description_snapshot=report.description,status='queued',date_from=quote['date_from'],date_to=quote['date_to'],
            from_utc=quote['from_utc'],to_utc=quote['to_utc'],cutoff_call_id=monitor_cutoff,continue_new_calls=continue_new,
            eligible_call_count=quote['call_count'],eligible_seconds=quote['seconds'],price_per_minute=quote['price_per_minute'],reserved_amount=quote['amount'],
            balance_before=before,balance_after=after,stage='В очереди на фоновую обработку'); s.add(order); s.flush()
        inserted_count,inserted_seconds=self.queries.snapshot_order_calls(s,order,quote)
        if int(inserted_count or 0)!=quote['call_count'] or int(inserted_seconds or 0)!=quote['seconds']:
            raise HTTPException(409,'Состав звонков изменился. Обновите расчёт стоимости')
        account.balance=after; account.updated_at=datetime.utcnow()
        s.add(BillingTransaction(account_id=1,idempotency_key=f'historical-report:{order.id}:reserve',kind='historical_report_reserve',category='historical',effective_day=self.billing.dependencies.today(),reference_type='historical_report_order',reference_id=order.id,amount_delta=-quote['amount'],balance_before=before,balance_after=after))
        try: s.commit()
        except IntegrityError:
            s.rollback(); existing=self.queries.order_by_idempotency(s,idempotency_key)
            if existing and existing.request_hash==request_hash: return {'ok':True,'replayed':True,'report_id':existing.report_id,'order':self.billing.historical_order_payload(existing,True)}
            raise HTTPException(409,'Заказ с таким ключом уже создан')
        s.refresh(order)
        return {'ok':True,'replayed':False,'report_id':report.id,'order':self.billing.historical_order_payload(order,True)}

    def historical_report_orders(self,page:int=1,page_size:int=20,u=None,s:Session=None):
        return self._historical_orders_page(s,page,page_size)

    def historical_report_statuses(self,report_ids:str='',u=None,s:Session=None):
        require_section(u,'reports')
        selected=[]
        if report_ids:
            try: selected=list(dict.fromkeys(int(value) for value in report_ids.split(',') if value.strip()))
            except ValueError: raise HTTPException(422,'Неверный список отчётов')
            if len(selected)>200: raise HTTPException(422,'Можно запросить статусы не более 200 отчётов')
        rows=self.queries.historical_statuses(s,selected)
        include_financials=u.role in ('admin','supervisor')
        return {'items':[self.billing.historical_order_payload(row,include_financials) for row in rows]}

    def historical_report_settings(self,page:int=1,page_size:int=20,u=None,s:Session=None):
        result=self._historical_orders_page(s,page,page_size)
        result['price_per_minute']=float(self.billing.historical_report_price(s))
        result['extra_report_price_per_minute']=float(self.billing.extra_report_price(s))
        result['enabled']=historical_reports_enabled(s)
        result['reports_limit']=reports_limit(s)
        result['reports_count']=reports_count(s)
        result['reports_remaining']=max(0,result['reports_limit']-result['reports_count'])
        result['distribution_price_per_minute']=float(getset(s,'distribution_price_per_minute','0.15'))
        result['can_edit']=u.role=='admin'
        return result

    def historical_report_settings_save(self,p:dict,u=None,s:Session=None):
        if 'distribution_price_per_minute' in p:
            price=self.billing.dependencies.validate_value(p['distribution_price_per_minute'],'Стоимость минуты распределения',1000000)
            setset(s,'distribution_price_per_minute',str(price))
        if 'enabled' in p: setset(s,'historical_reports_enabled','1' if p.get('enabled') is True else '0')
        if 'reports_limit' in p: setset(s,'reports_limit',str(_validated_reports_limit(p.get('reports_limit'))))
        if 'price_per_minute' in p:
            price=self.billing.dependencies.validate_value(p.get('price_per_minute'),'Стоимость минуты исторического отчёта',1000000)
            setset(s,'historical_report_price_per_minute',format(price.normalize(),'f'))
        else: price=self.billing.historical_report_price(s)
        if 'extra_report_price_per_minute' in p:
            extra_price=self.billing.dependencies.validate_value(p.get('extra_report_price_per_minute'),'Стоимость минуты дополнительного отчёта',1000000)
            setset(s,'extra_report_price_per_minute',format(extra_price.normalize(),'f'))
        else: extra_price=self.billing.extra_report_price(s)
        s.commit()
        limit=reports_limit(s); used=reports_count(s)
        return {'ok':True,'enabled':historical_reports_enabled(s),'price_per_minute':float(price),'extra_report_price_per_minute':float(extra_price),
                'reports_limit':limit,'reports_count':used,'reports_remaining':max(0,limit-used)}

    def extra_report_resume(self,rid:int,u=None,s:Session=None):
        report=self.queries.locked_report(s,rid)
        if not report or report.system: raise HTTPException(404,'Отчёт не найден')
        if not report.paid_over_limit: raise HTTPException(422,'Этот отчёт входит в основной лимит и не требует возобновления')
        if report.active and report.billing_status=='active': return {'ok':True,'already_active':True,'queued_calls':0}
        start_id=max(1,int(report.billing_pause_call_id or 1)); reference_type=f'report:{int(report.id)}'
        pending=self.queries.unpaid_calls(s,start_id,reference_type)
        required=self.billing.dependencies.money(sum((Decimal(max(0,int(call.duration or 0)))*self.billing.dependencies.money(report.price_per_minute)/Decimal(60) for call in pending),Decimal('0')))
        account=self.billing.dependencies.account(s,lock=True); available=self.billing.dependencies.money(account.balance)
        if required>available:
            raise HTTPException(409,f'Для возобновления и обработки пропущенных звонков требуется примерно {float(required):.2f} ₽, доступно {float(available):.2f} ₽')
        report.active=True; report.billing_status='active'; report.billing_error=''; report.billing_pause_call_id=start_id if pending else 0
        for call in pending: enqueue_report_classification(s,call)
        s.commit()
        return {'ok':True,'already_active':False,'queued_calls':len(pending),'estimated_cost':float(required),'balance':float(available)}

    def historical_report_status(self,rid:int,u=None,s:Session=None):
        require_section(u,'reports'); report=self.queries.report(s,rid)
        if not report or report.system: raise HTTPException(404,'Отчёт не найден')
        order=self.queries.latest_order(s,rid)
        if not order: raise HTTPException(404,'Для отчёта нет исторической обработки')
        return self.billing.historical_order_payload(order,u.role in ('admin','supervisor'))

    def report_detail(self,rid:int,group_id:int=0,date_from:str='',date_to:str='',topic:str='',emotion:str='',direction:str='',operator_ids:str='',target:str='',conversion:str='',criterion:str='',min_score:float=-1,max_score:float=-1,metadata_only:bool=False,u=None,s:Session=None):
        require_section(u,'reports')
        r=self.queries.report(s,rid)
        if not r or r.system: raise HTTPException(404,'Отчёт не найден')
        order=self.queries.latest_order(s,rid)
        result=report_metadata(r,self.billing.extra_report_payload(s,r),
            self.billing.historical_order_payload(order,u.role in ('admin','supervisor')) if order else None,order)
        if metadata_only:return result
        report_total,analytics,total_all,op_counts,ops=self.queries.analytics(s,rid,group_id,date_from,date_to,topic,emotion,direction,operator_ids,target,conversion,criterion,min_score,max_score,u)
        result.update(analytics_payload(report_total,analytics,total_all,op_counts,ops)); return result

    def report_calls(self,rid:int,group_id:int=0,date_from:str='',date_to:str='',topic:str='',emotion:str='',direction:str='',operator_ids:str='',target:str='',conversion:str='',criterion:str='',min_score:float=-1,max_score:float=-1,page:int=0,page_size:int=20,u=None,s:Session=None):
        require_section(u,'reports')
        report=self.queries.report(s,rid)
        if not report or report.system: raise HTTPException(404,'Отчёт не найден')
        result=self.queries.calls(s,rid,group_id,date_from,date_to,topic,emotion,direction,operator_ids,target,conversion,criterion,min_score,max_score,page,page_size,u)
        return report_calls_payload(result,page>0)

    def report_del(self,rid:int,u=None,s:Session=None):
        r=self.queries.locked_report(s,rid)
        if not r or r.system: raise HTTPException(404,'Отчёт не найден')
        orders=self.queries.locked_orders(s,rid)
        cancelled=False; refunded=Decimal('0'); balance_after=None; now=datetime.utcnow()
        for order in orders:
            order.report_id_snapshot=int(order.report_id_snapshot or rid)
            if order.status in ('queued','processing'):
                before_refund=self.billing.dependencies.money(order.refunded_amount)
                self.billing._refund_historical_order(s,order,'Обработка отменена пользователем; отчёт удалён')
                refunded+=max(Decimal('0'),self.billing.dependencies.money(order.refunded_amount)-before_refund)
                order.status='cancelled'; order.stage='Обработка отменена пользователем; стоимость необработанной части возвращена'
                order.error='Отменено пользователем'; order.finished_at=now; order.updated_at=now; cancelled=True
                balance_after=self.billing.dependencies.money(order.balance_after)
            order.report_id=None
        order_ids=[order.id for order in orders]
        self.queries.delete_report_links(s,order_ids,rid)
        s.delete(r); s.commit()
        return {'ok':True,'cancelled':cancelled,'refunded_amount':float(self.billing.dependencies.money(refunded)),
                'balance_after':float(balance_after) if balance_after is not None else None}

    def _historical_orders_page(self,s:Session,page:int=1,page_size:int=20):
        result=self.queries.orders_page(s,page,page_size)
        return {'items':[self.billing.historical_order_payload(row,True) for row in result.rows],'page':result.page,'page_size':result.page_size,'total':result.total,'pages':result.pages}
