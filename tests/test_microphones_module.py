"""Independent microphone API and real durable workers, with synthetic ASR/AI responses."""
import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, func

from test_reports_module import reports
from app.core.database import db
from app.models import Call, TranscriptionBillingAccount, BillingTransaction
from app.modules.settings.service import setset
from app.modules.microphones.models import MicrophonePoint, MicrophoneRecording, MicrophoneConversation, MicrophoneProcessingJob, MicrophoneConversationJob
from app.modules.microphones.api import create_router
from app.modules.microphones.uploads import MicrophoneUploads
from app.modules.microphones.processing import MicrophoneProcessor
from app.modules.microphones import worker, uploads, retention, queue


@pytest.fixture
def microphones(reports,tmp_path):
    directory=tmp_path/'audio';directory.mkdir()
    with reports.sessions() as s:
        for key,value in {'microphones_enabled':'1','microphone_price_per_1000_characters':'1','microphone_conversation_gap_seconds':'300'}.items():setset(s,key,value)
        s.commit()
    upload=MicrophoneUploads(probe_audio_duration=Mock(return_value=10),rotate_audio_cache=Mock(),upload_dir=directory)
    processor=MicrophoneProcessor(transcribe=AsyncMock(return_value=('Общий канал: Здравствуйте',[])),
        boundary_decision=AsyncMock(return_value=(True,.98,'continuation')),
        deep_analysis=AsyncMock(side_effect=lambda *a:({'summary':'Fixture summary','sentiment':'positive','topic':'Must be removed'},1000)))
    workers=worker.MicrophoneWorkers(processor,session_factory=reports.sessions)
    def session_dependency():
        with reports.sessions() as s:yield s
    app=FastAPI();app.include_router(create_router(upload));app.dependency_overrides[db]=session_dependency
    client=TestClient(app);client.cookies.set('session',reports.tokens['admin'])
    try:yield SimpleNamespace(**{**vars(reports),'client':client},upload=upload,processor=processor,workers=workers,directory=directory)
    finally:client.close()


def activate(t,name='Test point'):
    response=t.client.post('/api/microphones',json={'name':name});assert response.status_code==200,response.text
    created=response.json()
    response=t.client.post('/api/microphones/v1/activate',json={'activation_code':created['activation_code'],'device_id':'test-device','app_version':'1.0'})
    assert response.status_code==200,response.text
    return created,{'Authorization':'Bearer '+response.json()['token']}


def upload(t,headers,external_id='fragment-0001',offset=0,**kwargs):
    started=(datetime.utcnow()-timedelta(minutes=1)+timedelta(seconds=offset)).isoformat()+'Z'
    return t.client.post('/api/microphones/v1/recordings',headers=headers,
        data={'external_id':external_id,'started_at':started,**kwargs},files={'audio':('fragment.wav',b'RIFF-fixture','audio/wav')})


async def stop_at_sleep(delay):raise asyncio.CancelledError


def run_worker(t,monkeypatch,conversations=False):
    monkeypatch.setattr(worker.asyncio,'sleep',stop_at_sleep)
    method=t.workers._microphone_conversation_worker if conversations else t.workers._microphone_worker
    with pytest.raises(asyncio.CancelledError):asyncio.run(method())


def make_conversations_due(t):
    with t.sessions() as s:
        for job in s.scalars(select(MicrophoneConversationJob)):job.available_at=datetime.utcnow()-timedelta(seconds=1)
        s.commit()


