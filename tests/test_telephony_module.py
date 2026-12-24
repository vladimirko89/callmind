"""Independent telephony API and durable imports on SQLite/PostgreSQL; no provider network."""
import asyncio
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, func

from test_reports_module import reports
from app.core.database import db
from app.models import Call, AnalysisJob, LiveSession, Operator, TranscriptionUsage, TranscriptionBillingAccount
from app.modules.notifications import telegram as tg
from app.modules.settings.service import getset, setset
from app.modules.telephony import mango, rostelecom, beeline, worker, recordings, beeline_sync, recovery
from app.modules.telephony.providers import mango as mango_client, rostelecom as rt_client, beeline as beeline_client
from app.modules.telephony.models import MangoWebhookEvent, TelephonyWebhookEvent
from app.modules.telephony.api import create_router


@pytest.fixture
def telephony(reports):
    from app.main import enqueue_analysis
    tg.Base.metadata.create_all(reports.sessions.kw['bind'])
    with reports.sessions() as s:
        for key, value in {'telephony_provider':'mango', 'mango_api_key':'test-key', 'mango_api_salt':'test-salt',
                           'rostelecom_client_id':'test-client', 'rostelecom_signing_key':'test-signing-key',
                           'beeline_api_token':'test-token', 'mango_include_ungrouped':'1', 'total_minutes_limit':'0'}.items():setset(s,key,value)
        s.get(Operator,reports.ids.anna).extension='101';s.commit()
    def session_dependency():
        with reports.sessions() as s:yield s
    app=FastAPI();app.include_router(create_router());app.dependency_overrides[db]=session_dependency
    client=TestClient(app);client.cookies.set('session',reports.tokens['admin'])
    mi=mango.MangoIntegration(enqueue_analysis=enqueue_analysis,process_quota_backlog=AsyncMock())
    rt=rostelecom.RostelecomIntegration(enqueue_analysis=enqueue_analysis)
    bi=beeline.BeelineIntegration(enqueue_analysis=enqueue_analysis)
    workers=worker.TelephonyWorker(mi,rt,bi,sync_mango_operators=AsyncMock(),process_quota_backlog=AsyncMock(),session_factory=reports.sessions)
    try:yield SimpleNamespace(**{**vars(reports),'client':client},mango=mi,rt=rt,beeline=bi,worker=workers)
    finally:client.close()


def provider(t, name):
    with t.sessions() as s:setset(s,'telephony_provider',name);s.commit()


def mango_post(t, payload, path='/api/integrations/mango', form=False, signature=None):
    raw=json.dumps(payload,ensure_ascii=False,separators=(',',':'))
    signature=signature or mango_client.mango_sign('test-key','test-salt',raw)
    if form:return t.client.post(path,data={'json':raw,'vpbx_api_key':'test-key','sign':signature})
    return t.client.post(path,content=raw,headers={'content-type':'application/json','x-mango-api-key':'test-key','x-mango-signature':signature})


def rt_post(t, session='rt-fixture'):
    raw=json.dumps({'session_id':session,'state':'end','type':'incoming'}).encode()
    return t.client.post('/api/integrations/rostelecom/call_events',content=raw,headers={
        'content-type':'application/json','X-Client-ID':'test-client',
        'X-Client-Sign':rt_client.rostelecom_sign('test-client','test-signing-key',raw)})


@pytest.mark.parametrize('form',[False,True])
def test_mango_webhook_aliases_are_durable_idempotent_and_do_no_network(telephony,monkeypatch,form):
    def unexpected(*a,**kw):raise AssertionError('outbound request inside webhook')
    monkeypatch.setattr(mango_client.httpx,'AsyncClient',unexpected)
    paths=['/api/integrations/mango','/api/integrations/mango/','/api/integrations/mango/record-event','/api/integrations/mango/events/record/added']
    for index,path in enumerate(paths):
        payload={'recording_id':f'fixture-{index}','recording_state':'COMPLETED','timestamp':time.time()}
        first=mango_post(telephony,payload,path,form);second=mango_post(telephony,payload,path,form)
        assert first.status_code==200 and first.json()=={'ok':True,'accepted':True}
        assert second.json()=={'ok':True,'duplicate':True}
    with telephony.sessions() as s:
        assert s.scalar(select(func.count(MangoWebhookEvent.id)))==4
        assert s.scalar(select(func.count(AnalysisJob.id)))==s.scalar(select(func.count(TranscriptionUsage.id)))==0
    assert telephony.client.get('/api/integrations/mango/webhook-status').json()['events']=={'pending':4}


