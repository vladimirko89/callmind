"""Explicit dependency assembly for the existing ASGI entry point."""
from dataclasses import dataclass
from typing import Any
from fastapi import FastAPI
from . import legacy
from .routes import RouteDependencies, register_routes
from app import conversion_appeals
from app.modules.notifications.triggers import trigger_check_history_job as run_trigger_history
from app.core.config import UPLOADS
from app.modules.application.runtime import initialize_runtime
from app.modules.application.http import ApplicationHTTP
from app.modules.application.lifecycle import ApplicationLifecycle
from app.modules.application.workers import StartupWorkers, _export_worker as run_application_export_worker
from app.modules.exports.dependencies import ExportQueries
from app.modules.exports.service import ExportService
from functools import partial
from app.core.values import display_phone
from app.modules.tasks.api import create_router as create_task_router
from app.modules.notifications.api import create_router as create_notification_router
from app.modules.calls.queries import normalize_topic, CallQueries
from app.modules.calls.dependencies import CallDependencies
from app.modules.calls.service import CallService
from app.modules.operators.policy import group_operator_ids, apply_group_filter
from app.modules.operators.catalog import OperatorCatalog
from app.modules.operators.profiles import OperatorProfiles
from app.modules.operators.worker import run_operator_profile_worker
from app.modules.operators.dependencies import OperatorDependencies
from app.modules.operators.service import OperatorService
from app.modules.analytics.cache import _API_CACHE, _CHARTS_CACHE
from app.modules.analytics.metrics import default_analytics_period
from app.modules.analytics.queries import report_filtered_query
from app.modules.analytics.dependencies import AnalyticsDependencies
from app.modules.analytics.service import AnalyticsService
from app.modules.reports.classification import ReportClassifier
from app.modules.reports.billing import ReportBilling
from app.modules.reports.dependencies import ReportBillingDependencies
from app.modules.reports.service import ReportService
from app.modules.reports.worker import run_historical_worker, run_classification_worker, backfill_existing_reports_once
from app.modules.research.engine import ResearchEngine
from app.modules.research.billing import ResearchBilling
from app.modules.research.dependencies import ResearchBillingDependencies
from app.modules.research.pipeline import ResearchPipeline
from app.modules.research.service import ResearchService
from app.modules.research.worker import run_research_worker
from app.modules.scripts.service import ScriptService
from app.modules.scripts.evaluation import ScriptEvaluator
from app.modules.criteria.results import normalize_criterion_details
from app.modules.settings.company import company_context
from app.modules.settings.prompts import SYSTEM_PROMPT, ANALYSIS_PROMPT_META, _section
from app.modules.settings.integrations import telephony_provider
from app.modules.settings.configuration import SettingsService
from app.modules.settings.dependencies import SettingsDependencies
from app.modules.billing.money import _decimal, _money, _validate_idempotency, _billing_value
from app.modules.billing.account import _msk_today, _next_renewal_date, _charge_fixed_payment_for_renewal, _billing_account, _package_total, _package_minute_price, transcription_quota
from app.modules.billing.transcription import reserve_transcription_usage, quota_allows, quota_block_message
from app.modules.billing.money import TranscriptionFundsError
from app.modules.billing.backlog import QuotaBacklog
from app.modules.telephony.providers.mango import _mango_api
from app.modules.telephony.recordings import download_telephony_recording
from app.modules.telephony.mango import MangoIntegration
from app.modules.telephony.rostelecom import RostelecomIntegration
from app.modules.telephony.beeline import BeelineIntegration
from app.modules.telephony.worker import TelephonyWorker
from app.modules.microphones.analysis import MicrophoneAnalysis
from app.modules.microphones.processing import MicrophoneProcessor
from app.modules.microphones.uploads import MicrophoneUploads
from app.modules.microphones.worker import MicrophoneWorkers
from app.modules.live_assistant.auth import LiveAgentAuth
from app.modules.live_assistant.advice import LiveAdvice
from app.modules.live_assistant.streaming import LiveStream
from app.modules.identity.rate_limit import _login_rate_key
from app.modules.identity.rate_limit import _LOGIN_ATTEMPTS
from app.modules.identity.sessions import WebSessions
from app.modules.identity.profile import IdentityProfile
from app.modules.search.index import index_call, keyword_call_ids
from app.modules.call_analysis.transcription import transcribe
from app.modules.call_analysis.queue import enqueue_analysis
from app.modules.call_analysis.constants import DEEPSEEK_REQUEST_TIMEOUT, DEEPSEEK_HARD_TIMEOUT
from app.modules.call_analysis.resilience import DeepSeekCircuit
from app.modules.call_analysis.state import AnalysisState
from app.modules.call_analysis.engine import CallAnalysisEngine
from app.modules.call_analysis.processing import CallProcessor
from app.modules.call_analysis.queue import AnalysisQueue
from app.modules.call_analysis.worker import AnalysisWorkers
from app.modules.storage.audio import probe_audio_duration
from app.modules.storage.policy import audio_storage_status
from app.modules.storage.rotation import AudioStorage
from app.modules.storage.maintenance import StorageMaintenance
from app.modules.settings.service import conversion_enabled


