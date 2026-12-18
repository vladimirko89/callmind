import asyncio
import os
from datetime import datetime, timedelta
from types import SimpleNamespace

os.environ.setdefault('DATABASE_URL', 'sqlite://')
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app import main as m
from app import call_context as ctx

NOW = datetime(2026, 12, 17, 18)


@pytest.fixture
def db():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    m.Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        session.add_all([m.Operator(id=1, name='First'), m.Operator(id=2, name='Second')])
        session.commit()
        yield session
    engine.dispose()


def add(s, id, hours=0, **changes):
    data = dict(id=id, external_id=str(id), phone='79990001122', direction='incoming',
                started_at=NOW+timedelta(hours=hours), duration=30, operator_id=1,
                status='processed', analysis_progress=100, analysis_version=4,
                summary=f'Summary {id}', transcript=f'PRIVATE TRANSCRIPT {id}',
                conversion_success=True, target=True, callback_promised=True,
                conversion_note='PRIVATE RESULT', callback_evidence='PRIVATE EVIDENCE')
    data.update(changes)
    c=m.Call(**data);s.add(c);s.commit()
    return c


def previous(s, id):
    return ctx.previous(s, id, m.Call, m.getset, m.clean_phone)


def test_nearest_summary_in_both_directions_across_operators_and_phone_formats(db):
    add(db, 1, -24)
    add(db, 2, -2, phone='8 (999) 000-11-22', direction='outgoing', operator_id=2)
    add(db, 3, -1, phone='79990001123')
    add(db, 4, 1)  # A newer call must not leak into analysis of call 5.
    add(db, 5, direction='incoming')
    assert previous(db, 5)=={'summary':'Summary 2'}
    db.get(m.Call, 2).direction='incoming';db.get(m.Call, 5).direction='outgoing';db.commit()
    assert previous(db, 5)=={'summary':'Summary 2'}


@pytest.mark.parametrize('hours,expected', [(-72,True),(-72.001,False),(0,False),(1,False)])
def test_window_inclusive_by_call_start_and_never_future(db,hours,expected):
    add(db, 1, hours);add(db, 2)
    assert bool(previous(db, 2)) is expected


def test_disabled_and_configured_window_are_independent_of_conversion(db):
    add(db, 1, -96);add(db, 2)
    assert previous(db, 2) is None
    m.setset(db,'analysis_context_days','5');m.setset(db,'conversion_window_days','1');db.commit()
    assert previous(db, 2)=={'summary':'Summary 1'}
    m.setset(db,'analysis_context_enabled','0');db.commit()
    assert previous(db, 2) is None


@pytest.mark.parametrize('phone',['','100','anonymous','1234567'])
def test_hidden_or_internal_numbers_are_not_linked(db,phone):
    add(db,1,-1,phone=phone);add(db,2,phone=phone)
    assert previous(db,2) is None


def test_overlapping_call_is_not_previous_completed_conversation(db):
    add(db,1,-2);add(db,2,-0.01,duration=120);add(db,3)
    assert previous(db,3)=={'summary':'Summary 1'}


@pytest.mark.parametrize('changes',[{'summary':''},{'status':'processing'},{'status':'analytics_expired'},{'analysis_progress':40},{'analysis_version':1}])
def test_no_summary_or_unfinished_analysis_has_no_raw_or_older_fallback(db,changes):
    add(db,1,-2);add(db,2,-1,**changes);add(db,3)
    assert previous(db,3) is None


def test_no_speech_does_not_replace_previous_conversation(db):
    add(db,1,-2);add(db,2,-1,status='no_speech');add(db,3)
    assert previous(db,3)=={'summary':'Summary 1'}


def test_imported_analysis_with_unknown_duration_can_supply_summary(db):
    add(db,1,-1,duration=0);add(db,2)
    assert previous(db,2)=={'summary':'Summary 1'}


def test_context_is_bounded_and_contains_only_summary(db):
    add(db,1,-1,summary='START '+('middle '*1000)+' END');add(db,2)
    context=previous(db,2)
    assert set(context)=={'summary'}
    assert len(context['summary'])<=ctx.SUMMARY_LIMIT
    assert context['summary'].startswith('START') and context['summary'].endswith('END')
    assert 'PRIVATE' not in ctx.prompt(context)


def test_settings_api_defaults_persistence_roles_and_validation(db):
    user=SimpleNamespace(id=1,role='admin')
    m.app.dependency_overrides[m.db]=lambda:db
    m.app.dependency_overrides[m.current_user]=lambda:user
    client=TestClient(m.app)
    try:
        data=client.get('/api/settings').json()
        assert data['analysis_context_enabled']=='1' and data['analysis_context_days']=='3'
        for role in ['admin','supervisor']:
            user.role=role
            response=client.post('/api/settings',json={'analysis_context_enabled':False,'analysis_context_days':5})
            assert response.status_code==200,response.text
            data=client.get('/api/settings').json()
            assert data['analysis_context_enabled']=='0' and data['analysis_context_days']=='5'
            for bad in [0,31,2.5,True,'bad',None]:
                response=client.post('/api/settings',json={'analysis_context_enabled':True,'analysis_context_days':bad})
                assert response.status_code==422
                assert m.getset(db,'analysis_context_enabled')=='0'  # Atomic rejection.
        user.role='analyst'
        assert client.post('/api/settings',json={'analysis_context_days':3}).status_code==403
    finally:
        client.close()
        m.app.dependency_overrides.clear()


