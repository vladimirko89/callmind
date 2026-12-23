"""Real export API/queue/workbook flows on SQLite and optionally isolated PostgreSQL schemas."""
import asyncio
import json
import os
from contextlib import suppress
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app import main as legacy
from app.core.database import db
from app.models import Base, Call, User, Operator, Report, ReportCall, Criterion, ActivityLog
from app.modules.identity.auth import token
from app.modules.exports.api import create_router
from app.modules.exports.dependencies import ExportQueries
from app.modules.exports.models import ExportJob
from app.modules.exports.service import ExportService
from app.modules.exports import service as export_module
from app.modules.exports.worker import run_export_worker

FILTERS = {'date_from': '2026-09-01', 'date_to': '2026-09-30', 'direction': 'incoming'}
NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


@pytest.fixture
def exports(tmp_path):
    postgres_url = os.getenv('CALLMIND_TEST_POSTGRES_URL')
    admin_engine = None
    if postgres_url:
        # A fresh schema per test; never drop shared application tables.
        schema = 'export_test_' + uuid4().hex
        admin_engine = create_engine(postgres_url)
        with admin_engine.begin() as conn:
            conn.execute(text('CREATE SCHEMA ' + schema))
        engine = create_engine(postgres_url, connect_args={'options': '-csearch_path=' + schema})
    else:
        engine = create_engine('sqlite:///' + (tmp_path / 'exports.sqlite3').as_posix(),
                               connect_args={'check_same_thread': False})
    sessions = sessionmaker(engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    output = tmp_path / 'files'
    output.mkdir()
    queries = ExportQueries(
        filtered_calls_query=legacy.filtered_calls_query,
        default_analytics_period=legacy.default_analytics_period,
        report_filtered_query=legacy.report_filtered_query,
        today=legacy._msk_today,
        display_phone=legacy.display_phone,
        normalize_topic=legacy.normalize_topic,
        appeal_response=legacy.conversion_appeals.response,
    )
    service = ExportService(queries, session_factory=sessions, export_dir=output,
                            database_url='postgresql' if postgres_url else 'sqlite')
    with sessions() as s:
        users = [User(id=i, email=f'{i}@example.test', name=f'User {i}', role=role,
                      password_hash='unused', active=True)
                 for i, role in [(1, 'admin'), (2, 'supervisor'), (3, 'analyst'), (4, 'admin')]]
        s.add_all(users)
        s.add(Operator(id=1, name='Оператор'))
        s.add(Criterion(id=1, name='Вежливость', description='Общается уважительно'))
        s.add(Report(id=1, name='Проверочный отчёт', description='Проверка', system=False))
        s.flush()
        s.add_all([
            Call(id=i, external_id=f'export-{i}', operator_id=1,
                 started_at=datetime(2026, 9, 15, 10, i), duration=60,
                 phone=f'7999000000{i}', direction=direction, status='processed',
                 analysis_progress=100, analysis_version=4, target=True,
                 quality_eligible=True, conversion_success=True, custom_score=9,
                 custom_details_json=json.dumps([{'criterion': 'Вежливость', 'score': 9, 'max_score': 10}]))
            for i, direction in [(1, 'incoming'), (2, 'incoming'), (3, 'outgoing')]
        ])
        s.flush()
        s.add(ReportCall(report_id=1, call_id=1, reason='Подтверждённое соответствие'))
        s.commit()
        tokens = {u.id: token(u) for u in users}

    def session_dependency():
        with sessions() as s:
            yield s

    app = FastAPI()
    app.include_router(create_router(service))
    app.dependency_overrides[db] = session_dependency
    client = TestClient(app)
    client.cookies.set('session', tokens[1])
    try:
        yield SimpleNamespace(client=client, service=service, sessions=sessions,
                              tokens=tokens, output=output)
    finally:
        client.close()
        engine.dispose()
        if admin_engine is not None:
            with admin_engine.begin() as conn:
                conn.execute(text('DROP SCHEMA ' + schema + ' CASCADE'))
            admin_engine.dispose()


def request_export(exports, source='calls', **extra):
    payload = {'source_type': source, 'filters': FILTERS,
               'options': {'include_criteria': True}, **extra}
    if source == 'custom_report':
        payload['report_id'] = 1
    return exports.client.post('/api/exports', json=payload)


def sheet_names(path):
    with ZipFile(path) as book:
        root = ET.fromstring(book.read('xl/workbook.xml'))
        return [s.attrib['name'] for s in root.findall('s:sheets/s:sheet', NS)]


@pytest.mark.parametrize(('source', 'expected'), [('calls', 2), ('conversion', 2), ('reports', 2), ('custom_report', 1)])
def test_preview_queue_workbook_and_download(exports, source, expected):
    payload = {'source_type': source, 'filters': FILTERS, 'report_id': 1}
    preview = exports.client.post('/api/exports/preview', json=payload)
    assert preview.status_code == 200, preview.text
    assert preview.json()['row_count'] == expected
    result = request_export(exports, source)
    assert result.status_code == 200, result.text
    job = result.json()
    assert job['status'] == 'queued' and job['row_count'] == expected
    assert request_export(exports, source).json()['id'] == job['id']
    assert exports.client.get(f"/api/exports/{job['id']}/download").status_code == 409

    # The queued snapshot must exclude calls imported later.
    with exports.sessions() as s:
        s.add(Call(id=99, external_id='later', operator_id=1, started_at=datetime(2026,9,16),
                   direction='incoming', status='processed', analysis_progress=100, analysis_version=4))
        s.commit()
    exports.service._run_export_job(job['id'])
    ready = exports.client.get(f"/api/exports/{job['id']}").json()
    assert ready['status'] == 'ready', ready
    assert ready['progress'] == 100 and ready['file_size'] > 0
    assert exports.client.get('/api/exports/recent').json()[0]['id'] == job['id']
    download = exports.client.get(ready['download_url'])
    assert download.status_code == 200
    assert download.content.startswith(b'PK')
    assert ready['file_name'] in download.headers['content-disposition']
    path = exports.output / ready['file_name']
    assert {'Сводка', 'Звонки', 'Критерии'} <= set(sheet_names(path))
    with ZipFile(path) as book:
        calls = ET.fromstring(book.read('xl/worksheets/sheet2.xml'))
        ids = [cell.find('s:v', NS).text for cell in calls.findall('.//s:c', NS)
               if cell.attrib['r'].startswith('A') and cell.attrib.get('t') != 's'
               and cell.find('s:v', NS) is not None]
        assert len(ids) == expected and '99' not in ids
    with exports.sessions() as s:
        actions = set(s.scalars(select(ActivityLog.action)))
        assert {'create_export', 'download_export'} <= actions


def test_auth_roles_and_ownership(exports):
    exports.client.cookies.clear()
    assert request_export(exports).status_code == 401
    exports.client.cookies.set('session', exports.tokens[3])
    assert request_export(exports).status_code == 403
    assert exports.client.get('/api/exports/recent').status_code == 403
    exports.client.cookies.set('session', exports.tokens[2])
    result = request_export(exports)
    assert result.status_code == 200, result.text
    job_id = result.json()['id']
    exports.client.cookies.set('session', exports.tokens[4])
    assert exports.client.get(f'/api/exports/{job_id}').status_code == 404
    assert exports.client.get(f'/api/exports/{job_id}/download').status_code == 404
    assert exports.client.get('/api/exports/recent').json() == []


def test_large_export_requires_confirmation(exports, monkeypatch):
    monkeypatch.setattr(export_module, 'EXPORT_LARGE_LIMIT', 1)
    response = request_export(exports)
    assert response.status_code == 409
    assert response.json()['detail'] == {'code': 'large_export_confirmation', 'row_count': 2, 'limit': 1}
    assert request_export(exports, confirmed_large=True).status_code == 200


def test_failed_job_and_expired_file_lifecycle(exports, monkeypatch):
    job_id = request_export(exports).json()['id']
    def broken_workbook(*args, **kwargs):
        raise RuntimeError('workbook-test-failure')
    with monkeypatch.context() as patch:
        patch.setattr(export_module, 'build_export_workbook', broken_workbook)
        exports.service._run_export_job(job_id)
    result = exports.client.get(f'/api/exports/{job_id}').json()
    assert result['status'] == 'failed' and result['error'] == 'workbook-test-failure'
    next_id = request_export(exports).json()['id']
    assert next_id != job_id
    exports.service._run_export_job(next_id)
    with exports.sessions() as s:
        job = s.get(ExportJob, next_id)
        path = exports.output / job.file_name
        assert path.is_file()
        job.expires_at = datetime.utcnow() - timedelta(seconds=1)
        s.commit()
    assert exports.client.get(f'/api/exports/{next_id}/download').status_code == 410
    exports.service._cleanup_expired_exports()
    assert not path.exists()
    assert exports.client.get(f'/api/exports/{next_id}').status_code == 404


def test_worker_claims_and_completes_the_queued_job(exports):
    job_id = request_export(exports).json()['id']
    async def exercise():
        task = asyncio.create_task(run_export_worker(exports.service))
        try:
            async with asyncio.timeout(10):
                while True:
                    with exports.sessions() as s:
                        job = s.get(ExportJob, job_id)
                        if job.status in ('ready', 'failed'):
                            assert job.status == 'ready', job.error
                            assert job.started_at is not None
                            break
                    await asyncio.sleep(0.02)
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    asyncio.run(exercise())
