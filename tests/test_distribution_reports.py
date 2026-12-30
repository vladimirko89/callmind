"""Distribution API, shared inference, scoped aggregates and paid history.

Uses the same isolated SQLite/PostgreSQL fixture as ordinary report tests.
Provider calls use mocks; no customer conversations leave the test process.
"""
import asyncio
import json
from datetime import datetime
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, func

from test_reports_module import reports, run_worker, PERIOD
from app.models import Call, User, BillingTransaction, TranscriptionBillingAccount
from app.modules.reports.models import Report, ReportCall, ReportClassificationJob, HistoricalReportOrder, DistributionResult, DistributionMatch
from app.modules.reports import distribution as d
from app.modules.reports.policy import reports_count
from app.modules.reports.queue import monitored_reports_for_call
from app.modules.settings.service import setset
from app.modules.call_analysis.engine import CallAnalysisEngine
from app.modules.call_analysis.resilience import DeepSeekCircuit


def payload(n=2, **overrides):
    value=dict(kind='distribution', name='Причины обращения', description='Проверка условий',
               distribution_mode='single', idempotency_key=uuid4().hex,
               categories=[dict(name=f'Категория {i}', condition=f'Условие {i}') for i in range(1,n+1)])
    value.update(overrides)
    return value


def live(t, **overrides):
    p=payload(**overrides); r=t.client.post('/api/reports',json=p)
    assert r.status_code==200,r.text
    return r.json()['id'],p


def history(t, **overrides):
    p=payload(**PERIOD,continue_new_calls=False,paid_service_consent=True,**overrides)
    q=t.client.post('/api/reports/historical/quote',json=p)
    assert q.status_code==200,q.text
    p['quote_hash']=q.json()['quote_hash']
    r=t.client.post('/api/reports/historical',json=p)
    assert r.status_code==200,r.text
    return r.json(),p


def raw(report, transcript, verdicts=None):
    verdicts=verdicts or ['yes']+['no']*(len(d.config(report)['categories'])-1)
    return {'report_id':report.id,'categories':[
        {'key':c['key'],'verdict':v,'reason':'Подтверждается репликой','evidence':transcript if v=='yes' else ''}
        for c,v in zip(d.config(report)['categories'],verdicts)]}


def seed_results(t,rid):
    with t.sessions() as s:
        report=s.get(Report,rid)
        for cid in (t.ids.first,t.ids.second):
            call=s.get(Call,cid)
            d.persist(s,report,call,d.parse(raw(report,call.transcript),report,call.transcript))
        s.commit()


def test_fifteen_categories_three_free_slots_no_backfill_or_charge(reports):
    t=reports
    with t.sessions() as s:
        setset(s,'reports_limit','1');s.commit()
    rid,p=live(t,n=15)
    assert t.client.post('/api/reports',json=p).json()['replayed']
    assert t.client.post('/api/reports',json=payload(n=16)).status_code==422
    assert t.client.post('/api/reports',json=payload(n=0)).status_code==422
    dup=payload();dup['categories'][1]['name']=dup['categories'][0]['name'].upper()
    assert t.client.post('/api/reports',json=dup).status_code==422
    live(t);live(t)
    assert t.client.post('/api/reports',json=payload()).status_code==409
    with t.sessions() as s:
        assert d.live_count(s)==3 and reports_count(s)==1
        assert s.get(Report,rid).monitor_after_call_id==t.ids.second
        assert not s.scalar(select(func.count(ReportClassificationJob.id)))
        assert not s.scalar(select(func.count(DistributionResult.id)))
        assert not s.scalar(select(func.count(BillingTransaction.id)))
        assert s.get(TranscriptionBillingAccount,1).balance==Decimal('100')
        assert rid not in [r.id for r in monitored_reports_for_call(s,s.get(Call,t.ids.first))]
    assert t.client.post(f'/api/reports/{rid}/distribution/monitor',json={'enabled':False}).status_code==200
    live(t)
    assert t.client.post(f'/api/reports/{rid}/distribution/monitor',json={'enabled':True}).status_code==409


def test_resume_starts_after_current_calls(reports):
    t=reports;rid,_=live(t)
    t.client.post(f'/api/reports/{rid}/distribution/monitor',json={'enabled':False})
    with t.sessions() as s:
        c=Call(external_id='during-pause',started_at=datetime.utcnow());s.add(c);s.commit();cid=c.id
    assert t.client.post(f'/api/reports/{rid}/distribution/monitor',json={'enabled':True}).status_code==200
    with t.sessions() as s:
        assert s.get(Report,rid).monitor_after_call_id==cid
        assert rid not in [r.id for r in monitored_reports_for_call(s,s.get(Call,cid))]


