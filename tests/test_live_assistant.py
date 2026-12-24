from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from starlette.requests import Request
from types import SimpleNamespace
from datetime import datetime, timedelta
import pytest

from app import live_assistant as live
from app import main as m


def db_session():
    engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
    m.Base.metadata.create_all(engine)
    return engine,Session(engine,expire_on_commit=False)


def test_mango_live_events_are_ordered_and_employee_scoped():
    engine,s=db_session()
    try:
        op=m.Operator(name='Мария',extension='1234',mango_user_id='m-1')
        s.add(op);s.commit()
        base={'call_id':'call-1','entry_id':'entry-1','from':{'extension':'1234'},'to':{'number':'79990001122'}}
        assert m.handle_live_mango_event(s,{**base,'seq':'1','call_state':'Appeared'})['ignored']
        assert m.handle_live_mango_event(s,{**base,'seq':'2','call_state':'Connected'})['state']=='connected'
        assert m.handle_live_mango_event(s,{**base,'seq':'3','call_state':'OnHold'})['state']=='onhold'
        assert m.handle_live_mango_event(s,{**base,'seq':'2','call_state':'Connected'})['duplicate']
        assert m.handle_live_mango_event(s,{**base,'seq':'4','call_state':'Disconnected'})['state']=='disconnected'
        row=s.query(m.LiveSession).one()
        assert row.entry_id=='entry-1' and row.operator_id==op.id and row.phone=='79990001122'
    finally:
        s.close();engine.dispose()


def test_knowledge_chunking_and_retrieval_find_relevant_source():
    text='Запись к врачу стоматологу возможна по телефону. '*35
    parts=live.chunks(text,limit=170,overlap=25)
    assert len(parts)>2 and all(len(part)<=170 for part in parts)
    candidates=[{'name':'Услуги','text':'Стоматолог принимает по предварительной записи.'},
                {'name':'Доставка','text':'Курьер доставит заказ на дом.'}]
    assert live.retrieve('Клиенту нужна запись к стоматологу',candidates)[0]['name']=='Услуги'
    assert live.retrieve('абракадабра',candidates)==[]


def test_mango_parts_support_incoming_and_outgoing():
    assert live.mango_parties({'from':{'extension':'1234'},'to':{'number':'79990001122'}})==('1234','79990001122')
    assert live.mango_parties({'from':{'number':'79990001122'},'to':{'extension':'1234'}})==('1234','79990001122')


def test_mango_client_state_identifies_the_customer_by_direction():
    outbound=live.mango_client_user_state({'state':{'ext':'888','state':'CONNECTED','callId':'a',
        'entryId':'b','callType':'OUTBOUND','caller':'888','phone':'79990001122'}})
    inbound=live.mango_client_user_state({'state':{'ext':'888','state':'ON_HOLD','callId':'c',
        'callType':'INBOUND','caller':'79990003344','phone':'888'}})
    assert outbound=={'extension':'888','state':'connected','call_id':'a','entry_id':'b','phone':'79990001122'}
    assert inbound['state']=='onhold' and inbound['phone']=='79990003344'
    assert live.mango_client_user_state({'state':{'ext':'abc','state':'CONNECTED'}}) is None


def test_live_stream_accepts_only_client_audio_even_from_older_exe():
    pcm=b'\x00\x01\x02\x03'
    assert live.client_audio_frame(b'\x01'+pcm)==pcm
    assert live.client_audio_frame(b'\x00'+pcm) is None
    for frame in (b'\x01',b'\x02'+pcm,b'\x01\x00',b'\x01'+bytes(64002)):
        with pytest.raises(ValueError):
            live.client_audio_frame(frame)


