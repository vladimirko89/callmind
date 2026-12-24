"""Task read queries and presentation context; no transaction commits or HTTP handlers."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Iterable
from sqlalchemy import select, func, case
from sqlalchemy.orm import Session
from app.modules.calls.models import Call
from app.modules.identity.models import User
from app.modules.operators.models import Operator, MangoGroup
from .models import Task, TaskStatusHistory
from .constants import TASK_STATUSES, TASK_PRIMARY_STATUSES, TASK_STATE_STATUSES, TASK_FINAL_STATUSES
from .service import canonical_task_status, task_state


class TaskQueryError(ValueError):
    """Invalid task filter, translated to the existing HTTP response by the application."""


@dataclass
class TaskPage:
    rows: list[Task]
    now_utc: datetime
    page: int
    page_size: int
    total: int
    pages: int
    state_counts: dict[str, int]
    ops: dict[int, str]
    call_dates: dict[int, datetime]
    user_names: dict[int, str]


class TaskQueries:
    def __init__(self, group_operator_ids: Callable[[Session, int], Iterable[int]]):
        self.group_operator_ids = group_operator_ids

    def call(self, s: Session, cid: int):
        return s.get(Call, cid)

    def task(self, s: Session, tid: int):
        return s.get(Task, tid)

    def operator(self, s: Session, oid: int):
        return s.get(Operator, oid)

    def user(self, s: Session, uid: int):
        return s.get(User, uid)

    def latest_auto_task(self, s: Session, cid: int):
        task_id=s.scalar(select(TaskStatusHistory.task_id).where(
            TaskStatusHistory.source=='ai_created',TaskStatusHistory.related_call_id==cid
        ).order_by(TaskStatusHistory.id.desc()).limit(1))
        return s.get(Task,task_id) if task_id else None

    def by_ids(self, s: Session, ids: list[int]):
        return s.scalars(select(Task).where(Task.id.in_(ids))).all()

    def history(self, s: Session, tid: int):
        return s.scalars(select(TaskStatusHistory).where(TaskStatusHistory.task_id==tid).order_by(TaskStatusHistory.created_at.desc(),TaskStatusHistory.id.desc())).all()

    def list(self, s: Session, *, operator_ids, status='',view='',state='',group_id=0,operator=0,q='',auto_created='',age='',page=0,page_size=25):
        filters=[]; now_utc=datetime.utcnow(); total=0; pages=1
        if operator: filters.append(Task.operator_id==operator)
        if auto_created in ('true','false'): filters.append(Task.auto_created==(auto_created=='true'))
        if q:
            needle=f'%{q}%'
            filters.append((Task.title.ilike(needle))|(Task.description.ilike(needle))|(Task.evidence.ilike(needle))|(Task.phone.ilike(needle)))
        age_bounds={'0_1':(0,1),'today':(0,1),'1_3':(1,3),'3_7':(3,7),'7_plus':(7,None)}
        if age:
            if age not in age_bounds: raise TaskQueryError('Неверный возраст задачи')
            minimum,maximum=age_bounds[age]
            if minimum: filters.append(Task.created_at<=now_utc-timedelta(days=minimum))
            if maximum is not None: filters.append(Task.created_at>now_utc-timedelta(days=maximum))
        if (s.scalar(select(func.count(MangoGroup.id))) or 0): filters.append(Task.operator_id.in_(self.group_operator_ids(s,group_id)))
        allowed=operator_ids
        if allowed: filters.append(Task.operator_id.in_(allowed))

        count_rows=s.execute(select(Task.status,func.count(Task.id)).where(*filters).group_by(Task.status)).all()
        state_counts={'action':0,'review':0,'closed':0}
        for raw_status,count in count_rows: state_counts[task_state(raw_status)]+=int(count or 0)

        requested_view=(view or state or '').strip().lower()
        view_to_state={'active':'action','action':'action','review':'review','closed':'closed'}
        if requested_view:
            if requested_view not in view_to_state: raise TaskQueryError('Неверное состояние задачи')
            filters.append(Task.status.in_(TASK_STATE_STATUSES[view_to_state[requested_view]]))
        elif status:
            status=canonical_task_status(status)
            if status not in TASK_STATUSES: raise TaskQueryError('Неверный статус задачи')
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
        return TaskPage(rows,now_utc,page,page_size,total,pages,state_counts,ops,call_dates,user_names)
