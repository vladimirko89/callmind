"""Dependency identity, independent assembly and the assembled HTTP contract."""
import asyncio
import os
import subprocess
import sys
from dataclasses import FrozenInstanceError, fields
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app import main as legacy
from app.core.database import db
from app.modules.application import composition
from app.modules.application.routes import RouteDependencies
from app.modules.application.services import ApplicationServices
from app.modules.settings.service import conversion_enabled
from test_reports_module import reports


@pytest.fixture
def assembled(monkeypatch):
    initialize=Mock();monkeypatch.setattr(composition,'initialize_runtime',initialize)
    with patch.object(Engine,'connect',side_effect=AssertionError('unexpected database connection')), \
         patch.object(asyncio,'create_task',side_effect=AssertionError('unexpected background task')):
        result=composition.build_application()
    initialize.assert_called_once_with()
    return result


def route_contract(app):
    return [(type(route).__name__,route.path,route.name,tuple(sorted(getattr(route,'methods',[]) or []))) for route in app.routes]


def test_entry_point_retains_every_compatibility_binding_and_module_identity():
    assert legacy.__name__=='app.main' and legacy.__spec__.name=='app.main'
    assert legacy.app is legacy._composition.app
    for name,value in legacy._composition.exports.items():assert getattr(legacy,name) is value,name
    from app.main import Call, _ANALYZE_LOCK, _ACTIVE_ANALYSIS_JOBS, seed
    assert Call is legacy.Call and _ANALYZE_LOCK is legacy.analysis_state.lock
    assert _ACTIVE_ANALYSIS_JOBS is legacy.analysis_state.active_jobs
    assert seed.__self__ is legacy.application_lifecycle
    assert legacy.identity_profile.conversion_enabled is legacy.conversion_enabled is conversion_enabled


