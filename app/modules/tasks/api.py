"""Task HTTP API; group lookup is supplied by the composition root."""
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func, case
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.database import db
from app.core.values import clean_phone, display_phone, msk_iso
from app.modules.calls.models import Call
from app.modules.identity.models import User
from app.modules.operators.models import Operator, MangoGroup
from app.modules.identity.auth import current_user
from app.modules.identity.access import (
    require_section, user_permissions, user_operator_ids, ensure_call_access, ensure_task_access,
)
from app.modules.settings.service import require_feature
from .models import Task, TaskStatusHistory
from .constants import TASK_STATUSES, TASK_PRIMARY_STATUSES, TASK_STATE_STATUSES, TASK_FINAL_STATUSES
from .service import (
    canonical_task_status, task_state, change_task_status, tasks_enabled,
    _find_open_task, _update_open_task_context, _ensure_task_can_reopen,
)

def _task_ids(p):
    raw=p.get('ids',[]) if isinstance(p,dict) else []
    if not isinstance(raw,list) or len(raw)>1000: raise HTTPException(422,'Неверный список задач')
    try: return list(dict.fromkeys(int(x) for x in raw if int(x)>0))
    except (TypeError,ValueError): raise HTTPException(422,'Неверный список задач')

def create_router(*, group_operator_ids):
    router = APIRouter()

    @router.get('/api/calls/{cid}/auto-task')
    def call_auto_task(cid:int,u=Depends(current_user),s:Session=Depends(db)):
        require_section(u,'calls')
        call=s.get(Call,cid)
        if not call: raise HTTPException(404,'Разговор не найден')
        ensure_call_access(s,u,call)
        if not tasks_enabled(s) or (u.role=='analyst' and not user_permissions(u)['sections'].get('tasks',False)):
            return None
        task_id=s.scalar(select(TaskStatusHistory.task_id).where(
            TaskStatusHistory.source=='ai_created',TaskStatusHistory.related_call_id==cid
        ).order_by(TaskStatusHistory.id.desc()).limit(1))
        task=s.get(Task,task_id) if task_id else None
        if not task or not task.auto_created: return None
        allowed=user_operator_ids(u)
        if allowed and task.operator_id not in allowed: return None
        operator=s.get(Operator,task.operator_id) if task.operator_id else None
        source_call=s.get(Call,task.call_id) if task.call_id else None
        completed_call=s.get(Call,task.completed_by_call_id) if task.completed_by_call_id else None
        changed_by=s.get(User,task.status_changed_by_user_id) if task.status_changed_by_user_id else None
        confirmed_by=s.get(User,task.confirmed_by_user_id) if task.confirmed_by_user_id else None
        now_utc=datetime.utcnow(); age_seconds=max(0,int((now_utc-(task.created_at or now_utc)).total_seconds()))
        grouped_state=task_state(task.status); grouped_view='active' if grouped_state=='action' else grouped_state
        closure_labels={'contact_occurred':'Состоялся последующий контакт','analyst_completed':'Закрыта аналитиком','manager_completed':'Закрыта руководителем','cancelled':'Неактуальна','merged_duplicate':'Объединена с другой задачей','completed':'Выполнена'}
        return {'id':task.id,'call_id':task.call_id,'origin_call_id':cid,'call_started_at':msk_iso(source_call.started_at) if source_call else None,
                'phone':display_phone(task.phone_normalized or task.phone),'operator':operator.name if operator else '—','operator_id':task.operator_id,
                'title':task.title,'description':task.description,'evidence':task.evidence or '','due_at':None,'status':canonical_task_status(task.status),
                'view':grouped_view,'state':grouped_state,'auto_created':True,'created_at':msk_iso(task.created_at),'updated_at':msk_iso(task.updated_at),
                'age_seconds':age_seconds,'age_days':age_seconds//86400,'overdue':False,'analyst_comment':task.analyst_comment,
                'status_changed_by':changed_by.name if changed_by else '','confirmed_by':confirmed_by.name if confirmed_by else '',
                'confirmed_at':msk_iso(task.confirmed_at),'completed_at':msk_iso(task.completed_at),'completed_by_call_id':task.completed_by_call_id,
                'completed_by_call_started_at':msk_iso(completed_call.started_at) if completed_call else None,'completion_source':task.completion_source,
                'closure_reason':task.closure_reason or '','closure_label':closure_labels.get(task.closure_reason or '','')}

    @router.get('/api/tasks')
    def tasks(status:str='',view:str='',state:str='',group_id:int=0,operator:int=0,date_from:str='',date_to:str='',q:str='',overdue:str='',auto_created:str='',age:str='',page:int=0,page_size:int=25,u=Depends(current_user),s:Session=Depends(db)):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        filters=[]; now_utc=datetime.utcnow()
        if operator: filters.append(Task.operator_id==operator)
        if auto_created in ('true','false'): filters.append(Task.auto_created==(auto_created=='true'))
        if q:
            needle=f'%{q}%'
            filters.append((Task.title.ilike(needle))|(Task.description.ilike(needle))|(Task.evidence.ilike(needle))|(Task.phone.ilike(needle)))
        age_bounds={'0_1':(0,1),'today':(0,1),'1_3':(1,3),'3_7':(3,7),'7_plus':(7,None)}
        if age:
            if age not in age_bounds: raise HTTPException(422,'Неверный возраст задачи')
            minimum,maximum=age_bounds[age]
            if minimum: filters.append(Task.created_at<=now_utc-timedelta(days=minimum))
            if maximum is not None: filters.append(Task.created_at>now_utc-timedelta(days=maximum))
        if (s.scalar(select(func.count(MangoGroup.id))) or 0): filters.append(Task.operator_id.in_(group_operator_ids(s,group_id)))
        allowed=user_operator_ids(u)
        if allowed: filters.append(Task.operator_id.in_(allowed))

        count_rows=s.execute(select(Task.status,func.count(Task.id)).where(*filters).group_by(Task.status)).all()
        state_counts={'action':0,'review':0,'closed':0}
        for raw_status,count in count_rows: state_counts[task_state(raw_status)]+=int(count or 0)

        requested_view=(view or state or '').strip().lower()
        view_to_state={'active':'action','action':'action','review':'review','closed':'closed'}
        if requested_view:
            if requested_view not in view_to_state: raise HTTPException(422,'Неверное состояние задачи')
            filters.append(Task.status.in_(TASK_STATE_STATUSES[view_to_state[requested_view]]))
        elif status:
            status=canonical_task_status(status)
            if status not in TASK_STATUSES: raise HTTPException(422,'Неверный статус задачи')
            filters.append(Task.status.in_(TASK_PRIMARY_STATUSES) if status=='active' else Task.status==status)

        priority=case((Task.status.in_(TASK_STATE_STATUSES['review']),0),(Task.status.in_(TASK_PRIMARY_STATUSES),1),else_=2)
        closed_only=requested_view=='closed' or (not requested_view and status in TASK_FINAL_STATUSES)
        open_only=requested_view in ('active','action','review') or (not requested_view and bool(status) and status not in TASK_FINAL_STATUSES)
        if closed_only: ordering=(Task.updated_at.desc(),Task.id.desc())
        elif open_only: ordering=(Task.created_at.desc(),Task.id.desc())
        else: ordering=(priority,Task.created_at.desc(),Task.id.desc())
        stmt=select(Task).where(*filters).order_by(*ordering)
        if page>0:
            page_size=max(1,min(page_size,100))
            total=s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
            pages=max(1,(total+page_size-1)//page_size)
            page=min(max(1,page),pages)
            rows=s.scalars(stmt.offset((page-1)*page_size).limit(page_size)).all()
        else:
            rows=s.scalars(stmt).all()
        ops={o.id:o.name for o in s.scalars(select(Operator)).all()}
        call_ids={x for t in rows for x in (t.call_id,t.completed_by_call_id) if x}
        call_dates={cid:started for cid,started in s.execute(select(Call.id,Call.started_at).where(Call.id.in_(call_ids))).all()} if call_ids else {}
        user_ids={x for t in rows for x in (t.status_changed_by_user_id,t.confirmed_by_user_id) if x}
        user_names={uid:name for uid,name in s.execute(select(User.id,User.name).where(User.id.in_(user_ids))).all()} if user_ids else {}
        closure_labels={'contact_occurred':'Состоялся последующий контакт','analyst_completed':'Закрыта аналитиком','manager_completed':'Закрыта руководителем','cancelled':'Неактуальна','merged_duplicate':'Объединена с другой задачей','completed':'Выполнена'}
        items=[]
        for t in rows:
            age_seconds=max(0,int((now_utc-(t.created_at or now_utc)).total_seconds()))
            grouped_state=task_state(t.status); grouped_view='active' if grouped_state=='action' else grouped_state
            items.append({'id':t.id,'call_id':t.call_id,'call_started_at':msk_iso(call_dates.get(t.call_id)),'phone':display_phone(t.phone_normalized or t.phone),'operator':ops.get(t.operator_id,'—'),'operator_id':t.operator_id,'title':t.title,'description':t.description,'evidence':t.evidence or '','due_at':None,'status':canonical_task_status(t.status),'view':grouped_view,'state':grouped_state,'auto_created':t.auto_created,'created_at':msk_iso(t.created_at),'updated_at':msk_iso(t.updated_at),'age_seconds':age_seconds,'age_days':age_seconds//86400,'overdue':False,'analyst_comment':t.analyst_comment,'status_changed_by':user_names.get(t.status_changed_by_user_id,''),'confirmed_by':user_names.get(t.confirmed_by_user_id,''),'confirmed_at':msk_iso(t.confirmed_at),'completed_at':msk_iso(t.completed_at),'completed_by_call_id':t.completed_by_call_id,'completed_by_call_started_at':msk_iso(call_dates.get(t.completed_by_call_id)),'completion_source':t.completion_source,'closure_reason':t.closure_reason or '','closure_label':closure_labels.get(t.closure_reason or '','')})
        if page<=0: return items
        view_counts={'active':state_counts['action'],'review':state_counts['review'],'closed':state_counts['closed']}
        return {'items':items,'page':page,'page_size':page_size,'total':total,'pages':pages,'view_counts':view_counts,'state_counts':state_counts,'pending_confirmation_count':state_counts['review']}

    @router.post('/api/tasks')
    def task_add(p:dict,u=Depends(current_user),s:Session=Depends(db)):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        if u.role=='analyst' and not user_permissions(u)['manage_tasks']: raise HTTPException(403,'Изменение задач отключено')
        try: call_id=int(p.get('call_id') or 0); requested_operator_id=int(p.get('operator_id') or 0)
        except (TypeError,ValueError): raise HTTPException(422,'Неверный разговор или сотрудник')
        call=None
        if call_id:
            call=s.get(Call,call_id)
            if not call: raise HTTPException(404,'Исходный разговор не найден')
            ensure_call_access(s,u,call)
        operator_id=(call.operator_id if call else requested_operator_id) or 0
        if not operator_id: raise HTTPException(422,'Выберите сотрудника')
        if not s.get(Operator,operator_id): raise HTTPException(422,'Сотрудник не найден')
        allowed=user_operator_ids(u)
        if allowed and operator_id not in allowed: raise HTTPException(403,'Нет доступа к этому оператору')
        normalized=clean_phone((call.phone if call else '') or p.get('phone',''))
        if not normalized: raise HTTPException(422,'Укажите корректный номер клиента')
        description=str(p.get('description') or 'Связаться с клиентом').strip()[:5000]
        evidence=str(p.get('evidence') or '').strip()[:5000]
        title=str(p.get('title') or 'Связаться с клиентом').strip()[:200]
        existing=_find_open_task(s,normalized)
        if existing:
            ensure_task_access(u,existing)
            existing.title=title
            _update_open_task_context(s,existing,normalized,operator_id=operator_id,call_id=call.id if call else None,description=description,evidence=evidence,source='duplicate_updated',actor=u)
            s.commit(); return {'id':existing.id,'existing':True}
        t=Task(call_id=call.id if call else None,phone=normalized,phone_normalized=normalized,operator_id=operator_id,title=title,description=description,evidence=evidence,due_at=None,status='active',auto_created=False)
        s.add(t)
        try:
            s.flush()
            s.add(TaskStatusHistory(task_id=t.id,user_id=getattr(u,'id',None),actor_name=getattr(u,'name',None) or getattr(u,'role','Пользователь'),from_status='',to_status=t.status,source='manual_created',comment=description[:2000],related_call_id=call.id if call else None))
            s.commit(); return {'id':t.id,'existing':False}
        except IntegrityError:
            s.rollback(); existing=_find_open_task(s,normalized)
            if not existing: raise
            ensure_task_access(u,existing)
            _update_open_task_context(s,existing,normalized,operator_id=operator_id,call_id=call.id if call else None,description=description,evidence=evidence,source='duplicate_updated',actor=u)
            s.commit(); return {'id':existing.id,'existing':True}

    @router.patch('/api/tasks/bulk')
    def tasks_bulk_patch(p:dict,u=Depends(current_user),s:Session=Depends(db)):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        if u.role=='analyst' and not user_permissions(u)['manage_tasks']: raise HTTPException(403,'Изменение задач отключено')
        ids=_task_ids(p); status=canonical_task_status(p.get('status',''))
        if not ids: raise HTTPException(422,'Не выбраны задачи')
        if status not in TASK_STATUSES: raise HTTPException(422,'Неверный статус задачи')
        if u.role=='analyst' and status!='active': raise HTTPException(403,'Аналитик может массово вернуть задачи только в активные')
        rows=s.scalars(select(Task).where(Task.id.in_(ids))).all()
        for t in rows: ensure_task_access(u,t)
        if u.role=='analyst' and any(t.status in TASK_FINAL_STATUSES for t in rows): raise HTTPException(403,'Завершённые задачи может повторно открыть только руководитель')
        for t in rows:
            if status=='active': _ensure_task_can_reopen(s,t)
            source='analyst' if u.role=='analyst' else 'manager'
            reason='manager_completed' if status=='done' else ('cancelled' if status=='cancelled' else '')
            change_task_status(s,t,status,actor=u,comment=str(p.get('comment') or ''),source=source,closure_reason=reason)
        s.commit(); return {'ok':True,'updated':len(rows)}

    @router.delete('/api/tasks/bulk')
    def tasks_bulk_delete(p:dict,u=Depends(current_user),s:Session=Depends(db)):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        if u.role!='admin': raise HTTPException(403,'Удалять задачи может только администратор')
        ids=_task_ids(p)
        if not ids: raise HTTPException(422,'Не выбраны задачи')
        rows=s.scalars(select(Task).where(Task.id.in_(ids))).all()
        for t in rows: ensure_task_access(u,t)
        for t in rows: s.delete(t)
        s.commit(); return {'ok':True,'deleted':len(rows)}

    @router.patch('/api/tasks/{tid}')
    def task_patch(tid:int,p:dict,u=Depends(current_user),s:Session=Depends(db)):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        if u.role=='analyst' and not user_permissions(u)['manage_tasks']: raise HTTPException(403,'Изменение задач отключено')
        t=s.get(Task,tid)
        if not t: raise HTTPException(404)
        ensure_task_access(u,t)
        if 'status' in p: p={**p,'status':canonical_task_status(p['status'])}
        if 'status' in p and p['status'] not in TASK_STATUSES: raise HTTPException(422,'Неверный статус задачи')
        comment=str(p.get('comment') or '').strip()
        if u.role=='analyst':
            if t.status in TASK_FINAL_STATUSES: raise HTTPException(403,'Завершённую задачу может повторно открыть только руководитель')
            forbidden=set(p)-{'status','comment'}
            if forbidden: raise HTTPException(403,'Аналитик может изменять только состояние задачи')
            requested=str(p.get('status') or '')
            if requested in ('done','pending_confirmation'):
                change_task_status(s,t,'done',actor=u,comment=comment,source='analyst_completed',closure_reason='analyst_completed')
            elif requested in ('cancelled','cancel_requested'):
                if not comment: raise HTTPException(422,'Укажите причину отмены')
                change_task_status(s,t,'cancel_requested',actor=u,comment=comment,source='analyst_cancel_request')
            elif requested=='active':
                change_task_status(s,t,'active',actor=u,comment=comment,source='analyst')
            else: raise HTTPException(403,'Такое изменение статуса аналитику недоступно')
            s.commit(); return {'ok':True,'status':t.status}
        for k in ['title','description','evidence']:
            if k in p: setattr(t,k,p[k]); t.updated_at=datetime.utcnow()
        if 'status' in p:
            requested=str(p['status']); source='supervisor_confirmed' if requested in TASK_FINAL_STATUSES else 'manager'
            if requested=='active': _ensure_task_can_reopen(s,t)
            reason='manager_completed' if requested=='done' else ('cancelled' if requested=='cancelled' else '')
            change_task_status(s,t,requested,actor=u,comment=comment,source=source,closure_reason=reason)
        s.commit(); return {'ok':True,'status':t.status}

    @router.delete('/api/tasks/{tid}')
    def task_delete(tid:int,u=Depends(current_user),s:Session=Depends(db)):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        if u.role!='admin': raise HTTPException(403,'Удалять задачи может только администратор')
        t=s.get(Task,tid)
        if not t: raise HTTPException(404)
        ensure_task_access(u,t)
        s.delete(t); s.commit(); return {'ok':True}

    @router.get('/api/tasks/{tid}/history')
    def task_history(tid:int,u=Depends(current_user),s:Session=Depends(db)):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks'); task=s.get(Task,tid)
        if not task: raise HTTPException(404,'Задача не найдена')
        ensure_task_access(u,task)
        rows=s.scalars(select(TaskStatusHistory).where(TaskStatusHistory.task_id==tid).order_by(TaskStatusHistory.created_at.desc(),TaskStatusHistory.id.desc())).all()
        return [{'id':row.id,'actor':row.actor_name,'from_status':row.from_status,'to_status':row.to_status,'source':row.source,'comment':row.comment,'related_call_id':row.related_call_id,'created_at':msk_iso(row.created_at)} for row in rows]

    return router
