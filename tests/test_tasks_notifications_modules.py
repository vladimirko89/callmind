"""Standalone domain flows on SQLite and isolated PostgreSQL schemas; no external sends."""
import asyncio
import json
import os
from datetime import datetime, timedelta
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.core.database import db
from app.models import Base, Call, User, Operator, AnalysisJob
from app.modules.identity.auth import token
from app.modules.settings.service import setset
from app.modules.tasks import service as tasks
from app.modules.tasks.api import create_router as task_router
from app.modules.tasks.models import Task, TaskStatusHistory
from app.modules.notifications import triggers, telegram
from app.modules.notifications.models import Trigger, Notification
from app.modules.notifications.api import create_router as notification_router
from app.modules.notifications.trigger_api import create_router as trigger_router
from app.modules.notifications.telegram_api import create_router as telegram_router


@pytest.fixture
def domain(tmp_path):
    url = os.getenv('CALLMIND_TEST_POSTGRES_URL')
    admin_engine = None
    if url:
        schema = 'domain_test_' + uuid4().hex
        admin_engine = create_engine(url)
        with admin_engine.begin() as conn:
            conn.execute(text('CREATE SCHEMA ' + schema))
        engine = create_engine(url, connect_args={'options': '-csearch_path=' + schema})
    else:
        engine = create_engine('sqlite:///' + (tmp_path / 'domains.sqlite3').as_posix(),
                               connect_args={'check_same_thread': False})
    sessions = sessionmaker(engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    telegram.Base.metadata.create_all(engine)
    with sessions() as s:
        # Let both databases advance their sequences before later service inserts.
        users = [User(email=f'{i}@example.test', name=role, role=role,
                      password_hash='unused', active=True,
                      permissions_json=json.dumps({'operator_ids': [1]}))
                 for i, role in [(1, 'admin'), (2, 'supervisor'), (3, 'analyst')]]
        s.add_all(users)
        s.add_all([Operator(name=f'Operator {i}') for i in (1, 2)])
        s.flush()
        now = datetime.utcnow()
        s.add_all([Call(external_id=f'domain-{i}', operator_id=i,
                       phone=f'7999000000{i}', started_at=now-timedelta(hours=1),
                       status='processed', analysis_version=1, analysis_progress=100,
                       transcript='Оператор: Я вам обязательно перезвоню завтра и сообщу результат.', duration=60)
                   for i in (1, 2)])
        s.add(Trigger(name='Результат', description='Обещан результат'))
        s.flush()
        s.add_all([Notification(trigger_id=1, call_id=i, title='Результат', body='Обещали перезвонить') for i in (1, 2)])
        s.commit()
        tokens = {u.id: token(u) for u in users}

    def session_dependency():
        with sessions() as s:
            yield s

    history = partial(triggers.trigger_check_history_job, session_factory=sessions,
                      company_context=lambda s: {'type': 'Тест', 'description': ''}, system_prompt='Тест')
    app = FastAPI()
    app.include_router(task_router(group_operator_ids=lambda s, group_id=0: [1, 2]))
    app.include_router(notification_router(apply_group_filter=lambda query, s, group_id=0: query))
    app.include_router(trigger_router(trigger_check_history_job=history))
    app.include_router(telegram_router(database_engine=engine, session_factory=sessions))
    app.dependency_overrides[db] = session_dependency
    client = TestClient(app)
    client.cookies.set('session', tokens[1])
    try:
        yield SimpleNamespace(app=app, client=client, sessions=sessions, tokens=tokens, history=history)
    finally:
        client.close()
        engine.dispose()
        if admin_engine:
            with admin_engine.begin() as conn:
                conn.execute(text('DROP SCHEMA ' + schema + ' CASCADE'))
            admin_engine.dispose()


def test_task_api_preserves_duplicates_permissions_and_history(domain):
    c = domain.client
    first = c.post('/api/tasks', json={'call_id': 1}).json()
    assert first['existing'] is False
    duplicate = c.post('/api/tasks', json={'call_id': 1, 'description': 'Обновлено'}).json()
    assert duplicate == {'id': first['id'], 'existing': True}
    c.cookies.set('session', domain.tokens[3])
    assert c.post('/api/tasks', json={'call_id': 2}).status_code == 403
    assert c.patch(f"/api/tasks/{first['id']}", json={'status': 'done'}).json()['status'] == 'done'
    assert c.delete(f"/api/tasks/{first['id']}").status_code == 403
    assert c.patch(f"/api/tasks/{first['id']}", json={'status': 'active'}).status_code == 403
    c.cookies.set('session', domain.tokens[1])
    assert c.patch(f"/api/tasks/{first['id']}", json={'status': 'active'}).status_code == 200
    history = c.get(f"/api/tasks/{first['id']}/history").json()
    assert {row['source'] for row in history} == {'manual_created', 'duplicate_updated', 'analyst_completed', 'manager'}
    assert c.get('/api/tasks', params={'view': 'active', 'page': 1}).json()['total'] == 1
    with domain.sessions() as s:
        setset(s, 'tasks_enabled', '0'); s.commit()
    assert c.get('/api/tasks').status_code == 404


def test_callback_creation_and_following_contact_close_the_same_task(domain):
    callback = dict(needed=True, responsible_party='operator', kind='personal_callback',
                    explicit_commitment=True, confidence=0.9,
                    evidence='Я вам обязательно перезвоню завтра', reason='Сообщить результат')
    with domain.sessions() as s:
        call = s.get(Call, 1)
        task = tasks.create_verified_callback_task(s, call, callback)
        s.flush()
        assert tasks.create_verified_callback_task(s, call, callback).id == task.id
        later = Call(external_id='domain-followup', phone=call.phone, operator_id=1,
                     started_at=call.started_at+timedelta(minutes=30), status='processed',
                     analysis_version=2, analysis_progress=100, duration=60,
                     transcript='Обсудили результат проверки с клиентом, вопрос полностью решён.')
        s.add(later); s.flush()
        assert tasks.complete_callback_tasks(s, later) == 1
        assert tasks.complete_callback_tasks(s, later) == 0
        s.commit()
        assert task.completed_by_call_id == later.id
        assert task.closure_reason == 'contact_occurred'
        assert s.scalar(select(TaskStatusHistory).where(TaskStatusHistory.task_id == task.id,
                                                       TaskStatusHistory.source == 'system_call'))
    response = domain.client.get('/api/calls/1/auto-task')
    assert response.status_code == 200
    assert response.json()['status'] == 'done'


def test_notifications_preserve_operator_scope_filters_and_manager_deletion(domain):
    c = domain.client
    c.cookies.set('session', domain.tokens[3])
    result = c.get('/api/notifications', params={'page': 1, 'q': 'Результат'}).json()
    assert result['total'] == result['call_count'] == 1
    assert result['items'][0]['call_id'] == 1
    assert c.delete('/api/notifications/1').status_code == 403
    assert c.get('/api/notifications', params={'date_from': 'bad'}).status_code == 422
    c.cookies.set('session', domain.tokens[2])
    assert c.delete('/api/notifications/1').status_code == 200
    assert c.delete('/api/triggers/1/notifications').json() == {'ok': True, 'deleted': 1}
    assert c.get('/api/notifications').json() == []


def test_trigger_history_keeps_progress_and_skips_duplicate_notifications(domain, monkeypatch):
    with domain.sessions() as s:
        setset(s, 'deepseek_api_key', 'fake-test-key')
        s.delete(s.get(Notification, 2)); s.commit()
    response = SimpleNamespace(raise_for_status=lambda: None,
                               json=lambda: {'choices': [{'message': {'content': json.dumps({'match': True, 'reason': 'Проверено'})}}]})
    request = AsyncMock(return_value=response)
    monkeypatch.setattr(triggers.deepseek_budget, 'tracked_post', request)
    asyncio.run(domain.history(1, 3))
    assert request.await_count == 1
    with domain.sessions() as s:
        trigger = s.get(Trigger, 1)
        assert (trigger.backfill_status, trigger.backfill_progress, trigger.backfill_matched) == ('done', 100, 1)
        assert len(s.scalars(select(Notification)).all()) == 2
        assert s.scalars(select(telegram.Delivery)).all() == []


def test_trigger_history_reports_missing_key_without_network(domain, monkeypatch):
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    request = AsyncMock(side_effect=AssertionError('unexpected network request'))
    monkeypatch.setattr(triggers.deepseek_budget, 'tracked_post', request)
    asyncio.run(domain.history(1))
    with domain.sessions() as s:
        assert s.get(Trigger, 1).backfill_status == 'error'
    request.assert_not_awaited()


def enqueue_delivery(domain):
    with domain.sessions() as s:
        call = s.get(Call, 1)
        config = telegram.config(s)
        config.enabled = True; config.token = '12345:' + 'x'*25; config.chat_id = '-1'
        config.since = call.started_at-timedelta(days=1)
        s.add(telegram.TriggerConfig(id=1, enabled=True, since=config.since, cutoff=0))
        assert telegram.begin_analysis(s, call)
        telegram.enqueue(s, call, s.get(Notification, 1), True)
        telegram.enqueue(s, call, s.get(Notification, 1), True)
        s.commit()
        rows = s.scalars(select(telegram.Delivery)).all()
        assert len(rows) == 1
        return rows[0].id


def test_telegram_manual_reanalysis_is_ineligible(domain):
    with domain.sessions() as s:
        call = s.get(Call, 1)
        assert telegram.begin_analysis(s, call)
        s.add(AnalysisJob(call_id=call.id, priority=100)); s.flush()
        assert not telegram.begin_analysis(s, call)


@pytest.mark.parametrize('outcome,expected', [('sent', 'sent'), ('retry', 'pending'), ('uncertain', 'uncertain'), ('failed', 'failed'), ('cancelled', 'cancelled')])
def test_telegram_worker_preserves_delivery_outcomes(domain, monkeypatch, outcome, expected):
    ident = enqueue_delivery(domain)
    if outcome == 'cancelled':
        with domain.sessions() as s:
            s.delete(s.get(Notification, 1)); s.commit()
    errors = {'retry': telegram.TelegramError('retry', retry=30),
              'uncertain': telegram.TelegramError('uncertain', uncertain=True),
              'failed': telegram.TelegramError('failed')}
    transport = AsyncMock(return_value={'message_id': 123}, side_effect=errors.get(outcome))
    monkeypatch.setattr(telegram, 'deliver', transport)

    async def stop_after_iteration(delay):
        raise asyncio.CancelledError

    monkeypatch.setattr(telegram.asyncio, 'sleep', stop_after_iteration)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(telegram.worker(session_factory=domain.sessions))
    with domain.sessions() as s:
        row = s.get(telegram.Delivery, ident)
        assert row.status == expected
        assert row.attempts == (0 if outcome == 'cancelled' else 1)
        if outcome in ('retry', 'uncertain'):
            assert row.available_at > row.updated_at
        if outcome == 'sent': assert row.message_id == '123'
    assert transport.await_count == (0 if outcome == 'cancelled' else 1)


def test_telegram_settings_cancel_pending_delivery_and_enforce_admin_limit(domain, monkeypatch):
    ident = enqueue_delivery(domain)
    transport = AsyncMock(side_effect=[{'username': 'test_bot'}, {'type': 'supergroup', 'title': 'Тест'}])
    monkeypatch.setattr(telegram, 'request', transport)
    c = domain.client
    c.cookies.set('session', domain.tokens[2])
    assert c.post('/api/telegram/trigger-limit', json={'trigger_limit': 10}).status_code == 403
    response = c.post('/api/telegram', json={'enabled': False, 'chat_id': '-1', 'site_url': 'https://example.test'})
    assert response.status_code == 200, response.text
    assert response.json()['audio'] is False
    assert 'token' not in response.json()
    with domain.sessions() as s:
        assert s.get(telegram.Delivery, ident).status == 'cancelled'
    c.cookies.set('session', domain.tokens[1])
    assert c.post('/api/telegram/trigger-limit', json={'trigger_limit': 10}).json()['trigger_remaining'] == 9


def test_telegram_lifecycle_cleans_legacy_queue_and_stops_worker(domain, monkeypatch):
    ident = enqueue_delivery(domain)
    with domain.sessions() as s:
        row = s.get(telegram.Delivery, ident)
        # Retention is independently covered; keep this fixture at the rollout boundary.
        row.created_at = telegram.RETRY_ROLLOUT_AT-timedelta(seconds=1)
        s.commit()
    monkeypatch.setattr(telegram, 'cleanup_delivery_history', lambda s: 0)
    events = []

    async def worker(*, session_factory):
        assert session_factory is domain.sessions
        events.append('started')
        try:
            await asyncio.Event().wait()
        finally:
            events.append('stopped')

    monkeypatch.setattr(telegram, 'worker', worker)
    with TestClient(domain.app) as client:
        assert client.get('/api/tasks').status_code == 401
        with domain.sessions() as s:
            assert s.get(telegram.Delivery, ident).status == 'failed'
    assert events == ['started', 'stopped']
