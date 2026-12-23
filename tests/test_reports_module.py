"""Report API, payments and durable workers in isolated SQLite/PostgreSQL databases."""
import asyncio
import json
import os
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text, func
from sqlalchemy.orm import sessionmaker

from app.modules.application import lifecycle
from app.core.database import db, release_db_connection
from app.models import Base, User, Operator, Call, TranscriptionBillingAccount, BillingTransaction, AnalysisJob
from app.modules.identity.auth import token
from app.modules.settings.service import getset, setset
from app.modules.reports.api import create_router
from app.modules.reports.billing import ReportBilling
from app.modules.reports.classification import ReportClassifier
from app.modules.reports.models import Report, ReportCall, ReportClassificationJob, HistoricalReportOrder, HistoricalReportOrderCall
from app.modules.reports.queue import enqueue_report_classification, monitored_reports_for_call, recover_historical_report_queue, recover_stale_historical_report_leases
from app.modules.reports.service import ReportService
from app.modules.reports import worker

TODAY = date(2026, 12, 23)
PERIOD = {'date_from': '2026-12-20', 'date_to': '2026-12-22'}


@pytest.fixture
def reports(tmp_path):
    # The existing billing domain supplies its real arithmetic and account callback.
    from app import main as legacy
    url = os.getenv('CALLMIND_TEST_POSTGRES_URL'); admin_engine = None
    if url:
        schema = 'reports_test_' + uuid4().hex; admin_engine = create_engine(url)
        with admin_engine.begin() as conn: conn.execute(text('CREATE SCHEMA ' + schema))
        engine = create_engine(url, connect_args={'options': '-csearch_path=' + schema})
    else:
        engine = create_engine('sqlite:///' + (tmp_path / 'reports.sqlite3').as_posix(), connect_args={'check_same_thread': False})
    sessions = sessionmaker(engine, expire_on_commit=False); Base.metadata.create_all(engine)
    with sessions() as s:
        ops = [Operator(name='Anna'), Operator(name='Boris')]; s.add_all(ops); s.flush()
        users = [User(email=role+'@example.test', name=role, role=role, active=True, password_hash='unused',
                      permissions_json=json.dumps({'operator_ids': [ops[0].id]})) for role in ['admin', 'supervisor', 'analyst']]
        calls = [Call(external_id=f'report-{i}', operator_id=op.id, started_at=datetime(2026, 12, 21, 10+i),
                      duration=seconds, transcript='Клиент: Я недоволен, очень плохо.', status='processed',
                      analysis_progress=100, analysis_version=4, target=True, quality_eligible=True, custom_score=8)
                 for i, (op, seconds) in enumerate(zip(ops, [60, 120]))]
        s.add_all(users+calls)
        s.add(TranscriptionBillingAccount(id=1, balance=Decimal('100'), configured=True,
              price_within_limit=Decimal('0.33'), price_over_limit=Decimal('0.50'), period_start=TODAY,
              next_renewal_date=date(2090, 1, 1), renewal_day=1, used_seconds=1000))
        report = Report(name='Недовольство', description='Негатив клиента')
        s.add_all([report, Report(name='System', description='Ignored', system=True)]); s.flush()
        s.add(ReportCall(report_id=report.id, call_id=calls[0].id, reason='Old reason'))
        for key, value in {'deepseek_api_key':'test-key','historical_reports_enabled':'1','historical_report_price_per_minute':'0.25',
                           'extra_report_price_per_minute':'0.50','reports_limit':'10'}.items(): setset(s, key, value)
        s.commit(); tokens = {u.role: token(u) for u in users}
        ids = SimpleNamespace(report=report.id, first=calls[0].id, second=calls[1].id, anna=ops[0].id)
    billing = ReportBilling(replace(legacy.report_billing.dependencies, today=lambda: TODAY))
    classifier = ReportClassifier(billing, company_context=lambda s: {'type':'Тест','description':''}, system_prompt=legacy.SYSTEM_PROMPT)
    service = ReportService(billing)
    def session_dependency():
        with sessions() as s: yield s
    app = FastAPI(); app.include_router(create_router(service)); app.dependency_overrides[db] = session_dependency
    client = TestClient(app); client.cookies.set('session', tokens['admin'])
    try: yield SimpleNamespace(client=client, sessions=sessions, billing=billing, classifier=classifier, service=service, ids=ids, tokens=tokens)
    finally:
        client.close(); engine.dispose()
        if admin_engine:
            with admin_engine.begin() as conn: conn.execute(text('DROP SCHEMA ' + schema + ' CASCADE'))
            admin_engine.dispose()


