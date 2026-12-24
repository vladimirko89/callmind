"""Application bootstrap, role-controlled startup and HTTP compatibility."""
import asyncio
import json
from dataclasses import fields
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import Request
from fastapi.responses import Response
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text, func, inspect
from sqlalchemy.orm import sessionmaker

from app import deepseek_budget, models
from app.modules.application import runtime, schema, lifecycle, http, workers
from app.modules.application.lifecycle import ApplicationLifecycle
from app.modules.application.http import ApplicationHTTP
from app.modules.application.workers import StartupWorkers
from app.modules.settings.service import getset, setset
from test_reports_module import reports


def make_workers(events):
    async def idle():pass
    def callback(name):
        def invoke(*args,**kwargs):
            events.append((name,args,kwargs))
            return idle()
        return invoke
    values={f.name:callback(f.name) for f in fields(StartupWorkers)}
    values['_start_poll']=lambda:events.append(('_start_poll',(),{}))
    return StartupWorkers(**values)


@pytest.fixture
def application(reports,monkeypatch):
    events=[];callbacks=make_workers(events)
    app_lifecycle=ApplicationLifecycle(callbacks,session_factory=reports.sessions)
    # Search has its own integration tests; isolated schemas do not expose public pg_trgm operators.
    monkeypatch.setattr(lifecycle,'init_search_index',Mock())
    return SimpleNamespace(**vars(reports),events=events,callbacks=callbacks,lifecycle=app_lifecycle)


def capture_seed(t,monkeypatch):
    scheduled=[]
    monkeypatch.setattr(lifecycle.asyncio,'create_task',lambda coro:scheduled.append(coro))
    try:asyncio.run(t.lifecycle.seed())
    except BaseException:
        for coro in scheduled:coro.close()
        raise
    return scheduled


def test_legacy_reexports_and_one_startup_handler_share_application_instances():
    from app import main as m, bootstrap
    assert bootstrap.initialize_runtime is m.initialize_runtime is runtime.initialize_runtime
    assert bootstrap.migrate_schema is m.migrate_schema is schema.migrate_schema
    assert m.maintain_postgres_schema is schema.maintain_postgres_schema
    assert m.app is m.application_http.app and m.templates is m.application_http.templates
    assert m.seed.__self__ is m.application_lifecycle
    assert m.app.router.on_startup==[m.seed]
    assert m.app.router.on_shutdown==[]
    for field in fields(StartupWorkers):assert getattr(m.startup_workers,field.name) is getattr(m,field.name)
    assert m.startup_workers._analysis_worker.__self__ is m.analysis_workers
    assert m.startup_workers._storage_maintenance_worker.__self__ is m.storage_maintenance
    assert m.startup_workers._start_poll.__self__ is m.telephony_worker


@pytest.mark.parametrize('role,count,automatic',[
    ('web','4',0),('unknown','4',0),('all',None,4),('',None,4),
    (None,None,4),(' WORKER ','2',2),('worker','0',1),('worker','9',4)])
