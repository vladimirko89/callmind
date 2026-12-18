import os
from datetime import datetime, timedelta
from types import SimpleNamespace

os.environ.setdefault('DATABASE_URL', 'sqlite://')
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app import main as m
from app.conversion_journeys import attribute, dataset

START = datetime(2026, 12, 1, 10)


def call(id, hours=0, success=False, direction='incoming', phone='+7 (999) 111-22-33', operator=1):
    return SimpleNamespace(id=id, started_at=START+timedelta(hours=hours),
                           target=True, conversion_success=success,
                           direction=direction, phone=phone, operator_id=operator, callback_promised=True)


def build(rows, **kwargs):
    return attribute(rows, 3, m.clean_phone, now=START+timedelta(days=10), **kwargs)


def test_delayed_other_operator_normalized_phone_and_no_mutation():
    first, closing = call(1), call(2, 24, True, 'outgoing', '89991112233', 2)
    journeys, ambiguous = build([closing, first])
    assert len(journeys) == 1 and not ambiguous
    assert journeys[0]['status'] == 'delayed'
    assert journeys[0]['closing'].operator_id == 2
    assert first.conversion_success is False


@pytest.mark.parametrize('hours,expected', [(72, 'delayed'), (72.01, 'expired'), (0, 'expired')])
def test_exact_window(hours, expected):
    journeys, _ = build([call(1), call(2, hours, True, 'outgoing')])
    assert journeys[0]['status'] == expected


def test_successful_incoming_is_not_counted_twice_and_new_sale_starts_new_appeal():
    journeys, _ = build([call(1), call(2, 1, True), call(3, 2, True)])
    assert [j['status'] for j in journeys] == ['delayed', 'immediate']


def test_ambiguous_sources_require_manual_or_task_link():
    rows = [call(1), call(2, 1), call(3, 2, True, 'outgoing')]
    journeys, ambiguous = build(rows)
    assert ambiguous == {3: [1, 2]}
    assert not any(j['closing'] for j in journeys)
    journeys, _ = build(rows, task_links=[(1, 3)])
    assert journeys[0]['closing'].id == 3
    journeys, _ = build(rows, overrides={3: 2})
    assert journeys[1]['closing'].id == 3


def test_manual_reservation_prevents_earlier_automatic_closure():
    journeys, _ = build([call(1), call(2, 1, True, 'outgoing'), call(3, 2, True, 'outgoing')], overrides={3: 1})
    assert journeys[0]['closing'].id == 3


def test_exclusion_and_hidden_phone():
    journeys, _ = build([call(1), call(2, 1, True, 'outgoing')], overrides={2: None})
    assert journeys[0]['closing'] is None
    for phone in ('', '100', 'anonymous'):
        journeys, _ = build([call(1, phone=phone), call(2, 1, True, 'outgoing', phone)])
        assert journeys[0]['closing'] is None


def test_invalid_manual_reservation_does_not_block_valid_closing_call():
    journeys, _ = build([call(1), call(2, 1, True, 'outgoing'), call(3, 80, True, 'outgoing')], overrides={3: 1})
    assert journeys[0]['closing'].id == 2


@pytest.fixture
def api():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    m.Base.metadata.create_all(engine)
    session = Session(engine)
    session.add_all([m.Operator(id=1, name='Принял'), m.Operator(id=2, name='Закрыл')])
    for row in [call(1), call(2, 24, True, 'outgoing', operator=2)]:
        session.add(m.Call(**vars(row), external_id=str(row.id), status='processed', analysis_progress=100, analysis_version=4))
    session.commit()
    user = SimpleNamespace(id=1, role='admin')
    m.app.dependency_overrides[m.db] = lambda: session
    m.app.dependency_overrides[m.current_user] = lambda: user
    client = TestClient(m.app)
    yield client, session, user
    client.close()
    m.app.dependency_overrides.clear()
    session.close()
    engine.dispose()