def historical_order(reports, **overrides):
    quote = reports.client.post('/api/reports/historical/quote', json=PERIOD)
    assert quote.status_code == 200, quote.text
    payload = dict(name='History', description='Недовольство', paid_service_consent=True, continue_new_calls=True,
                   idempotency_key=uuid4().hex, quote_hash=quote.json()['quote_hash'], **PERIOD)
    payload.update(overrides)
    response = reports.client.post('/api/reports/historical', json=payload)
    assert response.status_code == 200, response.text
    return response.json(), payload


async def stop_at_sleep(delay): raise asyncio.CancelledError


def run_worker(reports, monkeypatch, historical=False):
    monkeypatch.setattr(worker.asyncio, 'sleep', stop_at_sleep)
    coroutine = (worker.run_historical_worker(reports.billing, reports.classifier, pause_remaining=lambda: 0, session_factory=reports.sessions)
                 if historical else worker.run_classification_worker(reports.billing, reports.classifier, session_factory=reports.sessions))
    with pytest.raises(asyncio.CancelledError): asyncio.run(coroutine)


def test_catalog_detail_and_calls_preserve_pagination_and_analyst_scope(reports):
    client = reports.client; rid = reports.ids.report
    assert len(client.get('/api/reports').json()) == 1
    page = client.get('/api/reports?page=100&page_size=1').json()
    assert (page['page'], page['total'], page['items'][0]['count']) == (1, 1, 1)
    detail = client.get(f'/api/reports/{rid}').json()
    assert detail['count'] == 1 and detail['analytics']['all_calls'] == 2
    assert 'analytics' not in client.get(f'/api/reports/{rid}?metadata_only=true').json()
    assert client.get(f'/api/reports/{rid}/calls?page=1').json()['total'] == 1
    client.cookies.set('session', reports.tokens['analyst'])
    assert client.get(f'/api/reports/{rid}').json()['analytics']['all_calls'] == 1
    assert client.get('/api/reports/creation-info').status_code == 403
    assert client.post('/api/reports', json={'name':'X','description':'Y'}).status_code == 403
    client.cookies.clear()
    assert client.get('/api/reports').status_code == 401
    assert client.get(f'/api/reports/{rid}').status_code == 401


def test_live_creation_is_idempotent_and_queues_initial_history_once(reports):
    payload = dict(name='Live', description='Негатив', idempotency_key=uuid4().hex)
    response = reports.client.post('/api/reports', json=payload)
    assert response.status_code == 200, response.text
    assert response.json()['queued_calls'] == 2 and response.json()['paid'] is False
    repeat = reports.client.post('/api/reports', json=payload).json()
    assert repeat['id'] == response.json()['id'] and repeat['replayed'] is True
    assert reports.client.post('/api/reports', json={**payload, 'description':'Changed'}).status_code == 409
    with reports.sessions() as s:
        assert s.scalar(select(func.count(ReportClassificationJob.id))) == 2
        assert s.scalar(select(func.count(BillingTransaction.id))) == 0


def test_paid_report_consent_and_insufficient_balance_do_not_create_report(reports):
    with reports.sessions() as s:
        setset(s, 'reports_limit', '1'); s.get(TranscriptionBillingAccount, 1).balance = Decimal('0.1'); s.commit()
    payload = dict(name='Paid', description='Негатив', idempotency_key=uuid4().hex)
    assert reports.client.post('/api/reports', json=payload).status_code == 422
    assert reports.client.post('/api/reports', json={**payload, 'paid_service_consent':True}).status_code == 409
    with reports.sessions() as s:
        assert s.scalar(select(func.count(Report.id)).where(Report.system == False)) == 1
        assert s.scalar(select(func.count(ReportClassificationJob.id))) == 0


