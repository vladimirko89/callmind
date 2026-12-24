"""Typed application instances shared by HTTP routes and background workers."""
from dataclasses import dataclass
from functools import cached_property
from typing import Awaitable, Callable, Protocol
from fastapi import APIRouter
from app.modules.application.http import ApplicationHTTP
from app.modules.application.lifecycle import ApplicationLifecycle
from app.modules.application.workers import StartupWorkers
from app.modules.tasks.application import TaskApplication
from app.modules.notifications.service import NotificationService
from app.modules.exports.service import ExportService
from app.modules.calls.queries import CallQueries
from app.modules.calls.service import CallService
from app.modules.operators.catalog import OperatorCatalog
from app.modules.operators.profiles import OperatorProfiles
from app.modules.operators.service import OperatorService
from app.modules.analytics.service import AnalyticsService
from app.modules.reports.classification import ReportClassifier
from app.modules.reports.billing import ReportBilling
from app.modules.reports.service import ReportService
from app.modules.research.engine import ResearchEngine
from app.modules.research.billing import ResearchBilling
from app.modules.research.pipeline import ResearchPipeline
from app.modules.research.service import ResearchService
from app.modules.scripts.service import ScriptService
from app.modules.scripts.evaluation import ScriptEvaluator
from app.modules.settings.configuration import SettingsService
from app.modules.billing.backlog import QuotaBacklog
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
from app.modules.identity.sessions import WebSessions
from app.modules.identity.profile import IdentityProfile
from app.modules.call_analysis.resilience import DeepSeekCircuit
from app.modules.call_analysis.state import AnalysisState
from app.modules.call_analysis.engine import CallAnalysisEngine
from app.modules.call_analysis.processing import CallProcessor
from app.modules.call_analysis.queue import AnalysisQueue
from app.modules.call_analysis.worker import AnalysisWorkers
from app.modules.storage.rotation import AudioStorage
from app.modules.storage.maintenance import StorageMaintenance


class TriggerHistoryJob(Protocol):
    def __call__(self, trigger_id: int, limit: int = 50) -> Awaitable[None]: ...


@dataclass(frozen=True)
class ApplicationServices:
    """One assembly; existing database, configuration and module caches remain shared."""
    deepseek_circuit: DeepSeekCircuit
    analysis_state: AnalysisState
    analysis_queue: AnalysisQueue
    analysis_engine: CallAnalysisEngine
    audio_storage: AudioStorage
    storage_maintenance: StorageMaintenance
    application_http: ApplicationHTTP
    analytics_service: AnalyticsService
    call_queries: CallQueries
    exports_service: ExportService
    calls_service: CallService
    operator_catalog: OperatorCatalog
    operator_profiles: OperatorProfiles
    operators_service: OperatorService
    report_billing: ReportBilling
    report_classifier: ReportClassifier
    reports_service: ReportService
    research_billing: ResearchBilling
    research_engine: ResearchEngine
    research_pipeline: ResearchPipeline
    research_service: ResearchService
    script_service: ScriptService
    script_evaluator: ScriptEvaluator
    settings_service: SettingsService
    quota_backlog: QuotaBacklog
    mango_integration: MangoIntegration
    rostelecom_integration: RostelecomIntegration
    beeline_integration: BeelineIntegration
    telephony_worker: TelephonyWorker
    microphone_analysis: MicrophoneAnalysis
    microphone_processor: MicrophoneProcessor
    microphone_uploads: MicrophoneUploads
    microphone_workers: MicrophoneWorkers
    live_agent_auth: LiveAgentAuth
    live_advice: LiveAdvice
    live_streaming: LiveStream
    identity_sessions: WebSessions
    identity_profile: IdentityProfile
    call_processor: CallProcessor
    analysis_workers: AnalysisWorkers
    startup_workers: StartupWorkers
    application_lifecycle: ApplicationLifecycle
    notification_router: APIRouter
    notification_service: NotificationService
    task_router: APIRouter
    task_application: TaskApplication
    trigger_check_history_job: TriggerHistoryJob

    @cached_property
    def seed(self) -> Callable[[], Awaitable[None]]:
        """Keep the registered startup callback and its legacy export identical."""
        return self.application_lifecycle.seed
