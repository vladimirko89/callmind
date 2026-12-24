"""Real files and isolated transactions for storage rotation and retention."""
import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import select, text, func

from app import deepseek_budget
from app.models import (Call, AnalysisJob, MicrophonePoint, MicrophoneRecording,
                        MicrophoneProcessingJob, ActivityLog, LiveSession,
                        MangoWebhookEvent, TelephonyWebhookEvent, TranscriptionUsage,
                        TranscriptionBillingAccount)
from app.modules.settings.service import setset
from app.modules.storage import audio, policy, rotation, maintenance
from app.modules.storage.constants import _AUDIO_ROTATION_ADVISORY_LOCK
from app.modules.storage.rotation import AudioStorage
from app.modules.storage.maintenance import StorageMaintenance
from app.modules.storage.history import purge_service_history
from test_reports_module import reports


@pytest.fixture
def storage(reports,tmp_path):
    engine=reports.sessions.kw['bind'];deepseek_budget.metadata.create_all(engine)
    with reports.sessions() as s:
        setset(s,'analytics_retention_days','0')
        point=MicrophonePoint(name='Storage fixture');s.add(point);s.commit();pid=point.id
    rotator=AudioStorage(database_url=str(engine.url))
    return SimpleNamespace(**vars(reports),root=tmp_path,point_id=pid,rotator=rotator,
        maintenance=StorageMaintenance(rotate_audio_cache=rotator.rotate_audio_cache,session_factory=reports.sessions))


def add_audio(t,name,*,microphone=False,days=1,status='processed',size=100,**values):
    path=t.root/(name+'.wav');path.write_bytes(b'preserved audio')
    model=MicrophoneRecording if microphone else Call
    if microphone:values['point_id']=t.point_id
    with t.sessions() as s:
        row=model(external_id=name,started_at=datetime.utcnow()-timedelta(days=days),status=status,
                  audio_path=str(path),audio_size_bytes=size,transcript='Preserved text',summary='Preserved summary',**values)
        s.add(row);s.commit();return row.id,path


def set_limit(t,bytes):
    with t.sessions() as s:setset(s,'storage_gb_limit',str(bytes/(1024**3)));s.commit()


def test_shared_storage_dependencies_and_legacy_aliases():
    from app import main as m
    assert m.rotate_audio_cache.__self__ is m.audio_storage
    assert m._AUDIO_ROTATION_LOCK is m.audio_storage.lock
    assert m._storage_maintenance_once.__self__ is m.storage_maintenance
    assert m._storage_maintenance_worker.__self__ is m.storage_maintenance
    assert m.storage_maintenance.rotate_audio_cache is m.microphone_uploads.rotate_audio_cache is m.rotate_audio_cache
    assert m.settings_service.dependencies.rotate_audio_cache is m.rotate_audio_cache
    assert m.settings_service.dependencies.audio_storage_status is policy.audio_storage_status
    assert m.probe_audio_duration is m.calls_service.dependencies.probe_audio_duration is audio.probe_audio_duration
    assert m.purge_service_history is purge_service_history


@pytest.mark.parametrize('value',[None,'','invalid','nan','inf','-1','0'])
def test_missing_invalid_or_unlimited_setting_never_removes_audio(storage,value):
    ident,path=add_audio(storage,'untouched')
    with storage.sessions() as s:
        if value is not None:setset(s,'storage_gb_limit',value);s.commit()
        assert storage.rotator.rotate_audio_cache(s)==0
        assert path.exists() and s.get(Call,ident).audio_path==str(path)
        result=policy.audio_storage_status(s)
        assert result['configured'] is (value=='0') and result['free_gb'] is None


def test_accounting_uses_only_recordings_with_local_paths(storage):
    add_audio(storage,'call',size=1024**3);add_audio(storage,'microphone',microphone=True,size=2*1024**3)
    with storage.sessions() as s:
        s.add(Call(external_id='remote',audio_path='',audio_size_bytes=999999));s.commit()
        setset(s,'storage_gb_limit','4');s.commit()
        assert policy.audio_storage_status(s)=={'configured':True,'limit_gb':4,'used_gb':3,'free_gb':1}
        assert storage.rotator.rotate_audio_cache(s)==0