def test_historical_purchase_replay_snapshot_and_financial_redaction(reports):
    data, payload = historical_order(reports); order_id = data['order']['id']; rid = data['report_id']
    assert data['order']['amount'] == 0.75
    replay = reports.client.post('/api/reports/historical', json=payload).json()
    assert replay['replayed'] is True and replay['order']['id'] == order_id
    assert reports.client.post('/api/reports/historical', json={**payload,'description':'Changed'}).status_code == 409
    with reports.sessions() as s:
        assert s.get(TranscriptionBillingAccount, 1).balance == Decimal('99.25')
        assert s.get(TranscriptionBillingAccount, 1).used_seconds == 1000
        assert s.scalar(select(func.count(BillingTransaction.id))) == 1
        assert set(s.scalars(select(HistoricalReportOrderCall.call_id))) == {reports.ids.first, reports.ids.second}
        old = s.get(Call, reports.ids.first)
        assert rid not in {r.id for r in monitored_reports_for_call(s, old)}
        new = Call(external_id='later', started_at=datetime(2026,12,23)); s.add(new); s.flush()
        assert rid in {r.id for r in monitored_reports_for_call(s, new)}
    reports.client.cookies.set('session', reports.tokens['analyst'])
    public = reports.client.get(f'/api/reports/{rid}/historical-status').json()
    assert public['status'] == 'queued' and 'amount' not in public and 'requested_by' not in public
    assert reports.client.get('/api/historical-report-orders').status_code == 403


def test_historical_quote_rechecks_cohort_before_purchase(reports):
    quote = reports.client.post('/api/reports/historical/quote', json=PERIOD).json()
    with reports.sessions() as s: s.get(Call, reports.ids.first).duration = 999; s.commit()
    response = reports.client.post('/api/reports/historical', json={**PERIOD,'name':'History','description':'Fixture',
        'quote_hash':quote['quote_hash'],'idempotency_key':uuid4().hex,'paid_service_consent':True})
    assert response.status_code == 409
    with reports.sessions() as s:
        assert s.get(TranscriptionBillingAccount, 1).balance == 100
        assert s.scalar(select(func.count(HistoricalReportOrder.id))) == 0


def test_classification_worker_charges_paid_report_exactly_once(reports, monkeypatch):
    with reports.sessions() as s:
        report = s.get(Report, reports.ids.report); report.paid_over_limit = True; report.price_per_minute = Decimal('0.5')
        enqueue_report_classification(s, s.get(Call, reports.ids.first)); s.commit()
    classify = AsyncMock(return_value=[{'id': reports.ids.report, 'match':True,'reason':'New reason'}])
    monkeypatch.setattr(reports.classifier, 'classify_reports', classify)
    run_worker(reports, monkeypatch)
    with reports.sessions() as s:
        assert s.scalar(select(ReportCall.reason)) == 'New reason'
        assert s.scalar(select(func.count(ReportClassificationJob.id))) == 0
        assert s.get(TranscriptionBillingAccount, 1).balance == Decimal('99.5')
        enqueue_report_classification(s, s.get(Call, reports.ids.first)); s.commit()
    run_worker(reports, monkeypatch)
    with reports.sessions() as s:
        assert s.get(TranscriptionBillingAccount, 1).balance == Decimal('99.5')
        assert s.scalar(select(func.count(BillingTransaction.id))) == 1


