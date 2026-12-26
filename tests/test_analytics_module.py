"""Independent analytics HTTP app and real SQL aggregates on SQLite/PostgreSQL."""
import json
import os
from datetime import datetime, date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text, event, func
from sqlalchemy.orm import sessionmaker

from app.core.database import db
from app.models import Base, Call, User, Operator, MangoGroup, OperatorGroup, Report, ReportCall, Task, Trigger, Notification, Script, ScriptScore
from app.modules.identity.auth import token
from app.modules.settings.service import getset, setset
from app.modules.analytics import appeals, cache, daily, metrics, statistics, views as analytics_views
from app.modules.analytics.api import create_router
from app.modules.analytics.dependencies import AnalyticsDependencies
from app.modules.analytics.models import DailyCallStat
from app.modules.analytics.service import AnalyticsService, CONVERSION_PROMPT_KEYS
from app.modules.analytics.queries import report_filtered_query
from app.modules.calls.models import MissedCall
from app.modules.calls.queries import CallQueries

PERIOD = {'date_from': '2026-09-15', 'date_to': '2026-09-16'}
POSTGRES = pytest.mark.skipif(not os.getenv('CALLMIND_TEST_POSTGRES_URL'), reason='Requires PostgreSQL date extraction/aggregate SQL')


@pytest.fixture
def analytics(tmp_path):
    url = os.getenv('CALLMIND_TEST_POSTGRES_URL')
    admin_engine = None
    if url:
        schema = 'analytics_test_' + uuid4().hex
        admin_engine = create_engine(url)
        with admin_engine.begin() as conn:
            conn.execute(text('CREATE SCHEMA ' + schema))
        engine = create_engine(url, connect_args={'options': '-csearch_path=' + schema})
    else:
        engine = create_engine('sqlite:///' + (tmp_path / 'analytics.sqlite3').as_posix(), connect_args={'check_same_thread': False})
    sessions = sessionmaker(engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    with sessions() as s:
        ops = [Operator(name=name, analysis_enabled=name != 'Disabled') for name in ['Anna', 'Boris', 'Hidden', 'Disabled', 'Ungrouped']]
        groups = [MangoGroup(mango_id='enabled', name='Enabled'), MangoGroup(mango_id='hidden', name='Hidden', enabled=False)]
        s.add_all(ops + groups); s.flush()
        s.add_all([OperatorGroup(operator_id=o.id, group_id=groups[0 if i in (0, 1, 3) else 1].id) for i, o in enumerate(ops[:4])])
        users = [User(email=role+'@example.test', name=role, role=role, active=True, password_hash='unused',
                      permissions_json=json.dumps({'operator_ids': [ops[0].id]})) for role in ['admin', 'supervisor', 'analyst']]
        s.add_all(users)
        def call(name, op, **extra):
            values = dict(external_id=name, operator_id=op.id, started_at=datetime(2026, 9, 15, 10),
                          phone='79990000001', direction='incoming', duration=60, target=True, quality_eligible=True,
                          custom_score=8, status='processed', analysis_progress=100, analysis_version=4,
                          transcript='Long transcript must not be loaded by aggregates', topic='Заказ / заявка')
            values.update(extra)
            row = Call(**values); s.add(row); s.flush(); return row
        source = call('source', ops[0], callback_promised=True)
        closing = call('closing', ops[1], started_at=datetime(2026, 9, 15, 11), direction='outgoing',
                       custom_score=6, conversion_success=True, sale_amount=123.45, upsell_offered=True, upsell_success=True,
                       conversion_context_json=json.dumps({'source_call_id': source.id, 'same_request': True, 'action': 'order_completion'}))
        no_speech = call('silence', ops[0], status='no_speech', target=False, quality_eligible=False, duration=20, custom_score=0)
        pending = call('pending', ops[0], status='processing', analysis_progress=40, analysis_version=1,
                       custom_score=2, conversion_success=True, sale_amount=999, phone='79990000002')
        negative = call('negative', ops[1], custom_score=10, emotion_score=-1, phone='79990000003')
        for i in (2, 3, 4): call('excluded-'+str(i), ops[i], custom_score=100, conversion_success=True, phone=str(79990000100+i))
        prior = call('prior', ops[0], started_at=datetime(2026, 9, 13, 10), conversion_success=True)
        report = Report(name='Matched', description='Fixture'); empty = Report(name='Empty', description='Fixture')
        system = Report(name='System', description='Fixture', system=True)
        script = Script(name='Sales', text='Fixture')
        trigger = Trigger(name='Trigger', description='Fixture')
        s.add_all([report, empty, system, script, trigger]); s.flush()
        s.add_all([ReportCall(report_id=report.id, call_id=source.id), ReportCall(report_id=report.id, call_id=closing.id),
                   ReportCall(report_id=system.id, call_id=source.id),
                   Task(call_id=source.id, operator_id=ops[0].id, title='Contact', status='active'),
                   Task(call_id=closing.id, operator_id=ops[1].id, title='Done', status='done'),
                   Notification(call_id=source.id, trigger_id=trigger.id, title='Unread', body='Fixture'),
                   Notification(call_id=closing.id, trigger_id=trigger.id, title='Read', body='Fixture', read=True),
                   Notification(call_id=source.id, title='Service', body='Ignored'),
                   ScriptScore(script_id=script.id, call_id=source.id, score=90, conversion_success=False),
                   ScriptScore(script_id=script.id, call_id=closing.id, score=60, conversion_success=True)])
        setset(s, 'conversion_enabled', '1'); setset(s, 'mango_include_ungrouped', '0')
        s.commit()
        tokens = {u.role: token(u) for u in users}
        ids = SimpleNamespace(anna=ops[0].id, boris=ops[1].id, hidden=ops[2].id, group=groups[0].id,
                              hidden_group=groups[1].id, source=source.id, closing=closing.id, pending=pending.id,
                              negative=negative.id, prior=prior.id, script=script.id, report=report.id, system=system.id)
    service = AnalyticsService(AnalyticsDependencies(
        prompt_section=lambda s, k: getset(s, k, 'Default '+k),
        prompt_meta={k: {'label': k} for k in CONVERSION_PROMPT_KEYS}))
    def session_dependency():
        with sessions() as s: yield s
    app = FastAPI(); app.include_router(create_router(service)); app.dependency_overrides[db] = session_dependency
    client = TestClient(app); client.cookies.set('session', tokens['admin'])
    cache._API_CACHE.clear(); cache._CHARTS_CACHE.clear()
    try:
        yield SimpleNamespace(client=client, sessions=sessions, engine=engine, service=service, ids=ids, tokens=tokens)
    finally:
        client.close(); cache._API_CACHE.clear(); cache._CHARTS_CACHE.clear(); engine.dispose()
        if admin_engine:
            with admin_engine.begin() as conn: conn.execute(text('DROP SCHEMA ' + schema + ' CASCADE'))
            admin_engine.dispose()


def get(analytics, path, **params):
    response = analytics.client.get(path, params={**PERIOD, **params})
    assert response.status_code == 200, response.text
    return response.json()


def test_statistics_analysis_and_time_filters(analytics):
    base = get(analytics, '/api/charts', group_id=analytics.ids.group)
    assert 'Заказ / заявка' in base['available_topics']
    selected = get(analytics, '/api/charts', group_id=analytics.ids.group,
                   topic='Заказ / заявка', target='true', emotion='negative',
                   conversion='false', min_score=9, max_score=10, weekday=2, hour=13, hour_to=14)
    assert selected['metrics']['calls'] == 1
    assert selected['metrics']['missed'] == 0
    assert selected['heatmap'] == [{'weekday': 2, 'hour': 13, 'count': 1}]
    assert get(analytics, '/api/charts', group_id=analytics.ids.group, conversion='true')['metrics']['calls'] == 1
    assert get(analytics, '/api/charts', group_id=analytics.ids.group, target='false')['metrics']['calls'] == 0
    assert get(analytics, '/api/charts', group_id=analytics.ids.group, hour=14)['metrics']['calls'] == 1
    for params in ({'weekday': 8}, {'hour': 15, 'hour_to': 14}, {'min_score': 8, 'max_score': 4},
                   {'emotion': 'unknown'}, {'target': 'invalid'}):
        assert analytics.client.get('/api/charts', params={**PERIOD, **params}).status_code == 422
    analytics.client.cookies.set('session', analytics.tokens['analyst'])
    assert get(analytics, '/api/charts', target='true')['metrics']['calls'] == 1


def test_statistics_counts_missed_callbacks_clients_and_direction(analytics):
    with analytics.sessions() as s:
        s.get(Call, analytics.ids.closing).recording_id = 'callback-recording'
        s.add_all([
            MissedCall(provider='mango', external_key='statistics-callback', phone='79990000001',
                       operator_id=analytics.ids.anna, started_at=datetime(2026, 9, 15, 10, 30)),
            MissedCall(provider='mango', external_key='statistics-no-callback', phone='79990000004',
                       operator_id=analytics.ids.boris, started_at=datetime(2026, 9, 15, 12)),
        ])
        s.commit()
    data = get(analytics, '/api/charts', group_id=analytics.ids.group)
    m = data['metrics']
    assert (m['calls'], m['total_calls'], m['processed'], m['no_speech']) == (5, 7, 3, 1)
    assert (m['target'], m['non_target'], m['converted']) == (3, 0, 1)
    assert (m['missed'], m['missed_with_callback'], m['missed_without_callback']) == (2, 1, 1)
    assert (m['minutes'], m['clients']) == (4.3, 4)
    assert data['funnel']['success'] == data['upsell']['success'] == 1
    assert data['funnel']['total_calls'] == data['upsell']['total_calls'] == 7
    assert {row['key']: row['count'] for row in data['emotion']} == {'negative': 1, 'neutral': 2, 'positive': 0}
    assert sorted(data['heatmap'], key=lambda x: x['hour']) == [
        {'weekday': 2, 'hour': 13, 'count': 4}, {'weekday': 2, 'hour': 14, 'count': 1}]
    assert 'anomalies' not in data
    outgoing = get(analytics, '/api/charts', group_id=analytics.ids.group, direction='outgoing')
    assert (outgoing['metrics']['calls'], outgoing['metrics']['missed'], outgoing['metrics']['total_calls']) == (1, 0, 1)
    assert outgoing['metrics']['clients'] == 1
    anna = get(analytics, '/api/charts', group_id=analytics.ids.group,
               operator_ids=str(analytics.ids.anna))
    assert (anna['metrics']['calls'], anna['metrics']['missed']) == (3, 1)
    analytics.client.cookies.set('session', analytics.tokens['analyst'])
    forbidden = get(analytics, '/api/charts', group_id=analytics.ids.group,
                    operator_ids=str(analytics.ids.boris))
    assert forbidden['metrics']['total_calls'] == 0


def test_statistics_includes_unassigned_missed_only_for_global_admin_and_supervisor(analytics):
    with analytics.sessions() as s:
        s.add(MissedCall(provider='mango', external_key='unassigned', phone='79990000006',
                         operator_id=None, started_at=datetime(2026, 9, 15, 12)))
        s.commit()

    for role in ('admin', 'supervisor'):
        analytics.client.cookies.set('session', analytics.tokens[role])
        global_metrics = get(analytics, '/api/charts')['metrics']
        assert global_metrics['missed'] == 1
        assert global_metrics['total_calls'] == global_metrics['calls'] + 1
        assert global_metrics['clients'] == 4
        assert get(analytics, '/api/charts', group_id=analytics.ids.group)['metrics']['missed'] == 0
        assert get(analytics, '/api/charts', operator_ids=str(analytics.ids.anna))['metrics']['missed'] == 0
        assert get(analytics, '/api/charts', direction='outgoing')['metrics']['missed'] == 0

    analytics.client.cookies.set('session', analytics.tokens['analyst'])
    assert get(analytics, '/api/charts')['metrics']['missed'] == 0


def test_statistics_and_call_drilldown_use_the_same_moscow_day_and_hour(analytics):
    with analytics.sessions() as s:
        row = Call(external_id='near-midnight', operator_id=analytics.ids.anna,
                   started_at=datetime(2026, 9, 15, 22, 30), phone='79990000005',
                   direction='incoming', duration=60, status='processed', analysis_progress=100,
                   analysis_version=4, target=True)
        s.add(row); s.commit(); call_id = row.id
    day = get(analytics, '/api/charts', date_from='2026-09-16', date_to='2026-09-16',
              group_id=analytics.ids.group)
    assert day['metrics']['calls'] == day['daily'][0]['calls'] == 1
    assert day['heatmap'] == [{'weekday': 3, 'hour': 1, 'count': 1}]
    query = CallQueries(apply_group_filter=lambda stmt, s, group_id: stmt,
                        keyword_call_ids=lambda *args, **kwargs: [])
    with analytics.sessions() as s:
        stmt = query.filtered_calls_query(date_from='2026-09-16', date_to='2026-09-16',
                                          weekday=3, hour=1, tz='msk', s=s)
        assert [x.id for x in s.scalars(stmt)] == [call_id]


def test_dashboard_keeps_eligibility_readiness_group_and_notification_formulas(analytics):
    data = get(analytics, '/api/dashboard')
    assert (data['total'], data['avg'], data['notifications']) == (5, 6.5, 1)
    rows = {r['id']: r for r in data['operators']}
    assert set(rows) == {analytics.ids.anna, analytics.ids.boris}
    assert (rows[analytics.ids.anna]['count'], rows[analytics.ids.anna]['custom_score'], rows[analytics.ids.anna]['conversion_rate']) == (3, 5, 0)
    assert rows[analytics.ids.boris]['conversion_rate'] == 50
    assert get(analytics, '/api/dashboard', target='true')['total'] == 3
    analytics.client.cookies.set('session', analytics.tokens['analyst'])
    assert get(analytics, '/api/dashboard')['total'] == 3
    assert get(analytics, '/api/dashboard', operator=analytics.ids.boris)['total'] == 0


def test_conversion_separates_call_success_from_source_appeal_and_ignores_pending_analysis(analytics):
    data = get(analytics, '/api/conversion')
    assert data['totals'] == dict(total_calls=5, target_calls=3, converted_calls=1, upsell_offered=1, upsell_success=1, sale_amount=123.45, conversion_rate=33.3)
    appeal = next(x for x in data['appeals']['items'] if x['id'] == analytics.ids.source)
    assert appeal['call_ids'] == [analytics.ids.source, analytics.ids.closing]
    assert appeal['source_operator_id'] == analytics.ids.anna and appeal['closing_operator_id'] == analytics.ids.boris
    call_only = get(analytics, '/api/conversion', include_appeals='false')
    assert 'appeals' not in call_only and call_only['totals'] == data['totals']
    assert get(analytics, '/api/conversion', direction='outgoing')['totals']['conversion_rate'] == 100


def test_appeal_export_cutoff_keeps_later_resolution_without_loading_transcripts(analytics):
    with analytics.sessions() as s:
        user = s.scalar(select(User).where(User.role == 'admin'))
        data = appeals.response(s, user, {**PERIOD, 'direction': 'incoming'}, datetime(2026, 9, 17), cutoff_call_id=analytics.ids.source)
        assert data['totals']['total_appeals'] == 1 and data['totals']['converted_appeals'] == 1
        assert data['items'][0]['closing_call_id'] == analytics.ids.closing
        user = s.scalar(select(User).where(User.role == 'analyst'))
        restricted = appeals.response(s, user, PERIOD, datetime(2026, 9, 17))
        assert all(analytics.ids.closing not in item['call_ids'] for item in restricted['items'])


def test_report_analytics_uses_ready_cohort_and_excludes_system_reports(analytics):
    data = get(analytics, '/api/reports/analytics')
    assert data['total_calls'] == data['all_calls'] == 3
    assert data['tasks']['total'] == 2 and data['notifications']['total'] == 2
    assert data['notifications']['read'] == data['notifications']['unread'] == 1
    assert data['conversion'] == {'count': 1, 'pct': 33.3}
    rows = {r['id']: r for r in data['reports']}
    assert rows[analytics.ids.report]['count'] == 2 and rows[analytics.ids.report]['pct'] == 66.7
    assert analytics.ids.system not in rows
    analytics.client.cookies.set('session', analytics.tokens['analyst'])
    assert get(analytics, '/api/reports/analytics')['all_calls'] == 1


def test_script_abc_keeps_grades_and_empty_results(analytics):
    data = get(analytics, f'/api/scripts/{analytics.ids.script}/abc')
    assert (data['calls'], data['converted'], data['conversion_rate'], data['grade']) == (2, 1, 50, 'B')
    assert [(r['operator'], r['grade'], r['avg_script_score']) for r in data['operators']] == [('Boris', 'A', 60), ('Anna', 'C', 90)]
    empty = get(analytics, f'/api/scripts/{analytics.ids.script}/abc', operator_ids=str(analytics.ids.hidden))
    assert empty['calls'] == 0 and empty['grade'] == 'C'
    assert analytics.client.get('/api/scripts/999999/abc').status_code == 404


@pytest.mark.parametrize('path', ['/api/dashboard', '/api/conversion', '/api/reports/analytics'])
def test_cache_retains_ttl_and_isolation_between_users_and_filters(analytics, monkeypatch, path):
    clock = SimpleNamespace(value=100.0)
    monkeypatch.setattr(analytics_views, 'time', SimpleNamespace(monotonic=lambda: clock.value))
    key = 'total' if path.endswith('dashboard') else ('all_calls' if path.endswith('analytics') else 'total_calls')
    def total(data): return data['totals'][key] if path.endswith('conversion') else data[key]
    initial = get(analytics, path)
    with analytics.sessions() as s:
        s.add(Call(external_id='cache-new', operator_id=analytics.ids.anna, started_at=datetime(2026, 9, 15),
                   status='processed', analysis_progress=100, analysis_version=4)); s.commit()
    assert get(analytics, path) == initial
    analytics.client.cookies.set('session', analytics.tokens['analyst'])
    assert total(get(analytics, path)) < total(initial)+1
    analytics.client.cookies.set('session', analytics.tokens['admin'])
    assert total(get(analytics, path, direction='outgoing')) == 1
    clock.value = 281
    assert total(get(analytics, path)) == total(initial)+1


@pytest.mark.parametrize('path,params', [
    ('/api/charts', {'date_from': 'bad'}), ('/api/charts', {'date_from': '2026-09-17'}),
    ('/api/charts', {'date_from': '2020-01-01'}), ('/api/charts', {'operator_ids': 'bad'}),
    ('/api/conversion', {'operator_ids': 'bad'}), ('/api/conversion', {'appeal_state': 'bad'}),
    ('/api/reports/analytics', {'date_from': 'bad'}), ('/api/dashboard', {'date_from': 'bad'}),
])
def test_invalid_filters_keep_422(analytics, path, params):
    assert analytics.client.get(path, params={**PERIOD, **params}).status_code == 422


def test_auth_section_permissions_and_feature_toggle_are_enforced_before_cache(analytics):
    for path in ['/api/conversion', '/api/reports/analytics']: get(analytics, path)
    with analytics.sessions() as s:
        user = s.scalar(select(User).where(User.role == 'analyst'))
        user.permissions_json = json.dumps({'sections': {'charts': False, 'conversion': False, 'reports': False}})
        s.commit()
    analytics.client.cookies.set('session', analytics.tokens['analyst'])
    for path in ['/api/charts', '/api/conversion', '/api/reports/analytics', '/api/conversion/prompts']:
        assert analytics.client.get(path, params=PERIOD).status_code == 403
    analytics.client.cookies.set('session', analytics.tokens['admin'])
    with analytics.sessions() as s: setset(s, 'conversion_enabled', '0'); s.commit()
    assert analytics.client.get('/api/conversion', params=PERIOD).status_code == 404
    analytics.client.cookies.clear()
    for path in ['/api/dashboard', '/api/charts', '/api/conversion', '/api/conversion/prompts', '/api/reports/analytics', f'/api/scripts/{analytics.ids.script}/abc']:
        assert analytics.client.get(path).status_code == 401
    assert analytics.client.post('/api/conversion/prompts', json={}).status_code == 401


def test_prompt_configuration_uses_explicit_owner_and_preserves_role_validation(analytics):
    assert analytics.client.get('/api/conversion/prompts').json()['prompts']['prompt_conversion'] == 'Default prompt_conversion'
    analytics.client.cookies.set('session', analytics.tokens['supervisor'])
    assert analytics.client.post('/api/conversion/prompts', json={'prompt_conversion': ' Custom '}).status_code == 200
    assert analytics.client.get('/api/conversion/prompts').json()['prompts']['prompt_conversion'] == 'Custom'
    for payload, status in [({'conversion_enabled': '0'}, 403), ({'conversion_chain_calls': 3}, 403), ({'prompt_conversion': 7}, 422)]:
        assert analytics.client.post('/api/conversion/prompts', json=payload).status_code == status
    analytics.client.cookies.set('session', analytics.tokens['admin'])
    assert analytics.client.post('/api/conversion/prompts', json={'conversion_chain_calls': 3}).status_code == 422
    with analytics.sessions() as s: assert getset(s, 'prompt_conversion') == 'Custom'


def test_report_date_boundaries_keep_moscow_calendar_days(analytics):
    with analytics.sessions() as s:
        for name, when in [('before', datetime(2026, 9, 14, 20, 59, 59)), ('start', datetime(2026, 9, 14, 21)),
                           ('last', datetime(2026, 9, 15, 20, 59, 59)), ('end', datetime(2026, 9, 15, 21))]:
            s.add(Call(external_id=name, operator_id=analytics.ids.anna, started_at=when, status='processed', analysis_progress=100, analysis_version=4))
        s.commit()
        ids = report_filtered_query(s, date_from='2026-09-15', date_to='2026-09-15')
        names = set(s.scalars(select(Call.external_id).where(Call.id.in_(ids))))
        assert {'start', 'last'} <= names and not {'before', 'end'} & names


def test_default_period_preserves_partial_dates_and_moscow_today(monkeypatch):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None): return datetime(2026, 12, 24, 0, 15, tzinfo=tz)
    monkeypatch.setattr(metrics, 'datetime', FrozenDateTime)
    assert metrics.default_analytics_period() == ('2026-11-25', '2026-12-24')
    assert metrics.default_analytics_period('', '2026-09-15') == ('', '2026-09-15')


