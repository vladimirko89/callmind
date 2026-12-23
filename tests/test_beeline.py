import asyncio
import os
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

os.environ.setdefault('DATABASE_URL', 'sqlite://')
from app.modules.telephony.providers import beeline
from app import main as m
from app.modules.telephony import recordings


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    m.Base.metadata.create_all(engine)
    m.telegram_notifications.Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        m.setset(session, 'telephony_provider', 'beeline')
        m.setset(session, 'beeline_api_token', 'test-token')
        session.commit()
        yield session
    engine.dispose()


def record(rid=123):
    return {'id': str(rid), 'phone': '9990001122', 'date': 1796112000000,
            'duration': 41150, 'direction': 'INBOUND',
            'abonent': {'userId': 'agent@example.test', 'extension': '101',
                        'firstName': 'Иван', 'lastName': 'Петров'}}


def test_import_matches_subscriber_and_charges_once(db):
    other = m.Operator(extension='101', name='Другой оператор')
    db.add(other)
    db.add(m.Call(external_id='mango-123', recording_id='123'))
    db.commit()
    assert m._import_beeline_record(db, record())
    assert not m._import_beeline_record(db, record())
    call = db.query(m.Call).filter_by(external_id='beeline-123').one()
    assert call.operator_id != other.id
    assert (call.phone, call.duration, call.direction) == ('79990001122', 42, 'incoming')
    assert call.started_at == datetime(2026, 12, 1, 8)
    assert db.query(m.AnalysisJob).one().call_id == call.id
    assert db.query(m.TranscriptionUsage).one().seconds == 42
    assert m._operator_lookup(db)['101'].id == other.id
    assert m._rostelecom_operator(db, '101') == other.id
    m.setset(db, 'mango_include_ungrouped', '0')
    assert call.operator_id in m.group_operator_ids(db)


def test_disabled_and_quota(db):
    op = m._beeline_operator(db, record()['abonent'])
    with pytest.raises(m.HTTPException):
        m.beeline_operators_selection({'operator_ids':[op.id + 19]}, None, db)
    m.beeline_operators_selection({'operator_ids':[]}, None, db)
    m._import_beeline_record(db, dict(record(), direction='OUTBOUND'))
    first = db.query(m.Call).one()
    assert (first.status, first.direction) == ('operator_disabled', 'outgoing')
    m.beeline_operators_selection({'operator_ids':[op.id]}, None, db)
    m.setset(db, 'total_minutes_limit', '1')
    m._import_beeline_record(db, dict(record(124), duration=90000))
    assert db.query(m.Call).filter_by(recording_id='124').one().status == 'quota_exhausted'
    assert db.query(m.AnalysisJob).count() == db.query(m.TranscriptionUsage).count() == 0
    assert not m.call_recording_exists(db, '123')


def test_settings_hide_token_and_limit_permissions(db):
    admin = SimpleNamespace(role='admin', id=1)
    supervisor = SimpleNamespace(role='supervisor', id=2)
    for user in [admin, supervisor]:
        data = m.settings(user, db)
        assert data['beeline_token_configured'] and 'test-token' not in str(data)
    with pytest.raises(m.HTTPException) as exc:
        m.settings_save({'beeline_api_token':'bad'}, supervisor, db)
    assert exc.value.status_code == 403
    with pytest.raises(m.HTTPException):
        m.settings_save({'beeline_api_token':'bad\r\nheader'}, admin, db)
    m.settings_save({'telephony_provider':'beeline'}, admin, db)
    assert m.getset(db, 'beeline_api_token') == 'test-token'
    m.settings_save({'telephony_provider':'beeline','beeline_api_token':'updated'}, admin, db)
    assert m.getset(db, 'beeline_api_token') == 'updated'


def test_paging_overlap_and_retry(db):
    first_page = [record(1)] * 99 + [record(100)]
    with patch.object(beeline, 'records', new=AsyncMock(side_effect=[
            first_page, beeline.BeelineError('temporary'), [record(101)], [record(101)]])) as fetch:
        with pytest.raises(beeline.BeelineError):
            asyncio.run(m.poll_beeline_once(db))
        assert not m.getset(db, 'beeline_last_sync')
        assert asyncio.run(m.poll_beeline_once(db)) == 1
        assert fetch.await_args_list[1].args[1:] == fetch.await_args_list[2].args[1:]
        assert fetch.await_args_list[2].args[-1] == '100'
        assert asyncio.run(m.poll_beeline_once(db)) == 0
        assert db.query(m.AnalysisJob).count() == db.query(m.TranscriptionUsage).count() == 3
        assert not m.getset(db, 'beeline_window')
        m.setset(db, 'system_enabled', '0')
        assert asyncio.run(m.poll_beeline_once(db)) == 0
        m.setset(db, 'system_enabled', '1')
        m.setset(db, 'telephony_provider', 'mango')
        assert asyncio.run(m.poll_beeline_once(db)) == 0
        assert fetch.await_count == 4