@pytest.mark.parametrize('attempts,status', [(0,'queued'), (2,'failed')])
def test_classification_worker_preserves_retries_without_charging_failed_ai(reports, monkeypatch, attempts, status):
    with reports.sessions() as s:
        s.add(ReportClassificationJob(call_id=reports.ids.first, attempts=attempts)); s.commit()
    monkeypatch.setattr(reports.classifier, 'classify_reports', AsyncMock(side_effect=RuntimeError('test outage')))
    run_worker(reports, monkeypatch)
    with reports.sessions() as s:
        job = s.scalar(select(ReportClassificationJob))
        assert job.status == status and job.attempts == attempts+1 and 'test outage' in job.last_error
        assert s.scalar(select(func.count(BillingTransaction.id))) == 0
        assert s.scalar(select(ReportCall.reason)) == 'Old reason'


def test_historical_worker_finishes_snapshot_with_original_reserved_price(reports, monkeypatch):
    data, _ = historical_order(reports); oid = data['order']['id']; rid = data['report_id']
    with reports.sessions() as s: setset(s, 'historical_report_price_per_minute', '99'); s.commit()
    monkeypatch.setattr(reports.classifier, 'classify_historical_report_batch', AsyncMock(return_value={reports.ids.first:'Matched'}))
    run_worker(reports, monkeypatch, historical=True)
    with reports.sessions() as s:
        order = s.get(HistoricalReportOrder, oid)
        assert order.status == 'ready' and order.processed_count == 2 and order.matched_count == 1
        assert order.captured_amount == Decimal('0.75') and order.refunded_amount == 0
        assert list(s.scalars(select(ReportCall.call_id).where(ReportCall.report_id == rid))) == [reports.ids.first]


def test_historical_worker_refunds_only_unprocessed_part_after_final_failure(reports, monkeypatch):
    data, _ = historical_order(reports); oid = data['order']['id']
    with reports.sessions() as s:
        items = s.scalars(select(HistoricalReportOrderCall).order_by(HistoricalReportOrderCall.id)).all()
        items[0].status = 'done'; items[0].matched = True
        items[1].attempts = worker.HISTORICAL_REPORT_MAX_ATTEMPTS-1; s.commit()
    monkeypatch.setattr(reports.classifier, 'classify_historical_report_batch', AsyncMock(side_effect=RuntimeError('test outage')))
    run_worker(reports, monkeypatch, historical=True)
    with reports.sessions() as s:
        order = s.get(HistoricalReportOrder, oid)
        assert order.status == 'ready_partial' and order.captured_amount == Decimal('0.25') and order.refunded_amount == Decimal('0.50')
        assert s.get(TranscriptionBillingAccount, 1).balance == Decimal('99.75')
        reports.billing._refund_historical_order(s, order, 'repeated recovery'); s.commit()
        assert s.get(TranscriptionBillingAccount, 1).balance == Decimal('99.75')
        assert s.scalar(select(func.count(BillingTransaction.id)).where(BillingTransaction.kind == 'historical_report_refund')) == 1


def test_deletion_during_ai_wait_cannot_restore_cancelled_order_or_matches(reports, monkeypatch):
    data, _ = historical_order(reports); oid = data['order']['id']; rid = data['report_id']
    async def cancel_during_request(s, report, calls):
        release_db_connection(s)
        with reports.sessions() as other:
            user = other.scalar(select(User).where(User.role == 'admin'))
            result = reports.service.report_del(rid, u=user, s=other)
            assert result['cancelled'] and result['refunded_amount'] == 0.75
        return {reports.ids.first:'Stale result'}
    monkeypatch.setattr(reports.classifier, 'classify_historical_report_batch', cancel_during_request)
    run_worker(reports, monkeypatch, historical=True)
    with reports.sessions() as s:
        order = s.get(HistoricalReportOrder, oid)
        assert order.status == 'cancelled' and order.report_id is None
        assert s.get(Report, rid) is None and s.get(TranscriptionBillingAccount, 1).balance == 100
        assert s.scalar(select(func.count(ReportCall.id)).where(ReportCall.report_id == rid)) == 0
        assert s.scalar(select(func.count(HistoricalReportOrderCall.id))) == 0


