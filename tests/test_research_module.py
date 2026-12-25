"""Independent research API and durable worker on SQLite and PostgreSQL."""
import asyncio
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, func

from test_reports_module import reports, TODAY, PERIOD, historical_order
from app.modules.application import lifecycle
from app.core.database import db, release_db_connection
from app.models import Call, AnalysisJob, BillingTransaction, TranscriptionBillingAccount, OperatorProfileJob
from app.modules.settings.service import setset
from app.modules.reports.models import ReportClassificationJob
from app.modules.research.api import create_router
from app.modules.research.billing import ResearchBilling
from app.modules.research.engine import ResearchEngine
from app.modules.research.pipeline import ResearchPipeline
from app.modules.research.service import ResearchService
from app.modules.research.models import ResearchReport, ResearchReportOrder, ResearchReportCall, ResearchAnalysis, ResearchFinding
from app.modules.research import worker, v2
from app.modules.research.constants import RESEARCH_MAX_ATTEMPTS


def result(cid, verdict='match'):
    return {'call_id':cid, 'verdict':verdict, 'reason':'Подтверждённый ответ', 'context':[],
            'facts':[{'name':'Недовольство', 'reason':'Подтверждено разговором',
                      'evidence':'Я недоволен, очень плохо.', 'confidence':.95}] if verdict=='match' else []}


@pytest.fixture
def research(reports):
    from app import main as legacy
    with reports.sessions() as s:
        setset(s, 'research_enabled', '1'); setset(s, 'research_report_price_per_minute', '0.25'); s.commit()
    billing = ResearchBilling(replace(legacy.research_billing.dependencies, today=lambda: TODAY))
    async def transport(s, stage, system, prompt):
        release_db_connection(s)
        if stage == 'research_summary': return {'summary':'Подтверждённый результат'}
        jobs = json.loads(prompt.split('ДАННЫЕ: ', 1)[1])
        return {'results':[result(j['call_id']) for j in jobs]}
    engine = ResearchEngine(billing, request_ai=AsyncMock(side_effect=transport), record_success=Mock(),
                            record_failure=Mock(), company_context=lambda s: {'type':'Тест','description':''})
    pipeline = ResearchPipeline(engine, billing); service = ResearchService(billing)
    def session_dependency():
        with reports.sessions() as s: yield s
    app = FastAPI(); app.include_router(create_router(service)); app.dependency_overrides[db] = session_dependency
    client = TestClient(app); client.cookies.set('session', reports.tokens['admin'])
    try:
        yield SimpleNamespace(client=client, sessions=reports.sessions, ids=reports.ids, tokens=reports.tokens,
                              billing=billing, engine=engine, pipeline=pipeline, service=service)
    finally: client.close()


def purchase(research):
    quote = research.client.post('/api/research/preview', json=PERIOD)
    assert quote.status_code == 200, quote.text
    payload = dict(name='Недовольство', question='Почему клиенты недовольны?', paid_service_consent=True,
                   idempotency_key=uuid4().hex, scope_hash=quote.json()['scope_hash'], quote_hash=quote.json()['quote_hash'], **PERIOD)
    response = research.client.post('/api/research', json=payload)
    assert response.status_code == 200, response.text
    return response.json()['report']['id'], payload


async def stop_at_sleep(delay): raise asyncio.CancelledError


def run_worker(research, monkeypatch, pause=0):
    with monkeypatch.context() as patch:
        patch.setattr(worker.asyncio, 'sleep', stop_at_sleep)
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(worker.run_research_worker(research.engine, research.pipeline, research.billing,
                        pause_remaining=lambda: pause, session_factory=research.sessions))


