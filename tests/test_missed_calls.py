import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import main as m
from app.modules.telephony import mango, rostelecom
from app.modules.telephony.providers import mango as mango_client
from app.modules.telephony.providers import beeline


def db_session():
    engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
    m.Base.metadata.create_all(engine)
    return engine, Session(engine,expire_on_commit=False)


def test_mango_only_company_miss_and_no_analysis():
    engine,s=db_session()
    m.setset(s,'mango_api_key','key');s.commit()
    start=int(datetime(2026,12,20,tzinfo=timezone.utc).timestamp())
    rows=[dict(recording_id='',start=start,answer=0,from_ext='',from_num='79990001122',
               to_ext='101',to_num='74950000000',line='',entry_id='one'),
          dict(recording_id='',start=start+60,answer=0,from_ext='',from_num='79990002233',
               to_ext='101',to_num='',line='',entry_id='two'),
          dict(recording_id='',start=start+60,answer=start+70,from_ext='',from_num='79990002233',
               to_ext='102',to_num='',line='',entry_id='two')]
    with patch.object(mango,'fetch_mango_stats',new=AsyncMock(return_value=rows)):
        assert asyncio.run(m.poll_mango_once(s))==0
        assert asyncio.run(m.poll_mango_once(s))==0
    missed=s.query(m.MissedCall).all()
    assert len(missed)==1 and missed[0].phone=='79990001122'
    assert s.query(m.AnalysisJob).count()==s.query(m.TranscriptionUsage).count()==0
    s.close();engine.dispose()


def test_mango_statistics_keeps_rows_without_audio():
    engine,s=db_session()
    m.setset(s,'mango_api_key','key');s.commit()
    line='[];1797760800;1797760805;0;;79990001122;101;74950000000;;74950000000;;entry-1'
    with patch.object(mango_client,'_mango_api',new=AsyncMock(side_effect=[{'key':'report'},line])),patch.object(m.asyncio,'sleep',new=AsyncMock()):
        rows=asyncio.run(m.fetch_mango_stats(s,datetime.now(timezone.utc)-timedelta(hours=1),datetime.now(timezone.utc)))
    assert len(rows)==1 and rows[0]['recording_id']=='' and rows[0]['entry_id']=='entry-1'
    s.close();engine.dispose()


def test_rostelecom_missed_without_recording_is_saved_once():
    engine,s=db_session()
    m.setset(s,'telephony_provider','rostelecom')
    m.setset(s,'rostelecom_client_id','cid');m.setset(s,'rostelecom_signing_key','secret');s.commit()
    m.app.dependency_overrides[m.db]=lambda:s
    client=TestClient(m.app)
    payload={'session_id':'miss-1','state':'end','type':'incoming','timestamp':'2026-12-20 10:00:00',
             'from_number':'sip:79990001122@example.test','is_record':'false'}
    import json
    raw=json.dumps(payload,separators=(',',':')).encode()
    headers={'X-Client-ID':'cid','X-Client-Sign':m.rostelecom_sign('cid','secret',raw)}
    try:
        assert client.post('/api/integrations/rostelecom/call_events',content=raw,headers=headers).status_code==200
        event=s.query(m.TelephonyWebhookEvent).one()
        info={'direction':1,'orig_number':'79990001122','duration':0,'is_record':False,
              'start_call_date':'1797760800'}
        with patch.object(rostelecom,'_rostelecom_api',new=AsyncMock(return_value={'info':info})):
            asyncio.run(m._process_rostelecom_webhook_event(s,event))
            asyncio.run(m._process_rostelecom_webhook_event(s,event))
        assert s.query(m.MissedCall).count()==1
        assert s.query(m.Call).count()==s.query(m.AnalysisJob).count()==0
    finally:
        client.close();m.app.dependency_overrides.clear();s.close();engine.dispose()