def test_webhook_validation_provider_gate_and_admin_routes(telephony):
    assert mango_post(telephony,{'recording_id':'bad','recording_state':'COMPLETED'},signature='bad').status_code==401
    assert mango_post(telephony,{'recording_state':'COMPLETED'}).status_code==400
    assert mango_post(telephony,{'recording_id':'ignored','recording_state':'PROCESSING'}).json()['ignored']
    provider(telephony,'beeline')
    assert mango_post(telephony,{'recording_id':'wrong','recording_state':'COMPLETED'}).status_code==409
    assert rt_post(telephony).status_code==409
    telephony.client.cookies.set('session',telephony.tokens['supervisor'])
    assert telephony.client.get('/api/integrations/mango/webhook-status').status_code==403
    assert telephony.client.post('/api/beeline/check',json={}).status_code==403
    telephony.client.cookies.clear()
    assert telephony.client.get('/api/integrations/mango/webhook-status').status_code==401
    for path in ['/api/integrations/mango','/api/integrations/mango/','/api/integrations/rostelecom','/api/integrations/rostelecom/call_events']:
        assert telephony.client.get(path).json()=={'ok':True}
        assert telephony.client.head(path).status_code==200
    with telephony.sessions() as s:assert s.scalar(select(func.count(MangoWebhookEvent.id)))==0


def test_live_mango_state_is_ignored_while_desktop_features_are_paused(telephony):
    payload={'call_state':'connected','call_id':'live-fixture','entry_id':'entry','seq':1,'to':{'extension':'101'},'from':{'number':'79990001122'}}
    first=mango_post(telephony,payload,'/api/integrations/mango/events/call')
    assert first.status_code==200 and first.json()=={'ok':True,'ignored':True}
    assert mango_post(telephony,payload,'/api/integrations/mango/events/call').json()=={'ok':True,'ignored':True}
    payload.update(call_state='disconnected',seq=2)
    assert mango_post(telephony,payload,'/api/integrations/mango/events/call').json()=={'ok':True,'ignored':True}
    with telephony.sessions() as s:
        assert s.scalar(select(LiveSession)) is None
        assert s.scalar(select(func.count(MangoWebhookEvent.id)))==0


def stats_row(rid='mango-fixture'):
    now=int(time.time())-120
    return {'recording_id':rid,'start':now,'finish':now+60,'answer':now+1,'from_ext':'','from_num':'79990001122',
            'to_ext':'101','to_num':'','disconnect':'','line':'101','location':'','entry_id':'entry-'+rid}


def test_mango_queue_uses_same_importer_and_reserves_only_once(telephony,monkeypatch):
    payload={'recording_id':'mango-fixture','recording_state':'COMPLETED','timestamp':time.time()}
    assert mango_post(telephony,payload).status_code==200
    fetch=AsyncMock(return_value=[stats_row(),stats_row('unrequested')]);monkeypatch.setattr(mango,'fetch_mango_stats',fetch)
    with telephony.sessions() as s:
        assert asyncio.run(telephony.mango._process_mango_webhook_batch(s))==1
        assert asyncio.run(telephony.mango._process_mango_webhook_batch(s))==0
        call=s.scalar(select(Call).where(Call.external_id=='mango-mango-fixture'))
        assert call and call.operator_id==telephony.ids.anna and call.duration==60
        assert s.scalar(select(func.count(TranscriptionUsage.id)))==s.scalar(select(func.count(AnalysisJob.id)))==1
        assert s.scalar(select(MangoWebhookEvent.status))=='done'
        assert s.scalar(select(Call).where(Call.external_id=='mango-unrequested')) is None
    telephony.mango.process_quota_backlog.assert_not_awaited()
    fetch.assert_awaited_once()