def test_roles_recovery_order_and_exact_worker_launch_sequence(application,monkeypatch,role,count,automatic):
    t=application
    if role is None:monkeypatch.delenv('PROCESS_ROLE',raising=False)
    else:monkeypatch.setenv('PROCESS_ROLE',role)
    if count is None:monkeypatch.delenv('ANALYSIS_WORKERS',raising=False)
    else:monkeypatch.setenv('ANALYSIS_WORKERS',count)
    initialized=[]
    for name,value in [('maintain_postgres_schema',None),('backfill_microphone_conversations',0),
                       ('recover_historical_report_queue',(0,0)),('complete_callback_tasks_backfill',0),
                       ('ensure_initial_admin',None),('ensure_default_criteria',None),('init_search_index',None)]:
        def step(s,n=name,result=value):initialized.append(n);return result
        monkeypatch.setattr(lifecycle,name,step)
    scheduled=capture_seed(t,monkeypatch)
    try:
        common=['ensure_initial_admin','ensure_default_criteria','init_search_index']
        recovery=['maintain_postgres_schema','backfill_microphone_conversations','recover_historical_report_queue','complete_callback_tasks_backfill']
        assert initialized==(recovery+common if automatic else common)
        if not automatic:assert not scheduled and not t.events;return
        expected=['_start_poll','_backfill_existing_reports_once']+['_analysis_worker']*(automatic+1)+[
            '_legacy_reanalysis_feeder','_report_classification_worker','_historical_report_worker',
            '_research_report_worker','_operator_profile_worker','_microphone_worker','_microphone_conversation_worker',
            '_mango_webhook_worker','_rostelecom_webhook_worker','_storage_maintenance_worker','_export_worker']
        assert [event[0] for event in t.events]==expected
        assert t.events[2]==('_analysis_worker',('manual',),{'manual_lane':True})
        assert [event[1] for event in t.events[3:3+automatic]]==[(f'auto-{i}',) for i in range(automatic)]
        assert [coro.cr_code.co_name for coro in scheduled[:2]]==['_mango_live_state_worker','_startup_op_sync']
        assert len(scheduled)==len(expected)+1
    finally:
        for coro in scheduled:coro.close()


def test_repeated_web_startup_preserves_provider_operators_user_reports_and_defaults(application,monkeypatch):
    t=application;monkeypatch.setenv('PROCESS_ROLE','web')
    with t.sessions() as s:
        demo=models.Operator(name='Legacy demo',extension='101')
        mango=models.Operator(name='Real Mango',extension='102',mango_user_id='real-mango')
        beeline=models.Operator(name='Real Beeline',extension='103',beeline_user_id='real-beeline')
        s.add_all([demo,mango,beeline]);s.flush();ids=[row.id for row in [demo,mango,beeline]]
        s.add(models.Call(external_id='demo-call',operator_id=demo.id))
        system=s.scalar(select(models.Report).where(models.Report.system==True))
        s.add(models.ReportCall(report_id=system.id,call_id=t.ids.second));s.commit()
    asyncio.run(t.lifecycle.seed());asyncio.run(t.lifecycle.seed())
    with t.sessions() as s:
        assert s.get(models.Operator,ids[0]) is None
        assert s.get(models.Operator,ids[1]) and s.get(models.Operator,ids[2])
        assert s.scalar(select(models.Call).where(models.Call.external_id=='demo-call')).operator_id is None
        assert s.scalar(select(func.count(models.Report.id)))==1
        assert s.scalar(select(func.count(models.ReportCall.id)))==1
        assert s.scalar(select(func.count(models.Criterion.id)))==3
        assert s.scalar(select(func.count(models.User.id)))==3
    assert not t.events and lifecycle.init_search_index.call_count==2


@pytest.mark.parametrize('provider,last_sync,fail,expected',[
    ('mango',False,False,1),('mango',True,False,0),('beeline',False,False,0),('mango',False,True,1)])
def test_initial_operator_sync_conditions_and_failure_handling(application,monkeypatch,provider,last_sync,fail,expected,capsys):
    t=application;monkeypatch.setenv('PROCESS_ROLE','worker')
    monkeypatch.setattr(lifecycle,'maintain_postgres_schema',Mock())
    monkeypatch.setattr(lifecycle,'telephony_provider',lambda s:provider)
    monkeypatch.setattr(lifecycle,'_last_operator_sync_ok',lambda s:last_sync)
    sync=AsyncMock(side_effect=RuntimeError('fixture failure') if fail else None,return_value=3)
    t.callbacks.sync_mango_operators=sync
    scheduled=capture_seed(t,monkeypatch)
    try:asyncio.run(scheduled[1])
    finally:
        for coro in scheduled:coro.close()
    assert sync.await_count==expected
    with t.sessions() as s:
        assert bool(getset(s,'mango_operators_last_sync','')) is (bool(expected) and not fail)
    if fail:assert 'Mango operators sync error' in capsys.readouterr().out