def test_independent_api_and_worker_complete_purchase_once_at_reserved_price(research, monkeypatch):
    rid, payload = purchase(research)
    with research.sessions() as s: setset(s, 'research_report_price_per_minute', '99'); s.commit()
    run_worker(research, monkeypatch); run_worker(research, monkeypatch)
    response = research.client.get(f'/api/research/{rid}'); assert response.status_code == 200
    assert response.json()['status'] == 'ready'
    assert response.json()['analytics']['processed'] == 2
    assert research.client.get(f'/api/research/{rid}/results').json()['total'] == 1
    assert research.client.get(f'/api/research/{rid}/calls').json()['total'] == 2
    assert research.client.post('/api/research', json=payload).json()['replayed']
    with research.sessions() as s:
        order = s.scalar(select(ResearchReportOrder))
        assert order.captured_amount == Decimal('0.75') and order.refunded_amount == 0
        assert s.get(TranscriptionBillingAccount, 1).balance == Decimal('99.25')
        assert s.get(TranscriptionBillingAccount, 1).used_seconds == 1000
        assert s.scalar(select(func.count(BillingTransaction.id))) == 1
    assert research.engine.record_success.call_count == 2
    research.engine.record_failure.assert_not_called()


def test_independent_api_preserves_role_and_disabled_access(research):
    rid, _ = purchase(research)
    research.client.cookies.set('session', research.tokens['analyst'])
    for path in ['/api/research', '/api/research-settings', f'/api/research/{rid}']:
        assert research.client.get(path).status_code == 403
    research.client.cookies.set('session', research.tokens['supervisor'])
    assert research.client.get(f'/api/research/{rid}').status_code == 200
    assert research.client.post('/api/research-settings', json={'price_per_minute':1}).status_code == 403
    assert research.client.post('/api/research-settings', json={'enabled':False}).status_code == 200
    assert research.client.get('/api/research').status_code == 404
    research.client.cookies.clear()
    assert research.client.get('/api/research-settings').status_code == 401

def test_research_call_limit_is_persistent_and_enforced(research):
    settings='/api/research-settings'
    saved=research.client.post(settings,json={'max_calls':1})
    assert saved.status_code==200 and saved.json()['max_calls']==1
    assert research.client.get(settings).json()['max_calls']==1
    quote=research.client.post('/api/research/preview',json=PERIOD).json()
    assert quote['max_calls']==1 and quote['too_large'] and quote['call_count']==2
    payload=dict(name='Проверка лимита',question='Почему клиенты недовольны?',paid_service_consent=True,
                 idempotency_key=uuid4().hex,scope_hash=quote['scope_hash'],quote_hash=quote['quote_hash'],**PERIOD)
    assert research.client.post('/api/research',json=payload).status_code==422
    for value in [0,-1,100001,1.5,True,None,'abc']:
        assert research.client.post(settings,json={'max_calls':value}).status_code==422
    assert research.client.post(settings,json={'max_calls':50000}).status_code==200
    assert not research.client.post('/api/research/preview',json=PERIOD).json()['too_large']
    research.client.cookies.set('session',research.tokens['supervisor'])
    assert not research.client.get(settings).json()['can_edit_max_calls']
    assert research.client.post(settings,json={'max_calls':2}).status_code==403


@pytest.mark.parametrize('busy', ['analysis','classification','historical','profile','disabled','circuit'])
def test_worker_preserves_priority_and_pauses_without_claiming(research, reports, monkeypatch, busy):
    rid, _ = purchase(research)
    if busy == 'historical': historical_order(reports)
    with research.sessions() as s:
        if busy == 'analysis': s.add(AnalysisJob(call_id=research.ids.first, priority=10))
        if busy == 'classification': s.add(ReportClassificationJob(call_id=research.ids.first))
        if busy == 'profile': s.add(OperatorProfileJob(operator_id=research.ids.anna))
        if busy == 'disabled': setset(s, 'research_enabled', '0')
        s.commit()
    run_worker(research, monkeypatch, pause=30 if busy == 'circuit' else 0)
    research.engine.request_ai.assert_not_awaited()
    with research.sessions() as s:
        assert s.get(ResearchReport, rid).status == 'classification_queued'
        assert all(x.attempts == 0 for x in s.scalars(select(ResearchReportCall)))
        assert s.get(TranscriptionBillingAccount, 1).balance == Decimal('98.50' if busy=='historical' else '99.25')