def test_live_partial_words_show_before_final_and_do_not_repeat():
    engine,s=db_session()
    try:
        row=m.LiveSession(entry_id='',call_id='local:partial-test',operator_id=None,
            phone='',state='connected',transcript='Клиент: Здравствуйте',sources_json='[]')
        s.add(row);s.commit()
        factory=lambda:Session(engine,expire_on_commit=False)
        assert m._live_apply_asr_event(row.id,{'type':'partial','text':'Хочу записаться'},factory) is False
        assert m._live_session_payload(row)['transcript']=='Клиент: Здравствуйте\nКлиент: Хочу записаться'
        assert m._live_apply_asr_event(row.id,{'type':'final','text':'Хочу записаться на завтра'},factory) is True
        s.refresh(row)
        assert row.transcript=='Клиент: Здравствуйте\nКлиент: Хочу записаться на завтра'
        assert m._live_session_payload(row)['transcript']==row.transcript
        m._LIVE_PARTIALS[row.id]='Этот текст уже не показывать'
        row.state='disconnected'
        assert m._live_session_payload(row)['transcript']==row.transcript
    finally:
        m._LIVE_PARTIALS.pop(row.id,None)
        s.close();engine.dispose()


def test_mango_client_snapshots_change_live_session_only():
    engine,s=db_session()
    try:
        op=m.Operator(name='Мария',extension='888',mango_user_id='m-1')
        s.add(op);s.commit()
        item={'state':'connected','call_id':'call-1','entry_id':'entry-1','phone':'79990001122'}
        m._apply_mango_client_state(s,op.id,item);s.commit()
        row=s.query(m.LiveSession).one()
        assert row.call_id=='client:call-1' and row.operator_id==op.id and row.phone=='79990001122'
        assert s.query(m.Call).count()==0
        m._apply_mango_client_state(s,op.id,{**item,'state':'onhold'});s.commit()
        assert row.state=='onhold'
        m._apply_mango_client_state(s,op.id,{**item,'state':'connected'});s.commit()
        assert row.state=='connected' and s.query(m.LiveSession).count()==1
        m._apply_mango_client_state(s,op.id,{'state':'free'});s.commit()
        assert row.state=='disconnected'
    finally:
        s.close();engine.dispose()


def test_audio_fallback_starts_new_call_and_merges_late_mango_state(monkeypatch):
    engine,s=db_session()
    try:
        op=m.Operator(name='Мария',extension='888',mango_user_id='m-1')
        s.add(op);s.commit()
        monkeypatch.setattr(__import__('app.modules.live_assistant.sessions',fromlist=['_live_agent_user']),'_live_agent_user',lambda auth,session:SimpleNamespace(operator_id=op.id))
        request=Request({'type':'http','headers':[]})
        first=m.live_agent_audio_activity(request,{'active':True},s)
        assert first['source']=='audio'
        assert m.live_agent_audio_activity(request,{'active':True},s)['id']==first['id']
        row=s.get(m.LiveSession,first['id'])
        row.transcript='Клиент: Привет'
        m._apply_mango_client_state(s,op.id,{'state':'connected','call_id':'mango-1',
            'entry_id':'entry-1','phone':'79990001122'})
        s.commit()
        assert row.call_id=='client:mango-1' and row.transcript=='Клиент: Привет'
        assert m.live_agent_audio_activity(request,{'active':False},s)=={'active':False}
        assert row.state=='connected'
        m._apply_mango_client_state(s,op.id,{'state':'free'});s.commit()
        second=m.live_agent_audio_activity(request,{'active':True},s)
        assert second['id']!=first['id'] and second['source']=='audio'
        m.live_agent_audio_activity(request,{'active':False},s)
        assert s.get(m.LiveSession,second['id']).state=='disconnected'
    finally:
        s.close();engine.dispose()


def test_stale_local_fallback_does_not_block_next_call(monkeypatch):
    engine,s=db_session()
    try:
        op=m.Operator(name='Мария',extension='888',mango_user_id='m-1')
        s.add(op);s.commit()
        monkeypatch.setattr(__import__('app.modules.live_assistant.sessions',fromlist=['_live_agent_user']),'_live_agent_user',lambda auth,session:SimpleNamespace(operator_id=op.id))
        request=Request({'type':'http','headers':[]})
        first=m.live_agent_audio_activity(request,{'active':True},s)
        row=s.get(m.LiveSession,first['id'])
        row.updated_at=datetime.utcnow()-timedelta(seconds=30);s.commit()
        second=m.live_agent_audio_activity(request,{'active':True},s)
        assert second['id']!=first['id']
        assert row.state=='disconnected'
    finally:
        s.close();engine.dispose()
