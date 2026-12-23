"""Thin HTTP adapters and task use cases on SQLite / isolated PostgreSQL schemas."""
import ast
from datetime import datetime, timedelta
import inspect
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import main as legacy
from app.core.database import db
from app.modules.identity.auth import current_user
from app.modules.identity.models import User
from app.modules.operators.models import MangoGroup
from app.modules.settings.service import setset
from app.modules.tasks import api, application, queries
from app.modules.tasks.application import TaskApplication
from app.modules.tasks.models import Task, TaskStatusHistory
from test_tasks_notifications_modules import domain


@pytest.mark.parametrize('method,path,name,arguments,payload',[
    ('GET','/api/calls/17/auto-task','call_auto_task',{'cid':17},None),
    ('GET','/api/tasks?view=review&page=2&page_size=3','tasks',{
        'status':'','view':'review','state':'','group_id':0,'operator':0,'date_from':'','date_to':'',
        'q':'','overdue':'','auto_created':'','age':'','page':2,'page_size':3},None),
    ('POST','/api/tasks','task_add',{}, {'phone':'79990000001','operator_id':1}),
    ('PATCH','/api/tasks/bulk','tasks_bulk_patch',{}, {'ids':[1,2],'status':'active'}),
    ('DELETE','/api/tasks/bulk','tasks_bulk_delete',{}, {'ids':[1,2]}),
    ('PATCH','/api/tasks/17','task_patch',{'tid':17}, {'status':'done'}),
    ('DELETE','/api/tasks/17','task_delete',{'tid':17},None),
    ('GET','/api/tasks/17/history','task_history',{'tid':17},None),
])
def test_http_adapters_forward_to_the_supplied_application_without_database(method,path,name,arguments,payload):
    service=Mock(spec=TaskApplication)
    getattr(service,name).return_value={'handled':name}
    session=object();user=SimpleNamespace(role='admin')
    app=FastAPI();app.include_router(api.create_router(application=service))
    app.dependency_overrides[db]=lambda:session
    app.dependency_overrides[current_user]=lambda:user
    with TestClient(app) as client:
        response=client.request(method,path,**({'json':payload} if payload is not None else {}))
    assert response.status_code==200 and response.json()=={'handled':name}
    expected={**arguments,'u':user,'s':session}
    if payload is not None:expected['p']=payload
    getattr(service,name).assert_called_once_with(**expected)


def test_composition_binds_task_routes_to_its_application_and_keeps_old_exports():
    service=legacy._composition.services.task_application
    assert isinstance(service,TaskApplication)
    assert service.queries.group_operator_ids is legacy.group_operator_ids
    for route in legacy.task_router.routes:
        assert any(cell.cell_contents is service for cell in route.endpoint.__closure__)
        assert getattr(legacy,route.name) is route.endpoint
    assert 'task_application' not in legacy._composition.exports
    assert legacy._task_ids({'ids':['1',1,0,-1,'2']})==[1,2]


def test_http_module_has_no_queries_or_transaction_work():
    tree=ast.parse(inspect.getsource(api))
    assert not any(isinstance(n,ast.ImportFrom) and n.module=='sqlalchemy' for n in ast.walk(tree))
    calls=[n.func for n in ast.walk(tree) if isinstance(n,ast.Call)]
    assert not any(isinstance(n,ast.Attribute) and n.attr in {'commit','rollback','flush','execute','scalar','scalars','delete'}
                   and isinstance(n.value,ast.Name) and n.value.id=='s' for n in calls)
    query_tree=ast.parse(inspect.getsource(queries))
    assert not any(isinstance(n,ast.ImportFrom) and n.module=='fastapi' for n in ast.walk(query_tree))
    assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)
                   and n.func.attr in {'commit','rollback','flush'} for n in ast.walk(query_tree))


def test_use_cases_work_without_http_and_preserve_history_and_feature_gate(domain):
    service=TaskApplication(group_operator_ids=lambda s,g:[1,2])
    with domain.sessions() as s:
        admin=s.get(User,1)
        first=service.task_add({'call_id':1},u=admin,s=s)
        duplicate=service.task_add({'call_id':1,'description':'Updated'},u=admin,s=s)
        assert duplicate=={'id':first['id'],'existing':True}
        assert service.task_patch(first['id'],{'status':'done'},u=admin,s=s)=={'ok':True,'status':'done'}
        history=service.task_history(first['id'],u=admin,s=s)
        assert {row['source'] for row in history}=={'manual_created','duplicate_updated','supervisor_confirmed'}
        assert service.task_delete(first['id'],u=admin,s=s)=={'ok':True}
        assert s.get(Task,first['id']) is None
        setset(s,'tasks_enabled','0');s.commit()
        with pytest.raises(HTTPException) as error:service.tasks(u=admin,s=s)
        assert error.value.status_code==404