def test_long_call_resumes_saved_fragments_with_new_pipeline_and_unchanged_snapshot(research, monkeypatch):
    original = ('Начало разговора. '*650)+('Обсуждение деталей. '*650)+'Конец разговора.'
    with research.sessions() as s: s.get(Call, research.ids.first).transcript = original; s.commit()
    rid, _ = purchase(research); submitted=[]
    async def respond(s, stage, system, prompt):
        release_db_connection(s); jobs=json.loads(prompt.split('ДАННЫЕ: ',1)[1]); submitted.extend(jobs)
        return {'results':[result(j['call_id'], 'irrelevant') for j in jobs]}
    research.engine.request_ai.side_effect = respond
    run_worker(research, monkeypatch)
    with research.sessions() as s:
        item = s.scalar(select(ResearchReportCall).where(ResearchReportCall.source_call_id == research.ids.first))
        assert s.get(ResearchAnalysis, item.id).cursor > 0 and item.status == 'queued'
        s.get(Call, research.ids.first).transcript = 'Изменённый исходник'; s.commit()
    research.pipeline = ResearchPipeline(research.engine, research.billing)
    for _ in range(10):
        with research.sessions() as s:
            if s.get(ResearchReport, rid).status == 'summarizing': break
        run_worker(research, monkeypatch)
    with research.sessions() as s:
        assert s.get(ResearchReport, rid).processed_count == 2
        assert all(x.snapshot_text == '' for x in s.scalars(select(ResearchAnalysis)))
    parts=[j['content'] for j in submitted if j['call_id']==research.ids.first and j['mode']=='fragment']
    assert parts[0]+''.join(part[v2.CHUNK_OVERLAP:] for part in parts[1:]) == original
    assert any(j['mode']=='reconcile' for j in submitted)


@pytest.mark.parametrize('action', ['delete','new_generation'])
def test_late_ai_cannot_restore_cancelled_or_reclaimed_work(research, monkeypatch, action):
    rid, _ = purchase(research)
    async def stale_reply(s, stage, system, prompt):
        release_db_connection(s)
        if action == 'delete': assert research.client.delete(f'/api/research/{rid}').status_code == 200
        else:
            with research.sessions() as other:
                row=other.get(ResearchReport,rid); row.generation+=1; row.stage='New lease'; other.commit()
        return {'results':[result(research.ids.first), result(research.ids.second)]}
    research.engine.request_ai.side_effect=stale_reply
    run_worker(research, monkeypatch)
    with research.sessions() as s:
        assert s.scalar(select(func.count(ResearchFinding.id))) == 0
        row=s.get(ResearchReport,rid)
        if action == 'delete':
            assert row is None
            assert s.scalar(select(func.count(ResearchAnalysis.item_id))) == 0
            order=s.scalar(select(ResearchReportOrder))
            assert order.status == 'cancelled' and order.research_report_id is None
            assert order.refunded_amount == Decimal('0.75')
            assert s.get(TranscriptionBillingAccount,1).balance == 100
        else:
            assert row.stage == 'New lease'
            assert s.get(TranscriptionBillingAccount,1).balance == Decimal('99.25')


def test_final_failed_call_refunds_only_unprocessed_duration_once(research, monkeypatch):
    rid, _ = purchase(research)
    with research.sessions() as s:
        item=s.scalar(select(ResearchReportCall).where(ResearchReportCall.source_call_id == research.ids.second))
        item.attempts=RESEARCH_MAX_ATTEMPTS-1; s.commit()
    async def omit_one(s, stage, system, prompt):
        release_db_connection(s)
        return {'summary':'Частичный результат'} if stage=='research_summary' else {'results':[result(research.ids.first)]}
    research.engine.request_ai.side_effect=omit_one
    run_worker(research, monkeypatch); run_worker(research, monkeypatch)
    with research.sessions() as s:
        report=s.get(ResearchReport,rid); order=s.scalar(select(ResearchReportOrder))
        assert report.status=='ready_partial' and report.failed_count==1
        assert order.captured_amount==Decimal('0.25') and order.refunded_amount==Decimal('0.50')
        research.billing._settle_research_order(s,report); s.commit()
        assert s.get(TranscriptionBillingAccount,1).balance==Decimal('99.75')
        assert s.scalar(select(func.count(BillingTransaction.id)).where(BillingTransaction.kind=='research_report_refund'))==1
    assert research.client.post(f'/api/research/{rid}/retry',json={}).status_code==409


