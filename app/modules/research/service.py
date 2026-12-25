"""Research use cases and transaction boundaries, with legacy call adapters."""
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
from app.modules.settings.service import getset, setset
from .models import ResearchReport, ResearchReportOrder
from .policy import research_enabled, require_research_access, research_max_calls, validate_research_max_calls
from .payloads import _research_categories, research_filter_payload
from .queue import _sync_research_order, _research_update_counters
from .analytics import _research_analytics_cached, categories
from . import legacy as research_reports
from .billing import ResearchBilling
from .queries import ResearchQueries
from .responses import preview_payload, calls_payload
from .activity import request_activity

class ResearchService:
    def __init__(self, billing: ResearchBilling, *, queries: ResearchQueries | None = None):
        self.billing = billing
        self.queries = queries if queries is not None else ResearchQueries()

    def research_settings(self,page:int=1,page_size:int=20,u=None,s:Session=None):
        result=self.billing._research_orders_page(s,page,page_size)
        result.update({'enabled':research_enabled(s),'max_calls':research_max_calls(s),'max_period_months':6,
                       'price_per_minute':float(self.billing.research_report_price(s)),
                       'can_edit_price':u.role=='admin','can_edit_max_calls':u.role=='admin'})
        return result

    def research_settings_save(self,p:dict,u=None,s:Session=None):
        if u.role!='admin' and 'price_per_minute' in p:
            raise HTTPException(403,'Изменить стоимость исследования может только администратор')
        if u.role!='admin' and 'max_calls' in p:
            raise HTTPException(403,'Изменить лимит звонков может только администратор')
        max_calls=validate_research_max_calls(p['max_calls']) if 'max_calls' in p else None
        self.queries.locked_account(s)
        if 'enabled' in p:
            enabled=p.get('enabled') in (True,1,'1','true','on')
            setset(s,'research_enabled','1' if enabled else '0')
        else: enabled=research_enabled(s)
        if 'price_per_minute' in p:
            price=self.billing.dependencies.validate_value(p.get('price_per_minute'),'Стоимость минуты исследования',1000000)
            setset(s,'research_report_price_per_minute',format(price.normalize(),'f'))
        else: price=self.billing.research_report_price(s)
        if max_calls is not None: setset(s,'research_max_calls',str(max_calls))
        s.commit()
        return {'ok':True,'enabled':enabled,'price_per_minute':float(price),'max_calls':research_max_calls(s),
                'message':('Раздел «Исследования» включён.' if enabled else 'Раздел отключён. Сохранённые данные и очередь не удалены.')}

    def research_preview(self,p:dict,u=None,s:Session=None):
        require_research_access(s,u); quote=self.billing.research_preview_data(s,p)
        return preview_payload(quote,uuid.uuid4().hex,research_max_calls(s))

    def research_list(self,page:int=1,page_size:int=12,u=None,s:Session=None):
        require_research_access(s,u)
        result=self.queries.catalog(s,page,page_size)
        return {'items':[self.billing._research_payload_with_order(s,row,result.related.get(row.id)) for row in result.rows],
                'page':result.page,'page_size':result.page_size,'total':result.total,'pages':result.pages}

    def research_create(self,request,p:dict,u=None,s:Session=None):
        """Keep the old main.py call signature; HTTP audit stays in the adapter."""
        return self.create_research(p=p,u=u,s=s,activity=request_activity(request))

    def create_research(self,p:dict,u=None,s:Session=None,*,activity):
        require_research_access(s,u)
        name=str(p.get('name') or '').strip(); question=str(p.get('question') or '').strip()
        if not 3<=len(name)<=160: raise HTTPException(422,'Название должно содержать от 3 до 160 символов')
        if not 10<=len(question)<=5000: raise HTTPException(422,'Исследовательский вопрос должен содержать от 10 до 5000 символов')
        idempotency_key=str(p.get('idempotency_key') or '').strip()
        supplied_scope=str(p.get('scope_hash') or '').strip(); supplied_quote=str(p.get('quote_hash') or '').strip()
        if not 16<=len(idempotency_key)<=80 or len(supplied_scope)!=64 or len(supplied_quote)!=64:
            raise HTTPException(422,'Обновите расчёт стоимости и повторите создание')
        request_hash=hashlib.sha256(json.dumps({'name':name,'question':question,'scope_hash':supplied_scope,
            'quote_hash':supplied_quote},sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        existing_order=self.queries.order_by_idempotency(s,idempotency_key)
        if existing_order:
            if existing_order.request_hash!=request_hash: raise HTTPException(409,'Ключ создания уже использован для другого исследования')
            existing_report=self.queries.report(s,existing_order.research_report_id) if existing_order.research_report_id else None
            return {'ok':True,'replayed':True,'report':self.billing._research_payload_with_order(s,existing_report,existing_order) if existing_report else None,
                    'order':self.billing.research_order_payload(existing_order,existing_report)}
        if p.get('paid_service_consent') is not True:
            raise HTTPException(422,'Подтвердите согласие на оказание платной услуги и списание рассчитанной суммы')
        key=str(getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY','')) or '').strip()
        if not key: raise HTTPException(503,'Исследования недоступны: DeepSeek API key не настроен')
        self.billing.research_preview_data(s,p)
        account=self.queries.locked_account(s)
        if not account: raise HTTPException(409,'Баланс клиента ещё не настроен')
        require_research_access(s,u)
        existing_order=self.queries.order_by_idempotency(s,idempotency_key)
        if existing_order:
            if existing_order.request_hash!=request_hash: raise HTTPException(409,'Ключ создания уже использован для другого исследования')
            existing_report=self.queries.report(s,existing_order.research_report_id) if existing_order.research_report_id else None
            return {'ok':True,'replayed':True,'report':self.billing._research_payload_with_order(s,existing_report,existing_order) if existing_report else None,
                    'order':self.billing.research_order_payload(existing_order,existing_report)}
        if self.queries.report_id_by_idempotency(s,idempotency_key):
            raise HTTPException(409,'Ключ создания уже использован существующим исследованием. Обновите расчёт стоимости')
        quote=self.billing.research_preview_data(s,p)
        if quote['scope_hash']!=supplied_scope or quote['quote_hash']!=supplied_quote:
            raise HTTPException(409,'Состав звонков или стоимость изменились. Обновите расчёт и подтвердите заказ повторно')
        if quote['call_count']<=0: raise HTTPException(422,'В выбранной выборке нет обработанных разговоров с транскриптом')
        max_calls=research_max_calls(s)
        if quote['call_count']>max_calls: raise HTTPException(422,f'В одном исследовании можно обработать не более {max_calls:,} звонков. Уточните фильтры'.replace(',',' '))
        before=self.billing.dependencies.money(account.balance)
        if quote['amount']>before:
            raise HTTPException(409,f"Недостаточно средств: требуется {float(quote['amount']):.2f} ₽, доступно {float(before):.2f} ₽")
        selected_ids=quote['filters'].get('operator_ids') or []
        selected_names=self.queries.operator_names(s,selected_ids)
        now=datetime.utcnow(); filters={**quote['filters'],'operator_names':selected_names,
            'date_from':quote['date_from'].isoformat(),'date_to':quote['date_to'].isoformat()}
        report=ResearchReport(idempotency_key=idempotency_key,request_hash=request_hash,name=name,question=question,
            pipeline_version=2,status='classification_queued',stage='В очереди на анализ всех выбранных разговоров',filters_json=json.dumps(filters,ensure_ascii=False),
            date_from=quote['date_from'],date_to=quote['date_to'],from_utc=quote['from_utc'],to_utc=quote['to_utc'],
            cutoff_call_id=quote['cutoff_call_id'],eligible_call_count=quote['call_count'],created_by_user_id=u.id,created_by_name=u.name,
            created_at=now,updated_at=now,available_at=now)
        s.add(report)
        try:s.flush()
        except IntegrityError:
            s.rollback(); existing_order=self.queries.order_by_idempotency(s,idempotency_key)
            if existing_order and existing_order.request_hash==request_hash:
                existing_report=self.queries.report(s,existing_order.research_report_id) if existing_order.research_report_id else None
                return {'ok':True,'replayed':True,'report':self.billing._research_payload_with_order(s,existing_report,existing_order) if existing_report else None,
                        'order':self.billing.research_order_payload(existing_order,existing_report)}
            raise HTTPException(409,'Исследование с таким ключом уже создано')
        after=self.billing.dependencies.money(before-quote['amount'])
        order=ResearchReportOrder(idempotency_key=idempotency_key,request_hash=request_hash,research_report_id=report.id,
            research_report_id_snapshot=report.id,requested_by_user_id=u.id,requested_by_name=str(u.name or ''),
            requested_by_email=str(u.email or ''),requested_by_role=str(u.role or ''),research_name_snapshot=name,
            research_question_snapshot=question,status=report.status,stage=report.stage,date_from=quote['date_from'],date_to=quote['date_to'],
            eligible_call_count=quote['call_count'],eligible_seconds=quote['seconds'],price_per_minute=quote['price_per_minute'],
            reserved_amount=quote['amount'],captured_amount=Decimal('0'),refunded_amount=Decimal('0'),
            balance_before=before,balance_after=after,created_at=now,updated_at=now)
        s.add(order); s.flush()
        inserted,inserted_seconds=self.queries.snapshot_calls(s,report,quote,now)
        if int(inserted or 0)!=quote['call_count'] or int(inserted_seconds or 0)!=quote['seconds']:
            s.rollback(); raise HTTPException(409,'Состав звонков изменился. Обновите расчёт стоимости')
        account.balance=after; account.updated_at=now
        s.add(BillingTransaction(account_id=1,idempotency_key=f'research-report:{order.id}:reserve',kind='research_report_reserve',category='research',effective_day=self.billing.dependencies.today(),
            reference_type='research_report_order',reference_id=order.id,amount_delta=-quote['amount'],balance_before=before,balance_after=after))
        try: s.commit()
        except IntegrityError:
            s.rollback(); existing_order=self.queries.order_by_idempotency(s,idempotency_key)
            if existing_order and existing_order.request_hash==request_hash:
                existing_report=self.queries.report(s,existing_order.research_report_id) if existing_order.research_report_id else None
                return {'ok':True,'replayed':True,'report':self.billing._research_payload_with_order(s,existing_report,existing_order) if existing_report else None,
                        'order':self.billing.research_order_payload(existing_order,existing_report)}
            raise HTTPException(409,'Исследование с таким ключом уже создано')
        s.refresh(report); s.refresh(order)
        activity(s,u,'create',section='research',entity_type='research',entity_id=report.id,path=f'/app/research/{report.id}')
        return {'ok':True,'replayed':False,'report':self.billing._research_payload_with_order(s,report,order),'order':self.billing.research_order_payload(order,report)}

    def research_status(self,rid:int,u=None,s:Session=None):
        require_research_access(s,u); report=self.queries.report(s,rid)
        if not report: raise HTTPException(404,'Исследование не найдено')
        return self.billing._research_payload_with_order(s,report)

    def research_calls(self,rid:int,page:int=1,page_size:int=25,category_key:str='',relevant:str='',u=None,s:Session=None):
        require_research_access(s,u); report=self.queries.report(s,rid)
        if not report: raise HTTPException(404,'Исследование не найдено')
        result=self.queries.calls(s,report,page,page_size,category_key,relevant)
        return calls_payload(result,report.pipeline_version==2)

    def research_results(self,rid:int,page:int=1,page_size:int=50,u=None,s:Session=None):
        require_research_access(s,u); report=self.queries.report(s,rid)
        if not report: raise HTTPException(404,'Исследование не найдено')
        return categories(s,rid,max(1,page),max(10,min(page_size,100)))

    def research_detail(self,rid:int,u=None,s:Session=None):
        require_research_access(s,u); report=self.queries.report(s,rid)
        if not report: raise HTTPException(404,'Исследование не найдено')
        result=self.billing._research_payload_with_order(s,report); result['analytics']=_research_analytics_cached(s,report)
        result['filters']=research_filter_payload(s,report)
        return result

    def research_categories_approve(self,rid:int,request,p:dict,u=None,s:Session=None):
        """Keep the old main.py call signature; HTTP audit stays in the adapter."""
        return self.approve_categories(rid=rid,p=p,u=u,s=s,activity=request_activity(request))

    def approve_categories(self,rid:int,p:dict,u=None,s:Session=None,*,activity):
        require_research_access(s,u); report=self.queries.locked_report(s,rid)
        if not report: raise HTTPException(404,'Исследование не найдено')
        if report.pipeline_version==2: raise HTTPException(409,'Новое исследование не требует подтверждения категорий')
        try: categories=research_reports.validate_categories(p.get('categories'))
        except ValueError as exc: raise HTTPException(422,str(exc))
        encoded=json.dumps(categories,ensure_ascii=False)
        if report.status!='awaiting_categories':
            if report.status in ('classification_queued','classifying','summarizing','summarizing_processing','ready','ready_partial') and report.categories_json==encoded:
                return {'ok':True,'replayed':True,'report':self.billing._research_payload_with_order(s,report)}
            raise HTTPException(409,'Категории уже подтверждены или исследование находится на другом этапе')
        now=datetime.utcnow(); report.categories_json=encoded; report.status='classification_queued'; report.stage='Категории подтверждены, исследование поставлено в очередь'
        report.analytics_json='{}'
        report.attempts=0; report.available_at=now; report.updated_at=now; report.error=''
        self.queries.queue_pending(s,rid,now)
        order=self.queries.locked_order(s,rid)
        if order:_sync_research_order(order,report)
        s.commit(); activity(s,u,'approve_categories',section='research',entity_type='research',entity_id=rid,path=f'/app/research/{rid}')
        return {'ok':True,'replayed':False,'report':self.billing._research_payload_with_order(s,report,order)}

    def research_retry(self,rid:int,u=None,s:Session=None):
        require_research_access(s,u); report=self.queries.locked_report(s,rid)
        if not report: raise HTTPException(404,'Исследование не найдено')
        if report.status not in ('failed','ready_partial'): raise HTTPException(409,'Повтор сейчас не требуется')
        report.analytics_json='{}'
        order=self.queries.locked_order(s,rid)
        if order:
            self.billing._settle_research_order(s,report)
            if self.billing.dependencies.money(order.refunded_amount)>0:
                s.commit()
                raise HTTPException(409,'Часть стоимости уже возвращена на баланс. Для новой обработки создайте новое исследование')
        now=datetime.utcnow(); report.error=''; report.finished_at=None; report.attempts=0; report.available_at=now; report.updated_at=now
        categories=_research_categories(report)
        failed=self.queries.retry_failed(s,rid,now)
        if report.pipeline_version==2:
            report.status='classification_queued' if failed else 'summarizing'; report.stage='Продолжаем исследование с сохранённого места'
        elif failed and categories: report.status='classification_queued'; report.stage='Повторяем необработанные разговоры'
        elif categories: report.status='summarizing'; report.stage='Повторяем формирование резюме'
        else: report.status='discovery_queued'; report.stage='Повторяем подготовку категорий'
        if order:_sync_research_order(order,report)
        s.commit(); return {'ok':True,'report':self.billing._research_payload_with_order(s,report,order)}

    def research_delete(self,rid:int,request,u=None,s:Session=None):
        """Keep the old main.py call signature; HTTP audit stays in the adapter."""
        return self.delete_research(rid=rid,u=u,s=s,activity=request_activity(request))

    def delete_research(self,rid:int,u=None,s:Session=None,*,activity):
        require_research_access(s,u); report=self.queries.locked_report(s,rid)
        if not report: raise HTTPException(404,'Исследование не найдено')
        active=report.status in ('discovery_queued','discovering','classification_queued','classifying','summarizing','summarizing_processing')
        order=self.queries.locked_order(s,rid)
        if active or report.status=='awaiting_categories':
            now=datetime.utcnow(); _research_update_counters(s,report); report.generation=int(report.generation or 0)+1
            report.status='cancelled'; report.stage=('Обработка отменена пользователем. Необработанная часть возвращена на баланс'
                if active else 'Исследование отменено до запуска классификации')
            report.failed_count=max(int(report.failed_count or 0),max(0,int(report.eligible_call_count or 0)-int(report.processed_count or 0)))
            report.finished_at=now; report.updated_at=now; report.error=''
            self.queries.cancel_pending(s,rid,now)
            if order:self.billing._settle_research_order(s,report,'cancelled')
        elif order:
            self.billing._settle_research_order(s,report)
        if order:
            order.research_report_id=None
            order.updated_at=datetime.utcnow()
        refunded=float(self.billing.dependencies.money(order.refunded_amount)) if order else 0.0
        captured=float(self.billing.dependencies.money(order.captured_amount)) if order else 0.0
        s.flush()
        self.queries.delete_results(s,rid)
        s.delete(report); s.commit(); activity(s,u,'cancel_delete' if active else 'delete',section='research',entity_type='research',entity_id=rid,path='/app/research')
        return {'ok':True,'cancelled':active,'refunded_amount':refunded,'captured_amount':captured}
