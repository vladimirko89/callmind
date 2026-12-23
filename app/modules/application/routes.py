"""Register domain routes once, in the established precedence order."""
from dataclasses import dataclass
from fastapi import APIRouter, FastAPI
from app.modules.exports.api import create_router as create_export_router
from app.modules.exports.service import ExportService
from app.modules.notifications.trigger_api import create_router as create_trigger_router
from app.modules.notifications.telegram_api import create_router as create_telegram_router
from app.modules.calls.service import CallService
from app.modules.calls.api import create_router as create_call_router
from app.modules.operators.service import OperatorService
from app.modules.operators.api import create_router as create_operator_router
from app.modules.analytics.service import AnalyticsService
from app.modules.analytics.api import create_router as create_analytics_router
from app.modules.reports.service import ReportService
from app.modules.reports.api import create_router as create_report_router
from app.modules.research.service import ResearchService
from app.modules.research.api import create_router as create_research_router
from app.modules.scripts.api import create_router as create_script_router
from app.modules.scripts.service import ScriptService
from app.modules.criteria.api import create_router as create_criteria_router
from app.modules.settings.configuration import SettingsService
from app.modules.settings.api import create_router as create_settings_router
from app.modules.billing.api import create_router as create_billing_router
from app.modules.telephony.api import create_router as create_telephony_router
from app.modules.microphones.uploads import MicrophoneUploads
from app.modules.microphones.api import create_router as create_microphone_router
from app.modules.live_assistant.auth import LiveAgentAuth
from app.modules.live_assistant.streaming import LiveStream
from app.modules.live_assistant.api import create_router as create_live_assistant_router
from app.modules.identity.sessions import WebSessions
from app.modules.identity.profile import IdentityProfile
from app.modules.identity.api import create_router as create_identity_router
from app.modules.search.api import create_router as create_search_router
from app.modules.call_analysis.api import create_router as create_call_analysis_router
from .services import TriggerHistoryJob


@dataclass(frozen=True)
class RouteDependencies:
    analytics_service: AnalyticsService
    exports_service: ExportService
    notification_router: APIRouter
    task_router: APIRouter
    trigger_check_history_job: TriggerHistoryJob
    calls_service: CallService
    operators_service: OperatorService
    reports_service: ReportService
    research_service: ResearchService
    script_service: ScriptService
    settings_service: SettingsService
    microphone_uploads: MicrophoneUploads
    live_agent_auth: LiveAgentAuth
    live_streaming: LiveStream
    identity_sessions: WebSessions
    identity_profile: IdentityProfile


def register_routes(app: FastAPI, dependencies: RouteDependencies):
    """Keep static analytics/export paths before dynamic report/call routes."""
    app.include_router(create_analytics_router(dependencies.analytics_service))
    app.include_router(create_export_router(dependencies.exports_service))
    app.include_router(dependencies.notification_router)
    app.include_router(dependencies.task_router)
    app.include_router(create_trigger_router(trigger_check_history_job=dependencies.trigger_check_history_job))
    app.include_router(create_telegram_router())
    app.include_router(create_call_router(dependencies.calls_service))
    app.include_router(create_operator_router(dependencies.operators_service))
    app.include_router(create_report_router(dependencies.reports_service))
    app.include_router(create_research_router(dependencies.research_service))
    app.include_router(create_script_router(dependencies.script_service))
    app.include_router(create_criteria_router())
    app.include_router(create_settings_router(dependencies.settings_service))
    app.include_router(create_billing_router())
    app.include_router(create_telephony_router())
    app.include_router(create_microphone_router(dependencies.microphone_uploads))
    app.include_router(create_live_assistant_router(dependencies.live_agent_auth, dependencies.live_streaming))
    app.include_router(create_identity_router(dependencies.identity_sessions, dependencies.identity_profile))
    app.include_router(create_search_router())
    app.include_router(create_call_analysis_router())