def test_api_default_window_and_cohort_dates(api):
    client, s, _ = api
    assert client.get('/api/conversion/window').json() == {'days': 2}
    result = client.get('/api/conversion/journeys?date_from=2026-12-01&date_to=2026-12-01').json()
    assert result['totals']['delayed'] == 1
    assert result['totals']['rate'] == 100
    assert result['operators'][1]['closed'] == 1
    result = client.get('/api/conversion/journeys?date_from=2026-12-02&date_to=2026-12-02&date_basis=conversion').json()
    assert result['totals']['converted'] == 1 and result['totals']['rate'] is None
    assert s.get(m.Call, 1).conversion_success is False


def test_window_validation_and_roles(api):
    client, _, user = api
    for value in (0, 91, True, 1.5, '3'):
        assert client.put('/api/conversion/window', json={'days': value}).status_code == 422
    assert client.put('/api/conversion/window', json={'days': 7}).status_code == 200
    user.role = 'supervisor'
    assert client.put('/api/conversion/window', json={'days': 4}).status_code == 403


def test_manual_exclusion_reset_and_reanalysis(api):
    client, s, _ = api
    assert client.put('/api/calls/2/journey', json={'source_call_id': None}).status_code == 200
    assert dataset(s)[0][0]['closing'] is None
    assert client.delete('/api/calls/2/journey').status_code == 200
    assert dataset(s)[0][0]['closing'].id == 2
    assert client.put('/api/calls/2/journey', json={'source_call_id': 2}).status_code == 422
    assert client.put('/api/calls/2/journey', json={'source_call_id': 1}).status_code == 200
    s.get(m.Call, 2).conversion_success = False
    s.commit()
    assert dataset(s)[0][0]['closing'] is None


def test_restricted_user_cannot_see_other_operator_link(api, monkeypatch):
    client, _, user = api
    monkeypatch.setitem(m.conversion_journeys.CTX, 'user_operator_ids', lambda u: {1})
    result = client.get('/api/calls/1/journey').json()['items'][0]
    assert result['closing_call_id'] is None
    assert result['closing_operator'] == '—'


def test_call_list_badges_and_closing_operator_filter(api):
    client, _, _ = api
    result = client.get('/api/calls?date_from=2026-12-01&date_to=2026-12-02').json()
    assert {r['id']: r['journey']['status'] for r in result} == {1: 'delayed', 2: 'closing'}
    result = client.get('/api/conversion/journeys?operator=2&operator_role=either&date_from=2026-12-01&date_to=2026-12-02').json()
    assert result['totals']['converted'] == 1


def test_migration_additive_and_idempotent():
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect
    spec = importlib.util.spec_from_file_location('journey_migration', Path(__file__).parents[1]/'migrations/versions/20261218_28_conversion_journeys.py')
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine('sqlite://')
    with engine.begin() as conn:
        conn.exec_driver_sql('CREATE TABLE calls (id INTEGER PRIMARY KEY)')
        conn.exec_driver_sql('INSERT INTO calls (id) VALUES (10)')
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()
            assert inspect(conn).has_table('conversion_overrides')
            assert conn.exec_driver_sql('SELECT id FROM calls').scalar() == 10
            migration.downgrade()
            assert not inspect(conn).has_table('conversion_overrides')
    engine.dispose()


def test_only_explicit_promise_enters_waiting():
    first, closing = call(1), call(2, 1, True, 'outgoing')
    first.callback_promised = False
    result, _ = build([first, closing])
    assert result[0]['status'] == 'unsuccessful'
    assert result[0]['closing'] is None
    result, _ = build([first, closing], task_links=[(1,2)], overrides={2:1})
    assert result[0]['closing'] is None


def test_non_target_callback_can_confirm_conversion():
    first, closing = call(1), call(2, 1, True, 'outgoing')
    closing.target = False
    result, _ = build([first, closing])
    assert result[0]['status'] == 'delayed'


def test_expired_evidence_and_unresolved_success():
    result, _ = build([call(1), call(2,1,False,'outgoing')])
    assert result[0]['status']=='expired'
    assert result[0]['last_contact'].id==2
    result, _ = build([call(1),call(2,1),call(3,2,True,'outgoing')])
    assert all(j['status']=='review' for j in result)


