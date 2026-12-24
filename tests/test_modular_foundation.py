"""Import boundaries and shared dependency identity during the staged migration."""
import ast
import os
import subprocess
import sys
from pathlib import Path

from app import main as legacy
from app import models
from app.core import database
from app.modules.identity import auth
from app.modules.settings import service as settings
from app.modules.exports.models import ExportJob


def test_internal_code_does_not_import_main_compatibility_surface():
    root=Path(__file__).resolve().parents[1]
    paths=[* (root/'app').rglob('*.py'),root/'audio_size_backfill.py']
    for path in paths:
        if path==root/'app/main.py': continue
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'),filename=str(path))):
            if isinstance(node,ast.ImportFrom):
                assert node.module!='app.main',(path,node.lineno)
                assert not (node.module=='app' and any(alias.name=='main' for alias in node.names)),(path,node.lineno)
            elif isinstance(node,ast.Import):
                assert all(alias.name!='app.main' for alias in node.names),(path,node.lineno)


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
    from app.modules.application import runtime, schema, http as application_http, lifecycle, workers as startup_workers
    from app.modules.application import composition, routes as application_routes, legacy as application_legacy
    from app.modules.application import services as application_services, compatibility
    from app.modules.identity import auth, access, activity
    from app.modules.identity import api as identity_api, models as identity_models, sessions, profile, users, rate_limit, bootstrap as identity_bootstrap
    from app.modules.search import api as search_api, index as search_index, planning, ranking, semantic, answers, service as search_service
    from app.modules.storage import audio as storage_audio, constants as storage_constants, policy as storage_policy, rotation, history as storage_history, maintenance
    from app.modules.call_analysis import api as analysis_api, constants, demo, engine as analysis_engine, models as analysis_models, processing as analysis_processing, queue as analysis_queue, resilience, state, transcription as analysis_transcription, usage, values, verification, worker as analysis_worker
    from app.modules.settings import service
    from app.modules.exports import api, worker
    from app.modules.tasks import api as task_api, service as task_service
    from app.modules.notifications import api as notification_api, triggers, trigger_api, telegram, telegram_api
    from app.modules.calls import api as call_api, queries, service as call_service, retention, storage
    from app.modules.operators import api as operator_api, policy, catalog, profiles, worker as profile_worker
    from app.modules.analytics import api as analytics_api, service as analytics_service, metrics, queries as report_queries, daily, appeals
    from app.modules.reports import api as report_api, billing, classification, queue, worker as report_worker
    from app.modules.research import api as research_api, service as research_service, engine, pipeline, worker as research_worker
    from app import research_reports, research_v2, research_pipeline
    from app.modules.research import legacy as research_legacy, v2
    from app.modules.scripts import api as script_api, service as script_service, evaluation, documents
    from app.modules.criteria import api as criteria_api, service as criteria_service, defaults, results
    from app.modules.settings import api as settings_api, configuration, company, prompts, requisites, integrations
    from app.modules.billing import api as billing_api, account, transcription, invoices, invoice_pdf, backlog, microphones
    from app import invoice_pdf as legacy_invoice_pdf
    from app.modules.telephony import api as telephony_api, mango, rostelecom, beeline as beeline_import, beeline_sync, recovery, recordings, worker as telephony_worker
    from app.modules.telephony.providers import beeline as beeline_client
    from app import beeline as legacy_beeline
    from app.modules.microphones import api as microphone_api, analysis as microphone_analysis, processing as microphone_processing, worker as microphone_worker, uploads as microphone_uploads, auth as microphone_auth, retention as microphone_retention
    from app.modules.live_assistant import api as live_api, auth as live_auth, sessions as live_sessions, knowledge, retrieval, protocol, events, advice, streaming
    from app import live_assistant as legacy_live
    from app import conversion_appeals
    assert 'app.main' not in sys.modules
    assert models.ExportJob.metadata is database.Base.metadata
    assert bootstrap.initialize_runtime is runtime.initialize_runtime
    assert bootstrap.migrate_schema is runtime.migrate_schema is schema.migrate_schema
    assert runtime.engine is schema.engine is database.engine
    assert application_legacy.engine is database.engine
    assert compatibility.ApplicationServices is application_services.ApplicationServices
    assert composition.conversion_enabled is service.conversion_enabled
    assert identity_models.User is models.User is auth.User is users.User
    assert identity_models.ActivityLog is models.ActivityLog is activity.ActivityLog
    assert sessions._LOGIN_ATTEMPTS is rate_limit._LOGIN_ATTEMPTS
    assert search_service.Call is search_index.Call is models.Call
    assert search_service.keyword_call_ids is search_index.keyword_call_ids
    assert analysis_models.AnalysisJob is models.AnalysisJob is analysis_queue.AnalysisJob
    assert analysis_processing.transcribe is analysis_transcription.transcribe
    assert rotation.Call is models.Call and rotation.AnalysisJob is models.AnalysisJob
    assert maintenance.purge_expired_calls is retention.purge_expired_calls
    assert maintenance.purge_microphone_retention is microphone_retention.purge_microphone_retention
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
    assert research_service.ResearchReport is models.ResearchReport
    assert research_pipeline.ResearchPipeline is pipeline.ResearchPipeline
    assert research_reports.discovery_prompt is research_legacy.discovery_prompt
    assert research_v2.make_prompt is v2.make_prompt
    assert script_service.Script is models.Script
    assert evaluation.ScriptScore is models.ScriptScore
    assert criteria_service.Criterion is defaults.Criterion is models.Criterion
    assert service.Setting is models.Setting
    assert account.TranscriptionBillingAccount is models.TranscriptionBillingAccount
    assert legacy_invoice_pdf.build_invoice_pdf is invoice_pdf.build_invoice_pdf
    assert mango.MangoWebhookEvent is models.MangoWebhookEvent
    assert rostelecom.TelephonyWebhookEvent is models.TelephonyWebhookEvent
    assert legacy_beeline.BeelineError is beeline_client.BeelineError
    assert microphone_auth.MicrophonePoint is models.MicrophonePoint
    assert microphones.MicrophoneConversation is models.MicrophoneConversation
    assert events.LiveSession is advice.LiveSession is streaming.LiveSession is models.LiveSession
    assert knowledge.LiveKnowledgeDocument is models.LiveKnowledgeDocument
    assert legacy_live.retrieve is retrieval.retrieve and legacy_live.mango_state is protocol.mango_state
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


