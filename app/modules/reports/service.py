"""Report catalog, creation, historical orders and deletion API services."""
import os
import json
import hashlib
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from fastapi import Depends, HTTPException
from sqlalchemy import select, func, text, or_, insert, literal, Boolean
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.database import db
from app.core.values import msk_iso, display_phone
from app.modules.calls.models import Call
from app.modules.operators.models import Operator
from app.modules.billing.models import BillingTransaction, TranscriptionBillingAccount
from app.modules.identity.auth import current_user, manager, admin
from app.modules.identity.access import require_section, apply_user_call_filter
from app.modules.settings.service import getset, setset, require_feature
from app.modules.operators.policy import apply_group_filter
from app.modules.calls.queries import analysis_ready, normalize_topic
from app.modules.analytics.queries import report_filtered_query
from app.modules.analytics.metrics import _report_analytics, _pct
from .models import Report, ReportCall, HistoricalReportOrder, HistoricalReportOrderCall
from .constants import REPORT_HISTORY_LIMIT, REPORTS_LIMIT_LOCK_ID
from .policy import historical_reports_enabled, _validated_reports_limit, reports_limit, reports_count, require_report_capacity, initial_report_calls, _historical_source_stmt
from .queue import enqueue_report_classification
from .billing import ReportBilling

class ReportService:
    def __init__(self, billing: ReportBilling):
        self.billing = billing

    def reports(self,group_id:int=0,page:int=0,page_size:int=6,u=Depends(current_user),s:Session=Depends(db)):
        require_section(u,'reports')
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
        items=[{'id':r.id,'name':r.name,'description':r.description,'system':False,'active':r.active,'count':counts.get(r.id,0),
                'report_type':r.report_type or 'live','monitor_new_calls':bool(r.monitor_new_calls),'created_at':msk_iso(r.created_at),
                **self.billing.extra_report_payload(s,r),
                'historical_order':self.billing.historical_order_payload(latest_orders[r.id],u.role in ('admin','supervisor')) if r.id in latest_orders else None} for r in rows]
        if page<=0: return items
        return {'items':items,'page':p,'page_size':ps,'total':total,'pages':pages}

    def report_creation_info(self,u=Depends(manager),s:Session=Depends(db)):
        info=self.billing.extra_report_creation_info(s)
        return {**info,'price_per_minute':float(info['price_per_minute']),
                'estimated_initial_cost':float(info['estimated_initial_cost']),'balance':float(info['balance']),
                'balance_after':float(info['balance_after'])}

    async def report_add(self,p:dict,u=Depends(manager),s:Session=Depends(db)):
        name=(p.get('name') or '').strip(); desc=(p.get('description') or '').strip()
        if not name or not desc: raise HTTPException(422,'Укажите название и условие отчёта')
        creation_key=str(p.get('idempotency_key') or '').strip(); request_hash=hashlib.sha256(json.dumps(
            {'name':name[:160],'description':desc},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        if creation_key:
            creation_key=self.billing.dependencies.validate_idempotency(creation_key)
            existing=s.scalar(select(Report).where(Report.creation_key==creation_key))
            if existing:
                if existing.creation_hash!=request_hash: raise HTTPException(409,'Этот ключ создания уже использован с другими параметрами')
                return {'id':existing.id,'queued_calls':0,'history_limit':REPORT_HISTORY_LIMIT,'paid':bool(existing.paid_over_limit),'replayed':True}
        if s.get_bind().dialect.name=='postgresql':
            s.execute(text('SELECT pg_advisory_xact_lock(:lock_id)'),{'lock_id':REPORTS_LIMIT_LOCK_ID})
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
            s.rollback(); existing=s.scalar(select(Report).where(Report.creation_key==creation_key)) if creation_key else None
            if existing and existing.creation_hash==request_hash:
                return {'id':existing.id,'queued_calls':0,'history_limit':REPORT_HISTORY_LIMIT,'paid':bool(existing.paid_over_limit),'replayed':True}
            raise HTTPException(409,'Отчёт с таким ключом уже создан')
        return {'id':r.id,'queued_calls':len(calls),'history_limit':REPORT_HISTORY_LIMIT,'paid':paid,'replayed':False,
                'price_per_minute':float(price),'estimated_initial_cost':float(info['estimated_initial_cost']) if paid else 0}

    def historical_report_quote(self,p:dict,u=Depends(manager),s:Session=Depends(db)):
        require_feature(s,'historical_reports_enabled','Исторические отчёты')
        quote=self.billing.historical_report_quote_data(s,p.get('date_from'),p.get('date_to'))
        return {'date_from':quote['date_from'].isoformat(),'date_to':quote['date_to'].isoformat(),'call_count':quote['call_count'],
                'seconds':quote['seconds'],'minutes':quote['minutes'],'price_per_minute':float(quote['price_per_minute']),
                'amount':float(quote['amount']),'balance':float(quote['balance']),'balance_after':float(quote['balance_after']),'sufficient':quote['sufficient'],
                'quote_hash':quote['quote_hash'],'idempotency_key':uuid.uuid4().hex}

    def historical_report_create(self,p:dict,u=Depends(manager),s:Session=Depends(db)):
        require_feature(s,'historical_reports_enabled','Исторические отчёты')
        name=str(p.get('name') or '').strip(); description=str(p.get('description') or '').strip()
        idempotency_key=str(p.get('idempotency_key') or '').strip(); supplied_quote=str(p.get('quote_hash') or '').strip()
        continue_new=p.get('continue_new_calls') in (True,1,'1','true','on')
        paid_service_consent=p.get('paid_service_consent') is True
        if not name or not description: raise HTTPException(422,'Укажите название и условие отчёта')
        if not paid_service_consent: raise HTTPException(422,'Подтвердите согласие на оказание платной услуги и списание суммы с баланса')
        if not 16<=len(idempotency_key)<=80: raise HTTPException(422,'Обновите расчёт стоимости и повторите заказ')
        raw_date_from=str(p.get('date_from') or '').strip(); raw_date_to=str(p.get('date_to') or '').strip()
        request_hash=hashlib.sha256(json.dumps({'name':name[:160],'description':description,'date_from':raw_date_from,'date_to':raw_date_to,
            'continue_new_calls':continue_new,'paid_service_consent':paid_service_consent,'quote_hash':supplied_quote},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        existing=s.scalar(select(HistoricalReportOrder).where(HistoricalReportOrder.idempotency_key==idempotency_key))
        if existing:
            if existing.request_hash!=request_hash: raise HTTPException(409,'Этот ключ заказа уже использован с другими параметрами')
            return {'ok':True,'replayed':True,'report_id':existing.report_id,'order':self.billing.historical_order_payload(existing,True)}
        if not str(getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY','')) or '').strip():
            raise HTTPException(503,'Исторические отчёты временно недоступны: DeepSeek API key не настроен')
        self.billing.historical_report_quote_data(s,raw_date_from,raw_date_to)
        account=s.scalar(select(TranscriptionBillingAccount).where(TranscriptionBillingAccount.id==1).with_for_update())
        if not account: raise HTTPException(409,'Баланс транскрибации ещё не настроен')
        existing=s.scalar(select(HistoricalReportOrder).where(HistoricalReportOrder.idempotency_key==idempotency_key).with_for_update())
        if existing:
            if existing.request_hash!=request_hash: raise HTTPException(409,'Этот ключ заказа уже использован с другими параметрами')
            return {'ok':True,'replayed':True,'report_id':existing.report_id,'order':self.billing.historical_order_payload(existing,True)}
        require_report_capacity(s)
        quote=self.billing.historical_report_quote_data(s,raw_date_from,raw_date_to)
        if supplied_quote!=quote['quote_hash']:
            raise HTTPException(409,'Количество звонков или стоимость изменились. Обновите расчёт и подтвердите заказ повторно')
        if quote['call_count']<=0: raise HTTPException(422,'В выбранном периоде нет обработанных разговоров')
        before=self.billing.dependencies.money(account.balance)
        if quote['amount']>before: raise HTTPException(409,f"Недостаточно средств: требуется {float(quote['amount']):.2f} ₽, доступно {float(before):.2f} ₽")
        monitor_cutoff=int(s.scalar(select(func.coalesce(func.max(Call.id),0))) or 0)
        report=Report(name=name[:160],description=description,system=False,active=True,report_type='historical',monitor_new_calls=continue_new,created_by_user_id=getattr(u,'id',None)); s.add(report); s.flush()
        after=self.billing.dependencies.money(before-quote['amount'])
        order=HistoricalReportOrder(idempotency_key=idempotency_key,request_hash=request_hash,report_id=report.id,report_id_snapshot=report.id,
            requested_by_user_id=getattr(u,'id',None),
            requested_by_name=str(getattr(u,'name','') or ''),requested_by_email=str(getattr(u,'email','') or ''),requested_by_role=str(getattr(u,'role','') or ''),
            report_name_snapshot=report.name,report_description_snapshot=report.description,status='queued',date_from=quote['date_from'],date_to=quote['date_to'],
            from_utc=quote['from_utc'],to_utc=quote['to_utc'],cutoff_call_id=monitor_cutoff,continue_new_calls=continue_new,
            eligible_call_count=quote['call_count'],eligible_seconds=quote['seconds'],price_per_minute=quote['price_per_minute'],reserved_amount=quote['amount'],
            balance_before=before,balance_after=after,stage='В очереди на фоновую обработку'); s.add(order); s.flush()
        snapshot=_historical_source_stmt(quote['from_utc'],quote['to_utc'],quote['cutoff_call_id']).order_by(None).subquery()
        snapshot_now=datetime.utcnow()
        snapshot_select=select(literal(order.id),snapshot.c.id,snapshot.c.id,snapshot.c.started_at,snapshot.c.duration,
            literal('queued'),literal(0),literal(snapshot_now),literal(None,type_=Boolean),literal(''),literal(''),literal(snapshot_now),literal(snapshot_now))
        snapshot_fields=['order_id','call_id','source_call_id','source_started_at','duration_seconds','status','attempts','available_at','matched','reason','last_error','created_at','updated_at']
        s.execute(insert(HistoricalReportOrderCall).from_select(snapshot_fields,snapshot_select))
        inserted_count,inserted_seconds=s.execute(select(func.count(HistoricalReportOrderCall.id),func.coalesce(func.sum(HistoricalReportOrderCall.duration_seconds),0)).where(HistoricalReportOrderCall.order_id==order.id)).one()
        if int(inserted_count or 0)!=quote['call_count'] or int(inserted_seconds or 0)!=quote['seconds']:
            raise HTTPException(409,'Состав звонков изменился. Обновите расчёт стоимости')
        account.balance=after; account.updated_at=datetime.utcnow()
        s.add(BillingTransaction(account_id=1,idempotency_key=f'historical-report:{order.id}:reserve',kind='historical_report_reserve',category='historical',effective_day=self.billing.dependencies.today(),reference_type='historical_report_order',reference_id=order.id,amount_delta=-quote['amount'],balance_before=before,balance_after=after))
        try: s.commit()
        except IntegrityError:
            s.rollback(); existing=s.scalar(select(HistoricalReportOrder).where(HistoricalReportOrder.idempotency_key==idempotency_key))
            if existing and existing.request_hash==request_hash: return {'ok':True,'replayed':True,'report_id':existing.report_id,'order':self.billing.historical_order_payload(existing,True)}
            raise HTTPException(409,'Заказ с таким ключом уже создан')
        s.refresh(order)
        return {'ok':True,'replayed':False,'report_id':report.id,'order':self.billing.historical_order_payload(order,True)}

    def historical_report_orders(self,page:int=1,page_size:int=20,u=Depends(manager),s:Session=Depends(db)):
        return self._historical_orders_page(s,page,page_size)

    def historical_report_statuses(self,report_ids:str='',u=Depends(current_user),s:Session=Depends(db)):
        require_section(u,'reports')
        selected=[]
        if report_ids:
            try: selected=list(dict.fromkeys(int(value) for value in report_ids.split(',') if value.strip()))
            except ValueError: raise HTTPException(422,'Неверный список отчётов')
            if len(selected)>200: raise HTTPException(422,'Можно запросить статусы не более 200 отчётов')
        latest_ids_stmt=select(func.max(HistoricalReportOrder.id).label('id')).where(HistoricalReportOrder.report_id.is_not(None))
        if selected: latest_ids_stmt=latest_ids_stmt.where(HistoricalReportOrder.report_id.in_(selected))
        latest_ids=latest_ids_stmt.group_by(HistoricalReportOrder.report_id).subquery()
        stmt=select(HistoricalReportOrder).join(latest_ids,HistoricalReportOrder.id==latest_ids.c.id)
        if not selected:
            recent=datetime.utcnow()-timedelta(hours=24)
            stmt=stmt.where(or_(HistoricalReportOrder.status.in_(['queued','processing']),HistoricalReportOrder.updated_at>=recent))
        rows=s.scalars(stmt.order_by(HistoricalReportOrder.id.desc())).all()
        include_financials=u.role in ('admin','supervisor')
        return {'items':[self.billing.historical_order_payload(row,include_financials) for row in rows]}

    def historical_report_settings(self,page:int=1,page_size:int=20,u=Depends(manager),s:Session=Depends(db)):
        result=self._historical_orders_page(s,page,page_size)
        result['price_per_minute']=float(self.billing.historical_report_price(s))
        result['extra_report_price_per_minute']=float(self.billing.extra_report_price(s))
        result['enabled']=historical_reports_enabled(s)
        result['reports_limit']=reports_limit(s)
        result['reports_count']=reports_count(s)
        result['reports_remaining']=max(0,result['reports_limit']-result['reports_count'])
        result['can_edit']=u.role=='admin'
        return result

    def historical_report_settings_save(self,p:dict,u=Depends(admin),s:Session=Depends(db)):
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

    def extra_report_resume(self,rid:int,u=Depends(manager),s:Session=Depends(db)):
        report=s.scalar(select(Report).where(Report.id==rid).with_for_update())
        if not report or report.system: raise HTTPException(404,'Отчёт не найден')
        if not report.paid_over_limit: raise HTTPException(422,'Этот отчёт входит в основной лимит и не требует возобновления')
        if report.active and report.billing_status=='active': return {'ok':True,'already_active':True,'queued_calls':0}
        start_id=max(1,int(report.billing_pause_call_id or 1)); reference_type=f'report:{int(report.id)}'
        charged_ids=set(int(value) for value in s.scalars(select(BillingTransaction.reference_id).where(
            BillingTransaction.reference_type==reference_type,BillingTransaction.kind=='extra_report_call_charge')).all())
        candidates=s.scalars(select(Call).where(Call.id>=start_id,Call.status=='processed',Call.transcript!='').order_by(Call.id)).all()
        pending=[call for call in candidates if int(call.id) not in charged_ids]
        required=self.billing.dependencies.money(sum((Decimal(max(0,int(call.duration or 0)))*self.billing.dependencies.money(report.price_per_minute)/Decimal(60) for call in pending),Decimal('0')))
        account=self.billing.dependencies.account(s,lock=True); available=self.billing.dependencies.money(account.balance)
        if required>available:
            raise HTTPException(409,f'Для возобновления и обработки пропущенных звонков требуется примерно {float(required):.2f} ₽, доступно {float(available):.2f} ₽')
        report.active=True; report.billing_status='active'; report.billing_error=''; report.billing_pause_call_id=start_id if pending else 0
        for call in pending: enqueue_report_classification(s,call)
        s.commit()
        return {'ok':True,'already_active':False,'queued_calls':len(pending),'estimated_cost':float(required),'balance':float(available)}

    def historical_report_status(self,rid:int,u=Depends(current_user),s:Session=Depends(db)):
        require_section(u,'reports'); report=s.get(Report,rid)
        if not report or report.system: raise HTTPException(404,'Отчёт не найден')
        order=s.scalar(select(HistoricalReportOrder).where(HistoricalReportOrder.report_id==rid).order_by(HistoricalReportOrder.created_at.desc(),HistoricalReportOrder.id.desc()).limit(1))
        if not order: raise HTTPException(404,'Для отчёта нет исторической обработки')
        return self.billing.historical_order_payload(order,u.role in ('admin','supervisor'))

    def report_detail(self,rid:int,group_id:int=0,date_from:str='',date_to:str='',topic:str='',emotion:str='',direction:str='',operator_ids:str='',target:str='',conversion:str='',criterion:str='',min_score:float=-1,max_score:float=-1,metadata_only:bool=False,u=Depends(current_user),s:Session=Depends(db)):
        require_section(u,'reports')
        r=s.get(Report,rid)
        if not r or r.system: raise HTTPException(404,'Отчёт не найден')
        order=s.scalar(select(HistoricalReportOrder).where(HistoricalReportOrder.report_id==rid).order_by(HistoricalReportOrder.created_at.desc(),HistoricalReportOrder.id.desc()).limit(1))
        result={'id':r.id,'name':r.name,'description':r.description,'system':False,'active':r.active,
                'report_type':r.report_type or 'live','monitor_new_calls':bool(r.monitor_new_calls),'created_at':msk_iso(r.created_at),
                **self.billing.extra_report_payload(s,r),
                'historical_order':self.billing.historical_order_payload(order,u.role in ('admin','supervisor')) if order else None,
                'default_period':{'date_from':order.date_from.isoformat(),'date_to':order.date_to.isoformat()} if order else None}
        if metadata_only:return result
        allowed_ids=report_filtered_query(s,group_id,date_from,date_to,topic,emotion,direction,operator_ids,target,conversion,criterion,min_score,max_score,u)
        ids=select(ReportCall.call_id).where(ReportCall.report_id==rid,ReportCall.call_id.in_(allowed_ids))
        report_total=s.scalar(select(func.count()).select_from(ids.subquery())) or 0
        analytics=_report_analytics(s,ids)
        total_all=s.scalar(select(func.count()).select_from(allowed_ids.subquery())) or 0
        analytics['share_of_all_calls_pct']=_pct(report_total,total_all); analytics['all_calls']=total_all
        # операторы внутри отчёта
        op_counts=dict(s.execute(select(Call.operator_id,func.count()).where(Call.id.in_(ids)).group_by(Call.operator_id)).all())
        ops={o.id:o.name for o in s.scalars(select(Operator)).all()}
        analytics['operators']=[{'id':oid,'name':ops.get(oid,'—'),'count':cnt,'pct':_pct(cnt,report_total)} for oid,cnt in sorted(op_counts.items(),key=lambda x:-x[1])]
        result.update({'count':report_total,'analytics':analytics}); return result

    def report_calls(self,rid:int,group_id:int=0,date_from:str='',date_to:str='',topic:str='',emotion:str='',direction:str='',operator_ids:str='',target:str='',conversion:str='',criterion:str='',min_score:float=-1,max_score:float=-1,page:int=0,page_size:int=20,u=Depends(current_user),s:Session=Depends(db)):
        require_section(u,'reports')
        report=s.get(Report,rid)
        if not report or report.system: raise HTTPException(404,'Отчёт не найден')
        stmt=select(Call,ReportCall).join(ReportCall,Call.id==ReportCall.call_id).where(ReportCall.report_id==rid).order_by(Call.started_at.desc())
        allowed=report_filtered_query(s,group_id,date_from,date_to,topic,emotion,direction,operator_ids,target,conversion,criterion,min_score,max_score,u); stmt=stmt.where(Call.id.in_(allowed))
        if page>0:
            total=s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
            ps=max(1,min(page_size,100)); pages=max(1,(total+ps-1)//ps); p=min(max(1,page),pages)
            rows=s.execute(stmt.offset((p-1)*ps).limit(ps)).all()
        else:
            rows=s.execute(stmt.limit(500)).all(); p=0; ps=page_size; pages=0; total=len(rows)
        ops={o.id:o.name for o in s.scalars(select(Operator)).all()}
        out=[{'id':c.id,'phone':display_phone(c.phone),'topic':normalize_topic(c.topic),'summary':c.summary,'custom_score':c.custom_score,'reason':rc.reason,'started_at':msk_iso(c.started_at),'operator_id':c.operator_id,'operator':ops.get(c.operator_id,'—'),'direction':c.direction,'duration':c.duration} for c,rc in rows]
        if page<=0: return out
        return {'items':out,'page':p,'page_size':ps,'pages':pages,'total':total}

    def report_del(self,rid:int,u=Depends(manager),s:Session=Depends(db)):
        r=s.scalar(select(Report).where(Report.id==rid).with_for_update())
        if not r or r.system: raise HTTPException(404,'Отчёт не найден')
        orders=s.scalars(select(HistoricalReportOrder).where(HistoricalReportOrder.report_id==rid).order_by(
            HistoricalReportOrder.id).with_for_update()).all()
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
        if order_ids:
            s.query(HistoricalReportOrderCall).filter(HistoricalReportOrderCall.order_id.in_(order_ids)).delete(synchronize_session=False)
        s.query(ReportCall).filter(ReportCall.report_id==rid).delete(synchronize_session=False)
        s.delete(r); s.commit()
        return {'ok':True,'cancelled':cancelled,'refunded_amount':float(self.billing.dependencies.money(refunded)),
                'balance_after':float(balance_after) if balance_after is not None else None}

    def _historical_orders_page(self,s:Session,page:int=1,page_size:int=20):
        page=max(1,page); page_size=max(10,min(page_size,100)); total=s.scalar(select(func.count(HistoricalReportOrder.id))) or 0
        rows=s.scalars(select(HistoricalReportOrder).order_by(HistoricalReportOrder.created_at.desc(),HistoricalReportOrder.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
        return {'items':[self.billing.historical_order_payload(row,True) for row in rows],'page':page,'page_size':page_size,'total':total,'pages':max(1,(total+page_size-1)//page_size)}
