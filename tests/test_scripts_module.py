"""Script uploads and evaluation through an independent API and real transactions."""
import asyncio
import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas
from sqlalchemy import select, func

from test_reports_module import reports
from app.modules.call_analysis import processing
from app import deepseek_budget
from app.core.database import db
from app.models import User
from app.modules.calls.models import Call
from app.modules.settings.service import setset
from app.modules.scripts.api import create_router
from app.modules.scripts.service import ScriptService
from app.modules.scripts.evaluation import ScriptEvaluator
from app.modules.scripts.models import Script, ScriptScore


@pytest.fixture
def scripts(reports, tmp_path):
    with reports.sessions() as s: setset(s,'deepseek_api_key',''); s.commit()
    uploads=tmp_path/'uploads'; uploads.mkdir()
    service=ScriptService(uploads=uploads)
    evaluator=ScriptEvaluator(company_context=lambda s: {'type':'Магазин','description':'Тестовая компания'})
    def session_dependency():
        with reports.sessions() as s: yield s
    app=FastAPI(); app.include_router(create_router(service)); app.dependency_overrides[db]=session_dependency
    client=TestClient(app, raise_server_exceptions=False); client.cookies.set('session',reports.tokens['admin'])
    try:
        yield SimpleNamespace(client=client, sessions=reports.sessions, ids=reports.ids, tokens=reports.tokens,
                              uploads=uploads, service=service, evaluator=evaluator)
    finally: client.close()


def upload(scripts, content=b'Hello client', filename='script.txt', name=''):
    return scripts.client.post('/api/scripts',files={'file':(filename,content)},data={'name':name})


def ai_response(value, status=200):
    return httpx.Response(status,request=httpx.Request('POST','https://example.test/ai'),
                          json={'choices':[{'message':{'content':json.dumps(value)}}]})


@pytest.mark.parametrize('kind', ['TXT','PDF','DOCX'])
def test_upload_extracts_formats_and_lists_original_metadata(scripts, kind):
    if kind=='PDF':
        buf=BytesIO(); pdf=canvas.Canvas(buf); pdf.drawString(10,700,'Hello client'); pdf.save(); content=buf.getvalue()
    elif kind=='DOCX':
        buf=BytesIO(); document=Document(); document.add_paragraph('Hello client'); document.save(buf); content=buf.getvalue()
    else: content=b'Hello client\xff'
    response=upload(scripts,content,'original.'+kind)
    assert response.status_code==200, response.text
    assert len(response.json()['criteria'])==3
    rows=scripts.client.get('/api/scripts').json()
    assert len(rows)==1 and rows[0]['name']=='original.'+kind and rows[0]['created_at']
    with scripts.sessions() as s:
        row=s.get(Script,response.json()['id'])
        assert row.text.strip()=='Hello client'
        assert json.loads(row.criteria_json)==rows[0]['criteria']
    saved=list(scripts.uploads.iterdir())
    assert len(saved)==1 and saved[0].name.startswith('script-') and saved[0].read_bytes()==content


def test_upload_uses_existing_ai_budget_stage_model_prompt_and_limit(scripts, monkeypatch):
    with scripts.sessions() as s:
        setset(s,'deepseek_api_key','test-only'); setset(s,'deepseek_model','test-model'); s.commit()
    criteria=[{'name':'Уточнение','description':'Уточнить потребность'}]
    async def respond(client, stage, cid, url, **kwargs):
        assert stage=='script_add' and cid is None and client.timeout.read==90
        assert kwargs['json']['model']=='test-model'
        assert kwargs['json']['messages'][1]['content']=='x'*30000
        assert kwargs['json']['thinking']=={'type':'disabled'}
        return ai_response({'criteria':criteria})
    transport=AsyncMock(side_effect=respond); monkeypatch.setattr(deepseek_budget,'tracked_post',transport)
    response=upload(scripts,b'x'*31000,name='Named script')
    assert response.status_code==200 and response.json()['criteria']==criteria
    transport.assert_awaited_once()
    with scripts.sessions() as s:
        row=s.get(Script,response.json()['id']); assert row.name=='Named script' and len(row.text)==31000


def test_empty_ai_criteria_keep_default_criteria(scripts, monkeypatch):
    with scripts.sessions() as s: setset(s,'deepseek_api_key','test-only'); s.commit()
    monkeypatch.setattr(deepseek_budget,'tracked_post',AsyncMock(return_value=ai_response({'criteria':[]})))
    response=upload(scripts)
    assert response.status_code==200 and [x['name'] for x in response.json()['criteria']]==['Приветствие','Выявление запроса','Следующий шаг']


