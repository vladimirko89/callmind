"""Transcription, persisted analysis and real queue behavior with local transports."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select, func

from app.models import Call, Operator, Script, Trigger, Notification
from app.modules.billing.models import TranscriptionUsage, TranscriptionBillingAccount
from app.modules.billing.transcription import reserve_transcription_usage
from app.modules.call_analysis import engine, processing, queue, resilience, transcription, verification, worker
from app.modules.call_analysis.engine import CallAnalysisEngine
from app.modules.call_analysis.models import AnalysisJob
from app.modules.call_analysis.processing import CallProcessor
from app.modules.call_analysis.queue import AnalysisQueue, enqueue_analysis, claim_analysis_job
from app.modules.call_analysis.resilience import DeepSeekCircuit
from app.modules.call_analysis.state import AnalysisState
from app.modules.call_analysis.worker import AnalysisWorkers
from app.modules.notifications import telegram
from app.modules.settings.service import setset
from test_reports_module import reports

SPEECH='Оператор: Добрый день, чем могу помочь? Клиент: Прошу оформить заказ с доставкой завтра.'


@pytest.fixture
def analysis(reports,tmp_path):
    telegram.Base.metadata.create_all(reports.sessions.kw['bind'])
    state=AnalysisState();circuit=DeepSeekCircuit()
    jobs=AnalysisQueue(pause_remaining=circuit.deepseek_pause_remaining,active_jobs=state.active_jobs)
    payload={'summary':'Processed call','target':{'is_target':True},'emotion':{'score':-2,'label':'negative'},
             'custom_score':8,'conversion':{'success':True,'sale_amount':'1 500,50'},'search_tags':['доставка']}
    processor=CallProcessor(state=state,session_factory=reports.sessions,deep_analysis=AsyncMock(return_value=payload),
        transcribe=AsyncMock(return_value=(SPEECH,[{'start':0,'end':10,'speaker':'Клиент','text':SPEECH}])),
        apply_combined_reports=AsyncMock(),evaluate_script_internal=AsyncMock(),download_telephony_recording=AsyncMock())
    workers=AnalysisWorkers(processor,jobs,pause_remaining=circuit.deepseek_pause_remaining,session_factory=reports.sessions)
    with reports.sessions() as s:setset(s,'tasks_enabled','0');s.commit()
    return SimpleNamespace(**vars(reports),state=state,circuit=circuit,jobs=jobs,processor=processor,workers=workers,
                           engine=CallAnalysisEngine(circuit),payload=payload,tmp=tmp_path)


def add_call(t,**values):
    with t.sessions() as s:
        row=Call(external_id='analysis-'+str(s.scalar(select(func.count(Call.id)))),operator_id=t.ids.anna,
                 started_at=datetime.utcnow(),duration=60,**values)
        s.add(row);s.commit();return row.id


def reserve_and_enqueue(t,cid,**options):
    with t.sessions() as s:
        call=s.get(Call,cid);reserve_transcription_usage(s,call);s.commit()
        return enqueue_analysis(s,call,**options).id


async def stop_at_sleep(delay):raise asyncio.CancelledError


def run_worker(t,monkeypatch,**options):
    monkeypatch.setattr(worker.asyncio,'sleep',stop_at_sleep)
    with pytest.raises(asyncio.CancelledError):asyncio.run(t.workers._analysis_worker(**options))


def ai_response(content):
    return httpx.Response(200,request=httpx.Request('POST','https://example.test'),json={'choices':[{'message':{'content':content}}]})


def test_shared_state_models_callbacks_and_compatibility():
    from app import main as m, models
    assert m.AnalysisJob is models.AnalysisJob is AnalysisJob
    assert m.call_processor.state is m.analysis_workers.state is m.analysis_state
    assert m._ACTIVE_ANALYSIS_JOBS is m.analysis_queue.active_jobs is m.analysis_state.active_jobs
    assert m._ANALYZE_LOCK is m.analysis_state.lock and m.ANALYSIS_TASKS is m.analysis_state.tasks
    assert m.deep_analysis.__self__.circuit is m.deepseek_circuit
    assert m.research_engine.record_failure.__self__ is m.deepseek_circuit
    assert m.microphone_processor.transcribe is m.call_processor.transcribe is m.transcribe
    assert m.calls_service.dependencies.enqueue_analysis is enqueue_analysis
    assert m.call_processor.apply_combined_reports.__self__ is m.report_classifier
    assert m.call_processor.evaluate_script_internal.__self__ is m.script_evaluator


def test_provider_pause_backoff_cap_and_reset(monkeypatch):
    clock=SimpleNamespace(now=100.0);monkeypatch.setattr(resilience,'time',SimpleNamespace(monotonic=lambda:clock.now))
    circuit=DeepSeekCircuit()
    assert [circuit.record_deepseek_failure() for _ in range(6)]==[60,120,240,480,600,600]
    assert circuit.deepseek_pause_remaining()==600
    clock.now+=599.2;assert circuit.deepseek_pause_remaining()==1
    circuit.record_deepseek_success();assert circuit.deepseek_pause_remaining()==0 and circuit.failures==0


@pytest.mark.parametrize('provider',['local_whisper','local_tone','nexara'])
def test_transcription_transport_preserves_text_segments_and_closes_file(analysis,monkeypatch,provider):
    path=analysis.tmp/'sample.mp3';path.write_bytes(b'fixture-audio')
    seen=[];options=[];Client=httpx.AsyncClient
    def handler(request):
        seen.append(request)
        assert b'fixture-audio' in request.read()
        return httpx.Response(200,json={'text':SPEECH,'segments':[{'start':1,'end':2,'speaker':'client','text':'заказ'}]})
    def client(**kwargs):options.append(kwargs);return Client(transport=httpx.MockTransport(handler),**kwargs)
    monkeypatch.setattr(transcription.httpx,'AsyncClient',client)
    with analysis.sessions() as s:
        setset(s,'transcriber',provider);setset(s,'nexara_api_key','fixture-only-key');s.commit()
        result=asyncio.run(transcription.transcribe(s,str(path)));assert not s.in_transaction()
    assert result==(SPEECH,[{'start':1,'end':2,'speaker':'client','text':'заказ'}])
    if provider=='nexara':
        assert str(seen[0].url)=='https://api.nexara.ru/v1/audio/transcriptions'
        assert seen[0].headers['authorization']=='Bearer fixture-only-key' and options[0]['timeout']==300
    else:
        assert str(seen[0].url).endswith('/v1/transcribe') and options[0]['trust_env'] is False
    path.rename(path.with_suffix('.closed'))


def test_demo_transcription_requires_explicit_opt_in(analysis,monkeypatch):
    monkeypatch.setenv('ALLOW_DEMO_TRANSCRIPT','0')
    with analysis.sessions() as s:
        setset(s,'transcriber','unknown');s.commit()
        with pytest.raises(RuntimeError,match='Транскрибация недоступна'):asyncio.run(transcription.transcribe(s,'unused'))
        monkeypatch.setenv('ALLOW_DEMO_TRANSCRIPT','1')
        value,segments=asyncio.run(transcription.transcribe(s,'unused'));assert '45821' in value and len(segments)==8


def test_engine_prompt_catalogue_order_and_provider_failure_state(analysis,monkeypatch):
    criteria=[SimpleNamespace(id=i,name=str(i),description='Rule') for i in [3,1]]
    tracked=AsyncMock(return_value=ai_response(json.dumps({'summary':'ok','topic':'курьер'})))
    monkeypatch.setattr(engine.deepseek_budget,'tracked_post',tracked)
    with analysis.sessions() as s:
        result=asyncio.run(analysis.engine.deep_analysis(s,SPEECH,criteria,[],[]))
        assert result['topic']=='Доставка / логистика' and not s.in_transaction()
    body=tracked.await_args.kwargs['json'];assert body['thinking']=={'type':'disabled'}
    prompt=body['messages'][1]['content'];assert prompt.index('"id":1')<prompt.index('"id":3')
    assert SPEECH in prompt and analysis.circuit.failures==0
    tracked.return_value=ai_response('not json')
    with analysis.sessions() as s:
        with pytest.raises(RuntimeError,match='некорректный JSON'):asyncio.run(analysis.engine.deep_analysis(s,SPEECH,[],[],[]))
        count=tracked.await_count
        with pytest.raises(RuntimeError,match='временно недоступен'):asyncio.run(analysis.engine.deep_analysis(s,SPEECH,[],[],[]))
        assert tracked.await_count==count and analysis.circuit.failures==1


def test_engine_timeout_and_missing_key_fallback(analysis,monkeypatch):
    tracked=AsyncMock(side_effect=asyncio.TimeoutError);monkeypatch.setattr(engine.deepseek_budget,'tracked_post',tracked)
    with analysis.sessions() as s:
        with pytest.raises(asyncio.TimeoutError):asyncio.run(analysis.engine.deep_analysis(s,SPEECH,[],[],[]))
        assert analysis.circuit.deepseek_pause_remaining()>0
        setset(s,'deepseek_api_key','');setset(s,'laarc_enabled','0');s.commit()
        value=asyncio.run(analysis.engine.deep_analysis(s,SPEECH,[],[],[]))
        assert value['laarc']=={} and value['target']['is_target'] is False
    tracked.assert_awaited_once()


@pytest.mark.parametrize('checked,initiator,offered',[
    ({'client_requested_before':True,'client_evidence':'Клиент просил'},'client',False),
    ({'operator_evidence':'Оператор предложил'},'operator',True),({},'none',False)])
def test_upsell_verification_preserves_positive_evidence_rules(analysis,monkeypatch,checked,initiator,offered):
    monkeypatch.setattr(verification.deepseek_budget,'tracked_post',AsyncMock(return_value=ai_response(json.dumps(checked))))
    with analysis.sessions() as s:
        result=asyncio.run(verification.verify_upsell_claim(s,SPEECH,{'upsell_offered':True,'upsell_success':True}))
        assert result['upsell_initiator']==initiator and result['upsell_offered'] is offered


def test_full_processing_consumes_reservation_once_and_preserves_side_effects(analysis,monkeypatch):
    t=analysis;path=t.tmp/'call.mp3';path.write_bytes(b'audio')
    cid=add_call(t,audio_path=str(path),transcript='');reserve_and_enqueue(t,cid)
    with t.sessions() as s:
        s.add_all([Script(name='First',text='Script one'),Script(name='Second',text='Script two')])
        trigger=Trigger(name='Important',description='Rule');s.add(trigger);s.commit();tid=trigger.id
        before=s.get(TranscriptionBillingAccount,1).balance
    t.payload['trigger_matches']=[{'id':tid,'match':True,'title':'Alert','reason':'Evidence'}]
    monkeypatch.setattr(processing,'index_call',lambda *args:None)
    run_worker(t,monkeypatch)
    with t.sessions() as s:
        call=s.get(Call,cid);assert call.status=='processed' and call.analysis_progress==100
        assert call.transcript==SPEECH and json.loads(call.segments_json)[0]['start']==0
        assert call.sale_amount==1500.5 and call.custom_score==8 and call.emotion_score==-2
        assert s.scalar(select(TranscriptionUsage).where(TranscriptionUsage.call_id==cid)).status=='consumed'
        assert s.get(TranscriptionBillingAccount,1).balance==before
        assert s.scalar(select(AnalysisJob).where(AnalysisJob.call_id==cid)) is None
        assert s.scalar(select(func.count(Notification.id)).where(Notification.call_id==cid))==1
        enqueue_analysis(s,call,priority=100,manual=True)
    run_worker(t,monkeypatch,manual_lane=True)
    t.processor.transcribe.assert_awaited_once()
    assert t.processor.apply_combined_reports.await_count==2 and t.processor.evaluate_script_internal.await_count==4
    with t.sessions() as s:
        assert s.get(TranscriptionBillingAccount,1).balance==before
        assert s.scalar(select(func.count(Notification.id)).where(Notification.call_id==cid))==1
    assert not t.state.active_jobs and t.state.lock._value==2


def test_download_failure_and_ai_retry_keep_persisted_transcript(analysis,monkeypatch):
    t=analysis;cid=add_call(t,recording_id='recording',transcript='')
    jid=reserve_and_enqueue(t,cid);t.processor.download_telephony_recording.return_value=''
    run_worker(t,monkeypatch)
    with t.sessions() as s:
        call=s.get(Call,cid);assert call.status=='error' and 'Не удалось получить запись' in call.analysis_stage
        job=s.get(AnalysisJob,jid);assert job.status=='queued' and job.attempts==1
        call.audio_path=str(t.tmp/'downloaded.wav');call.recording_id='';s.commit()
        enqueue_analysis(s,call,priority=100,manual=True)
    t.processor.deep_analysis.side_effect=RuntimeError('DeepSeek unavailable')
    run_worker(t,monkeypatch,manual_lane=True)
    with t.sessions() as s:
        call=s.get(Call,cid);job=s.get(AnalysisJob,jid)
        assert call.transcript==SPEECH and call.status=='queued' and job.available_at>datetime.utcnow()
        assert s.scalar(select(TranscriptionUsage).where(TranscriptionUsage.call_id==cid)).status=='consumed'
    assert not t.state.active_jobs and t.state.lock._value==2


def test_queue_priorities_manual_lane_and_category_fallback(analysis):
    t=analysis;ids={}
    for category,priority,attempts in [('live',10,0),('fresh',0,0),('backlog',-10,0),('retry',-20,2),('manual',100,0)]:
        cid=add_call(t,transcript=SPEECH)
        with t.sessions() as s:
            job=enqueue_analysis(s,s.get(Call,cid),priority=priority,manual=category=='manual');job.attempts=attempts;s.commit();ids[category]=job.id
    with t.sessions() as s:
        assert claim_analysis_job(s,True).id==ids['manual']
        for category in ['fresh','backlog','retry','live']:assert claim_analysis_job(s,category=category).id==ids[category]
        assert claim_analysis_job(s) is None
    cid=add_call(t,transcript=SPEECH)
    with t.sessions() as s:
        job=enqueue_analysis(s,s.get(Call,cid),priority=10);assert claim_analysis_job(s,category='backlog').id==job.id


def test_duplicate_enqueue_keeps_processing_and_manual_retries_reset_attempts(analysis):
    cid=add_call(analysis,transcript=SPEECH)
    with analysis.sessions() as s:
        call=s.get(Call,cid);job=enqueue_analysis(s,call);jid=job.id
        job.attempts=4;job.status='processing';s.commit()
        same=enqueue_analysis(s,call,priority=100,manual=True)
        assert same.id==jid and same.status=='processing' and same.attempts==4 and same.priority==100
        same.status='failed';s.commit();enqueue_analysis(s,call,priority=100,manual=True)
        assert same.status=='queued' and same.attempts==0 and call.status=='reanalyzing'


def test_no_speech_stops_after_three_attempts_and_clears_quality(analysis):
    cid=add_call(analysis,transcript='',target=True,conversion_success=True,upsell_offered=True,custom_score=8)
    with analysis.sessions() as s:
        job=enqueue_analysis(s,s.get(Call,cid));job.attempts=3
        analysis.jobs.retry_analysis_job(s,job,'Транскрипт пуст: анализ невозможен')
        call=s.get(Call,cid)
        assert job.status==call.status=='no_speech'
        assert not call.target and not call.quality_eligible and not call.conversion_success and not call.upsell_offered
        assert call.custom_score==0 and call.custom_details_json=='[]'


def test_recovery_excludes_active_jobs_and_requeues_missing_calls(analysis):
    jobs=[]
    with analysis.sessions() as s:
        for i in range(2):
            cid=add_call(analysis,transcript=SPEECH)
            job=enqueue_analysis(s,s.get(Call,cid));job.status='processing';job.updated_at=datetime.utcnow()-timedelta(minutes=10);s.commit();jobs.append(job.id)
    analysis.state.active_jobs.add(jobs[0]);missing=add_call(analysis,transcript=SPEECH,status='error')
    with analysis.sessions() as s:
        assert analysis.jobs.repair_analysis_queue(s)==(1,1)
        assert s.get(AnalysisJob,jobs[0]).status=='processing' and s.get(AnalysisJob,jobs[1]).status=='queued'
        assert s.scalar(select(AnalysisJob).where(AnalysisJob.call_id==missing)).priority==-10


def test_worker_rechecks_disabled_operator_and_releases_slot(analysis,monkeypatch):
    cid=add_call(analysis,transcript=SPEECH);reserve_and_enqueue(analysis,cid)
    with analysis.sessions() as s:s.get(Operator,analysis.ids.anna).analysis_enabled=False;s.commit()
    run_worker(analysis,monkeypatch)
    with analysis.sessions() as s:
        assert s.get(Call,cid).status=='operator_disabled' and not s.scalars(select(AnalysisJob)).all()
    analysis.processor.deep_analysis.assert_not_awaited();assert analysis.state.lock._value==2


def test_feeder_queues_bounded_legacy_batch_and_background_cleans_task(analysis,monkeypatch):
    ids=[add_call(analysis,transcript=SPEECH,analysis_version=1) for _ in range(3)]
    excluded=add_call(analysis,transcript='',status='no_speech',analysis_version=1)
    monkeypatch.setenv('REANALYSIS_BATCH_SIZE','2')
    async def sleep(delay):
        if delay!=10:raise asyncio.CancelledError
    monkeypatch.setattr(worker.asyncio,'sleep',sleep)
    with pytest.raises(asyncio.CancelledError):asyncio.run(analysis.workers._legacy_reanalysis_feeder())
    with analysis.sessions() as s:
        jobs=s.scalars(select(AnalysisJob)).all();assert len(jobs)==2 and all(j.call_id in ids for j in jobs)
        assert excluded not in {j.call_id for j in jobs}
    analysis.state.tasks[999999]='placeholder'
    asyncio.run(analysis.processor._reanalyze_background(999999));assert not analysis.state.tasks


def test_postgres_workers_claim_distinct_jobs(analysis):
    if analysis.sessions.kw['bind'].dialect.name!='postgresql':pytest.skip('PostgreSQL SKIP LOCKED')
    ids=[]
    for _ in range(2):
        cid=add_call(analysis,transcript=SPEECH)
        with analysis.sessions() as s:ids.append(enqueue_analysis(s,s.get(Call,cid)).id)
    barrier=Barrier(2)
    def claim():
        with analysis.sessions() as s:
            barrier.wait(timeout=10);return claim_analysis_job(s).id
    with ThreadPoolExecutor(max_workers=2) as pool:claimed=list(pool.map(lambda _:claim(),range(2)))
    assert set(claimed)==set(ids)
