import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import main as m
from app import beeline_recover as recover
from app.modules.telephony.providers import beeline
from app.modules.telephony import beeline_sync as sync
from app.modules.notifications import telegram as tg
from tests.test_beeline import record


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    m.Base.metadata.create_all(engine)
    tg.Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as s:
        m.setset(s, 'telephony_provider', 'beeline')
        m.setset(s, 'beeline_api_token', 'test-token')
        m.setset(s, 'beeline_import_since', (datetime.now(timezone.utc) - timedelta(days=10)).isoformat())
        s.commit()
        yield s
    engine.dispose()


def at(rid, hours):
    return dict(record(rid), date=int((datetime.now(timezone.utc) - timedelta(hours=hours)).timestamp()*1000))


def test_record_published_two_hours_late_is_imported_once_without_telegram(db):
    row = at(555, 2)
    m.setset(db, 'beeline_last_sync', datetime.now(timezone.utc).isoformat())
    db.commit()
    async def filtered(api, start, end, cursor=None):
        when = sync.utc(beeline.parse_record(row)['started_at'])
        return [row] if start <= when <= end else []
    with patch.object(beeline, 'records', side_effect=filtered):
        assert asyncio.run(m.poll_beeline_once(db)) == 1
        assert asyncio.run(m.poll_beeline_once(db)) == 0
    call = db.query(m.Call).one()
    assert db.get(tg.Seen, call.id).eligible is False
    assert db.query(m.AnalysisJob).count() == db.query(m.TranscriptionUsage).count() == 1
    assert not tg.begin_analysis(db, call)
    assert db.query(tg.Delivery).count() == 0


def test_fresh_calls_keep_notification_eligibility(db):
    row = at(556, .02)
    m.setset(db, 'beeline_notify_since', (datetime.now(timezone.utc)-timedelta(days=1)).isoformat())
    with patch.object(beeline, 'records', new=AsyncMock(return_value=[row])):
        assert asyncio.run(m.poll_beeline_once(db)) == 1
    assert tg.begin_analysis(db, db.query(m.Call).one())


def test_daily_history_finds_old_record_and_survives_first_page_failure(db):
    row = at(557, 9*24)
    with patch.object(beeline, 'records', new=AsyncMock(side_effect=beeline.BeelineError('temporary'))):
        with pytest.raises(beeline.BeelineError):
            asyncio.run(m.beeline_integration.sync.poll(db, history=True))
    window = json.loads(m.getset(db, 'beeline_reconcile_window'))
    assert window['id'] is None
    with patch.object(beeline, 'records', new=AsyncMock(return_value=[row])) as fetch:
        assert asyncio.run(m.beeline_integration.sync.poll(db, history=True)) == 1
    assert fetch.await_args.args[1] == sync.utc(window['start'])
    call = db.query(m.Call).one()
    assert db.get(tg.Seen, call.id).eligible is False
    next_window = json.loads(m.getset(db, 'beeline_reconcile_window'))
    assert next_window['start'] == window['end']


def test_page_budget_resumes_instead_of_skipping_remaining_records(db):
    pages = [[at(1000+i, 2) for i in range(100)], [at(1100, 2)]]
    with patch.object(sync, 'PAGES_PER_TICK', 1), patch.object(beeline, 'records', new=AsyncMock(side_effect=pages)) as fetch:
        assert asyncio.run(m.beeline_integration.sync.poll(db)) == 100
        assert not m.getset(db, 'beeline_last_sync')
        window = m.getset(db, 'beeline_window')
        assert asyncio.run(m.beeline_integration.sync.poll(db)) == 1
    assert fetch.await_args_list[1].args[1:3] == fetch.await_args_list[0].args[1:3]
    assert fetch.await_args_list[1].args[3] == '1099'
    assert json.loads(window)['id'] == '1099'
    assert not m.getset(db, 'beeline_window')
    assert db.query(m.Call).count() == db.query(m.TranscriptionUsage).count() == 101


def test_recovery_is_atomic_idempotent_and_silent_through_retries(db):
    manifest = dict(version=1, provider='beeline', since='2026-12-01T00:00:00Z', records=[at(558, 120)])
    assert recover.apply(db, manifest) == 1
    assert recover.apply(db, manifest) == 0
    call = db.query(m.Call).one()
    for _ in range(3):
        assert not tg.begin_analysis(db, call)
        db.commit()
    assert db.query(m.Call).count() == db.query(m.TranscriptionUsage).count() == db.query(m.AnalysisJob).count() == 1
    assert db.query(tg.Delivery).count() == 0


def test_daily_history_throttle_retention_and_reset_on_account_change(db):
    now = datetime.now(timezone.utc)
    m.setset(db, 'analytics_retention_days', '3')
    m.setset(db, 'beeline_reconcile_at', now.isoformat())
    with patch.object(beeline, 'records', new=AsyncMock(return_value=[])) as fetch:
        assert asyncio.run(m.beeline_integration.sync.poll(db, history=True)) == 0
        fetch.assert_not_called()
        m.setset(db, 'beeline_reconcile_at', (now-timedelta(days=2)).isoformat())
        asyncio.run(m.beeline_integration.sync.poll(db, history=True))
        assert fetch.await_args.args[1] >= now-timedelta(days=3)
    admin = type('Admin', (), {'role': 'admin', 'id': 1})()
    m.settings_save({'beeline_api_token': 'new-token'}, admin, db)
    assert all(not m.getset(db, key) for key in sync.STATE_KEYS)