@dataclass(frozen=True)
class ApplicationComposition:
    app: FastAPI
    exports: dict[str, Any]


def _compatibility_exports(bindings):
    """Preserve old public and private imports without replacing module metadata."""
    return {**{name: value for name, value in vars(legacy).items() if not name.startswith('__')}, **bindings}


def build_application():
    """Initialize runtime and assemble one application; do not start its workers."""
    deepseek_circuit = DeepSeekCircuit()
    deepseek_pause_remaining = deepseek_circuit.deepseek_pause_remaining
    record_deepseek_success = deepseek_circuit.record_deepseek_success
    record_deepseek_failure = deepseek_circuit.record_deepseek_failure
    analysis_state = AnalysisState()
    ANALYSIS_TASKS = analysis_state.tasks
    _ANALYZE_LOCK = analysis_state.lock
    _ACTIVE_ANALYSIS_JOBS = analysis_state.active_jobs
    analysis_queue = AnalysisQueue(pause_remaining=deepseek_pause_remaining, active_jobs=_ACTIVE_ANALYSIS_JOBS)
    retry_analysis_job = analysis_queue.retry_analysis_job
    repair_analysis_queue = analysis_queue.repair_analysis_queue
    analysis_engine = CallAnalysisEngine(deepseek_circuit)
    deep_analysis = analysis_engine.deep_analysis
    audio_storage = AudioStorage()
    _AUDIO_ROTATION_LOCK = audio_storage.lock
    rotate_audio_cache = audio_storage.rotate_audio_cache
    storage_maintenance = StorageMaintenance(rotate_audio_cache=rotate_audio_cache)
    _storage_maintenance_once = storage_maintenance._storage_maintenance_once
    _storage_maintenance_worker = storage_maintenance._storage_maintenance_worker

    initialize_runtime()
    application_http = ApplicationHTTP()
    app = application_http.app
    templates = application_http.templates
    request_timing = application_http.request_timing
    index = application_http.index
    app_route = application_http.app_route
    analytics_service = AnalyticsService(AnalyticsDependencies(prompt_section=_section, prompt_meta=ANALYSIS_PROMPT_META))
    dashboard = analytics_service.dashboard
    charts = analytics_service.charts
    conversion_dashboard = analytics_service.conversion_dashboard
    conversion_prompts = analytics_service.conversion_prompts
    conversion_prompts_save = analytics_service.conversion_prompts_save
    reports_analytics = analytics_service.reports_analytics
    script_abc = analytics_service.script_abc
    call_queries = CallQueries(apply_group_filter=apply_group_filter, keyword_call_ids=keyword_call_ids)
    filtered_calls_query = call_queries.filtered_calls_query
    exports_service = ExportService(ExportQueries(
        filtered_calls_query=lambda *a, **kw: filtered_calls_query(*a, **kw),
        default_analytics_period=lambda *a, **kw: default_analytics_period(*a, **kw),
        report_filtered_query=lambda *a, **kw: report_filtered_query(*a, **kw),
        today=lambda: _msk_today(),
        display_phone=display_phone,
        normalize_topic=normalize_topic,
        appeal_response=conversion_appeals.response,
    ))
    _export_query = exports_service._export_query
    _export_filter_labels = exports_service._export_filter_labels
    _export_metrics = exports_service._export_metrics
    _export_call_rows = exports_service._export_call_rows
    _export_criteria_rows = exports_service._export_criteria_rows
    _set_export_progress = exports_service._set_export_progress
    _run_export_job = exports_service._run_export_job
    _cleanup_expired_exports = exports_service._cleanup_expired_exports
    _export_job_json = exports_service._export_job_json
    _require_export_access = exports_service._require_export_access
    _validate_export_request = exports_service._validate_export_request
    export_preview = exports_service.export_preview
    export_create = exports_service.export_create
    export_recent = exports_service.export_recent
    export_status = exports_service.export_status
    export_download = exports_service.export_download
    _export_worker = partial(run_application_export_worker, exports_service)
    notification_router = create_notification_router(apply_group_filter=apply_group_filter)
    _notification_router_endpoints = {route.name: route.endpoint for route in notification_router.routes}
    notifications = _notification_router_endpoints['notifications']
    notification_del = _notification_router_endpoints['notification_del']
    task_router = create_task_router(group_operator_ids=group_operator_ids)
    _task_router_endpoints = {route.name: route.endpoint for route in task_router.routes}
    call_auto_task = _task_router_endpoints['call_auto_task']
    tasks = _task_router_endpoints['tasks']
    task_add = _task_router_endpoints['task_add']
    tasks_bulk_patch = _task_router_endpoints['tasks_bulk_patch']
    tasks_bulk_delete = _task_router_endpoints['tasks_bulk_delete']
    task_patch = _task_router_endpoints['task_patch']
    task_delete = _task_router_endpoints['task_delete']
    task_history = _task_router_endpoints['task_history']
    trigger_check_history_job = partial(run_trigger_history, company_context=company_context, system_prompt=SYSTEM_PROMPT)
    calls_service = CallService(call_queries, CallDependencies(
        normalize_criterion_details=normalize_criterion_details,
        index_call=index_call,
        download_telephony_recording=download_telephony_recording,
        telephony_provider=telephony_provider,
        enqueue_analysis=enqueue_analysis,
        quota_allows=quota_allows,
        quota_block_message=quota_block_message,
        reserve_transcription_usage=reserve_transcription_usage,
        probe_audio_duration=probe_audio_duration,
        transcription_funds_error=TranscriptionFundsError,
    ))
    calls = calls_service.calls
    missed_calls = calls_service.missed_calls
    call_get = calls_service.call_get
    audio = calls_service.audio
    call_patch = calls_service.call_patch
    reanalyze = calls_service.reanalyze
    analysis_status = calls_service.analysis_status
    import_call = calls_service.import_call
    folders = calls_service.folders
    folder_add = calls_service.folder_add
    folder_delete = calls_service.folder_delete
    client_detail = calls_service.client_detail
    client_note_add = calls_service.client_note_add
    client_note_delete = calls_service.client_note_delete
    operator_catalog = OperatorCatalog(mango_api=_mango_api)
    sync_mango_operators = operator_catalog.sync_mango_operators
    operator_profiles = OperatorProfiles(
        company_context=company_context, deepseek_pause_remaining=deepseek_pause_remaining,
        request_timeout=DEEPSEEK_REQUEST_TIMEOUT, hard_timeout=DEEPSEEK_HARD_TIMEOUT,
    )
    _operator_profile_ai = operator_profiles._operator_profile_ai
    _build_operator_profile = operator_profiles._build_operator_profile
    _operator_profile_worker = partial(run_operator_profile_worker, operator_profiles)
    operators_service = OperatorService(OperatorDependencies(
        sync_mango_operators=sync_mango_operators,
        telephony_provider=telephony_provider,
        default_analytics_period=default_analytics_period,
        filtered_calls_query=filtered_calls_query,
        clear_api_cache=_API_CACHE.clear, clear_charts_cache=_CHARTS_CACHE.clear,
    ))
    operator_detail = operators_service.operator_detail
    operator_profile_settings = operators_service.operator_profile_settings
    operator_profile_settings_save = operators_service.operator_profile_settings_save
    mango_groups = operators_service.mango_groups
    mango_groups_sync = operators_service.mango_groups_sync
    mango_groups_selection = operators_service.mango_groups_selection
    rostelecom_operators_selection = operators_service.rostelecom_operators_selection
    beeline_operators_selection = operators_service.beeline_operators_selection
    beeline_sync_operators = operators_service.beeline_sync_operators
    _save_telephony_selection = operators_service._save_telephony_selection
    report_billing = ReportBilling(ReportBillingDependencies(
        money=_money, decimal=_decimal, account=_billing_account, today=_msk_today,
        validate_idempotency=_validate_idempotency, validate_value=_billing_value,
    ))
    report_classifier = ReportClassifier(report_billing, company_context=company_context, system_prompt=SYSTEM_PROMPT)
    reports_service = ReportService(report_billing)
    extra_report_price = report_billing.extra_report_price
    extra_report_creation_info = report_billing.extra_report_creation_info
    charge_extra_report_call = report_billing.charge_extra_report_call
    charge_extra_reports_for_call = report_billing.charge_extra_reports_for_call
    historical_report_price = report_billing.historical_report_price
    historical_report_period = report_billing.historical_report_period
    historical_report_quote_data = report_billing.historical_report_quote_data
    historical_order_payload = report_billing.historical_order_payload
    _refund_historical_order = report_billing._refund_historical_order
    extra_report_payload = report_billing.extra_report_payload
    verify_negative_report_match = report_classifier.verify_negative_report_match
    guard_report_matches = report_classifier.guard_report_matches
    apply_combined_reports = report_classifier.apply_combined_reports
    classify_reports = report_classifier.classify_reports
    backfill_report = report_classifier.backfill_report
    classify_historical_report_batch = report_classifier.classify_historical_report_batch
    reports = reports_service.reports
    report_creation_info = reports_service.report_creation_info
    report_add = reports_service.report_add
    historical_report_quote = reports_service.historical_report_quote
    historical_report_create = reports_service.historical_report_create
    historical_report_orders = reports_service.historical_report_orders
    historical_report_statuses = reports_service.historical_report_statuses
    historical_report_settings = reports_service.historical_report_settings
    historical_report_settings_save = reports_service.historical_report_settings_save
    extra_report_resume = reports_service.extra_report_resume
    historical_report_status = reports_service.historical_report_status
    report_detail = reports_service.report_detail
    report_calls = reports_service.report_calls
    report_del = reports_service.report_del
    _historical_orders_page = reports_service._historical_orders_page
    _historical_report_worker = partial(run_historical_worker, report_billing, report_classifier, pause_remaining=deepseek_pause_remaining)
    _report_classification_worker = partial(run_classification_worker, report_billing, report_classifier)
    _backfill_existing_reports_once = partial(backfill_existing_reports_once, report_classifier)
    research_billing = ResearchBilling(ResearchBillingDependencies(
        money=_money, decimal=_decimal, today=_msk_today, validate_value=_billing_value,
    ))
    research_engine = ResearchEngine(research_billing, request_ai=_operator_profile_ai,
        record_success=record_deepseek_success, record_failure=record_deepseek_failure, company_context=company_context)
    research_pipeline = ResearchPipeline(research_engine, research_billing)
    research_service = ResearchService(research_billing)
    research_report_price = research_billing.research_report_price
    research_period = research_billing.research_period
    research_preview_data = research_billing.research_preview_data
    research_order_payload = research_billing.research_order_payload
    _research_payload_with_order = research_billing._research_payload_with_order
    _research_orders_page = research_billing._research_orders_page
    _settle_research_order = research_billing._settle_research_order
    backfill_ready_research_purchase = research_billing.backfill_ready_research_purchase
    _research_ai = research_engine._research_ai
    _research_discover = research_engine._research_discover
    _research_classify_batch = research_engine._research_classify_batch
    _research_summarize = research_engine._research_summarize
    research_settings = research_service.research_settings
    research_settings_save = research_service.research_settings_save
    research_preview = research_service.research_preview
    research_list = research_service.research_list
    research_create = research_service.research_create
    research_status = research_service.research_status
    research_calls = research_service.research_calls
    research_results = research_service.research_results
    research_detail = research_service.research_detail
    research_categories_approve = research_service.research_categories_approve
    research_retry = research_service.research_retry
    research_delete = research_service.research_delete
    _research_report_worker = partial(run_research_worker, research_engine, research_pipeline, research_billing, pause_remaining=deepseek_pause_remaining)
    script_service = ScriptService(uploads=UPLOADS)
    script_evaluator = ScriptEvaluator(company_context=company_context)
    scripts = script_service.scripts
    script_add = script_service.script_add
    script_delete = script_service.script_delete
    script_eval = script_service.script_eval
    evaluate_script_internal = script_evaluator.evaluate_script_internal
    settings_service = SettingsService(SettingsDependencies(
        transcription_quota=transcription_quota,
        audio_storage_status=audio_storage_status,
        rotate_audio_cache=rotate_audio_cache,
        billing_value=_billing_value,
        billing_account=_billing_account,
        decimal=_decimal,
        money=_money,
        msk_today=_msk_today,
        package_total=_package_total,
        package_minute_price=_package_minute_price,
        charge_fixed_payment_for_renewal=_charge_fixed_payment_for_renewal,
        next_renewal_date=_next_renewal_date,
    ))
    settings = settings_service.settings
    settings_save = settings_service.settings_save
    quota_backlog = QuotaBacklog(download_telephony_recording=download_telephony_recording, enqueue_analysis=enqueue_analysis)
    process_quota_backlog = quota_backlog.process_quota_backlog
    mango_integration = MangoIntegration(enqueue_analysis=enqueue_analysis, process_quota_backlog=process_quota_backlog)
    rostelecom_integration = RostelecomIntegration(enqueue_analysis=enqueue_analysis)
    beeline_integration = BeelineIntegration(enqueue_analysis=enqueue_analysis)
    telephony_worker = TelephonyWorker(mango_integration, rostelecom_integration, beeline_integration,
        sync_mango_operators=sync_mango_operators, process_quota_backlog=process_quota_backlog)
    poll_mango_once = mango_integration.poll_mango_once
    _poll_mango_once_unlocked = mango_integration._poll_mango_once_unlocked
    _process_mango_webhook_batch = mango_integration._process_mango_webhook_batch
    _process_rostelecom_webhook_event = rostelecom_integration._process_rostelecom_webhook_event
    _import_beeline_record = beeline_integration._import_beeline_record
    poll_beeline_once = beeline_integration.poll_beeline_once
    _start_poll = telephony_worker._start_poll
    _poll_loop = telephony_worker._poll_loop
    _mango_webhook_worker = telephony_worker._mango_webhook_worker
    _rostelecom_webhook_worker = telephony_worker._rostelecom_webhook_worker
    microphone_analysis = MicrophoneAnalysis(request_timeout=DEEPSEEK_REQUEST_TIMEOUT, hard_timeout=DEEPSEEK_HARD_TIMEOUT)
    microphone_processor = MicrophoneProcessor(transcribe=transcribe,
        boundary_decision=microphone_analysis.microphone_boundary_decision, deep_analysis=microphone_analysis.microphone_deep_analysis)
    microphone_uploads = MicrophoneUploads(probe_audio_duration=probe_audio_duration, rotate_audio_cache=rotate_audio_cache)
    microphone_workers = MicrophoneWorkers(microphone_processor)
    microphone_deep_analysis = microphone_analysis.microphone_deep_analysis
    microphone_boundary_decision = microphone_analysis.microphone_boundary_decision
    resolve_microphone_boundary = microphone_processor.resolve_microphone_boundary
    process_microphone_recording = microphone_processor.process_microphone_recording
    process_microphone_conversation = microphone_processor.process_microphone_conversation
    microphone_upload = microphone_uploads.microphone_upload
    _microphone_worker = microphone_workers._microphone_worker
    _microphone_conversation_worker = microphone_workers._microphone_conversation_worker
    live_agent_auth = LiveAgentAuth(login_rate_key=_login_rate_key, login_attempts=_LOGIN_ATTEMPTS)
    live_advice = LiveAdvice()
    live_streaming = LiveStream(generate_advice=live_advice._live_generate_advice)
    live_agent_login = live_agent_auth.live_agent_login
    _live_generate_advice = live_advice._live_generate_advice
    live_stream = live_streaming.live_stream
    identity_sessions = WebSessions()
    identity_profile = IdentityProfile(conversion_enabled=conversion_enabled)
    login = identity_sessions.login
    me = identity_profile.me
    call_processor = CallProcessor(state=analysis_state, deep_analysis=deep_analysis,
        apply_combined_reports=apply_combined_reports, evaluate_script_internal=evaluate_script_internal,
        download_telephony_recording=download_telephony_recording)
    analysis_workers = AnalysisWorkers(call_processor, analysis_queue, pause_remaining=deepseek_pause_remaining)
    analyze_call = call_processor.analyze_call
    _analyze_unlocked_impl = call_processor._analyze_unlocked_impl
    _reanalyze_unlocked = call_processor._reanalyze_unlocked
    _reanalyze_background = call_processor._reanalyze_background
    _analysis_worker = analysis_workers._analysis_worker
    _legacy_reanalysis_feeder = analysis_workers._legacy_reanalysis_feeder
    startup_workers = StartupWorkers(
        _start_poll=_start_poll,
        sync_mango_operators=sync_mango_operators,
        _backfill_existing_reports_once=_backfill_existing_reports_once,
        _analysis_worker=_analysis_worker,
        _legacy_reanalysis_feeder=_legacy_reanalysis_feeder,
        _report_classification_worker=_report_classification_worker,
        _historical_report_worker=_historical_report_worker,
        _research_report_worker=_research_report_worker,
        _operator_profile_worker=_operator_profile_worker,
        _microphone_worker=_microphone_worker,
        _microphone_conversation_worker=_microphone_conversation_worker,
        _mango_webhook_worker=_mango_webhook_worker,
        _rostelecom_webhook_worker=_rostelecom_webhook_worker,
        _storage_maintenance_worker=_storage_maintenance_worker,
        _export_worker=_export_worker,
    )
    application_lifecycle = ApplicationLifecycle(startup_workers)
    seed = application_lifecycle.seed

    register_routes(app, RouteDependencies(
        analytics_service=analytics_service,
        exports_service=exports_service,
        notification_router=notification_router,
        task_router=task_router,
        trigger_check_history_job=trigger_check_history_job,
        calls_service=calls_service,
        operators_service=operators_service,
        reports_service=reports_service,
        research_service=research_service,
        script_service=script_service,
        settings_service=settings_service,
        microphone_uploads=microphone_uploads,
        live_agent_auth=live_agent_auth,
        live_streaming=live_streaming,
        identity_sessions=identity_sessions,
        identity_profile=identity_profile,
    ))
    app.add_event_handler('startup', seed)

    return ApplicationComposition(app=app, exports=_compatibility_exports(locals()))
