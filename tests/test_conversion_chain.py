import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.modules.call_analysis import processing
from app import main as m
from app import conversion_chain as chain
from app.modules.analytics import service as analytics

START = datetime(2026, 12, 19, 10)
PHONE = '79991112233'
PROMISE = 'Оператор: Я уточню свободное время и перезвоню вам.'
COMPLETE = 'Оператор: Есть время на 15:00, записать вас? Клиент: Да, запишите меня. Оператор: Записала вас на завтра в 15:00.'
CONFIRM = 'Оператор: Подтверждаете, что придёте завтра в 15:00? Клиент: Да, приду.'


@pytest.fixture
def db(monkeypatch):
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    m.Base.metadata.create_all(engine)
    m.deepseek_budget.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        session.add_all([m.Operator(id=1, name='Первый'), m.Operator(id=2, name='Закрывший')])
        session.commit()
        m._API_CACHE.clear()
        monkeypatch.setattr(m, 'default_analytics_period', lambda a='', b='': (a, b))
        monkeypatch.setattr(analytics, 'default_analytics_period', m.default_analytics_period)
        yield session
    m.app.dependency_overrides.clear()
    m._API_CACHE.clear()
    engine.dispose()


def add(db, id, hours=0, **kwargs):
    values = dict(id=id, external_id=str(id), phone=PHONE, operator_id=1,
        direction='incoming', started_at=START+timedelta(hours=hours), duration=30,
        status='processed', analysis_progress=100, analysis_version=4,
        transcript=PROMISE, callback_promised=False, target=True, conversion_success=False)
    values.update(kwargs)
    call = m.Call(**values)
    db.add(call); db.commit()
    return call


def history(db, call):
    return chain.history(db, call, m.Call, m.getset, m.clean_phone, m.actionable_callback, m.deepseek_budget.cache)


def result(action='order_completion', prior_id=None, prior_quote=''):
    return {'summary':'Оператор оформил запись.', 'conversion':{'success':False, 'sale_amount':1500},
        'target':{'is_target':False, 'complete_conversation':True},
        'emotion':{}, 'custom_details':[], 'trigger_matches':[], 'callback':{'needed':False},
        'conversion_review':{'same_request':True,'action':action,
            'current_evidence':['Записала вас на завтра в 15:00.'] if action=='order_completion' else ['Да, приду.'],
            'prior_order_evidence':{'call_id':prior_id,'quote':prior_quote},'note':'Факты текущего разговора.'}}


def test_two_followups_use_full_ordered_texts_both_directions_and_other_operator(db):
    add(db,1,callback_promised=True)
    add(db,2,1,direction='outgoing', transcript='Оператор: Уточняем специалиста. Я ещё перезвоню.',
        callback_promised=True, conversion_context_json=json.dumps({'source_call_id':1,'same_request':True}))
    current=add(db,3,2,operator_id=2,phone='+7 (999) 111-22-33',transcript=COMPLETE)
    add(db,4,3,transcript='FUTURE PRIVATE TEXT')
    rows=history(db,current)
    assert [r['call_id'] for r in rows]==[1,2]
    assert rows[0]['transcript']==PROMISE and 'summary' not in rows[0]
    assert 'FUTURE PRIVATE TEXT' not in chain.prompt(rows)
    assert current.conversion_success is False


@pytest.mark.parametrize('hours,expected', [(24,True),(24.001,False),(0,False),(-1,False)])
def test_window_uses_source_start_inclusive_and_never_future(db,hours,expected):
    add(db,1,callback_promised=True)
    assert bool(history(db,add(db,2,hours))) is expected


def test_count_limit_and_promises_inside_chain_do_not_restart_it(db):
    add(db,1,callback_promised=True)
    add(db,2,1,callback_promised=True,conversion_context_json=json.dumps({'source_call_id':1,'same_request':True}))
    current=add(db,3,2)
    m.setset(db,'conversion_chain_calls','1'); db.commit()
    assert history(db,current)==[]
    m.setset(db,'conversion_chain_calls','2'); db.commit()
    assert [r['call_id'] for r in history(db,current)]==[1,2]
    current.conversion_context_json=json.dumps({'source_call_id':1,'same_request':True})
    current.callback_promised=True; db.commit()
    assert history(db,add(db,4,3))==[]


def test_custom_window_and_outgoing_promise(db):
    add(db,1,direction='outgoing',callback_promised=True)
    current=add(db,2,30)
    assert history(db,current)==[]
    m.setset(db,'conversion_chain_days','2'); db.commit()
    assert [r['call_id'] for r in history(db,current)]==[1]


@pytest.mark.parametrize('phone', ['', 'anonymous', '101', '79990000000'])
def test_no_cross_customer_or_internal_number_context(db,phone):
    add(db,1,callback_promised=True)
    assert history(db,add(db,2,1,phone=phone))==[]


def test_only_verified_promise_enables_context_and_no_speech_does_not_consume_slot(db):
    source=add(db,1)
    current=add(db,3,2)
    assert history(db,current)==[]
    source.callback_promised=True; db.commit()
    add(db,2,1,status='no_speech')
    m.setset(db,'conversion_chain_calls','1'); db.commit()
    assert [r['call_id'] for r in history(db,current)]==[1]