@pytest.mark.parametrize('mode,verdicts,status',[
    ('single',['yes','no'],'assigned'),('single',['yes','yes'],'ambiguous'),
    ('multiple',['yes','yes'],'assigned'),('single',['no','no'],'unmatched'),
    ('single',['yes','unclear'],'uncertain'),('multiple',['no','unclear'],'uncertain'),
    ('multiple',['yes','unclear'],'assigned')])
def test_decisions_preserve_ambiguity_and_unknowns(mode,verdicts,status):
    r=Report(id=1,distribution_json=json.dumps(d.definition(payload(distribution_mode=mode))))
    speech='Клиент: Мне не подходит предложенное время.'
    result=d.parse(raw(r,speech,verdicts),r,speech)
    assert result['status']==status
    assert len(result['matches'])==verdicts.count('yes')


@pytest.mark.parametrize('change',['invented_quote','missing_category','duplicate_category'])
def test_invalid_provider_results_are_rejected(change):
    r=Report(id=1,distribution_json=json.dumps(d.definition(payload())))
    speech='Клиент: Мне не подходит предложенное время.';value=raw(r,speech)
    if change=='invented_quote':value['categories'][0]['evidence']='Выдуманный факт из другого разговора'
    elif change=='missing_category':value['categories'].pop()
    else:value['categories'][1]['key']='1'
    with pytest.raises(ValueError):d.parse(value,r,speech)


@pytest.mark.parametrize('valid',[True,False])
def test_live_distribution_shares_main_request_never_reuploads_transcript(reports,monkeypatch,valid):
    t=reports;rid,_=live(t,n=15)
    speech='Оператор: Добрый день. Клиент: Мне не подходит время, предложите другую дату.'
    with t.sessions() as s:
        call=Call(external_id='fresh-distribution',operator_id=t.ids.anna,started_at=datetime.utcnow(),transcript=speech)
        s.add(call);s.commit()
        report=s.get(Report,rid);ordinary=s.get(Report,t.ids.report)
        result={'summary':'Разговор о времени','topic':'Другое',
                'distribution_results':[raw(report,speech)] if valid else []}
        provider=AsyncMock(return_value=httpx.Response(200,request=httpx.Request('POST','https://example.test'),json={
            'choices':[{'message':{'content':json.dumps(result)},'finish_reason':'stop'}]}))
        monkeypatch.setattr(d.deepseek_budget,'tracked_post',provider)
        engine=CallAnalysisEngine(DeepSeekCircuit())
        analysis=asyncio.run(engine.deep_analysis(s,speech,[],[ordinary,report],[],call_id=call.id))
        # Ordinary-report validation is tested separately; distribution must not
        # enqueue a fallback even if its response is missing or malformed.
        asyncio.run(t.classifier.apply_combined_reports(s,call,[report],analysis));s.commit()
        stored=s.scalar(select(DistributionResult).where(DistributionResult.call_id==call.id))
        assert stored.status==('assigned' if valid else 'error')
        assert s.scalar(select(func.count(ReportClassificationJob.id)))==0
        assert s.scalar(select(func.count(BillingTransaction.id)))==0
    provider.assert_awaited_once()
    assert provider.await_args.args[1]=='deep_analysis'
    body=provider.await_args.kwargs['json'];text=body['messages'][1]['content']
    assert text.count(speech)==1
    assert 'Категория 15' in text and 'Недовольство' in text


def test_distribution_only_background_queue_never_calls_provider(reports,monkeypatch):
    t=reports;rid,_=live(t)
    with t.sessions() as s:
        provider=AsyncMock();monkeypatch.setattr(d.deepseek_budget,'tracked_post',provider)
        assert asyncio.run(t.classifier.classify_reports(s,s.get(Call,t.ids.first),[s.get(Report,rid)]))==[]
    provider.assert_not_awaited()


def test_historical_quantity_unlimited_priced_once_for_all_categories(reports):
    t=reports
    with t.sessions() as s:setset(s,'reports_limit','1');setset(s,'distribution_price_per_minute','0.20');s.commit()
    live(t);live(t);live(t)
    for i in range(4):
        data,p=history(t,n=15)
        assert data['order']['price_per_minute']==0.2
        assert data['order']['reserved_amount']==0.6 # 180 seconds, not 15 times
        assert t.client.post('/api/reports/historical',json=p).json()['replayed']
    with t.sessions() as s:
        assert s.scalar(select(func.count(HistoricalReportOrder.id)))==4
        assert s.scalar(select(func.count(BillingTransaction.id)))==4
        assert s.get(TranscriptionBillingAccount,1).balance==Decimal('97.6')
        assert s.get(TranscriptionBillingAccount,1).used_seconds==1000
        assert d.live_count(s)==3
    p=payload(**PERIOD,continue_new_calls=True,paid_service_consent=True)
    p['quote_hash']=t.client.post('/api/reports/historical/quote',json=p).json()['quote_hash']
    assert t.client.post('/api/reports/historical',json=p).status_code==409