def test_research_routes_models_and_dependencies_have_one_canonical_owner():
    from app.modules.research import models as research_models, queue, analytics
    routes = [r for r in legacy.app.routes if getattr(getattr(r, 'endpoint', None), '__module__', '') == 'app.modules.research.api']
    assert len(routes) == 12
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == 12
    for route in routes:
        calls = {dependency.call for dependency in route.dependant.dependencies}
        assert database.db in calls and auth.manager in calls
    for name in ['ResearchReport', 'ResearchReportOrder', 'ResearchReportCall', 'ResearchAnalysis', 'ResearchFinding']:
        assert getattr(legacy, name) is getattr(models, name) is getattr(research_models, name)
    assert legacy.recover_stale_research_leases is queue.recover_stale_research_leases
    assert legacy._research_analytics_data is analytics._research_analytics_data
    assert legacy.research_engine.billing is legacy.research_pipeline.billing is legacy.research_service.billing is legacy.research_billing
    assert legacy.research_pipeline.engine is legacy.research_engine
    assert legacy.research_engine.request_ai is legacy._operator_profile_ai
    assert legacy.research_engine.record_success is legacy.record_deepseek_success
    assert legacy.research_engine.record_failure is legacy.record_deepseek_failure


def test_script_routes_and_evaluator_share_canonical_models_and_auth():
    from app.modules.scripts import models as script_models, documents
    from app.modules.analytics import service as analytics
    from app.modules.calls import service as calls, retention
    routes = [r for r in legacy.app.routes if getattr(getattr(r, 'endpoint', None), '__module__', '') == 'app.modules.scripts.api']
    assert len(routes) == 4
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == 4
    for route in routes:
        dependencies = {dep.call for dep in route.dependant.dependencies}
        assert database.db in dependencies
        assert dependencies.intersection({auth.current_user, auth.manager, auth.admin})
    assert legacy.Script is models.Script is script_models.Script is calls.Script is analytics.Script
    assert legacy.ScriptScore is models.ScriptScore is script_models.ScriptScore is retention.ScriptScore is analytics.ScriptScore
    assert legacy.read_script is documents.read_script
    assert legacy.evaluate_script_internal.__self__ is legacy.script_evaluator
    assert legacy.script_evaluator.company_context is legacy.company_context
    assert legacy.script_service.uploads is legacy.UPLOADS


