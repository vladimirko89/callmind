"""Search indexes, HTTP scope and semantic stages on isolated test databases."""
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker

from app.core.database import db
from app.models import Base, User, Call, Operator, MangoGroup, OperatorGroup
from app.modules.calls.api import create_router as create_call_router
from app.modules.identity.auth import token
from app.modules.search import index, planning, ranking, semantic, answers, service
from app.modules.search.api import create_router
from app.modules.settings.service import setset


@pytest.fixture
def search(tmp_path,monkeypatch):
    from app import main as m
    url=os.getenv('CALLMIND_TEST_POSTGRES_URL');admin_engine=None
    if url:
        schema='search_test_'+uuid4().hex;admin_engine=create_engine(url)
        with admin_engine.begin() as conn:
            conn.execute(text('CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public'))
            conn.execute(text('CREATE SCHEMA '+schema))
        # PostgreSQL extension operator classes live in public; tables stay isolated.
        # Explicit schema translation keeps create_all's existence checks from
        # treating visible public tables as tables belonging to this fixture.
        engine=create_engine(url,connect_args={'options':'-csearch_path='+schema+',public'},
                             execution_options={'schema_translate_map':{None:schema}})
    else:
        url='sqlite:///'+(tmp_path/'search.sqlite3').as_posix()
        engine=create_engine(url,connect_args={'check_same_thread':False})
    monkeypatch.setattr(index,'DATABASE_URL',url)
    sessions=sessionmaker(engine,expire_on_commit=False);Base.metadata.create_all(engine)
    if admin_engine:
        assert {'calls','users','operators','mango_groups'}<=set(inspect(engine).get_table_names(schema=schema))
    with sessions() as s:
        ops=[Operator(name='Anna'),Operator(name='Boris'),Operator(name='Disabled',analysis_enabled=False)]
        groups=[MangoGroup(mango_id='group-a',name='A'),MangoGroup(mango_id='group-b',name='B'),MangoGroup(mango_id='group-off',name='Off',enabled=False)]
        s.add_all(ops+groups);s.flush()
        s.add_all([OperatorGroup(operator_id=op.id,group_id=group.id) for op,group in zip(ops,groups)])
        calls=[]
        for i,(op,transcript) in enumerate([(ops[0],'Доставка курьером'),(ops[1],'Доставка бесплатно'),(ops[0],'Возврат товара'),(ops[2],'Доставка курьером')]):
            row=Call(external_id='search-'+str(i),phone='7999000000'+str(i),operator_id=op.id,
                started_at=datetime(2026,1,5)+timedelta(days=i),duration=60,transcript=transcript,summary=transcript,
                direction='outgoing' if i==1 else 'incoming',status='processed',analysis_version=4,analysis_progress=100,
                sentiment='negative' if i==0 else 'neutral',emotion_score=-2 if i==0 else 0,target=True,quality_eligible=True)
            calls.append(row)
        users=[User(email=role+'@example.test',name=role,role=role,password_hash='unused',active=True,
                    permissions_json=json.dumps({'operator_ids':[ops[0].id]})) for role in ['admin','analyst']]
        s.add_all(calls+users);setset(s,'deepseek_api_key','');s.commit()
        index.init_search_index(s)
        ids=SimpleNamespace(calls=[c.id for c in calls],ops=[o.id for o in ops],groups=[g.id for g in groups],analyst=users[1].id)
        tokens={u.role:token(u) for u in users}
    app=FastAPI();app.include_router(create_router());app.include_router(create_call_router(m.calls_service))
    def session_dependency():
        with sessions() as s:yield s
    app.dependency_overrides[db]=session_dependency
    client=TestClient(app);client.cookies.set('session',tokens['admin'])
    try:yield SimpleNamespace(client=client,sessions=sessions,ids=ids,tokens=tokens,dialect=engine.dialect.name)
    finally:
        client.close();engine.dispose()
        if admin_engine:
            with admin_engine.begin() as conn:conn.execute(text('DROP SCHEMA '+schema+' CASCADE'))
            admin_engine.dispose()


def response(value):
    return httpx.Response(200,request=httpx.Request('POST','https://example.test'),json={'choices':[{'message':{'content':json.dumps(value,ensure_ascii=False)}}]})


def enable_ai(search):
    with search.sessions() as s:setset(s,'deepseek_api_key','test-only-key');s.commit()


def test_search_aliases_and_calls_share_index_owner():
    from app import main as m
    assert m.index_call is index.index_call and m.keyword_call_ids is index.keyword_call_ids
    assert m.call_queries.keyword_call_ids is index.keyword_call_ids
    assert m.calls_service.dependencies.index_call is index.index_call
    assert m.search_calls is service.search_calls and m.search_plan is planning.search_plan
    routes=[r for r in m.app.routes if r.path=='/api/search']
    assert len(routes)==1 and routes[0].endpoint.__module__=='app.modules.search.api'


