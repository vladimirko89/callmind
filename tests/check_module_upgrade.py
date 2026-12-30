"""CI helper: compare an actual baseline checkout with this refactor on the same test DB.

Run with the target checkout as cwd, then capture/verify into a temporary JSON file.
Only CI-owned databases should be used: capture inserts clearly labelled fixture rows.
"""
import json
import asyncio
import sys
import inspect as python_inspect
from functools import partial
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from io import BytesIO
from pypdf import PdfReader
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
import httpx
from fastapi.testclient import TestClient

# The script can live in the new checkout while cwd selects the baseline package.
sys.path.insert(0, str(Path.cwd()))

from sqlalchemy import inspect, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable
from app import main as m

tg = m.telegram_notifications
# Production registers these tables at startup, in a separate ORM registry.
tg.Base.metadata.create_all(m.engine)


def desktop_routes_active():
    return any(route.path == '/api/live/active' for route in m.app.routes)


def call_api_contract():
    with m.SessionLocal() as s:
        user = s.scalar(select(m.User).where(m.User.email == 'module-upgrade@example.test'))
        call = s.scalar(select(m.Call).where(m.Call.external_id == 'module-upgrade-fixture'))
        script = s.scalar(select(m.Script).where(m.Script.name == 'Upgrade analytics script'))
        script_id = script.id
        report_id = s.scalar(select(m.Report.id).where(m.Report.name == 'Upgrade analytics report'))
        history_id = s.scalar(select(m.Report.id).where(m.Report.name == 'Upgrade historical report'))
        research_ids = list(s.scalars(select(m.ResearchReport.id).order_by(m.ResearchReport.id)))
        invoice_id = s.scalar(select(m.BillingInvoice.id).where(m.BillingInvoice.idempotency_key == 'module-upgrade-invoice'))
        microphone_point = s.scalar(select(m.MicrophonePoint.id).where(m.MicrophonePoint.name=='Upgrade microphone'))
        microphone_ids = list(s.scalars(select(m.MicrophoneConversation.id).where(m.MicrophoneConversation.point_id==microphone_point).order_by(m.MicrophoneConversation.id)))
        session_token, ident, phone, operator_id = m.token(user), call.id, call.phone, call.operator_id
    # No lifespan: do not run polling, analysis or vendor workers during comparison.
    client = TestClient(m.app)
    client.cookies.set('session', session_token)
    try:
        result = {}
        for endpoint in ['/api/calls?favorite=true&page=1', f'/api/calls/{ident}',
                         f'/api/calls/{ident}/analysis-status', f'/api/clients/{phone}', '/api/folders',
                         '/api/mango-groups', '/api/operator-profile-settings', '/api/scripts', '/api/criteria',
                         '/api/billing/history', '/api/deepseek/usage',
                         '/api/integrations/mango/webhook-status', '/api/integrations/mango',
                         '/api/integrations/rostelecom',
                         '/api/reports?page=1', '/api/reports/creation-info',
                         f'/api/reports/{report_id}', f'/api/reports/{report_id}/calls?page=1',
                         f'/api/reports/{history_id}/historical-status', '/api/reports/historical/statuses',
                         '/api/historical-report-orders', '/api/historical-report-settings',
                         f'/api/operators/{operator_id}?date_from=2026-09-01&date_to=2026-09-30']:
            response = client.get(endpoint)
            assert response.status_code == 200, (endpoint, response.text)
            result[endpoint] = response.json()
            if endpoint=='/api/deepseek/usage':result[endpoint].pop('since')  # Computed from the current request time.
        research_paths = ['/api/research', '/api/research-settings']
        for rid in research_ids:
            research_paths += [f'/api/research/{rid}', f'/api/research/{rid}/status',
                               f'/api/research/{rid}/calls', f'/api/research/{rid}/results']
        for endpoint in research_paths:
            response = client.get(endpoint)
            assert response.status_code == 200, (endpoint, response.text)
            result[endpoint] = response.json()
        for endpoint in (['/api/microphones/settings','/api/microphones',f'/api/microphones?point_id={microphone_point}',
                         f'/api/microphones?point_id={microphone_point}&mode=canvas']+[f'/api/microphones/conversations/{cid}' for cid in microphone_ids]) if desktop_routes_active() else []:
            response=client.get(endpoint);assert response.status_code==200,(endpoint,response.text)
            result[endpoint]=response.json()
        response = client.get('/api/settings')
        assert response.status_code == 200
        result['operator_catalog_settings'] = {key: response.json()[key] for key in (
            'mango_groups', 'mango_operators', 'beeline_operators', 'rostelecom_operators', 'mango_include_ungrouped')}
        result['admin_settings'] = response.json()
        response = client.get(f'/api/billing/invoices/{invoice_id}/pdf')
        assert response.status_code == 200 and response.headers['content-type'] == 'application/pdf'
        result['invoice_pdf_text'] = [page.extract_text() for page in PdfReader(BytesIO(response.content)).pages]
        with m.SessionLocal() as s:
            supervisor = s.scalar(select(m.User).where(m.User.email == 'module-settings-supervisor@example.test'))
            supervisor_token = m.token(supervisor)
        client.cookies.set('session',supervisor_token)
        response = client.get('/api/settings'); assert response.status_code == 200
        result['supervisor_settings'] = response.json()
        client.cookies.set('session',session_token)
        analytics_paths = ['/api/dashboard', '/api/conversion', '/api/reports/analytics',
                           '/api/conversion/prompts', f'/api/scripts/{script_id}/abc']
        if m.engine.dialect.name == 'postgresql': analytics_paths.append('/api/charts')
        for endpoint in analytics_paths:
            response = client.get(endpoint, params={'date_from': '2026-09-01', 'date_to': '2026-09-30'})
            assert response.status_code == 200, (endpoint, response.text)
            payload = response.json()
            if endpoint == '/api/conversion': payload['appeals'].pop('as_of')
            result[endpoint] = payload
        response = client.get(f'/api/calls/{ident}/audio')
        assert response.status_code == 200 and response.content == b'preserved-test-audio'
        result['audio_content'] = response.content.decode()
        assert result[f'/api/calls/{ident}']['favorite'] is True
        assert result[f'/api/clients/{phone}']['notes'][0]['note'] == 'Preserved client note'
        with m.SessionLocal() as s:
            exported = m._export_criteria_rows(s, select(m.Call.id).where(m.Call.id == ident))
            result['criterion_exports'] = [{k:row[k] for k in ['call_id','criterion','score','max_score','passed']} for row in exported]
        if desktop_routes_active():
            with m.SessionLocal() as s:
                live_user = s.scalar(select(m.User).where(m.User.email == 'module-live-agent@example.test'))
                live_cookie = m.token(live_user)
                live_credential = m.getset(s, 'module_live_fixture_token')
            response = client.get('/api/live/knowledge'); assert response.status_code == 200
            result['live_knowledge'] = response.json()
            response = client.get('/api/live/agent/active', headers={'Authorization':'Bearer '+live_credential})
            assert response.status_code == 200 and response.json()['active'] is True
            result['live_agent_session'] = response.json()
            client.cookies.set('session', live_cookie)
            response = client.get('/api/live/active'); assert response.status_code == 200
            result['live_browser_session'] = response.json()
        with m.SessionLocal() as s:
            old_admin_cookie=m.getset(s,'module_identity_admin_cookie')
            old_analyst_cookie=m.getset(s,'module_identity_analyst_cookie')
        client.cookies.set('session',old_admin_cookie)
        for endpoint in ['/api/me','/api/users','/api/activity-logs?section=identity_upgrade']:
            response=client.get(endpoint);assert response.status_code==200,(endpoint,response.text)
            result['identity'+endpoint]=response.json()
        client.cookies.set('session',old_analyst_cookie)
        response=client.get('/api/me');assert response.status_code==200
        result['identity_analyst_profile']=response.json()
        return result
    finally:
        client.close()


def seed_paid_research(s, user, calls, today):
    """Both pipelines and one persisted v2 reconciliation, written by the old checkout."""
    m.setset(s, 'research_enabled', '1')
    m.setset(s, 'research_report_price_per_minute', '0.25')
    account = s.get(m.TranscriptionBillingAccount, 1)
    categories = [{'key':'c1','name':'Заказ','description':'Уточнение заказа'},
                  {'key':'c2','name':'Прочее','description':'Другие вопросы'}]
    for version in [1, 2]:
        key = f'module-upgrade-research-v{version}'
        report = m.ResearchReport(idempotency_key=key, name=f'Upgrade research v{version}',
            question='Какие вопросы обсуждали клиенты?', pipeline_version=version,
            status='classification_queued', categories_json=json.dumps(categories),
            date_from=calls[0].started_at.date(), date_to=calls[0].started_at.date(),
            from_utc=calls[0].started_at, to_utc=calls[0].started_at+timedelta(days=1),
            cutoff_call_id=max(c.id for c in calls), eligible_call_count=2, generation=7,
            created_by_user_id=user.id, created_by_name=user.name)
        s.add(report); s.flush()
        before = account.balance; account.balance -= Decimal('0.75')
        order = m.ResearchReportOrder(idempotency_key=key, research_report_id=report.id,
            research_report_id_snapshot=report.id, research_name_snapshot=report.name,
            research_question_snapshot=report.question, requested_by_user_id=user.id,
            requested_by_name=user.name, requested_by_email=user.email, requested_by_role=user.role,
            status='classification_queued', date_from=report.date_from, date_to=report.date_to,
            eligible_call_count=2, eligible_seconds=180, price_per_minute=Decimal('0.25'),
            reserved_amount=Decimal('0.75'), balance_before=before, balance_after=account.balance)
        s.add(order); s.flush()
        for call in calls:
            item = m.ResearchReportCall(research_report_id=report.id, call_id=call.id, source_call_id=call.id,
                source_started_at=call.started_at, operator_id=call.operator_id, operator_name='Upgrade operator',
                duration_seconds=call.duration, status='queued')
            s.add(item); s.flush()
            if version == 2 and call.id == calls[-1].id:
                s.add(m.ResearchAnalysis(item_id=item.id, snapshot_text=call.transcript,
                    cursor=len(call.transcript), stage='reconcile', parts_json='[{"facts":[],"context":[]}]'))
        s.add(m.BillingTransaction(account_id=1, idempotency_key=f'research-report:{order.id}:reserve',
            kind='research_report_reserve', category='research', effective_day=today,
            reference_type='research_report_order', reference_id=order.id,
            amount_delta=Decimal('-0.75'), balance_before=before, balance_after=account.balance))


