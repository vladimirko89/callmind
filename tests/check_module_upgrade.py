"""CI helper: compare an actual baseline checkout with this refactor on the same test DB.

Run with the target checkout as cwd, then capture/verify into a temporary JSON file.
Only CI-owned databases should be used: capture inserts clearly labelled fixture rows.
"""
import json
import asyncio
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

# The script can live in the new checkout while cwd selects the baseline package.
sys.path.insert(0, str(Path.cwd()))

from sqlalchemy import inspect, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable
from app import main as m

tg = m.telegram_notifications
# Production registers these tables at startup, in a separate ORM registry.
tg.Base.metadata.create_all(m.engine)


def call_api_contract():
    with m.SessionLocal() as s:
        user = s.scalar(select(m.User).where(m.User.email == 'module-upgrade@example.test'))
        call = s.scalar(select(m.Call).where(m.Call.external_id == 'module-upgrade-fixture'))
        session_token, ident, phone = m.token(user), call.id, call.phone
    # No lifespan: do not run polling, analysis or vendor workers during comparison.
    client = TestClient(m.app)
    client.cookies.set('session', session_token)
    try:
        result = {}
        for endpoint in ['/api/calls?favorite=true&page=1', f'/api/calls/{ident}',
                         f'/api/calls/{ident}/analysis-status', f'/api/clients/{phone}', '/api/folders']:
            response = client.get(endpoint)
            assert response.status_code == 200, (endpoint, response.text)
            result[endpoint] = response.json()
        response = client.get(f'/api/calls/{ident}/audio')
        assert response.status_code == 200 and response.content == b'preserved-test-audio'
        result['audio_content'] = response.content.decode()
        assert result[f'/api/calls/{ident}']['favorite'] is True
        assert result[f'/api/clients/{phone}']['notes'][0]['note'] == 'Preserved client note'
        return result
    finally:
        client.close()


def contract():
    dialect = postgresql.dialect()
    tables = {**m.Base.metadata.tables, **tg.Base.metadata.tables}
    return {
        'openapi': m.app.openapi(),
        'tables': {name: str(CreateTable(table).compile(dialect=dialect))
                   for name, table in sorted(tables.items())},
        'indexes': sorted(str(CreateIndex(index).compile(dialect=dialect))
                          for table in tables.values() for index in table.indexes),
        'websockets': [r.path for r in m.app.routes if r.__class__.__name__ == 'APIWebSocketRoute'],
        'database_tables': sorted(inspect(m.engine).get_table_names()),
        'call_api': call_api_contract(),
    }


mode, filename = sys.argv[1:]
path = Path(filename)
if mode == 'capture':
    with m.SessionLocal() as s:
        m.setset(s, 'module_refactor_test_marker', 'preserve-me')
        user = m.User(email='module-upgrade@example.test', name='Upgrade fixture',
                      role='admin', password_hash='unused', active=True)
        call = m.Call(external_id='module-upgrade-fixture', phone='79990000001',
                      started_at=datetime(2026, 9, 15), transcript='Сохранённый разговор',
                      status='processed', analysis_progress=100, analysis_version=4)
        s.add_all([user, call]); s.flush()
        folder = m.Folder(name='Upgrade fixture')
        s.add(folder); s.flush()
        call.favorite = True; call.folder_id = folder.id
        recording = m.UPLOADS / 'module-upgrade-audio.mp3'
        recording.write_bytes(b'preserved-test-audio')
        call.audio_path = str(recording); call.audio_size_bytes = recording.stat().st_size
        s.add(m.ClientNote(phone=call.phone, note='Preserved client note', user_id=user.id))
        job = m.ExportJob(user_id=user.id, source_type='calls', status='queued',
                          row_count=1, cutoff_call_id=call.id,
                          filters_json=json.dumps({'date_from': '2026-09-01', 'date_to': '2026-09-30'}))
        s.add(job)
        task = m.Task(call_id=call.id, phone=call.phone, phone_normalized=call.phone,
                      title='Preserved task', status='cancel_requested', analyst_comment='Preserve reason')
        trigger = m.Trigger(name='Upgrade fixture', description='Preserved trigger')
        s.add_all([task, trigger]); s.flush()
        s.add(m.TaskStatusHistory(task_id=task.id, user_id=user.id, actor_name=user.name,
                                 from_status='active', to_status='cancel_requested', source='analyst_cancel_request',
                                 comment='Preserve history', related_call_id=call.id))
        notification = m.Notification(trigger_id=trigger.id, call_id=call.id,
                                        title='Upgrade fixture', body='Preserve notification')
        s.add(notification); s.flush()
        config = tg.config(s)
        config.enabled = True; config.token = 'test-only-token'; config.chat_id = '-1'
        s.add(tg.TriggerConfig(id=trigger.id, enabled=True))
        s.add(tg.Delivery(call_id=call.id, trigger_id=trigger.id, notification_id=notification.id,
                          revision=config.revision, chat_id=config.chat_id, message='Preserved pending delivery'))
        s.commit()
    path.write_text(json.dumps(contract(), ensure_ascii=False, sort_keys=True), encoding='utf-8')
    print('Baseline schema/API, task history, notification and pending export/Telegram delivery captured')