def test_historical_quote_binds_categories_tariff_and_consent(reports):
    t=reports;p=payload(**PERIOD)
    p['quote_hash']=t.client.post('/api/reports/historical/quote',json=p).json()['quote_hash']
    assert t.client.post('/api/reports/historical',json=p).status_code==422
    p['paid_service_consent']=True;p['categories'][0]['condition']='Условие изменилось'
    assert t.client.post('/api/reports/historical',json=p).status_code==409
    p['quote_hash']=t.client.post('/api/reports/historical/quote',json=p).json()['quote_hash']
    assert t.client.post('/api/historical-report-settings',json={'distribution_price_per_minute':'0.3'}).status_code==200
    assert t.client.post('/api/reports/historical',json=p).status_code==409
    with t.sessions() as s:assert not s.scalar(select(func.count(BillingTransaction.id)))


def test_history_worker_and_partial_cancellation_refund(reports,monkeypatch):
    t=reports;data,_=history(t);rid=data['report_id'];oid=data['order']['id']
    infer=AsyncMock(return_value={'status':'assigned','matches':[{'key':'1','reason':'Тест','evidence':'Клиент: Я недоволен'}]})
    monkeypatch.setattr(d,'infer_history',infer)
    run_worker(t,monkeypatch,historical=True)
    infer.assert_awaited_once()
    with t.sessions() as s:
        assert s.get(HistoricalReportOrder,oid).processed_count==1
        assert s.scalar(select(func.count(DistributionResult.id)))==1
        assert s.scalar(select(func.count(DistributionMatch.id)))==1
    r=t.client.post(f'/api/reports/{rid}/distribution/stop-history',json={})
    assert r.status_code==200,r.text
    assert r.json()['captured_amount']==0.15 and r.json()['refunded_amount']==0.3
    assert t.client.post(f'/api/reports/{rid}/distribution/stop-history',json={}).json()['refunded_amount']==0.3
    with t.sessions() as s:assert s.get(TranscriptionBillingAccount,1).balance==Decimal('99.85')


def test_filters_counts_manual_correction_original_and_delete(reports):
    t=reports;rid,_=live(t);seed_results(t,rid)
    endpoint=f'/api/reports/{rid}/distribution'
    all_data=t.client.get(endpoint).json()
    assert all_data['checked']==2 and all_data['categories'][0]['count']==2
    assert sum(x['count'] for x in all_data['timeline'])==2
    assert len(all_data['operators'])==2
    assert t.client.get(endpoint+'?category=2').json()['checked']==2
    assert t.client.get(endpoint+'?category=2').json()['total']==0
    assert t.client.get(endpoint+'?min_duration=90').json()['checked']==1
    assert t.client.get(endpoint+'?date_from=2026-12-22').json()['checked']==0
    assert t.client.get(endpoint+'?operator_ids='+str(t.ids.anna)).json()['checked']==1
    assert t.client.get(endpoint+'?category=99').status_code==422
    changed=t.client.post(endpoint+f'/calls/{t.ids.first}',json={'categories':['2'],'reason':'Проверено руководителем'})
    assert changed.status_code==200,changed.text
    seed_results(t,rid) # auto-retry must preserve manual result
    updated=t.client.get(endpoint+'?category=2').json()
    assert updated['total']==1 and [c['count'] for c in updated['categories']]==[1,1]
    item=updated['items'][0]
    assert item['manual'] and item['original']['matches'][0]['key']=='1'
    assert item['audit'][0]['after']['manual_reason']=='Проверено руководителем'
    assert t.client.delete('/api/reports/'+str(rid)).status_code==200
    with t.sessions() as s:
        assert not s.scalar(select(func.count(DistributionResult.id)))
        assert not s.scalar(select(func.count(DistributionMatch.id)))


def test_analyst_scoping_applies_to_charts_rows_and_controls(reports):
    t=reports;data,_=history(t);rid=data['report_id'];seed_results(t,rid)
    t.client.cookies.set('session',t.tokens['analyst']);endpoint=f'/api/reports/{rid}/distribution'
    r=t.client.get(endpoint);assert r.status_code==200,r.text
    value=r.json();assert value['checked']==1 and value['categories'][0]['count']==1
    assert len(value['items'])==1 and value['items'][0]['id']==t.ids.first
    assert value['items'][0]['original'] is None and value['items'][0]['audit']==[]
    assert value['order'] is None and value['active_slots'] is None
    assert sum(row['count'] for row in value['timeline'])==1
    assert all(row['operator_id']==t.ids.anna for row in value['operators'])
    assert t.client.post('/api/reports',json=payload()).status_code==403
    assert t.client.post(endpoint+'/monitor',json={'enabled':True}).status_code==403
    assert t.client.post(endpoint+'/stop-history',json={}).status_code==403
    assert t.client.post(endpoint+f'/calls/{t.ids.first}',json={'categories':['2'],'reason':'x'}).status_code==403
    with t.sessions() as s:
        u=s.scalar(select(User).where(User.role=='analyst'));u.permissions_json=json.dumps({'sections':{'reports':False}});s.commit()
    assert t.client.get(endpoint).status_code==403