def test_failed_upload_preserves_existing_error_and_file_retention(scripts, monkeypatch):
    with scripts.sessions() as s: setset(s,'deepseek_api_key','test-only'); s.commit()
    monkeypatch.setattr(deepseek_budget,'tracked_post',AsyncMock(side_effect=RuntimeError('test outage')))
    assert upload(scripts).status_code==500
    with scripts.sessions() as s: assert s.scalar(select(func.count(Script.id)))==0
    assert len(list(scripts.uploads.iterdir()))==1


def test_roles_section_permission_and_required_upload_are_unchanged(scripts):
    sid=upload(scripts).json()['id']; cid=scripts.ids.first
    scripts.client.cookies.set('session',scripts.tokens['supervisor'])
    assert upload(scripts).status_code==200
    assert scripts.client.post(f'/api/scripts/{sid}/evaluate/{cid}').status_code==403
    assert scripts.client.delete(f'/api/scripts/{sid}').status_code==403
    scripts.client.cookies.set('session',scripts.tokens['analyst'])
    assert scripts.client.get('/api/scripts').status_code==200
    assert upload(scripts).status_code==403
    with scripts.sessions() as s:
        user=s.scalar(select(User).where(User.role=='analyst')); user.permissions_json='{"sections":{"scripts":false}}'; s.commit()
    assert scripts.client.get('/api/scripts').status_code==403
    scripts.client.cookies.clear()
    assert scripts.client.get('/api/scripts').status_code==401
    scripts.client.cookies.set('session',scripts.tokens['admin'])
    assert scripts.client.post('/api/scripts').status_code==422


def test_manual_demo_replaces_score_and_conversion_instead_of_adding_rows(scripts):
    sid=upload(scripts).json()['id']; cid=scripts.ids.first
    response=scripts.client.post(f'/api/scripts/{sid}/evaluate/{cid}')
    assert response.status_code==200 and response.json()['score']==pytest.approx(22/3)
    assert [x['score'] for x in response.json()['details']]==[8,8,6]
    with scripts.sessions() as s:
        original=s.scalar(select(ScriptScore)).id; s.get(Call,cid).conversion_success=True; s.commit()
    assert scripts.client.post(f'/api/scripts/{sid}/evaluate/{cid}').status_code==200
    with scripts.sessions() as s:
        scores=s.scalars(select(ScriptScore)).all()
        assert len(scores)==1 and scores[0].id==original and scores[0].conversion_success


def test_manual_ai_keeps_its_own_prompt_timeout_and_response(scripts, monkeypatch):
    sid=upload(scripts).json()['id']; cid=scripts.ids.first
    with scripts.sessions() as s: setset(s,'deepseek_api_key','test-only'); s.commit()
    details=[{'criterion':'Приветствие','score':9,'comment':'Представился'}]
    async def respond(client, stage, call_id, url, **kwargs):
        assert stage=='script_eval' and call_id==cid and client.timeout.read==90
        assert 'Контекст компании' not in kwargs['json']['messages'][0]['content']
        return ai_response({'score':9,'details':details})
    monkeypatch.setattr(deepseek_budget,'tracked_post',AsyncMock(side_effect=respond))
    response=scripts.client.post(f'/api/scripts/{sid}/evaluate/{cid}')
    assert response.status_code==200 and response.json()=={'score':9,'details':details}


def test_automatic_ai_releases_connection_and_leaves_result_in_call_transaction(scripts, monkeypatch):
    sid=upload(scripts).json()['id']; cid=scripts.ids.first
    with scripts.sessions() as s: setset(s,'deepseek_api_key','test-only'); s.commit()
    with scripts.sessions() as s:
        async def respond(client, stage, call_id, url, **kwargs):
            assert not s.in_transaction()
            assert stage=='evaluate_script_internal' and call_id==cid and client.timeout.read==45
            prompt=kwargs['json']['messages'][0]['content']
            assert 'Магазин; Тестовая компания' in prompt and 'Я недоволен' in prompt
            return ai_response({'score':'9.5','details':[{'criterion':'Greeting','score':9.5,'comment':'OK'}]})
        monkeypatch.setattr(deepseek_budget,'tracked_post',AsyncMock(side_effect=respond))
        asyncio.run(scripts.evaluator.evaluate_script_internal(s,s.get(Script,sid),s.get(Call,cid)))
        row=s.scalar(select(ScriptScore)); assert row.score==9.5
        # The call-analysis flow, not the evaluator, owns the final score commit.
        with scripts.sessions() as other: assert other.scalar(select(func.count(ScriptScore.id)))==0
        s.rollback()
    with scripts.sessions() as s: assert s.scalar(select(func.count(ScriptScore.id)))==0


