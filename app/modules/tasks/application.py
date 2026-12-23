"""Task use cases: access checks, transitions and original transaction boundaries."""
from datetime import datetime
from typing import Callable, Iterable
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.core.values import clean_phone
from app.modules.identity.access import (
    require_section, user_permissions, user_operator_ids, ensure_call_access, ensure_task_access,
)
from app.modules.settings.service import require_feature
from .models import Task, TaskStatusHistory
from .constants import TASK_STATUSES, TASK_FINAL_STATUSES
from .service import (
    canonical_task_status, change_task_status, tasks_enabled,
    _find_open_task, _update_open_task_context, _ensure_task_can_reopen,
)
from .queries import TaskQueries, TaskQueryError
from .payloads import auto_task_payload, task_list_payload, task_history_payload


def parse_task_ids(p):
    raw=p.get('ids',[]) if isinstance(p,dict) else []
    if not isinstance(raw,list) or len(raw)>1000: raise HTTPException(422,'Неверный список задач')
    try: return list(dict.fromkeys(int(x) for x in raw if int(x)>0))
    except (TypeError,ValueError): raise HTTPException(422,'Неверный список задач')


class TaskApplication:
    def __init__(self, *, group_operator_ids: Callable[[Session, int], Iterable[int]]):
        self.queries = TaskQueries(group_operator_ids)

    def call_auto_task(self,cid:int,u=None,s:Session=None):
        require_section(u,'calls')
        call=self.queries.call(s,cid)
        if not call: raise HTTPException(404,'Разговор не найден')
        ensure_call_access(s,u,call)
        if not tasks_enabled(s) or (u.role=='analyst' and not user_permissions(u)['sections'].get('tasks',False)):
            return None
        task=self.queries.latest_auto_task(s,cid)
        if not task or not task.auto_created: return None
        allowed=user_operator_ids(u)
        if allowed and task.operator_id not in allowed: return None
        operator=self.queries.operator(s,task.operator_id) if task.operator_id else None
        source_call=self.queries.call(s,task.call_id) if task.call_id else None
        completed_call=self.queries.call(s,task.completed_by_call_id) if task.completed_by_call_id else None
        changed_by=self.queries.user(s,task.status_changed_by_user_id) if task.status_changed_by_user_id else None
        confirmed_by=self.queries.user(s,task.confirmed_by_user_id) if task.confirmed_by_user_id else None
        return auto_task_payload(task,cid,operator,source_call,completed_call,changed_by,confirmed_by,datetime.utcnow())

    def tasks(self,status:str='',view:str='',state:str='',group_id:int=0,operator:int=0,date_from:str='',date_to:str='',q:str='',overdue:str='',auto_created:str='',age:str='',page:int=0,page_size:int=25,u=None,s:Session=None):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        # date_from/date_to/overdue remain accepted and ignored, as in the existing API.
        try:
            result=self.queries.list(s,operator_ids=user_operator_ids(u),status=status,view=view,state=state,
                group_id=group_id,operator=operator,q=q,auto_created=auto_created,age=age,page=page,page_size=page_size)
        except TaskQueryError as exc:
            raise HTTPException(422,str(exc)) from exc
        return task_list_payload(result)

    def task_add(self,p:dict,u=None,s:Session=None):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        if u.role=='analyst' and not user_permissions(u)['manage_tasks']: raise HTTPException(403,'Изменение задач отключено')
        try: call_id=int(p.get('call_id') or 0); requested_operator_id=int(p.get('operator_id') or 0)
        except (TypeError,ValueError): raise HTTPException(422,'Неверный разговор или сотрудник')
        call=None
        if call_id:
            call=self.queries.call(s,call_id)
            if not call: raise HTTPException(404,'Исходный разговор не найден')
            ensure_call_access(s,u,call)
        operator_id=(call.operator_id if call else requested_operator_id) or 0
        if not operator_id: raise HTTPException(422,'Выберите сотрудника')
        if not self.queries.operator(s,operator_id): raise HTTPException(422,'Сотрудник не найден')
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

    def tasks_bulk_patch(self,p:dict,u=None,s:Session=None):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        if u.role=='analyst' and not user_permissions(u)['manage_tasks']: raise HTTPException(403,'Изменение задач отключено')
        ids=parse_task_ids(p); status=canonical_task_status(p.get('status',''))
        if not ids: raise HTTPException(422,'Не выбраны задачи')
        if status not in TASK_STATUSES: raise HTTPException(422,'Неверный статус задачи')
        if u.role=='analyst' and status!='active': raise HTTPException(403,'Аналитик может массово вернуть задачи только в активные')
        rows=self.queries.by_ids(s,ids)
        for t in rows: ensure_task_access(u,t)
        if u.role=='analyst' and any(t.status in TASK_FINAL_STATUSES for t in rows): raise HTTPException(403,'Завершённые задачи может повторно открыть только руководитель')
        for t in rows:
            if status=='active': _ensure_task_can_reopen(s,t)
            source='analyst' if u.role=='analyst' else 'manager'
            reason='manager_completed' if status=='done' else ('cancelled' if status=='cancelled' else '')
            change_task_status(s,t,status,actor=u,comment=str(p.get('comment') or ''),source=source,closure_reason=reason)
        s.commit(); return {'ok':True,'updated':len(rows)}

    def tasks_bulk_delete(self,p:dict,u=None,s:Session=None):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        if u.role!='admin': raise HTTPException(403,'Удалять задачи может только администратор')
        ids=parse_task_ids(p)
        if not ids: raise HTTPException(422,'Не выбраны задачи')
        rows=self.queries.by_ids(s,ids)
        for t in rows: ensure_task_access(u,t)
        for t in rows: s.delete(t)
        s.commit(); return {'ok':True,'deleted':len(rows)}

    def task_patch(self,tid:int,p:dict,u=None,s:Session=None):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        if u.role=='analyst' and not user_permissions(u)['manage_tasks']: raise HTTPException(403,'Изменение задач отключено')
        t=self.queries.task(s,tid)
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

    def task_delete(self,tid:int,u=None,s:Session=None):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks')
        if u.role!='admin': raise HTTPException(403,'Удалять задачи может только администратор')
        t=self.queries.task(s,tid)
        if not t: raise HTTPException(404)
        ensure_task_access(u,t)
        s.delete(t); s.commit(); return {'ok':True}

    def task_history(self,tid:int,u=None,s:Session=None):
        require_feature(s,'tasks_enabled','Раздел «Задачи»')
        require_section(u,'tasks'); task=self.queries.task(s,tid)
        if not task: raise HTTPException(404,'Задача не найдена')
        ensure_task_access(u,task)
        rows=self.queries.history(s,tid)
        return task_history_payload(rows)