def test_rotation_is_bounded_calls_first_and_protects_active_work_and_ledger(storage):
    t=storage;set_limit(t,1);t.rotator.batch_size=2
    first,first_path=add_audio(t,'first',days=10)
    second,second_path=add_audio(t,'second',days=9)
    _,active_path=add_audio(t,'active',days=20,status='processing')
    queued,queued_path=add_audio(t,'claimed',days=20,status='queued')
    mic,mic_path=add_audio(t,'microphone',microphone=True,days=50)
    _,pending_path=add_audio(t,'pending-mic',microphone=True,status='queued')
    claimed_mic,claimed_mic_path=add_audio(t,'claimed-mic',microphone=True)
    with t.sessions() as s:
        s.add(AnalysisJob(call_id=queued,status='processing'))
        s.add(MicrophoneProcessingJob(recording_id=claimed_mic,status='processing'))
        s.add(TranscriptionUsage(call_id=first,period_start=datetime.utcnow().date(),seconds=60,status='consumed',charged_amount=1))
        s.commit();balance=s.get(TranscriptionBillingAccount,1).balance
        assert t.rotator.rotate_audio_cache(s)==2
        assert not first_path.exists() and not second_path.exists() and mic_path.exists()
        assert s.get(Call,first).transcript=='Preserved text' and s.get(Call,second).summary=='Preserved summary'
        assert t.rotator.rotate_audio_cache(s)==1
        assert not mic_path.exists() and s.get(MicrophoneRecording,mic).audio_size_bytes==0
        assert all(p.exists() for p in [active_path,queued_path,pending_path,claimed_mic_path])
        assert s.scalar(select(TranscriptionUsage).where(TranscriptionUsage.call_id==first)).charged_amount==1
        assert s.get(TranscriptionBillingAccount,1).balance==balance


def test_rotation_rereads_limit_between_calls(storage,monkeypatch):
    first,first_path=add_audio(storage,'first',days=10);_,second_path=add_audio(storage,'second')
    storage.rotator.recheck_every=1
    limits=iter([1/(1024**3),1/(1024**3),0])
    monkeypatch.setattr(rotation,'_configured_audio_storage_limit_gb',lambda s:next(limits))
    with storage.sessions() as s:assert storage.rotator.rotate_audio_cache(s)==1
    assert not first_path.exists() and second_path.exists()


def test_unlink_failure_preserves_metadata_and_does_not_block_next_record(storage,monkeypatch):
    first,path=add_audio(storage,'locked',days=10);_,other=add_audio(storage,'other');set_limit(storage,1)
    unlink=Path.unlink
    def remove(p,*args,**kwargs):
        if p==path:raise PermissionError('fixture locked file')
        return unlink(p,*args,**kwargs)
    monkeypatch.setattr(Path,'unlink',remove)
    with storage.sessions() as s:
        assert storage.rotator.rotate_audio_cache(s)==1
        assert s.get(Call,first).audio_path==str(path) and s.get(Call,first).audio_size_bytes==100
    assert path.exists() and not other.exists()


def test_process_lock_and_exception_release(storage,monkeypatch):
    _,path=add_audio(storage,'locked');set_limit(storage,1)
    with storage.sessions() as s:
        storage.rotator.lock.acquire()
        try:assert storage.rotator.rotate_audio_cache(s)==0
        finally:storage.rotator.lock.release()
        monkeypatch.setattr(rotation,'_audio_storage_total',Mock(side_effect=RuntimeError('fixture failure')))
        with pytest.raises(RuntimeError,match='fixture failure'):storage.rotator.rotate_audio_cache(s)
        assert not storage.rotator.lock.locked() and not s.in_transaction() and path.exists()


def test_postgres_advisory_lock_blocks_another_rotator(storage):
    if storage.sessions.kw['bind'].dialect.name!='postgresql':pytest.skip('PostgreSQL advisory transaction lock')
    _,path=add_audio(storage,'cross-process');set_limit(storage,1)
    with storage.sessions() as holder,storage.sessions() as contender:
        holder.execute(text('SELECT pg_advisory_xact_lock(:key)'),{'key':_AUDIO_ROTATION_ADVISORY_LOCK})
        assert storage.rotator.rotate_audio_cache(contender)==0 and path.exists()
        holder.rollback()
        assert storage.rotator.rotate_audio_cache(contender)==1 and not path.exists()


@pytest.mark.parametrize('output,returncode,expected',[('10.7',0,11),('-10',0,0),('garbage',0,0),('8',1,0)])
def test_duration_probe_keeps_existing_result_and_fallback(monkeypatch,output,returncode,expected):
    run=Mock(return_value=SimpleNamespace(stdout=output,returncode=returncode));monkeypatch.setattr(audio.subprocess,'run',run)
    assert audio.probe_audio_duration(Path('sample.wav'))==expected
    assert run.call_args.args[0][-1]=='sample.wav' and run.call_args.kwargs['timeout']==30
    run.side_effect=OSError('ffprobe unavailable');assert audio.probe_audio_duration(Path('sample.wav'))==0