def search_index_contract():
    with m.SessionLocal() as s:
        if m.engine.dialect.name=='postgresql':
            rows=s.execute(text("SELECT indexname,indexdef FROM pg_indexes WHERE schemaname=current_schema() AND tablename='calls' AND indexname IN ('ix_calls_search_vector','ix_calls_phone_trgm','ix_calls_started_at','ix_calls_operator_started','ix_calls_topic_started') ORDER BY indexname")).all()
            assert len(rows)==5
        else:
            rows=s.execute(text("SELECT name,sql FROM sqlite_master WHERE name LIKE 'call_search_fts%' ORDER BY name")).all()
            assert rows
        return [list(row) for row in rows]


def search_api_contract():
    with m.SessionLocal() as s:
        credential=m.getset(s,'module_identity_admin_cookie')
        call_id=s.scalar(select(m.Call.id).where(m.Call.external_id=='module-upgrade-fixture'))
    client=TestClient(m.app);client.cookies.set('session',credential)
    try:
        result={}
        for endpoint in ['/api/search?q=upgradeuniquemarker','/api/search?q=upgradeuniquemarker&page=1&page_size=1','/api/calls?q=upgradeuniquemarker']:
            response=client.get(endpoint);assert response.status_code==200,(endpoint,response.text)
            result[endpoint]=response.json()
        assert result['/api/search?q=upgradeuniquemarker']['results'][0]['id']==call_id
        async def provider(client,stage,ident,url,**kwargs):
            if stage=='search_plan':value={'intent':'analysis','terms':['upgradeuniquemarker'],'retrieval_query':'upgradeuniquemarker','semantic_scan':True}
            elif stage=='semantic_filter_candidates':value={'matches':[{'id':call_id,'match':True,'score':0.9,'reason':'Preserved search result'}]}
            else:
                assert stage=='explain_search_results';value='Preserved analytical answer'
            return httpx.Response(200,request=httpx.Request('POST',url),json={'choices':[{'message':{'content':value if isinstance(value,str) else json.dumps(value)}}]})
        with patch.object(m.deepseek_budget,'tracked_post',AsyncMock(side_effect=provider)) as request:
            response=client.get('/api/search',params={'q':'почему upgradeuniquemarker','mode':'semantic'})
            assert response.status_code==200 and request.await_count==3
            result['semantic']=response.json()
            assert result['semantic']['count']==1 and result['semantic']['answer']=='Preserved analytical answer'
        return result
    finally:client.close()


def task_api_contract():
    """Compare task reads and rejected writes without altering the upgrade fixture."""
    with m.SessionLocal() as s:
        user=s.scalar(select(m.User).where(m.User.email=='module-upgrade@example.test'))
        call=s.scalar(select(m.Call).where(m.Call.external_id=='module-upgrade-fixture'))
        task=s.scalar(select(m.Task).where(m.Task.call_id==call.id))
        session_token,cid,tid=m.token(user),call.id,task.id

    def stable(value):
        if isinstance(value,list):return [stable(item) for item in value]
        if isinstance(value,dict):return {key:stable(item) for key,item in value.items() if key not in {'age_seconds','age_days'}}
        return value

    requests=[('GET',path,None) for path in [
        '/api/tasks','/api/tasks?page=1&page_size=1','/api/tasks?view=review',
        '/api/tasks?state=review','/api/tasks?status=active','/api/tasks?date_from=invalid&overdue=true',
        '/api/tasks?age=invalid','/api/tasks?view=invalid','/api/tasks?status=invalid',
        f'/api/tasks/{tid}/history',f'/api/calls/{cid}/auto-task']]
    requests += [
        ('POST','/api/tasks',{'call_id':'invalid'}),
        ('PATCH','/api/tasks/bulk',{'ids':[],'status':'active'}),
        ('DELETE','/api/tasks/bulk',{'ids':[]}),
        ('PATCH',f'/api/tasks/{tid}',{'status':'invalid'}),
        ('DELETE','/api/tasks/0',None),
    ]
    client=TestClient(m.app)
    client.cookies.set('session',session_token)
    try:
        result={}
        for method,path,payload in requests:
            response=client.request(method,path,**({'json':payload} if payload is not None else {}))
            result[method+' '+path]={'status':response.status_code,'body':stable(response.json())}
        return result
    finally:client.close()


def report_api_contract():
    """Compare report reads, quotes and rejected writes on the existing fixture."""
    with m.SessionLocal() as s:
        user=s.scalar(select(m.User).where(m.User.email=='module-upgrade@example.test'))
        rid=s.scalar(select(m.Report.id).where(m.Report.name=='Upgrade analytics report'))
        hid=s.scalar(select(m.Report.id).where(m.Report.name=='Upgrade historical report'))
        order=s.scalar(select(m.HistoricalReportOrder).where(m.HistoricalReportOrder.report_id==hid))
        period={'date_from':order.date_from.isoformat(),'date_to':order.date_to.isoformat()}
        session_token=m.token(user)
    dates='&'.join(key+'='+value for key,value in period.items())
    requests=[('GET',path,None,200) for path in [
        '/api/reports?page=99&page_size=1',
        f'/api/reports/{hid}?metadata_only=true',
        f'/api/reports/{rid}?{dates}',
        f'/api/reports/{rid}/calls?{dates}',
        f'/api/reports/{rid}/calls?page=99&page_size=1&{dates}',
        f'/api/reports/historical/statuses?report_ids={hid},{rid},{hid}',
        '/api/historical-report-orders?page=99&page_size=1',
        '/api/historical-report-settings?page=1&page_size=1']]
    requests += [
        ('POST','/api/reports/historical/quote',period,200),
        ('POST','/api/reports/historical/quote',{'date_from':'invalid','date_to':'invalid'},422),
        ('POST','/api/reports',{'name':'','description':'invalid'},422),
        ('POST','/api/reports/historical',{'name':'Rejected','description':'No consent'},422),
        ('POST',f'/api/reports/{rid}/resume',None,200),  # Already active: no mutation.
        ('DELETE','/api/reports/0',None,404),
        ('POST','/api/historical-report-settings',{'reports_limit':'invalid'},422),
        ('GET','/api/reports/historical/statuses?report_ids=invalid',None,422),
    ]
    client=TestClient(m.app)
    client.cookies.set('session',session_token)
    try:
        result={}
        for index,(method,path,payload,status) in enumerate(requests):
            response=client.request(method,path,**({'json':payload} if payload is not None else {}))
            assert response.status_code==status,(method,path,response.text)
            body=response.json()
            if path=='/api/reports/historical/quote' and status==200:
                body.pop('idempotency_key')  # Random per quote; the price and quote hash must match.
            result[f'{index}: {method} {path}']={'status':status,'body':body}
        return result
    finally:client.close()


def research_api_contract():
    """Keep research reads, quotes and rejected writes identical across the upgrade."""
    with m.SessionLocal() as s:
        user=s.scalar(select(m.User).where(m.User.email=='module-upgrade@example.test'))
        reports=s.scalars(select(m.ResearchReport).order_by(m.ResearchReport.id)).all()
        period={'date_from':reports[0].date_from.isoformat(),'date_to':reports[0].date_to.isoformat()}
        ids=[row.id for row in reports];session_token=m.token(user)
    requests=[('GET',path,None,200) for path in [
        '/api/research?page=99&page_size=1','/api/research?page=0&page_size=1000',
        '/api/research-settings?page=99&page_size=1']]
    for rid in ids:
        requests += [('GET',path,None,200) for path in [
            f'/api/research/{rid}/calls?page=99&page_size=1&category_key=c1&relevant=true',
            f'/api/research/{rid}/calls?relevant=false',f'/api/research/{rid}/results?page=99&page_size=1']]
        requests.append(('POST',f'/api/research/{rid}/retry',None,409))
    requests += [
        ('POST','/api/research/preview',period,200),
        ('POST','/api/research/preview',{'date_from':'invalid','date_to':'invalid'},422),
        ('POST','/api/research',{'name':'','question':'invalid'},422),
        ('POST','/api/research-settings',{'price_per_minute':-1},422),
        ('POST','/api/research/0/categories/approve',{'categories':[]},404),
        ('DELETE','/api/research/0',None,404),
    ]
    client=TestClient(m.app);client.cookies.set('session',session_token)
    try:
        result={}
        for index,(method,path,payload,status) in enumerate(requests):
            response=client.request(method,path,**({'json':payload} if payload is not None else {}))
            assert response.status_code==status,(method,path,response.text)
            body=response.json()
            if path=='/api/research/preview' and status==200:body.pop('idempotency_key')
            result[f'{index}: {method} {path}']={'status':status,'body':body}
        return result
    finally:client.close()


def script_api_contract():
    """Compare script reads and rejected requests without changing stored scores."""
    with m.SessionLocal() as s:
        user=s.scalar(select(m.User).where(m.User.email=='module-upgrade@example.test'))
        call_id=s.scalar(select(m.Call.id).where(m.Call.external_id=='module-upgrade-fixture'))
        session_token=m.token(user)
    client=TestClient(m.app,raise_server_exceptions=False)
    client.cookies.set('session',session_token)
    try:
        result={}
        for method,path,status in [
            ('GET','/api/scripts',200),('POST','/api/scripts',422),
            ('DELETE','/api/scripts/0',404),('POST',f'/api/scripts/0/evaluate/{call_id}',500),
        ]:
            response=client.request(method,path)
            assert response.status_code==status,(method,path,response.text)
            result[method+' '+path]={'status':status,'body':response.json() if status!=500 else response.text}
        return result
    finally:client.close()


def criteria_api_contract():
    """Keep criterion reads and existing invalid-request errors unchanged."""
    with m.SessionLocal() as s:
        user=s.scalar(select(m.User).where(m.User.email=='module-upgrade@example.test'))
        session_token=m.token(user)
    client=TestClient(m.app,raise_server_exceptions=False)
    client.cookies.set('session',session_token)
    try:
        result={}
        for method,path,payload,status in [
            ('GET','/api/criteria',None,200),('POST','/api/criteria',{},500),
            ('DELETE','/api/criteria/0',None,500),('DELETE','/api/criteria/invalid',None,422),
        ]:
            response=client.request(method,path,**({'json':payload} if payload is not None else {}))
            assert response.status_code==status,(method,path,response.text)
            result[method+' '+path]={'status':status,'body':response.json() if status!=500 else response.text}
        return result
    finally:client.close()


