"""Script HTTP boundary, upload ports and application transaction ownership."""
import ast
import asyncio
import inspect
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.params import Depends, File, Form
from fastapi.testclient import TestClient
from sqlalchemy import select, func

from app import deepseek_budget
from app.core.database import db
from app.modules.identity.auth import current_user
from app.modules.identity.models import User
from app.modules.settings.service import setset
from app.modules.scripts import api, service, queries
from app.modules.scripts.service import ScriptService
from app.modules.scripts.models import Script, ScriptScore
from test_reports_module import reports
from test_scripts_module import scripts, upload


@pytest.mark.parametrize('method,path,name,arguments',[
    ('GET','/api/scripts','scripts',{}),
    ('DELETE','/api/scripts/17','script_delete',{'sid':17}),
    ('POST','/api/scripts/17/evaluate/23','script_eval',{'sid':17,'cid':23}),
])
def test_http_adapters_delegate_without_database(method,path,name,arguments):
    application=Mock(spec=ScriptService);getattr(application,name).return_value={'handled':name}
    session=object();user=SimpleNamespace(role='admin')
    app=FastAPI();app.include_router(api.create_router(application))
    app.dependency_overrides[db]=lambda:session
    app.dependency_overrides[current_user]=lambda:user
    with TestClient(app) as client:response=client.request(method,path)
    assert response.status_code==200 and response.json()=={'handled':name}
    getattr(application,name).assert_called_once_with(**arguments,u=user,s=session)
    if name=='script_eval':application.script_eval.assert_awaited_once_with(**arguments,u=user,s=session)


def test_multipart_adapter_passes_filename_and_reader_without_http_object():
    application=Mock(spec=ScriptService);session=object();user=SimpleNamespace(role='supervisor')
    async def accept(*,filename,read_content,name,u,s):
        assert filename=='original.TXT' and name=='Display name' and u is user and s is session
        assert await read_content()==b'Script text'
        return {'id':17,'criteria':[]}
    application.add_script.side_effect=accept
    app=FastAPI();app.include_router(api.create_router(application))
    app.dependency_overrides[db]=lambda:session
    app.dependency_overrides[current_user]=lambda:user
    with TestClient(app) as client:
        response=client.post('/api/scripts',files={'file':('original.TXT',b'Script text')},data={'name':'Display name'})
    assert response.status_code==200 and response.json()=={'id':17,'criteria':[]}
    application.add_script.assert_awaited_once();application.script_add.assert_not_called()


@pytest.mark.parametrize('role,method,path,files',[
    ('analyst','POST','/api/scripts',{'file':('script.txt',b'Text')}),
    ('supervisor','DELETE','/api/scripts/17',None),
    ('supervisor','POST','/api/scripts/17/evaluate/23',None),
])
def test_roles_reject_before_application_call(role,method,path,files):
    application=Mock(spec=ScriptService)
    app=FastAPI();app.include_router(api.create_router(application))
    app.dependency_overrides[db]=lambda:object()
    app.dependency_overrides[current_user]=lambda:SimpleNamespace(role=role)
    with TestClient(app) as client:response=client.request(method,path,**({'files':files} if files else {}))
    assert response.status_code==403 and not application.mock_calls


def test_http_dependencies_and_sql_stay_out_of_application():
    for name,method in inspect.getmembers(ScriptService,inspect.isfunction):
        assert all(not isinstance(p.default,(Depends,File,Form)) for p in inspect.signature(method).parameters.values()),name
    assert 'file' not in inspect.signature(ScriptService.add_script).parameters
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


def test_legacy_upload_call_delegates_to_application(tmp_path,monkeypatch):
    application=ScriptService(uploads=tmp_path)
    operation=AsyncMock(return_value={'id':1});monkeypatch.setattr(application,'add_script',operation)
    file=SimpleNamespace(filename='script.txt',read=AsyncMock(return_value=b'Text'));user=object();session=object()
    assert asyncio.run(application.script_add(file,name='Name',u=user,s=session))=={'id':1}
    operation.assert_awaited_once_with(filename=file.filename,read_content=file.read,name='Name',u=user,s=session)
    file.read.assert_not_awaited()


