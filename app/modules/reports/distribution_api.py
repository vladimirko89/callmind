"""Scoped distribution reads and manager-only controls."""
import hashlib
import json
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.database import db
from app.core.values import msk_iso, display_phone
from app.modules.identity.auth import current_user, manager
from app.modules.identity.access import require_section, ensure_call_access
from app.modules.calls.models import Call
from app.modules.calls.queries import moscow_sql_timestamp
from app.modules.operators.models import Operator
from app.modules.analytics.queries import report_filtered_query
from .models import Report, DistributionResult, DistributionMatch
from . import distribution as d


def create_live(service,s,u,p):
    cfg=d.definition(p);name=str(p.get('name') or '').strip();description=str(p.get('description') or '').strip()
    if not name or len(name)>160 or len(description)>4000:raise HTTPException(422,'Укажите название до 160 символов и описание до 4000 символов')
    key=service.billing.dependencies.validate_idempotency(str(p.get('idempotency_key') or ''))
    digest=hashlib.sha256(json.dumps({'name':name,'description':description,'distribution':cfg},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    if s.get_bind().dialect.name=='postgresql':
        from sqlalchemy import text
        s.execute(text('SELECT pg_advisory_xact_lock(1129332)'))
    existing=service.queries.report_by_creation_key(s,key)
    if existing:
        if existing.creation_hash!=digest:raise HTTPException(409,'Ключ создания уже использован с другими условиями')
        return {'id':existing.id,'replayed':True}
    d.require_capacity(s)
    report=Report(name=name,description=description or 'Распределение по категориям',system=False,report_type='live',active=True,monitor_new_calls=True,
        creation_key=key,creation_hash=digest,created_by_user_id=u.id,**d.attributes(s,cfg))
    s.add(report);s.commit()
    return {'id':report.id,'replayed':False,'queued_calls':0}


def load_report(s,rid,lock=False):
    q=select(Report).where(Report.id==rid,Report.kind=='distribution')
    report=s.scalar(q.with_for_update() if lock else q)
    if not report:raise HTTPException(404,'Отчёт распределения не найден')
    return report


def router(service):
    api=APIRouter()

    @api.get('/api/reports/{rid}/distribution')
    def detail(rid:int,group_id:int=0,date_from:str='',date_to:str='',operator_ids:str='',direction:str='',topic:str='',
               emotion:str='',target:str='',conversion:str='',criterion:str='',min_score:float=-1,max_score:float=-1,
               phone:str='',min_duration:int=Query(0,ge=0),max_duration:int=Query(0,ge=0),category:str='',state:str='',
               page:int=Query(1,ge=1),page_size:int=Query(25,ge=1,le=100),u=Depends(current_user),s:Session=Depends(db)):
        require_section(u,'reports');report=load_report(s,rid);cfg=d.config(report)
        keys={c['key'] for c in cfg['categories']}
        if category and category not in keys:raise HTTPException(422,'Неизвестная категория')
        if state and state not in d.STATUS_LABELS:raise HTTPException(422,'Неизвестный результат распределения')
        if direction not in ('','incoming','outgoing'):raise HTTPException(422,'Неизвестное направление')
        allowed=report_filtered_query(s,group_id,date_from,date_to,topic,emotion,direction,operator_ids,target,conversion,criterion,min_score,max_score,u)
        base=select(DistributionResult.id).join(Call,Call.id==DistributionResult.call_id).where(DistributionResult.report_id==rid,Call.id.in_(allowed))
        if phone:base=base.where(Call.phone.contains(phone[:60],autoescape=True))
        if min_duration:base=base.where(Call.duration>=min_duration)
        if max_duration:base=base.where(Call.duration<=max_duration)
        if state:base=base.where(DistributionResult.status==state)
        status_counts=dict(s.execute(select(DistributionResult.status,func.count()).where(DistributionResult.id.in_(base)).group_by(DistributionResult.status)).all())
        checked=sum(v for k,v in status_counts.items() if k!='error')
        counts=dict(s.execute(select(DistributionMatch.category_key,func.count()).where(DistributionMatch.result_id.in_(base)).group_by(DistributionMatch.category_key)).all())
        categories=[{**c,'count':counts.get(c['key'],0),'pct':round(100*counts.get(c['key'],0)/checked,1) if checked else 0} for c in cfg['categories']]
        selected=base
        if category:selected=selected.where(DistributionResult.id.in_(select(DistributionMatch.result_id).where(DistributionMatch.category_key==category)))
        total=int(s.scalar(select(func.count()).select_from(selected.subquery())) or 0);pages=max(1,(total+page_size-1)//page_size);page=min(page,pages)
        rows=s.execute(select(DistributionResult,Call).join(Call,Call.id==DistributionResult.call_id).where(DistributionResult.id.in_(selected)).order_by(Call.started_at.desc(),Call.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
        names=dict(s.execute(select(Operator.id,Operator.name)).all())
        items=[{'id':c.id,'phone':display_phone(c.phone),'operator':names.get(c.operator_id,'Без оператора'),'operator_id':c.operator_id,
                'started_at':msk_iso(c.started_at),'duration':c.duration,'summary':c.summary,'status':r.status,'manual':r.manual,
                'result':json.loads(r.payload_json),'original':json.loads(r.original_json) if u.role in ('admin','supervisor') else None,
                'audit':json.loads(r.audit_json) if u.role in ('admin','supervisor') else []} for r,c in rows]
        day=func.date(moscow_sql_timestamp(s,Call.started_at))
        daily=s.execute(select(day,DistributionMatch.category_key,func.count()).select_from(DistributionResult).join(Call,Call.id==DistributionResult.call_id).join(DistributionMatch,DistributionMatch.result_id==DistributionResult.id).where(DistributionResult.id.in_(base)).group_by(day,DistributionMatch.category_key).order_by(day)).all()
        operators=s.execute(select(Call.operator_id,DistributionMatch.category_key,func.count()).select_from(DistributionResult).join(Call,Call.id==DistributionResult.call_id).join(DistributionMatch,DistributionMatch.result_id==DistributionResult.id).where(DistributionResult.id.in_(base)).group_by(Call.operator_id,DistributionMatch.category_key)).all()
        order=service.queries.latest_order(s,rid)
        return {'id':rid,'name':report.name,'description':report.description,'kind':'distribution','report_type':report.report_type,
                'monitor_new_calls':report.monitor_new_calls,'mode':cfg['mode'],'categories':categories,'states':status_counts,'checked':checked,
                'total':total,'page':page,'pages':pages,'page_size':page_size,'items':items,
                'timeline':[{'day':str(day),'key':key,'count':n} for day,key,n in daily],
                'operators':[{'operator_id':oid,'name':names.get(oid,'Без оператора'),'key':key,'count':n} for oid,key,n in operators],
                'order':service.billing.historical_order_payload(order,True) if order and u.role in ('admin','supervisor') else None,
                'active_slots':d.live_count(s) if u.role in ('admin','supervisor') else None}

    @api.post('/api/reports/{rid}/distribution/monitor')
    def monitor(rid:int,p:dict,u=Depends(manager),s:Session=Depends(db)):
        enabled=p.get('enabled')
        if type(enabled) is not bool:raise HTTPException(422,'Укажите состояние мониторинга')
        # Same global lock as creation: concurrent resumes cannot exceed three.
        if s.get_bind().dialect.name=='postgresql':
            from sqlalchemy import text
            s.execute(text('SELECT pg_advisory_xact_lock(1129332)'))
        report=load_report(s,rid,True)
        if enabled and not report.monitor_new_calls:
            d.require_capacity(s);report.monitor_after_call_id=service.queries.last_call_id(s)
        report.monitor_new_calls=enabled;report.active=True;s.commit()
        return {'ok':True,'monitor_new_calls':enabled}

    @api.post('/api/reports/{rid}/distribution/stop-history')
    def stop_history(rid:int,u=Depends(manager),s:Session=Depends(db)):
        load_report(s,rid);order=service.queries.latest_order(s,rid)
        if not order:raise HTTPException(404,'Историческая обработка не найдена')
        if order.status in ('queued','processing'):
            service.billing._refund_historical_order(s,order,'Обработка остановлена пользователем')
            order.status='cancelled';order.finished_at=datetime.utcnow();s.commit()
        return service.billing.historical_order_payload(order,True)

    @api.post('/api/reports/{rid}/distribution/calls/{cid}')
    def correct(rid:int,cid:int,p:dict,u=Depends(manager),s:Session=Depends(db)):
        report=load_report(s,rid,True);call=s.get(Call,cid)
        if not call:raise HTTPException(404,'Звонок не найден')
        ensure_call_access(s,u,call)
        existing=s.scalar(select(DistributionResult).where(DistributionResult.report_id==rid,DistributionResult.call_id==cid))
        if not existing:raise HTTPException(404,'Результат не найден')
        cfg=d.config(report);keys=p.get('categories',[]);reason=str(p.get('reason') or '').strip()
        if not isinstance(keys,list) or any(type(k) is not str for k in keys) or len(set(keys))!=len(keys):raise HTTPException(422,'Некорректные категории')
        if not set(keys)<={c['key'] for c in cfg['categories']} or cfg['mode']=='single' and len(keys)>1:raise HTTPException(422,'Нельзя назначить выбранные категории')
        if not reason or len(reason)>1000:raise HTTPException(422,'Укажите основание исправления до 1000 символов')
        status='assigned' if keys else p.get('status','unmatched')
        if status not in ('assigned','unmatched','uncertain','ambiguous') or status=='assigned' and not keys:raise HTTPException(422,'Некорректный результат')
        value={'status':status,'matches':[{'key':k,'reason':reason,'evidence':''} for k in keys],'manual_reason':reason}
        d.persist(s,report,call,value,manual=True,actor=u);s.commit();return {'ok':True}

    return api
