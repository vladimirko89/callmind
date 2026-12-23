"""Criteria API, defaults and analysis/display/export compatibility on both DBs."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, func

from test_reports_module import reports
from app.modules.application import lifecycle
from app.modules.call_analysis import processing
from app.core.database import db
from app.models import User
from app.modules.calls.models import Call
from app.modules.calls.api import create_router as create_call_router
from app.modules.criteria.api import create_router
from app.modules.criteria.models import Criterion
from app.modules.criteria.defaults import ensure_default_criteria
from app.modules.criteria.results import normalize_criterion_details
from app.modules.settings.service import setset


@pytest.fixture
def criteria(reports):
    from app import main as legacy
    def session_dependency():
        with reports.sessions() as s: yield s
    app=FastAPI(); app.include_router(create_router())
    app.include_router(create_call_router(legacy.calls_service))
    app.dependency_overrides[db]=session_dependency
    client=TestClient(app,raise_server_exceptions=False); client.cookies.set('session',reports.tokens['admin'])
    try: yield SimpleNamespace(client=client,sessions=reports.sessions,ids=reports.ids,tokens=reports.tokens)
    finally: client.close()


def add(criteria,name='Вежливость',**extra):
    response=criteria.client.post('/api/criteria',json={'name':name,'description':'Общается уважительно',**extra})
    assert response.status_code==200,response.text
    return response.json()['id']


@pytest.mark.parametrize('role',['admin','supervisor'])
def test_catalog_creation_and_deletion_keep_roles_and_payload(criteria,role):
    criteria.client.cookies.set('session',criteria.tokens[role])
    ident=add(criteria)
    assert criteria.client.get('/api/criteria').json()==[{'id':ident,'name':'Вежливость','description':'Общается уважительно','active':True}]
    assert criteria.client.delete(f'/api/criteria/{ident}').json()=={'ok':True}
    assert criteria.client.get('/api/criteria').json()==[]


def test_analyst_section_and_auth_are_preserved(criteria):
    ident=add(criteria); criteria.client.cookies.set('session',criteria.tokens['analyst'])
    assert criteria.client.get('/api/criteria').status_code==200
    assert criteria.client.post('/api/criteria',json={'name':'X','description':'Y'}).status_code==403
    assert criteria.client.delete(f'/api/criteria/{ident}').status_code==403
    with criteria.sessions() as s:
        user=s.scalar(select(User).where(User.role=='analyst')); user.permissions_json='{"sections":{"criteria":false}}'; s.commit()
    assert criteria.client.get('/api/criteria').status_code==403
    criteria.client.cookies.clear()
    assert criteria.client.get('/api/criteria').status_code==401
    assert criteria.client.post('/api/criteria',json={}).status_code==401
    assert criteria.client.delete(f'/api/criteria/{ident}').status_code==401


def test_limit_counts_active_rows_and_keeps_inactive_rows_visible(criteria):
    ids=[add(criteria,f'Criterion {i}',active=False) for i in range(5)]
    response=criteria.client.post('/api/criteria',json={'name':'Sixth','description':'Unused','active':False})
    assert response.status_code==400 and response.json()['detail']=='Можно создать не более 5 активных критериев'
    with criteria.sessions() as s:
        assert s.scalar(select(func.count(Criterion.id)).where(Criterion.active==True))==5
        s.get(Criterion,ids[0]).active=False; s.commit()
    add(criteria,'Replacement')
    rows=criteria.client.get('/api/criteria').json()
    assert len(rows)==6 and sum(row['active'] for row in rows)==5


def test_existing_invalid_request_errors_do_not_change_catalog(criteria):
    ident=add(criteria)
    assert criteria.client.post('/api/criteria',json={}).status_code==500
    assert criteria.client.delete('/api/criteria/999999').status_code==500
    assert [row['id'] for row in criteria.client.get('/api/criteria').json()]==[ident]


def test_defaults_use_callers_transaction_and_do_not_duplicate(criteria):
    with criteria.sessions() as s:
        ensure_default_criteria(s); s.flush()
        assert s.scalar(select(func.count(Criterion.id)))==3
        with criteria.sessions() as other: assert other.scalar(select(func.count(Criterion.id)))==0
        s.rollback()
    with criteria.sessions() as s:
        ensure_default_criteria(s); s.commit(); ensure_default_criteria(s); s.commit()
        assert [c.name for c in s.scalars(select(Criterion).order_by(Criterion.id))]==['Вежливость','Конкретность','Выявление потребности']
        assert all(c.active and c.description for c in s.scalars(select(Criterion)))


@pytest.mark.parametrize('active',[True,False])
def test_defaults_preserve_any_existing_custom_catalog(criteria,active):
    with criteria.sessions() as s:
        s.add(Criterion(name='Custom',description='Preserve',active=active)); s.commit()
        ensure_default_criteria(s); s.commit()
        rows=s.scalars(select(Criterion)).all()
        assert len(rows)==1 and rows[0].name=='Custom' and rows[0].active==active


def test_result_labels_use_ids_without_mutating_input_or_guessing_from_order():
    catalogue=[SimpleNamespace(id=9,name='Точность'),SimpleNamespace(id=3,name='Вежливость')]
    details=[{'criterion_id':3,'criterion':'Критерий','score':1},
             {'id':'9','name':'criterion','score':1},
             {'criterion_id':999,'score':1},
             {'criterion_id':3,'criterion':'Сохранённое название','score':9},'invalid',None]
    original=json.dumps(details,ensure_ascii=False)
    result=normalize_criterion_details(details,catalogue)
    assert len(result)==4 and result[0]['criterion']=='Вежливость' and result[1]['criterion']=='Точность'
    assert 'criterion' not in result[2] and result[3]['criterion']=='Сохранённое название'
    assert json.dumps(details,ensure_ascii=False)==original
    assert normalize_criterion_details({'id':3},catalogue)==[]


def test_call_display_export_and_deletion_preserve_historical_scores(criteria):
    from app import main as legacy
    ident=add(criteria); cid=criteria.ids.first
    details=[{'criterion_id':ident,'score':8,'max_score':10},
             {'criterion':'Сохранённое название','score':10,'max_score':10}]
    raw=json.dumps(details,ensure_ascii=False)
    with criteria.sessions() as s:
        call=s.get(Call,cid); call.custom_details_json=raw; s.commit()
        exported=list(legacy.exports_service._export_criteria_rows(s,select(Call.id).where(Call.id==cid)))
    assert [row['criterion'] for row in exported]==['Вежливость','Сохранённое название']
    assert [row['passed'] for row in exported]==[False,True]
    response=criteria.client.get(f'/api/calls/{cid}')
    assert response.status_code==200,response.text
    assert response.json()['custom_details'][0]['criterion']=='Вежливость'
    assert criteria.client.delete(f'/api/criteria/{ident}').status_code==200
    with criteria.sessions() as s:
        call=s.get(Call,cid); assert call.custom_details_json==raw and call.custom_score==8
    response=criteria.client.get(f'/api/calls/{cid}').json()
    assert 'criterion' not in response['custom_details'][0]
    assert response['custom_details'][1]['criterion']=='Сохранённое название'


@pytest.mark.parametrize('eligible',[True,False])
def test_analysis_uses_only_active_criteria_and_keeps_quality_gating(criteria,monkeypatch,eligible):
    from app import main as legacy
    ident=add(criteria)
    with criteria.sessions() as s:
        s.add(Criterion(name='Disabled',description='Exclude from AI',active=False)); setset(s,'tasks_enabled','0'); s.commit()
    async def analyze(s,transcript,catalogue,*args,**kwargs):
        assert [c.id for c in catalogue]==[ident]
        return {'summary':'Analysed','target':{'is_target':eligible},'custom_score':8,
                'custom_details':[{'criterion_id':ident,'criterion':'Критерий','score':8}]}
    monkeypatch.setattr(legacy.call_processor,'deep_analysis',AsyncMock(side_effect=analyze))
    monkeypatch.setattr(processing,'verify_upsell_claim',AsyncMock(return_value={}))
    monkeypatch.setattr(processing,'verify_callback_candidate',AsyncMock(return_value={}))
    monkeypatch.setattr(legacy.call_processor,'apply_combined_reports',AsyncMock())
    monkeypatch.setattr(legacy.telegram_notifications,'begin_analysis',lambda *args:False)
    monkeypatch.setattr(processing,'index_call',lambda *args:None)
    monkeypatch.setattr(processing,'maybe_enqueue_operator_profile_refresh',lambda *args:None)
    with criteria.sessions() as s:
        asyncio.run(legacy._analyze_unlocked_impl(s,s.get(Call,criteria.ids.first)))
    with criteria.sessions() as s:
        call=s.get(Call,criteria.ids.first)
        assert call.status=='processed' and call.custom_score==(8 if eligible else 0)
        assert json.loads(call.custom_details_json)==[{'criterion_id':ident,'criterion':'Вежливость','score':8}]


def test_startup_initializes_defaults_once_in_web_role(criteria,monkeypatch):
    from app import main as legacy
    monkeypatch.setenv('PROCESS_ROLE','web'); monkeypatch.setattr(legacy.application_lifecycle, 'session_factory',criteria.sessions)
    for name in ['init_search_index','maintain_postgres_schema','_start_poll','backfill_microphone_conversations','complete_callback_tasks_backfill']:
        monkeypatch.setattr(legacy.startup_workers if name=='_start_poll' else lifecycle, name,Mock(return_value=0))
    monkeypatch.setattr(lifecycle, 'recover_historical_report_queue',Mock(return_value=(0,0)))
    asyncio.run(legacy.seed()); asyncio.run(legacy.seed())
    with criteria.sessions() as s: assert s.scalar(select(func.count(Criterion.id)))==3