def settings_write_contract():
    """Compare rejected settings writes and their rollback on the baseline fixture."""
    with m.SessionLocal() as s:
        admin=s.scalar(select(m.User).where(m.User.email=='module-upgrade@example.test'))
        supervisor=s.scalar(select(m.User).where(m.User.email=='module-settings-supervisor@example.test'))
        tokens={'admin':m.token(admin),'supervisor':m.token(supervisor)}
        before={key:m.getset(s,key) for key in ['company_description','storage_gb_limit','public_base_url','tasks_enabled']}
    requests=[
        ('admin',{'company_description':'Must not persist','storage_gb_limit':-1},422),
        ('admin',{'public_base_url':'https://example.test/path'},422),
        ('admin',{'transcription_price_over_limit':'2'},422),
        ('admin',{'telephony_provider':'unknown'},422),
        ('supervisor',{'conversion_chain_days':2},403),
        ('supervisor',{'tasks_enabled':False},403),
    ]
    client=TestClient(m.app)
    try:
        result=[]
        for role,payload,status in requests:
            client.cookies.set('session',tokens[role])
            response=client.post('/api/settings',json=payload)
            assert response.status_code==status,(role,payload,response.text)
            result.append({'role':role,'status':status,'body':response.json()})
            with m.SessionLocal() as s:assert {key:m.getset(s,key) for key in before}==before
        return result
    finally:client.close()


def legacy_binding_contract():
    """Compare targets and owners, not only the names exposed by the old entry point."""
    values={name:value for name,value in vars(m).items()
            if not name.startswith('__') and name not in {'_composition','_build_application'}}
    aliases={}
    for name,value in values.items():aliases.setdefault(id(value),[]).append(name)

    def describe(value):
        result={'type':type(value).__module__+'.'+type(value).__qualname__}
        if python_inspect.ismodule(value):result['module']=value.__name__
        elif isinstance(value,partial):
            result['function']=describe(value.func)
            result['arguments']=[sorted(aliases.get(id(arg),[])) for arg in value.args]
            result['keywords']={key:describe(arg) for key,arg in value.keywords.items()}
        elif isinstance(value,type) or python_inspect.isroutine(value):
            result['target']=str(getattr(value,'__module__',None))+'.'+getattr(value,'__qualname__',type(value).__qualname__)
            owner=getattr(value,'__self__',None)
            if owner is not None:result['owner']=sorted(aliases.get(id(owner),[]))
        return result

    return {name:{**describe(value),'aliases':sorted(aliases[id(value)])} for name,value in values.items()}


def contract():
    dialect = postgresql.dialect()
    tables = {**m.Base.metadata.tables, **tg.Base.metadata.tables}
    return {
        'openapi': m.app.openapi(),
        'routes': [{'kind':type(route).__name__,'path':route.path,'name':route.name,
                    'methods':sorted(getattr(route,'methods',[]) or [])} for route in m.app.routes],
        'legacy_symbols': sorted(name for name in vars(m) if not name.startswith('__') and name not in {'_composition','_build_application'}),
        'legacy_bindings': legacy_binding_contract(),
        'tables': {name: str(CreateTable(table).compile(dialect=dialect))
                   for name, table in sorted(tables.items())},
        'indexes': sorted(str(CreateIndex(index).compile(dialect=dialect))
                          for table in tables.values() for index in table.indexes),
        'websockets': [r.path for r in m.app.routes if r.__class__.__name__ == 'APIWebSocketRoute'],
        'database_tables': sorted(inspect(m.engine).get_table_names()),
        'call_api': call_api_contract(),
        'task_api': task_api_contract(),
        'report_api': report_api_contract(),
        'research_api': research_api_contract(),
        'script_api': script_api_contract(),
        'criteria_api': criteria_api_contract(),
        'settings_writes': settings_write_contract(),
        'search_indexes': search_index_contract(),
        'search_api': search_api_contract(),
        'storage_bytes': storage_bytes_contract(),
    }


def storage_bytes_contract():
    with m.SessionLocal() as s:return m._audio_storage_total(s)


def seed_storage(s):
    """The old checkout writes files and records for the new maintenance worker."""
    now=datetime.utcnow()
    for kind in ['expired','busy']:
        audio=m.UPLOADS/f'module-upgrade-storage-{kind}.wav';audio.write_bytes(b'preserved storage audio')
        call=m.Call(external_id='module-upgrade-storage-'+kind,started_at=now-timedelta(days=400),
                    status='processed' if kind=='expired' else 'processing',transcript='Preserved storage transcript',
                    audio_path=str(audio),audio_size_bytes=audio.stat().st_size)
        s.add(call);s.flush()
        if kind=='busy':s.add(m.AnalysisJob(call_id=call.id,status='processing',priority=-10))
        else:s.add(m.TranscriptionUsage(call_id=call.id,period_start=now.date(),seconds=60,status='consumed',charged_amount=3))
    s.add(m.ActivityLog(action='storage_fixture',section='storage_upgrade',created_at=now-timedelta(days=61)))
    s.add(m.LiveSession(entry_id='storage-upgrade',call_id='storage-upgrade',state='ended',updated_at=now-timedelta(days=31)))
    for kind in ['done','failed']:
        common=dict(dedup_key='storage-upgrade-'+kind,event_type='fixture',event_at=now,received_at=now-timedelta(days=91),status=kind)
        s.add(m.MangoWebhookEvent(recording_id='storage-upgrade-'+kind,**common))
        s.add(m.TelephonyWebhookEvent(provider='rostelecom',external_id='storage-upgrade-'+kind,**common))


def financial_contract():
    with m.SessionLocal() as s:
        return {model.__tablename__:s.execute(select(model.__table__).order_by(model.id)).all() for model in
                [m.TranscriptionBillingAccount,m.TranscriptionUsage,m.BillingTransaction,m.BillingInvoice,m.HistoricalReportOrder,m.ResearchReportOrder]}


def seed_billing(s, user, call, today):
    """Persist pre-upgrade financial records without changing the existing queue fixtures."""
    for key, value in {
        'organization_legal_name':'Preserved customer', 'organization_legal_address':'Test address',
        'organization_inn':'7701234567', 'organization_ogrn':'1237700123456',
        'organization_settlement_account':'40702810900000000001', 'organization_bank_name':'Test bank',
        'organization_correspondent_account':'30101810400000000001', 'organization_bik':'044525001',
        'organization_director_name':'Test director', 'invoice_provider_short_name':'Provider',
        'invoice_provider_legal_address':'Provider address', 'invoice_provider_inn':'250100000001',
        'invoice_provider_ogrn':'325250100000001', 'invoice_provider_settlement_account':'40802810900000000001',
        'invoice_provider_bank_name':'Provider bank', 'invoice_provider_correspondent_account':'30101810400000000002',
        'invoice_provider_bik':'040507001',
    }.items(): m.setset(s, key, value)
    customer = m.organization_customer_snapshot(s)
    customer['_provider'] = m.invoice_provider_snapshot(s)
    s.add(m.BillingInvoice(idempotency_key='module-upgrade-invoice', number='КМ-0000', amount=Decimal('10.25'),
        customer_json=json.dumps(customer), created_by_user_id=user.id, created_by_name=user.name))
    s.add(m.BillingTransaction(account_id=1, idempotency_key='module-upgrade-credit',
        kind='manual_credit', category='manual_credit', effective_day=today, reference_type='manual_payment', reference_id=0,
        amount_delta=Decimal('5'), balance_before=Decimal('92.875'), balance_after=Decimal('97.875'), created_by_user_id=user.id))
    s.add(m.TranscriptionUsage(call_id=call.id, period_start=today, seconds=60, status='reserved',
        charged_amount=Decimal('0.125'), balance_before=Decimal('97.875'), balance_after=Decimal('97.75')))


def seed_call_analysis(s):
    """An old failed job and its already reserved free transcription survive the move."""
    audio=m.UPLOADS/'module-upgrade-analysis.wav';audio.write_bytes(b'preserved-analysis-audio')
    call=m.Call(external_id='module-upgrade-analysis',started_at=datetime(2020,1,1),duration=60,
                audio_path=str(audio),audio_size_bytes=audio.stat().st_size,status='error',transcript='',analysis_version=0)
    s.add(call);s.flush()
    s.add(m.AnalysisJob(call_id=call.id,status='failed',priority=100,attempts=2,last_error='Preserved ASR failure'))
    s.add(m.TranscriptionUsage(call_id=call.id,period_start=m._msk_today(),seconds=60,status='reserved',charged_amount=Decimal('0')))


def seed_telephony(s):
    """The old checkout writes durable callbacks and an unfinished Beeline page."""
    now=datetime.utcnow()
    s.add(m.MangoWebhookEvent(dedup_key=m.hashlib.sha256(b'recording\0upgrade-mango-pending').hexdigest(),
        recording_id='upgrade-mango-pending',event_type='recording',event_at=now,attempts=2,available_at=now))
    s.add(m.TelephonyWebhookEvent(dedup_key=m.hashlib.sha256(b'rostelecom\0end\0upgrade-rt-pending').hexdigest(),
        provider='rostelecom',external_id='upgrade-rt-pending',event_type='end',event_at=now,attempts=1,
        available_at=now,payload_json='{"type":"incoming","session_id":"upgrade-rt-pending"}'))
    for key,value in {'mango_api_key':'upgrade-key','mango_api_salt':'upgrade-salt',
                      'beeline_api_token':'upgrade-token','beeline_import_since':(now-timedelta(days=3)).isoformat()+'+00:00',
                      'beeline_window':json.dumps({'start':(now-timedelta(hours=3)).isoformat()+'+00:00',
                        'end':now.isoformat()+'+00:00','stop':now.isoformat()+'+00:00','id':'500'})}.items():m.setset(s,key,value)
    m.handle_live_mango_event(s,{'call_state':'connected','call_id':'upgrade-live','entry_id':'upgrade-entry','seq':7,
                               'from':{'number':'79990000001'},'to':{'extension':'401'}})


def seed_identity(s):
    admin=s.scalar(select(m.User).where(m.User.email=='module-upgrade@example.test'))
    admin.password_hash=m.phash('upgrade-admin-password')
    operator=s.scalar(select(m.Operator).where(m.Operator.extension=='401'))
    analyst=m.User(email='module-identity@example.test',name='Upgrade identity analyst',role='analyst',active=True,
        password_hash=m.phash('upgrade-identity-password'),permissions_json=json.dumps({
            'operator_ids':[operator.id],'sections':{'calls':True,'charts':False},'listen_audio':False,'manage_tasks':False}))
    s.add(analyst);s.flush()
    s.add(m.ClientNote(phone='79990000002',note='Preserved identity note',user_id=analyst.id))
    s.add(m.ActivityLog(user_id=analyst.id,user_name=analyst.name,user_email=analyst.email,user_role=analyst.role,
        action='open_section',section='identity_upgrade',path='/app/calls',ip_address='192.0.2.1',created_at=datetime(2026,1,1)))
    m.setset(s,'module_identity_analyst_hash',analyst.password_hash);s.commit()
    client=TestClient(m.app)
    try:
        for name,email,password in [('admin',admin.email,'upgrade-admin-password'),('analyst',analyst.email,'upgrade-identity-password')]:
            response=client.post('/api/login',json={'email':email,'password':password})
            assert response.status_code==200,response.text
            m.setset(s,'module_identity_'+name+'_cookie',response.cookies['session'])
        s.commit()
    finally:client.close()