def test_empty_aggregates_remain_zero_without_reading_transcripts(analytics):
    statements = []
    def capture(conn, cursor, statement, params, context, many): statements.append(statement)
    event.listen(analytics.engine, 'before_cursor_execute', capture)
    try:
        for path in ['/api/dashboard', '/api/conversion', '/api/reports/analytics']:
            data = get(analytics, path, date_from='2020-01-01', date_to='2020-01-02')
            if path.endswith('dashboard'): assert data['total'] == data['avg'] == 0
            elif path.endswith('conversion'): assert data['totals']['target_calls'] == 0 and data['appeals']['totals']['appeal_conversion_rate'] is None
            else: assert data['all_calls'] == data['tasks']['total'] == data['notifications']['total'] == 0
        # Also exercise a populated cohort, where ORM loading of Call would detoast transcripts.
        for path in ['/api/dashboard', '/api/conversion', '/api/reports/analytics']: get(analytics, path)
        assert not any('calls.transcript' in sql.lower() for sql in statements)
    finally: event.remove(analytics.engine, 'before_cursor_execute', capture)


@POSTGRES
def test_postgres_daily_refresh_is_idempotent_bounded_and_feeds_charts(analytics):
    with analytics.sessions() as s:
        assert daily.refresh_daily_call_stats(s, [date(2026, 9, 13), date(2026, 9, 15)]) == 2
        count = s.scalar(select(func.count(DailyCallStat.id)))
        assert daily.refresh_daily_call_stats(s, [date(2026, 9, 15)]) == 1
        assert s.scalar(select(func.count(DailyCallStat.id))) == count
        assert s.scalar(select(func.sum(DailyCallStat.calls)).where(DailyCallStat.day == date(2026, 9, 13))) == 1
    data = get(analytics, '/api/charts', group_id=analytics.ids.group)
    assert data['metrics']['calls'] == 5 and data['metrics']['quality'] == 6.5
    assert data['metrics']['converted'] == 1 and data['metrics']['conversion_rate'] == 33.3
    assert [row['calls'] for row in data['daily']] == [5, 0]
    assert sorted(data['heatmap'], key=lambda x: x['hour']) == [{'weekday': 2, 'hour': 13, 'count': 4}, {'weekday': 2, 'hour': 14, 'count': 1}]
    assert data['comparison']['total_calls'] == {'current': 5, 'previous': 1, 'change_pct': 400}
    assert 'anomalies' not in data
    analytics.client.cookies.set('session', analytics.tokens['analyst'])
    restricted = get(analytics, '/api/charts', group_id=analytics.ids.group)
    assert restricted['metrics']['calls'] == 3 and restricted['daily'][0]['calls'] == 3