def test_real_index_keywords_limits_and_backend_matching(search):
    with search.sessions() as s:
        assert set(index.keyword_call_ids(s,['Доставка','курьером']))=={search.ids.calls[0],search.ids.calls[3]}
        assert len(index.keyword_call_ids(s,['доставка'],limit=1))==1
        assert index.keyword_call_ids(s,[])==[] and index.keyword_call_ids(s,['"','*',';'])==[]
        prefix=index.keyword_call_ids(s,['достав'])
        assert set(prefix)==({search.ids.calls[i] for i in [0,1,3]} if search.dialect=='sqlite' else set())
        index.init_search_index(s)
        assert set(index.keyword_call_ids(s,['Доставка','курьером']))=={search.ids.calls[0],search.ids.calls[3]}
        if search.dialect=='postgresql':
            names=set(s.scalars(text('SELECT indexname FROM pg_indexes WHERE schemaname=current_schema()')))
            assert {'ix_calls_search_vector','ix_calls_phone_trgm','ix_calls_operator_started','ix_calls_topic_started'}<=names


def test_call_edit_reindexes_and_calls_list_uses_same_search(search):
    cid=search.ids.calls[0]
    assert search.client.patch(f'/api/calls/{cid}',json={'admin_note':'uniquenotemarker'}).status_code==200
    assert [r['id'] for r in search.client.get('/api/search',params={'q':'uniquenotemarker'}).json()['results']]==[cid]
    calls=search.client.get('/api/calls',params={'q':'uniquenotemarker'});assert calls.status_code==200
    assert [r['id'] for r in calls.json()]==[cid]
    assert search.client.patch(f'/api/calls/{cid}',json={'admin_note':'replacementmarker'}).status_code==200
    assert search.client.get('/api/search',params={'q':'uniquenotemarker'}).json()['count']==0
    assert search.client.get('/api/search',params={'q':'replacementmarker'}).json()['count']==1


def test_keyword_scope_filters_pagination_and_short_query(search):
    query=lambda **kwargs:search.client.get('/api/search',params={'q':'доставка',**kwargs})
    result=query().json();assert result['count']==2 and result['mode']=='keyword' and result['answer']==''
    assert {r['id'] for r in result['results']}==set(search.ids.calls[:2])
    assert query(direction='outgoing').json()['results'][0]['id']==search.ids.calls[1]
    assert query(operator=search.ids.ops[0]).json()['results'][0]['id']==search.ids.calls[0]
    assert query(group_id=search.ids.groups[0]).json()['count']==1
    assert query(group_id=search.ids.groups[2]).status_code==422
    page=query(page=99,page_size=1).json();assert (page['page'],page['pages'],page['count'],len(page['results']))==(2,2,2,1)
    short=query(q=' x ',page_size=7).json();assert short=={'query':'x','terms':[],'results':[],'count':0,'answer':'','page':0,'page_size':7,'pages':0,'total':0}
    search.client.cookies.set('session',search.tokens['analyst'])
    assert query().json()['count']==1 and query(operator=search.ids.ops[1]).json()['count']==0
    with search.sessions() as s:
        s.get(User,search.ids.analyst).permissions_json='{"sections":{"calls":false}}';s.commit()
    assert query().status_code==403
    search.client.cookies.clear();assert query().status_code==401


def test_sqlite_missing_index_keeps_empty_fallback(search):
    if search.dialect!='sqlite':pytest.skip('SQLite-only FTS fallback')
    with search.sessions() as s:
        s.execute(text('DROP TABLE call_search_fts'));s.commit()
        assert index.keyword_call_ids(s,['доставка'])==[]
        index.index_call(s,s.get(Call,search.ids.calls[0]));s.commit()
        index.init_search_index(s);assert index.keyword_call_ids(s,['доставка'])


def test_local_dates_and_plan_fallback(search,monkeypatch):
    class FixedDate(datetime):
        @classmethod
        def now(cls,tz=None):return cls(2026,1,7,12,tzinfo=tz)
    monkeypatch.setattr(planning,'datetime',FixedDate)
    assert planning._search_date_range('сегодня')==(datetime(2026,1,7),datetime(2026,1,7,12))
    assert planning._search_date_range('вчера')==(datetime(2026,1,6),datetime(2026,1,7))
    assert planning._search_date_range('за неделю')[0]==datetime(2026,1,5)
    assert planning._search_date_range('за месяц')[0]==datetime(2026,1,1)
    with search.sessions() as s:
        plan=asyncio.run(planning.search_plan(s,'почему негативные звонки сегодня'))
        assert plan['intent']=='analysis' and plan['sentiment']=='negative' and plan['terms']==['негативные']
        assert plan['date_from']=='2026-01-07T00:00:00'
    enable_ai(search);monkeypatch.setattr(planning.deepseek_budget,'tracked_post',AsyncMock(side_effect=httpx.ConnectError('test unavailable')))
    with search.sessions() as s:
        failed=asyncio.run(planning.search_plan(s,'почему негативные звонки сегодня'))
        assert failed==plan