def test_only_old_bundled_prompts_are_upgraded(db):
    for key,old,new in [('prompt_target_sales',ctx.LEGACY_TARGET_PROMPT,ctx.TARGET_PROMPT),
                        ('prompt_conversion',ctx.LEGACY_CONVERSION_PROMPT,ctx.CONVERSION_PROMPT)]:
        m.setset(db,key,old);db.commit()
        assert m._section(db,key)==new
        assert m.getset(db,key)==old  # No rewrite of client settings.
        m.setset(db,key,'CUSTOM '+old);db.commit()
        assert m._section(db,key)=='CUSTOM '+old


def test_context_prompt_admin_edit_reset_and_atomic_validation(db):
    user=SimpleNamespace(id=1,role='admin')
    m.app.dependency_overrides[m.db]=lambda:db
    m.app.dependency_overrides[m.current_user]=lambda:user
    client=TestClient(m.app)
    try:
        data=client.get('/api/settings').json()
        assert data['prompt_defaults']['prompt_previous_context']==ctx.CONTEXT_RULES
        assert 'prompt_previous_context' in data['prompt_meta']
        assert client.post('/api/settings',json={'prompt_previous_context':'  Custom context rules  '}).status_code==200
        assert client.get('/api/settings').json()['prompt_previous_context']=='Custom context rules'
        assert m._section(db,'prompt_previous_context')=='Custom context rules'
        for bad in [None,True,42,[],{},'x'*30001]:
            assert client.post('/api/settings',json={'prompt_previous_context':bad,'analysis_context_days':9}).status_code==422
            assert m.getset(db,'prompt_previous_context')=='Custom context rules'
            assert ctx.settings(db,m.getset)['analysis_context_days']=='3'
        for role in ['supervisor','analyst']:
            user.role=role
            assert client.post('/api/settings',json={'prompt_previous_context':'Changed'}).status_code==403
            assert m.getset(db,'prompt_previous_context')=='Custom context rules'
        user.role='admin'
        assert client.post('/api/settings',json={'prompt_previous_context':'  '}).status_code==200
        assert m._section(db,'prompt_previous_context')==ctx.CONTEXT_RULES
    finally:
        client.close()
        m.app.dependency_overrides.clear()


def test_ai_request_uses_only_summary_and_cache_changes_with_context(db,monkeypatch):
    import json
    summary='Клиент хочет столик на четверых. Оператор обещал уточнить наличие и перезвонить.'
    add(db,1,-1,summary=summary,conversion_success=False)
    current=add(db,2,direction='outgoing',transcript='Забронировали столик. Что будете заказывать? Роллы и картошку. Итого 1130. Да, спасибо.')
    m.setset(db,'deepseek_api_key','test-only');db.commit()
    requests=[]
    async def fake_post(client,stage,call_id,url,**kwargs):
        requests.append(kwargs['json'])
        return httpx.Response(200,request=httpx.Request('POST',url),json={'choices':[{'message':{'content':json.dumps({'topic':'Другое'})}}]})
    monkeypatch.setattr(m.deepseek_budget,'tracked_post',fake_post)
    monkeypatch.setattr(m,'deepseek_pause_remaining',lambda:0)
    async def run():
        return await m.deep_analysis(db,current.transcript,[],[],[],current.started_at,call_id=current.id)
    asyncio.run(run())
    prompt=requests[-1]['messages'][-1]['content']
    assert summary in prompt and current.transcript in prompt
    assert 'PRIVATE TRANSCRIPT' not in prompt and 'PRIVATE RESULT' not in prompt and 'PRIVATE EVIDENCE' not in prompt
    assert 'только краткий пересказ' in prompt
    assert 'ТОЛЬКО текущего разговора' in prompt
    assert '"commercial_context"' in prompt
    assert 'previous_order_evidence' in prompt
    assert 'Запрещено выбирать existing_order_service' in prompt
    original_hash=m.deepseek_budget.fingerprint('deep_analysis',2,requests[-1])
    custom='CUSTOM CONTEXT RULES: use previous summary only as background.'
    m.setset(db,'prompt_previous_context',custom);db.commit()
    asyncio.run(run())
    prompt=requests[-1]['messages'][-1]['content']
    assert prompt.count(custom)==1 and summary in prompt and current.transcript in prompt
    assert ctx.CONTEXT_RULES not in prompt
    assert m.deepseek_budget.fingerprint('deep_analysis',2,requests[-1])!=original_hash
    m.setset(db,'prompt_previous_context','');db.commit()
    asyncio.run(run())
    assert m.deepseek_budget.fingerprint('deep_analysis',2,requests[-1])==original_hash
    db.get(m.Call,1).summary='Оформленный ранее заказ уже подтверждён.';db.commit()
    asyncio.run(run())
    assert m.deepseek_budget.fingerprint('deep_analysis',2,requests[-1])!=original_hash
    m.setset(db,'analysis_context_enabled','0');db.commit()
    m.setset(db,'prompt_previous_context',custom);db.commit()
    asyncio.run(run())
    assert 'КОНЕЦ КРАТКОГО ПЕРЕСКАЗА' not in requests[-1]['messages'][-1]['content']
    assert '"commercial_context"' not in requests[-1]['messages'][-1]['content']
    assert custom not in requests[-1]['messages'][-1]['content']
    assert len(requests)==5  # Exactly one request per analysis, no history AI requests.