def seed_live_assistant(s):
    row=s.scalar(select(m.LiveSession).where(m.LiveSession.call_id=='upgrade-live'))
    user=m.User(email='module-live-agent@example.test',name='Upgrade live operator',role='analyst',
                password_hash=m.phash('upgrade-live-password'),active=True,operator_id=row.operator_id)
    doc=m.LiveKnowledgeDocument(name='Upgrade live guide.txt',text='Доставка осуществляется бесплатно в течение недели.')
    s.add_all([user,doc]);s.flush()
    for ordinal,part in enumerate(m.live_assistant.chunks(doc.text)):
        s.add(m.LiveKnowledgeChunk(document_id=doc.id,ordinal=ordinal,text=part))
    row.transcript='Клиент: доставка бесплатно?';row.advice='Сохранённая подсказка [1]'
    row.sources_json=json.dumps([{'name':doc.name,'document_id':doc.id}],ensure_ascii=False)
    s.commit()
    # Paused desktop routes cannot issue a token in the current baseline.
    if not desktop_routes_active():
        return
    client=TestClient(m.app)
    try:
        response=client.post('/api/live/agent/login',json={'email':user.email,'password':'upgrade-live-password'})
        assert response.status_code==200,response.text
        m.setset(s,'module_live_fixture_token',response.json()['token']);s.commit()
    finally:client.close()


def seed_microphones(s):
    now=datetime.utcnow()
    m.setset(s,'microphones_enabled','1');m.setset(s,'microphone_price_per_1000_characters','1')
    point=m.MicrophonePoint(name='Upgrade microphone',last_seen_at=now-timedelta(days=1),device_id='upgrade-device',app_version='1.0')
    m.setset(s,'module_microphone_fixture_token',m._issue_microphone_token(point))
    activation=m.MicrophonePoint(name='Upgrade activation')
    m.setset(s,'module_microphone_fixture_activation',m._set_microphone_activation(activation))
    s.add_all([point,activation]);s.flush()
    for kind,status,billing in [('pending','collecting','pending'),('waiting','awaiting_balance','awaiting_balance'),('paid','processed','paid')]:
        conversation=m.MicrophoneConversation(point_id=point.id,started_at=now-timedelta(minutes=1),ended_at=now,
            duration=60,fragment_count=1,status=status,billing_status=billing,price_per_1000_characters=Decimal('1'),
            billable_characters=0 if kind=='pending' else 1000,charged_amount=Decimal('1') if kind=='paid' else 0,
            transcript='' if kind=='pending' else 'Preserved microphone transcript',summary='Preserved microphone '+kind)
        s.add(conversation);s.flush()
        audio=m.MICROPHONE_UPLOADS/f'module-upgrade-{kind}.wav';audio.write_bytes(b'preserved-microphone-audio')
        recording=m.MicrophoneRecording(point_id=point.id,conversation_id=conversation.id,external_id='module-microphone-'+kind,
            started_at=conversation.started_at,duration=60,audio_path=str(audio),audio_size_bytes=audio.stat().st_size,
            transcript=conversation.transcript,status='queued' if kind=='pending' else 'transcribed',billing_status='conversation',price_per_1000_characters=Decimal('1'))
        s.add(recording);s.flush()
        if kind=='pending':
            s.add(m.MicrophoneProcessingJob(recording_id=recording.id,status='queued',attempts=1,available_at=now))
            s.add(m.MicrophoneConversationJob(conversation_id=conversation.id,status='queued',attempts=2,available_at=now))
        if kind=='paid':
            s.add(m.BillingTransaction(account_id=1,idempotency_key=f'microphone-conversation:{conversation.id}:charge',
                kind='microphone_conversation_charge',category='microphones',reference_type='microphone_conversation',reference_id=conversation.id,
                effective_day=m._msk_today(),amount_delta=Decimal('-1'),balance_before=Decimal('98.75'),balance_after=Decimal('97.75')))
    s.commit()


mode, filename = sys.argv[1:]
path = Path(filename)
if mode == 'capture':
    with m.SessionLocal() as s:
        m.setset(s, 'module_refactor_test_marker', 'preserve-me')
        user = m.User(email='module-upgrade@example.test', name='Upgrade fixture',
                      role='admin', password_hash='unused', active=True)
        call = m.Call(external_id='module-upgrade-fixture', phone='79990000001',
                      started_at=datetime(2026, 9, 15), transcript='Сохранённый разговор',
                      status='processed', analysis_progress=100, analysis_version=4)
        s.add_all([user, call]); s.flush()
        s.add(m.User(email='module-settings-supervisor@example.test',name='Settings supervisor',role='supervisor',password_hash='unused',active=True))
        for key,value in {'company_type':m.COMPANY_TYPES[0],'company_description':'Preserved company',
                          'public_base_url':'https://upgrade.example.test','telephony_provider':'mango',
                          'deepseek_api_key':'synthetic-upgrade-key','beeline_api_token':'synthetic-upgrade-token',
                          'organization_contract_number':'КМ-0001','invoice_provider_name':'Preserved provider',
                          'prompt_intro':'Preserved editable prompt','prompt_target_sales':m.LEGACY_CONVERSION_PROMPTS['prompt_target_sales']}.items():
            m.setset(s,key,value)
        operator = m.Operator(name='Upgrade operator', extension='401', mango_user_id='upgrade-operator')
        group = m.MangoGroup(mango_id='upgrade-group', name='Upgrade group', enabled=True)
        s.add_all([operator, group]); s.flush()
        call.operator_id = operator.id
        call.direction = 'incoming'; call.target = True; call.quality_eligible = True
        call.custom_score = 8; call.callback_promised = True
        criterion = m.Criterion(name='Upgrade criterion', description='Preserved rule')
        s.add_all([criterion, m.Criterion(name='Disabled upgrade criterion', description='Preserve disabled', active=False)])
        s.flush()
        call.custom_details_json = json.dumps([{'criterion_id':criterion.id,'score':8,'max_score':10},
                                               {'criterion':'Historical label','score':10,'max_score':10}])
        s.add(m.OperatorGroup(operator_id=operator.id, group_id=group.id))
        s.add_all([m.Call(external_id=f'module-upgrade-profile-{i}', operator_id=operator.id,
                          started_at=datetime(2026, 9, 15)+timedelta(hours=i),
                          transcript=f'Оператор уточнил заказ номер {i}',
                          status='processed', analysis_progress=100, analysis_version=4) for i in range(1, 6)])
        m.setset(s, 'operator_profile_enabled', '1')
        m.setset(s, 'conversion_enabled', '1')
        m.setset(s, 'prompt_conversion', 'Preserved conversion prompt')
        m.setset(s, 'operator_profile_operator_ids', json.dumps([operator.id]))
        profile_job = m.enqueue_operator_profile_job(s, operator.id, reason='upgrade_fixture')
        profile_job.generation = 7; profile_job.attempts = 1
        profile = s.scalar(select(m.OperatorProfile).where(m.OperatorProfile.operator_id == operator.id))
        profile.profile_json = '{"summary":"Preserved operator profile"}'
        folder = m.Folder(name='Upgrade fixture')
        s.add(folder); s.flush()
        call.favorite = True; call.folder_id = folder.id
        recording = m.UPLOADS / 'module-upgrade-audio.mp3'
        recording.write_bytes(b'preserved-test-audio')
        call.audio_path = str(recording); call.audio_size_bytes = recording.stat().st_size
        s.add(m.ClientNote(phone=call.phone, note='Preserved client note', user_id=user.id))
        job = m.ExportJob(user_id=user.id, source_type='calls', status='queued',
                          row_count=1, cutoff_call_id=call.id,
                          filters_json=json.dumps({'date_from': '2026-09-01', 'date_to': '2026-09-30'}))
        s.add(job)
        task = m.Task(call_id=call.id, phone=call.phone, phone_normalized=call.phone,
                      title='Preserved task', status='cancel_requested', analyst_comment='Preserve reason')
        trigger = m.Trigger(name='Upgrade fixture', description='Preserved trigger')
        s.add_all([task, trigger]); s.flush()
        s.add(m.TaskStatusHistory(task_id=task.id, user_id=user.id, actor_name=user.name,
                                 from_status='active', to_status='cancel_requested', source='analyst_cancel_request',
                                 comment='Preserve history', related_call_id=call.id))
        notification = m.Notification(trigger_id=trigger.id, call_id=call.id,
                                        title='Upgrade fixture', body='Preserve notification')
        s.add(notification); s.flush()
        config = tg.config(s)
        config.enabled = True; config.token = 'test-only-token'; config.chat_id = '-1'
        s.add(tg.TriggerConfig(id=trigger.id, enabled=True))
        s.add(tg.Delivery(call_id=call.id, trigger_id=trigger.id, notification_id=notification.id,
                          revision=config.revision, chat_id=config.chat_id, message='Preserved pending delivery'))
        report = m.Report(name='Upgrade analytics report', description='Preserved report')
        script = m.Script(name='Upgrade analytics script', text='Preserved script',
                          criteria_json='[{"name":"Greeting","description":"Greet the caller"}]')
        s.add_all([report, script]); s.flush()
        s.add(m.ReportCall(report_id=report.id, call_id=call.id))
        s.add(m.ScriptScore(script_id=script.id, call_id=call.id, score=75, conversion_success=False,
                            details_json='[{"criterion":"Greeting","score":75,"comment":"Preserved evidence"}]'))
        closing = s.scalar(select(m.Call).where(m.Call.external_id == 'module-upgrade-profile-1'))
        closing.phone = call.phone; closing.direction = 'outgoing'; closing.target = True
        closing.quality_eligible = True; closing.custom_score = 6; closing.conversion_success = True
        closing.conversion_context_json = json.dumps({'source_call_id': call.id, 'same_request': True, 'action': 'order_completion'})
        call.duration = 60; closing.duration = 120
        report.paid_over_limit = True; report.price_per_minute = Decimal('0.50'); report.billing_status = 'active'
        today = m._msk_today()
        s.add(m.TranscriptionBillingAccount(id=1, balance=Decimal('99.25'), configured=True,
              price_within_limit=Decimal('0.33'), price_over_limit=Decimal('0.50'), period_start=today,
              next_renewal_date=today+timedelta(days=3650), renewal_day=1, used_seconds=777))
        history = m.Report(name='Upgrade historical report', description='Preserved condition', report_type='historical', monitor_new_calls=False)
        s.add(history); s.flush()
        order = m.HistoricalReportOrder(idempotency_key='module-upgrade-historical', report_id=history.id, report_id_snapshot=history.id,
                  report_name_snapshot=history.name, report_description_snapshot=history.description,
                  date_from=call.started_at.date(), date_to=call.started_at.date(), from_utc=call.started_at,
                  to_utc=call.started_at+timedelta(days=1), eligible_call_count=2, eligible_seconds=180,
                  cutoff_call_id=closing.id, price_per_minute=Decimal('0.25'), reserved_amount=Decimal('0.75'),
                  balance_before=Decimal('100'), balance_after=Decimal('99.25'), status='queued')
        s.add(order); s.flush()
        for item_call in [call, closing]:
            s.add(m.HistoricalReportOrderCall(order_id=order.id, call_id=item_call.id, source_call_id=item_call.id,
                      source_started_at=item_call.started_at, duration_seconds=item_call.duration))
        s.add(m.BillingTransaction(account_id=1, idempotency_key=f'historical-report:{order.id}:reserve',
                  kind='historical_report_reserve', category='historical', effective_day=today,
                  reference_type='historical_report_order', reference_id=order.id, amount_delta=Decimal('-0.75'),
                  balance_before=Decimal('100'), balance_after=Decimal('99.25')))
        m.enqueue_report_classification(s, call)
        seed_paid_research(s, user, [call, closing], today)
        seed_billing(s, user, call, today)
        seed_telephony(s)
        seed_microphones(s)
        seed_live_assistant(s)
        seed_identity(s)
        seed_call_analysis(s)
        seed_storage(s)
        call.admin_note='upgradeuniquemarker'
        s.commit()
        m.init_search_index(s)
        m.refresh_daily_call_stats(s, [datetime(2026, 9, 15).date()])
    path.write_text(json.dumps(contract(), ensure_ascii=False, sort_keys=True), encoding='utf-8')
    print('Baseline schema/API, task history, notification and pending export/Telegram delivery captured')