def test_api_calls_and_audio(db, tmp_path):
    seen = []

    def handle(req):
        assert req.headers['X-MPBX-API-AUTH-TOKEN'] == 'test-token'
        assert req.url.host == 'cloudpbx.beeline.ru'
        seen.append(req.url.path)
        if req.url.path.endswith('/records'):
            assert 'dateFrom' in req.url.params and 'dateTo' in req.url.params
            return httpx.Response(200, json=[])
        if req.url.path.endswith('/abonents'):
            return httpx.Response(200, json=[record()['abonent']])
        return httpx.Response(200, headers={'content-type':'audio/mpeg'}, content=b'ID3-record')

    real_client = httpx.AsyncClient
    def fake_client(**kwargs):
        return real_client(transport=httpx.MockTransport(handle), **kwargs)

    with patch.object(beeline.httpx, 'AsyncClient', side_effect=fake_client), patch.object(recordings,'UPLOADS',tmp_path):
        assert asyncio.run(m.beeline_check({}, None, db))['ok']
        assert asyncio.run(m.beeline_sync_operators(None, db))['operators'] == 1
        assert db.query(m.Operator).one().name == 'Иван Петров'
        m._import_beeline_record(db, record())
        m.setset(db, 'telephony_provider','mango')
        path = asyncio.run(m.download_telephony_recording(db, db.query(m.Call).one()))
        assert Path(path).read_bytes() == b'ID3-record'
        assert seen == ['/apis/portal/records','/apis/portal/abonents','/apis/portal/v2/records/123/download']


@pytest.mark.parametrize('status', [200, 302, 401, 429, 503])
def test_bad_download_never_leaks_token_or_replaces_file(status, tmp_path):
    dest = tmp_path / '1.mp3'
    dest.write_bytes(b'old')
    requests = []
    def handler(req):
        requests.append(req)
        return httpx.Response(status, headers={'Location':'https://example.test/other'}, json={'error':'test-token'})
    api = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url=beeline.API)
    with patch.object(beeline,'client',return_value=api), pytest.raises(beeline.BeelineError) as exc:
        asyncio.run(beeline.download('test-token', '123', dest))
    assert len(requests) == 1 and 'test-token' not in str(exc.value)
    assert list(tmp_path.iterdir()) == [dest] and dest.read_bytes() == b'old'


def test_upgrade_preserves_existing_operators():
    from importlib import import_module
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect

    migration = import_module('migrations.versions.20261216_27_beeline')
    engine = create_engine('sqlite://')
    with engine.begin() as conn:
        conn.exec_driver_sql('CREATE TABLE operators(id INTEGER PRIMARY KEY, extension VARCHAR(50))')
        conn.exec_driver_sql("INSERT INTO operators(extension) VALUES ('101'), ('102')")
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()
            assert conn.exec_driver_sql('SELECT beeline_user_id FROM operators').fetchall() == [(None,), (None,)]
            assert inspect(conn).get_indexes('operators')[0]['unique']
            migration.downgrade()
            assert conn.exec_driver_sql('SELECT extension FROM operators ORDER BY id').fetchall() == [('101',), ('102',)]
    engine.dispose()


def test_invalid_record_does_not_block_next_one(db):
    rows = [dict(record(), id='../invalid'), dict(record(999), date=None), record(456)]
    with patch.object(beeline, 'records', new=AsyncMock(return_value=rows)):
        assert asyncio.run(m.poll_beeline_once(db)) == 1
    assert db.query(m.Call).one().external_id == 'beeline-456'
    assert '2' in m.getset(db, 'beeline_sync_error')


def test_missing_token_and_invalid_interval(db):
    admin = SimpleNamespace(role='admin', id=1)
    m.setset(db, 'beeline_api_token', '')
    db.commit()
    with pytest.raises(m.HTTPException):
        m.settings_save({'telephony_provider':'beeline'}, admin, db)
    with pytest.raises(m.HTTPException):
        m.settings_save({'telephony_provider':'beeline','beeline_api_token':'abc','poll_interval_min':0}, admin, db)
    with pytest.raises(m.HTTPException):
        m.admin(SimpleNamespace(role='supervisor'))