def add_event(s,model,name,days,status):
    now=datetime.utcnow()
    values={'dedup_key':name,'event_type':'fixture','event_at':now,'received_at':now-timedelta(days=days),'status':status}
    if model is MangoWebhookEvent:values['recording_id']=name
    else:values.update(provider='rostelecom',external_id=name)
    s.add(model(**values))


def test_history_only_removes_old_completed_events_from_both_providers(storage):
    with storage.sessions() as s:
        for model in [MangoWebhookEvent,TelephonyWebhookEvent]:
            for name,days,status in [('old',91,'done'),('new',89,'done'),('retry',100,'pending'),('failed',100,'failed')]:
                add_event(s,model,name,days,status)
        s.commit();assert purge_service_history(s)==2
        for model in [MangoWebhookEvent,TelephonyWebhookEvent]:
            assert set(s.scalars(select(model.dedup_key)))=={'new','retry','failed'}
        assert s.scalar(select(func.count(Call.id)))==2 and s.get(TranscriptionBillingAccount,1).balance==100


def test_history_batch_is_capped_independently_for_each_provider(storage):
    with storage.sessions() as s:
        for model in [MangoWebhookEvent,TelephonyWebhookEvent]:
            for i in range(5001):add_event(s,model,str(i),100,'done')
        s.commit();assert purge_service_history(s)==10000
        assert s.scalar(select(func.count(MangoWebhookEvent.id)))==s.scalar(select(func.count(TelephonyWebhookEvent.id)))==1
        assert purge_service_history(s)==2


def test_maintenance_schedule_preserves_cutoffs_and_runs_daily_statistics(storage,monkeypatch):
    t=storage;clock=SimpleNamespace(now=21600.0);monkeypatch.setattr(maintenance,'time',SimpleNamespace(monotonic=lambda:clock.now))
    with t.sessions() as s:
        for days in [59,61]:s.add(ActivityLog(action='fixture',created_at=datetime.utcnow()-timedelta(days=days)))
        for days in [29,31]:s.add(LiveSession(entry_id=str(days),call_id=str(days),updated_at=datetime.utcnow()-timedelta(days=days)))
        add_event(s,MangoWebhookEvent,'old',91,'done');s.commit()
    refresh=Mock();monkeypatch.setattr(maintenance,'refresh_daily_call_stats',refresh)
    result=t.maintenance._storage_maintenance_once()
    assert result=={'audio_removed':0,'calls_removed':0,'missed_calls_removed':0,
                    'microphones':{'audio_removed':0,'transcripts_removed':0},'activity_removed':1,
                    'webhook_events_removed':1,'live_sessions_removed':1}
    clock.now+=21599;assert t.maintenance._storage_maintenance_once()=={'audio_removed':0,'calls_removed':0,'missed_calls_removed':0}
    clock.now+=1;assert t.maintenance._storage_maintenance_once()['activity_removed']==0
    assert refresh.call_count==3
    with t.sessions() as s:
        assert s.scalar(select(func.count(ActivityLog.id)))==s.scalar(select(func.count(LiveSession.id)))==1


def test_retention_failure_does_not_advance_schedule(storage,monkeypatch):
    monkeypatch.setattr(maintenance,'time',SimpleNamespace(monotonic=lambda:21600.0))
    cleanup=Mock(side_effect=RuntimeError('fixture retention'));monkeypatch.setattr(maintenance,'purge_microphone_retention',cleanup)
    with pytest.raises(RuntimeError,match='fixture retention'):storage.maintenance._storage_maintenance_once()
    assert storage.maintenance.microphone_retention_last==0
    cleanup.side_effect=None;cleanup.return_value={'audio_removed':0,'transcripts_removed':0}
    storage.maintenance._storage_maintenance_once();assert cleanup.call_count==2


def test_worker_offloads_each_minute_continues_after_error_and_propagates_cancel(storage,monkeypatch,capsys):
    attempts=[]
    async def sleep(delay):assert delay==60
    async def to_thread(callback):
        attempts.append(callback)
        if len(attempts)==1:raise RuntimeError('fixture failure')
        raise asyncio.CancelledError
    monkeypatch.setattr(maintenance.asyncio,'sleep',sleep);monkeypatch.setattr(maintenance.asyncio,'to_thread',to_thread)
    with pytest.raises(asyncio.CancelledError):asyncio.run(storage.maintenance._storage_maintenance_worker())
    assert len(attempts)==2 and all(cb.__self__ is storage.maintenance for cb in attempts)
    assert 'Storage maintenance error: RuntimeError' in capsys.readouterr().out