def test_worker_recovers_stale_lease_and_keeps_shared_ai_failure_accounting(research, monkeypatch):
    rid, _ = purchase(research)
    with research.sessions() as s:
        report=s.get(ResearchReport,rid); report.status='classifying'; report.updated_at=datetime.utcnow()-timedelta(days=1)
        for item in s.scalars(select(ResearchReportCall)):
            item.status='processing'; item.updated_at=report.updated_at
        s.commit()
    research.engine.request_ai.side_effect=RuntimeError('test outage')
    run_worker(research, monkeypatch)
    research.engine.record_failure.assert_called_once(); research.engine.record_success.assert_not_called()
    with research.sessions() as s:
        assert s.get(ResearchReport,rid).status=='classification_queued'
        for item in s.scalars(select(ResearchReportCall)):
            assert item.status=='queued' and 'test outage' in item.last_error and item.available_at>datetime.utcnow()
        assert s.get(TranscriptionBillingAccount,1).balance==Decimal('99.25')


def test_legacy_pipeline_keeps_discovery_approval_classification_and_settlement(research, monkeypatch):
    rid, _ = purchase(research)
    with research.sessions() as s:
        row=s.get(ResearchReport,rid); row.pipeline_version=1; row.status='discovery_queued'
        for item in s.scalars(select(ResearchReportCall)): item.status='pending'
        s.commit()
    categories=[{'name':'Недовольство','description':'Негатив клиента'},{'name':'Благодарность','description':'Позитив клиента'}]
    async def respond(s, stage, system, prompt):
        release_db_connection(s)
        if stage=='research_discovery': return {'categories':categories}
        if stage=='research_summary': return {'summary':'Legacy summary'}
        return {'results':[{'call_id':cid,'relevant':True,'category_key':'c1','evidence':'Я недоволен, очень плохо.',
                            'reason':'Негатив','confidence':.95} for cid in [research.ids.first,research.ids.second]]}
    research.engine.request_ai.side_effect=respond
    run_worker(research, monkeypatch)
    assert research.client.get(f'/api/research/{rid}/status').json()['status']=='awaiting_categories'
    approved=research.client.post(f'/api/research/{rid}/categories/approve',json={'categories':categories})
    assert approved.status_code==200, approved.text
    run_worker(research, monkeypatch); run_worker(research, monkeypatch)
    with research.sessions() as s:
        assert s.get(ResearchReport,rid).status=='ready'
        assert s.scalar(select(ResearchReportOrder)).captured_amount==Decimal('0.75')
        assert s.get(TranscriptionBillingAccount,1).balance==Decimal('99.25')
    assert research.engine.record_success.call_count==3


@pytest.mark.skipif(not os.getenv('CALLMIND_TEST_POSTGRES_URL'), reason='Requires PostgreSQL row locks')
def test_worker_skips_research_locked_by_another_transaction(research, monkeypatch):
    rid, _ = purchase(research)
    with research.sessions() as owner:
        row=owner.scalar(select(ResearchReport).where(ResearchReport.id==rid).with_for_update())
        run_worker(research, monkeypatch)
        assert row.status=='classification_queued'
    research.engine.request_ai.assert_not_awaited()


@pytest.mark.parametrize('role,expected', [('web',0),('worker',1),('all',1)])
def test_startup_keeps_single_research_worker_in_worker_roles(research, monkeypatch, role, expected):
    from app import main as legacy
    monkeypatch.setenv('PROCESS_ROLE',role); monkeypatch.setattr(legacy.application_lifecycle, 'session_factory',research.sessions)
    for name in ['init_search_index','maintain_postgres_schema','_start_poll','complete_callback_tasks_backfill']:
        monkeypatch.setattr(legacy.startup_workers if name=='_start_poll' else lifecycle, name,Mock(return_value=0))
    monkeypatch.setattr(lifecycle, 'recover_historical_report_queue',Mock(return_value=(0,0)))
    started=[]
    def schedule(coroutine): started.append(coroutine.cr_code.co_name); coroutine.close()
    monkeypatch.setattr(asyncio,'create_task',schedule)
    asyncio.run(legacy.seed())
    assert started.count('run_research_worker')==expected