def test_server_entry_point_avoids_legacy_exports_and_shares_app(tmp_path):
    code='''
import sys
from fastapi.testclient import TestClient
from app.asgi import app
assert 'app.main' not in sys.modules
assert 'app.modules.application.legacy' not in sys.modules
assert 'app.modules.application.compatibility' not in sys.modules
client=TestClient(app)
try:
    assert client.get('/').status_code==200
    assert client.get('/api/me').status_code==401
finally:
    client.close()
from app.main import app as legacy_app
assert app is legacy_app
'''
    env={**os.environ,'DATABASE_URL':'sqlite:///'+(tmp_path/'asgi.sqlite3').as_posix()}
    result=subprocess.run([sys.executable,'-c',code],env=env,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stdout+result.stderr


def test_assembly_shares_the_intended_dependency_graph(assembled):
    e=assembled.exports
    assert e['analysis_queue'].active_jobs is e['analysis_state'].active_jobs is e['_ACTIVE_ANALYSIS_JOBS']
    assert e['call_processor'].state is e['analysis_workers'].state is e['analysis_state']
    assert e['call_processor'].deep_analysis.__self__ is e['analysis_engine']
    assert e['analysis_engine'].circuit is e['deepseek_circuit']
    assert e['research_engine'].record_failure.__self__ is e['deepseek_circuit']
    assert e['call_processor'].apply_combined_reports.__self__ is e['report_classifier']
    assert e['call_processor'].evaluate_script_internal.__self__ is e['script_evaluator']
    assert e['microphone_processor'].transcribe is e['call_processor'].transcribe is e['transcribe']
    assert e['microphone_uploads'].rotate_audio_cache is e['settings_service'].dependencies.rotate_audio_cache is e['storage_maintenance'].rotate_audio_cache
    assert e['telephony_worker'].mango is e['mango_integration']
    assert e['telephony_worker'].sync_mango_operators.__self__ is e['operator_catalog']
    assert e['live_streaming'].generate_advice.__self__ is e['live_advice']
    for field in fields(e['startup_workers']):assert getattr(e['startup_workers'],field.name) is e[field.name]
    assert e['application_lifecycle'].workers is e['startup_workers']


def test_separate_assemblies_keep_application_state_and_bound_callbacks_separate(assembled,monkeypatch):
    monkeypatch.setattr(composition,'initialize_runtime',Mock())
    other=composition.build_application();a,b=assembled.exports,other.exports
    assert assembled.app is not other.app
    for name in ['analysis_state','deepseek_circuit','audio_storage','call_queries','exports_service','telephony_worker',
                 'call_processor','application_lifecycle','startup_workers','report_classifier','identity_sessions']:
        assert a[name] is not b[name] and a[name] is not getattr(legacy,name),name
    a['_ACTIVE_ANALYSIS_JOBS'].add(123)
    assert not b['_ACTIVE_ANALYSIS_JOBS'] and not legacy._ACTIVE_ANALYSIS_JOBS
    a['deepseek_circuit'].record_deepseek_failure()
    assert b['deepseek_circuit'].deepseek_pause_remaining()==0
    a['storage_maintenance'].activity_cleanup_last=123
    assert b['storage_maintenance'].activity_cleanup_last==0
    for exports in [a,b]:
        query=exports['exports_service'].queries.filtered_calls_query
        assert query.__closure__[0].cell_contents.__self__ is exports['call_queries']
        assert exports['_export_worker'].args[0] is exports['exports_service']
        assert exports['_operator_profile_worker'].args[0] is exports['operator_profiles']
    # Database/configuration and pre-existing domain caches remain process-wide.
    assert a['engine'] is b['engine'] is legacy.engine
    assert a['_API_CACHE'] is b['_API_CACHE'] is legacy._API_CACHE
    assert a['_LOGIN_ATTEMPTS'] is b['_LOGIN_ATTEMPTS'] is legacy._LOGIN_ATTEMPTS


def test_routes_openapi_and_startup_are_registered_once_in_existing_order(assembled):
    assert route_contract(assembled.app)==route_contract(legacy.app)
    assert assembled.app.openapi()==legacy.app.openapi()
    signatures=[(r.path,method) for r in assembled.app.routes for method in (getattr(r,'methods',[]) or [])]
    assert len(signatures)==len(set(signatures))
    paths=[r.path for r in assembled.app.routes]
    assert paths.index('/api/reports/analytics')<paths.index('/api/reports/{rid}')
    assert paths.index('/api/reports/historical/statuses')<paths.index('/api/reports/{rid}')
    assert assembled.app.router.on_startup==[assembled.exports['seed']]
    assert assembled.app.router.on_shutdown==[]
    for field in fields(RouteDependencies):assert field.name in assembled.exports


@pytest.mark.parametrize('path,service',[
    ('/api/calls','calls_service'),('/api/reports','reports_service'),
    ('/api/settings','settings_service'),('/api/exports/preview','exports_service')])
def test_route_closures_use_services_from_their_own_assembly(assembled,path,service):
    route=next(route for route in assembled.app.routes if route.path==path)
    values=[cell.cell_contents for cell in (route.endpoint.__closure__ or [])]
    assert any(value is assembled.exports[service] for value in values)
    assert all(value is not getattr(legacy,service) for value in values)


def test_runtime_failure_stops_before_http_creation_or_registration(monkeypatch):
    monkeypatch.setattr(composition,'initialize_runtime',Mock(side_effect=RuntimeError('runtime unavailable')))
    http=Mock();register=Mock()
    monkeypatch.setattr(composition,'ApplicationHTTP',http);monkeypatch.setattr(composition,'register_routes',register)
    with pytest.raises(RuntimeError,match='runtime unavailable'):composition.build_application()
    http.assert_not_called();register.assert_not_called()


def test_fresh_composition_serves_pages_and_preserves_protected_static_routes(assembled,reports):
    def session_dependency():
        with reports.sessions() as s:yield s
    assembled.app.dependency_overrides[db]=session_dependency
    # No lifespan context: this test exercises route binding, not polling/provider tasks.
    client=TestClient(assembled.app)
    try:
        assert client.get('/').status_code==client.get('/app/calls').status_code==200
        for path in ['/api/calls','/api/settings','/api/reports/creation-info','/api/reports/historical/statuses','/api/exports/recent']:
            assert client.get(path).status_code==401,path
        client.cookies.set('session',reports.tokens['admin'])
        result=client.get('/api/calls',params={'date_from':'2026-12-01','date_to':'2026-12-31'})
        assert result.status_code==200 and {row['id'] for row in result.json()}=={reports.ids.first,reports.ids.second}
        for path in ['/api/reports/creation-info','/api/reports/historical/statuses','/api/exports/recent']:
            assert client.get(path).status_code==200,path
    finally:client.close();assembled.app.dependency_overrides.clear()


def test_typed_services_and_legacy_exports_share_instances(assembled):
    services=assembled.services
    assert isinstance(services,ApplicationServices)
    assert assembled.app is services.application_http.app
    assert 'exports' not in vars(assembled)
    exports=assembled.exports
    assert assembled.exports is exports
    for field in fields(ApplicationServices):
        if field.name == 'task_application':
            assert field.name not in exports  # New services do not extend historical main.py exports.
        else:
            assert exports[field.name] is getattr(services,field.name),field.name
    assert services.seed is services.seed is exports['seed'] is assembled.app.router.on_startup[0]
    with pytest.raises(FrozenInstanceError):services.analysis_state=legacy.analysis_state
    assert 'services' not in exports and 'ApplicationServices' not in exports


def test_legacy_adapter_runs_once_and_does_not_initialize_runtime(assembled,monkeypatch):
    from app.modules.application import compatibility
    adapter=Mock(wraps=compatibility.build_legacy_exports)
    monkeypatch.setattr(compatibility,'build_legacy_exports',adapter)
    monkeypatch.setattr(composition,'initialize_runtime',Mock(side_effect=AssertionError('second initialization')))
    before=route_contract(assembled.app)
    with patch.object(Engine,'connect',side_effect=AssertionError('compatibility database access')), \
         patch.object(asyncio,'create_task',side_effect=AssertionError('compatibility worker startup')):
        exports=assembled.exports
        assert assembled.exports is exports
    adapter.assert_called_once_with(assembled.services)
    assert route_contract(assembled.app)==before
    assert assembled.app.router.on_startup==[exports['seed']]


def test_compatibility_callbacks_reuse_the_dependencies_supplied_to_services(assembled):
    services=assembled.services;e=assembled.exports
    assert e['deepseek_pause_remaining'] is services.analysis_queue.pause_remaining is services.analysis_workers.pause_remaining
    assert e['record_deepseek_success'] is services.research_engine.record_success
    assert e['record_deepseek_failure'] is services.research_engine.record_failure
    assert e['deep_analysis'] is services.call_processor.deep_analysis
    assert e['apply_combined_reports'] is services.call_processor.apply_combined_reports
    assert e['evaluate_script_internal'] is services.call_processor.evaluate_script_internal
    assert e['_operator_profile_ai'] is services.research_engine.request_ai
    assert e['filtered_calls_query'] is services.operators_service.dependencies.filtered_calls_query
    assert e['process_quota_backlog'] is services.telephony_worker.process_quota_backlog is services.mango_integration.process_quota_backlog
    assert e['sync_mango_operators'] is services.telephony_worker.sync_mango_operators is services.startup_workers.sync_mango_operators
    for field in fields(services.startup_workers):
        assert e[field.name] is getattr(services.startup_workers,field.name)


@pytest.mark.parametrize('name',['notification','task'])
def test_legacy_router_endpoints_are_the_registered_functions(assembled,name):
    exports=assembled.exports;router=getattr(assembled.services,name+'_router')
    endpoints=exports['_'+name+'_router_endpoints']
    for route in router.routes:
        assert endpoints[route.name] is exports[route.name] is route.endpoint
        assert any(actual.endpoint is route.endpoint for actual in assembled.app.routes if hasattr(actual,'endpoint'))


def test_services_can_be_built_before_domain_routes_are_attached(monkeypatch):
    initialize=Mock();monkeypatch.setattr(composition,'initialize_runtime',initialize)
    with patch.object(Engine,'connect',side_effect=AssertionError('unexpected database connection')), \
         patch.object(asyncio,'create_task',side_effect=AssertionError('unexpected worker startup')):
        services=composition.build_services()
    initialize.assert_called_once_with()
    assert isinstance(services,ApplicationServices)
    assert services.application_http.app.router.on_startup==[]
    assert not any(route.path.startswith('/api/') for route in services.application_http.app.routes)
    assert services.application_lifecycle.workers is services.startup_workers


def test_modern_assembly_does_not_load_main_or_compatibility(tmp_path):
    code='''
import asyncio
import importlib.abc
import sys
from pathlib import Path
from unittest.mock import patch
from sqlalchemy.engine import Engine

blocked={'app.main','app.modules.application.legacy','app.modules.application.compatibility'}
class RejectLegacy(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if fullname in blocked:raise AssertionError('unexpected legacy import: '+fullname)
sys.meta_path.insert(0,RejectLegacy())
with patch.object(Engine,'connect',side_effect=AssertionError('unexpected database connection')), \\
     patch.object(asyncio,'create_task',side_effect=AssertionError('unexpected background task')):
    from app.modules.application import composition
    from app.modules.application.services import ApplicationServices
    with patch.object(composition,'initialize_runtime') as initialize:
        application=composition.build_application()
    initialize.assert_called_once_with()
    assert isinstance(application.services,ApplicationServices)
    assert application.app.router.on_startup==[application.services.seed]
    assert any(route.path=='/api/calls' for route in application.app.routes)
    assert not blocked.intersection(sys.modules)
    assert 'exports' not in vars(application)
assert not Path(sys.argv[1]).exists()
'''
    database_file=tmp_path/'assembly-must-not-create.sqlite3'
    env={**os.environ,'DATABASE_URL':'sqlite:///'+database_file.as_posix()}
    result=subprocess.run([sys.executable,'-c',code,str(database_file)],env=env,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stdout+result.stderr
