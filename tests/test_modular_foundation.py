"""Import boundaries and shared dependency identity during the staged migration."""
import os
import subprocess
import sys

from app import main as legacy
from app import models
from app.core import database
from app.modules.identity import auth
from app.modules.settings import service as settings
from app.modules.exports.models import ExportJob


def test_legacy_and_module_imports_share_models_engine_and_dependencies():
    assert legacy.engine is database.engine
    assert legacy.SessionLocal is database.SessionLocal
    assert legacy.Base is models.Base is database.Base
    assert legacy.Call is models.Call
    assert legacy.ExportJob is models.ExportJob is ExportJob
    assert legacy.current_user is auth.current_user
    assert legacy.db is database.db
    assert legacy.getset is settings.getset
    assert legacy.setset is settings.setset


def test_modules_can_be_imported_without_app_or_database_connection(tmp_path):
    database_file = tmp_path / 'must-not-be-created.sqlite3'
    code = '''
import sys
from pathlib import Path
from unittest.mock import patch
from sqlalchemy.engine import Engine

with patch.object(Engine, 'connect', side_effect=AssertionError('unexpected DB access')):
    from app.core import config, database
    from app import models, bootstrap
    from app.modules.identity import auth, access, activity
    from app.modules.settings import service
    from app.modules.exports import api, worker
    from app.modules.tasks import api as task_api, service as task_service
    from app.modules.notifications import api as notification_api, triggers, trigger_api, telegram, telegram_api
    from app.modules.calls import api as call_api, queries, service as call_service, retention, storage
    from app.modules.operators import api as operator_api, policy, catalog, profiles, worker as profile_worker
    from app.modules.analytics import api as analytics_api, service as analytics_service, metrics, queries as report_queries, daily, appeals
    from app.modules.reports import api as report_api, billing, classification, queue, worker as report_worker
    from app import conversion_appeals
    assert 'app.main' not in sys.modules
    assert models.ExportJob.metadata is database.Base.metadata
    assert task_service.Task is models.Task
    assert triggers.Notification is models.Notification
    assert telegram.Base.metadata is not database.Base.metadata
    assert call_service.Call is models.Call
    assert call_service.Folder is models.Folder
    assert profiles.OperatorProfile is models.OperatorProfile
    assert policy.Operator is models.Operator
    assert analytics_service.DailyCallStat is models.DailyCallStat
    assert conversion_appeals.response is appeals.response
    assert classification.Report is models.Report
    assert report_worker.HistoricalReportOrder is models.HistoricalReportOrder
assert not Path(sys.argv[1]).exists()
'''
    result = subprocess.run(
        [sys.executable, '-c', code, str(database_file)],
        cwd=legacy.BASE, env={**os.environ, 'DATABASE_URL': 'sqlite:///' + database_file.as_posix()},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_exports_are_registered_once_and_use_the_shared_auth_dependency():
    routes = [r for r in legacy.app.routes if r.path.startswith('/api/exports')]
    assert len(routes) == 5
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == 5
    for route in routes:
        calls = {dependency.call for dependency in route.dependant.dependencies}
        assert auth.current_user in calls
        assert database.db in calls


def test_task_and_notification_routes_use_shared_dependencies_once():
    prefixes = ('/api/tasks', '/api/notifications', '/api/triggers', '/api/telegram')
    routes = [r for r in legacy.app.routes if r.path.startswith(prefixes) or r.path == '/api/calls/{cid}/auto-task']
    assert len(routes) == 23
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == len(routes)
    for route in routes:
        assert route.endpoint.__module__.startswith(('app.modules.tasks.', 'app.modules.notifications.'))
        calls = {dependency.call for dependency in route.dependant.dependencies}
        assert database.db in calls
        assert calls.intersection({auth.current_user, auth.manager, auth.admin})


def test_call_routes_use_shared_dependencies_once():
    routes = [r for r in legacy.app.routes if getattr(getattr(r, 'endpoint', None), '__module__', '') == 'app.modules.calls.api']
    assert len(routes) == 14
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == len(routes)
    for route in routes:
        calls = {dependency.call for dependency in route.dependant.dependencies}
        assert database.db in calls
        assert calls.intersection({auth.current_user, auth.manager, auth.admin})
    from app.modules.calls.models import Call, MissedCall, Folder, ClientNote
    assert (legacy.Call, legacy.MissedCall, legacy.Folder, legacy.ClientNote) == (Call, MissedCall, Folder, ClientNote)


def test_operator_routes_and_policy_are_shared_and_registered_once():
    routes = [r for r in legacy.app.routes if getattr(getattr(r, 'endpoint', None), '__module__', '') == 'app.modules.operators.api']
    assert len(routes) == 9
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == len(routes)
    for route in routes:
        calls = {dependency.call for dependency in route.dependant.dependencies}
        assert database.db in calls
        assert calls.intersection({auth.current_user, auth.manager, auth.admin})
    from app.modules.operators import policy, profiles
    assert legacy.apply_group_filter is policy.apply_group_filter
    assert legacy.group_operator_ids is policy.group_operator_ids
    assert legacy.calls_service.queries.apply_group_filter is policy.apply_group_filter
    assert legacy.enqueue_operator_profile_job is profiles.enqueue_operator_profile_job


def test_analytics_routes_share_caches_models_and_queries_with_existing_domains():
    from app.modules.analytics import cache, models as analytics_models, metrics, queries, appeals, daily
    routes = [r for r in legacy.app.routes if getattr(getattr(r, 'endpoint', None), '__module__', '') == 'app.modules.analytics.api']
    assert len(routes) == 7
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == 7
    for route in routes:
        calls = {dependency.call for dependency in route.dependant.dependencies}
        assert database.db in calls
        assert calls.intersection({auth.current_user, auth.manager})
    assert legacy._API_CACHE is cache._API_CACHE
    assert legacy._CHARTS_CACHE is cache._CHARTS_CACHE
    assert legacy.DailyCallStat is analytics_models.DailyCallStat
    assert legacy.default_analytics_period is metrics.default_analytics_period
    assert legacy.report_filtered_query is queries.report_filtered_query
    assert legacy.refresh_daily_call_stats is daily.refresh_daily_call_stats
    assert legacy.exports_service.queries.appeal_response is appeals.response
    assert legacy.operators_service.dependencies.clear_api_cache.__self__ is cache._API_CACHE
    assert legacy.operators_service.dependencies.clear_charts_cache.__self__ is cache._CHARTS_CACHE
    paths = [getattr(r, 'path', '') for r in legacy.app.routes]
    assert paths.index('/api/reports/analytics') < paths.index('/api/reports/{rid}')


def test_report_routes_and_models_are_canonical_and_registered_once():
    from app.modules.reports import models as report_models, queue, policy, service
    routes = [r for r in legacy.app.routes if getattr(getattr(r, 'endpoint', None), '__module__', '') == 'app.modules.reports.api']
    assert len(routes) == 14
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == 14
    for route in routes:
        calls = {dependency.call for dependency in route.dependant.dependencies}
        assert database.db in calls
        assert calls.intersection({auth.current_user, auth.manager, auth.admin})
    for name in ['Report', 'ReportCall', 'HistoricalReportOrder', 'HistoricalReportOrderCall', 'ReportClassificationJob']:
        assert getattr(legacy, name) is getattr(models, name) is getattr(report_models, name)
    assert legacy.enqueue_report_classification is queue.enqueue_report_classification
    assert legacy.monitored_reports_for_call is queue.monitored_reports_for_call
    assert legacy.require_report_capacity is policy.require_report_capacity
    assert legacy.report_filtered_query is service.report_filtered_query
    assert legacy.report_classifier.billing is legacy.report_billing is legacy.reports_service.billing
    paths = [getattr(r, 'path', '') for r in legacy.app.routes]
    for path in ['/api/reports/analytics', '/api/reports/creation-info', '/api/reports/historical/statuses']:
        assert paths.index(path) < paths.index('/api/reports/{rid}')