@pytest.mark.parametrize('attempts,status,lookback',[(0,'pending',1),(47,'failed',24)])
def test_mango_queue_keeps_retry_schedule_and_expanded_lookback(telephony,monkeypatch,attempts,status,lookback):
    event_time=datetime.utcnow()-timedelta(minutes=1)
    with telephony.sessions() as s:
        s.add(MangoWebhookEvent(dedup_key='retry',recording_id='not-ready',event_type='recording',event_at=event_time,attempts=attempts));s.commit()
    fetch=AsyncMock(return_value=[]);monkeypatch.setattr(mango,'fetch_mango_stats',fetch)
    with telephony.sessions() as s:
        assert asyncio.run(telephony.mango._process_mango_webhook_batch(s))==1
        event=s.scalar(select(MangoWebhookEvent));assert event.status==status and event.attempts==attempts+1
        assert event.available_at>datetime.utcnow() and event.last_error=='Ожидание записи в статистике Mango'
    assert fetch.await_args.args[1]==event_time.replace(tzinfo=timezone.utc)-timedelta(hours=lookback)


async def stop_at_sleep(delay):raise asyncio.CancelledError


@pytest.mark.parametrize('failure',[False,True])
def test_rostelecom_worker_completes_persisted_event_or_schedules_retry(telephony,monkeypatch,failure):
    provider(telephony,'rostelecom');assert rt_post(telephony).json()['accepted']
    api=AsyncMock(side_effect=RuntimeError('test provider unavailable')) if failure else AsyncMock(return_value={
        'info':{'direction':1,'duration':60,'is_record':True,'orig_number':'79990001122','answering_pin':'101'}})
    monkeypatch.setattr(rostelecom,'_rostelecom_api',api);monkeypatch.setattr(worker.asyncio,'sleep',stop_at_sleep)
    with pytest.raises(asyncio.CancelledError):asyncio.run(telephony.worker._rostelecom_webhook_worker())
    with telephony.sessions() as s:
        event=s.scalar(select(TelephonyWebhookEvent))
        assert event.status==('pending' if failure else 'done') and event.attempts==int(failure)
        assert s.scalar(select(func.count(TranscriptionUsage.id)))==int(not failure)
        assert s.scalar(select(func.count(AnalysisJob.id)))==int(not failure)
        if failure:assert event.available_at>datetime.utcnow() and 'test provider unavailable' in event.last_error
        else:
            asyncio.run(telephony.rt._process_rostelecom_webhook_event(s,event));s.commit()
            assert s.scalar(select(func.count(TranscriptionUsage.id)))==1


def beeline_record(rid=555):
    return {'id':rid,'date':int((time.time()-7200)*1000),'duration':60000,'direction':'INBOUND','phone':'9990001122',
            'abonent':{'userId':'telephony-test-agent','extension':'102','firstName':'Test'}}


def test_beeline_saved_window_and_recovery_keep_history_silent(telephony,monkeypatch):
    provider(telephony,'beeline');row=beeline_record()
    start=(datetime.now(timezone.utc)-timedelta(days=3)).isoformat();end=datetime.now(timezone.utc).isoformat()
    window=json.dumps({'start':start,'end':end,'stop':end,'id':'500'})
    with telephony.sessions() as s:
        setset(s,'beeline_window',window);setset(s,'beeline_import_since',start);s.commit()
    fetch=AsyncMock(return_value=[row]);monkeypatch.setattr(beeline_client,'records',fetch)
    with telephony.sessions() as s:
        assert asyncio.run(telephony.beeline.poll_beeline_once(s))==1
        assert not getset(s,'beeline_window') and getset(s,'beeline_last_sync')==end
        call=s.scalar(select(Call).where(Call.external_id=='beeline-555'))
        assert s.get(tg.Seen,call.id).eligible is False
        assert s.scalar(select(func.count(TranscriptionUsage.id)))==1
        manifest={'version':1,'provider':'beeline','since':start,'records':[row]}
        assert recovery.apply(s,manifest,import_record=telephony.beeline._import_beeline_record)==0
        assert s.scalar(select(func.count(AnalysisJob.id)))==1
    assert fetch.await_args.args[1:]==(beeline_sync.utc(start),beeline_sync.utc(end),'500')