def test_device_activation_config_revocation_and_role_boundaries(microphones):
    t=microphones;created,headers=activate(t)
    assert t.client.post('/api/microphones/v1/activate',json={'activation_code':created['activation_code'],'device_id':'other'}).status_code==401
    assert t.client.get('/api/microphones/v1/config',headers=headers).json()['conversation_gap_seconds']==300
    assert t.client.post('/api/microphones/v1/heartbeat',headers=headers,json={'app_version':'2.0'}).status_code==200
    assert t.client.get('/api/microphones').json()['points'][0]['connection_status']=='working'
    t.client.cookies.set('session',t.tokens['supervisor'])
    assert t.client.patch(f"/api/microphones/{created['id']}",json={'name':'Updated point'}).status_code==200
    assert t.client.delete(f"/api/microphones/{created['id']}").status_code==403
    assert t.client.post('/api/microphones/settings',json={'price_per_1000_characters':1}).status_code==403
    t.client.cookies.set('session',t.tokens['analyst']);assert t.client.get('/api/microphones').status_code==403
    assert t.client.delete('/api/microphones/v1/connection',headers=headers).json()['data_preserved']
    assert t.client.get('/api/microphones/v1/config',headers=headers).status_code==401
    with t.sessions() as s:assert s.get(MicrophonePoint,created['id']).name=='Updated point'


def test_upload_replay_snapshot_and_failure_cleanup(microphones,monkeypatch):
    t=microphones;created,headers=activate(t)
    first=upload(t,headers);assert first.status_code==200,first.text
    ident=first.json()['recording']['id']
    with t.sessions() as s:setset(s,'microphone_price_per_1000_characters','9');s.commit()
    repeated=upload(t,headers);assert repeated.json()['replayed'] and repeated.json()['recording']['id']==ident
    assert len(list(t.directory.iterdir()))==1
    t.upload.rotate_audio_cache.assert_called_once()
    with t.sessions() as s:
        recording=s.get(MicrophoneRecording,ident)
        assert recording.price_per_1000_characters==1
        assert s.scalar(select(func.count(MicrophoneProcessingJob.id)))==1
        assert s.scalar(select(func.count(MicrophoneConversationJob.id)))==1
        assert s.scalar(select(func.count(Call.id)))==2
    monkeypatch.setattr(uploads,'MICROPHONE_MAX_UPLOAD_BYTES',3)
    assert upload(t,headers,'too-large-0001').status_code==413
    assert len(list(t.directory.iterdir()))==1
    with t.sessions() as s:assert s.scalar(select(func.count(MicrophoneRecording.id)))==1
    monkeypatch.setattr(uploads,'MICROPHONE_MAX_UPLOAD_BYTES',1024)
    t.upload.probe_audio_duration.return_value=14401
    assert upload(t,headers,'too-long-0001').status_code==422
    assert len(list(t.directory.iterdir()))==1


@pytest.mark.parametrize('same',[True,False])
def test_workers_transcribe_group_and_charge_whole_conversations(microphones,monkeypatch,same):
    t=microphones;created,headers=activate(t)
    t.processor.boundary_decision.return_value=(same,.98,'fixture boundary')
    assert upload(t,headers).status_code==200
    assert upload(t,headers,'fragment-0002',offset=15).status_code==200
    run_worker(t,monkeypatch);make_conversations_due(t);run_worker(t,monkeypatch,True)
    count=1 if same else 2
    with t.sessions() as s:
        conversations=list(s.scalars(select(MicrophoneConversation)))
        assert len(conversations)==count and all(c.status=='processed' and c.charged_amount==1 for c in conversations)
        assert all(c.topic=='' and 'Must be removed' not in c.analysis_json for c in conversations)
        assert s.scalar(select(func.count(BillingTransaction.id)))==count
        assert s.get(TranscriptionBillingAccount,1).balance==100-count
        assert s.scalar(select(func.count(MicrophoneProcessingJob.id)))==s.scalar(select(func.count(MicrophoneConversationJob.id)))==0
        ident=conversations[0].id
    response=t.client.get(f'/api/microphones/conversations/{ident}')
    assert response.json()['content_withheld'] is False and 'Общий канал:' not in response.json()['transcript']
    assert t.client.post(f'/api/microphones/conversations/{ident}/resume').status_code==200
    assert t.processor.deep_analysis.await_count==count