def test_ai_plan_normalizes_terms_concepts_and_releases_connection(search,monkeypatch):
    enable_ai(search)
    with search.sessions() as s:
        async def provider(*args,**kwargs):
            assert not s.in_transaction() and args[1]=='search_plan'
            assert kwargs['json']['thinking']=={'type':'disabled'}
            return response({'terms':[' НАПИТКИ ','напитки']+['term'+str(i) for i in range(40)],'concepts':['  Вода  ']*12,
                             'retrieval_query':'Без напитков','intent':'calls','semantic_scan':False})
        monkeypatch.setattr(planning.deepseek_budget,'tracked_post',provider)
        plan=asyncio.run(planning.search_plan(s,'ничего не было про напитки'))
        assert plan['negated'] is True and plan['semantic_scan'] is False
        assert len(plan['terms'])==30 and plan['terms'].count('напитки')==1
        assert plan['concepts']==['вода']*8 and plan['retrieval_query']=='Без напитков'


def test_local_ranking_and_snippet_boundaries():
    rows=[Call(id=i,transcript='доставка' if i<2 else 'возврат',search_tags='доставка' if i==1 else '') for i in range(3)]
    assert [c.id for c in ranking.local_context_pool(rows,['доставка'],limit=3)]==[1,0,2]
    assert ranking.make_search_snippet(Call(transcript=''),[])==''
    snippet=ranking.make_search_snippet(Call(transcript='x'*300+'доставка'+'x'*500),['ДОСТАВКА'])
    assert snippet.startswith('…') and snippet.endswith('…') and 'доставка' in snippet and len(snippet)==452


def test_semantic_batches_threshold_deduplication_and_payload_limits(search,monkeypatch):
    enable_ai(search)
    with search.sessions() as s:
        rows=s.scalars(select(Call).order_by(Call.id)).all()
        rows[0].transcript='a'*2000;rows[0].summary='b'*600;rows[0].search_tags='invalid';s.commit()
        async def provider(*args,**kwargs):
            assert not s.in_transaction() and args[1]=='semantic_filter_candidates'
            batch=json.loads(kwargs['json']['messages'][1]['content'].split('Звонки: ',1)[1])
            if batch[0]['id']==rows[0].id:
                assert len(batch[0]['transcript'])==1705 and len(batch[0]['summary'])==450 and batch[0]['tags']==[]
                return response({'matches':[{'id':rows[0].id,'match':True,'score':0.55,'reason':'first'},
                    {'id':rows[0].id,'match':True,'score':0.8899,'reason':'updated'},
                    {'id':rows[1].id,'match':True,'score':0.54}, {'id':rows[3].id,'match':True,'score':1},
                    {'id':'bad','match':True,'score':'bad'}]})
            raise httpx.ConnectError('second batch unavailable')
        tracked=AsyncMock(side_effect=provider);monkeypatch.setattr(semantic.deepseek_budget,'tracked_post',tracked)
        found,meta=asyncio.run(semantic.semantic_filter_candidates(s,'доставка',rows,limit=3,batch_size=2))
        assert [c.id for c in found]==[rows[0].id] and tracked.await_count==2
        assert meta=={rows[0].id:{'semantic_score':0.89,'semantic_reason':'updated'}}


def test_semantic_route_uses_scoped_pool_and_paginates_scores(search,monkeypatch):
    plan={'intent':'calls','terms':['доставка'],'concepts':[],'retrieval_query':'условие','negated':True}
    monkeypatch.setattr(service,'search_plan',AsyncMock(return_value=plan))
    async def rerank(s,q,candidates,*args,**kwargs):
        assert q=='условие' and kwargs=={'negated':True}
        assert {c.id for c in candidates}==set(search.ids.calls[:3])
        rows={c.id:c for c in candidates}
        return [rows[search.ids.calls[0]],rows[search.ids.calls[1]]],{
            search.ids.calls[0]:{'semantic_score':0.6,'semantic_reason':'first'},
            search.ids.calls[1]:{'semantic_score':0.9,'semantic_reason':'second'}}
    monkeypatch.setattr(service,'semantic_filter_candidates',rerank)
    result=search.client.get('/api/search',params={'q':'без доставки','mode':'semantic','page':1,'page_size':1}).json()
    assert result['semantic'] is True and result['count']==2 and result['pages']==2
    assert result['results'][0]['id']==search.ids.calls[1] and result['results'][0]['semantic_reason']=='second'


