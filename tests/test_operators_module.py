"""Operator/group API, catalog and profile worker on SQLite and isolated PostgreSQL."""
import asyncio
import json
import os
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.modules.application import lifecycle
from app.modules.telephony.providers import beeline
from app.core.database import db
from app.models import Base, Call, User, AnalysisJob
from app.modules.calls.queries import CallQueries
from app.modules.identity.auth import token
from app.modules.settings.service import getset, setset
from app.modules.operators import policy, profiles
from app.modules.operators.api import create_router
from app.modules.operators.models import Operator, MangoGroup, OperatorGroup, OperatorProfile, OperatorProfileJob
from app.modules.operators.catalog import OperatorCatalog, operator_settings_payload
from app.modules.operators.dependencies import OperatorDependencies
from app.modules.operators.service import OperatorService
from app.modules.operators.worker import run_operator_profile_worker


@pytest.fixture
def operators(tmp_path):
    url = os.getenv('CALLMIND_TEST_POSTGRES_URL')
    admin_engine = None
    if url:
        schema = 'operators_test_' + uuid4().hex
        admin_engine = create_engine(url)
        with admin_engine.begin() as conn:
            conn.execute(text('CREATE SCHEMA ' + schema))
        engine = create_engine(url, connect_args={'options': '-csearch_path=' + schema})
    else:
        engine = create_engine('sqlite:///' + (tmp_path / 'operators.sqlite3').as_posix(),
                               connect_args={'check_same_thread': False})
    sessions = sessionmaker(engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    with sessions() as s:
        users = [User(email=f'{role}@example.test', name=role, role=role, password_hash='unused', active=True,
                      permissions_json=json.dumps({'operator_ids': [1]})) for role in ['admin', 'supervisor', 'analyst']]
        s.add_all(users)
        s.add_all([
            Operator(name='Mango A', extension='201', mango_user_id='uid-a'),
            Operator(name='Mango B', extension='202', mango_user_id='uid-b'),
            Operator(name='Beeline C', extension='203', beeline_user_id='uid-c'),
            Operator(name='Ungrouped D', extension='204'),
            Operator(name='Disabled E', extension='205', analysis_enabled=False),
        ])
        s.add_all([MangoGroup(mango_id='g1', name='Enabled', enabled=True),
                   MangoGroup(mango_id='g2', name='Disabled', enabled=False)])
        s.flush()
        s.add_all([OperatorGroup(operator_id=1, group_id=1), OperatorGroup(operator_id=2, group_id=2),
                   OperatorGroup(operator_id=5, group_id=1)])
        s.add_all([Call(external_id=f'profile-{i}', operator_id=1, started_at=datetime(2026, 9, 15, 10, i),
                       transcript=f'Оператор уточнил заказ номер {i}', duration=60, status='processed',
                       analysis_version=4, analysis_progress=100, custom_score=8, quality_eligible=True,
                       target=True, conversion_success=(i % 2 == 0)) for i in range(1, 7)])
        s.add(Call(external_id='rostelecom-fixture', operator_id=2, status='processed'))
        setset(s, 'operator_profile_enabled', '1')
        setset(s, 'operator_profile_operator_ids', '[1]')
        setset(s, 'mango_api_key', 'test-key'); setset(s, 'mango_api_salt', 'test-salt')
        s.commit()
        tokens = {u.role: token(u) for u in users}
    queries = CallQueries(apply_group_filter=policy.apply_group_filter, keyword_call_ids=Mock(return_value=[]))
    catalog = OperatorCatalog(mango_api=AsyncMock(side_effect=AssertionError('unexpected provider call')))
    dependencies = OperatorDependencies(
        sync_mango_operators=catalog.sync_mango_operators,
        telephony_provider=lambda s: getset(s, 'telephony_provider', 'mango'),
        default_analytics_period=lambda start='', end='': (start, end),
        filtered_calls_query=queries.filtered_calls_query,
        clear_api_cache=Mock(), clear_charts_cache=Mock(),
    )
    service = OperatorService(dependencies)
    profile_service = profiles.OperatorProfiles(company_context=lambda s: {'type': 'Тест', 'description': ''},
        deepseek_pause_remaining=lambda: 0, request_timeout=1, hard_timeout=1)

    def session_dependency():
        with sessions() as s:
            yield s

    app = FastAPI(); app.include_router(create_router(service)); app.dependency_overrides[db] = session_dependency
    client = TestClient(app); client.cookies.set('session', tokens['admin'])
    try:
        yield SimpleNamespace(client=client, sessions=sessions, service=service, dependencies=dependencies,
                              catalog=catalog, profiles=profile_service, tokens=tokens, queries=queries)
    finally:
        client.close(); engine.dispose()
        if admin_engine:
            with admin_engine.begin() as conn:
                conn.execute(text('DROP SCHEMA ' + schema + ' CASCADE'))
            admin_engine.dispose()


def test_group_policy_preserves_enabled_beeline_and_ungrouped_visibility(operators):
    with operators.sessions() as s:
        assert policy.selected_operator_ids(s) == {1, 2, 3, 4}
        assert policy.group_operator_ids(s) == {1, 3, 4}
        assert policy.group_operator_ids(s, 1) == {1}
        for gid in [2, 999]:
            with pytest.raises(HTTPException) as error: policy.group_operator_ids(s, gid)
            assert error.value.status_code == 422
        setset(s, 'mango_include_ungrouped', '0'); s.commit()
        assert policy.group_operator_ids(s) == {1, 3}
        assert policy.operator_analysis_enabled(s, None)
        assert not policy.operator_is_enabled(s, None)
        assert not policy.operator_is_enabled(s, 2)
        assert not policy.operator_analysis_enabled(s, 5)
        assert len(s.scalars(policy.apply_group_filter(select(Call), s)).all()) == 6
        s.query(OperatorGroup).delete(); s.query(MangoGroup).delete(); s.commit()
        # Without Mango groups the global employee selection is used.
        assert len(s.scalars(policy.apply_group_filter(select(Call), s)).all()) == 7


def test_operator_card_and_group_api_keep_metrics_and_roles(operators):
    c = operators.client
    card = c.get('/api/operators/1').json()
    assert (card['count'], card['avg_custom'], card['conversion_rate']) == (6, 8, 50)
    assert card['operator_profile']['status'] == 'queued'
    assert c.get('/api/operators/1', params={'conversion': 'true'}).json()['count'] == 3
    groups = c.get('/api/mango-groups').json()
    assert [(g['id'], g['operators']) for g in groups] == [(1, 1)]
    assert c.get('/api/operators/5').status_code == 404
    c.cookies.set('session', operators.tokens['analyst'])
    assert c.get('/api/operators/2').status_code == 403
    assert c.post('/api/mango-groups/selection', json={}).status_code == 403
    assert c.get('/api/operator-profile-settings').status_code == 403
    assert c.post('/api/beeline/operators/sync').status_code == 403
    c.cookies.clear()
    assert c.get('/api/operators/1').status_code == 401


@pytest.mark.parametrize('provider,operator_id,path', [
    ('mango', 1, '/api/mango-groups/selection'),
    ('rostelecom', 2, '/api/rostelecom/operators/selection'),
    ('beeline', 3, '/api/beeline/operators/selection'),
])
def test_employee_selection_cancels_only_queued_analysis_and_clears_caches(operators, provider, operator_id, path):
    with operators.sessions() as s:
        setset(s, 'telephony_provider', provider)
        rows = [Call(external_id=f'selection-{status}', operator_id=operator_id, status=status)
                for status in ['queued', 'processing', 'quota_exhausted']]
        s.add_all(rows); s.flush()
        s.add_all([AnalysisJob(call_id=rows[0].id, status='queued'), AnalysisJob(call_id=rows[1].id, status='processing')])
        s.commit(); ids = [row.id for row in rows]
    payload = {'operator_ids': [], 'group_ids': [1], 'include_ungrouped': True}
    assert operators.client.post(path, json=payload).status_code == 200
    with operators.sessions() as s:
        assert not s.get(Operator, operator_id).analysis_enabled
        assert [s.get(Call, ident).status for ident in ids] == ['operator_disabled', 'processing', 'operator_disabled']
        assert s.scalar(select(AnalysisJob).where(AnalysisJob.call_id == ids[0])) is None
        assert s.scalar(select(AnalysisJob).where(AnalysisJob.call_id == ids[1])).status == 'processing'
    operators.dependencies.clear_api_cache.assert_called_once()
    operators.dependencies.clear_charts_cache.assert_called_once()


def test_selection_rejects_wrong_provider_and_unknown_employee(operators):
    assert operators.client.post('/api/beeline/operators/selection', json={'operator_ids': []}).status_code == 409
    response = operators.client.post('/api/mango-groups/selection', json={'group_ids': [], 'operator_ids': [999]})
    assert response.status_code == 422
    with operators.sessions() as s:
        assert s.get(MangoGroup, 1).enabled
        assert s.get(Operator, 1).analysis_enabled
        assert getset(s, 'mango_include_ungrouped', '1') == '1'
    operators.dependencies.clear_api_cache.assert_not_called()


def test_mango_sync_preserves_identity_rules_and_beeline_catalog(operators):
    payloads = [
        {'users': [{'general': {'user_id': 'new-a', 'name': 'Renamed', 'groups': [{'id': 'g1'}]}, 'telephony': {'extension': '201'}},
                   {'general': {'user_id': 'uid-new', 'name': 'New', 'groups': ['g-new']}, 'telephony': {'extension': '209'}}]},
        {'groups': [{'group_id': 'g1', 'name': 'Updated'}, {'group_id': 'g-new', 'name': 'New group'}]},
    ]
    operators.catalog.mango_api = AsyncMock(side_effect=payloads+payloads)
    with operators.sessions() as s:
        s.get(Operator, 1).analysis_enabled = False; s.commit()
    for _ in range(2):
        response = operators.client.post('/api/mango-groups/sync')
        assert response.json() == {'ok': True, 'operators': 2, 'groups': 2}
    with operators.sessions() as s:
        assert {o.extension for o in s.scalars(select(Operator)).all()} == {'201', '203', '209'}
        original = s.get(Operator, 1)
        assert original.mango_user_id == 'new-a' and not original.analysis_enabled
        assert s.get(Operator, 3).beeline_user_id == 'uid-c'
        assert all(c.operator_id is None for c in s.scalars(select(Call)).all())
        assert len(s.scalars(select(OperatorGroup)).all()) == 2
        roster = operator_settings_payload(s)
        assert roster['beeline_operators'][0]['id'] == 3
        assert {o['extension'] for o in roster['mango_operators']} == {'201', '209'}


def test_beeline_sync_rejects_connection_change_and_rolls_back_invalid_batch(operators, monkeypatch):
    with operators.sessions() as s:
        setset(s, 'telephony_provider', 'beeline'); setset(s, 'beeline_api_token', 'old-test-token'); s.commit()
    class Client:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
    monkeypatch.setattr(beeline, 'client', lambda token: Client())
    async def changed(*args):
        with operators.sessions() as s:
            setset(s, 'beeline_api_token', 'new-test-token'); s.commit()
        return [{'userId': 'uid-new', 'firstName': 'New'}]
    monkeypatch.setattr(beeline, 'get_list', changed)
    assert operators.client.post('/api/beeline/operators/sync').status_code == 409
    monkeypatch.setattr(beeline, 'get_list', AsyncMock(return_value=[{'userId': 'uid-new', 'firstName': 'New'}, {}]))
    assert operators.client.post('/api/beeline/operators/sync').status_code == 422
    with operators.sessions() as s:
        assert s.scalar(select(Operator).where(Operator.beeline_user_id == 'uid-new')) is None


def profile_settings(enabled=True):
    return {'enabled': enabled, 'operator_ids': [1], 'call_limit': 100, 'batch_prompt': 'Проверить разговоры', 'synthesis_prompt': 'Собрать итог'}


def test_profile_settings_preserve_generation_and_existing_profile_when_disabled(operators):
    c = operators.client
    assert c.post('/api/operator-profile-settings', json=profile_settings()).json()['queued'] == 1
    with operators.sessions() as s:
        job = s.scalar(select(OperatorProfileJob)); assert job.generation == 1
        job.status = 'processing'; s.commit()
    assert c.post('/api/operator-profile-settings', json=profile_settings()).json()['queued'] == 1
    with operators.sessions() as s:
        job = s.scalar(select(OperatorProfileJob)); assert (job.generation, job.status) == (2, 'queued')
        profile = s.scalar(select(OperatorProfile)); profile.profile_json = '{"summary":"Сохранить"}'; s.commit()
    assert c.post('/api/operator-profile-settings', json=profile_settings(False)).json()['queued'] == 0
    with operators.sessions() as s:
        assert s.scalars(select(OperatorProfileJob)).all() == []
        profile = s.scalar(select(OperatorProfile))
        assert profile.status == 'ready' and json.loads(profile.profile_json)['summary'] == 'Сохранить'
    assert operators.dependencies.clear_api_cache.call_count == 3


@pytest.mark.parametrize('change', [{'call_limit': 9}, {'operator_ids': [5]}, {'batch_prompt': ''}])
def test_profile_settings_preserve_validation(operators, change):
    assert operators.client.post('/api/operator-profile-settings', json={**profile_settings(), **change}).status_code == 422


def prepare_profile(operators, *, attempts=0):
    with operators.sessions() as s:
        job = profiles.enqueue_operator_profile_job(s, 1)
        job.attempts = attempts; s.commit()
        return job.id


def fake_profile_ai():
    observed = []
    async def ai(s, stage, system_prompt, user_prompt):
        if stage == 'operator_profile_batch':
            batch = json.loads(user_prompt.split('Разговоры:\n', 1)[1]); observed[:] = [row['call_id'] for row in batch[:3]]
            return {'observations': [{'kind': 'strength', 'title': 'Уточняет заказ', 'description': 'Повторяющееся действие',
                    'call_ids': observed, 'evidence': [{'call_id': batch[0]['call_id'], 'quote': batch[0]['transcript']}]}]}
        return {'summary': 'Подтверждённая характеристика', 'strengths': [{'title': 'Уточняет заказ', 'description': 'Повторяется',
                'confidence': 'high', 'call_ids': observed}]}
    return AsyncMock(side_effect=ai)


async def stop_when_idle(delay):
    if delay in (5, 10): raise asyncio.CancelledError


def test_profile_worker_completes_existing_job_with_supported_evidence(operators, monkeypatch):
    prepare_profile(operators)
    ai = fake_profile_ai(); monkeypatch.setattr(operators.profiles, '_operator_profile_ai', ai)
    monkeypatch.setattr(profiles, 'OPERATOR_PROFILE_DELAY_SECONDS', 0)
    monkeypatch.setattr(asyncio, 'sleep', stop_when_idle)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_operator_profile_worker(operators.profiles, session_factory=operators.sessions))
    with operators.sessions() as s:
        profile = s.scalar(select(OperatorProfile))
        assert (profile.status, profile.sample_size, profile.last_call_id) == ('ready', 6, 6)
        assert len(json.loads(profile.profile_json)['strengths'][0]['call_ids']) == 3
        assert s.scalars(select(OperatorProfileJob)).all() == []
    assert ai.await_count == 2


