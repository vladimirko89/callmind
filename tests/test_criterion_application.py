"""Criterion HTTP adapters, application decisions and query transaction contracts."""
import ast
import inspect
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.params import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select, func

from app.core.database import db
from app.modules.identity.auth import current_user
from app.modules.identity.models import User
from app.modules.calls.models import Call
from app.modules.criteria import api, service, queries
from app.modules.criteria.models import Criterion
from test_reports_module import reports
from test_criteria_module import criteria, add


@pytest.mark.parametrize('method,path,name,arguments,payload',[
    ('GET','/api/criteria','criteria',{},None),
    ('POST','/api/criteria','criterion_add',{}, {'name':'Example','description':'Rule'}),
    ('DELETE','/api/criteria/17','criterion_del',{'cid':17},None),
])
def test_http_adapters_delegate_without_database(monkeypatch,method,path,name,arguments,payload):
    operation=Mock(return_value={'handled':name});monkeypatch.setattr(service,name,operation)
    session=object();user=SimpleNamespace(role='supervisor')
    app=FastAPI();app.include_router(api.create_router())
    app.dependency_overrides[db]=lambda:session
    app.dependency_overrides[current_user]=lambda:user
    with TestClient(app) as client:
        response=client.request(method,path,**({'json':payload} if payload is not None else {}))
    assert response.status_code==200 and response.json()=={'handled':name}
    expected=dict(arguments,u=user,s=session)
    if payload is not None:expected['p']=payload
    operation.assert_called_once_with(**expected)


@pytest.mark.parametrize('method,path,name',[
    ('POST','/api/criteria','criterion_add'),('DELETE','/api/criteria/17','criterion_del'),
])
def test_role_dependencies_reject_before_application_call(monkeypatch,method,path,name):
    operation=Mock();monkeypatch.setattr(service,name,operation)
    app=FastAPI();app.include_router(api.create_router())
    app.dependency_overrides[db]=lambda:object()
    app.dependency_overrides[current_user]=lambda:SimpleNamespace(role='analyst')
    with TestClient(app) as client:response=client.request(method,path,json={})
    assert response.status_code==403;operation.assert_not_called()


def test_application_and_query_boundaries():
    for name in ['criteria','criterion_add','criterion_del']:
        assert all(not isinstance(p.default,Depends) for p in inspect.signature(getattr(service,name)).parameters.values())
    for module in [api,service]:
        tree=ast.parse(inspect.getsource(module))
        assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name)
                       and n.func.id in {'select','insert','text'} for n in ast.walk(tree))
        assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)
                       and isinstance(n.func.value,ast.Name) and n.func.value.id=='s'
                       and n.func.attr in {'scalar','scalars','query','execute','get'} for n in ast.walk(tree))
    tree=ast.parse(inspect.getsource(queries))
    assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)
                   and n.func.attr in {'commit','rollback','flush'} for n in ast.walk(tree))
    assert not any(isinstance(n,ast.ImportFrom) and n.module=='fastapi' for n in ast.walk(tree))


def test_section_access_is_checked_before_query(criteria,monkeypatch):
    catalog=Mock(side_effect=AssertionError('unauthorized query'))
    monkeypatch.setattr(queries,'catalog',catalog)
    with criteria.sessions() as s:
        user=s.scalar(select(User).where(User.role=='analyst'))
        user.permissions_json='{"sections":{"criteria":false}}'
        with pytest.raises(HTTPException) as error:service.criteria(u=user,s=s)
        assert error.value.status_code==403
    catalog.assert_not_called()


def test_queries_share_callers_transaction_and_include_inactive(criteria):
    with criteria.sessions() as s:
        active=Criterion(name='Active',description='Rule');inactive=Criterion(name='Inactive',description='Old rule',active=False)
        s.add_all([active,inactive])
        assert queries.active_count(s)==1
        assert {row.name for row in queries.catalog(s)}=={'Active','Inactive'}
        assert queries.criterion(s,inactive.id) is inactive
        with criteria.sessions() as other:
            assert queries.catalog(other)==[] and queries.active_count(other)==0
        s.rollback()
    with criteria.sessions() as s:assert queries.catalog(s)==[]


@pytest.mark.parametrize('operation',['create','delete'])
def test_commit_failure_rolls_back_catalog_without_changing_call_history(criteria,monkeypatch,operation):
    ident=add(criteria)
    raw=json.dumps([{'criterion_id':ident,'criterion':'Preserved','score':8}])
    with criteria.sessions() as s:
        call=s.get(Call,criteria.ids.first);call.custom_details_json=raw;call.custom_score=8;s.commit()
    with criteria.sessions() as s:
        def fail_commit():
            s.flush()  # Roll back actual INSERT/DELETE statements, not only pending objects.
            raise RuntimeError('commit unavailable')
        monkeypatch.setattr(s,'commit',fail_commit)
        with pytest.raises(RuntimeError,match='commit unavailable'):
            if operation=='create':service.criterion_add({'name':'Rollback','description':'Rule'},s=s)
            else:service.criterion_del(ident,s=s)
    with criteria.sessions() as s:
        assert s.scalar(select(func.count(Criterion.id)))==1
        assert s.get(Criterion,ident).name=='Вежливость'
        call=s.get(Call,criteria.ids.first)
        assert call.custom_details_json==raw and call.custom_score==8


def test_active_limit_precedes_payload_access_and_keeps_catalog_unchanged(criteria):
    for index in range(5):add(criteria,f'Criterion {index}')
    response=criteria.client.post('/api/criteria',json={})
    assert response.status_code==400 and response.json()=={'detail':'Можно создать не более 5 активных критериев'}
    with criteria.sessions() as s:assert queries.active_count(s)==5 and len(queries.catalog(s))==5


def test_direct_use_cases_keep_payload_and_ignore_extra_activation_field(criteria):
    with criteria.sessions() as s:
        user=s.scalar(select(User).where(User.role=='admin'))
        result=service.criterion_add({'name':'Direct','description':'Rule','active':False},u=user,s=s)
        assert service.criteria(u=user,s=s)==[{'id':result['id'],'name':'Direct','description':'Rule','active':True}]
        assert service.criterion_del(result['id'],u=user,s=s)=={'ok':True}
    with criteria.sessions() as s:assert queries.catalog(s)==[]
