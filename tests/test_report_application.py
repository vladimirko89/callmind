"""Report HTTP boundary, query contracts and unchanged transaction ownership."""
import ast
from datetime import datetime, timedelta
from decimal import Decimal
import inspect
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.params import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select, func, text
from sqlalchemy.exc import DBAPIError

from app.core.database import db
from app.modules.identity.auth import current_user
from app.modules.identity.models import User
from app.modules.calls.models import Call
from app.modules.billing.models import BillingTransaction, TranscriptionBillingAccount
from app.modules.reports import api, service, queries
from app.modules.reports.models import Report, ReportCall, HistoricalReportOrder, HistoricalReportOrderCall
from app.modules.reports.service import ReportService
from app.modules.reports.queries import ReportQueries
from test_reports_module import reports, historical_order, PERIOD


@pytest.mark.parametrize('method,path,name,arguments,payload',[
    ('GET','/api/reports?page=2','reports',{'page':2},None),
    ('GET','/api/reports/creation-info','report_creation_info',{},None),
    ('POST','/api/reports','report_add',{}, {'name':'Example','description':'Condition'}),
    ('POST','/api/reports/historical/quote','historical_report_quote',{}, PERIOD),
    ('POST','/api/reports/historical','historical_report_create',{}, {'name':'History'}),
    ('GET','/api/historical-report-orders','historical_report_orders',{},None),
    ('GET','/api/reports/historical/statuses?report_ids=17','historical_report_statuses',{'report_ids':'17'},None),
    ('GET','/api/historical-report-settings','historical_report_settings',{},None),
    ('POST','/api/historical-report-settings','historical_report_settings_save',{}, {'enabled':True}),
    ('POST','/api/reports/17/resume','extra_report_resume',{'rid':17},None),
    ('GET','/api/reports/17/historical-status','historical_report_status',{'rid':17},None),
    ('GET','/api/reports/17?metadata_only=true','report_detail',{'rid':17,'metadata_only':True},None),
    ('GET','/api/reports/17/calls?page=2','report_calls',{'rid':17,'page':2},None),
    ('DELETE','/api/reports/17','report_del',{'rid':17},None),
])
def test_http_adapters_forward_to_service_without_database(method,path,name,arguments,payload):
    application=Mock(spec=ReportService)
    getattr(application,name).return_value={'handled':name}
    session=object();user=SimpleNamespace(role='admin')
    app=FastAPI();app.include_router(api.create_router(application))
    app.dependency_overrides[db]=lambda:session
    app.dependency_overrides[current_user]=lambda:user
    with TestClient(app) as client:
        response=client.request(method,path,**({'json':payload} if payload is not None else {}))
    assert response.status_code==200 and response.json()=={'handled':name}
    expected={key:param.default for key,param in inspect.signature(getattr(ReportService,name)).parameters.items()
              if key!='self' and param.default is not inspect.Parameter.empty}
    expected.update(arguments);expected.update(u=user,s=session)
    if payload is not None:expected['p']=payload
    getattr(application,name).assert_called_once_with(**expected)
    if inspect.iscoroutinefunction(getattr(ReportService,name)):
        getattr(application,name).assert_awaited_once_with(**expected)


@pytest.mark.parametrize('role,method,path,payload',[
    ('analyst','POST','/api/reports',{'name':'Denied'}),
    ('analyst','GET','/api/historical-report-orders',None),
    ('analyst','DELETE','/api/reports/1',None),
    ('supervisor','POST','/api/historical-report-settings',{'enabled':False}),
])
def test_role_dependencies_reject_before_service_call(role,method,path,payload):
    application=Mock(spec=ReportService)
    app=FastAPI();app.include_router(api.create_router(application))
    app.dependency_overrides[db]=lambda:object()
    app.dependency_overrides[current_user]=lambda:SimpleNamespace(role=role)
    with TestClient(app) as client:
        response=client.request(method,path,**({'json':payload} if payload is not None else {}))
    assert response.status_code==403 and not application.mock_calls


def test_service_has_no_http_injection_or_embedded_sql_and_queries_do_not_commit():
    for name,method in inspect.getmembers(ReportService,inspect.isfunction):
        assert all(not isinstance(p.default,Depends) for p in inspect.signature(method).parameters.values()),name
    for module in [api,service]:
        tree=ast.parse(inspect.getsource(module))
        assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name)
                       and n.func.id in {'select','insert','text'} for n in ast.walk(tree))
        assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)
                       and isinstance(n.func.value,ast.Name) and n.func.value.id=='s'
                       and n.func.attr in {'scalar','scalars','query','execute','get'} for n in ast.walk(tree))
    tree=ast.parse(inspect.getsource(queries))
    assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)
                   and n.func.attr in {'commit','rollback','flush'} for n in ast.walk(tree))
    assert not any(isinstance(n,ast.ImportFrom) and n.module=='fastapi' for n in ast.walk(tree))