elif mode == 'verify':
    expected = json.loads(path.read_text(encoding='utf-8'))
    actual = contract()
    for key in expected:
        assert actual[key] == expected[key], 'Contract changed: ' + key
    with m.SessionLocal() as s:
        assert m.getset(s, 'module_refactor_test_marker') == 'preserve-me'
        user = s.scalar(select(m.User).where(m.User.email == 'module-upgrade@example.test'))
        call = s.scalar(select(m.Call).where(m.Call.external_id == 'module-upgrade-fixture'))
        job = s.scalar(select(m.ExportJob).where(m.ExportJob.user_id == user.id))
        assert call.transcript == 'Сохранённый разговор' and call.status == 'processed'
        assert job.status == 'queued' and job.cutoff_call_id == call.id
        job_id = job.id
        task = s.scalar(select(m.Task).where(m.Task.call_id == call.id))
        assert task.status == 'cancel_requested' and task.analyst_comment == 'Preserve reason'
        history = s.scalar(select(m.TaskStatusHistory).where(m.TaskStatusHistory.task_id == task.id))
        assert history.comment == 'Preserve history' and history.user_id == user.id
        notification = s.scalar(select(m.Notification).where(m.Notification.call_id == call.id))
        assert notification.body == 'Preserve notification'
        delivery = s.scalar(select(tg.Delivery).where(tg.Delivery.notification_id == notification.id))
        assert delivery.status == 'pending' and delivery.message == 'Preserved pending delivery'
        delivery_id = delivery.id
        m.change_task_status(s, task, 'done', actor=user, source='supervisor_confirmed')
        s.commit()
        assert len(s.scalars(select(m.TaskStatusHistory).where(m.TaskStatusHistory.task_id == task.id)).all()) == 2
    m._run_export_job(job_id)
    with m.SessionLocal() as s:
        job = s.get(m.ExportJob, job_id)
        assert job.status == 'ready', job.error
        assert Path(job.file_path).is_file()
    async def stop_after_iteration(delay):
        raise asyncio.CancelledError

    # Resume the old queue through the new worker, with no external Telegram request.
    transport = AsyncMock(return_value={'message_id': 123})
    with patch.object(tg, 'deliver', transport), patch.object(tg.asyncio, 'sleep', stop_after_iteration):
        try:
            asyncio.run(tg.worker())
        except asyncio.CancelledError:
            pass
    transport.assert_awaited_once()
    with m.SessionLocal() as s:
        assert s.get(tg.Delivery, delivery_id).status == 'sent'
    print('Upgrade verified: identical schema/API, preserved task history/notifications, old queues completed')
else:
    raise SystemExit('Expected capture or verify')