def test_task_queries_keep_group_scope_counts_order_and_legacy_filters(domain):
    group_lookup=Mock(return_value=[1])
    service=TaskApplication(group_operator_ids=group_lookup)
    now=datetime.utcnow()
    with domain.sessions() as s:
        s.add(MangoGroup(mango_id='task-query-group',name='Group'))
        rows=[Task(operator_id=operator,phone=f'7999000010{i}',phone_normalized=f'7999000010{i}',
                   title='Contact',evidence='query needle',status=status,created_at=now-timedelta(days=2),
                   updated_at=now-timedelta(hours=i),auto_created=True)
              for i,(operator,status) in enumerate([(1,'active'),(1,'cancel_requested'),(1,'done'),(2,'active')])]
        s.add_all(rows);s.commit();admin=s.get(User,1)
        result=service.tasks(u=admin,s=s,q='needle',age='1_3',view='active',group_id=9,page=100,page_size=1000)
        assert result['page']==1 and result['page_size']==100 and result['total']==1
        assert result['view_counts']=={'active':1,'review':1,'closed':1}
        assert result['pending_confirmation_count']==1
        assert result['items'][0]['id']==rows[0].id
        group_lookup.assert_called_with(s,9)
        all_rows=service.tasks(u=admin,s=s,date_from='invalid',date_to='invalid',overdue='true')
        assert [row['id'] for row in all_rows]==[rows[1].id,rows[0].id,rows[2].id]
        assert all(row['due_at'] is None and not row['overdue'] for row in all_rows)
        assert len(service.tasks(u=admin,s=s,status='new'))==1


@pytest.mark.parametrize('filters,message',[
    ({'age':'invalid'},'Неверный возраст задачи'),
    ({'view':'invalid'},'Неверное состояние задачи'),
    ({'status':'invalid'},'Неверный статус задачи'),
])
def test_query_validation_keeps_error_responses_and_access_precedence(domain,filters,message):
    response=domain.client.get('/api/tasks',params=filters)
    assert response.status_code==422 and response.json()=={'detail':message}
    with domain.sessions() as s:
        setset(s,'tasks_enabled','0');s.commit()
    assert domain.client.get('/api/tasks',params=filters).status_code==404


def test_bulk_scope_failure_does_not_change_any_task(domain):
    with domain.sessions() as s:
        rows=[Task(operator_id=oid,phone=f'7999111111{oid}',phone_normalized=f'7999111111{oid}',status='cancel_requested') for oid in (1,2)]
        s.add_all(rows);s.commit();ids=[row.id for row in rows]
    domain.client.cookies.set('session',domain.tokens[3])
    response=domain.client.patch('/api/tasks/bulk',json={'ids':ids,'status':'active'})
    assert response.status_code==403
    with domain.sessions() as s:
        assert {s.get(Task,tid).status for tid in ids}=={'cancel_requested'}
        assert not s.scalars(select(TaskStatusHistory)).all()


def test_bulk_reopen_conflict_rolls_back_earlier_changes(domain):
    with domain.sessions() as s:
        rows=[Task(operator_id=1,phone=phone,phone_normalized=phone,status=status)
              for phone,status in [('79992222221','done'),('79992222222','done'),('79992222222','active')]]
        s.add_all(rows);s.commit();ids=[row.id for row in rows]
    response=domain.client.patch('/api/tasks/bulk',json={'ids':ids[:2],'status':'active'})
    assert response.status_code==409
    with domain.sessions() as s:
        assert [s.get(Task,tid).status for tid in ids]==['done','done','active']
        assert not s.scalars(select(TaskStatusHistory)).all()


def test_concurrent_create_recovery_keeps_rollback_and_duplicate_history(domain,monkeypatch):
    service=TaskApplication(group_operator_ids=lambda s,g:[1,2])
    with domain.sessions() as s:
        admin=s.get(User,1)
        original=service.task_add({'call_id':1,'title':'Original'},u=admin,s=s)
        find=application._find_open_task;lookups=[]
        def find_after_race(session,phone):
            lookups.append(phone)
            return None if len(lookups)==1 else find(session,phone)
        monkeypatch.setattr(application,'_find_open_task',find_after_race)
        flush=s.flush;conflicts=[]
        def conflict_once(*args,**kwargs):
            if not conflicts and any(isinstance(value,Task) for value in s.new):
                conflicts.append(True)
                raise IntegrityError('duplicate task',{},Exception('concurrent insert'))
            return flush(*args,**kwargs)
        monkeypatch.setattr(s,'flush',conflict_once)
        rollback=Mock(wraps=s.rollback);monkeypatch.setattr(s,'rollback',rollback)
        result=service.task_add({'call_id':1,'title':'Race title','description':'Race context'},u=admin,s=s)
        assert result=={'id':original['id'],'existing':True}
        rollback.assert_called_once_with()
        rows=s.scalars(select(Task)).all()
        assert len(rows)==1 and rows[0].title=='Original' and rows[0].description=='Race context'
        history=s.scalars(select(TaskStatusHistory)).all()
        assert {row.source for row in history}=={'manual_created','duplicate_updated'}
