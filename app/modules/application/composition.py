"""Explicit dependency assembly for the existing ASGI entry point."""
from dataclasses import dataclass
from typing import Any
from fastapi import FastAPI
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
from functools import cached_property, partial
from app.core.values import display_phone
from app.modules.tasks.api import create_router as create_task_router
from app.modules.tasks.application import TaskApplication
from app.modules.notifications.api import create_router as create_notification_router
from app.modules.notifications.service import NotificationService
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


from .services import ApplicationServices


@dataclass(frozen=True)
class ApplicationComposition:
    app: FastAPI
    services: ApplicationServices

    @cached_property
    def exports(self) -> dict[str, Any]:
        """Load legacy names only when the old entry point or a caller requests them."""
        from .compatibility import build_legacy_exports
        return build_legacy_exports(self.services)


def build_services() -> ApplicationServices:
    """Initialize runtime and wire services in their established order; start no tasks."""
    deepseek_circuit = DeepSeekCircuit()
    deepseek_pause_remaining = deepseek_circuit.deepseek_pause_remaining
    record_deepseek_success = deepseek_circuit.record_deepseek_success
    record_deepseek_failure = deepseek_circuit.record_deepseek_failure
    analysis_state = AnalysisState()
    _ACTIVE_ANALYSIS_JOBS = analysis_state.active_jobs
    analysis_queue = AnalysisQueue(pause_remaining=deepseek_pause_remaining, active_jobs=_ACTIVE_ANALYSIS_JOBS)
    analysis_engine = CallAnalysisEngine(deepseek_circuit)
    deep_analysis = analysis_engine.deep_analysis
    audio_storage = AudioStorage()
    rotate_audio_cache = audio_storage.rotate_audio_cache
    storage_maintenance = StorageMaintenance(rotate_audio_cache=rotate_audio_cache)
    _storage_maintenance_worker = storage_maintenance._storage_maintenance_worker
    initialize_runtime()
    application_http = ApplicationHTTP()
    analytics_service = AnalyticsService(AnalyticsDependencies(prompt_section=_section, prompt_meta=ANALYSIS_PROMPT_META))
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
    _export_worker = partial(run_application_export_worker, exports_service)
    notification_service = NotificationService(apply_group_filter=apply_group_filter)
    notification_router = create_notification_router(apply_group_filter=apply_group_filter, service=notification_service)
    task_application = TaskApplication(group_operator_ids=group_operator_ids)
    task_router = create_task_router(application=task_application)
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
    operator_catalog = OperatorCatalog(mango_api=_mango_api)
    sync_mango_operators = operator_catalog.sync_mango_operators
    operator_profiles = OperatorProfiles(
        company_context=company_context, deepseek_pause_remaining=deepseek_pause_remaining,
        request_timeout=DEEPSEEK_REQUEST_TIMEOUT, hard_timeout=DEEPSEEK_HARD_TIMEOUT,
    )
    _operator_profile_ai = operator_profiles._operator_profile_ai
    _operator_profile_worker = partial(run_operator_profile_worker, operator_profiles)
    operators_service = OperatorService(OperatorDependencies(
        sync_mango_operators=sync_mango_operators,
        telephony_provider=telephony_provider,
        default_analytics_period=default_analytics_period,
        filtered_calls_query=filtered_calls_query,
        clear_api_cache=_API_CACHE.clear, clear_charts_cache=_CHARTS_CACHE.clear,
    ))
    report_billing = ReportBilling(ReportBillingDependencies(
        money=_money, decimal=_decimal, account=_billing_account, today=_msk_today,
        validate_idempotency=_validate_idempotency, validate_value=_billing_value,
    ))
    report_classifier = ReportClassifier(report_billing, company_context=company_context, system_prompt=SYSTEM_PROMPT)
    reports_service = ReportService(report_billing)
    apply_combined_reports = report_classifier.apply_combined_reports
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
    _research_report_worker = partial(run_research_worker, research_engine, research_pipeline, research_billing, pause_remaining=deepseek_pause_remaining)
    script_service = ScriptService(uploads=UPLOADS)
    script_evaluator = ScriptEvaluator(company_context=company_context)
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
    quota_backlog = QuotaBacklog(download_telephony_recording=download_telephony_recording, enqueue_analysis=enqueue_analysis)
    process_quota_backlog = quota_backlog.process_quota_backlog
    mango_integration = MangoIntegration(enqueue_analysis=enqueue_analysis, process_quota_backlog=process_quota_backlog)
    rostelecom_integration = RostelecomIntegration(enqueue_analysis=enqueue_analysis)
    beeline_integration = BeelineIntegration(enqueue_analysis=enqueue_analysis)
    telephony_worker = TelephonyWorker(mango_integration, rostelecom_integration, beeline_integration,
        sync_mango_operators=sync_mango_operators, process_quota_backlog=process_quota_backlog)
    _start_poll = telephony_worker._start_poll
    _mango_webhook_worker = telephony_worker._mango_webhook_worker
    _rostelecom_webhook_worker = telephony_worker._rostelecom_webhook_worker
    microphone_analysis = MicrophoneAnalysis(request_timeout=DEEPSEEK_REQUEST_TIMEOUT, hard_timeout=DEEPSEEK_HARD_TIMEOUT)
    microphone_processor = MicrophoneProcessor(transcribe=transcribe,
        boundary_decision=microphone_analysis.microphone_boundary_decision, deep_analysis=microphone_analysis.microphone_deep_analysis)
    microphone_uploads = MicrophoneUploads(probe_audio_duration=probe_audio_duration, rotate_audio_cache=rotate_audio_cache)
    microphone_workers = MicrophoneWorkers(microphone_processor)
    _microphone_worker = microphone_workers._microphone_worker
    _microphone_conversation_worker = microphone_workers._microphone_conversation_worker
    live_agent_auth = LiveAgentAuth(login_rate_key=_login_rate_key, login_attempts=_LOGIN_ATTEMPTS)
    live_advice = LiveAdvice()
    live_streaming = LiveStream(generate_advice=live_advice._live_generate_advice)
    identity_sessions = WebSessions()
    identity_profile = IdentityProfile(conversion_enabled=conversion_enabled)
    call_processor = CallProcessor(state=analysis_state, deep_analysis=deep_analysis,
        apply_combined_reports=apply_combined_reports, evaluate_script_internal=evaluate_script_internal,
        download_telephony_recording=download_telephony_recording)
    analysis_workers = AnalysisWorkers(call_processor, analysis_queue, pause_remaining=deepseek_pause_remaining)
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
    return ApplicationServices(
        deepseek_circuit=deepseek_circuit,
        analysis_state=analysis_state,
        analysis_queue=analysis_queue,
        analysis_engine=analysis_engine,
        audio_storage=audio_storage,
        storage_maintenance=storage_maintenance,
        application_http=application_http,
        analytics_service=analytics_service,
        call_queries=call_queries,
        exports_service=exports_service,
        calls_service=calls_service,
        operator_catalog=operator_catalog,
        operator_profiles=operator_profiles,
        operators_service=operators_service,
        report_billing=report_billing,
        report_classifier=report_classifier,
        reports_service=reports_service,
        research_billing=research_billing,
        research_engine=research_engine,
        research_pipeline=research_pipeline,
        research_service=research_service,
        script_service=script_service,
        script_evaluator=script_evaluator,
        settings_service=settings_service,
        quota_backlog=quota_backlog,
        mango_integration=mango_integration,
        rostelecom_integration=rostelecom_integration,
        beeline_integration=beeline_integration,
        telephony_worker=telephony_worker,
        microphone_analysis=microphone_analysis,
        microphone_processor=microphone_processor,
        microphone_uploads=microphone_uploads,
        microphone_workers=microphone_workers,
        live_agent_auth=live_agent_auth,
        live_advice=live_advice,
        live_streaming=live_streaming,
        identity_sessions=identity_sessions,
        identity_profile=identity_profile,
        call_processor=call_processor,
        analysis_workers=analysis_workers,
        startup_workers=startup_workers,
        application_lifecycle=application_lifecycle,
        notification_router=notification_router,
        notification_service=notification_service,
        task_router=task_router,
        task_application=task_application,
        trigger_check_history_job=trigger_check_history_job,
    )


def build_application() -> ApplicationComposition:
    """Attach HTTP routes and startup to one explicitly assembled service graph."""
    services = build_services()
    app = services.application_http.app
    register_routes(app, RouteDependencies(
        analytics_service=services.analytics_service,
        exports_service=services.exports_service,
        notification_router=services.notification_router,
        task_router=services.task_router,
        trigger_check_history_job=services.trigger_check_history_job,
        calls_service=services.calls_service,
        operators_service=services.operators_service,
        reports_service=services.reports_service,
        research_service=services.research_service,
        script_service=services.script_service,
        settings_service=services.settings_service,
        microphone_uploads=services.microphone_uploads,
        live_agent_auth=services.live_agent_auth,
        live_streaming=services.live_streaming,
        identity_sessions=services.identity_sessions,
        identity_profile=services.identity_profile,
    ))
    app.add_event_handler('startup', services.seed)
    return ApplicationComposition(app=app, services=services)