def test_criteria_routes_defaults_and_result_normalizer_have_one_owner():
    from app.modules.criteria import models as criterion_models, defaults, results, service
    from app.modules.calls import service as calls
    from app.modules.exports import service as exports
    routes = [r for r in legacy.app.routes if getattr(getattr(r, 'endpoint', None), '__module__', '') == 'app.modules.criteria.api']
    assert len(routes) == 3
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == 3
    for route in routes:
        dependencies = {dep.call for dep in route.dependant.dependencies}
        assert database.db in dependencies and dependencies.intersection({auth.current_user,auth.manager})
    assert legacy.Criterion is models.Criterion is criterion_models.Criterion is calls.Criterion is exports.Criterion
    assert legacy.normalize_criterion_details is results.normalize_criterion_details
    assert legacy.calls_service.dependencies.normalize_criterion_details is results.normalize_criterion_details
    assert legacy.ensure_default_criteria is defaults.ensure_default_criteria
    assert legacy.criteria is service.criteria and legacy.criterion_add is service.criterion_add


def test_settings_routes_prompts_requisites_and_storage_have_one_owner():
    from app.modules.settings import models as setting_models, company, prompts, requisites, integrations
    routes = [r for r in legacy.app.routes if getattr(getattr(r, 'endpoint', None), '__module__', '') == 'app.modules.settings.api']
    assert len(routes) == 2
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == 2
    for route in routes:
        dependencies = {dep.call for dep in route.dependant.dependencies}
        assert database.db in dependencies and auth.manager in dependencies
    assert legacy.Setting is models.Setting is setting_models.Setting is settings.Setting
    assert legacy.company_context is company.company_context
    assert legacy._section is prompts._section
    assert legacy.ANALYSIS_PROMPT_DEFAULTS is prompts.ANALYSIS_PROMPT_DEFAULTS
    assert legacy.analytics_service.dependencies.prompt_meta is prompts.ANALYSIS_PROMPT_META
    assert legacy.analytics_service.dependencies.prompt_section is prompts._section
    assert legacy.organization_customer_snapshot is requisites.organization_customer_snapshot
    assert legacy.invoice_provider_snapshot is requisites.invoice_provider_snapshot
    assert legacy.telephony_provider is integrations.telephony_provider
    assert legacy.calls_service.dependencies.telephony_provider is integrations.telephony_provider
    assert legacy.settings.__self__ is legacy.settings_save.__self__ is legacy.settings_service
    assert legacy.settings_service.dependencies.rotate_audio_cache is legacy.rotate_audio_cache
    assert legacy.settings_service.dependencies.billing_account is legacy._billing_account


def test_billing_routes_models_and_money_have_one_canonical_owner():
    from app.modules.billing import models as billing_models, account, transcription, money, invoices, invoice_pdf
    from app import invoice_pdf as legacy_pdf
    routes = [r for r in legacy.app.routes if getattr(getattr(r, 'endpoint', None), '__module__', '') == 'app.modules.billing.api']
    assert len(routes) == 6
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == 6
    for route in routes:
        dependencies = {dep.call for dep in route.dependant.dependencies}
        assert database.db in dependencies and dependencies.intersection({auth.manager, auth.admin})
    for name in ['TranscriptionUsage', 'TranscriptionBillingAccount', 'TranscriptionBalanceAdjustment', 'BillingTransaction', 'BillingInvoice']:
        assert getattr(legacy, name) is getattr(models, name) is getattr(billing_models, name)
    assert legacy.TranscriptionFundsError is transcription.TranscriptionFundsError is money.TranscriptionFundsError
    assert legacy._money is money._money is legacy.report_billing.dependencies.money
    assert legacy._billing_account is account._billing_account is legacy.settings_service.dependencies.billing_account
    assert legacy.calls_service.dependencies.reserve_transcription_usage is transcription.reserve_transcription_usage
    assert legacy.billing_invoice_create is invoices.billing_invoice_create
    assert legacy_pdf.build_invoice_pdf is invoice_pdf.build_invoice_pdf
    assert legacy.process_quota_backlog.__self__ is legacy.quota_backlog
    assert legacy.quota_backlog.download_telephony_recording is legacy.download_telephony_recording
    assert legacy.quota_backlog.enqueue_analysis is legacy.enqueue_analysis