@pytest.mark.parametrize('attempts,error,job_status,recording_status',[(0,'ASR unavailable','queued','queued'),(2,'Транскрипт пуст: речь не распознана','no_speech','no_speech'),(4,'ASR unavailable','failed','error')])
def test_recording_worker_preserves_retry_and_terminal_states(microphones,monkeypatch,attempts,error,job_status,recording_status):
    t=microphones;_,headers=activate(t);assert upload(t,headers).status_code==200
    with t.sessions() as s:s.scalar(select(MicrophoneProcessingJob)).attempts=attempts;s.commit()
    t.processor.transcribe.side_effect=RuntimeError(error);run_worker(t,monkeypatch)
    with t.sessions() as s:
        job=s.scalar(select(MicrophoneProcessingJob));recording=s.scalar(select(MicrophoneRecording))
        assert job.status==job_status and job.attempts==attempts+1 and recording.status==recording_status
        if job_status=='queued':assert job.available_at>datetime.utcnow()
        assert s.get(TranscriptionBillingAccount,1).balance==100


def test_conversation_waits_for_fragments_without_spending_retry(microphones,monkeypatch):
    t=microphones;_,headers=activate(t);upload(t,headers);make_conversations_due(t)
    run_worker(t,monkeypatch,True)
    with t.sessions() as s:
        job=s.scalar(select(MicrophoneConversationJob))
        assert job.status=='queued' and job.attempts==0 and job.available_at>datetime.utcnow()
        assert s.scalar(select(MicrophoneConversation)).status=='transcribing'
    t.processor.deep_analysis.assert_not_awaited()


@pytest.mark.parametrize('attempts,status',[(0,'queued'),(4,'failed')])
def test_conversation_worker_keeps_analysis_retry_policy(microphones,monkeypatch,attempts,status):
    t=microphones;_,headers=activate(t);upload(t,headers);run_worker(t,monkeypatch);make_conversations_due(t)
    with t.sessions() as s:s.scalar(select(MicrophoneConversationJob)).attempts=attempts;s.commit()
    t.processor.deep_analysis.side_effect=RuntimeError('AI unavailable');run_worker(t,monkeypatch,True)
    with t.sessions() as s:
        job=s.scalar(select(MicrophoneConversationJob));assert job.status==status and job.attempts==attempts+1
        assert s.scalar(select(func.count(BillingTransaction.id)))==0


def test_awaiting_balance_resume_reuses_analysis_and_charges_once(microphones,monkeypatch):
    t=microphones;_,headers=activate(t);upload(t,headers)
    with t.sessions() as s:s.get(TranscriptionBillingAccount,1).balance=0;s.commit()
    run_worker(t,monkeypatch);make_conversations_due(t);run_worker(t,monkeypatch,True)
    with t.sessions() as s:
        conversation=s.scalar(select(MicrophoneConversation));ident=conversation.id
        assert conversation.status=='awaiting_balance' and s.scalar(select(func.count(MicrophoneConversationJob.id)))==0
    hidden=t.client.get(f'/api/microphones/conversations/{ident}').json()
    assert hidden['content_withheld'] and 'transcript' not in hidden
    assert t.client.post(f'/api/microphones/conversations/{ident}/resume').status_code==409
    with t.sessions() as s:s.get(TranscriptionBillingAccount,1).balance=2;s.commit()
    assert t.client.post(f'/api/microphones/conversations/{ident}/resume').json()['charged']
    assert t.client.post(f'/api/microphones/conversations/{ident}/resume').status_code==200
    t.processor.deep_analysis.assert_awaited_once()
    with t.sessions() as s:
        assert s.get(TranscriptionBillingAccount,1).balance==1 and s.scalar(select(func.count(BillingTransaction.id)))==1


