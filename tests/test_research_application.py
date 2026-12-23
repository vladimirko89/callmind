"""Research HTTP adapters, application transactions and SQL contracts."""
import ast
import inspect
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.params import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select, func, text
from sqlalchemy.exc import DBAPIError

from app.core.database import db
from app.modules.identity.auth import current_user
from app.modules.identity.models import User, ActivityLog
from app.modules.billing.models import BillingTransaction, TranscriptionBillingAccount
from app.modules.research import api, service, queries, responses
from app.modules.research.service import ResearchService
from app.modules.research.models import ResearchReport, ResearchReportOrder, ResearchReportCall, ResearchFinding
from test_reports_module import reports, PERIOD
from test_research_module import research, purchase


@pytest.mark.parametrize('method,path,name,arguments,payload',[
    ('GET','/api/research-settings','research_settings',{},None),
    ('POST','/api/research-settings','research_settings_save',{}, {'enabled':True}),
    ('POST','/api/research/preview','research_preview',{}, PERIOD),
    ('GET','/api/research?page=2','research_list',{'page':2},None),
    ('POST','/api/research','create_research',{}, {'name':'Example'}),
    ('GET','/api/research/17/status','research_status',{'rid':17},None),
    ('GET','/api/research/17/calls?page=2&category_key=example&relevant=true','research_calls',{'rid':17,'page':2,'category_key':'example','relevant':'true'},None),
    ('GET','/api/research/17/results','research_results',{'rid':17},None),
    ('GET','/api/research/17','research_detail',{'rid':17},None),
    ('POST','/api/research/17/categories/approve','approve_categories',{'rid':17}, {'categories':[]}),
    ('POST','/api/research/17/retry','research_retry',{'rid':17},None),
    ('DELETE','/api/research/17','delete_research',{'rid':17},None),
])
def test_http_adapters_delegate_without_database(method,path,name,arguments,payload):
    application=Mock(spec=ResearchService)
    getattr(application,name).return_value={'handled':name}
    session=object();user=SimpleNamespace(role='admin')
    app=FastAPI();app.include_router(api.create_router(application))
    app.dependency_overrides[db]=lambda:session
    app.dependency_overrides[current_user]=lambda:user
    with TestClient(app) as client:
        response=client.request(method,path,**({'json':payload} if payload is not None else {}))
    assert response.status_code==200 and response.json()=={'handled':name}
    called=getattr(application,name);called.assert_called_once()
    expected={key:param.default for key,param in inspect.signature(getattr(ResearchService,name)).parameters.items()
              if key!='self' and param.default is not inspect.Parameter.empty}
    expected.update(arguments);expected.update(u=user,s=session)
    if payload is not None:expected['p']=payload
    actual=dict(called.call_args.kwargs)
    if name in {'create_research','approve_categories','delete_research'}:
        assert callable(actual.pop('activity')) and 'request' not in actual
    assert actual==expected


@pytest.mark.parametrize('method,path,payload',[
    ('GET','/api/research',None),('POST','/api/research',{'name':'Denied'}),
    ('POST','/api/research-settings',{'enabled':False}),('DELETE','/api/research/1',None),
])
def test_analyst_rejected_before_application_call(method,path,payload):
    application=Mock(spec=ResearchService)
    app=FastAPI();app.include_router(api.create_router(application))
    app.dependency_overrides[db]=lambda:object()
    app.dependency_overrides[current_user]=lambda:SimpleNamespace(role='analyst')
    with TestClient(app) as client:
        response=client.request(method,path,**({'json':payload} if payload is not None else {}))
    assert response.status_code==403 and not application.mock_calls


def test_http_sql_and_application_boundaries():
    for name,method in inspect.getmembers(ResearchService,inspect.isfunction):
        assert all(not isinstance(p.default,Depends) for p in inspect.signature(method).parameters.values()),name
    for module in [api,service,responses]:
        tree=ast.parse(inspect.getsource(module))
        assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name)
                       and n.func.id in {'select','insert','text'} for n in ast.walk(tree))
        assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)
                       and isinstance(n.func.value,ast.Name) and n.func.value.id=='s'
                       and n.func.attr in {'scalar','scalars','query','execute','get'} for n in ast.walk(tree))
    for name in ['create_research','approve_categories','delete_research']:
        assert 'request' not in inspect.signature(getattr(ResearchService,name)).parameters
    tree=ast.parse(inspect.getsource(queries))
    assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)
                   and n.func.attr in {'commit','rollback','flush'} for n in ast.walk(tree))
    assert not any(isinstance(n,ast.ImportFrom) and n.module=='fastapi' for n in ast.walk(tree))


@pytest.mark.parametrize('legacy,canonical,arguments',[
    ('research_create','create_research',{'p':{}}),
    ('research_categories_approve','approve_categories',{'rid':1,'p':{}}),
    ('research_delete','delete_research',{'rid':1}),
])
def test_legacy_request_signatures_delegate(legacy,canonical,arguments,monkeypatch):
    application=ResearchService(Mock())
    operation=Mock(return_value={'ok':True});monkeypatch.setattr(application,canonical,operation)
    request=Request({'type':'http','headers':[],'client':('127.0.0.1',123)})
    assert getattr(application,legacy)(request=request,**arguments)=={'ok':True}
    operation.assert_called_once()
    actual=dict(operation.call_args.kwargs)
    assert actual.pop('activity').keywords['request'] is request
    assert actual==dict(arguments,u=None,s=None)