@POSTGRES
def test_postgres_charts_cache_ttl_and_operator_filter(analytics, monkeypatch):
    clock = SimpleNamespace(value=100.0)
    monkeypatch.setattr(statistics, 'time', SimpleNamespace(monotonic=lambda: clock.value))
    initial = get(analytics, '/api/charts', operator_ids=str(analytics.ids.anna))
    assert initial['metrics']['calls'] == 3
    with analytics.sessions() as s:
        s.get(Call, analytics.ids.pending).duration = 999; s.commit()
    assert get(analytics, '/api/charts', operator_ids=str(analytics.ids.anna)) == initial
    assert get(analytics, '/api/charts', operator_ids=str(analytics.ids.boris))['metrics']['calls'] == 2
    clock.value = 161
    assert get(analytics, '/api/charts', operator_ids=str(analytics.ids.anna))['metrics']['duration'] == 1079


def test_statistics_summary_matches_full_without_callback_queries(analytics):
    statements=[]
    with analytics.sessions() as s:
        engine=s.get_bind()
    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)
    event.listen(engine, 'before_cursor_execute', capture)
    try:
        summary=get(analytics, '/api/charts', part='summary', group_id=analytics.ids.group)
    finally:
        event.remove(engine, 'before_cursor_execute', capture)
    full=get(analytics, '/api/charts', group_id=analytics.ids.group)
    assert summary['period']['date_from']==full['period']['date_from']
    assert summary['available_operators']==full['available_operators']
    assert summary['available_topics']==full['available_topics']
    for key in ('calls','total_calls','missed','processed','target','non_target','duration','minutes','quality'):
        assert summary['metrics'][key]==full['metrics'][key]
    assert 'daily' not in summary
    assert not any('EXISTS (SELECT' in sql.upper() for sql in statements)
    assert analytics.client.get('/api/charts',params={**PERIOD,'part':'invalid'}).status_code==422