def test_retention_and_admin_delete_preserve_ledger_and_protect_busy_jobs(microphones,monkeypatch):
    t=microphones;created,headers=activate(t);upload(t,headers)
    run_worker(t,monkeypatch);make_conversations_due(t);run_worker(t,monkeypatch,True)
    with t.sessions() as s:
        conversation=s.scalar(select(MicrophoneConversation));recording=s.scalar(select(MicrophoneRecording));ident=conversation.id
        conversation.ended_at=recording.started_at=datetime.utcnow()-timedelta(days=400)
        s.add(MicrophoneConversationJob(conversation_id=ident,status='processing'));s.commit()
        assert retention.purge_microphone_retention(s)=={'audio_removed':1,'transcripts_removed':0}
    assert t.client.delete(f'/api/microphones/conversations/{ident}').status_code==409
    with t.sessions() as s:
        s.delete(s.scalar(select(MicrophoneConversationJob)));s.commit()
        assert retention.purge_microphone_retention(s)['transcripts_removed']==1
        conversation=s.get(MicrophoneConversation,ident)
        assert not conversation.transcript and conversation.summary=='Fixture summary'
    assert t.client.delete(f"/api/microphones/{created['id']}").json()['billing_history_preserved']
    with t.sessions() as s:
        assert s.scalar(select(func.count(MicrophoneRecording.id)))==s.scalar(select(func.count(MicrophoneConversation.id)))==0
        assert s.scalar(select(func.count(BillingTransaction.id)))==1 and s.get(TranscriptionBillingAccount,1).balance==99
        assert s.scalar(select(func.count(Call.id)))==2


@pytest.mark.skipif(not os.getenv('CALLMIND_TEST_POSTGRES_URL'),reason='Requires PostgreSQL SKIP LOCKED')
def test_two_workers_claim_distinct_fragments_once(microphones,monkeypatch):
    t=microphones;_,headers=activate(t);upload(t,headers);upload(t,headers,'fragment-0002',offset=600)
    barrier=Barrier(2)
    async def transcribe(s,path):barrier.wait(timeout=15);return 'Fixture speech',[]
    t.processor.transcribe=transcribe;monkeypatch.setattr(worker.asyncio,'sleep',stop_at_sleep)
    def execute():
        with pytest.raises(asyncio.CancelledError):asyncio.run(t.workers._microphone_worker())
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(execute) for _ in range(2)]
        for future in futures:future.result(timeout=30)
    with t.sessions() as s:
        assert s.scalar(select(func.count(MicrophoneProcessingJob.id)))==0
        assert s.scalar(select(func.count(MicrophoneRecording.id)).where(MicrophoneRecording.status=='transcribed'))==2


def test_conversation_without_speech_is_free_and_not_sent_to_ai(microphones,monkeypatch):
    t=microphones;_,headers=activate(t);upload(t,headers)
    with t.sessions() as s:
        recording=s.scalar(select(MicrophoneRecording));recording.status='no_speech';recording.transcript=''
        s.delete(s.scalar(select(MicrophoneProcessingJob)));s.commit()
    make_conversations_due(t);run_worker(t,monkeypatch,True)
    with t.sessions() as s:
        conversation=s.scalar(select(MicrophoneConversation))
        assert conversation.status=='no_speech' and conversation.billing_status=='free'
        assert s.scalar(select(func.count(BillingTransaction.id)))==0
    t.processor.deep_analysis.assert_not_awaited()


def test_legacy_recording_backfill_keeps_paid_content_without_new_charge(microphones):
    t=microphones;created,_=activate(t)
    with t.sessions() as s:
        recording=MicrophoneRecording(point_id=created['id'],external_id='legacy-recording',started_at=datetime.utcnow(),duration=10,
            status='processed',transcript='Old text',summary='Old result',billing_status='paid',charged_amount=Decimal('2'),price_per_1000_characters=Decimal('1'))
        s.add(recording);s.commit()
        assert queue.backfill_microphone_conversations(s)==1
        assert queue.backfill_microphone_conversations(s)==0
        conversation=s.get(MicrophoneConversation,recording.conversation_id)
        assert conversation.transcript=='Old text' and conversation.summary=='Old result'
        assert conversation.billing_status=='paid' and conversation.charged_amount==2
        assert s.get(TranscriptionBillingAccount,1).balance==100
        assert s.scalar(select(func.count(MicrophoneConversationJob.id)))==0