def test_startup_error_stops_before_scheduling_workers(application,monkeypatch):
    monkeypatch.setenv('PROCESS_ROLE','worker')
    monkeypatch.setattr(lifecycle,'maintain_postgres_schema',Mock(side_effect=RuntimeError('schema unavailable')))
    with pytest.raises(RuntimeError,match='schema unavailable'):capture_seed(application,monkeypatch)
    assert not application.events


@pytest.fixture
def empty_runtime(tmp_path,monkeypatch):
    engine=create_engine('sqlite:///'+(tmp_path/'runtime.sqlite3').as_posix(),connect_args={'check_same_thread':False})
    directories=[tmp_path/'data',tmp_path/'uploads',tmp_path/'data'/'exports',tmp_path/'uploads'/'microphones']
    for name,path in zip(['DATA','UPLOADS','EXPORTS','MICROPHONE_UPLOADS'],directories):monkeypatch.setattr(runtime,name,path)
    monkeypatch.setattr(runtime,'engine',engine);monkeypatch.setattr(schema,'engine',engine)
    monkeypatch.setattr(schema,'DATABASE_URL',str(engine.url))
    monkeypatch.setattr(deepseek_budget,'_engine',deepseek_budget._engine)
    try:yield SimpleNamespace(engine=engine,sessions=sessionmaker(engine,expire_on_commit=False),directories=directories)
    finally:engine.dispose()


def test_runtime_creates_empty_database_and_reapplies_legacy_sqlite_migration(empty_runtime):
    t=empty_runtime;runtime.initialize_runtime()
    assert all(path.is_dir() for path in t.directories)
    assert {'calls','users','deepseek_usage','deepseek_response_cache'}<=set(inspect(t.engine).get_table_names())
    with t.sessions() as s:
        call=models.Call(external_id='legacy');s.add(call);s.flush();cid=call.id
        s.add(models.Task(call_id=cid,status='new',title='Legacy task'));s.commit()
    with t.engine.begin() as conn:conn.execute(text('ALTER TABLE calls DROP COLUMN audio_size_bytes'))
    runtime.initialize_runtime();runtime.initialize_runtime()
    with t.sessions() as s:
        assert s.get(models.Call,cid).audio_size_bytes==0
        assert s.scalar(select(models.Task)).status=='active'
    assert deepseek_budget._engine is t.engine


def test_real_web_startup_creates_admin_and_criteria_without_workers(empty_runtime,monkeypatch):
    from app.modules.search import index as search_index
    t=empty_runtime;runtime.initialize_runtime()
    monkeypatch.setenv('PROCESS_ROLE','web');monkeypatch.setenv('INITIAL_ADMIN_PASSWORD','application-test-password')
    monkeypatch.setenv('INITIAL_ADMIN_EMAIL','application@example.test')
    monkeypatch.setattr(search_index,'DATABASE_URL',str(t.engine.url))
    events=[];app_lifecycle=ApplicationLifecycle(make_workers(events),session_factory=t.sessions)
    server=ApplicationHTTP();server.app.add_event_handler('startup',app_lifecycle.seed)
    with TestClient(server.app) as client:
        response=client.get('/');assert response.status_code==200
        assert 'Server-Timing' in response.headers and client.get('/app/calls').status_code==200
    with t.sessions() as s:
        assert s.scalar(select(models.User)).email=='application@example.test'
        assert s.scalar(select(func.count(models.Criterion.id)))==3
    assert not events


def test_runtime_failure_propagates_before_schema_migration(empty_runtime,monkeypatch):
    monkeypatch.setattr(runtime.deepseek_budget,'configure',Mock(side_effect=RuntimeError('database unavailable')))
    migrate=Mock();monkeypatch.setattr(runtime,'migrate_schema',migrate)
    with pytest.raises(RuntimeError,match='database unavailable'):runtime.initialize_runtime()
    migrate.assert_not_called();assert inspect(empty_runtime.engine).get_table_names()==[]