def test_beeline_provider_change_during_fetch_stops_import(telephony,monkeypatch):
    provider(telephony,'beeline')
    async def changed(*args):
        provider(telephony,'mango');return [beeline_record()]
    monkeypatch.setattr(beeline_client,'records',changed)
    with telephony.sessions() as s:
        assert asyncio.run(telephony.beeline.poll_beeline_once(s))==0
        assert s.scalar(select(func.count(TranscriptionUsage.id)))==0
        assert getset(s,'beeline_window')


@pytest.mark.parametrize('name,enabled',[('mango',True),('beeline',True),('rostelecom',True),('mango',False)])
def test_poll_worker_preserves_provider_dispatch_and_due_tasks(telephony,monkeypatch,name,enabled):
    provider(telephony,name)
    with telephony.sessions() as s:
        setset(s,'system_enabled','1' if enabled else '0');setset(s,'poll_interval_min','4');s.commit()
    mango_poll=AsyncMock();beeline_poll=AsyncMock();history=AsyncMock();missed=AsyncMock();due=Mock()
    monkeypatch.setattr(telephony.mango,'poll_mango_once',mango_poll)
    monkeypatch.setattr(telephony.beeline,'poll_beeline_once',beeline_poll)
    monkeypatch.setattr(telephony.beeline.sync,'poll',history)
    monkeypatch.setattr(worker,'poll_beeline_missed_once',missed);monkeypatch.setattr(worker,'check_due_tasks',due)
    delays=[]
    async def stop(delay):delays.append(delay);raise asyncio.CancelledError
    monkeypatch.setattr(worker.asyncio,'sleep',stop)
    with pytest.raises(asyncio.CancelledError):asyncio.run(telephony.worker._poll_loop())
    assert mango_poll.await_count==int(enabled and name=='mango')
    assert beeline_poll.await_count==history.await_count==missed.await_count==int(enabled and name=='beeline')
    assert telephony.worker.sync_mango_operators.await_count==int(enabled and name=='mango')
    assert telephony.worker.process_quota_backlog.await_count==int(enabled and name=='beeline')
    due.assert_called_once();assert delays==[240]


@pytest.mark.parametrize('name',['mango','beeline','rostelecom'])
def test_recording_download_uses_saved_provider_even_after_switch(telephony,monkeypatch,tmp_path,name):
    provider(telephony,'mango' if name!='mango' else 'beeline')
    targets={key:AsyncMock(return_value=str(tmp_path/'fixture.mp3')) for key in ['mango','beeline','rostelecom']}
    monkeypatch.setattr(recordings,'UPLOADS',tmp_path)
    monkeypatch.setattr(recordings,'download_mango',targets['mango'])
    monkeypatch.setattr(recordings,'download_rostelecom',targets['rostelecom'])
    monkeypatch.setattr(beeline_client,'download',targets['beeline'])
    with telephony.sessions() as s:
        call=s.get(Call,telephony.ids.first);call.external_id=name+'-saved';call.recording_id='123';s.commit()
        assert asyncio.run(recordings.download_telephony_recording(s,call))==str(tmp_path/'fixture.mp3')
    for key,target in targets.items():assert target.await_count==int(key==name)
    if name=='beeline':assert targets[name].await_args.args==('test-token','123',tmp_path/f'{telephony.ids.first}.mp3')


@pytest.mark.skipif(not os.getenv('CALLMIND_TEST_POSTGRES_URL'),reason='Requires PostgreSQL advisory lock')
def test_concurrent_beeline_import_creates_one_call_reservation_and_job(telephony):
    provider(telephony,'beeline');barrier=Barrier(2)
    def execute():
        with telephony.sessions() as s:
            barrier.wait(timeout=10)
            return telephony.beeline._import_beeline_record(s,beeline_record(),notify=False)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(execute) for _ in range(2)]
        assert sorted(f.result(timeout=30) for f in futures)==[False,True]
    with telephony.sessions() as s:
        assert s.scalar(select(func.count(Call.id)).where(Call.external_id=='beeline-555'))==1
        assert s.scalar(select(func.count(TranscriptionUsage.id)))==s.scalar(select(func.count(AnalysisJob.id)))==1
        assert s.scalar(select(func.count(tg.Seen.id)))==1
        assert s.get(TranscriptionBillingAccount,1).balance==Decimal('99.5')