def test_direct_service_preserves_scope_pagination_and_metadata_shortcut(reports,monkeypatch):
    with reports.sessions() as s:
        analyst=s.scalar(select(User).where(User.role=='analyst'))
        page=reports.service.reports(page=99,page_size=1000,u=analyst,s=s)
        assert page['total']==1 and page['page']==1 and page['page_size']==100
        assert page['items'][0]['count']==1
        orders=reports.service.historical_report_orders(page=99,page_size=1,u=analyst,s=s)
        assert orders['items']==[] and orders['page']==99 and orders['page_size']==10
        analytics=Mock(side_effect=AssertionError('metadata requested analytics'))
        monkeypatch.setattr(reports.service.queries,'analytics',analytics)
        result=reports.service.report_detail(reports.ids.report,metadata_only=True,u=analyst,s=s)
        assert result['id']==reports.ids.report and 'analytics' not in result and 'count' not in result
        analytics.assert_not_called()


def test_calls_query_keeps_500_row_cap_and_paginated_count(reports):
    with reports.sessions() as s:
        calls=[Call(external_id=f'query-cap-{i}',operator_id=reports.ids.anna,started_at=datetime(2026,12,21,13),
                    status='processed',analysis_progress=100,analysis_version=4,transcript='Fixture',duration=60)
               for i in range(501)]
        s.add_all(calls);s.flush()
        s.add_all([ReportCall(report_id=reports.ids.report,call_id=c.id) for c in calls]);s.commit()
        admin=s.scalar(select(User).where(User.role=='admin'))
        kwargs=dict(rid=reports.ids.report,u=admin,s=s,**PERIOD)
        assert len(reports.service.report_calls(**kwargs))==500
        page=reports.service.report_calls(**kwargs,page=999,page_size=1000)
        assert page['total']==502 and page['page']==6 and page['page_size']==100 and len(page['items'])==2


def test_catalog_and_detail_keep_their_distinct_latest_order_rules(reports):
    purchase,_=historical_order(reports)
    with reports.sessions() as s:
        first=s.get(HistoricalReportOrder,purchase['order']['id'])
        values={column.name:getattr(first,column.name) for column in HistoricalReportOrder.__table__.columns if column.name!='id'}
        values.update(idempotency_key=uuid4().hex,created_at=first.created_at-timedelta(days=1))
        second=HistoricalReportOrder(**values);s.add(second);s.commit()
        admin=s.scalar(select(User).where(User.role=='admin'))
        catalog=reports.service.queries.catalog(s,u=admin)
        assert catalog.latest_orders[first.report_id].id==second.id
        assert reports.service.queries.historical_statuses(s,[first.report_id])[0].id==second.id
        assert reports.service.queries.latest_order(s,first.report_id).id==first.id


def test_snapshot_mismatch_rolls_back_order_rows_and_balance(reports,monkeypatch):
    quote=reports.client.post('/api/reports/historical/quote',json=PERIOD).json()
    original=reports.service.queries.snapshot_order_calls
    def changed_snapshot(*args):
        count,seconds=original(*args)
        return count+1,seconds
    monkeypatch.setattr(reports.service.queries,'snapshot_order_calls',changed_snapshot)
    response=reports.client.post('/api/reports/historical',json={**PERIOD,'name':'Rollback','description':'Condition',
        'paid_service_consent':True,'quote_hash':quote['quote_hash'],'idempotency_key':uuid4().hex})
    assert response.status_code==409
    with reports.sessions() as s:
        assert not s.scalars(select(Report).where(Report.name=='Rollback')).all()
        assert not s.scalars(select(HistoricalReportOrder)).all()
        assert not s.scalars(select(HistoricalReportOrderCall)).all()
        assert not s.scalars(select(BillingTransaction)).all()
        assert s.get(TranscriptionBillingAccount,1).balance==Decimal('100')


def test_deletion_error_rolls_back_refund_and_order_cancellation(reports,monkeypatch):
    purchase,_=historical_order(reports)
    monkeypatch.setattr(reports.service.queries,'delete_report_links',Mock(side_effect=RuntimeError('delete unavailable')))
    with pytest.raises(RuntimeError,match='delete unavailable'):
        reports.client.delete(f"/api/reports/{purchase['report_id']}")
    with reports.sessions() as s:
        assert s.get(Report,purchase['report_id']) is not None
        order=s.get(HistoricalReportOrder,purchase['order']['id'])
        assert order.status=='queued' and order.report_id==purchase['report_id'] and order.refunded_amount==0
        assert s.scalar(select(func.count(BillingTransaction.id)))==1
        assert s.get(TranscriptionBillingAccount,1).balance==Decimal('99.25')


@pytest.mark.parametrize('kind',['report','account','order','orders','capacity'])
def test_postgres_queries_keep_transaction_scoped_locks(reports,kind):
    with reports.sessions() as s:
        if s.get_bind().dialect.name!='postgresql':pytest.skip('requires PostgreSQL row/advisory locks')
    purchase,payload=historical_order(reports)
    query=ReportQueries()
    operations={
        'report':lambda s:query.locked_report(s,purchase['report_id']),
        'account':query.locked_account,
        'order':lambda s:query.order_by_idempotency(s,payload['idempotency_key'],lock=True),
        'orders':lambda s:query.locked_orders(s,purchase['report_id']),
        'capacity':query.lock_creation_capacity,
    }
    with reports.sessions() as first,reports.sessions() as second:
        operations[kind](first)
        second.execute(text("SET LOCAL lock_timeout='100ms'"))
        with pytest.raises(DBAPIError) as error:operations[kind](second)
        assert error.value.orig.sqlstate=='55P03'
        second.rollback();first.rollback()
        operations[kind](second)  # The same operation succeeds after the owner rolls back.
        second.rollback()
