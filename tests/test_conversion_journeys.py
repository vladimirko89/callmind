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
                           direction=direction, phone=phone, operator_id=operator)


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
    assert client.get('/api/conversion/window').json() == {'days': 3}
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