@pytest.mark.parametrize('busy', ['analysis','classification'])
def test_historical_worker_yields_to_live_analysis_and_report_queue(reports, monkeypatch, busy):
    historical_order(reports)
    with reports.sessions() as s:
        s.add(AnalysisJob(call_id=reports.ids.first, priority=10) if busy=='analysis' else ReportClassificationJob(call_id=reports.ids.first)); s.commit()
    classify = AsyncMock(side_effect=AssertionError('busy queue must not be processed'))
    monkeypatch.setattr(reports.classifier, 'classify_historical_report_batch', classify)
    run_worker(reports, monkeypatch, historical=True)
    classify.assert_not_awaited()
    with reports.sessions() as s: assert s.scalar(select(HistoricalReportOrder.status)) == 'queued'


def test_lease_and_restart_recovery_preserve_snapshot(reports):
    data, _ = historical_order(reports); oid = data['order']['id']; now = datetime.utcnow()
    with reports.sessions() as s:
        order = s.get(HistoricalReportOrder, oid); order.status = 'processing'; order.updated_at = now-timedelta(days=1)
        items = s.scalars(select(HistoricalReportOrderCall)).all()
        for item in items: item.status='processing'; item.updated_at=now-timedelta(days=1)
        s.commit()
        assert recover_stale_historical_report_leases(s, now) == (1,2)
        assert order.reserved_amount == Decimal('0.75')
        s.refresh(order)
        order.status='processing'
        for item in items: s.refresh(item); item.status='processing'
        s.commit()
        assert recover_historical_report_queue(s) == (1,2)


def test_backfill_runs_once_and_records_existing_version_marker(reports, monkeypatch):
    backfill = AsyncMock(); monkeypatch.setattr(reports.classifier, 'backfill_report', backfill)
    asyncio.run(worker.backfill_existing_reports_once(reports.classifier, session_factory=reports.sessions))
    asyncio.run(worker.backfill_existing_reports_once(reports.classifier, session_factory=reports.sessions))
    backfill.assert_awaited_once()
    with reports.sessions() as s: assert getset(s, 'report_classifier_version') == '4'


@pytest.mark.skipif(not os.getenv('CALLMIND_TEST_POSTGRES_URL'), reason='Requires PostgreSQL row locks')
@pytest.mark.parametrize('historical', [False, True])
def test_workers_skip_jobs_locked_by_another_transaction(reports, monkeypatch, historical):
    if historical: historical_order(reports)
    else:
        with reports.sessions() as s: enqueue_report_classification(s, s.get(Call, reports.ids.first)); s.commit()
    classify = AsyncMock(side_effect=AssertionError('locked job must not be processed'))
    monkeypatch.setattr(reports.classifier, 'classify_historical_report_batch' if historical else 'classify_reports', classify)
    model = HistoricalReportOrder if historical else ReportClassificationJob
    with reports.sessions() as owner:
        row = owner.scalar(select(model).with_for_update())
        run_worker(reports, monkeypatch, historical=historical)
        assert row.status == 'queued'
    classify.assert_not_awaited()


@pytest.mark.parametrize('role,expected', [('web',0),('worker',1),('all',1)])
def test_startup_keeps_single_report_workers_in_worker_roles(reports, monkeypatch, role, expected):
    from app import main as legacy
    monkeypatch.setenv('PROCESS_ROLE', role); monkeypatch.setattr(legacy.application_lifecycle, 'session_factory', reports.sessions)
    for name in ['init_search_index','maintain_postgres_schema','_start_poll','backfill_microphone_conversations','complete_callback_tasks_backfill']:
        monkeypatch.setattr(legacy.startup_workers if name=='_start_poll' else lifecycle, name, Mock(return_value=0))
    monkeypatch.setattr(lifecycle, 'recover_historical_report_queue', Mock(return_value=(0,0)))
    started=[]
    def schedule(coroutine): started.append(coroutine.cr_code.co_name); coroutine.close()
    monkeypatch.setattr(asyncio, 'create_task', schedule)
    asyncio.run(legacy.seed())
    for name in ['run_historical_worker','run_classification_worker','backfill_existing_reports_once']:
        assert started.count(name) == expected
