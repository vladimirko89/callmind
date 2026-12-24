"""Thin task HTTP adapters; application services own decisions and database work."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import current_user
from .application import TaskApplication, parse_task_ids


def _task_ids(p):
    """Keep the historical helper import and its validation behavior."""
    return parse_task_ids(p)


def create_router(*, group_operator_ids=None, application: TaskApplication | None = None):
    if application is None:
        if group_operator_ids is None:
            raise TypeError('group_operator_ids is required when application is omitted')
        application = TaskApplication(group_operator_ids=group_operator_ids)
    router = APIRouter()

    @router.get('/api/calls/{cid}/auto-task')
    def call_auto_task(cid:int,u=Depends(current_user),s:Session=Depends(db)):
        return application.call_auto_task(cid=cid, u=u, s=s)

    @router.get('/api/tasks')
    def tasks(status:str='',view:str='',state:str='',group_id:int=0,operator:int=0,date_from:str='',date_to:str='',q:str='',overdue:str='',auto_created:str='',age:str='',page:int=0,page_size:int=25,u=Depends(current_user),s:Session=Depends(db)):
        return application.tasks(status=status, view=view, state=state, group_id=group_id, operator=operator, date_from=date_from, date_to=date_to, q=q, overdue=overdue, auto_created=auto_created, age=age, page=page, page_size=page_size, u=u, s=s)

    @router.post('/api/tasks')
    def task_add(p:dict,u=Depends(current_user),s:Session=Depends(db)):
        return application.task_add(p=p, u=u, s=s)

    @router.patch('/api/tasks/bulk')
    def tasks_bulk_patch(p:dict,u=Depends(current_user),s:Session=Depends(db)):
        return application.tasks_bulk_patch(p=p, u=u, s=s)

    @router.delete('/api/tasks/bulk')
    def tasks_bulk_delete(p:dict,u=Depends(current_user),s:Session=Depends(db)):
        return application.tasks_bulk_delete(p=p, u=u, s=s)

    @router.patch('/api/tasks/{tid}')
    def task_patch(tid:int,p:dict,u=Depends(current_user),s:Session=Depends(db)):
        return application.task_patch(tid=tid, p=p, u=u, s=s)

    @router.delete('/api/tasks/{tid}')
    def task_delete(tid:int,u=Depends(current_user),s:Session=Depends(db)):
        return application.task_delete(tid=tid, u=u, s=s)

    @router.get('/api/tasks/{tid}/history')
    def task_history(tid:int,u=Depends(current_user),s:Session=Depends(db)):
        return application.task_history(tid=tid, u=u, s=s)

    return router