def test_unfinished_history_waits_instead_of_silently_misclassifying(db):
    add(db,1,status='processing',analysis_progress=40,callback_promised=None)
    with pytest.raises(RuntimeError,match='ожидает'):
        history(db,add(db,2,1))


def test_legacy_verified_cache_requires_current_transcript_evidence(db):
    source=add(db,1,callback_promised=None)
    callback=dict(needed=True,responsible_party='operator',kind='personal_callback',
        explicit_commitment=True,confidence=.99,evidence='Я уточню свободное время и перезвоню вам.',reason='Личный перезвон')
    payload={'choices':[{'message':{'content':json.dumps(callback)}}]}
    db.execute(m.deepseek_budget.cache.insert().values(key='legacy',call_id=1,stage='verify_callback_task',payload=json.dumps(payload)))
    db.commit()
    current=add(db,2,1)
    assert len(history(db,current))==1
    source.transcript='Клиент: Я перезвоню сам.'; db.commit()
    assert history(db,current)==[]


def test_completion_overrides_wrong_standalone_confirmation_on_current_call_only(db):
    source=add(db,1,callback_promised=True)
    current=add(db,2,1,transcript=COMPLETE)
    response=chain.validate_review(result(),history(db,current),COMPLETE)
    assert response['conversion']['success'] is True
    assert response['target']['is_target'] is True
    assert response['_conversion_chain']['source_call_id']==1
    assert source.conversion_success is False


def test_genuine_confirmation_uses_previous_call_without_mandatory_quote(db):
    add(db,1,callback_promised=True,transcript=COMPLETE,conversion_success=True)
    current=add(db,2,1,transcript=CONFIRM)
    response=result('existing_order_service',1,'')
    response['conversion_review']['current_evidence']=[]
    response['conversion']['success']=True
    checked=chain.validate_review(response,history(db,current),CONFIRM)
    assert checked['conversion']['success'] is False
    assert checked['conversion']['sale_amount']==0
    assert checked['target']['is_target'] is False


@pytest.mark.parametrize('prior_id', [None,2])
def test_confirmation_without_valid_previous_call_is_rejected(db,prior_id):
    add(db,1,callback_promised=True)
    current=add(db,2,1,transcript=CONFIRM)
    with pytest.raises(ValueError,match='Не указан прошлый разговор'):
        chain.validate_review(result('existing_order_service',prior_id,''),history(db,current),CONFIRM)


def test_second_followup_can_confirm_order_from_first_followup_without_double_success(db):
    add(db,1,callback_promised=True)
    add(db,2,1,transcript=COMPLETE,conversion_success=True,
        conversion_context_json=json.dumps({'source_call_id':1,'same_request':True}))
    current=add(db,3,2,transcript=CONFIRM)
    response=chain.validate_review(result('existing_order_service',2,'Записала вас на завтра в 15:00.'),history(db,current),CONFIRM)
    assert response['conversion']['success'] is False
    assert db.get(m.Call,2).conversion_success is True


def test_invalid_current_quote_is_ignored_but_inconsistent_request_is_rejected(db):
    add(db,1,callback_promised=True)
    current=add(db,2,1,transcript=COMPLETE)
    invalid=result(); invalid['conversion_review']['current_evidence']=[PROMISE]
    checked=chain.validate_review(invalid,history(db,current),COMPLETE)
    assert checked['conversion']['success'] is True
    assert PROMISE not in checked['conversion']['note']
    assert checked['_conversion_chain']['current_evidence']==[]
    invalid=result(); invalid['conversion_review']['same_request']=False
    with pytest.raises(ValueError,match='не связано'):
        chain.validate_review(invalid,history(db,current),COMPLETE)


def test_analysis_pipeline_saves_success_to_closing_operator_and_keeps_source(db,monkeypatch):
    source=add(db,1,callback_promised=True)
    current=add(db,2,1,operator_id=2,direction='outgoing',transcript=COMPLETE)
    for key,value in [('deepseek_api_key','test-only'),('tasks_enabled','0')]: m.setset(db,key,value)
    db.commit()
    requests=[]
    async def fake_post(client,stage,call_id,url,**kwargs):
        assert stage=='deep_analysis'
        requests.append(kwargs['json'])
        return httpx.Response(200,request=httpx.Request('POST',url),json={'choices':[{'message':{'content':json.dumps(result())}}]})
    monkeypatch.setattr(m.deepseek_budget,'tracked_post',fake_post)
    monkeypatch.setattr(m.deepseek_circuit,'deepseek_pause_remaining',lambda:0)
    monkeypatch.setattr(processing,'index_call',lambda *args:None)
    monkeypatch.setattr(m.telegram_notifications,'begin_analysis',lambda *args:False)
    monkeypatch.setattr(processing,'maybe_enqueue_operator_profile_refresh',lambda *args:None)
    asyncio.run(m._analyze_unlocked_impl(db,current))
    assert len(requests)==1 and PROMISE in requests[0]['messages'][-1]['content']
    assert source.conversion_success is False
    assert current.conversion_success is True and current.target is True
    assert current.operator_id==2 and current.direction=='outgoing' and current.analysis_progress==100
    assert json.loads(current.conversion_context_json)['source_call_id']==1
    assert current.callback_promised is False