def test_pending_api_excludes_unpromised_and_closed(api):
    client,s,_=api
    s.add(m.Call(**vars(call(3)),external_id='pending',status='processed',analysis_progress=100,analysis_version=4))
    s.get(m.Call,3).started_at=datetime.utcnow()
    s.get(m.Call,3).callback_promised=False
    s.commit()
    assert client.get('/api/conversion/journeys?status=pending').json()['items']==[]
    s.get(m.Call,3).callback_promised=True
    s.commit()
    data=client.get('/api/conversion/journeys?status=pending').json()
    assert [r['source_call_id'] for r in data['items']]==[3]
    assert 'deadline_at' in data['items'][0]
    assert client.get('/api/calls/3/journey').json()['current_result'] is False


def test_cache_backfill_does_not_require_tasks_or_new_ai(api):
    import json
    from app.conversion_journeys import backfill_callback_promises
    client,s,_=api
    m.setset(s,'tasks_enabled','0')
    first=s.get(m.Call,1)
    first.callback_promised=None
    first.transcript='Оператор: Я уточню наличие и перезвоню вам через десять минут.'
    cb={'needed':True,'responsible_party':'operator','kind':'personal_callback','explicit_commitment':True,'confidence':.99,'evidence':'Я уточню наличие и перезвоню вам через десять минут.','reason':'Оператор обещал перезвонить'}
    m.deepseek_budget.metadata.create_all(s.get_bind())
    s.execute(m.deepseek_budget.cache.insert().values(key='verified',call_id=1,stage='verify_callback_task',payload=json.dumps({'choices':[{'message':{'content':json.dumps(cb)}}]})))
    s.commit()
    assert backfill_callback_promises(s)['confirmed']==1
    assert first.callback_promised is True
    assert client.get('/api/conversion/journeys?date_from=2026-12-01&date_to=2026-12-02').json()['totals']['delayed']==1


def test_promise_migration_preserves_existing_calls():
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec=importlib.util.spec_from_file_location('promise_migration',Path(__file__).parents[1]/'migrations/versions/20261218_29_callback_promise.py')
    migration=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine=create_engine('sqlite://')
    with engine.begin() as conn:
        conn.exec_driver_sql('CREATE TABLE calls (id INTEGER PRIMARY KEY)')
        conn.exec_driver_sql('INSERT INTO calls (id) VALUES (10)')
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()
            assert tuple(conn.exec_driver_sql('SELECT id,callback_promised,callback_evidence FROM calls').one())==(10,None,'')
            migration.downgrade()
            assert conn.exec_driver_sql('SELECT id FROM calls').scalar()==10
    engine.dispose()


def test_main_table_attributes_outgoing_success_to_source_operator_and_date(api):
    client,s,_=api
    s.get(m.Call,2).target=False
    s.get(m.Call,2).sale_amount=2050
    s.commit()
    data=client.get('/api/conversion?date_from=2026-12-01&date_to=2026-12-01').json()
    assert data['totals']['immediate_calls']==0
    assert data['totals']['delayed_calls']==data['totals']['converted_calls']==1
    assert data['totals']['conversion_rate']==100
    assert data['totals']['sale_amount']==2050
    rows={r['operator_id']:r for r in data['rows']}
    assert rows[1]['converted_calls']==1 and rows[2]['converted_calls']==0
    assert s.get(m.Call,1).conversion_success is False
    assert client.get('/api/conversion?date_from=2026-12-02&date_to=2026-12-02').json()['totals']['converted_calls']==0


def test_main_table_does_not_count_successful_incoming_closer_twice(api):
    client,s,_=api
    s.get(m.Call,2).direction='incoming'
    s.add(m.Call(**vars(call(3,25,True,phone='79990000001',operator=2)),external_id='new-sale',status='processed',analysis_progress=100,analysis_version=4))
    s.commit()
    data=client.get('/api/conversion?date_from=2026-12-01&date_to=2026-12-02').json()['totals']
    assert data['total_calls']==data['target_calls']==data['converted_calls']==2
    assert data['immediate_calls']==data['delayed_calls']==1
    data=client.get('/api/conversion?operator=2&date_from=2026-12-01&date_to=2026-12-02').json()['totals']
    assert data['converted_calls']==data['immediate_calls']==1 and data['delayed_calls']==0