@pytest.mark.parametrize('attempts,expected', [(0, 'queued'), (2, 'failed')])
def test_profile_worker_keeps_retry_limit(operators, monkeypatch, attempts, expected):
    ident = prepare_profile(operators, attempts=attempts)
    monkeypatch.setattr(operators.profiles, '_build_operator_profile', AsyncMock(side_effect=RuntimeError('test failure')))
    monkeypatch.setattr(asyncio, 'sleep', stop_when_idle)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_operator_profile_worker(operators.profiles, session_factory=operators.sessions))
    with operators.sessions() as s:
        job = s.get(OperatorProfileJob, ident)
        assert job.status == expected and job.attempts == attempts+1
        assert 'test failure' in job.last_error
        if expected == 'queued': assert job.available_at > job.updated_at
        assert s.scalar(select(OperatorProfile)).status == ('queued' if expected == 'queued' else 'error')


def test_profile_worker_waits_for_primary_analysis(operators, monkeypatch):
    ident = prepare_profile(operators)
    with operators.sessions() as s:
        s.add(AnalysisJob(call_id=1, priority=10, status='queued')); s.commit()
    builder = AsyncMock(); monkeypatch.setattr(operators.profiles, '_build_operator_profile', builder)
    monkeypatch.setattr(asyncio, 'sleep', stop_when_idle)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_operator_profile_worker(operators.profiles, session_factory=operators.sessions))
    builder.assert_not_awaited()
    with operators.sessions() as s:
        assert s.get(OperatorProfileJob, ident).attempts == 0


