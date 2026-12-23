"""Calls API and integrations on SQLite/isolated PostgreSQL, without vendor requests."""
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app import deepseek_budget
from app.modules.telephony.providers import beeline
from app.core.database import db
from app.models import Base, User, Operator, AnalysisJob, Report, ReportCall, Task, Trigger, Notification, TranscriptionUsage
from app.modules.calls.models import Call, MissedCall, Folder, ClientNote
from app.modules.calls.api import create_router
from app.modules.calls.dependencies import CallDependencies
from app.modules.calls.queries import CallQueries
from app.modules.calls.service import CallService, store_missed_call
from app.modules.calls.retention import purge_expired_calls, purge_expired_missed_calls
from app.modules.identity.auth import token
from app.modules.settings.service import setset


class TestFundsError(Exception):
    __test__ = False

    def __init__(self):
        self.quota = {'blocked': True}


@pytest.fixture
def calls(tmp_path):
    url = os.getenv('CALLMIND_TEST_POSTGRES_URL')
    admin_engine = None
    if url:
        schema = 'calls_test_' + uuid4().hex
        admin_engine = create_engine(url)
        with admin_engine.begin() as conn:
            conn.execute(text('CREATE SCHEMA ' + schema))
        engine = create_engine(url, connect_args={'options': '-csearch_path=' + schema})
    else:
        engine = create_engine('sqlite:///' + (tmp_path / 'calls.sqlite3').as_posix(),
                               connect_args={'check_same_thread': False})
    sessions = sessionmaker(engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    deepseek_budget.metadata.create_all(engine)
    with sessions() as s:
        users = [User(email=f'{role}@example.test', name=role, role=role, password_hash='unused', active=True,
                      permissions_json=json.dumps({'operator_ids': [1]})) for role in ['admin', 'supervisor', 'analyst']]
        s.add_all(users)
        s.add_all([Operator(name='Первый'), Operator(name='Второй')]); s.flush()
        s.add_all([Call(external_id=f'call-{i}', operator_id=i, phone=f'7999000000{i}',
                       started_at=datetime(2026, 9, 15, 10+i), direction='incoming',
                       duration=60*i, status='processed', analysis_version=4, analysis_progress=100,
                       transcript=f'Транскрипт {i}', segments_json='[{"text":"Текст"}]',
                       summary='Краткое содержание', topic='Заказ / заявка', target=True,
                       custom_score=9-i, conversion_success=(i == 1), upsell_offered=(i == 1),
                       emotion_score=1 if i == 1 else -1) for i in [1, 2]])
        s.add(Report(name='Отчёт', description='Проверка')); s.flush()
        s.add(ReportCall(report_id=1, call_id=1, reason='Подтверждено'))
        s.add(Task(call_id=1, operator_id=1, phone='79990000001', status='active'))
        s.commit()
        tokens = {u.role: token(u) for u in users}

    def group_filter(stmt, s, group_id=0):
        return stmt.where(Call.operator_id == group_id) if group_id else stmt

    queries = CallQueries(apply_group_filter=group_filter, keyword_call_ids=Mock(return_value=[1]))
    dependencies = CallDependencies(
        normalize_criterion_details=Mock(side_effect=lambda details, criteria: details),
        index_call=Mock(), download_telephony_recording=AsyncMock(return_value=''),
        telephony_provider=Mock(return_value='beeline'), enqueue_analysis=Mock(),
        quota_allows=Mock(return_value=(True, {})), quota_block_message=Mock(return_value='Лимит'),
        reserve_transcription_usage=Mock(), probe_audio_duration=Mock(return_value=27),
        transcription_funds_error=TestFundsError,
    )
    uploads = tmp_path / 'uploads'; uploads.mkdir()
    service = CallService(queries, dependencies, upload_dir=uploads, database_url=url or 'sqlite')

    def session_dependency():
        with sessions() as s:
            yield s

    app = FastAPI()
    app.include_router(create_router(service))
    app.dependency_overrides[db] = session_dependency
    client = TestClient(app)
    client.cookies.set('session', tokens['admin'])
    try:
        yield SimpleNamespace(client=client, sessions=sessions, service=service, dependencies=dependencies,
                              queries=queries, tokens=tokens, uploads=uploads)
    finally:
        client.close(); engine.dispose()
        if admin_engine:
            with admin_engine.begin() as conn:
                conn.execute(text('DROP SCHEMA ' + schema + ' CASCADE'))
            admin_engine.dispose()


def test_list_keeps_filters_pagination_and_operator_permissions(calls):
    c = calls.client
    assert [row['id'] for row in c.get('/api/calls').json()] == [2, 1]
    result = c.get('/api/calls', params={'page': 50, 'page_size': 1}).json()
    assert (result['page'], result['pages'], result['total']) == (2, 2, 2)
    assert result['items'][0]['id'] == 1
    filters = {'conversion': 'true', 'upsell_offered': 'true', 'emotion': 'positive',
               'task_status': 'action', 'operator_ids': '1,2', 'min_duration': 30,
               'max_duration': 90, 'min_score': 8, 'date_from': '2026-09-01', 'date_to': '2026-09-30'}
    assert [r['id'] for r in c.get('/api/calls', params=filters).json()] == [1]
    assert [r['id'] for r in c.get('/api/calls', params={'group_id': 2}).json()] == [2]
    assert [r['id'] for r in c.get('/api/calls', params={'q': 'текст'}).json()] == [1]
    calls.queries.keyword_call_ids.assert_called_once()
    c.cookies.set('session', calls.tokens['analyst'])
    assert [r['id'] for r in c.get('/api/calls').json()] == [1]
    for path in ['/api/calls/2', '/api/calls/2/audio', '/api/calls/2/analysis-status']:
        assert c.get(path).status_code == 403
    assert c.patch('/api/calls/2', json={'admin_note': 'x'}).status_code == 403
    c.cookies.clear()
    assert c.get('/api/calls').status_code == 401


@pytest.mark.parametrize('params', [{'operator_ids': 'bad'}, {'date_from': 'bad'}, {'task_status': 'bad'}, {'non_target_reason': 'bad'}])
def test_list_preserves_validation(calls, params):
    assert calls.client.get('/api/calls', params=params).status_code == 422


def test_card_transcript_reports_and_section_permissions(calls):
    c = calls.client
    data = c.get('/api/calls/1').json()
    assert data['transcript'] == 'Транскрипт 1'
    assert data['segments'] == [{'text': 'Текст'}]
    assert data['reports'][0]['reason'] == 'Подтверждено'
    assert data['started_at'] == '2026-09-15T14:00:00'
    with calls.sessions() as s:
        analyst = s.scalar(select(User).where(User.role == 'analyst'))
        analyst.permissions_json = json.dumps({'operator_ids': [1], 'sections': {'reports': False}, 'listen_audio': False})
        s.commit()
    c.cookies.set('session', calls.tokens['analyst'])
    assert c.get('/api/calls/1').json()['reports'] == []
    assert c.get('/api/calls/1').json()['audio_url'] == ''
    assert c.get('/api/calls/1/audio').status_code == 403
    assert c.patch('/api/calls/1', json={'report_ids': []}).status_code == 403
    assert c.get('/api/calls/999').status_code == 404


def test_favorites_folder_deletion_and_client_notes(calls):
    c = calls.client
    folder = c.post('/api/folders', json={'name': 'Проверить'}).json()['id']
    child = c.post('/api/folders', json={'name': 'Вложенная', 'parent_id': folder}).json()['id']
    assert c.delete(f'/api/folders/{folder}').status_code == 400
    assert c.patch('/api/calls/1', json={'folder_id': folder, 'admin_note': 'Заметка'}).status_code == 200
    assert [row['id'] for row in c.get('/api/calls', params={'favorite': True}).json()] == [1]
    assert c.get('/api/calls/1').json()['admin_note'] == 'Заметка'
    # PostgreSQL and SQLite retain their existing, different NULL sort order.
    assert {row['id']: row['count'] for row in c.get('/api/folders').json()} == {folder: 1, child: 0}
    calls.dependencies.index_call.assert_called_once()
    assert c.delete(f'/api/folders/{child}').status_code == 200
    assert c.delete(f'/api/folders/{folder}').status_code == 200
    assert c.get('/api/calls', params={'favorite': True}).json() == []
    note = c.post('/api/clients/89990000001/notes', json={'note': 'История клиента'}).json()['id']
    detail = c.get('/api/clients/89990000001').json()
    assert detail['phone'] == '79990000001'
    assert [r['id'] for r in detail['calls']] == [1]
    assert detail['notes'][0]['note'] == 'История клиента'
    c.cookies.set('session', calls.tokens['analyst'])
    assert c.delete(f'/api/clients/79990000001/notes/{note}').status_code == 403
    c.cookies.set('session', calls.tokens['admin'])
    assert c.delete(f'/api/clients/79990000001/notes/{note}').status_code == 200


def test_audio_uses_local_file_then_provider_and_persists_size(calls):
    local = calls.uploads / 'local.mp3'; local.write_bytes(b'local-audio')
    with calls.sessions() as s:
        call = s.get(Call, 1); call.audio_path = str(local); call.recording_id = 'recording'; s.commit()
    response = calls.client.get('/api/calls/1/audio')
    assert response.content == b'local-audio'
    assert response.headers['content-type'] == 'audio/mpeg'
    calls.dependencies.download_telephony_recording.assert_not_awaited()
    local.unlink()
    downloaded = calls.uploads / 'downloaded.mp3'; downloaded.write_bytes(b'provider-audio')
    calls.dependencies.download_telephony_recording.return_value = str(downloaded)
    assert calls.client.get('/api/calls/1/audio').content == b'provider-audio'
    with calls.sessions() as s:
        call = s.get(Call, 1)
        assert call.audio_path == str(downloaded) and call.audio_size_bytes == len(b'provider-audio')
    downloaded.unlink()
    calls.dependencies.download_telephony_recording.side_effect = beeline.BeelineError('Недоступно')
    assert calls.client.get('/api/calls/1/audio').status_code == 502
    calls.dependencies.download_telephony_recording.side_effect = None
    calls.dependencies.download_telephony_recording.return_value = ''
    assert calls.client.get('/api/calls/1/audio').status_code == 404


def test_reanalysis_keeps_running_job_and_forwards_manual_priority(calls):
    c = calls.client
    c.cookies.set('session', calls.tokens['analyst'])
    assert c.post('/api/calls/1/reanalyze').status_code == 403
    c.cookies.set('session', calls.tokens['supervisor'])
    with calls.sessions() as s:
        s.add(AnalysisJob(call_id=1, priority=10, status='processing')); s.commit()
    assert c.post('/api/calls/1/reanalyze').json()['already_running'] is True
    calls.dependencies.enqueue_analysis.assert_not_called()
    with calls.sessions() as s:
        job = s.scalar(select(AnalysisJob).where(AnalysisJob.call_id == 1))
        assert job.priority == 100
        job.status = 'done'; s.commit()
    assert c.post('/api/calls/1/reanalyze').json()['started'] is True
    assert calls.dependencies.enqueue_analysis.call_args.kwargs == {'priority': 100, 'manual': True}


@pytest.mark.parametrize('denial', ['initial', 'duration', 'reservation'])
def test_manual_import_removes_file_and_rolls_back_on_quota_failure(calls, denial):
    if denial == 'initial':
        calls.dependencies.quota_allows.return_value = (False, {})
    elif denial == 'duration':
        calls.dependencies.quota_allows.side_effect = [(True, {}), (False, {})]
    else:
        calls.dependencies.reserve_transcription_usage.side_effect = TestFundsError()
    response = calls.client.post('/api/calls/import', files={'audio': ('voice.wav', b'test-audio', 'audio/wav')})
    assert response.status_code == 429
    assert response.json()['detail'] == 'Лимит'
    assert list(calls.uploads.iterdir()) == []
    calls.dependencies.enqueue_analysis.assert_not_called()
    with calls.sessions() as s:
        assert len(s.scalars(select(Call)).all()) == 2


def test_manual_import_preserves_file_reservation_and_queue_contract(calls):
    c = calls.client
    c.cookies.set('session', calls.tokens['supervisor'])
    assert c.post('/api/calls/import', files={'audio': ('voice.wav', b'audio')}).status_code == 403
    c.cookies.set('session', calls.tokens['admin'])
    result = c.post('/api/calls/import', files={'audio': ('voice.wav', b'audio', 'audio/wav')},
                    data={'phone': '79991234567', 'direction': 'outgoing', 'operator_id': 1})
    assert result.status_code == 200, result.text
    with calls.sessions() as s:
        call = s.get(Call, result.json()['id'])
        assert (call.duration, call.audio_size_bytes, call.status, call.direction) == (27, 5, 'queued', 'outgoing')
        assert Path(call.audio_path).read_bytes() == b'audio'
    assert [args.args[1] for args in calls.dependencies.quota_allows.call_args_list] == [0, 27]
    calls.dependencies.reserve_transcription_usage.assert_called_once()
    assert calls.dependencies.enqueue_analysis.call_args.kwargs == {'priority': 100, 'manual': True}


def test_import_integrates_with_existing_billing_and_analysis_queue(calls):
    from app import main as legacy
    calls.service.dependencies = replace(calls.dependencies,
        quota_allows=legacy.quota_allows, quota_block_message=legacy.quota_block_message,
        reserve_transcription_usage=legacy.reserve_transcription_usage,
        transcription_funds_error=legacy.TranscriptionFundsError, enqueue_analysis=legacy.enqueue_analysis)
    response = calls.client.post('/api/calls/import', files={'audio': ('voice.wav', b'audio')}, data={'operator_id': 1})
    assert response.status_code == 200, response.text
    ident = response.json()['id']
    with calls.sessions() as s:
        usage = s.scalar(select(TranscriptionUsage).where(TranscriptionUsage.call_id == ident))
        job = s.scalar(select(AnalysisJob).where(AnalysisJob.call_id == ident))
        assert (usage.seconds, usage.status) == (27, 'reserved')
        assert (job.priority, job.status) == (100, 'queued')
        assert s.get(Call, ident).status == 'reanalyzing'
    assert calls.client.post(f'/api/calls/{ident}/reanalyze').status_code == 200
    with calls.sessions() as s:
        assert len(s.scalars(select(TranscriptionUsage).where(TranscriptionUsage.call_id == ident)).all()) == 1
        assert len(s.scalars(select(AnalysisJob).where(AnalysisJob.call_id == ident)).all()) == 1


def test_missed_calls_deduplication_callbacks_and_manager_access(calls):
    when = datetime(2026, 9, 15, 10)
    with calls.sessions() as s:
        assert store_missed_call(s, 'beeline', 'missed', '89990000001', when, operator_id=1)
        assert not store_missed_call(s, 'beeline', 'missed', '89990000001', when, operator_id=1)
        s.add(Call(external_id='callback', phone='79990000001', started_at=when+timedelta(minutes=30),
                   direction='outgoing', recording_id='recording', duration=30, operator_id=1))
        setset(s, 'beeline_missed_sync_error', 'Тест ошибки'); s.commit()
    result = calls.client.get('/api/missed-calls', params={'date_from': '2026-09-01', 'provider': 'beeline'}).json()
    assert result['total'] == 1
    assert result['items'][0]['callback_minutes'] == 30
    assert result['sync_error'] == 'Тест ошибки'
    calls.client.cookies.set('session', calls.tokens['analyst'])
    assert calls.client.get('/api/missed-calls').status_code == 403


def test_retention_keeps_processing_calls_and_removes_expired_data(calls):
    with calls.sessions() as s:
        for i in [1, 2]:
            s.get(Call, i).started_at = datetime.utcnow()-timedelta(days=400)
        # Foreign records in this fixture are among the original cleanup's supported relations.
        s.get(Call, 2).status = 'processing'
        s.add(Trigger(name='Тест', description='Тест')); s.flush()
        s.add(Notification(trigger_id=1, call_id=1, title='Тест', body='Тест'))
        assert store_missed_call(s, 'mango', 'expired', '79990000001', datetime.utcnow()-timedelta(days=400))
        local = calls.uploads / 'expired.mp3'; local.write_bytes(b'audio')
        s.get(Call, 1).audio_path = str(local); s.commit()
        assert purge_expired_calls(s) == 1
        assert not local.exists()
        assert s.get(Call, 1) is None and s.get(Call, 2) is not None
        assert s.scalars(select(ReportCall)).all() == []
        assert s.scalars(select(Notification)).all() == []
        assert s.scalars(select(Task)).all() == []
        assert purge_expired_missed_calls(s) == 1
        assert s.scalars(select(MissedCall)).all() == []