def test_postgres_restart_recovers_jobs_deduplicates_groups_and_repairs_sequence(application):
    t=application
    if t.sessions.kw['bind'].dialect.name!='postgresql':pytest.skip('PostgreSQL compatibility DDL and recovery')
    with t.sessions() as s:
        s.get(models.Call,t.ids.first).status='processing';s.get(models.Call,t.ids.second).status='reanalyzing'
        uid=s.scalar(select(models.User.id))
        s.add_all([models.AnalysisJob(call_id=t.ids.first,status='processing'),
            models.ReportClassificationJob(call_id=t.ids.first,status='processing'),
            models.OperatorProfileJob(operator_id=t.ids.anna,status='processing'),
            models.OperatorProfile(operator_id=t.ids.anna,status='processing'),
            models.ExportJob(user_id=uid,source_type='calls',status='processing',progress=80),
            models.TelephonyWebhookEvent(dedup_key='restart',provider='rostelecom',external_id='restart',event_type='fixture',event_at=datetime.utcnow(),status='processing'),
            models.Notification(id=100000,call_id=t.ids.first,title='Before restart',body='Preserved')])
        group=models.MangoGroup(mango_id='restart',name='Restart');s.add(group);s.flush()
        s.execute(text('ALTER TABLE operator_groups DROP CONSTRAINT uq_operator_groups_operator_group'))
        s.add_all([models.OperatorGroup(operator_id=t.ids.anna,group_id=group.id) for _ in range(2)]);s.commit()
        schema.maintain_postgres_schema(s);schema.maintain_postgres_schema(s);s.expire_all()
        assert s.get(models.Call,t.ids.first).status==s.get(models.Call,t.ids.second).status=='error'
        for model in [models.AnalysisJob,models.ReportClassificationJob,models.OperatorProfileJob,models.OperatorProfile,models.ExportJob]:
            assert s.scalar(select(model)).status=='queued'
        assert s.scalar(select(models.ExportJob)).progress==0
        assert s.scalar(select(models.TelephonyWebhookEvent)).status=='pending'
        assert s.scalar(select(func.count(models.OperatorGroup.id)))==1
        notification=models.Notification(call_id=t.ids.first,title='After restart',body='Preserved');s.add(notification);s.commit()
        assert notification.id==100001 and s.get(models.Call,t.ids.first).transcript


@pytest.mark.parametrize('path,slow,logged',[('/api/example?private=hidden',0.25,True),('/api/example',0.05,False),('/app/calls',0.25,False)])
def test_timing_headers_and_slow_log_do_not_include_query_data(monkeypatch,capsys,path,slow,logged):
    server=ApplicationHTTP();clock=iter([10.0,10.0+slow])
    monkeypatch.setattr(http,'time',SimpleNamespace(perf_counter=lambda:next(clock)))
    monkeypatch.setenv('SLOW_API_MS','10')
    route,_,query=path.partition('?')
    request=Request({'type':'http','method':'GET','path':route,'query_string':query.encode(),'headers':[],'scheme':'http','server':('example.test',80)})
    response=asyncio.run(server.request_timing(request,AsyncMock(return_value=Response(status_code=201))))
    assert response.headers['X-Response-Time-Ms']==f'{slow*1000:.1f}'
    assert response.headers['Server-Timing']==f'app;dur={slow*1000:.1f}'
    output=capsys.readouterr().out
    assert bool(output)==logged and 'private' not in output and 'hidden' not in output
    if logged:assert json.loads(output)['status']==201


def test_timing_middleware_preserves_exceptions(monkeypatch,capsys):
    server=ApplicationHTTP();clock=iter([0.0,1.0]);monkeypatch.setattr(http,'time',SimpleNamespace(perf_counter=lambda:next(clock)))
    request=Request({'type':'http','method':'GET','path':'/api/error','query_string':b'','headers':[]})
    with pytest.raises(ValueError,match='fixture error'):
        asyncio.run(server.request_timing(request,AsyncMock(side_effect=ValueError('fixture error'))))
    assert json.loads(capsys.readouterr().out)['status']==500


def test_export_adapter_awaits_the_existing_worker(monkeypatch):
    run=AsyncMock();monkeypatch.setattr(workers,'run_export_worker',run);service=object()
    asyncio.run(workers._export_worker(service));run.assert_awaited_once_with(service)