def test_main_table_and_drilldown_filters_agree(api):
    client,s,_=api
    s.get(m.Call,2).direction='incoming'
    s.commit()
    period='date_from=2026-12-01&date_to=2026-12-02'
    assert client.get('/api/conversion?'+period+'&conversion=true').json()['totals']['converted_calls']==1
    assert client.get('/api/conversion?'+period+'&conversion=false').json()['totals']['total_calls']==0
    for kind,expected in [('all',[1]),('true',[1]),('immediate',[]),('delayed',[1]),('false',[])]:
        response=client.get('/api/calls?'+period+'&appeal_result='+kind)
        assert response.status_code==200
        assert [r['id'] for r in response.json()]==expected
    assert len(client.get('/api/calls?'+period).json())==2


def test_main_table_updates_after_window_manual_and_reanalysis_changes(api):
    client,s,_=api
    s.get(m.Call,2).started_at=START+timedelta(hours=36)
    s.commit()
    def converted(): return client.get('/api/conversion?date_from=2026-12-01&date_to=2026-12-02').json()['totals']['converted_calls']
    assert converted()==1
    client.put('/api/conversion/window',json={'days':1})
    assert converted()==0
    client.put('/api/conversion/window',json={'days':2})
    client.put('/api/calls/2/journey',json={'source_call_id':None})
    assert converted()==0
    client.delete('/api/calls/2/journey')
    assert converted()==1
    s.get(m.Call,2).status='processing';s.commit()
    assert converted()==0


def test_main_table_no_promise_and_repeat_closings(api):
    client,s,_=api
    s.add(m.Call(**vars(call(3,26,True,'outgoing')),external_id='repeat',status='processed',analysis_progress=100,analysis_version=4))
    s.commit()
    url='/api/conversion?date_from=2026-12-01&date_to=2026-12-02'
    assert client.get(url).json()['totals']['converted_calls']==1
    s.get(m.Call,1).callback_promised=False;s.commit()
    assert client.get(url).json()['totals']['converted_calls']==0


def test_conversion_export_matches_main_table_and_keeps_raw_call_result(api):
    client,s,user=api
    s.get(m.Call,2).direction='incoming';s.commit()
    filters={'date_from':'2026-12-01','date_to':'2026-12-02','conversion':'true'}
    query=m._export_query(s,user,'conversion',filters)
    ids=query.with_only_columns(m.Call.id).order_by(None)
    assert s.scalars(ids).all()==[1]
    totals,_=m.conversion_journeys.table_stats(s,query)
    assert totals['converted_calls']==totals['delayed_calls']==1
    row=list(m._export_call_rows(s,ids,'conversion',0,1,0,u=user))[0]
    assert row['conversion'] is True and row['delayed_conversion'] is True
    assert row['immediate_conversion'] is False
    assert row['closing_link'].endswith('/app/calls/2')
    assert s.get(m.Call,1).conversion_success is False


def test_source_access_counts_result_without_exposing_closing_link(api,monkeypatch):
    client,s,user=api
    monkeypatch.setattr(m,'user_operator_ids',lambda u:{1})
    monkeypatch.setitem(m.conversion_journeys.CTX,'user_operator_ids',lambda u:{1})
    data=client.get('/api/conversion?date_from=2026-12-01&date_to=2026-12-02').json()
    assert data['totals']['delayed_calls']==1
    assert [r['operator_id'] for r in data['rows']]==[1]
    ids=m.select(m.Call.id).where(m.Call.id==1)
    row=list(m._export_call_rows(s,ids,'conversion',0,1,0,u=user))[0]
    assert row['conversion'] is True and row['closing_link']==''


def test_group_filter_follows_source_not_closing_operator(api):
    client,s,_=api
    s.add_all([m.MangoGroup(id=1,mango_id='one',name='One'),m.MangoGroup(id=2,mango_id='two',name='Two')])
    s.add_all([m.OperatorGroup(operator_id=1,group_id=1),m.OperatorGroup(operator_id=2,group_id=2)])
    s.commit()
    data=client.get('/api/conversion?group_id=1&date_from=2026-12-01&date_to=2026-12-02').json()
    assert data['totals']['delayed_calls']==1