def test_beeline_statistic_deduplicates_employee_legs_and_callbacks():
    engine,s=db_session()
    m.setset(s,'telephony_provider','beeline');m.setset(s,'beeline_api_token','token');s.commit()
    stamp=int(datetime.now(timezone.utc).timestamp()*1000)-60000
    rows=[{'externalTrackingId':'a','direction':'INBOUND','status':'MISSED','startDate':stamp,
           'phone_from':'79990001122','phone_to':'74950000000'},
          {'externalTrackingId':'a','direction':'INBOUND','status':'MISSED','startDate':stamp,
           'phone_from':'79990001122'},
          {'externalTrackingId':'b','direction':'INBOUND','status':'MISSED','startDate':stamp,
           'phone_from':'79990002233'},
          {'externalTrackingId':'b','direction':'INBOUND','status':'RECIEVED','startDate':stamp,
           'phone_from':'79990002233'}]
    with patch.object(beeline,'client') as client, patch.object(beeline,'statistics',new=AsyncMock(return_value=rows)):
        client.return_value.__aenter__.return_value=object()
        assert asyncio.run(m.poll_beeline_missed_once(s))==1
        assert asyncio.run(m.poll_beeline_missed_once(s))==0
    missed=s.query(m.MissedCall).one()
    assert missed.phone=='79990001122' and s.query(m.AnalysisJob).count()==0
    s.add(m.Call(external_id='out-1',recording_id='out-1',direction='outgoing',phone=missed.phone,
                 started_at=missed.started_at+timedelta(minutes=30),duration=90,status='quota_exhausted'))
    s.commit()
    m.app.dependency_overrides[m.db]=lambda:s
    m.app.dependency_overrides[m.current_user]=lambda:SimpleNamespace(role='admin',id=1)
    try:
        response=TestClient(m.app).get('/api/missed-calls?date_from=2026-01-01')
        assert response.status_code==200,response.text
        item=response.json()['items'][0]
        assert item['callback_minutes']==30 and item['callback_call_id'] is not None
        assert TestClient(m.app).get('/api/missed-calls?phone=001122').json()['total']==1
        assert TestClient(m.app).get('/api/missed-calls?direction=outgoing').json()['total']==0
        assert TestClient(m.app).get('/api/missed-calls?operator_ids=9999').json()['total']==0
    finally:
        m.app.dependency_overrides.clear();s.close();engine.dispose()


def test_missed_dates_use_moscow_day_and_analytics_retention():
    engine,s=db_session()
    utc_day=(datetime.utcnow()-timedelta(days=5)).date()
    started=datetime.combine(utc_day,datetime.min.time()).replace(hour=22,minute=30)
    msk_day=utc_day+timedelta(days=1)
    m.store_missed_call(s,'mango','night','79990001122',started)
    s.commit()
    m.app.dependency_overrides[m.db]=lambda:s
    m.app.dependency_overrides[m.current_user]=lambda:SimpleNamespace(role='admin',id=1)
    try:
        client=TestClient(m.app)
        assert client.get(f'/api/missed-calls?date_from={utc_day}&date_to={utc_day}').json()['total']==0
        assert client.get(f'/api/missed-calls?date_from={msk_day}&date_to={msk_day}').json()['total']==1
    finally:
        m.app.dependency_overrides.clear()
    m.setset(s,'analytics_retention_days','1');s.commit()
    assert m.purge_expired_missed_calls(s)==1
    assert s.query(m.MissedCall).count()==0
    s.close();engine.dispose()


def test_beeline_without_tracking_id_uses_stable_cdr_key():
    engine,s=db_session()
    m.setset(s,'telephony_provider','beeline');m.setset(s,'beeline_api_token','token');s.commit()
    stamp=int(datetime.now(timezone.utc).timestamp()*1000)-60000
    row=dict(direction='INBOUND',status='MISSED',startDate=stamp,
             phone_from='79990001122',phone_to='74950000000',abonent={'userId':'one'})
    answered=dict(row,startDate=stamp+1000,phone_from='79990003344')
    rows=[row,dict(row,abonent={'userId':'two'}),answered,dict(answered,status='RECIEVED'),
          dict(row,startDate=stamp+2000)]
    with patch.object(beeline,'client') as client,patch.object(beeline,'statistics',new=AsyncMock(return_value=rows)):
        client.return_value.__aenter__.return_value=object()
        assert asyncio.run(m.poll_beeline_missed_once(s))==2
        assert asyncio.run(m.poll_beeline_missed_once(s))==0
    assert s.query(m.MissedCall).count()==2
    assert s.query(m.Call).count()==s.query(m.AnalysisJob).count()==s.query(m.TranscriptionUsage).count()==0
    assert beeline.statistic_key(dict(row,phone_from='9990001122'))==beeline.statistic_key(row)
    assert not beeline.statistic_key(dict(row,phone_from='',phone_to=''))
    s.close();engine.dispose()