def test_semantic_no_matches_falls_back_to_lexical_and_structured_filters(search,monkeypatch):
    plan={'intent':'calls','terms':['доставка'],'date_from':'2026-01-05','date_to':'2026-01-06',
          'sentiment':'negative','target':True,'quality_eligible':True}
    monkeypatch.setattr(service,'search_plan',AsyncMock(return_value=plan))
    rerank=AsyncMock(return_value=([],{}));monkeypatch.setattr(service,'semantic_filter_candidates',rerank)
    result=search.client.get('/api/search',params={'q':'доставка','mode':'semantic'}).json()
    assert [r['id'] for r in result['results']]==[search.ids.calls[0]] and result['semantic'] is False
    assert [r.id for r in rerank.await_args.args[2]]==[search.ids.calls[0]]
    search.client.cookies.set('session',search.tokens['analyst'])
    result=search.client.get('/api/search',params={'q':'доставка','mode':'semantic','operator':search.ids.ops[1]}).json()
    assert result['count']==0


def test_analysis_answer_fallback_comparison_and_provider_failure(search,monkeypatch):
    plan={'intent':'analysis','date_from':'2026-01-06','date_to':'2026-01-07','sentiment':'negative'}
    with search.sessions() as s:
        rows=[s.get(Call,search.ids.calls[0])]
        answer=asyncio.run(answers.explain_search_results(s,'сравни негативные звонки',rows,plan))
        assert '1 звонков, негативных — 1' in answer and 'период: 1 звонков' in answer
        assert asyncio.run(answers.explain_search_results(s,'доставка',rows,{'intent':'calls'}))==''
    enable_ai(search)
    tracked=AsyncMock(side_effect=httpx.ConnectError('test unavailable'));monkeypatch.setattr(answers.deepseek_budget,'tracked_post',tracked)
    with search.sessions() as s:
        assert asyncio.run(answers.explain_search_results(s,'сравни',[],plan))==''
    tracked.assert_awaited_once()


def test_analysis_route_pipeline_and_answer_use_existing_stages(search,monkeypatch):
    enable_ai(search);seen=[]
    async def provider(client,stage,call_id,url,**kwargs):
        seen.append(stage)
        if stage=='search_plan':return response({'intent':'analysis','terms':['доставка'],'retrieval_query':'доставка','semantic_scan':True})
        if stage=='semantic_filter_candidates':return response({'matches':[{'id':search.ids.calls[0],'match':True,'score':0.9,'reason':'Доставка'}]})
        assert stage=='explain_search_results'
        return httpx.Response(200,request=httpx.Request('POST',url),json={'choices':[{'message':{'content':'Один подходящий звонок.'}}]})
    monkeypatch.setattr(planning.deepseek_budget,'tracked_post',provider)
    result=search.client.get('/api/search',params={'q':'почему доставка','mode':'semantic'}).json()
    assert result['answer']=='Один подходящий звонок.' and result['count']==1 and result['semantic'] is True
    assert seen==['search_plan','semantic_filter_candidates','explain_search_results']



def test_application_keyword_keeps_index_order_after_scope_filter(search,monkeypatch):
    ids=search.ids.calls
    monkeypatch.setattr(service,'keyword_call_ids',lambda s,terms,limit:[ids[2],ids[3],ids[0],ids[2]])
    with search.sessions() as s:
        user=s.get(User,search.ids.analyst)
        result=asyncio.run(service.search_calls('доставка',u=user,s=s))
        assert [row['id'] for row in result['results']]==[ids[2],ids[0],ids[2]]
        assert result['total']==3
        page=asyncio.run(service.search_calls('доставка',page=99,page_size=2,u=user,s=s))
        assert (page['page'],page['pages'],page['total'])==(2,2,3)
        assert [row['id'] for row in page['results']]==[ids[2]]


@pytest.mark.parametrize('start,end,indices', [
    ('2026-01-06','invalid',[1,2]),
    ('invalid','2026-01-06',[0,1,2]),
    ('2026-01-06','2026-01-06',[1]),
])
def test_application_preserves_partial_planned_date_filters(search,monkeypatch,start,end,indices):
    plan={'intent':'calls','terms':[],'date_from':start,'date_to':end}
    monkeypatch.setattr(service,'search_plan',AsyncMock(return_value=plan))
    monkeypatch.setattr(service,'semantic_filter_candidates',AsyncMock(return_value=([],{})))
    with search.sessions() as s:
        user=s.scalar(select(User).where(User.role=='admin'))
        result=asyncio.run(service.search_calls('доставка',mode='semantic',u=user,s=s))
        assert {row['id'] for row in result['results']}=={search.ids.calls[i] for i in indices}