def test_links_only_matches_full_history_with_randomized_chains(api):
    """Pruning evidence must preserve links, ambiguity and manual reservations."""
    import random
    client, s, _ = api
    rng = random.Random(245)
    for i in range(3, 503):
        row = call(i, hours=rng.randrange(24*100), success=rng.choice([True, False, None]),
                   direction=rng.choice(['incoming', 'outgoing']),
                   phone=rng.choice(['79991112233', '89991112233', 'sip:79991112233@example.test',
                                     '79992223344', '100', 'anonymous']), operator=rng.choice([1, 2]))
        row.target = rng.choice([True, False, None])
        row.callback_promised = rng.choice([True, False, None])
        s.add(m.Call(**vars(row), external_id=str(i), status='processed', analysis_progress=100, analysis_version=4))
    s.commit()
    for days in [1, 2, 30, 90]:
        m.setset(s, 'conversion_window_days', str(days)); s.commit()
        for overrides in [False, True]:
            if overrides:
                s.add(m.ConversionOverride(closing_call_id=2, source_call_id=1, updated_at=START))
                s.add(m.ConversionOverride(closing_call_id=9, source_call_id=None, updated_at=START))
                s.commit()
            full, ambiguity = dataset(s)
            pruned, pruned_ambiguity = dataset(s, links_only=True)
            def links(rows):
                return [(j['source'].id, j['closing'].id, j['method']) for j in rows if j['status']=='delayed']
            assert links(full) == links(pruned)
            assert ambiguity == pruned_ambiguity
            if overrides:
                s.query(m.ConversionOverride).delete(); s.commit()


def test_links_only_keeps_cross_phone_manual_and_window_end(api):
    client, s, _ = api
    s.get(m.Call, 2).phone = '79990000001'
    s.get(m.Call, 2).started_at = START+timedelta(days=2)
    s.commit()
    assert client.put('/api/calls/2/journey', json={'source_call_id':1}).status_code==200
    assert dataset(s, links_only=True)[0][0]['closing'].id==2
    s.get(m.Call, 1).callback_promised=None; s.commit()
    assert dataset(s, links_only=True)==([], {})


def test_pagination_serializes_only_current_page_without_per_row_settings(api, monkeypatch):
    from sqlalchemy import event
    client, s, _ = api
    for i in range(3, 103):
        row=call(i, hours=i, success=True, phone=f'7999000{i:04d}')
        s.add(m.Call(**vars(row), external_id=str(i), status='processed', analysis_progress=100, analysis_version=4))
    s.commit()
    queries=[]
    serialized=[]
    original=m.conversion_journeys.serialize
    def counting(j, u, operators):
        serialized.append(j['source'].id)
        return original(j,u,operators)
    monkeypatch.setattr(m.conversion_journeys,'serialize',counting)
    def query(conn,cursor,statement,parameters,context,executemany): queries.append(statement)
    event.listen(s.get_bind(),'before_cursor_execute',query)
    try:
        response=client.get('/api/conversion/journeys?date_from=2026-12-01&date_to=2026-12-10&page=2')
    finally:
        event.remove(s.get_bind(),'before_cursor_execute',query)
    assert response.status_code==200
    data=response.json()
    assert data['totals']['appeals']==101 and data['totals']['converted']==101
    assert data['totals']['immediate']==100 and data['totals']['delayed']==1
    assert data['pages']==5 and data['page']==2
    assert len(data['items'])==len(serialized)==25
    assert [r['source_call_id'] for r in data['items']]==list(range(77,52,-1))
    assert len(queries)<20


def test_partial_promise_index_migration_preserves_rows(api):
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    _, s, _=api
    spec=importlib.util.spec_from_file_location('promise_index',Path(__file__).parents[1]/'migrations/versions/20261218_30_conversion_promise_index.py')
    migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
    with s.get_bind().begin() as conn:
        before=conn.exec_driver_sql('SELECT id FROM calls ORDER BY id').all()
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade();migration.upgrade();migration.downgrade()
        assert conn.exec_driver_sql('SELECT id FROM calls ORDER BY id').all()==before