def test_direction_metrics_drilldown_and_export_use_actual_call_not_source(db):
    add(db,1,callback_promised=True)
    add(db,2,1,direction='outgoing',operator_id=2,conversion_success=True,sale_amount=1500)
    add(db,3,2,direction='microphone',conversion_success=True)
    user=SimpleNamespace(id=1,role='admin')
    m.app.dependency_overrides[m.db]=lambda:db
    m.app.dependency_overrides[m.current_user]=lambda:user
    client=TestClient(m.app)
    try:
        for direction,total,converted,rate in [('',2,1,50),('incoming',1,0,0),('outgoing',1,1,100),('all',2,1,50)]:
            response=client.get('/api/conversion',params={'direction':direction})
            assert response.status_code==200,response.text
            data=response.json()
            assert data['totals']['total_calls']==total
            assert data['totals']['converted_calls']==converted
            assert data['totals']['conversion_rate']==rate
            rows=list(db.scalars(m._export_query(db,user,'conversion',{'direction':direction})))
            assert len(rows)==total
            assert sum(c.target and c.conversion_success for c in rows)==converted
        outgoing=client.get('/api/conversion?direction=outgoing').json()
        assert next(r for r in outgoing['rows'] if r['operator_id']==2)['converted_calls']==1
        assert next(r for r in outgoing['rows'] if r['operator_id']==1)['converted_calls']==0
        assert client.get('/api/conversion?direction=invalid').status_code==422
        payload=client.get('/api/clients/'+PHONE).json()
        assert all('summary' in c and 'analysis_version' in c and 'status' in c for c in payload['calls'])
    finally:
        client.close()


def test_admin_settings_are_validated_atomically_and_defaults_are_one_day_two_calls(db):
    admin=SimpleNamespace(id=1,role='admin')
    supervisor=SimpleNamespace(id=2,role='supervisor')
    assert chain.settings(db,m.getset)=={'conversion_chain_days':1,'conversion_chain_calls':2}
    m.conversion_prompts_save({'conversion_chain_days':3,'conversion_chain_calls':1,'prompt_conversion':'CUSTOM'},admin,db)
    assert chain.settings(db,m.getset)=={'conversion_chain_days':3,'conversion_chain_calls':1}
    for bad in [0,3,-1,1.5,True,'abc','9'*10000]:
        with pytest.raises(m.HTTPException) as exc:
            m.conversion_prompts_save({'conversion_chain_calls':bad,'prompt_conversion':'BAD'},admin,db)
        assert exc.value.status_code==422
        assert m._section(db,'prompt_conversion')=='CUSTOM'
    for save in (m.conversion_prompts_save,m.settings_save):
        with pytest.raises(m.HTTPException) as exc:
            save({'conversion_chain_days':2},supervisor,db)
        assert exc.value.status_code==403
    m.conversion_prompts_save({'prompt_conversion':'SUPERVISOR CUSTOM'},supervisor,db)
    assert m._section(db,'prompt_conversion')=='SUPERVISOR CUSTOM'


def test_only_exact_builtin_prompts_upgrade(db):
    m.setset(db,'prompt_conversion',m.LEGACY_CONVERSION_PROMPTS['prompt_conversion'])
    assert m._section(db,'prompt_conversion')==chain.CONVERSION_PROMPT
    m.setset(db,'prompt_conversion','Наше правило')
    assert m._section(db,'prompt_conversion')=='Наше правило'


def test_context_changes_analysis_cache_key_and_invalid_evidence_is_evicted(db,monkeypatch):
    source=add(db,1,callback_promised=True)
    current=add(db,2,1,transcript=COMPLETE)
    m.setset(db,'deepseek_api_key','test-only'); db.commit()
    requests=[]
    async def fake_post(client,stage,call_id,url,**kwargs):
        requests.append(kwargs['json'])
        payload={'choices':[{'message':{'content':json.dumps(result('existing_order_service'))}}]}
        key=m.deepseek_budget.fingerprint(stage,call_id,kwargs['json'])
        db.execute(m.deepseek_budget.cache.insert().values(key=key,call_id=call_id,stage=stage,payload=json.dumps(payload)));db.commit()
        return httpx.Response(200,request=httpx.Request('POST',url),json=payload)
    monkeypatch.setattr(m.deepseek_budget,'tracked_post',fake_post)
    monkeypatch.setattr(m.deepseek_circuit,'deepseek_pause_remaining',lambda:0)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            asyncio.run(m.deep_analysis(db,current.transcript,[],[],[],call_id=current.id))
        assert db.scalar(select(m.deepseek_budget.cache.c.key)) is None
        source.transcript+=' Оператор: Доступность ещё не подтверждена.';db.commit()
    assert m.deepseek_budget.fingerprint('deep_analysis',2,requests[0])!=m.deepseek_budget.fingerprint('deep_analysis',2,requests[1])
