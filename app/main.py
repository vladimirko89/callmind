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
from app import deepseek_budget, research_reports, conversion_chain, conversion_appeals, live_assistant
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
from app.bootstrap import initialize_runtime, migrate_schema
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

# DeepSeek is an external dependency. Keep a hard upper bound around calls and
# briefly pause the whole analysis queue after transport/API failures so that a
# provider incident cannot occupy every worker with identical requests.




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

initialize_runtime()



def maintain_postgres_schema(s:Session):
    """Idempotent data/schema fixes until all deployments run Alembic automatically."""
    if not DATABASE_URL.startswith('postgresql'): return
    # Schema changes are intentionally idempotent. Never walk the full call history on startup.
    s.execute(text('ALTER TABLE calls ADD COLUMN IF NOT EXISTS audio_size_bytes BIGINT NOT NULL DEFAULT 0'))
    s.execute(text('ALTER TABLE operators ADD COLUMN IF NOT EXISTS analysis_enabled BOOLEAN NOT NULL DEFAULT TRUE'))
    s.execute(text('ALTER TABLE users ADD COLUMN IF NOT EXISTS operator_id INTEGER REFERENCES operators(id)'))
    s.execute(text("ALTER TABLE research_reports ADD COLUMN IF NOT EXISTS analytics_json TEXT NOT NULL DEFAULT '{}'"))
    s.execute(text("ALTER TABLE calls SET (autovacuum_vacuum_scale_factor=0.02, autovacuum_analyze_scale_factor=0.01)"))
    s.execute(text('CREATE INDEX IF NOT EXISTS ix_calls_started_brin ON calls USING brin (started_at) WITH (pages_per_range=32)'))
    s.commit()
    s.execute(text('DELETE FROM operator_groups a USING operator_groups b WHERE a.id>b.id AND a.operator_id=b.operator_id AND a.group_id=b.group_id'))
    s.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS uq_operator_groups_operator_group ON operator_groups (operator_id,group_id)'))
    # Interrupted in-process jobs cannot survive a container restart.
    s.execute(text("UPDATE calls SET status='error', analysis_progress=0, analysis_stage='Ошибка: обработка прервана перезапуском приложения' WHERE status IN ('processing','reanalyzing')"))
    s.execute(text("UPDATE analysis_jobs SET status='queued', available_at=NOW(), updated_at=NOW() WHERE status='processing'"))
    s.execute(text("UPDATE report_classification_jobs SET status='queued', available_at=NOW(), updated_at=NOW() WHERE status='processing'"))
    s.execute(text("UPDATE operator_profile_jobs SET status='queued', available_at=NOW(), updated_at=NOW() WHERE status='processing'"))
    s.execute(text("UPDATE operator_profiles SET status='queued', updated_at=NOW() WHERE status='processing'"))
    s.execute(text("UPDATE export_jobs SET status='queued', progress=0, stage='В очереди' WHERE status='processing'"))
    s.execute(text("UPDATE telephony_webhook_events SET status='pending', available_at=NOW() WHERE status='processing'"))
    s.execute(text("SELECT setval(pg_get_serial_sequence('notifications','id')::regclass, GREATEST(COALESCE((SELECT MAX(id) FROM notifications),0),1), COALESCE((SELECT MAX(id) FROM notifications),0)>0)"))
    s.commit()









def conversion_enabled(s:Session): return feature_enabled(s,'conversion_enabled')








import asyncio




# --- Mango polling (без вебхуков) ---































def probe_audio_duration(path:Path):
    try:
        p=subprocess.run(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],capture_output=True,text=True,timeout=30)
        return max(0,int(round(float((p.stdout or '0').strip())))) if p.returncode==0 else 0
    except Exception: return 0

def _audio_storage_total(s):
    calls=int(s.scalar(select(func.coalesce(func.sum(Call.audio_size_bytes),0)).where(Call.audio_path!='')) or 0)
    microphones=int(s.scalar(select(func.coalesce(func.sum(MicrophoneRecording.audio_size_bytes),0)).where(MicrophoneRecording.audio_path!='')) or 0)
    return calls+microphones

