"""CI helper: compare an actual baseline checkout with this refactor on the same test DB.

Run with the target checkout as cwd, then capture/verify into a temporary JSON file.
Only CI-owned databases should be used: capture inserts clearly labelled fixture rows.
"""
import json
import asyncio
import sys
from datetime import datetime, timedelta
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
        script = s.scalar(select(m.Script).where(m.Script.name == 'Upgrade analytics script'))
        script_id = script.id
        session_token, ident, phone, operator_id = m.token(user), call.id, call.phone, call.operator_id
    # No lifespan: do not run polling, analysis or vendor workers during comparison.
    client = TestClient(m.app)
    client.cookies.set('session', session_token)
    try:
        result = {}
        for endpoint in ['/api/calls?favorite=true&page=1', f'/api/calls/{ident}',
                         f'/api/calls/{ident}/analysis-status', f'/api/clients/{phone}', '/api/folders',
                         '/api/mango-groups', '/api/operator-profile-settings',
                         f'/api/operators/{operator_id}?date_from=2026-09-01&date_to=2026-09-30']:
            response = client.get(endpoint)
            assert response.status_code == 200, (endpoint, response.text)
            result[endpoint] = response.json()
        response = client.get('/api/settings')
        assert response.status_code == 200
        result['operator_catalog_settings'] = {key: response.json()[key] for key in (
            'mango_groups', 'mango_operators', 'beeline_operators', 'rostelecom_operators', 'mango_include_ungrouped')}
        analytics_paths = ['/api/dashboard', '/api/conversion', '/api/reports/analytics',
                           '/api/conversion/prompts', f'/api/scripts/{script_id}/abc']
        if m.engine.dialect.name == 'postgresql': analytics_paths.append('/api/charts')
        for endpoint in analytics_paths:
            response = client.get(endpoint, params={'date_from': '2026-09-01', 'date_to': '2026-09-30'})
            assert response.status_code == 200, (endpoint, response.text)
            payload = response.json()
            if endpoint == '/api/conversion': payload['appeals'].pop('as_of')
            result[endpoint] = payload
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
        operator = m.Operator(name='Upgrade operator', extension='401', mango_user_id='upgrade-operator')
        group = m.MangoGroup(mango_id='upgrade-group', name='Upgrade group', enabled=True)
        s.add_all([operator, group]); s.flush()
        call.operator_id = operator.id
        call.direction = 'incoming'; call.target = True; call.quality_eligible = True
        call.custom_score = 8; call.callback_promised = True
        s.add(m.OperatorGroup(operator_id=operator.id, group_id=group.id))
        s.add_all([m.Call(external_id=f'module-upgrade-profile-{i}', operator_id=operator.id,
                          started_at=datetime(2026, 9, 15)+timedelta(hours=i),
                          transcript=f'Оператор уточнил заказ номер {i}',
                          status='processed', analysis_progress=100, analysis_version=4) for i in range(1, 6)])
        m.setset(s, 'operator_profile_enabled', '1')
        m.setset(s, 'conversion_enabled', '1')
        m.setset(s, 'prompt_conversion', 'Preserved conversion prompt')
        m.setset(s, 'operator_profile_operator_ids', json.dumps([operator.id]))
        profile_job = m.enqueue_operator_profile_job(s, operator.id, reason='upgrade_fixture')
        profile_job.generation = 7; profile_job.attempts = 1
        profile = s.scalar(select(m.OperatorProfile).where(m.OperatorProfile.operator_id == operator.id))
        profile.profile_json = '{"summary":"Preserved operator profile"}'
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
        report = m.Report(name='Upgrade analytics report', description='Preserved report')
        script = m.Script(name='Upgrade analytics script', text='Preserved script')
        s.add_all([report, script]); s.flush()
        s.add(m.ReportCall(report_id=report.id, call_id=call.id))
        s.add(m.ScriptScore(script_id=script.id, call_id=call.id, score=75, conversion_success=False))
        closing = s.scalar(select(m.Call).where(m.Call.external_id == 'module-upgrade-profile-1'))
        closing.phone = call.phone; closing.direction = 'outgoing'; closing.target = True
        closing.quality_eligible = True; closing.custom_score = 6; closing.conversion_success = True
        closing.conversion_context_json = json.dumps({'source_call_id': call.id, 'same_request': True, 'action': 'order_completion'})
        s.commit()
        m.refresh_daily_call_stats(s, [datetime(2026, 9, 15).date()])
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
        profile_job = s.scalar(select(m.OperatorProfileJob).where(m.OperatorProfileJob.operator_id == call.operator_id))
        assert (profile_job.status, profile_job.generation, profile_job.attempts) == ('queued', 7, 1)
        operator_id = call.operator_id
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

    observed = []
    async def profile_ai(s, stage, system_prompt, user_prompt):
        if stage == 'operator_profile_batch':
            batch = json.loads(user_prompt.split('Разговоры:\n', 1)[1])
            observed[:] = [row['call_id'] for row in batch[:3]]
            return {'observations': [{'kind': 'strength', 'title': 'Уточняет заказ', 'description': 'Повторяется',
                    'call_ids': observed, 'evidence': [{'call_id': batch[0]['call_id'], 'quote': batch[0]['transcript']}]}]}
        return {'summary': 'Resumed old profile job', 'strengths': [{'title': 'Уточнение', 'description': 'Подтверждено',
                'call_ids': observed, 'confidence': 'high'}]}

    async def profile_sleep(delay):
        if delay in (5, 10): raise asyncio.CancelledError

    from app.modules.operators import profiles
    ai = AsyncMock(side_effect=profile_ai)
    with patch.object(m.operator_profiles, '_operator_profile_ai', ai), patch.object(m.asyncio, 'sleep', profile_sleep), patch.object(profiles, 'OPERATOR_PROFILE_DELAY_SECONDS', 0):
        try:
            asyncio.run(m._operator_profile_worker())
        except asyncio.CancelledError:
            pass
    assert ai.await_count == 2
    with m.SessionLocal() as s:
        profile = s.scalar(select(m.OperatorProfile).where(m.OperatorProfile.operator_id == operator_id))
        assert profile.status == 'ready' and profile.sample_size == 6
        assert json.loads(profile.profile_json)['summary'] == 'Resumed old profile job'
        assert s.scalar(select(m.OperatorProfileJob).where(m.OperatorProfileJob.operator_id == operator_id)) is None
    print('Upgrade verified: identical schema/API and analytics, preserved daily aggregates, old export/Telegram/profile queues completed')
else:
    raise SystemExit('Expected capture or verify')
