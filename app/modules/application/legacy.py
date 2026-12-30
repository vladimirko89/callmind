"""Historical app.main import surface; new assembly code uses explicit imports."""
import os, json, hashlib, hmac, time, re, shutil, uuid, asyncio, tempfile, subprocess, math, threading, calendar, ssl
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse
import httpx
import websockets
import certifi
import jwt
from app.modules.telephony.providers import beeline
from app import deepseek_budget, research_reports, conversion_chain, conversion_appeals, live_assistant, notification_triggers
from app.modules.notifications.triggers import (
    TRIGGERS_LIMIT_DEFAULT,
    TRIGGERS_LIMIT_LOCK_ID,
    TRIGGERS_LIMIT_MAX,
    _validated_triggers_limit,
    require_trigger_capacity,
    trigger_check_history_job as run_trigger_history,
    triggers_count,
    triggers_limit,
)
from app.excel_exports import build_export_workbook
from fastapi import FastAPI, Request, Depends, HTTPException, UploadFile, File, Form, BackgroundTasks, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import case, and_, or_, create_engine, String, Integer, BigInteger, Float, Numeric, Boolean, Text, Date, DateTime, ForeignKey, select, insert, literal, func, text, UniqueConstraint, Index
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker, Session, load_only
from pypdf import PdfReader
from docx import Document
from app.core.config import (
    BASE, DATA, UPLOADS, EXPORTS, MICROPHONE_UPLOADS, CALLSPEECH_DOWNLOAD_OVERRIDE,
    CALLSPEECH_DOWNLOAD, CALLSPEECH_DOWNLOAD_URL, APP_VERSION, _load_app_version,
    DATABASE_URL, DEFAULT_PUBLIC_BASE_URL, SECRET,
)
from app.core.database import Base, engine, SessionLocal, db, release_db_connection
from app.modules.application.runtime import initialize_runtime
from app.modules.application.schema import migrate_schema, maintain_postgres_schema
from app.modules.application.http import ApplicationHTTP
from app.modules.application.lifecycle import ApplicationLifecycle
from app.modules.application.workers import StartupWorkers, _export_worker as run_application_export_worker
from app.models import (
    User,
    ActivityLog,
    Setting,
    Operator,
    MangoGroup,
    MissedCall,
    OperatorGroup,
    Call,
    MicrophonePoint,
    MicrophoneConversation,
    MicrophoneRecording,
    TranscriptionUsage,
    TranscriptionBillingAccount,
    TranscriptionBalanceAdjustment,
    DailyCallStat,
    Report,
    ReportCall,
    DistributionResult,
    DistributionMatch,
    HistoricalReportOrder,
    HistoricalReportOrderCall,
    BillingTransaction,
    BillingInvoice,
    ResearchReportOrder,
    ResearchReport,
    ResearchReportCall,
    ResearchAnalysis,
    ResearchFinding,
    Criterion,
    Trigger,
    Notification,
    Folder,
    Script,
    ScriptScore,
    Task,
    TaskStatusHistory,
    ClientNote,
    AnalysisJob,
    ReportClassificationJob,
    MicrophoneProcessingJob,
    MicrophoneConversationJob,
    OperatorProfile,
    OperatorProfileJob,
    ExportJob,
    MangoWebhookEvent,
    TelephonyWebhookEvent,
    LiveSession,
    LiveKnowledgeDocument,
    LiveKnowledgeChunk,
)
from app.modules.identity.auth import phash, pverify, token, current_user, admin, manager
from app.modules.identity.access import (
    ANALYST_SECTION_KEYS, DEFAULT_ANALYST_PERMISSIONS,
    user_permissions,
    require_section,
    user_operator_ids,
    normalized_analyst_permissions,
    apply_user_call_filter,
    ensure_call_access,
    ensure_task_access,
)
from app.modules.identity.activity import (
    ACTIVITY_SECTION_ALIASES, ACTIVITY_ENTITY_SECTIONS,
    activity_from_path, activity_ip, add_activity,
)
from app.modules.settings.service import (
    getset, setset, normalize_public_base_url, public_base_url, feature_enabled, require_feature,
)
from app.modules.exports.api import create_router as create_export_router
from app.modules.exports.dependencies import ExportQueries
from app.modules.exports.service import ExportService, EXPORT_SOURCE_SECTIONS, EXPORT_SOURCE_TITLES, EXPORT_LARGE_LIMIT
from app.modules.exports.worker import run_export_worker
from functools import partial
from app.core.values import clean_phone, display_phone, MSK_TZ, msk_iso, require_object, as_object
from app.modules.tasks.constants import (
    TASK_LEGACY_ACTIVE_STATUSES, TASK_PRIMARY_STATUSES, TASK_ACTIVE_STATUSES, TASK_FINAL_STATUSES, TASK_STATE_STATUSES, TASK_STATUSES, CALLBACK_HARD_RULES,
)
from app.modules.tasks.service import (
    canonical_task_status,
    task_state,
    change_task_status,
    _automated_contact_text,
    _client_will_call,
    successful_task_contact,
    _task_cutoff,
    _find_open_task,
    _ensure_task_can_reopen,
    _update_open_task_context,
    complete_callback_tasks,
    task_false_positive_reason,
    create_verified_callback_task,
    complete_callback_tasks_backfill,
    tasks_enabled,
    task_ai_creation_enabled,
    task_auto_close_enabled,
    check_due_tasks,
    _callback_evidence_supported,
    actionable_callback,
    verify_callback_candidate,
)
from app.modules.tasks.api import create_router as create_task_router, _task_ids
from app.modules.notifications import telegram as telegram_notifications
from app.modules.notifications.api import create_router as create_notification_router
from app.modules.notifications.trigger_api import create_router as create_trigger_router
from app.modules.notifications.telegram_api import create_router as create_telegram_router
from app.modules.calls.queries import (
    CANONICAL_TOPICS, normalize_topic, analysis_ready, is_analysis_ready,
    apply_basic_call_filters, _chart_reason_expr, CallQueries,
)
from app.modules.calls.storage import _call_audio_bytes, _purge_call_audio
from app.modules.calls.retention import _delete_expired_call, purge_expired_calls, purge_expired_missed_calls
from app.modules.calls.dependencies import CallDependencies
from app.modules.calls.service import CallService, store_missed_call, call_recording_exists
from app.modules.calls.api import create_router as create_call_router
from app.core.values import object_list
from app.modules.operators.policy import (
    selected_operator_ids, group_operator_ids, apply_group_filter, operator_analysis_enabled, operator_is_enabled,
)
from app.modules.operators.catalog import (
    OperatorCatalog, operator_settings_payload, _operator_lookup, _resolve_operator_id, _beeline_operator, _rostelecom_operator,
)
from app.modules.operators.constants import (
    OPERATOR_PROFILE_REFRESH_CALLS,
    OPERATOR_PROFILE_MIN_CALLS,
    OPERATOR_PROFILE_BATCH_MAX_CALLS,
    OPERATOR_PROFILE_BATCH_MAX_CHARS,
    OPERATOR_PROFILE_DELAY_SECONDS,
    OPERATOR_PROFILE_BATCH_PROMPT_DEFAULT,
    OPERATOR_PROFILE_SYNTHESIS_PROMPT_DEFAULT,
)
from app.modules.operators.profiles import (
    OperatorProfiles,
    operator_profile_enabled,
    operator_profile_selected_ids,
    operator_profile_call_limit,
    operator_profile_prompts,
    enqueue_operator_profile_job,
    maybe_enqueue_operator_profile_refresh,
    _operator_profile_batches,
    _operator_profile_job_current,
    _profile_quote_supported,
    _validated_batch_observations,
    _validated_operator_profile,
    operator_profile_payload,
)
from app.modules.operators.worker import run_operator_profile_worker
from app.modules.operators.dependencies import OperatorDependencies
from app.modules.operators.service import OperatorService
from app.modules.operators.api import create_router as create_operator_router
from app.modules.analytics.cache import _API_CACHE, _API_CACHE_TTL, _CHARTS_CACHE, _CHARTS_CACHE_TTL
from app.modules.analytics.metrics import default_analytics_period, _pct, _chart_metrics, _report_analytics
from app.modules.analytics.queries import _report_filter_boundary, report_filtered_query, report_filtered_ids
from app.modules.analytics.daily import refresh_daily_call_stats
from app.modules.analytics.dependencies import AnalyticsDependencies
from app.modules.analytics.service import AnalyticsService, CONVERSION_PROMPT_KEYS
from app.modules.analytics.api import create_router as create_analytics_router
from app.core.dates import _shift_calendar_months
from app.modules.reports.constants import (
    REPORT_HISTORY_LIMIT, REPORTS_LIMIT_DEFAULT, REPORTS_LIMIT_MAX, REPORTS_LIMIT_LOCK_ID, EXTRA_REPORT_PRICE_DEFAULT, REPORT_CLASSIFICATION_DELAY_SECONDS, HISTORICAL_REPORT_BATCH_SIZE, HISTORICAL_REPORT_DELAY_SECONDS, HISTORICAL_REPORT_MAX_ATTEMPTS, HISTORICAL_REPORT_LEASE_SECONDS, HISTORICAL_REPORT_REQUEST_MAX_CHARS, HISTORICAL_REPORT_TRANSCRIPT_MAX_CHARS, REPORT_MATCH_RULES,
)
from app.modules.reports.policy import historical_reports_enabled, _validated_reports_limit, reports_limit, reports_count, initial_report_calls, require_report_capacity, _historical_source_stmt
from app.modules.reports.queue import enqueue_report_classification, monitored_reports_for_call, _historical_live_queue_busy, recover_historical_report_queue, recover_stale_historical_report_leases
from app.modules.reports.classification import ReportClassifier, _report_negative_action_hint, complete_report_matches, save_report_matches
from app.modules.reports.billing import ReportBilling
from app.modules.reports.dependencies import ReportBillingDependencies
from app.modules.reports.service import ReportService
from app.modules.reports.api import create_router as create_report_router
from app.modules.reports.worker import run_historical_worker, run_classification_worker, backfill_existing_reports_once
from app.modules.research.constants import RESEARCH_BATCH_SIZE, RESEARCH_DELAY_SECONDS, RESEARCH_MAX_ATTEMPTS, RESEARCH_LEASE_SECONDS, RESEARCH_DISCOVERY_SAMPLE, RESEARCH_MAX_CALLS, RESEARCH_TRANSCRIPT_MAX_CHARS
from app.modules.research.policy import research_enabled, require_research_access, _research_filters, _research_source_stmt
from app.modules.research.payloads import _research_categories, _research_summary, research_report_payload, research_filter_payload
from app.modules.research.queue import _sync_research_order, _research_worker_busy, recover_stale_research_leases, _research_update_counters
from app.modules.research.analytics import _research_analytics_data, _research_analytics_cached
from app.modules.research.engine import ResearchEngine, _research_sample_calls, _research_classification_payload
from app.modules.research.billing import ResearchBilling
from app.modules.research.dependencies import ResearchBillingDependencies
from app.modules.research.pipeline import ResearchPipeline
from app.modules.research.service import ResearchService
from app.modules.research.api import create_router as create_research_router
from app.modules.research.worker import run_research_worker
from app.modules.scripts.api import create_router as create_script_router
from app.modules.scripts.service import ScriptService
from app.modules.scripts.evaluation import ScriptEvaluator
from app.modules.scripts.documents import read_script
from app.modules.criteria.api import create_router as create_criteria_router
from app.modules.criteria.service import criteria, criterion_add, criterion_del
from app.modules.criteria.results import normalize_criterion_details
from app.modules.criteria.defaults import ensure_default_criteria
from app.modules.settings.company import COMPANY_TYPES, company_context
from app.modules.settings.prompts import SYSTEM_PROMPT, ANALYSIS_PROMPT_DEFAULTS, ANALYSIS_PROMPT_META, LEGACY_CONVERSION_PROMPTS, _section
from app.modules.settings.integrations import telephony_provider, normalize_rostelecom_api_url
from app.modules.settings.configuration import SettingsService
from app.modules.settings.dependencies import SettingsDependencies
from app.modules.settings.api import create_router as create_settings_router
from app.modules.settings.requisites import (
    ORGANIZATION_SETTING_KEYS, ORGANIZATION_REQUIRED_KEYS, ORGANIZATION_LABELS, INVOICE_PROVIDER_SETTING_KEYS, INVOICE_PROVIDER_REQUIRED_KEYS, INVOICE_PROVIDER_LABELS, organization_requisites, _validate_organization_requisites, organization_customer_snapshot, invoice_provider_requisites, _validate_invoice_provider_requisites, invoice_provider_snapshot
)
from app.modules.billing.money import _decimal, _money, _validate_idempotency, _billing_value
from app.modules.billing.account import _month_bounds, _msk_today, _next_renewal_date, _charge_fixed_payment_for_renewal, _billing_account, _package_total, _package_minute_price, _billing_quote, transcription_quota
from app.modules.billing.transcription import reserve_transcription_usage, consume_transcription_usage, quota_allows, quota_block_message
from app.modules.billing.history import _billing_timestamp_day, _billing_transaction_category, _billing_daily_rows, _billing_history_period
from app.modules.billing.ledger import billing_history, billing_credit, billing_debit, billing_history_reverse
from app.modules.billing.invoices import next_document_number, billing_invoice_create, billing_invoice_pdf
from app.modules.billing.microphones import microphone_price, charge_microphone_conversation
from app.modules.billing.money import _MONEY_QUANT, TranscriptionFundsError
from app.modules.billing.history import BILLING_CATEGORY_LABELS
from app.modules.billing.microphones import MICROPHONE_PRICE_DEFAULT
from app.modules.billing.backlog import QuotaBacklog
from app.modules.billing.api import create_router as create_billing_router
from app.modules.telephony.providers.mango import mango_sign, _mango_api, fetch_mango_stats, _mango_seg_url, _download_one, download_mango
from app.modules.telephony.providers.rostelecom import rostelecom_sign, rostelecom_call_external_id, rostelecom_tls_verify, _rostelecom_api, download_rostelecom
from app.modules.telephony.recordings import download_telephony_recording
from app.modules.live_assistant.events import handle_live_mango_event
from app.modules.telephony.mango import mango_connection_check, _authenticated_mango_payload, mango_event, mango_webhook_status, mango_service_result
from app.modules.telephony.rostelecom import _rostelecom_datetime, _authenticated_rostelecom_payload, rostelecom_connection_check, rostelecom_call_event
from app.modules.telephony.beeline import poll_beeline_missed_once, beeline_check
from app.modules.telephony.worker import _last_operator_sync_ok
from app.modules.telephony.providers.mango import MANGO_FIELDS
from app.modules.telephony.mango import MangoIntegration, _MANGO_POLL_LOCK
from app.modules.telephony.rostelecom import RostelecomIntegration
from app.modules.telephony.beeline import BeelineIntegration
from app.modules.telephony.worker import TelephonyWorker
from app.modules.telephony.api import create_router as create_telephony_router
from app.modules.microphones.policy import microphones_enabled, microphone_conversation_gap, microphone_speech_end_silence, _microphone_retention_days, microphone_audio_retention_days, microphone_transcript_retention_days, clean_microphone_transcript
from app.modules.microphones.auth import _microphone_secret_hash, _new_microphone_activation, _issue_microphone_token, _clear_microphone_connection, microphone_device, _set_microphone_activation
from app.modules.microphones.payloads import _microphone_recording_payload, _microphone_fragment_payload, _microphone_canvas_payload, _microphone_conversation_payload, microphoneDurationLabel
from app.modules.microphones.queue import _schedule_microphone_conversation, _microphone_recording_end, _refresh_microphone_conversation_window, attach_microphone_conversation, enqueue_microphone_recording, backfill_microphone_conversations
from app.modules.microphones.retention import _purge_microphone_audio, _microphone_data_is_busy, _delete_microphone_data, purge_microphone_retention
from app.modules.microphones.devices import _microphone_activation_payload, microphone_create, microphone_update, microphone_point_delete, microphone_activation_code, microphone_activate, microphone_public_status, microphone_device_config, microphone_heartbeat, microphone_device_disconnect, microphone_device_recording
from app.modules.microphones.service import microphone_settings, microphone_settings_save, _microphone_period, _apply_microphone_status_filter, microphones_list, microphone_client_download, microphone_recording_get, microphone_recording_audio, microphone_recording_resume, microphone_conversation_get, microphone_conversation_delete, microphone_conversation_resume
from app.modules.microphones.constants import MICROPHONE_AUDIO_RETENTION_DAYS_DEFAULT, MICROPHONE_TRANSCRIPT_RETENTION_DAYS_DEFAULT, MICROPHONE_RETENTION_DAYS_MAX, MICROPHONE_MAX_UPLOAD_BYTES, MICROPHONE_MAX_ANALYSIS_CHARS, MICROPHONE_ACTIVATION_TTL_HOURS
from app.modules.microphones.analysis import MicrophoneAnalysis
from app.modules.microphones.processing import MicrophoneProcessor
from app.modules.microphones.uploads import MicrophoneUploads
from app.modules.microphones.worker import MicrophoneWorkers
from app.modules.microphones.api import create_router as create_microphone_router
from app.modules.live_assistant.auth import _live_agent_user
from app.modules.live_assistant.sessions import _live_session_payload, live_agent_active, live_active
from app.modules.live_assistant.knowledge import live_knowledge, live_knowledge_upload, live_knowledge_delete
from app.modules.live_assistant.auth import LiveAgentAuth
from app.modules.live_assistant.advice import LiveAdvice
from app.modules.live_assistant.streaming import LiveStream
from app.modules.live_assistant.api import create_router as create_live_assistant_router
from app.modules.identity.rate_limit import _login_rate_key
from app.modules.identity.sessions import logout
from app.modules.identity.users import users, user_set_password, me_set_password, user_add, user_patch, user_delete
from app.modules.identity.activity import activity_view, activity_logs
from app.modules.identity.rate_limit import _LOGIN_ATTEMPTS
from app.modules.identity.sessions import WebSessions
from app.modules.identity.profile import IdentityProfile
from app.modules.identity.bootstrap import ensure_initial_admin
from app.modules.identity.api import create_router as create_identity_router
from app.modules.search.index import index_call, init_search_index, keyword_call_ids
from app.modules.search.planning import _search_date_range, search_plan
from app.modules.search.ranking import local_context_pool, make_search_snippet
from app.modules.search.semantic import semantic_filter_candidates
from app.modules.search.answers import explain_search_results
from app.modules.search.service import search_calls
from app.modules.search.api import create_router as create_search_router
from app.modules.call_analysis.values import parse_number, parse_money, _text
from app.modules.call_analysis.demo import demo_transcript, demo_segments, fallback_analysis
from app.modules.call_analysis.transcription import transcribe
from app.modules.call_analysis.verification import verify_upsell_claim, apply_completeness_guard
from app.modules.call_analysis.queue import enqueue_analysis, analysis_job_query, claim_analysis_job
from app.modules.call_analysis.usage import deepseek_usage
from app.modules.call_analysis.constants import DEEPSEEK_REQUEST_TIMEOUT, DEEPSEEK_HARD_TIMEOUT, DEEPSEEK_CIRCUIT_BASE, DEEPSEEK_CIRCUIT_MAX, ANALYSIS_QUEUE_CYCLE
from app.modules.call_analysis.resilience import DeepSeekCircuit
from app.modules.call_analysis.state import AnalysisState
from app.modules.call_analysis.engine import CallAnalysisEngine
from app.modules.call_analysis.processing import CallProcessor
from app.modules.call_analysis.queue import AnalysisQueue
from app.modules.call_analysis.worker import AnalysisWorkers
from app.modules.call_analysis.api import create_router as create_call_analysis_router
from app.modules.storage.audio import probe_audio_duration
from app.modules.storage.policy import _audio_storage_total, _configured_audio_storage_limit_gb, audio_storage_status
from app.modules.storage.history import purge_service_history
from app.modules.storage.constants import _AUDIO_ROTATION_BATCH_SIZE, _AUDIO_ROTATION_RECHECK_EVERY, _AUDIO_ROTATION_ADVISORY_LOCK
from app.modules.storage.rotation import AudioStorage
from app.modules.storage.maintenance import StorageMaintenance
import asyncio

from app.modules.settings.service import conversion_enabled

from app.modules.live_assistant.mango_client import _live_mango_operator_map, _apply_mango_client_state, _mango_live_state_worker
from app.modules.live_assistant.sessions import _LIVE_PARTIALS, _live_apply_asr_event, live_agent_audio_activity, live_mango_state_source, live_mango_state_source_update
from app.modules.live_assistant.http import live_agent_download
from app.modules.knowledge_base.models import KnowledgeSource, KnowledgeRevision, KnowledgeMessage, KnowledgeScan, KnowledgeConflict, KnowledgeDecision, KnowledgeCandidate, KnowledgeCharge