def _configured_audio_storage_limit_gb(s:Session):
    """Return the database setting only; a missing/invalid value must never trigger deletion."""
    value=s.scalar(select(Setting.value).where(Setting.key=='storage_gb_limit'))
    if value is None: return None
    try: limit=float(str(value).strip())
    except (TypeError,ValueError): return None
    return limit if math.isfinite(limit) and limit>=0 else None

def audio_storage_status(s:Session):
    configured_limit=_configured_audio_storage_limit_gb(s)
    limit_gb=0 if configured_limit is None else configured_limit
    used_gb=_audio_storage_total(s)/(1024**3)
    return {'limit_gb':limit_gb,'used_gb':round(used_gb,3),'free_gb':None if limit_gb<=0 else round(max(0,limit_gb-used_gb),3),'configured':configured_limit is not None}








_AUDIO_ROTATION_LOCK=threading.Lock()
_AUDIO_ROTATION_BATCH_SIZE=max(1,min(1000,int(os.getenv('AUDIO_ROTATION_BATCH_SIZE','250'))))
_AUDIO_ROTATION_RECHECK_EVERY=max(1,min(100,int(os.getenv('AUDIO_ROTATION_RECHECK_EVERY','25'))))
_AUDIO_ROTATION_ADVISORY_LOCK=0x43414C4C4D494E44

def rotate_audio_cache(s:Session):
    """Delete at most one small batch of oldest audio while continuously honoring the DB limit."""
    if not _AUDIO_ROTATION_LOCK.acquire(blocking=False): return 0
    removed=0
    try:
        if DATABASE_URL.startswith('postgresql'):
            acquired=bool(s.scalar(text('SELECT pg_try_advisory_xact_lock(:key)'),{'key':_AUDIO_ROTATION_ADVISORY_LOCK}))
            if not acquired:
                s.rollback(); return 0
        limit_gb=_configured_audio_storage_limit_gb(s)
        if limit_gb is None:
            print('Audio rotation skipped: storage_gb_limit is missing or invalid')
            s.rollback(); return 0
        if limit_gb<=0:
            s.rollback(); return 0
        limit_bytes=int(limit_gb*(1024**3)); total=_audio_storage_total(s)
        if total<=limit_bytes:
            s.rollback(); return 0
        ids=s.scalars(select(Call.id).where(Call.audio_path!='',Call.status.notin_(['processing','reanalyzing']),
            Call.id.not_in(select(AnalysisJob.call_id).where(AnalysisJob.status=='processing'))
        ).order_by(Call.started_at,Call.id).limit(_AUDIO_ROTATION_BATCH_SIZE)).all()
        for index,cid in enumerate(ids):
            if index%_AUDIO_ROTATION_RECHECK_EVERY==0:
                current_limit=_configured_audio_storage_limit_gb(s)
                if current_limit is None or current_limit<=0: break
                limit_bytes=int(current_limit*(1024**3))
            if total<=limit_bytes: break
            c=s.get(Call,cid)
            if not c: continue
            size=_call_audio_bytes(c)
            if size<=0: continue
            if not _purge_call_audio(c): continue
            total-=size; removed+=1
        remaining=max(0,_AUDIO_ROTATION_BATCH_SIZE-removed)
        if total>limit_bytes and remaining:
            microphone_ids=s.scalars(select(MicrophoneRecording.id).where(
                MicrophoneRecording.audio_path!='',MicrophoneRecording.status.notin_(['queued','processing']),
                MicrophoneRecording.id.not_in(select(MicrophoneProcessingJob.recording_id).where(MicrophoneProcessingJob.status=='processing'))
            ).order_by(MicrophoneRecording.started_at,MicrophoneRecording.id).limit(remaining)).all()
            for rid in microphone_ids:
                if total<=limit_bytes: break
                recording=s.get(MicrophoneRecording,rid)
                if not recording: continue
                size=int(recording.audio_size_bytes or 0)
                if size<=0:
                    try: size=Path(recording.audio_path).stat().st_size
                    except OSError: size=0
                if size<=0 or not _purge_microphone_audio(recording): continue
                total-=size; removed+=1
        if removed:
            s.commit()
            print(f'Audio rotation removed {removed} file(s); batch limit={_AUDIO_ROTATION_BATCH_SIZE}')
        else: s.rollback()
        return removed
    except Exception:
        s.rollback(); raise
    finally:
        _AUDIO_ROTATION_LOCK.release()