def test_direct_upload_without_fastapi_preserves_bytes_name_and_catalog_order(scripts):
    first=upload(scripts,name='First').json()['id']
    content=b'Text\xff';reader=AsyncMock(return_value=content)
    with scripts.sessions() as s:
        user=s.scalar(select(User).where(User.role=='admin'))
        result=asyncio.run(scripts.service.add_script(filename='original.TXT',read_content=reader,u=user,s=s))
        row=s.get(Script,result['id'])
        assert row.name=='original.TXT' and row.text=='Text'
        s.get(Script,first).created_at=datetime(2026,1,1);row.created_at=datetime(2026,2,1);s.commit()
        catalog=scripts.service.scripts(u=user,s=s)
        assert [x['id'] for x in catalog]==[row.id,first]
        assert catalog[0]['created_at']=='2026-02-01T00:00:00' and catalog[0]['criteria']==result['criteria']
    reader.assert_awaited_once()
    assert any(p.suffix=='.TXT' and p.read_bytes()==content for p in scripts.uploads.iterdir())


def test_read_failure_happens_before_file_or_database_write(tmp_path):
    application=ScriptService(uploads=tmp_path)
    reader=AsyncMock(side_effect=OSError('read unavailable'))
    with pytest.raises(OSError,match='read unavailable'):
        asyncio.run(application.add_script(filename='script.txt',read_content=reader,s=object()))
    reader.assert_awaited_once();assert list(tmp_path.iterdir())==[]


@pytest.mark.parametrize('operation',['upload','evaluate','delete'])
def test_failed_commit_rolls_back_rows_and_preserves_source_files(scripts,monkeypatch,operation):
    sid=upload(scripts).json()['id'];cid=scripts.ids.first
    with scripts.sessions() as s:
        s.add(ScriptScore(script_id=sid,call_id=cid,score=2,details_json='[]'));s.commit()
    with scripts.sessions() as s:
        def fail_commit():
            s.flush()  # Exercise real SQL writes before the transaction is rolled back.
            raise RuntimeError('commit unavailable')
        monkeypatch.setattr(s,'commit',fail_commit)
        with pytest.raises(RuntimeError,match='commit unavailable'):
            if operation=='upload':
                asyncio.run(scripts.service.add_script(filename='failed.txt',read_content=AsyncMock(return_value=b'Failed text'),s=s))
            elif operation=='evaluate':asyncio.run(scripts.service.script_eval(sid,cid,s=s))
            else:scripts.service.script_delete(sid,s=s)
    with scripts.sessions() as s:
        assert s.scalar(select(func.count(Script.id)))==1 and s.get(Script,sid) is not None
        scores=s.scalars(select(ScriptScore)).all()
        assert len(scores)==1 and scores[0].score==2 and scores[0].details_json=='[]'
    assert len(list(scripts.uploads.iterdir()))==(2 if operation=='upload' else 1)


@pytest.mark.parametrize('failure',['outage','invalid_json'])
def test_manual_provider_failure_preserves_existing_score(scripts,monkeypatch,failure):
    sid=upload(scripts).json()['id'];cid=scripts.ids.first
    with scripts.sessions() as s:
        s.add(ScriptScore(script_id=sid,call_id=cid,score=2,details_json='[]'))
        setset(s,'deepseek_api_key','test-only');s.commit()
    if failure=='outage':transport=AsyncMock(side_effect=RuntimeError('provider unavailable'))
    else:
        transport=AsyncMock(return_value=httpx.Response(200,request=httpx.Request('POST','https://example.test'),json={'choices':[{'message':{'content':'invalid'}}]}))
    monkeypatch.setattr(deepseek_budget,'tracked_post',transport)
    assert scripts.client.post(f'/api/scripts/{sid}/evaluate/{cid}').status_code==500
    with scripts.sessions() as s:
        scores=s.scalars(select(ScriptScore)).all()
        assert len(scores)==1 and scores[0].score==2 and scores[0].details_json=='[]'