def test_telephony_routes_models_and_worker_dependencies_have_one_owner():
    from app.modules.telephony import models as telephony_models, recordings, beeline_sync
    from app.modules.telephony.providers import mango, beeline
    from app import beeline as old_beeline
    from app.modules.operators import catalog
    routes = [r for r in legacy.app.routes if getattr(getattr(r, 'endpoint', None), '__module__', '') == 'app.modules.telephony.api']
    assert len(routes) == 12
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == 12
    for route in routes:
        dependencies = {dep.call for dep in route.dependant.dependencies}
        if route.methods == {'GET', 'HEAD'}: assert not dependencies
        else: assert database.db in dependencies
        if route.path in ('/api/beeline/check', '/api/integrations/mango/webhook-status'): assert auth.admin in dependencies
    for name in ['MangoWebhookEvent', 'TelephonyWebhookEvent']:
        assert getattr(legacy, name) is getattr(models, name) is getattr(telephony_models, name)
    assert legacy._mango_api is mango._mango_api is legacy.operator_catalog.mango_api
    assert legacy.beeline is catalog.beeline is beeline
    assert old_beeline.download is beeline.download
    assert legacy.calls_service.dependencies.download_telephony_recording is recordings.download_telephony_recording
    assert legacy.quota_backlog.download_telephony_recording is recordings.download_telephony_recording
    assert legacy.mango_integration.enqueue_analysis is legacy.rostelecom_integration.enqueue_analysis is legacy.beeline_integration.enqueue_analysis is legacy.enqueue_analysis
    assert legacy.telephony_worker.mango is legacy.mango_integration
    assert legacy.telephony_worker.beeline is legacy.beeline_integration
    assert legacy.telephony_worker.session_factory is database.SessionLocal
    assert legacy.telephony_worker._poll_task is None
    assert legacy.beeline_integration.sync.import_record.__self__ is legacy.beeline_integration
    assert beeline_sync._API_CACHE is legacy._API_CACHE and beeline_sync._CHARTS_CACHE is legacy._CHARTS_CACHE


def test_microphone_routes_models_device_auth_and_processing_share_canonical_owners():
    from app.modules.microphones import models as microphone_models, auth as device_auth, retention, queue
    from app.modules.billing import microphones as microphone_billing
    routes = [r for r in legacy.app.routes if getattr(getattr(r, 'endpoint', None), '__module__', '') == 'app.modules.microphones.api']
    assert len(routes) == 21
    assert len({(r.path, tuple(sorted(r.methods))) for r in routes}) == len(routes)
    for route in routes:
        dependencies = {dep.call for dep in route.dependant.dependencies}
        if route.path == '/api/microphones/v1/status': assert not dependencies
        elif route.path == '/api/microphones/v1/activate': assert dependencies == {database.db}
        elif '/v1/' in route.path: assert device_auth.microphone_device in dependencies and database.db in dependencies
        else: assert dependencies.intersection({auth.manager,auth.admin})
    for name in ['MicrophonePoint','MicrophoneRecording','MicrophoneConversation','MicrophoneProcessingJob','MicrophoneConversationJob']:
        assert getattr(legacy,name) is getattr(models,name) is getattr(microphone_models,name)
    assert microphone_billing.MicrophoneConversation is microphone_models.MicrophoneConversation
    assert legacy.microphone_device is device_auth.microphone_device
    assert legacy.purge_microphone_retention is retention.purge_microphone_retention
    assert legacy._purge_microphone_audio is retention._purge_microphone_audio
    assert legacy.backfill_microphone_conversations is queue.backfill_microphone_conversations
    assert legacy.microphone_uploads.rotate_audio_cache is legacy.rotate_audio_cache
    assert legacy.microphone_uploads.probe_audio_duration is legacy.probe_audio_duration
    assert legacy.microphone_processor.transcribe is legacy.transcribe
    assert legacy.microphone_processor.deep_analysis.__self__ is legacy.microphone_analysis
    assert legacy.microphone_processor.boundary_decision.__self__ is legacy.microphone_analysis
    assert legacy.microphone_workers.processor is legacy.microphone_processor
    assert legacy.microphone_workers.session_factory is database.SessionLocal