_ACTIVITY_CLEANUP_LAST=0.0
_SERVICE_CLEANUP_LAST=0.0
_MICROPHONE_RETENTION_LAST=0.0

def purge_service_history(s:Session):
    """Bound internal transport history without touching calls or billing journals."""
    cutoff=datetime.utcnow()-timedelta(days=90)
    ids=s.scalars(select(MangoWebhookEvent.id).where(
        MangoWebhookEvent.status=='done',MangoWebhookEvent.received_at<cutoff
    ).order_by(MangoWebhookEvent.received_at,MangoWebhookEvent.id).limit(5000)).all()
    removed=len(ids)
    if ids:
        s.query(MangoWebhookEvent).filter(MangoWebhookEvent.id.in_(ids)).delete(synchronize_session=False)
    telephony_ids=s.scalars(select(TelephonyWebhookEvent.id).where(
        TelephonyWebhookEvent.status=='done',TelephonyWebhookEvent.received_at<cutoff
    ).order_by(TelephonyWebhookEvent.received_at,TelephonyWebhookEvent.id).limit(5000)).all()
    if telephony_ids:
        s.query(TelephonyWebhookEvent).filter(TelephonyWebhookEvent.id.in_(telephony_ids)).delete(synchronize_session=False)
    if ids or telephony_ids: s.commit()
    return removed+len(telephony_ids)

def _storage_maintenance_once():
    global _ACTIVITY_CLEANUP_LAST,_SERVICE_CLEANUP_LAST,_MICROPHONE_RETENTION_LAST
    with SessionLocal() as s:
        result={'audio_removed':rotate_audio_cache(s),'calls_removed':purge_expired_calls(s),
                'missed_calls_removed':purge_expired_missed_calls(s)}
        if time.monotonic()-_MICROPHONE_RETENTION_LAST>=21600:
            result['microphones']=purge_microphone_retention(s)
            _MICROPHONE_RETENTION_LAST=time.monotonic()
        if time.monotonic()-_ACTIVITY_CLEANUP_LAST>=21600:
            result['activity_removed']=s.query(ActivityLog).filter(ActivityLog.created_at<datetime.utcnow()-timedelta(days=60)).delete(synchronize_session=False)
            s.commit(); _ACTIVITY_CLEANUP_LAST=time.monotonic()
        if time.monotonic()-_SERVICE_CLEANUP_LAST>=21600:
            result['webhook_events_removed']=purge_service_history(s)
            result['live_sessions_removed']=s.query(LiveSession).filter(
                LiveSession.updated_at<datetime.utcnow()-timedelta(days=30)).delete(synchronize_session=False)
            s.commit()
            _SERVICE_CLEANUP_LAST=time.monotonic()
        refresh_daily_call_stats(s); return result

async def _storage_maintenance_worker():
    while True:
        await asyncio.sleep(60)
        try: await asyncio.to_thread(_storage_maintenance_once)
        except asyncio.CancelledError: raise
        except Exception as e: print('Storage maintenance error:',type(e).__name__)



































































app=FastAPI(title='ИИ-Аналитик звонков')
app.mount('/static',StaticFiles(directory=BASE/'app/static'),name='static'); templates=Jinja2Templates(directory=BASE/'app/templates')

@app.middleware('http')
async def request_timing(request:Request,call_next):
    """Expose request duration and log slow API responses without query data."""
    started=time.perf_counter(); response=None
    try:
        response=await call_next(request)
        return response
    finally:
        elapsed_ms=round((time.perf_counter()-started)*1000,1)
        if response is not None:
            response.headers['Server-Timing']=f'app;dur={elapsed_ms:.1f}'
            response.headers['X-Response-Time-Ms']=f'{elapsed_ms:.1f}'
        slow_ms=max(100,int(os.getenv('SLOW_API_MS','500')))
        if request.url.path.startswith('/api/') and elapsed_ms>=slow_ms:
            print(json.dumps({'event':'slow_api','method':request.method,'path':request.url.path,
                              'status':getattr(response,'status_code',500),'duration_ms':elapsed_ms},
                             ensure_ascii=False,separators=(',',':')))