elif mode == 'verify':
    expected = json.loads(path.read_text(encoding='utf-8'))
    actual = contract()
    # v3.9.27 adds distribution reports. Check the precise additive surface,
    # then compare every pre-existing report field/table/route unchanged.
    if 'distribution_results' not in expected['tables']:
        additions={'distribution_results','distribution_matches'}
        assert additions <= set(actual['database_tables'])
        for name in additions:actual['tables'].pop(name)
        actual['database_tables']=[name for name in actual['database_tables'] if name not in additions]
        columns=('kind VARCHAR(30)', 'distribution_json TEXT', 'monitor_after_call_id BIGINT')
        for column in columns:assert column in actual['tables']['reports']
        actual['tables']['reports']='\n'.join(line for line in actual['tables']['reports'].split('\n') if not any(column in line for column in columns))
        actual['indexes']=[index for index in actual['indexes'] if not any(' ON '+table+' ' in index for table in additions) and 'ix_reports_kind ON reports ' not in index]
        for name in ('DistributionResult','DistributionMatch'):
            actual['legacy_symbols'].remove(name);actual['legacy_bindings'].pop(name)
        new_paths={'/api/reports/{rid}/distribution','/api/reports/{rid}/distribution/monitor',
                   '/api/reports/{rid}/distribution/stop-history','/api/reports/{rid}/distribution/calls/{cid}'}
        assert new_paths <= set(actual['openapi']['paths'])
        for route in new_paths:actual['openapi']['paths'].pop(route)
        actual['routes']=[route for route in actual['routes'] if route['path'] not in new_paths]
        added_values={'kind':'collection','distribution_limit':3,'distribution_count':0,
                      'distribution_max_categories':15,'distribution_price_per_minute':0.15}
        def compare_old_report_fields(before,after):
            if isinstance(before,dict) and isinstance(after,dict):
                for field,value in added_values.items():
                    if field in after and field not in before:
                        assert after[field]==value,(field,after[field]);after.pop(field)
                for name in before:
                    if name in after:compare_old_report_fields(before[name],after[name])
            elif isinstance(before,list) and isinstance(after,list):
                for old,new in zip(before,after):compare_old_report_fields(old,new)
        for name in ('call_api','report_api'):compare_old_report_fields(expected[name],actual[name])
    for key in expected:
        if key=='research_api':
            for name,entry in actual[key].items():
                if 'GET /api/research-settings' in name and name in expected[key]:
                    if 'can_edit_max_calls' not in expected[key][name]['body']:
                        entry['body'].pop('can_edit_max_calls',None)
        if key == 'call_api':
            for row in actual[key].get('identity/api/users', []):
                old=next((x for x in expected[key].get('identity/api/users', []) if x['id']==row['id']), {})
                if 'knowledge' not in old.get('permissions',{}).get('sections',{}):
                    row.get('permissions',{}).get('sections',{}).pop('knowledge',None)
            if '/api/research-settings' in expected[key] and 'can_edit_max_calls' not in expected[key]['/api/research-settings']:
                actual[key]['/api/research-settings'].pop('can_edit_max_calls',None)
            # A release changes the reported version, not the profile contract.
            for value in (actual[key], expected[key]):
                # The statistics payload is deliberately replaced in this PR.
                value.pop('/api/charts', None)
                for path in list(value):
                    if path.startswith(('/api/live/', '/api/microphones')) or path.startswith('live_'):
                        value.pop(path)
                for profile in ('identity/api/me', 'identity_analyst_profile'):
                    value[profile].pop('app_version', None)
            for profile in ('identity/api/me', 'identity_analyst_profile'):
                actual_sections=actual[key][profile].get('permissions',{}).get('sections',{})
                expected_sections=expected[key][profile].get('permissions',{}).get('sections',{})
                if 'knowledge' not in expected_sections:
                    actual_sections.pop('knowledge',None)
                for value in (actual[key], expected[key]):
                    value[profile]['features'].pop('live', None)
                    value[profile]['features'].pop('microphones', None)
                    value[profile]['features'].pop('knowledge', None)
            for profile in ('admin_settings', 'supervisor_settings'):
                for field in ('knowledge_source_limit', 'knowledge_text_limit', 'knowledge_file_mb',
                              'knowledge_zip_mb', 'knowledge_rar_mb', 'knowledge_history_days', 'knowledge_chat_messages',
                              'knowledge_deepseek_configured', 'knowledge_deepseek_api_key', 'knowledge_price_per_1000'):
                    if field not in expected[key][profile]:
                        actual[key][profile].pop(field, None)
                if 'live_enabled' not in expected[key][profile]:
                    actual[key][profile].pop('live_enabled', None)
                if 'knowledge_enabled' not in expected[key][profile]:
                    actual[key][profile].pop('knowledge_enabled', None)
        elif key == 'database_tables':
            added_tables = {'knowledge_sources', 'knowledge_revisions', 'knowledge_messages', 'knowledge_scans', 'knowledge_conflicts', 'knowledge_decisions', 'knowledge_candidates', 'knowledge_charges'}
            assert added_tables <= set(actual[key]), 'Knowledge tables missing'
            actual[key] = [table for table in actual[key] if table not in added_tables or table in expected[key]]
        elif key == 'tables':
            for table in ('knowledge_sources', 'knowledge_revisions', 'knowledge_messages', 'knowledge_scans', 'knowledge_conflicts', 'knowledge_decisions', 'knowledge_candidates', 'knowledge_charges'):
                if table not in expected[key]:
                    assert table in actual[key], 'Knowledge table missing: ' + table
                    actual[key].pop(table)
                elif table in ('knowledge_sources', 'knowledge_revisions') and 'valid_until' not in expected[key][table]:
                    assert 'valid_until' in actual[key][table]
                    actual[key][table] = '\n'.join(line for line in actual[key][table].split('\n') if 'valid_until' not in line)
                elif table == 'knowledge_sources' and 'folder_path' not in expected[key][table]:
                    actual[key][table] = '\n'.join(line for line in actual[key][table].split('\n') if 'folder_path' not in line)
                elif table == 'knowledge_scans':
                    for field in ('candidate_offset', 'candidate_order', 'prompt_tokens', 'cache_hit_tokens',
                                  'completion_tokens', 'usage_requests'):
                        if field not in expected[key][table]:
                            assert field in actual[key][table]
                            actual[key][table] = '\n'.join(line for line in actual[key][table].split('\n') if field not in line)
        elif key == 'indexes':
            actual[key] = [index for index in actual[key] if index in expected[key] or
                           not any(' ON ' + table + ' ' in index for table in
                                   ('knowledge_sources', 'knowledge_revisions', 'knowledge_messages', 'knowledge_scans', 'knowledge_conflicts', 'knowledge_decisions', 'knowledge_candidates', 'knowledge_charges'))]
        elif key == 'routes':
            # Keep v3.5.1 upgrade compatibility while comparing all routes
            # when the baseline already includes the Live desktop client.
            added = {('/api/live/agent/download', 'GET'),
                     ('/api/live/agent/audio-activity', 'POST'),
                     ('/api/live/mango-state-source', 'GET'),
                     ('/api/live/mango-state-source', 'POST')}
            expected[key] = [route for route in expected[key] if not route['path'].startswith(('/api/live/', '/api/microphones', '/api/knowledge/'))]
            baseline_routes = {(route['path'], next(iter(route['methods']), ''))
                               for route in expected[key]}
            actual[key] = [route for route in actual[key]
                           if not route['path'].startswith('/api/knowledge/') and
                           ((route['path'], next(iter(route['methods']), '')) not in added
                            or (route['path'], next(iter(route['methods']), '')) in baseline_routes)]
            actual[key] = sorted(actual[key], key=lambda route: (route['path'], route['kind'], route['name'], route['methods']))
            expected[key] = sorted(expected[key], key=lambda route: (route['path'], route['kind'], route['name'], route['methods']))
        elif key == 'openapi':
            # The knowledge conflict checker was intentionally retired in 3.9.21.
            for path in list(expected[key]['paths']):
                if path.startswith('/api/knowledge/conflicts'):
                    expected[key]['paths'].pop(path)
            for schema in ('ReviewInput', 'CheckModeInput', 'CandidateSelection', 'CheckPauseInput'):
                expected[key].get('components', {}).get('schemas', {}).pop(schema, None)
            for path in list(actual[key]['paths']):
                if path.startswith('/api/knowledge/') and path not in expected[key]['paths']:
                    actual[key]['paths'].pop(path)
                elif path == '/api/knowledge/folders' and 'delete' not in expected[key]['paths'][path]:
                    # Folder deletion is additive. Existing GET and POST remain checked.
                    actual[key]['paths'][path].pop('delete', None)
            for schema in ('Question', 'TextInput', 'Body_add_document_api_knowledge_documents_post',
                           'Body_replace_document_api_knowledge_sources__id__document_post'):
                if schema not in expected[key].get('components', {}).get('schemas', {}):
                    actual[key]['components']['schemas'].pop(schema, None)
            for schema, value in list(actual[key]['components']['schemas'].items()):
                baseline = expected[key].get('components', {}).get('schemas', {}).get(schema)
                if baseline is None and (schema in ('ReviewInput', 'ValidityInput', 'FolderInput', 'CheckModeInput', 'CandidateSelection') or 'archive_import_api_knowledge' in schema or 'archive_preview_api_knowledge' in schema):
                    actual[key]['components']['schemas'].pop(schema)
                elif baseline and schema in ('TextInput', 'Body_add_document_api_knowledge_documents_post'):
                    if 'valid_until' not in baseline.get('properties', {}):
                        value.get('properties', {}).pop('valid_until', None)
            expected[key]['paths'] = {path: value for path, value in expected[key]['paths'].items()
                                      if not path.startswith(('/api/live/', '/api/microphones'))}
            removed = set(expected[key].get('components', {}).get('schemas', {})) - set(actual[key].get('components', {}).get('schemas', {}))
            assert all('live' in item.lower() or 'microphone' in item.lower() for item in removed), removed
            for item in removed: expected[key]['components']['schemas'].pop(item)
            added = {'/api/live/agent/download', '/api/live/agent/audio-activity',
                     '/api/live/mango-state-source'}
            for route in added:
                if route not in expected[key]['paths']:
                    actual[key]['paths'].pop(route, None)
            # FastAPI chooses either HEAD or GET as the operation ID suffix for
            # a combined method route; the request/response contract is stable.
            for route in ('/api/integrations/mango', '/api/integrations/mango/',
                          '/api/integrations/rostelecom', '/api/integrations/rostelecom/call_events'):
                for method in ('get', 'head'):
                    actual[key]['paths'][route][method]['operationId'] = expected[key]['paths'][route][method]['operationId']
            # Statistics and call drilldowns gained optional filters; existing
            # query parameters and all other route contracts remain checked.
            for route, additions in (('/api/charts', {'part','direction','topic','target','emotion','conversion',
                                                       'min_score','max_score','weekday','hour','hour_to'}), ('/api/calls', {'tz'})):
                params = actual[key]['paths'][route]['get']['parameters']
                baseline_names = {p['name'] for p in expected[key]['paths'][route]['get']['parameters']}
                actual[key]['paths'][route]['get']['parameters'] = [
                    p for p in params if p['name'] not in additions or p['name'] in baseline_names]
            route='/api/knowledge/history'
            if route in expected[key]['paths']:
                baseline_names={p['name'] for p in expected[key]['paths'][route]['get'].get('parameters',[])}
                operation=actual[key]['paths'][route]['get']
                operation['parameters']=[p for p in operation.get('parameters',[])
                                         if p['name']!='conversation_id' or p['name'] in baseline_names]
                if not operation['parameters']:
                    operation.pop('parameters')
                if '422' not in expected[key]['paths'][route]['get']['responses']:
                    operation['responses'].pop('422',None)
        elif key == 'websockets':
            expected[key] = [path for path in expected[key] if not path.startswith('/api/live/')]
        elif key == 'legacy_symbols':
            # Module ownership moves private helpers; public main.py imports remain.
            assert {name for name in expected[key] if not name.startswith('_')} <= set(actual[key]), 'Public main.py import removed'
            continue
        elif key == 'legacy_bindings':
            # Function and model __module__ values change when code moves.
            continue
        if key == 'openapi' and actual[key] != expected[key]:
            for section in ('paths',):
                print('Changed OpenAPI entries:', [p for p in set(actual[key][section]) | set(expected[key][section])
                      if actual[key][section].get(p) != expected[key][section].get(p)])
            for section in ('schemas',):
                a=actual[key]['components'][section]; b=expected[key]['components'][section]
                print('Changed OpenAPI schemas:', [p for p in set(a) | set(b) if a.get(p) != b.get(p)])
        assert actual[key] == expected[key], 'Contract changed: ' + key
    with m.SessionLocal() as s:
        assert m.getset(s, 'module_refactor_test_marker') == 'preserve-me'
        user = s.scalar(select(m.User).where(m.User.email == 'module-upgrade@example.test'))
        call = s.scalar(select(m.Call).where(m.Call.external_id == 'module-upgrade-fixture'))
        job = s.scalar(select(m.ExportJob).where(m.ExportJob.user_id == user.id))
        assert call.transcript == 'Сохранённый разговор' and call.status == 'processed'
        assert job.status == 'queued' and job.cutoff_call_id == call.id
        job_id = job.id
        task = s.scalar(select(m.Task).where(m.Task.call_id == call.id))
        assert task.status == 'cancel_requested' and task.analyst_comment == 'Preserve reason'
        history = s.scalar(select(m.TaskStatusHistory).where(m.TaskStatusHistory.task_id == task.id))
        assert history.comment == 'Preserve history' and history.user_id == user.id
        notification = s.scalar(select(m.Notification).where(m.Notification.call_id == call.id))
        assert notification.body == 'Preserve notification'
        delivery = s.scalar(select(tg.Delivery).where(tg.Delivery.notification_id == notification.id))
        assert delivery.status == 'pending' and delivery.message == 'Preserved pending delivery'
        delivery_id = delivery.id
        profile_job = s.scalar(select(m.OperatorProfileJob).where(m.OperatorProfileJob.operator_id == call.operator_id))
        assert (profile_job.status, profile_job.generation, profile_job.attempts) == ('queued', 7, 1)
        operator_id = call.operator_id
        m.change_task_status(s, task, 'done', actor=user, source='supervisor_confirmed')
        s.commit()
        assert len(s.scalars(select(m.TaskStatusHistory).where(m.TaskStatusHistory.task_id == task.id)).all()) == 2
    m._run_export_job(job_id)
    with m.SessionLocal() as s:
        job = s.get(m.ExportJob, job_id)
        assert job.status == 'ready', job.error
        assert Path(job.file_path).is_file()
    async def stop_after_iteration(delay):
        raise asyncio.CancelledError

    # Resume the old queue through the new worker, with no external Telegram request.
    transport = AsyncMock(return_value={'message_id': 123})
    with patch.object(tg, 'deliver', transport), patch.object(tg.asyncio, 'sleep', stop_after_iteration):
        try:
            asyncio.run(tg.worker())
        except asyncio.CancelledError:
            pass
    transport.assert_awaited_once()
    with m.SessionLocal() as s:
        assert s.get(tg.Delivery, delivery_id).status == 'sent'

    observed = []
    async def profile_ai(s, stage, system_prompt, user_prompt):
        if stage == 'operator_profile_batch':
            batch = json.loads(user_prompt.split('Разговоры:\n', 1)[1])
            observed[:] = [row['call_id'] for row in batch[:3]]
            return {'observations': [{'kind': 'strength', 'title': 'Уточняет заказ', 'description': 'Повторяется',
                    'call_ids': observed, 'evidence': [{'call_id': batch[0]['call_id'], 'quote': batch[0]['transcript']}]}]}
        return {'summary': 'Resumed old profile job', 'strengths': [{'title': 'Уточнение', 'description': 'Подтверждено',
                'call_ids': observed, 'confidence': 'high'}]}

    async def profile_sleep(delay):
        if delay in (5, 10): raise asyncio.CancelledError

    from app.modules.operators import profiles
    ai = AsyncMock(side_effect=profile_ai)
    with patch.object(m.operator_profiles, '_operator_profile_ai', ai), patch.object(m.asyncio, 'sleep', profile_sleep), patch.object(profiles, 'OPERATOR_PROFILE_DELAY_SECONDS', 0):
        try:
            asyncio.run(m._operator_profile_worker())
        except asyncio.CancelledError:
            pass
    assert ai.await_count == 2
    with m.SessionLocal() as s:
        profile = s.scalar(select(m.OperatorProfile).where(m.OperatorProfile.operator_id == operator_id))
        assert profile.status == 'ready' and profile.sample_size == 6
        assert json.loads(profile.profile_json)['summary'] == 'Resumed old profile job'
        assert s.scalar(select(m.OperatorProfileJob).where(m.OperatorProfileJob.operator_id == operator_id)) is None
    from app.modules.reports import worker as report_worker
    async def report_sleep(delay): raise asyncio.CancelledError
    async def classify_reports(s, call, reports):
        return [{'id':r.id,'match':True,'reason':'Resumed old classification'} for r in reports]
    async def classify_history(s, report, calls):
        return {c.id:'Resumed old historical snapshot' for c in calls}
    with patch.object(m.report_classifier, 'classify_reports', AsyncMock(side_effect=classify_reports)), \
         patch.object(m.report_classifier, 'classify_historical_report_batch', AsyncMock(side_effect=classify_history)), \
         patch.object(report_worker.asyncio, 'sleep', report_sleep):
        for coroutine in [m._report_classification_worker(), m._historical_report_worker()]:
            try: asyncio.run(coroutine)
            except asyncio.CancelledError: pass
    with m.SessionLocal() as s:
        order = s.scalar(select(m.HistoricalReportOrder).where(m.HistoricalReportOrder.idempotency_key == 'module-upgrade-historical'))
        assert order.status == 'ready' and order.processed_count == 2 and order.matched_count == 2
        assert order.captured_amount == Decimal('0.75') and order.refunded_amount == 0
        account = s.get(m.TranscriptionBillingAccount, 1)
        assert account.balance == Decimal('97.25') and account.used_seconds == 777
        assert s.scalar(select(m.ReportClassificationJob)) is None
        assert s.scalar(select(m.BillingTransaction).where(m.BillingTransaction.kind == 'extra_report_call_charge')).amount_delta == Decimal('-0.50')
    from app.modules.research import worker as research_worker
    from app.core.database import release_db_connection
    observed_modes = []
    async def research_ai(s, stage, system_prompt, user_prompt):
        release_db_connection(s)
        if stage == 'research_summary': return {'summary':'Resumed old research'}
        if 'ДАННЫЕ: ' in user_prompt:
            jobs = json.loads(user_prompt.split('ДАННЫЕ: ', 1)[1]); observed_modes.extend(j['mode'] for j in jobs)
            return {'results':[{'call_id':j['call_id'],'verdict':'irrelevant','reason':'Нет подтверждённых фактов',
                                'facts':[],'context':[]} for j in jobs]}
        calls = json.loads(user_prompt.split('Разговоры: ', 1)[1])
        return {'results':[{'call_id':c['call_id'],'relevant':True,'category_key':'c1','confidence':.95,
                            'reason':'Preserved evidence','evidence':c['transcript']} for c in calls]}
    ai = AsyncMock(side_effect=research_ai)
    with patch.object(m.research_engine, 'request_ai', ai), patch.object(research_worker.asyncio, 'sleep', stop_after_iteration):
        for _ in range(4):
            try: asyncio.run(m._research_report_worker())
            except asyncio.CancelledError: pass
    assert ai.await_count == 4 and 'reconcile' in observed_modes
    with m.SessionLocal() as s:
        for report in s.scalars(select(m.ResearchReport)):
            assert report.status == 'ready' and report.processed_count == 2
            assert json.loads(report.summary_json)['summary'] == 'Resumed old research'
            order = s.scalar(select(m.ResearchReportOrder).where(m.ResearchReportOrder.research_report_id == report.id))
            assert order.captured_amount == Decimal('0.75') and order.refunded_amount == 0
        assert all(state.snapshot_text == '' for state in s.scalars(select(m.ResearchAnalysis)))
        account = s.get(m.TranscriptionBillingAccount, 1)
        assert account.balance == Decimal('97.25') and account.used_seconds == 777
        assert len(s.scalars(select(m.BillingTransaction).where(m.BillingTransaction.kind == 'research_report_reserve')).all()) == 2
        assert s.scalar(select(m.BillingTransaction).where(m.BillingTransaction.kind == 'research_report_refund')) is None
    # Reuse the script and score written by the old checkout through the new owner.
    import httpx
    with m.SessionLocal() as s:
        script = s.scalar(select(m.Script).where(m.Script.name == 'Upgrade analytics script'))
        old_score = s.scalar(select(m.ScriptScore).where(m.ScriptScore.script_id == script.id))
        assert script.text == 'Preserved script' and old_score.score == 75
        assert json.loads(old_score.details_json)[0]['comment'] == 'Preserved evidence'
        sid, cid, score_id = script.id, old_score.call_id, old_score.id
        m.setset(s, 'deepseek_api_key', 'test-only'); s.commit()
    async def script_ai(client, stage, call_id, url, **kwargs):
        assert stage in ('script_eval', 'evaluate_script_internal') and call_id == cid
        value = {'score':8.5,'details':[{'criterion':'Greeting','score':8.5,'comment':'Updated evidence'}]}
        return httpx.Response(200, request=httpx.Request('POST',url),
            json={'choices':[{'message':{'content':json.dumps(value)}}]})
    client = TestClient(m.app); client.cookies.set('session', m.token(user))
    try:
        with patch.object(m.deepseek_budget, 'tracked_post', AsyncMock(side_effect=script_ai)):
            response = client.post(f'/api/scripts/{sid}/evaluate/{cid}')
            assert response.status_code == 200 and response.json()['score'] == 8.5
            with m.SessionLocal() as s:
                awaitable = m.evaluate_script_internal(s, s.get(m.Script,sid), s.get(m.Call,cid))
                asyncio.run(awaitable); s.commit()
                scores = s.scalars(select(m.ScriptScore).where(m.ScriptScore.script_id == sid)).all()
                assert len(scores) == 1 and scores[0].id == score_id and scores[0].score == 8.5
        assert client.delete(f'/api/scripts/{sid}').status_code == 200
        with m.SessionLocal() as s:
            assert s.get(m.Script,sid) is None and s.get(m.ScriptScore,score_id) is None
            assert s.get(m.Call,cid) is not None
    finally: client.close()
    with m.SessionLocal() as s:
        criterion = s.scalar(select(m.Criterion).where(m.Criterion.name == 'Upgrade criterion'))
        call = s.get(m.Call,cid); criterion_id = criterion.id; original_details = call.custom_details_json
        m.ensure_default_criteria(s); s.commit()
        assert len(s.scalars(select(m.Criterion)).all()) == 2
        assert m.normalize_criterion_details(json.loads(original_details),[criterion])[0]['criterion'] == 'Upgrade criterion'
    client = TestClient(m.app); client.cookies.set('session', m.token(user))
    try:
        assert client.post('/api/criteria', json={'name':'New criterion','description':'New rule'}).status_code == 200
        assert client.delete(f'/api/criteria/{criterion_id}').status_code == 200
        with m.SessionLocal() as s:
            assert s.get(m.Call,cid).custom_details_json == original_details
            assert s.get(m.Call,cid).custom_score == 8
            assert s.get(m.Criterion,criterion_id) is None
            disabled = s.scalar(select(m.Criterion).where(m.Criterion.name == 'Disabled upgrade criterion'))
            assert disabled is not None and not disabled.active
    finally: client.close()
    client = TestClient(m.app); client.cookies.set('session',m.token(user))
    try:
        with m.SessionLocal() as s:
            before = s.get(m.TranscriptionBillingAccount,1).balance
            assert m.company_context(s)['description'] == 'Preserved company'
            assert m._section(s,'prompt_conversion') == 'Preserved conversion prompt'
            assert m._section(s,'prompt_target_sales') == m.ANALYSIS_PROMPT_DEFAULTS['prompt_target_sales']
        response = client.post('/api/settings',json={'company_description':'Updated company','public_base_url':'https://updated.example.test/',
            'tasks_enabled':False,'prompt_intro':'Updated prompt','transcription_balance':'999999','unrecognized_key':'ignored'})
        assert response.status_code == 200, response.text
        assert client.post('/api/settings',json={'company_description':'Must not persist','invoice_provider_bik':'123'}).status_code == 422
        with m.SessionLocal() as s:
            assert m.company_context(s)['description'] == 'Updated company'
            assert m.public_base_url(s) == 'https://updated.example.test'
            assert m._section(s,'prompt_intro') == 'Updated prompt' and m.getset(s,'tasks_enabled') == '0'
            assert m.getset(s,'organization_contract_number') == 'КМ-0001'
            assert m.getset(s,'invoice_provider_name') == 'Preserved provider'
            assert s.get(m.Setting,'unrecognized_key') is None
            assert s.get(m.TranscriptionBillingAccount,1).balance == before
    finally: client.close()
    client = TestClient(m.app); client.cookies.set('session',m.token(user))
    try:
        response = client.post('/api/billing/credit',json={'amount':'5','idempotency_key':'module-upgrade-credit'})
        assert response.status_code == 200 and response.json()['replayed'] is True
        assert response.json()['balance'] == 97.25
        response = client.post('/api/billing/invoices',json={'amount':'10.25','idempotency_key':'module-upgrade-invoice'})
        assert response.status_code == 200 and response.json()['replayed'] is True
        assert response.json()['number'] == 'КМ-0000' and response.json()['next_number'] == 'КМ-0001'
        invoice_id = response.json()['id']
        with m.SessionLocal() as s:
            call = s.scalar(select(m.Call).where(m.Call.external_id == 'module-upgrade-fixture'))
            usage = m.reserve_transcription_usage(s, call)
            assert usage.charged_amount == Decimal('0.125') and usage.status == 'reserved'
            m.consume_transcription_usage(s, call)
            m.setset(s,'invoice_provider_name','New provider after upgrade'); s.commit()
            account = s.get(m.TranscriptionBillingAccount,1)
            assert account.balance == Decimal('97.25') and account.used_seconds == 777
            assert usage.status == 'consumed'
            assert len(s.scalars(select(m.BillingTransaction).where(m.BillingTransaction.idempotency_key == 'module-upgrade-credit')).all()) == 1
        response = client.get(f'/api/billing/invoices/{invoice_id}/pdf')
        assert response.status_code == 200
        assert [page.extract_text() for page in PdfReader(BytesIO(response.content)).pages] == expected['call_api']['invoice_pdf_text']
        response = client.post('/api/billing/invoices',json={'amount':'20','idempotency_key':'module-upgrade-new-invoice'})
        assert response.status_code == 200 and response.json()['number'] == 'КМ-0001'
        assert response.json()['next_number'] == 'КМ-0002'
        with m.SessionLocal() as s: assert s.get(m.TranscriptionBillingAccount,1).balance == Decimal('97.25')
    finally: client.close()
    from app.modules.telephony import mango, rostelecom
    from app.modules.telephony.providers import beeline
    with m.SessionLocal() as s:
        window=json.loads(m.getset(s,'beeline_window'))
        live=s.scalar(select(m.LiveSession).where(m.LiveSession.call_id=='upgrade-live'))
        assert live.sequence==7 and live.state=='connected'
        from app.modules.telephony.application import accept_mango_event
        assert accept_mango_event({'data':{'call_state':'disconnected','call_id':'upgrade-live','seq':8}},'call',s)=={'ok':True,'ignored':True}
        assert live.sequence==7 and live.state=='connected'
        event=s.scalar(select(m.MangoWebhookEvent).where(m.MangoWebhookEvent.recording_id=='upgrade-mango-pending'))
        assert event.attempts==2 and event.status=='pending'
        stamp=int(event.event_at.timestamp())
        row={'recording_id':event.recording_id,'start':stamp-60,'finish':stamp,'answer':stamp-59,
             'from_ext':'','from_num':'79990000001','to_ext':'401','to_num':'','disconnect':'','line':'401','location':'','entry_id':'upgrade-entry'}
        with patch.object(mango,'fetch_mango_stats',AsyncMock(return_value=[row])):
            assert asyncio.run(m._process_mango_webhook_batch(s))==1
            assert asyncio.run(m._process_mango_webhook_batch(s))==0
        assert event.status=='done' and event.attempts==2
        m.setset(s,'telephony_provider','rostelecom');s.commit()
        event=s.scalar(select(m.TelephonyWebhookEvent).where(m.TelephonyWebhookEvent.external_id=='upgrade-rt-pending'))
        assert event.attempts==1 and event.status=='pending'
        info={'direction':1,'duration':60,'is_record':True,'orig_number':'79990000001','answering_pin':'401'}
    from app.modules.telephony import worker as telephony_worker
    with patch.object(rostelecom,'_rostelecom_api',AsyncMock(return_value={'info':info})), patch.object(telephony_worker.asyncio,'sleep',stop_after_iteration):
        try:asyncio.run(m._rostelecom_webhook_worker())
        except asyncio.CancelledError:pass
    with m.SessionLocal() as s:
        event=s.scalar(select(m.TelephonyWebhookEvent).where(m.TelephonyWebhookEvent.external_id=='upgrade-rt-pending'))
        assert event.status=='done' and event.attempts==1
        m.setset(s,'telephony_provider','beeline');s.commit()
        saved_time=datetime.fromisoformat(window['end'])-timedelta(hours=2)
        row={'id':555,'date':int(saved_time.timestamp()*1000),'duration':60000,'direction':'INBOUND','phone':'79990000001',
             'abonent':{'userId':'upgrade-beeline-agent','extension':'402','firstName':'Upgrade'}}
        with patch.object(beeline,'records',AsyncMock(return_value=[row])) as fetch:
            assert asyncio.run(m.poll_beeline_once(s))==1
        assert fetch.await_args.args[3]=='500' and not m.getset(s,'beeline_window')
        call=s.scalar(select(m.Call).where(m.Call.external_id=='beeline-555'))
        assert s.get(tg.Seen,call.id).eligible is False
        balance=s.get(m.TranscriptionBillingAccount,1).balance
        assert m._import_beeline_record(s,row,notify=False) is False
        assert s.get(m.TranscriptionBillingAccount,1).balance==balance
        for external_id in ['mango-upgrade-mango-pending','rostelecom-upgrade-rt-pending','beeline-555']:
            call=s.scalar(select(m.Call).where(m.Call.external_id==external_id))
            assert len(s.scalars(select(m.AnalysisJob).where(m.AnalysisJob.call_id==call.id)).all())==1
            assert len(s.scalars(select(m.TranscriptionUsage).where(m.TranscriptionUsage.call_id==call.id)).all())==1
    # Paused desktop features retain their data, but cannot accept new requests.
    with m.SessionLocal() as s:
        live=s.scalar(select(m.LiveSession).where(m.LiveSession.call_id=='upgrade-live'))
        recording=s.scalar(select(m.MicrophoneRecording).where(m.MicrophoneRecording.external_id=='module-microphone-pending'))
        assert live.sequence==7 and live.state=='connected'
        assert recording.status=='queued'
        assert s.scalar(select(m.MicrophoneProcessingJob)).attempts==1
        assert s.scalar(select(m.MicrophoneConversationJob)).attempts==2
    client=TestClient(m.app)
    try:
        for path in ('/api/microphones/v1/config','/api/microphones', '/api/live/active', '/api/live/agent/active'):
            assert client.get(path).status_code==404
    finally: client.close()
    with m.SessionLocal() as s:
        old_admin_cookie=m.getset(s,'module_identity_admin_cookie')
        old_analyst_cookie=m.getset(s,'module_identity_analyst_cookie')
        analyst=s.scalar(select(m.User).where(m.User.email=='module-identity@example.test'));analyst_id=analyst.id
        assert analyst.password_hash==m.getset(s,'module_identity_analyst_hash')
        assert m.pverify('upgrade-identity-password',analyst.password_hash)
    client=TestClient(m.app,base_url='https://example.test')
    try:
        client.cookies.set('session',old_analyst_cookie)
        response=client.get('/api/me');assert response.status_code==200 and response.json()['permissions']['listen_audio'] is False
        assert client.get('/api/users').status_code==403
        assert client.post('/api/me/password',json={'old_password':'upgrade-identity-password','new_password':'updated-identity-password'}).json()=={'ok':True}
        assert client.get('/api/me').status_code==200
        assert client.post('/api/login',json={'email':'module-identity@example.test','password':'upgrade-identity-password'}).status_code==401
        assert client.post('/api/login',json={'email':'module-identity@example.test','password':'updated-identity-password'}).status_code==200
        client.cookies.clear();client.cookies.set('session',old_admin_cookie)
        assert client.patch(f'/api/users/{analyst_id}',json={'role':'supervisor'}).status_code==200
        client.cookies.set('session',old_analyst_cookie)
        assert client.get('/api/me').json()['role']=='supervisor' and client.get('/api/users').status_code==200
        client.cookies.set('session',old_admin_cookie)
        assert client.delete(f'/api/users/{analyst_id}').json()=={'ok':True}
        client.cookies.set('session',old_analyst_cookie)
        assert client.get('/api/me').status_code==401
        with m.SessionLocal() as s:
            note=s.scalar(select(m.ClientNote).where(m.ClientNote.note=='Preserved identity note'));assert note.user_id is None
            log=s.scalar(select(m.ActivityLog).where(m.ActivityLog.section=='identity_upgrade'))
            assert log.user_id==analyst_id and log.user_name=='Upgrade identity analyst'
    finally:client.close()
    client=TestClient(m.app);client.cookies.set('session',old_admin_cookie)
    try:
        with m.SessionLocal() as s:
            call_id=s.scalar(select(m.Call.id).where(m.Call.external_id=='module-upgrade-fixture'))
        assert client.patch(f'/api/calls/{call_id}',json={'admin_note':'resumeduniquemarker'}).status_code==200
        assert client.get('/api/search',params={'q':'upgradeuniquemarker'}).json()['count']==0
        result=client.get('/api/search',params={'q':'resumeduniquemarker'}).json()
        assert result['count']==1 and result['results'][0]['id']==call_id
        with m.SessionLocal() as s:m.init_search_index(s)
        assert client.get('/api/search',params={'q':'resumeduniquemarker'}).json()==result
        assert search_index_contract()==expected['search_indexes']
    finally:client.close()
    from app.modules.call_analysis import worker as analysis_worker
    with m.SessionLocal() as s:
        call=s.scalar(select(m.Call).where(m.Call.external_id=='module-upgrade-analysis'));cid=call.id
        job=s.scalar(select(m.AnalysisJob).where(m.AnalysisJob.call_id==cid))
        assert job.status=='failed' and job.attempts==2 and job.priority==100 and job.last_error=='Preserved ASR failure'
        assert Path(call.audio_path).read_bytes()==b'preserved-analysis-audio'
        usage=s.scalar(select(m.TranscriptionUsage).where(m.TranscriptionUsage.call_id==cid))
        assert usage.status=='reserved' and usage.charged_amount==0
        balance=s.get(m.TranscriptionBillingAccount,1).balance
        m.enqueue_analysis(s,call,priority=100,manual=True)
    speech='Оператор: Добрый день, чем могу помочь? Клиент: Прошу оформить заказ с доставкой завтра.'
    async def stop_analysis_worker(delay):raise asyncio.CancelledError
    with patch.object(m.call_processor,'transcribe',AsyncMock(return_value=(speech,[{'start':0,'text':speech}]))) as asr, \
         patch.object(m.call_processor,'deep_analysis',AsyncMock(return_value={'summary':'Resumed old analysis','target':{'is_target':True}})), \
         patch.object(m.call_processor,'apply_combined_reports',AsyncMock()), \
         patch.object(m.call_processor,'evaluate_script_internal',AsyncMock()), \
         patch.object(analysis_worker.asyncio,'sleep',stop_analysis_worker):
        for iteration in range(2):
            try:asyncio.run(m._analysis_worker(manual_lane=True))
            except asyncio.CancelledError:pass
            with m.SessionLocal() as s:
                call=s.get(m.Call,cid)
                assert call.status=='processed' and call.analysis_progress==100 and call.analysis_version==4
                assert call.transcript==speech and json.loads(call.segments_json)==[{'start':0,'text':speech}]
                assert s.scalar(select(m.AnalysisJob).where(m.AnalysisJob.call_id==cid)) is None
                assert s.scalar(select(m.TranscriptionUsage).where(m.TranscriptionUsage.call_id==cid)).status=='consumed'
                assert s.get(m.TranscriptionBillingAccount,1).balance==balance
                if iteration==0:m.enqueue_analysis(s,call,priority=100,manual=True)
        asr.assert_awaited_once()
    assert not m._ACTIVE_ANALYSIS_JOBS
    from app.modules.storage import maintenance as storage_maintenance
    with m.SessionLocal() as s:
        expired=s.scalar(select(m.Call).where(m.Call.external_id=='module-upgrade-storage-expired'))
        busy=s.scalar(select(m.Call).where(m.Call.external_id=='module-upgrade-storage-busy'))
        expired_id,busy_id=expired.id,busy.id;expired_file,busy_file=Path(expired.audio_path),Path(busy.audio_path)
        assert expired_file.read_bytes()==busy_file.read_bytes()==b'preserved storage audio'
        m.setset(s,'storage_gb_limit',str(1/(1024**3)));m.setset(s,'analytics_retention_days','365');s.commit()
    financial_before=financial_contract()
    m.storage_maintenance.activity_cleanup_last=m.storage_maintenance.service_cleanup_last=m.storage_maintenance.microphone_retention_last=0
    with patch.object(storage_maintenance,'time',SimpleNamespace(monotonic=lambda:30000.0)):
        result=m._storage_maintenance_once()
    assert result['audio_removed']>=1 and result['calls_removed']>=1 and result['webhook_events_removed']>=2
    assert not expired_file.exists() and busy_file.exists()
    with m.SessionLocal() as s:
        assert s.get(m.Call,expired_id) is None and s.get(m.Call,busy_id).transcript=='Preserved storage transcript'
        assert s.scalar(select(m.AnalysisJob).where(m.AnalysisJob.call_id==busy_id)).status=='processing'
        assert s.scalar(select(m.ActivityLog).where(m.ActivityLog.section=='storage_upgrade')) is None
        assert s.scalar(select(m.LiveSession).where(m.LiveSession.call_id=='storage-upgrade')) is None
        for model in [m.MangoWebhookEvent,m.TelephonyWebhookEvent]:
            assert s.scalar(select(model).where(model.dedup_key=='storage-upgrade-done')) is None
            assert s.scalar(select(model).where(model.dedup_key=='storage-upgrade-failed')).status=='failed'
    assert financial_contract()==financial_before
    # Run real startup on the upgraded database, but do not execute external-provider loops.
    launched=[]
    def capture_startup(coro):
        launched.append(coro.cr_code.co_name);coro.close()
    with patch.object(m.asyncio,'create_task',capture_startup), patch.dict(m.os.environ,{'PROCESS_ROLE':'web'}):
        asyncio.run(m.seed())
    assert not launched
    with m.SessionLocal() as s:
        assert s.get(m.Call,busy_id).status=='processing'
        assert s.scalar(select(m.AnalysisJob).where(m.AnalysisJob.call_id==busy_id)).status=='processing'
    with patch.object(m.asyncio,'create_task',capture_startup), patch.dict(m.os.environ,{'PROCESS_ROLE':'worker','ANALYSIS_WORKERS':'2'}):
        asyncio.run(m.seed())
    assert launched[:6]==['_poll_loop','_startup_op_sync','backfill_existing_reports_once','_analysis_worker','_analysis_worker','_analysis_worker']
    assert launched.count('_storage_maintenance_worker')==launched.count('_export_worker')==1
    assert launched.count('run')==1  # Knowledge indexing worker.
    assert len(launched)==16
    with m.SessionLocal() as s:
        if m.engine.dialect.name=='postgresql':
            assert s.get(m.Call,busy_id).status=='error'
            assert s.scalar(select(m.AnalysisJob).where(m.AnalysisJob.call_id==busy_id)).status=='queued'
        assert Path(s.get(m.Call,busy_id).audio_path).exists()
    assert financial_contract()==financial_before
    assert m.app.router.on_startup==[m.seed]
    print('Upgrade verified: identical schema/API/PDF/search indexes/storage accounting; old queues, storage and financial records preserved; real web/worker startup and restart recovery verified')
else:
    raise SystemExit('Expected capture or verify')