@pytest.mark.parametrize('name', ['mango', 'rostelecom'])
def test_decoded_application_events_are_durable_without_http(telephony, name):
    from app.modules.telephony import application
    if name == 'mango':
        accept = application.accept_mango_event
        payload = {'recording_id': 'application-record', 'recording_state': 'COMPLETED'}
        model = MangoWebhookEvent
    else:
        accept = application.accept_rostelecom_event
        payload = {'session_id': 'application-session', 'state': 'end', 'type': 'incoming'}
        model = TelephonyWebhookEvent
    with telephony.sessions() as s:
        assert accept(payload, s=s) == {'ok': True, 'accepted': True}
    with telephony.sessions() as s:
        event = s.scalar(select(model))
        assert event is not None
        assert accept(payload, s=s) == {'ok': True, 'duplicate': True}
        assert s.scalar(select(func.count(model.id))) == 1


@pytest.mark.parametrize('name', ['mango', 'rostelecom'])
@pytest.mark.parametrize('duplicate', [False, True])
def test_receipt_integrity_error_rolls_back_before_duplicate_check(monkeypatch, name, duplicate):
    from sqlalchemy.exc import IntegrityError
    from app.modules.telephony import application, queries
    s = Mock()
    error = IntegrityError('insert', {}, Exception('receipt conflict'))
    s.commit.side_effect = error
    lookups = []
    def lookup(session, digest):
        assert session is s
        lookups.append(digest)
        if len(lookups) == 1:
            return None
        s.rollback.assert_called_once_with()
        return 7 if duplicate else None
    if name == 'mango':
        accept = application.accept_mango_event
        payload = {'recording_id': 'application-record', 'recording_state': 'COMPLETED'}
        monkeypatch.setattr(queries, 'mango_event_id', lookup)
    else:
        accept = application.accept_rostelecom_event
        payload = {'session_id': 'application-session', 'state': 'end', 'type': 'incoming'}
        monkeypatch.setattr(queries, 'rostelecom_event_id', lookup)
    if duplicate:
        assert accept(payload, s=s) == {'ok': True, 'duplicate': True}
    else:
        with pytest.raises(IntegrityError) as caught:
            accept(payload, s=s)
        assert caught.value is error
    assert len(lookups) == 2 and lookups[0] == lookups[1]
    s.commit.assert_called_once_with()


def test_telephony_routes_delegate_to_decoded_operations(telephony, monkeypatch):
    from app.modules.telephony import application
    accept = Mock(return_value={'ok': True, 'accepted': True})
    monkeypatch.setattr(application, 'accept_mango_event', accept)
    payload = {'recording_id': 'route-record', 'recording_state': 'COMPLETED'}
    assert mango_post(telephony, payload).json() == {'ok': True, 'accepted': True}
    assert accept.call_args.args == (payload,)
    accept.reset_mock()
    assert mango_post(telephony, payload, signature='invalid').status_code == 401
    accept.assert_not_called()


@pytest.mark.parametrize('provided_token', [None, 'override-token'])
@pytest.mark.parametrize('failure', [False, True])
def test_beeline_connection_check_releases_session_before_network(telephony, monkeypatch, provided_token, failure):
    from contextlib import asynccontextmanager
    from app.modules.telephony import application
    release = Mock(wraps=application.release_db_connection)
    monkeypatch.setattr(application, 'release_db_connection', release)
    @asynccontextmanager
    async def client(token):
        release.assert_called_once()
        assert token == (provided_token or 'test-token')
        yield object()
    records = AsyncMock(side_effect=beeline_client.BeelineError('provider unavailable') if failure else None)
    monkeypatch.setattr(beeline_client, 'client', client)
    monkeypatch.setattr(beeline_client, 'records', records)
    response = telephony.client.post('/api/beeline/check', json={'token': provided_token})
    assert response.status_code == (422 if failure else 200)
    assert response.json() == ({'detail': 'provider unavailable'} if failure else {'ok': True})
    _, start, end = records.call_args.args
    assert end - start == timedelta(minutes=5)