@app.on_event('startup')
async def seed():
    process_role=(os.getenv('PROCESS_ROLE','all') or 'all').strip().lower()
    s=SessionLocal()
    if process_role in ('all','worker'):
        maintain_postgres_schema(s)
        microphone_backfilled=backfill_microphone_conversations(s)
        if microphone_backfilled: print('Microphone conversations backfill:',microphone_backfilled)
        historical_recovered=recover_historical_report_queue(s)
        if any(historical_recovered): print('Historical report queue recovery:',historical_recovered)
        task_cleanup=complete_callback_tasks_backfill(s)
        if task_cleanup: print('Task workflow history cleanup:',task_cleanup)
    ensure_initial_admin(s)
    # Real provider operators must survive startup even with demo-like extensions.
    for ext in ('101','102','103'):
        op=s.scalar(select(Operator).where(Operator.extension==ext,
            or_(Operator.beeline_user_id.is_(None),Operator.beeline_user_id==''),
            or_(Operator.mango_user_id.is_(None),Operator.mango_user_id=='')))
        if op:
            s.query(Call).filter(Call.operator_id==op.id).update({'operator_id':None},synchronize_session=False)
            s.delete(op)
    s.commit()
    # стандартные отчёты больше не используются: оставляем только созданные пользователем
    system_ids=[r.id for r in s.scalars(select(Report).where(Report.system==True)).all()]
    if system_ids:
        s.query(ReportCall).filter(ReportCall.report_id.in_(system_ids)).delete(synchronize_session=False)
        s.query(Report).filter(Report.id.in_(system_ids)).delete(synchronize_session=False)
        s.commit()
    ensure_default_criteria(s)
    s.commit()
    init_search_index(s)
    s.close()
    if process_role not in ('all','worker'):
        print(f'Process role {process_role}: HTTP only; background workers are disabled')
        return
    print(f'Process role {process_role}: background workers are enabled')
    _start_poll()
    # сразу при старте подтягиваем актуальный список операторов из Mango (смена организации и т.п.)
    async def _startup_op_sync():
        try:
            s=SessionLocal()
            try:
                if telephony_provider(s)=='mango' and not _last_operator_sync_ok(s):
                    n=await sync_mango_operators(s)
                    setset(s,'mango_operators_last_sync',int(time.time()))
                    s.commit()
                    print('Mango operators sync (startup): обновлено',n,'операторов')
            except Exception as e:
                print('Mango operators sync error (startup):',e)
            finally:
                s.close()
        except Exception as e:
            print('Mango operators sync error (startup):',e)
    asyncio.create_task(_startup_op_sync())
    asyncio.create_task(_backfill_existing_reports_once())
    # Separate lanes: manual recalculation never waits behind the automatic Mango backlog.
    asyncio.create_task(_analysis_worker('manual',manual_lane=True))
    for worker_no in range(max(1,min(int(os.getenv('ANALYSIS_WORKERS','4')),4))):
        asyncio.create_task(_analysis_worker(f'auto-{worker_no}',manual_lane=False))
    asyncio.create_task(_legacy_reanalysis_feeder())
    asyncio.create_task(_report_classification_worker())
    asyncio.create_task(_historical_report_worker())
    asyncio.create_task(_research_report_worker())
    asyncio.create_task(_operator_profile_worker())
    asyncio.create_task(_microphone_worker())
    asyncio.create_task(_microphone_conversation_worker())
    asyncio.create_task(_mango_webhook_worker())
    asyncio.create_task(_rostelecom_webhook_worker())
    asyncio.create_task(_storage_maintenance_worker())
    asyncio.create_task(_export_worker())