@pytest.mark.parametrize('failure', [False, True])
def test_upload_operation_accepts_plain_stream_and_preserves_cleanup(microphones, failure):
    from io import BytesIO
    t=microphones
    created,_=activate(t)
    class Stream:
        filename='fragment.wav'
        def __init__(self):
            self.source=BytesIO(b'RIFF-fixture')
            self.reads=0
        async def read(self, size):
            self.reads+=1
            if failure and self.reads==2:
                raise OSError('stream interrupted')
            return self.source.read(size)
    with t.sessions() as s:
        point=s.get(MicrophonePoint,created['id'])
        stream=Stream()
        if failure:
            with pytest.raises(OSError,match='stream interrupted'):
                asyncio.run(t.upload.receive_recording(stream,'plain-stream-001',point=point,s=s))
        else:
            result=asyncio.run(t.upload.receive_recording(stream,'plain-stream-001',point=point,s=s))
            assert result['replayed'] is False
            replay=Stream()
            assert asyncio.run(t.upload.receive_recording(replay,'plain-stream-001',point=point,s=s))['replayed'] is True
            assert replay.reads==0
    with t.sessions() as s:
        expected=0 if failure else 1
        assert s.scalar(select(func.count(MicrophoneRecording.id)))==expected
        assert s.scalar(select(func.count(MicrophoneProcessingJob.id)))==expected
        assert len(list(t.directory.iterdir()))==expected


@pytest.mark.parametrize('mode', ['conversations', 'canvas'])
def test_application_search_keeps_fragment_matches_and_page_bounds(microphones, mode):
    from app.modules.microphones import service
    t=microphones;created,headers=activate(t)
    assert upload(t,headers).status_code==200
    with t.sessions() as s:
        fragment=s.scalar(select(MicrophoneRecording))
        fragment.transcript='Unique fragment phrase'
        fragment.status='transcribed'
        conversation=s.get(MicrophoneConversation,fragment.conversation_id)
        conversation.status='processed';conversation.sentiment='positive'
        s.commit()
        data=service.microphones_list(point_id=created['id'],mode=mode,q='unique fragment',status='ready',
                                     sentiment='positive',page=99,page_size=1,s=s)
        assert (data['total'],data['page'],data['pages'])==(1,1,1)
        assert len(data['recordings' if mode=='canvas' else 'conversations'])==1
        assert service.microphones_list(point_id=created['id'],mode=mode,q='not present',s=s)['total']==0


@pytest.mark.parametrize('entity', ['point', 'conversation'])
def test_delete_http_audit_follows_successful_application_commit(microphones, entity):
    from app.modules.identity.models import ActivityLog
    t=microphones;created,headers=activate(t)
    assert upload(t,headers).status_code==200
    with t.sessions() as s:
        conversation=s.scalar(select(MicrophoneConversation))
        identifier=created['id'] if entity=='point' else conversation.id
        path=f"/api/microphones/{identifier}" if entity=='point' else f"/api/microphones/conversations/{identifier}"
        conversation.status='processing';s.commit()
    assert t.client.delete(path).status_code==409
    with t.sessions() as s:
        assert s.scalar(select(func.count(ActivityLog.id)).where(ActivityLog.section=='microphones'))==0
        s.scalar(select(MicrophoneConversation)).status='processed';s.commit()
    response=t.client.delete(path,headers={'x-forwarded-for':'192.0.2.9'})
    assert response.status_code==200 and response.json()['billing_history_preserved'] is True
    with t.sessions() as s:
        log=s.scalar(select(ActivityLog).where(ActivityLog.section=='microphones'))
        assert (log.entity_type,log.entity_id,log.path,log.ip_address)==('microphone_'+entity,str(identifier),path,'192.0.2.9')
        assert s.scalar(select(func.count(MicrophoneRecording.id)))==0