def test_single_ambiguity_is_not_double_counted(reports):
    t=reports;rid,_=live(t)
    with t.sessions() as s:
        report=s.get(Report,rid);call=s.get(Call,t.ids.first)
        d.persist(s,report,call,d.parse(raw(report,call.transcript,['yes','yes']),report,call.transcript));s.commit()
    data=t.client.get(f'/api/reports/{rid}/distribution').json()
    assert data['checked']==1 and data['states']=={'ambiguous':1}
    assert sum(c['count'] for c in data['categories'])==0


def test_migration_preserves_old_reports_and_is_idempotent():
    import importlib.util
    from pathlib import Path
    from sqlalchemy import create_engine, inspect
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    engine=create_engine('sqlite://')
    with engine.begin() as conn:
        conn.exec_driver_sql('PRAGMA foreign_keys=ON')
        conn.exec_driver_sql('CREATE TABLE calls (id INTEGER PRIMARY KEY)')
        conn.exec_driver_sql('CREATE TABLE reports (id INTEGER PRIMARY KEY, name TEXT)')
        conn.exec_driver_sql("INSERT INTO reports VALUES (1,'Существующий отчёт')")
        source=Path(__file__).resolve().parents[1]/'migrations/versions/20261230_47_distribution_reports.py'
        spec=importlib.util.spec_from_file_location('distribution_migration',source)
        migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
        migration.op=Operations(MigrationContext.configure(conn))
        migration.upgrade();migration.upgrade()
        assert {'distribution_results','distribution_matches'}<=set(inspect(conn).get_table_names())
        row=conn.exec_driver_sql('SELECT name,kind,distribution_json,monitor_after_call_id FROM reports').one()
        assert tuple(row)==('Существующий отчёт','collection','{}',0)
        assert 'ix_reports_kind' in {i['name'] for i in inspect(conn).get_indexes('reports')}
    engine.dispose()


def test_history_inference_sends_one_complete_transcript_with_all_categories(reports,monkeypatch):
    t=reports;data,_=history(t,n=15)
    with t.sessions() as s:
        report=s.get(Report,data['report_id']);call=s.get(Call,t.ids.first)
        body={'choices':[{'message':{'content':json.dumps({'distribution_results':[raw(report,call.transcript)]})},'finish_reason':'stop'}]}
        provider=AsyncMock(return_value=httpx.Response(200,request=httpx.Request('POST','https://example.test'),json=body))
        monkeypatch.setattr(d.deepseek_budget,'tracked_post',provider)
        value=asyncio.run(d.infer_history(s,report,call))
        assert value['status']=='assigned'
        prompt=provider.await_args.kwargs['json']['messages'][1]['content']
        assert prompt.count(call.transcript)==1 and 'Категория 15' in prompt
    provider.assert_awaited_once()


def test_retention_removes_distribution_quotes_with_call(reports):
    from app.modules.calls.retention import _delete_expired_call
    t=reports;rid,_=live(t);seed_results(t,rid)
    with t.sessions() as s:
        d.deepseek_budget.metadata.create_all(s.get_bind())
        _delete_expired_call(s,s.get(Call,t.ids.first));s.commit()
        assert not s.scalar(select(DistributionResult.id).where(DistributionResult.call_id==t.ids.first))
        assert s.scalar(select(func.count(DistributionMatch.id)))==1


def test_concurrent_live_creates_cannot_exceed_three(reports):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from fastapi import HTTPException
    from app.modules.reports.distribution_api import create_live
    t=reports
    if t.sessions.kw['bind'].dialect.name!='postgresql':pytest.skip('Requires PostgreSQL advisory lock')
    live(t);live(t);barrier=Barrier(2)
    def create():
        with t.sessions() as s:
            u=s.scalar(select(User).where(User.role=='admin'));barrier.wait(timeout=10)
            try:create_live(t.service,s,u,payload());return 200
            except HTTPException as exc:s.rollback();return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:statuses=list(pool.map(lambda _:create(),range(2)))
    assert sorted(statuses)==[200,409]
    with t.sessions() as s:assert d.live_count(s)==3