@app.get('/',response_class=HTMLResponse)
def index(request:Request): return templates.TemplateResponse('index.html',{'request':request})
@app.get('/app/{path:path}',response_class=HTMLResponse)
def app_route(path:str,request:Request): return templates.TemplateResponse('index.html',{'request':request})

# Register static analytics paths before the remaining dynamic report routes.
analytics_service = AnalyticsService(AnalyticsDependencies(prompt_section=_section, prompt_meta=ANALYSIS_PROMPT_META))
app.include_router(create_analytics_router(analytics_service))
dashboard = analytics_service.dashboard
charts = analytics_service.charts
conversion_dashboard = analytics_service.conversion_dashboard
conversion_prompts = analytics_service.conversion_prompts
conversion_prompts_save = analytics_service.conversion_prompts_save
reports_analytics = analytics_service.reports_analytics
script_abc = analytics_service.script_abc







# Ограничиваем число одновременно обрабатываемых звонков. Слот захватывается
# до выдачи задания из БД, поэтому ожидающие воркеры не помечают звонки как
# processing и не создают ложное впечатление зависшей очереди.




# Each automatic worker cycles independently, so fairness also works with one worker.



























































# Explicit adapters to domains still hosted here. New modules never import main.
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
app.include_router(create_export_router(exports_service))

# Transitional aliases for existing callers and regression tests.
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

async def _export_worker():
    await run_export_worker(exports_service)




notification_router = create_notification_router(apply_group_filter=apply_group_filter)
app.include_router(notification_router)
_notification_router_endpoints = {route.name: route.endpoint for route in notification_router.routes}
notifications = _notification_router_endpoints['notifications']
notification_del = _notification_router_endpoints['notification_del']


task_router = create_task_router(group_operator_ids=group_operator_ids)
app.include_router(task_router)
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
app.include_router(create_trigger_router(trigger_check_history_job=trigger_check_history_job))
app.include_router(create_telegram_router())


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
app.include_router(create_call_router(calls_service))
# Compatibility for remaining domains and legacy callers during migration.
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
app.include_router(create_operator_router(operators_service))
# Compatibility for remaining domains and legacy callers during migration.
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
app.include_router(create_report_router(reports_service))
# Compatibility for remaining domains during the staged migration.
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
app.include_router(create_research_router(research_service))
# Compatibility for remaining domains and explicit administrative operations.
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
app.include_router(create_script_router(script_service))
# Compatibility for the existing call-analysis flow and legacy callers.
scripts = script_service.scripts
script_add = script_service.script_add
script_delete = script_service.script_delete
script_eval = script_service.script_eval
evaluate_script_internal = script_evaluator.evaluate_script_internal

app.include_router(create_criteria_router())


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
app.include_router(create_settings_router(settings_service))
# Compatibility for existing callers during the staged migration.
settings = settings_service.settings
settings_save = settings_service.settings_save


quota_backlog = QuotaBacklog(download_telephony_recording=download_telephony_recording, enqueue_analysis=enqueue_analysis)
process_quota_backlog = quota_backlog.process_quota_backlog
app.include_router(create_billing_router())

# Telephony owns transport/importers/workers; composition supplies analysis and quota callbacks.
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
app.include_router(create_telephony_router())

# Microphone processing receives ASR and shared audio-storage callbacks explicitly.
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
app.include_router(create_microphone_router(microphone_uploads))

# Desktop and web login share the same attempt window and key normalization.
live_agent_auth = LiveAgentAuth(login_rate_key=_login_rate_key, login_attempts=_LOGIN_ATTEMPTS)
live_advice = LiveAdvice()
live_streaming = LiveStream(generate_advice=live_advice._live_generate_advice)
live_agent_login = live_agent_auth.live_agent_login
_live_generate_advice = live_advice._live_generate_advice
live_stream = live_streaming.live_stream
app.include_router(create_live_assistant_router(live_agent_auth, live_streaming))

identity_sessions = WebSessions()
identity_profile = IdentityProfile(conversion_enabled=conversion_enabled)
login = identity_sessions.login
me = identity_profile.me
app.include_router(create_identity_router(identity_sessions, identity_profile))

app.include_router(create_search_router())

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
app.include_router(create_call_analysis_router())