def test_profile_generation_change_prevents_old_result_publication(operators, monkeypatch):
    ident = prepare_profile(operators)
    real_ai = fake_profile_ai()
    async def reconfigured(s, stage, system, prompt):
        result = await real_ai(s, stage, system, prompt)
        profiles.enqueue_operator_profile_job(s, 1, force=True); s.commit()
        return result
    monkeypatch.setattr(operators.profiles, '_operator_profile_ai', AsyncMock(side_effect=reconfigured))
    monkeypatch.setattr(asyncio, 'sleep', AsyncMock())
    with operators.sessions() as s:
        job = s.get(OperatorProfileJob, ident); job.status = 'processing'; s.commit()
        asyncio.run(operators.profiles._build_operator_profile(s, job, 1))
        s.expire_all(); job = s.get(OperatorProfileJob, ident)
        assert (job.generation, job.status) == (2, 'queued')
        assert s.scalar(select(OperatorProfile)).profile_json == '{}'
    assert real_ai.await_count == 1


@pytest.mark.parametrize('state', ['disabled', 'unselected', 'insufficient'])
def test_profile_worker_respects_disabled_selection_and_minimum_sample(operators, monkeypatch, state):
    ident = prepare_profile(operators)
    with operators.sessions() as s:
        if state == 'disabled': setset(s, 'operator_profile_enabled', '0')
        elif state == 'unselected': setset(s, 'operator_profile_operator_ids', '[]')
        else:
            for call in s.scalars(select(Call).where(Call.operator_id == 1).limit(3)).all():
                call.transcript = ''
        s.commit()
    ai = AsyncMock(side_effect=AssertionError('unexpected AI call'))
    monkeypatch.setattr(operators.profiles, '_operator_profile_ai', ai)
    monkeypatch.setattr(asyncio, 'sleep', stop_when_idle)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_operator_profile_worker(operators.profiles, session_factory=operators.sessions))
    ai.assert_not_awaited()
    with operators.sessions() as s:
        if state == 'disabled': assert s.get(OperatorProfileJob, ident).status == 'queued'
        else: assert s.get(OperatorProfileJob, ident) is None
        if state == 'insufficient': assert s.scalar(select(OperatorProfile)).status == 'insufficient'