def test_application_audit_runs_after_commit_without_request_and_not_on_replay(research):
    quote=research.client.post('/api/research/preview',json=PERIOD).json()
    payload={**PERIOD,'name':'Direct research','question':'Why are clients dissatisfied?',
             'paid_service_consent':True,'idempotency_key':uuid4().hex,'scope_hash':quote['scope_hash'],'quote_hash':quote['quote_hash']}
    def observe(s,u,action,**details):
        with research.sessions() as observer:
            row=observer.get(ResearchReport,details['entity_id'])
            assert (row is not None)==(action=='create')
            assert observer.get(TranscriptionBillingAccount,1).balance==Decimal('99.25' if action=='create' else '100')
    activity=Mock(side_effect=observe)
    with research.sessions() as s:
        user=s.scalar(select(User).where(User.role=='admin'))
        result=research.service.create_research(payload,u=user,s=s,activity=activity)
        assert research.service.create_research(payload,u=user,s=s,activity=activity)['replayed']
        assert activity.call_count==1
        research.service.delete_research(result['report']['id'],u=user,s=s,activity=activity)
        assert activity.call_count==2


def test_http_audit_keeps_forwarded_ip_and_replay_does_not_duplicate(research):
    rid,payload=purchase(research)
    assert research.client.post('/api/research',json=payload).json()['replayed']
    response=research.client.delete(f'/api/research/{rid}',headers={'x-forwarded-for':'203.0.113.17, 10.0.0.1'})
    assert response.status_code==200
    with research.sessions() as s:
        rows=s.scalars(select(ActivityLog).where(ActivityLog.section=='research').order_by(ActivityLog.id)).all()
        assert [row.action for row in rows]==['create','cancel_delete']
        assert rows[-1].ip_address=='203.0.113.17' and rows[-1].path=='/app/research'


def test_snapshot_mismatch_rolls_back_purchase(research,monkeypatch):
    quote=research.client.post('/api/research/preview',json=PERIOD).json()
    original=research.service.queries.snapshot_calls
    def mismatch(*args):
        count,seconds=original(*args);return count+1,seconds
    monkeypatch.setattr(research.service.queries,'snapshot_calls',mismatch)
    response=research.client.post('/api/research',json={**PERIOD,'name':'Rollback','question':'Why are clients dissatisfied?',
        'paid_service_consent':True,'idempotency_key':uuid4().hex,'scope_hash':quote['scope_hash'],'quote_hash':quote['quote_hash']})
    assert response.status_code==409
    with research.sessions() as s:
        for model in [ResearchReport,ResearchReportOrder,ResearchReportCall,BillingTransaction]:
            assert s.scalar(select(func.count()).select_from(model))==0
        assert s.get(TranscriptionBillingAccount,1).balance==Decimal('100')
        assert not s.scalars(select(ActivityLog).where(ActivityLog.section=='research')).all()


def test_delete_failure_rolls_back_refund_and_cancellation(research,monkeypatch):
    rid,_=purchase(research)
    monkeypatch.setattr(research.service.queries,'delete_results',Mock(side_effect=RuntimeError('delete unavailable')))
    with pytest.raises(RuntimeError,match='delete unavailable'):research.client.delete(f'/api/research/{rid}')
    with research.sessions() as s:
        report=s.get(ResearchReport,rid)
        order=s.scalar(select(ResearchReportOrder))
        assert report.status=='classification_queued' and report.generation==1
        assert order.research_report_id==rid and order.refunded_amount==0
        assert s.get(TranscriptionBillingAccount,1).balance==Decimal('99.25')
        assert s.scalar(select(func.count(BillingTransaction.id)))==1
        assert s.scalar(select(func.count(ResearchReportCall.id)))==2


def test_v2_starts_without_category_approval(research):
    rid,_=purchase(research)
    response=research.client.get(f'/api/research/{rid}/status').json()
    assert response['pipeline_version']==2 and response['status']=='classification_queued'
    assert research.client.post(f'/api/research/{rid}/categories/approve',json={'categories':[]}).status_code==409
    assert research.client.get(f'/api/research/{rid}/status').json()['status']=='classification_queued'


def test_calls_preserve_fact_filters_missing_source_and_pagination(research):
    rid,_=purchase(research)
    with research.sessions() as s:
        items=s.scalars(select(ResearchReportCall).order_by(ResearchReportCall.id)).all()
        for item in items:item.status='done';item.relevant=True
        items[0].call_id=None
        s.add_all([ResearchFinding(report_id=rid,item_id=items[0].id,label_key=key,label=label,
                                  reason='Reason',evidence='Evidence',confidence=.95)
                   for key,label in [('one','A'),('two','B')]])
        s.commit()
    data=research.client.get(f'/api/research/{rid}/calls',params={'category_key':'two','relevant':'true','page':99,'page_size':1}).json()
    assert data['total']==1 and data['page']==1 and data['page_size']==10
    assert data['items'][0]['call_id'] is None
    assert [fact['name'] for fact in data['items'][0]['facts']]==['A','B']
    assert research.client.get(f'/api/research/{rid}/calls',params={'relevant':'false'}).json()['items']==[]
    catalog=research.client.get('/api/research',params={'page':99,'page_size':1}).json()
    assert catalog['page']==1 and catalog['page_size']==6 and catalog['total']==1


@pytest.mark.parametrize('kind',['report','account','order'])
def test_postgres_locks_survive_extraction(research,kind):
    with research.sessions() as s:
        if s.get_bind().dialect.name!='postgresql':pytest.skip('requires PostgreSQL row locks')
    rid,_=purchase(research)
    query=research.service.queries
    operations={'report':lambda s:query.locked_report(s,rid),'account':query.locked_account,
                'order':lambda s:query.locked_order(s,rid)}
    with research.sessions() as first,research.sessions() as second:
        operations[kind](first);second.execute(text("SET LOCAL lock_timeout='100ms'"))
        with pytest.raises(DBAPIError) as error:operations[kind](second)
        assert error.value.orig.sqlstate=='55P03'
        second.rollback();first.rollback();operations[kind](second);second.rollback()