@pytest.mark.parametrize('case', ['no_key','empty_transcript','outage','invalid_json','http_error','empty_details'])
def test_automatic_fallback_keeps_zero_score_without_failing_call(scripts, monkeypatch, case):
    sid=upload(scripts).json()['id']; cid=scripts.ids.first
    with scripts.sessions() as s:
        if case!='no_key': setset(s,'deepseek_api_key','test-only')
        call=s.get(Call,cid); call.conversion_success=True
        if case=='empty_transcript': call.transcript=''
        s.add(ScriptScore(script_id=sid,call_id=cid,score=10,details_json='[]')); s.commit()
    response=ai_response({'score':9,'details':[]},status=503 if case=='http_error' else 200)
    if case=='invalid_json': response=httpx.Response(200,request=httpx.Request('POST','https://example.test/ai'),text='invalid')
    transport=AsyncMock(side_effect=RuntimeError('test outage')) if case=='outage' else AsyncMock(return_value=response)
    monkeypatch.setattr(deepseek_budget,'tracked_post',transport)
    with scripts.sessions() as s:
        asyncio.run(scripts.evaluator.evaluate_script_internal(s,s.get(Script,sid),s.get(Call,cid))); s.commit()
        rows=s.scalars(select(ScriptScore)).all()
        assert len(rows)==1 and rows[0].score==0 and rows[0].conversion_success
        assert all(x['score']==0 and x['comment']=='Требуется оценка ИИ.' for x in json.loads(rows[0].details_json))
    if case in ('no_key','empty_transcript'): transport.assert_not_awaited()
    else: transport.assert_awaited_once()


def test_delete_removes_scores_and_preserves_other_scripts_and_uploaded_file(scripts):
    sid=upload(scripts).json()['id']; other=upload(scripts).json()['id']; cid=scripts.ids.first
    for ident in [sid,other]: assert scripts.client.post(f'/api/scripts/{ident}/evaluate/{cid}').status_code==200
    assert scripts.client.delete(f'/api/scripts/{sid}').json()=={'ok':True}
    assert scripts.client.delete(f'/api/scripts/{sid}').status_code==404
    with scripts.sessions() as s:
        assert s.get(Script,sid) is None and s.get(Script,other) is not None
        assert list(s.scalars(select(ScriptScore.script_id)))==[other]
    assert len(list(scripts.uploads.iterdir()))==2


def test_call_analysis_still_evaluates_every_uploaded_script(scripts, monkeypatch):
    from app import main as legacy
    ids=[upload(scripts,name=name).json()['id'] for name in ['First','Second']]
    monkeypatch.setattr(legacy.call_processor,'deep_analysis',AsyncMock(return_value={'summary':'Analysed','target':{'is_target':True}}))
    monkeypatch.setattr(processing,'verify_upsell_claim',AsyncMock(return_value={}))
    monkeypatch.setattr(processing,'verify_callback_candidate',AsyncMock(return_value={}))
    monkeypatch.setattr(legacy.call_processor,'apply_combined_reports',AsyncMock())
    monkeypatch.setattr(legacy.telegram_notifications,'begin_analysis',lambda *args:False)
    monkeypatch.setattr(processing,'index_call',lambda *args:None)
    monkeypatch.setattr(processing,'maybe_enqueue_operator_profile_refresh',lambda *args:None)
    with scripts.sessions() as s:
        setset(s,'tasks_enabled','0'); s.commit()
        call=s.get(Call,scripts.ids.first)
        asyncio.run(legacy._analyze_unlocked_impl(s,call))
        assert call.status=='processed' and call.analysis_progress==100
    with scripts.sessions() as s:
        rows=s.scalars(select(ScriptScore)).all()
        assert sorted(row.script_id for row in rows)==ids
        assert all(row.call_id==scripts.ids.first and row.score==0 for row in rows)