@pytest.mark.skipif(not os.getenv('CALLMIND_TEST_POSTGRES_URL'), reason='Requires PostgreSQL row locks')
def test_profile_worker_skips_job_locked_by_another_transaction(operators, monkeypatch):
    ident = prepare_profile(operators)
    builder = AsyncMock(side_effect=AssertionError('locked job must not be claimed'))
    monkeypatch.setattr(operators.profiles, '_build_operator_profile', builder)
    monkeypatch.setattr(asyncio, 'sleep', stop_when_idle)
    with operators.sessions() as owner:
        owner.scalar(select(OperatorProfileJob).where(OperatorProfileJob.id == ident).with_for_update())
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(run_operator_profile_worker(operators.profiles, session_factory=operators.sessions))
        assert owner.get(OperatorProfileJob, ident).status == 'queued'
    builder.assert_not_awaited()


@pytest.mark.parametrize('role,expected', [('web', 0), ('worker', 1), ('all', 1)])
def test_startup_keeps_one_profile_worker_only_in_worker_roles(operators, monkeypatch, role, expected):
    from app import main as legacy
    monkeypatch.setenv('PROCESS_ROLE', role)
    monkeypatch.setattr(legacy.application_lifecycle, 'session_factory', operators.sessions)
    for name in ['init_search_index', 'maintain_postgres_schema', '_start_poll', 'backfill_microphone_conversations', 'complete_callback_tasks_backfill']:
        monkeypatch.setattr(legacy.startup_workers if name=='_start_poll' else lifecycle, name, Mock(return_value=0))
    monkeypatch.setattr(lifecycle, 'recover_historical_report_queue', Mock(return_value=(0, 0)))
    started = []
    def schedule(coroutine):
        started.append(coroutine.cr_code.co_name); coroutine.close()
    monkeypatch.setattr(asyncio, 'create_task', schedule)
    asyncio.run(legacy.seed())
    assert started.count('run_operator_profile_worker') == expected
