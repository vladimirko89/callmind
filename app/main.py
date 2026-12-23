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
from app.modules.telephony.live import handle_live_mango_event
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

# DeepSeek is an external dependency. Keep a hard upper bound around calls and
# briefly pause the whole analysis queue after transport/API failures so that a
# provider incident cannot occupy every worker with identical requests.
DEEPSEEK_REQUEST_TIMEOUT=int(os.getenv('DEEPSEEK_REQUEST_TIMEOUT','90'))
DEEPSEEK_HARD_TIMEOUT=int(os.getenv('DEEPSEEK_HARD_TIMEOUT','105'))
DEEPSEEK_CIRCUIT_BASE=int(os.getenv('DEEPSEEK_CIRCUIT_BASE','60'))
DEEPSEEK_CIRCUIT_MAX=int(os.getenv('DEEPSEEK_CIRCUIT_MAX','600'))
_DEEPSEEK_FAILURES=0
_DEEPSEEK_PAUSE_UNTIL=0.0

def deepseek_pause_remaining():
    return max(0,int(_DEEPSEEK_PAUSE_UNTIL-time.monotonic()+0.999))

def record_deepseek_success():
    global _DEEPSEEK_FAILURES,_DEEPSEEK_PAUSE_UNTIL
    _DEEPSEEK_FAILURES=0; _DEEPSEEK_PAUSE_UNTIL=0.0

def record_deepseek_failure():
    global _DEEPSEEK_FAILURES,_DEEPSEEK_PAUSE_UNTIL
    _DEEPSEEK_FAILURES+=1
    delay=min(DEEPSEEK_CIRCUIT_MAX,DEEPSEEK_CIRCUIT_BASE*2**min(_DEEPSEEK_FAILURES-1,4))
    _DEEPSEEK_PAUSE_UNTIL=max(_DEEPSEEK_PAUSE_UNTIL,time.monotonic()+delay)
    return delay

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



def index_call(s:Session, call):
    if not DATABASE_URL.startswith('sqlite'): return
    content='\n'.join([call.phone or '',call.transcript or '',call.summary or '',call.key_facts or '',call.risks or '',call.next_step or '',call.conversion_note or '',normalize_topic(call.topic),call.admin_note or '',call.non_target_reason or '',call.emotion_note or '',call.search_tags or ''])
    try:
        s.execute(text('DELETE FROM call_search_fts WHERE call_id=:id'),{'id':call.id})
        s.execute(text('INSERT INTO call_search_fts(call_id,content) VALUES (:id,:content)'),{'id':call.id,'content':content})
    except Exception: pass

def init_search_index(s:Session):
    if DATABASE_URL.startswith('postgresql'):
        try:
            s.execute(text('CREATE EXTENSION IF NOT EXISTS pg_trgm'))
            # One compact full-text index replaces ten independent wildcard scans.
            search_document="coalesce(phone,'')||' '||coalesce(transcript,'')||' '||coalesce(summary,'')||' '||coalesce(key_facts,'')||' '||coalesce(risks,'')||' '||coalesce(next_step,'')||' '||coalesce(conversion_note,'')||' '||coalesce(topic,'')||' '||coalesce(admin_note,'')||' '||coalesce(search_tags,'')"
            s.execute(text(f"CREATE INDEX IF NOT EXISTS ix_calls_search_vector ON calls USING gin (to_tsvector('simple'::regconfig,{search_document}))"))
            s.execute(text('CREATE INDEX IF NOT EXISTS ix_calls_phone_trgm ON calls USING gin (phone gin_trgm_ops)'))
            s.execute(text('CREATE INDEX IF NOT EXISTS ix_calls_started_at ON calls (started_at DESC)'))
            s.execute(text('CREATE INDEX IF NOT EXISTS ix_calls_operator_started ON calls (operator_id, started_at DESC)'))
            s.execute(text('CREATE INDEX IF NOT EXISTS ix_calls_topic_started ON calls (topic, started_at DESC)'))
            s.commit()
        except Exception as e:
            s.rollback(); print('PostgreSQL search index warning:',e)
        return
    if not DATABASE_URL.startswith('sqlite'): return
    try:
        s.execute(text("CREATE VIRTUAL TABLE IF NOT EXISTS call_search_fts USING fts5(call_id UNINDEXED, content, tokenize='unicode61')"))
        s.execute(text('DELETE FROM call_search_fts'))
        for c in s.scalars(select(Call)).all(): index_call(s,c)
        s.commit()
    except Exception as e: print('FTS init warning:',e)

def keyword_call_ids(s:Session, terms, limit=500):
    """Fast indexed SQLite FTS or PostgreSQL text search fallback."""
    tokens=[t for t in terms if re.fullmatch(r'[0-9A-Za-zА-Яа-яЁё-]+',t)]
    if not tokens: return []
    if DATABASE_URL.startswith('sqlite'):
        match=' AND '.join('"'+t.replace('"','')+'"*' for t in tokens)
        try: return [int(r[0]) for r in s.execute(text('SELECT call_id FROM call_search_fts WHERE call_search_fts MATCH :q ORDER BY bm25(call_search_fts) LIMIT :limit'),{'q':match,'limit':limit}).all()]
        except Exception: return []
    query=' '.join(tokens)
    sql="""SELECT id FROM calls
      WHERE to_tsvector('simple',coalesce(phone,'')||' '||coalesce(transcript,'')||' '||coalesce(summary,'')||' '||coalesce(key_facts,'')||' '||coalesce(risks,'')||' '||coalesce(next_step,'')||' '||coalesce(conversion_note,'')||' '||coalesce(topic,'')||' '||coalesce(admin_note,'')||' '||coalesce(search_tags,''))
            @@ plainto_tsquery('simple',:query)
      ORDER BY started_at DESC LIMIT :limit"""
    return [int(r[0]) for r in s.execute(text(sql),{'query':query,'limit':limit}).all()]

def parse_number(value, default=0.0):
    if value is None or isinstance(value,bool): return default
    if isinstance(value,(int,float)): return float(value)
    raw=str(value).strip().replace('\u00a0',' ').replace(',','.')
    match=re.search(r'-?\d[\d ]*(?:\.\d+)?',raw)
    if not match: return default
    try: return float(match.group(0).replace(' ',''))
    except ValueError: return default

def parse_money(value): return max(0.0,parse_number(value))


def conversion_enabled(s:Session): return feature_enabled(s,'conversion_enabled')








import asyncio

def _text(v):
    if v is None: return ''
    if isinstance(v, list): return '; '.join(str(x) for x in v)
    return str(v) if not isinstance(v, str) else v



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























async def transcribe(s:Session,path:str):
    provider=getset(s,'transcriber',os.getenv('TRANSCRIBER','nexara')).lower()
    nexara_key=getset(s,'nexara_api_key',os.getenv('NEXARA_API_KEY','')) if provider=='nexara' else ''
    release_db_connection(s)
    if provider in ('local_whisper','local_tone'):
        url=os.getenv('LOCAL_ASR_URL','http://local-asr:8080').rstrip('/')
        timeout=httpx.Timeout(connect=10,read=7200,write=600,pool=30)
        async with httpx.AsyncClient(timeout=timeout,trust_env=False) as client:
            with open(path,'rb') as audio:
                response=await client.post(url+'/v1/transcribe',files={'file':(Path(path).name,audio,'application/octet-stream')})
            if response.status_code!=200:
                raise RuntimeError(f'Локальная транскрибация недоступна (HTTP {response.status_code}); звонок будет повторён из очереди')
            data=response.json()
            segments=data.get('segments',[])
            if not isinstance(data.get('text'),str) or not isinstance(segments,list):
                raise RuntimeError('Некорректный ответ локального распознавания')
            for segment in segments:
                if not isinstance(segment,dict) or not all(k in segment for k in ['start','end','speaker','text']):
                    raise RuntimeError('Некорректный результат локального разделения реплик')
            return data['text'],segments
    if provider=='nexara' and nexara_key:
        key=nexara_key
        async with httpx.AsyncClient(timeout=300) as c:
            with open(path,'rb') as f:
                r=await c.post('https://api.nexara.ru/v1/audio/transcriptions',headers={'Authorization':f'Bearer {key}'},files={'file':(Path(path).name,f,'audio/mpeg')},data={'model':'whisper-1','task':'diarize','response_format':'verbose_json'})
            r.raise_for_status(); data=r.json(); return data.get('text',''), data.get('segments',[]) or data.get('utterances',[])
    if os.getenv('ALLOW_DEMO_TRANSCRIPT','0')=='1':
        return demo_transcript(), demo_segments()
    raise RuntimeError('Транскрибация недоступна: проверьте выбранный сервис распознавания')


























def demo_transcript(): return 'Оператор: Добрый день! Компания Альфа, Анна. Чем могу помочь?\nКлиент: Здравствуйте. Я уже третий день жду обратного звонка по доставке. Мне никто не перезвонил.\nОператор: Понимаю вас. Уточню номер заказа.\nКлиент: 45821.\nОператор: Вижу заказ. Я передам информацию менеджеру.\nКлиент: И когда мне перезвонят?\nОператор: Точное время сказать не могу, ожидайте.\nКлиент: Хорошо, буду ждать.'
def demo_segments(): return [
 {'start':0,'end':4,'speaker':'Оператор','text':'Добрый день! Компания Альфа, Анна. Чем могу помочь?'},
 {'start':4,'end':11,'speaker':'Клиент','text':'Здравствуйте. Я уже третий день жду обратного звонка по доставке. Мне никто не перезвонил.'},
 {'start':11,'end':15,'speaker':'Оператор','text':'Понимаю вас. Уточню номер заказа.'},
 {'start':15,'end':17,'speaker':'Клиент','text':'45821.'},
 {'start':17,'end':22,'speaker':'Оператор','text':'Вижу заказ. Я передам информацию менеджеру.'},
 {'start':22,'end':25,'speaker':'Клиент','text':'И когда мне перезвонят?'},
 {'start':25,'end':31,'speaker':'Оператор','text':'Точное время сказать не могу, ожидайте.'},
 {'start':31,'end':34,'speaker':'Клиент','text':'Хорошо, буду ждать.'}]

def fallback_analysis(transcript,criteria):
    low=(transcript or '').lower()
    complained=any(x in low for x in ['жал','никто не','плох','недоволен'])
    waiting=any(x in low for x in ['я перезвоню','мы перезвоним','вам перезвонят','свяжемся с вами','свяжусь с вами','наберу вас','наберём вас'])
    clean=(transcript or '').strip()
    words=re.findall(r'[0-9A-Za-zА-Яа-яЁё]+',clean)
    explicit_quality_issue=any(x in low for x in ['не слышно','плохо слышно','вас не слышно','я вас не слышу','связь прерывается','пропадаете','обрыв связи','[неразборчиво]','(неразборчиво)'])
    # Короткий разговор сам по себе НЕ является фрагментарным.
    fragmented=(len(words)<6) or explicit_quality_issue
    non_target_reason='разговор технически неполноценен / транскрипт фрагментарен' if fragmented else ''
    details=[{'criterion':c.name,'score':7-i%2,'comment':'Критерий выполнен частично.'} for i,c in enumerate(criteria)]
    return {'summary':'Краткая фактическая суть разговора без предположений.','key_facts':'Ключевые факты извлечены из доступного транскрипта.','risks':'Недостаточно данных для подробной оценки.' if fragmented else '', 'next_step':'Перезвонить клиенту.' if waiting else '', 'topic':'Другое','sentiment':'negative' if complained else 'neutral','emotion':{'score':-2 if complained else 0,'label':'negative' if complained else 'neutral','note':'Оценка по доступному тексту.'},'conversion':{'success':False,'upsell_offered':False,'upsell_success':False,'upsell_initiator':'none','upsell_note':'Допродажа не подтверждена.','upsell_evidence':'','sale_amount':0,'note':'Нет подтверждённых данных о конверсии.'},'target':{'is_target':False,'reason':non_target_reason or 'Нет подтверждения нового коммерческого интереса.','complete_conversation':not fragmented},'callback':{'needed':False,'responsible_party':'none','kind':'none','explicit_commitment':False,'confidence':0,'evidence':'','reason':'Без ИИ безопасно подтвердить персональное обязательство перезвонить невозможно.'},'laarc':{'listen':8,'acknowledge':8,'assess':6,'respond':6,'confirm':3,'comment':'Демо-оценка.'},'custom_score':0 if fragmented else (sum(d['score'] for d in details)/len(details) if details else 0),'custom_details':details,'flags':{'waiting':waiting,'complaint':complained},'search_tags':[]}







async def deep_analysis(s, transcript, criteria, reports, triggers, call_started_at=None, call_id=None):
    criteria=sorted(criteria,key=lambda x:x.id);triggers=sorted(triggers,key=lambda x:x.id)
    reports=sorted([r for r in reports if r.active and not r.system],key=lambda x:x.id)
    laarc_enabled=getset(s,'laarc_enabled','1')!='0'
    key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
    if not key:
        a=fallback_analysis(transcript,criteria); a['topic']=normalize_topic(a.get('topic')); a['laarc']=a.get('laarc',{}) if laarc_enabled else {}; return a
    model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
    ctx=company_context(s)
    chain=conversion_chain.history(s,s.get(Call,call_id) if call_id else None,Call,getset,clean_phone,actionable_callback,deepseek_budget.cache)
    schema={'summary':'','key_facts':'','risks':'','next_step':'','topic':'Другое','sentiment':'neutral','emotion':{'score':0,'label':'neutral','note':''},'conversion':{'success':False,'upsell_offered':False,'upsell_success':False,'upsell_initiator':'none','upsell_note':'','upsell_evidence':'','sale_amount':0,'note':''},'target':{'is_target':False,'reason':'','complete_conversation':True,'completeness_evidence':''},'callback':{'needed':False,'responsible_party':'none','kind':'none','explicit_commitment':False,'confidence':0.0,'evidence':'','reason':''},'laarc':{'listen':0,'acknowledge':0,'assess':0,'respond':0,'confirm':0,'comment':''},'custom_score':0,'custom_details':[],'trigger_matches':[],'search_tags':[]}
    if chain: schema={'conversion_review':conversion_chain.review_schema(),**schema}
    sys=f"{SYSTEM_PROMPT}\nРод деятельности компании: {ctx['type'] or 'НЕ УКАЗАН'}\nКраткое описание деятельности: {ctx['description'] or 'НЕ УКАЗАНО'}"
    schema['report_matches']=[{'id':0,'match':False,'confidence':0.0,'reason':'','evidence_for':'','evidence_against':''}] if reports else []
    structure=json.dumps(schema,ensure_ascii=False,separators=(',',':'))
    topics_json=json.dumps(CANONICAL_TOPICS,ensure_ascii=False)
    laarc_instr=('выполни структурный разбор Listen/Acknowledge/Assess/Respond/Confirm по шкале 0-10' if laarc_enabled else 'функция отключена администратором: верни пустой объект laarc={}')
    # --- Редактируемые секции промпта (настройки в /app/settings) ---
    sec_fmt   = _section(s,'prompt_intro').replace('{structure}',structure)
    rules="\n".join(dict.fromkeys([_section(s,k).replace('{topics}',topics_json).replace('{laarc_instruction}',laarc_instr)
                     for k in ['prompt_antihalluc','prompt_complete_target','prompt_target_sales','prompt_conversion','prompt_upsell_offered','prompt_upsell_success','prompt_sale_amount','prompt_emotion',
                               'prompt_callback','prompt_topic','prompt_quality','prompt_laarc','prompt_tags'] if _section(s,k).strip()]))
    prompt=f"""{sec_fmt}
КРИТИЧЕСКИЕ ПРАВИЛА:
{rules}
{CALLBACK_HARD_RULES}
Пиши кратко: summary до 60 слов, остальные пояснения по одному короткому предложению; не повторяй один факт в разных пояснениях без необходимости. Сохрани все требуемые поля и проверки. Не сокращай перечень критериев.
Триггеры: {json.dumps([{'id':t.id,'name':t.name,'description':t.description} for t in triggers],ensure_ascii=False,separators=(',',':'))}
Критерии качества: {json.dumps([{'id':c.id,'name':c.name,'description':c.description} for c in criteria],ensure_ascii=False,separators=(',',':'))}
Пользовательские отчёты: {json.dumps([{'id':r.id,'name':r.name,'condition':r.description,'negative_action':_report_negative_action_hint(r)} for r in reports],ensure_ascii=False,separators=(',',':'))}
{REPORT_MATCH_RULES if reports else 'report_matches=[]: активных пользовательских отчётов нет.'}
{conversion_chain.prompt(chain)}
ТЕКУЩИЙ РАЗГОВОР — результат и оценки относятся только к нему.
Дата и время начала звонка: {call_started_at.isoformat() if call_started_at else 'НЕИЗВЕСТНО'}
Транскрипт:
{transcript}"""
    release_db_connection(s)
    pause=deepseek_pause_remaining()
    if pause: raise RuntimeError(f'DeepSeek временно недоступен; автоматический повтор через {pause} сек.')
    request_body={'model':model,'messages':[{'role':'system','content':sys},{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}
    timeout=httpx.Timeout(DEEPSEEK_REQUEST_TIMEOUT,connect=10,read=DEEPSEEK_REQUEST_TIMEOUT,write=30,pool=10)
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r=await asyncio.wait_for(
                deepseek_budget.tracked_post(c,'deep_analysis',call_id,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json=request_body),
                timeout=DEEPSEEK_HARD_TIMEOUT,
            )
            r.raise_for_status()
            payload=require_object(r.json(),'Ответ DeepSeek API')
            try: content=payload['choices'][0]['message']['content']
            except (KeyError,IndexError,TypeError): raise RuntimeError('DeepSeek вернул ответ без choices[0].message.content')
            if not isinstance(content,str) or not content.strip(): raise RuntimeError('DeepSeek вернул пустой choices[0].message.content')
            try: a=json.loads(content)
            except (TypeError,json.JSONDecodeError) as e: raise RuntimeError(f'DeepSeek вернул некорректный JSON: {e}')
            a=require_object(a)
    except Exception:
        record_deepseek_failure()
        raise
    record_deepseek_success()
    try:
        a=conversion_chain.validate_review(a,chain,transcript)
    except ValueError as exc:
        # Do not let an unsupported, cached confirmation poison every retry.
        key=deepseek_budget.fingerprint('deep_analysis',call_id,request_body)
        s.execute(deepseek_budget.cache.delete().where(deepseek_budget.cache.c.key==key)); s.commit()
        raise RuntimeError(str(exc)) from exc
    a['topic']=normalize_topic(a.get('topic')); return a

async def verify_upsell_claim(s:Session,transcript:str,conversion:dict,call_id=None):
    """Second pass for positive upsell claims; a prior client need cancels upsell."""
    if not bool(conversion.get('upsell_offered')): return conversion
    key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
    if not key:
        conversion.update(upsell_offered=False,upsell_success=False,upsell_initiator='none',upsell_note='Допродажа не подтверждена контрольной проверкой.',upsell_evidence='')
        return conversion
    candidate={'note':conversion.get('upsell_note',''),'evidence':conversion.get('upsell_evidence','')}
    schema={'client_requested_before':False,'client_evidence':'','operator_evidence':'','explanation':''}
    prompt=f"""Проверь заявленную допродажу по ПОЛНОМУ разговору строго в хронологическом порядке.
Кандидат: {json.dumps(candidate,ensure_ascii=False)}

Сначала найди дополнительную услугу кандидата. Затем просмотри ВСЕ более ранние реплики клиента.
client_requested_before=true, если до предложения оператора клиент прямо или косвенно:
- назвал эту услугу, товар, врача или категорию специалиста;
- спросил, к кому обратиться, что выбрать, сколько стоит или можно ли записаться;
- описал потребность, для которой оператор затем лишь подобрал услугу или специалиста.
Например вопрос клиента «мне лучше проконсультироваться с гинекологом-эндокринологом или гинекологом?» означает, что последующее «можно записать вас к гинекологу-эндокринологу» НЕ является допродажей.
Рекомендация конкретного врача, времени или варианта в ответ на потребность клиента не меняет инициатора.
Верни короткую точную цитату клиента в client_evidence. Если более раннего запроса нет, верни точную самостоятельную реплику оператора в operator_evidence.
Не доверяй выводу кандидата — проверь его на противоречие с транскриптом.
Верни только JSON {json.dumps(schema,ensure_ascii=False)}.
Транскрипт:
{transcript}"""
    try:
        model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
        release_db_connection(s)
        async with httpx.AsyncClient(timeout=60) as c:
            r=await deepseek_budget.tracked_post(c,'verify_upsell',call_id,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':'Ты строгий аудитор допродаж. Более ранняя потребность клиента всегда отменяет допродажу оператора.'},{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}})
            r.raise_for_status(); checked=require_object(json.loads(r.json()['choices'][0]['message']['content']))
        client_evidence=str(checked.get('client_evidence') or '').strip(); operator_evidence=str(checked.get('operator_evidence') or '').strip()
        if bool(checked.get('client_requested_before')) or client_evidence:
            conversion.update(upsell_offered=False,upsell_success=False,upsell_initiator='client',upsell_note=str(checked.get('explanation') or 'Дополнительную услугу ранее запросил клиент.'),upsell_evidence=client_evidence)
        elif operator_evidence:
            conversion.update(upsell_initiator='operator',upsell_evidence=operator_evidence,upsell_note=str(checked.get('explanation') or conversion.get('upsell_note') or 'Оператор самостоятельно предложил дополнительную услугу.'))
        else:
            conversion.update(upsell_offered=False,upsell_success=False,upsell_initiator='none',upsell_note='Контрольная проверка не нашла достаточного доказательства допродажи.',upsell_evidence='')
    except Exception as e:
        print('Upsell verification warning:',call_id,e)
        conversion.update(upsell_offered=False,upsell_success=False,upsell_initiator='none',upsell_note='Допродажа не засчитана: контрольная проверка не завершена.',upsell_evidence='')
    return conversion



def apply_completeness_guard(transcript:str, target_data:dict):
    """Conservative guard against false 'fragmentary call' classifications."""
    txt=(transcript or '').strip(); low=txt.lower(); words=re.findall(r'[0-9A-Za-zА-Яа-яЁё]+',txt)
    explicit_patterns=[
        'не слышно','плохо слышно','вас не слышно','я вас не слышу','не слышу вас',
        'связь прерывается','пропадаете','пропадаю','обрыв связи','[неразборчиво]',
        '(неразборчиво)','звук пропадает','ничего не слышно'
    ]
    explicit=any(x in low for x in explicit_patterns)
    very_tiny=len(words)<6
    requested_complete=bool(target_data.get('complete_conversation',True))
    evidence=str(target_data.get('completeness_evidence') or target_data.get('reason') or '').strip()
    if not requested_complete and not (explicit or very_tiny):
        requested_complete=True
        reason=str(target_data.get('reason') or '').lower()
        if 'фрагмент' in reason or 'обрез' in reason or 'неполноцен' in reason:
            target_data['reason']=''
    target_data['complete_conversation']=requested_complete
    if not requested_complete and not evidence:
        target_data['completeness_evidence']='Недостаточно связного речевого материала для достоверной оценки.'
    return target_data

async def analyze_call(s:Session, call:Call):
    async with _ANALYZE_LOCK:
        await _analyze_unlocked_impl(s,call)



async def _analyze_unlocked_impl(s:Session, call:Call):
    telegram_eligible=telegram_notifications.begin_analysis(s,call)
    call.status='processing'; call.analysis_progress=8; call.analysis_stage='Подготовка звонка'; s.commit()
    if call.audio_path and not call.transcript:
        call.analysis_progress=18; call.analysis_stage='Транскрибация аудио'; s.commit()
        call.transcript, segs=await transcribe(s,call.audio_path); call.segments_json=json.dumps(segs,ensure_ascii=False)
        consume_transcription_usage(s,call); s.commit()
    call.analysis_progress=40; call.analysis_stage='Классификация и анализ разговора'; s.commit()
    criteria=s.scalars(select(Criterion).where(Criterion.active==True)).all(); reports=monitored_reports_for_call(s,call); triggers=s.scalars(select(Trigger).where(Trigger.active==True)).all()
    if not (call.transcript or '').strip(): raise RuntimeError('Транскрипт пуст: анализ невозможен')
    a=require_object(await deep_analysis(s,call.transcript,criteria,reports,triggers,(call.started_at+timedelta(hours=3)) if call.started_at else None,call_id=call.id))
    emo=as_object(a.get('emotion')); conv=await verify_upsell_claim(s,call.transcript,as_object(a.get('conversion')),call.id); cb=await verify_callback_candidate(s,call.transcript,as_object(a.get('callback')),call.id)
    tgt=apply_completeness_guard(call.transcript,as_object(a.get('target')))
    initiator=str(conv.get('upsell_initiator') or 'none').strip().lower(); initiator=initiator if initiator in ('operator','client','none') else 'none'
    offered=bool(conv.get('upsell_offered')) and initiator=='operator' and bool(str(conv.get('upsell_evidence') or '').strip())
    call.summary=str(a.get('summary') or ''); call.agreements=''; call.key_facts=_text(a.get('key_facts')); call.risks=_text(a.get('risks')); call.next_step=_text(a.get('next_step')); call.topic=normalize_topic(a.get('topic','Другое')); call.sentiment=str(a.get('sentiment') or 'neutral'); call.emotion_score=parse_number(emo.get('score')); call.emotion_label=str(emo.get('label') or call.sentiment or 'neutral'); call.emotion_note=str(emo.get('note') or ''); call.conversion_success=bool(conv.get('success')); call.upsell_offered=offered; call.upsell_success=bool(conv.get('upsell_success')) and offered; call.upsell_initiator=initiator; call.upsell_note=str(conv.get('upsell_note') or ''); call.upsell_evidence=str(conv.get('upsell_evidence') or ''); call.sale_amount=parse_money(conv.get('sale_amount')); call.conversion_note=str(conv.get('note') or ''); call.target=bool(tgt.get('is_target',False)); call.non_target_reason=str(tgt.get('reason') or ''); call.complete_conversation=bool(tgt.get('complete_conversation',True)); call.quality_eligible=bool(call.target and call.complete_conversation); call.ai_score=0; call.laarc_json=json.dumps(as_object(a.get('laarc')),ensure_ascii=False); call.custom_score=parse_money(a.get('custom_score')) if call.quality_eligible else 0; call.custom_details_json=json.dumps(normalize_criterion_details(object_list(a.get('custom_details')),criteria),ensure_ascii=False); call.search_tags=json.dumps([str(x) for x in a.get('search_tags',[]) if isinstance(x,(str,int,float))] if isinstance(a.get('search_tags'),list) else [],ensure_ascii=False); call.analysis_version=4; call.status='processing'
    call.callback_promised=actionable_callback(cb,call.transcript or '')
    call.callback_evidence=str(cb.get('evidence') or '') if call.callback_promised else ''
    call.conversion_context_json=json.dumps({**(a.get('_conversion_chain') or {}), **conversion_chain.settings(s,getset)},ensure_ascii=False)
    call.analysis_progress=65; call.analysis_stage='Сохранение результатов анализа'; s.commit()
    # Reuse the combined result; only incomplete/failed report validation needs a separate job.
    await apply_combined_reports(s,call,reports,a)
    for m in object_list(a.get('trigger_matches')):
        if m.get('match') and not s.scalar(select(Notification.id).where(Notification.call_id==call.id,Notification.trigger_id==m.get('id'))):
            notification=Notification(trigger_id=m.get('id'),call_id=call.id,title=m.get('title','Сработал триггер'),body=m.get('reason','Разговор соответствует заданному условию.'))
            s.add(notification)
            telegram_notifications.enqueue(s,call,notification,telegram_eligible)
    call.analysis_progress=82; call.analysis_stage='Проверка критериев и скриптов'; s.commit()
    # оценка по всем загруженным скриптам — нужна для конверсии и ABC-анализа
    for sc in s.scalars(select(Script)).all():
        await evaluate_script_internal(s,sc,call)
    call.status='processed'
    # recalc operator — только полноценные целевые разговоры
    if call.operator_id:
        op=s.get(Operator,call.operator_id); avg_custom=s.scalar(select(func.avg(Call.custom_score)).where(Call.operator_id==op.id,Call.status=='processed',Call.quality_eligible==True)) or 0; op.ai_score=0; op.custom_score=round(avg_custom,1)
    call.analysis_progress=100; call.analysis_stage='Готово'; call.status='processed'
    index_call(s,call)
    if task_auto_close_enabled(s): complete_callback_tasks(s,call)
    if task_ai_creation_enabled(s): create_verified_callback_task(s,call,cb)
    maybe_enqueue_operator_profile_refresh(s,call)
    s.commit()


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
    if not s.scalar(select(User).limit(1)):
        initial_password=os.getenv('INITIAL_ADMIN_PASSWORD','')
        if len(initial_password)<12:
            raise RuntimeError('Для первого запуска задайте INITIAL_ADMIN_PASSWORD длиной не менее 12 символов')
        s.add(User(email=os.getenv('INITIAL_ADMIN_EMAIL','admin@example.ru'),name='Администратор',role='admin',password_hash=phash(initial_password)))
    s.commit()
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
_LOGIN_ATTEMPTS={}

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


def _login_rate_key(request:Request,email:str):
    ip=request.client.host if request.client else 'unknown'
    return f'{ip}:{(email or "").strip().lower()}'

@app.post('/api/login')
def login(request:Request,payload:dict,s:Session=Depends(db)):
    email=(payload.get('email') or '').strip()
    password=payload.get('password') or ''
    if not email or not password: raise HTTPException(422,'Введите e-mail и пароль')
    key=_login_rate_key(request,email); now=time.time(); window=300; limit=10
    attempts=[ts for ts in _LOGIN_ATTEMPTS.get(key,[]) if now-ts<window]
    if len(attempts)>=limit: raise HTTPException(429,'Слишком много попыток входа. Повторите через несколько минут')
    u=s.scalar(select(User).where(func.lower(User.email)==email.lower()))
    if not u or not pverify(payload.get('password',''),u.password_hash):
        attempts.append(now); _LOGIN_ATTEMPTS[key]=attempts
        raise HTTPException(401,'Неверный логин или пароль')
    if not u.active: raise HTTPException(403,'Учётная запись отключена. Обратитесь к администратору')
    _LOGIN_ATTEMPTS.pop(key,None)
    add_activity(s,u,'login',request,section='auth',path='/login')
    secure=os.getenv('COOKIE_SECURE','1')!='0'
    r=JSONResponse({'ok':True,'user':{'id':u.id,'name':u.name,'role':u.role}}); r.set_cookie('session',token(u),httponly=True,secure=secure,samesite='lax',max_age=604800); return r
@app.post('/api/logout')
def logout(request:Request,u:User=Depends(current_user),s:Session=Depends(db)):
    add_activity(s,u,'logout',request,section='auth',path='/logout')
    r=JSONResponse({'ok':True}); r.delete_cookie('session',secure=os.getenv('COOKIE_SECURE','1')!='0',samesite='lax'); return r
@app.get('/api/me')
def me(u:User=Depends(current_user),s:Session=Depends(db)):
    result={'id':u.id,'name':u.name,'email':u.email,'role':u.role,'app_version':APP_VERSION,'permissions':user_permissions(u),
            'features':{'research':bool(research_enabled(s) and u.role in ('admin','supervisor')),
                        'conversion':conversion_enabled(s),'tasks':tasks_enabled(s),
                        'historical_reports':historical_reports_enabled(s),'microphones':microphones_enabled(s)}}
    if u.role in ('admin','supervisor'):
        quota=transcription_quota(s); balance=_money(quota['balance']); package_price=_money(quota['package_price'])
        result['billing_balance']=float(balance); result['billing_package_price']=float(package_price)
        result['billing_configured']=bool(quota['configured'])
        result['billing_low_balance']=bool(quota['configured'] and package_price>0 and balance<package_price*Decimal('0.15'))
        s.commit()
    return result

@app.post('/api/activity/view')
def activity_view(request:Request,p:dict,u:User=Depends(current_user),s:Session=Depends(db)):
    path=str(p.get('path') or '')[:500]
    if not path.startswith('/app/'): raise HTTPException(422,'Некорректный путь')
    action,section,entity_type,entity_id=activity_from_path(path)
    add_activity(s,u,action,request,section,entity_type,entity_id,path)
    return {'ok':True}

@app.get('/api/activity-logs')
def activity_logs(page:int=1,page_size:int=50,user_id:int=0,action:str='',section:str='',date_from:str='',date_to:str='',q:str='',u:User=Depends(admin),s:Session=Depends(db)):
    page_size=max(10,min(page_size,100)); page=max(1,page)
    stmt=select(ActivityLog)
    if user_id: stmt=stmt.where(ActivityLog.user_id==user_id)
    if action: stmt=stmt.where(ActivityLog.action==action)
    if section: stmt=stmt.where(ActivityLog.section==section)
    try:
        if date_from: stmt=stmt.where(ActivityLog.created_at>=datetime.fromisoformat(date_from))
        if date_to: stmt=stmt.where(ActivityLog.created_at<datetime.fromisoformat(date_to)+timedelta(days=1))
    except ValueError: raise HTTPException(422,'Неверный формат даты')
    if q:
        term=f'%{q.strip()}%'
        stmt=stmt.where(or_(ActivityLog.user_name.ilike(term),ActivityLog.user_email.ilike(term),ActivityLog.path.ilike(term),ActivityLog.entity_id.ilike(term),ActivityLog.ip_address.ilike(term)))
    total=s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    pages=max(1,(total+page_size-1)//page_size); page=min(page,pages)
    rows=s.scalars(stmt.order_by(ActivityLog.created_at.desc(),ActivityLog.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
    users=[{'id':x.id,'name':x.name,'email':x.email} for x in s.scalars(select(User).order_by(User.name,User.email)).all()]
    return {'items':[{'id':x.id,'user_id':x.user_id,'user_name':x.user_name,'user_email':x.user_email,'user_role':x.user_role,'action':x.action,'section':x.section,'entity_type':x.entity_type,'entity_id':x.entity_id,'path':x.path,'ip_address':x.ip_address,'created_at':msk_iso(x.created_at)} for x in rows],'users':users,'page':page,'page_size':page_size,'total':total,'pages':pages,'retention_days':60}


ANALYSIS_TASKS={}
# Ограничиваем число одновременно обрабатываемых звонков. Слот захватывается
# до выдачи задания из БД, поэтому ожидающие воркеры не помечают звонки как
# processing и не создают ложное впечатление зависшей очереди.
_ANALYZE_LOCK=asyncio.Semaphore(max(1,min(int(os.getenv('ANALYSIS_CONCURRENCY','2')),2)))


def enqueue_analysis(s:Session, call:Call, priority=10, manual=False):
    if not operator_analysis_enabled(s,call.operator_id):
        call.status='operator_disabled'; call.analysis_progress=0
        call.analysis_stage='Анализ отключён для сотрудника'; s.commit()
        return None
    # Serialize inserts too: a webhook can arrive while a worker owns this call.
    s.scalar(select(Call.id).where(Call.id==call.id).with_for_update())
    job=s.scalar(select(AnalysisJob).where(AnalysisJob.call_id==call.id).with_for_update().execution_options(populate_existing=True))
    if job:
        if manual: job.priority=max(job.priority or 0,priority)
        if job.status=='processing' or (job.status=='queued' and not manual):
            s.commit(); return job
        job.status='queued'; job.available_at=datetime.utcnow(); job.updated_at=datetime.utcnow(); job.last_error=''
        job.attempts=0
    else:
        job=AnalysisJob(call_id=call.id,priority=priority,status='queued'); s.add(job)
    call.status='reanalyzing' if manual else 'queued'; call.analysis_progress=3; call.analysis_stage='В приоритетной очереди' if manual else 'В очереди анализа'
    s.commit(); return job

def retry_analysis_job(s,job,error):
    # Empty transcripts are usually silence, tones or unusable audio. Stop after
    # three automatic attempts; an administrator can still retry manually.
    attempts=job.attempts or 1
    job.last_error=str(error)[:2000]; job.updated_at=datetime.utcnow()
    call=s.get(Call,job.call_id)
    if 'Транскрипт пуст' in str(error) and attempts>=3:
        job.status='no_speech'; job.available_at=datetime.utcnow()
        if call:
            call.status='no_speech'; call.analysis_progress=0
            call.analysis_stage='Речь не распознана после 3 попыток'
            # No transcript means there was no semantic analysis. Clear model
            # defaults so this call cannot be counted as target/conversion/etc.
            call.target=False; call.non_target_reason=''; call.complete_conversation=False; call.quality_eligible=False
            call.conversion_success=False; call.upsell_offered=False; call.upsell_success=False; call.conversion_note=''; call.upsell_note=''; call.upsell_evidence=''; call.upsell_initiator='none'
            call.custom_score=0; call.custom_details_json='[]'; call.emotion_score=0; call.emotion_label='neutral'; call.emotion_note=''
        s.commit(); return
    error_text=str(error)
    ai_transient=any(marker in error_text for marker in ('DeepSeek','ReadTimeout','ConnectTimeout','PoolTimeout','RemoteProtocolError','HTTPStatusError','TimeoutError'))
    delay=(max(deepseek_pause_remaining(),min(1800,60*2**min(attempts-1,5))) if ai_transient else (86400 if attempts>=12 else min(21600,30*2**min(attempts-1,10))))
    job.status='queued'
    job.available_at=datetime.utcnow()+timedelta(seconds=delay)
    if attempts>=3: job.priority=-20
    if call:
        if ai_transient:
            call.status='queued'; call.analysis_progress=3
            call.analysis_stage=f'ИИ временно недоступен. Автоповтор через {max(1,(delay+59)//60)} мин.'
        else:
            call.status='error'; call.analysis_progress=0
            call.analysis_stage=error_text[:2000]
    s.commit()

# Each automatic worker cycles independently, so fairness also works with one worker.
ANALYSIS_QUEUE_CYCLE=('live','live','fresh','live','live','backlog','live','live','retry')
_ACTIVE_ANALYSIS_JOBS=set()

def analysis_job_query(manual_lane=False,category=None):
    now=datetime.utcnow()
    lane=AnalysisJob.priority>=100 if manual_lane else AnalysisJob.priority<100
    stmt=select(AnalysisJob).where(AnalysisJob.status=='queued',AnalysisJob.available_at<=now,lane)
    if not manual_lane:
        if category=='live': stmt=stmt.where(AnalysisJob.attempts==0,AnalysisJob.priority>=10)
        elif category=='fresh': stmt=stmt.where(AnalysisJob.attempts==0,AnalysisJob.priority>=0,AnalysisJob.priority<10)
        elif category=='backlog': stmt=stmt.where(AnalysisJob.attempts==0,AnalysisJob.priority<0)
        elif category=='retry': stmt=stmt.where(AnalysisJob.attempts>0)
    # FIFO within each category; fallback also ignores priority to prevent starvation.
    order=[AnalysisJob.priority.desc()] if manual_lane else []
    return stmt.order_by(*order,AnalysisJob.available_at,AnalysisJob.created_at,AnalysisJob.id).with_for_update(skip_locked=True).limit(1)

def claim_analysis_job(s,manual_lane=False,category=None):
    job=s.scalar(analysis_job_query(manual_lane,category))
    if not job and not manual_lane and category:
        job=s.scalar(analysis_job_query(category='live'))
        if not job: job=s.scalar(analysis_job_query())
    if job:
        job.status='processing'; job.attempts=(job.attempts or 0)+1
        job.updated_at=datetime.utcnow(); s.commit()
    return job

def repair_analysis_queue(s):
    """Recover unfinished calls independently of backlog size (single app process)."""
    now=datetime.utcnow()
    stranded=s.scalars(select(AnalysisJob).where(
        (AnalysisJob.status=='failed')|((AnalysisJob.status=='processing')&(AnalysisJob.updated_at<now-timedelta(minutes=5))),
        AnalysisJob.id.not_in(list(_ACTIVE_ANALYSIS_JOBS))
    ).order_by(AnalysisJob.updated_at).limit(20).with_for_update(skip_locked=True)).all()
    for job in stranded:
        job.status='queued'; job.available_at=max(job.available_at or now,now)
        job.updated_at=now
    s.commit()
    candidates=s.scalars(select(Call).options(load_only(
        Call.id,Call.operator_id,Call.status,Call.analysis_progress,Call.analysis_stage
    )).where(
        Call.status.in_(['error','queued','processing','reanalyzing']),
        Call.id.not_in(select(AnalysisJob.call_id)),
        ((Call.transcript!='')|(Call.audio_path!='')|(Call.recording_id!=''))
    ).order_by(Call.started_at,Call.id).limit(20)).all()
    for call in candidates: enqueue_analysis(s,call,priority=-10)
    return len(stranded),len(candidates)

async def _analysis_worker(worker_no=0,manual_lane=False):
    suffix=str(worker_no).rsplit('-',1)[-1]
    turn=int(suffix) if suffix.isdigit() else 0
    while True:
        pause=deepseek_pause_remaining()
        if pause:
            await asyncio.sleep(min(pause,5)); continue
        await _ANALYZE_LOCK.acquire()
        s=SessionLocal(); job_id=None
        try:
            pause=deepseek_pause_remaining()
            if pause:
                await asyncio.sleep(min(pause,5)); continue
            category=ANALYSIS_QUEUE_CYCLE[turn%len(ANALYSIS_QUEUE_CYCLE)]
            job=claim_analysis_job(s,manual_lane,category)
            if not job:
                s.rollback(); await asyncio.sleep(2); continue
            turn+=1; job_id=job.id; _ACTIVE_ANALYSIS_JOBS.add(job_id)
            call=s.get(Call,job.call_id)
            if not call: s.delete(job); s.commit(); continue
            if not operator_analysis_enabled(s,call.operator_id):
                call.status='operator_disabled'; call.analysis_progress=0
                call.analysis_stage='Анализ отключён для сотрудника'
                s.delete(job); s.commit(); continue
            await _reanalyze_unlocked(s,call)
            s.refresh(call)
            if is_analysis_ready(call): s.delete(job); s.commit()
            else: retry_analysis_job(s,job,call.analysis_stage)
        except asyncio.CancelledError:
            s.rollback(); raise
        except Exception as e:
            s.rollback(); print(f'Analysis worker {worker_no} error:',type(e).__name__)
            try:
                job=s.get(AnalysisJob,job_id) if job_id else None
                if job: retry_analysis_job(s,job,'Ошибка обработки: '+type(e).__name__)
            except Exception:
                s.rollback()
            await asyncio.sleep(3)
        finally:
            if job_id is not None: _ACTIVE_ANALYSIS_JOBS.discard(job_id)
            s.close()
            _ANALYZE_LOCK.release()

async def _legacy_reanalysis_feeder():
    """Gradually enqueue legacy calls without delaying manual or fresh Mango analysis."""
    await asyncio.sleep(10)
    while True:
        s=SessionLocal()
        try:
            repaired,missing=repair_analysis_queue(s)
            if repaired or missing: print(f'Queue recovery: {repaired} stranded jobs, {missing} missing jobs')
            max_backlog=max(10,min(int(os.getenv('REANALYSIS_MAX_BACKLOG','40')),200))
            batch_size=max(1,min(int(os.getenv('REANALYSIS_BATCH_SIZE','10')),50))
            pending=s.scalar(select(func.count(AnalysisJob.id)).where(AnalysisJob.status.in_(['queued','processing']),AnalysisJob.priority<100)) or 0
            if pending<max_backlog:
                busy_ids=select(AnalysisJob.call_id)
                candidates=s.scalars(select(Call).options(load_only(
                    Call.id,Call.operator_id,Call.status,Call.analysis_progress,Call.analysis_stage
                )).where(((Call.analysis_version<2)|(Call.status.in_(['error','queued','processing','reanalyzing']))),Call.id.not_in(busy_ids),Call.status.notin_(['quota_exhausted','storage_purged','analytics_expired','no_speech','operator_disabled']),((Call.transcript!='')|(Call.audio_path!='')|(Call.recording_id!=''))).order_by(Call.started_at.desc()).limit(min(batch_size,max_backlog-pending))).all()
                for call in candidates: enqueue_analysis(s,call,priority=-10,manual=False)
                if candidates: print(f'Legacy reanalysis: queued {len(candidates)}, backlog {pending+len(candidates)}/{max_backlog}')
        except asyncio.CancelledError:
            raise
        except Exception as e:
            s.rollback(); print('Legacy reanalysis feeder error:',e)
        finally: s.close()
        await asyncio.sleep(60)

async def _reanalyze_unlocked(s, c):
    """Тело повторного анализа без захвата глобального лока (вызывается под локом)."""
    try:
        c.status='reanalyzing'; c.analysis_progress=5; c.analysis_stage='Подготовка повторного анализа'; s.commit()
        if not c.transcript and not c.audio_path and c.recording_id:
            c.analysis_stage='Получение записи из телефонии'; c.analysis_progress=10; s.commit()
            c.audio_path=await download_telephony_recording(s,c)
            c.audio_size_bytes=_call_audio_bytes(c); s.commit()
            if not c.audio_path: raise RuntimeError('Не удалось получить запись из телефонии')
        await _analyze_unlocked_impl(s,c)
    except Exception as e:
        s.rollback()
        c2=s.get(Call,c.id)
        if c2:
            detail=str(e).strip() or type(e).__name__
            c2.status='error'; c2.analysis_stage=f'Ошибка: {detail}'; c2.analysis_progress=0; s.commit()

async def _reanalyze_background(cid:int):
    s=SessionLocal()
    try:
        c=s.get(Call,cid)
        if not c: return
        async with _ANALYZE_LOCK:
            await _reanalyze_unlocked(s,c)
    finally:
        ANALYSIS_TASKS.pop(cid,None)
        s.close()




















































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


@app.get('/api/users')
def users(u=Depends(manager),s:Session=Depends(db)): return [{'id':x.id,'email':x.email,'name':x.name,'role':x.role,'active':x.active,'operator_id':x.operator_id,'permissions':user_permissions(x)} for x in s.scalars(select(User).order_by(User.name)).all()]

@app.post('/api/users/{uid}/password')
def user_set_password(uid:int,p:dict,u=Depends(admin),s:Session=Depends(db)):
    x=s.get(User,uid)
    if not x: raise HTTPException(404,'Пользователь не найден')
    pwd=(p.get('password') or '').strip()
    if len(pwd)<6: raise HTTPException(400,'Пароль должен быть не короче 6 символов')
    x.password_hash=phash(pwd); s.commit(); return {'ok':True}

@app.post('/api/me/password')
def me_set_password(p:dict,u:User=Depends(current_user),s:Session=Depends(db)):
    old=(p.get('old_password') or ''); new=(p.get('new_password') or '').strip()
    if not pverify(old,u.password_hash): raise HTTPException(400,'Неверный текущий пароль')
    if len(new)<6: raise HTTPException(400,'Пароль должен быть не короче 6 символов')
    u.password_hash=phash(new); s.commit(); return {'ok':True}
@app.post('/api/users')
def user_add(p:dict,u=Depends(manager),s:Session=Depends(db)):
    role=p.get('role','analyst')
    if role not in ('admin','supervisor','analyst'): raise HTTPException(422,'Недопустимая роль пользователя')
    if u.role=='supervisor' and role!='analyst': raise HTTPException(403,'Руководитель может создавать только аналитиков')
    permissions=normalized_analyst_permissions(p.get('permissions') or {},s) if role=='analyst' else {}
    x=User(email=p['email'],name=p['name'],role=role,password_hash=phash(p.get('password','ChangeMe123')),permissions_json=json.dumps(permissions,ensure_ascii=False)); s.add(x); s.commit(); return {'id':x.id}
@app.patch('/api/users/{uid}')
def user_patch(uid:int,p:dict,u=Depends(manager),s:Session=Depends(db)):
    x=s.get(User,uid)
    if not x: raise HTTPException(404,'Пользователь не найден')
    if u.role=='supervisor' and x.role!='analyst': raise HTTPException(403,'Руководитель может редактировать только аналитиков')
    if 'operator_id' in p:
        if u.role!='admin': raise HTTPException(403)
        operator_id=p['operator_id']
        if operator_id is not None and (not isinstance(operator_id,int) or not s.get(Operator,operator_id)):
            raise HTTPException(422,'Сотрудник Mango не найден')
        if operator_id is not None and s.scalar(select(User.id).where(User.operator_id==operator_id,User.id!=uid)):
            raise HTTPException(409,'Сотрудник Mango уже привязан к другой учётной записи')
        x.operator_id=operator_id
    if 'role' in p:
        new_role=str(p['role'])
        if new_role not in ('admin','supervisor','analyst'): raise HTTPException(422,'Недопустимая роль пользователя')
        if new_role!=x.role:
            if u.role!='admin': raise HTTPException(403,'Только администратор может менять роли пользователей')
            if x.id==u.id: raise HTTPException(400,'Нельзя изменить собственную роль')
            if x.role=='admin' and new_role!='admin' and (s.scalar(select(func.count(User.id)).where(User.role=='admin')) or 0)<=1:
                raise HTTPException(400,'Нельзя понизить последнего администратора')
            x.role=new_role
            x.permissions_json=json.dumps(normalized_analyst_permissions(p.get('permissions') or {},s),ensure_ascii=False) if new_role=='analyst' else '{}'
    for k in ['name','active']:
        if k in p:setattr(x,k,p[k])
    if x.role=='analyst' and 'permissions' in p: x.permissions_json=json.dumps(normalized_analyst_permissions(p['permissions'],s),ensure_ascii=False)
    if p.get('password'):x.password_hash=phash(p['password'])
    s.commit(); return {'ok':True}

@app.delete('/api/users/{uid}')
def user_delete(uid:int,u=Depends(manager),s:Session=Depends(db)):
    x=s.get(User,uid)
    if not x: raise HTTPException(404,'Пользователь не найден')
    if x.id==u.id: raise HTTPException(400,'Нельзя удалить собственную учётную запись')
    if u.role=='supervisor' and x.role!='analyst': raise HTTPException(403,'Руководитель может удалять только аналитиков')
    if x.role=='admin' and (s.scalar(select(func.count(User.id)).where(User.role=='admin')) or 0)<=1: raise HTTPException(400,'Нельзя удалить последнего администратора')
    s.query(ClientNote).filter(ClientNote.user_id==x.id).update({'user_id':None})
    s.delete(x); s.commit(); return {'ok':True}












def _search_date_range(q:str):
    q=(q or '').lower(); now=datetime.now(timezone(timedelta(hours=3))).replace(tzinfo=None)
    if 'сегодня' in q: return now.replace(hour=0,minute=0,second=0,microsecond=0), now
    if 'вчера' in q:
        d=(now-timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0); return d,d+timedelta(days=1)
    if 'этот месяц' in q or 'за месяц' in q or 'в этом месяце' in q: return now.replace(day=1,hour=0,minute=0,second=0,microsecond=0),now
    if 'эту неделю' in q or 'за неделю' in q:
        d=(now-timedelta(days=now.weekday())).replace(hour=0,minute=0,second=0,microsecond=0); return d,now
    return None,None

async def search_plan(s:Session,q:str):
    start,end=_search_date_range(q); low=q.lower()
    plan={'intent':'analysis' if any(x in low for x in ['почему','стало больше','стало меньше','динамик','сравни','причин']) else 'calls','retrieval_query':q,'semantic_scan':True,'terms':[],'concepts':[],'date_from':start.isoformat() if start else '', 'date_to':end.isoformat() if end else '', 'sentiment':'negative' if any(x in low for x in ['негативные звонки','негативных звонков','клиент недовол','клиенты недовол','плохие звонки']) else '', 'upsell_offered':False if ('не предлож' in low and any(x in low for x in ['допрод','напит','дополн'])) else None,'upsell_success':None,'conversion_success':None,'target':None,'quality_eligible':None}
    base=[x for x in re.findall(r'[0-9A-Za-zА-Яа-яЁё]{3,}',low) if x not in {'разговоры','разговор','говорили','говорил','говорит','где','которые','про','было','были','звонок','звонки','найти','покажи','сегодня','этот','месяц','почему'}]
    key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
    if not key: plan['terms']=list(dict.fromkeys(base))[:12]; return plan
    ctx=company_context(s); model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
    schema={'intent':'calls','retrieval_query':'','semantic_scan':True,'terms':[],'concepts':[],'date_from':'','date_to':'','sentiment':'','upsell_offered':None,'upsell_success':None,'conversion_success':None,'target':None,'quality_eligible':None,'negated':False}
    prompt=f'''Разбери человеческий поисковый запрос по телефонной аналитике в JSON {json.dumps(schema,ensure_ascii=False)}.
Контекст компании: {ctx['type']}; {ctx['description']}.
Текущее локальное время: {datetime.now(timezone(timedelta(hours=3))).isoformat()}.
intent=analysis если пользователь спрашивает почему, сравнение, динамику или просит объяснение; иначе calls.
retrieval_query = перепиши запрос в условие отбора КОНКРЕТНЫХ звонков, убрав вопросительную/аналитическую оболочку. Пример: «почему в этом месяце стало больше негативных звонков» → «звонки этого месяца с выраженным недовольством/негативной эмоцией клиента»; «почему клиенты отказываются от роллов» → «звонки, где клиент отказался или передумал покупать роллы/суши».
semantic_scan=true почти всегда для смысловых запросов; false только для чистого поиска номера/ID или точной фразы.
terms: 8-30 коротких смысловых слов/словосочетаний для локального поиска. Обязательно расширяй понятия гипонимами, синонимами и конкретными примерами с учётом бизнеса. Например «напитки» должно включать напиток, вода, кола, coca-cola, pepsi, sprite, фанта, сок, лимонад, чай, кофе и другие вероятные напитки; «роллы» — суши и конкретные типы роллов. concepts: 2-8 абстрактных смысловых понятий запроса. Не ограничивайся дословным совпадением. Для запроса «оператор не предложил напитки» upsell_offered=false только если это именно проверка факта предложения как допродажи. Для дат верни ISO.
Запрос: {q}'''
    try:
        release_db_connection(s)
        async with httpx.AsyncClient(timeout=45) as c:
            r=await deepseek_budget.tracked_post(c,'search_plan',None,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}})
            r.raise_for_status(); ai=json.loads(r.json()['choices'][0]['message']['content'])
            for k in schema:
                if k in ai and ai[k] not in ('',None,[]): plan[k]=ai[k]
            plan['terms']=list(dict.fromkeys(base+[str(x).lower().strip() for x in ai.get('terms',[]) if str(x).strip()]))[:30]; plan['concepts']=[str(x).lower().strip() for x in ai.get('concepts',[]) if str(x).strip()][:8]; plan['negated']=bool(plan.get('negated') or any(x in low for x in ['ничего не было про','не было про','не упомина','не обсужда','без ','ничего про','не было никаких']))
    except Exception: plan['terms']=list(dict.fromkeys(base))[:12]
    return plan

def local_context_pool(candidates:list[Call],terms,concepts=None,limit:int=30):
    """Select a small, locally ranked pool before the external semantic check."""
    needles=list(dict.fromkeys(str(x).lower().strip() for x in [*(terms or []),*(concepts or [])] if len(str(x).strip())>=2))[:30]
    ranked=[]
    for position,call in enumerate(candidates):
        hay=' '.join([call.topic or '',call.summary or '',call.key_facts or '',call.risks or '',call.next_step or '',call.conversion_note or '',call.search_tags or '',call.transcript or '']).lower()
        score=sum(3 if needle in (call.search_tags or '').lower() else 1 for needle in needles if needle in hay)
        if score: ranked.append((score,-position,call))
    ranked.sort(key=lambda item:(item[0],item[1]),reverse=True)
    selected=[item[2] for item in ranked[:limit]]
    if len(selected)<limit:
        selected_ids={call.id for call in selected}
        selected.extend(call for call in candidates if call.id not in selected_ids and len(selected)<limit)
    return selected

async def semantic_filter_candidates(s:Session,q:str,candidates:list[Call],limit:int=30,batch_size:int=30,negated=False):
    """Deep semantic reranker over one small, locally selected batch."""
    key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
    if not key or not candidates: return [],{}
    ctx=company_context(s); model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
    selected=[]; meta={}; pool=candidates[:limit]
    for offset in range(0,len(pool),batch_size):
        batch=pool[offset:offset+batch_size]; compact=[]
        for call in batch:
            tr=(call.transcript or '').strip()
            if len(tr)>1800: tr=tr[:1050]+' ... '+tr[-650:]
            try: tags=json.loads(call.search_tags or '[]')
            except Exception: tags=[]
            compact.append({'id':call.id,'topic':normalize_topic(call.topic),'summary':(call.summary or '')[:450],'tags':tags,'transcript':tr})
        prompt=f'''Ты — движок семантического поиска по телефонным звонкам.
Контекст компании: {ctx['type']}; {ctx['description']}.
Запрос пользователя: {q}
Для КАЖДОГО звонка реши, соответствует ли он запросу ПО СМЫСЛУ. Не требуй точного совпадения слов. Учитывай категории и подкатегории (кола/вода/сок/лимонад являются напитками), синонимы, перефразирование, разговорную речь, отрицание, отсутствие действия, роли участников и результат разговора. Для запроса «не предложил напитки» совпадение есть только если предложение напитков было уместно по контексту, но оператор его не сделал. ОСОБОЕ ПРАВИЛО ДЛЯ ЗАПРОСОВ С ОТРИЦАНИЕМ: если запрос означает «ничего не было про ТЕМУ» / «без ТЕМЫ» / «ТЕМА не упоминалась» (например «покажи разговоры где ничего не было про напитки»), то match=true ТОЛЬКО когда тема ПОЛНОСТЬЮ ОТСУТСТВУЕТ в разговоре — ни по словам темы, ни по синонимам, ни по обсуждению. Если тема хоть как-то упоминается (предложение, вопрос, отказ клиента, обсуждение) — ЭТО match=false. Не путай «ничего не было про X» с «отказ от X»: отказ от напитков — это РАЗГОВОР ПРО НАПИТКИ, значит match=false. Не придумывай факты. Если данных недостаточно — match=false.
Верни ТОЛЬКО JSON: {{"matches":[{{"id":1,"match":true,"score":0.97,"reason":"краткая причина"}}]}}. score 0..1.
Звонки: {json.dumps(compact,ensure_ascii=False)}'''
        try:
            release_db_connection(s)
            async with httpx.AsyncClient(timeout=90) as client:
                r=await deepseek_budget.tracked_post(client,'semantic_filter_candidates',None,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':'Классифицируй строго по смыслу запроса. Возвращай JSON.'},{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}})
                r.raise_for_status(); data=json.loads(r.json()['choices'][0]['message']['content'])
            byid={c.id:c for c in batch}
            for item in data.get('matches',[]):
                try: cid=int(item.get('id')); score=float(item.get('score',0) or 0)
                except Exception: continue
                if cid in byid and item.get('match') and score>=0.55:
                    if cid not in meta: selected.append(byid[cid])
                    meta[cid]={'semantic_score':round(score,3),'semantic_reason':str(item.get('reason') or '')}
        except Exception as e:
            print('Semantic search batch warning:',offset,e)
    return selected,meta

def make_search_snippet(c:Call,terms):
    source=' '.join([c.transcript or '',c.summary or '',c.key_facts or '',c.risks or '',c.next_step or '',c.conversion_note or '']).strip()
    if not source: return ''
    low=source.lower(); positions=[]
    for t in terms:
        i=low.find(t.lower())
        if i>=0: positions.append((i,t))
    pos=min([x[0] for x in positions],default=0); start=max(0,pos-110); end=min(len(source),pos+340)
    return ('…' if start else '')+source[start:end]+('…' if end<len(source) else '')

async def explain_search_results(s:Session,q:str,rows:list[Call],plan:dict):
    if plan.get('intent')!='analysis': return ''
    key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY',''))
    compact=[{'date':c.started_at.isoformat(),'topic':normalize_topic(c.topic),'summary':c.summary,'emotion':c.emotion_score,'sentiment':c.sentiment,'target':c.target,'conversion':c.conversion_success,'upsell_offered':c.upsell_offered,'risks':c.risks} for c in rows[:160]]
    comparison=None
    if any(x in q.lower() for x in ['стало больше','стало меньше','сравни']) and plan.get('date_from') and plan.get('date_to'):
        try:
            cur_from=datetime.fromisoformat(str(plan['date_from']).replace('Z','+00:00')).replace(tzinfo=None); cur_to=datetime.fromisoformat(str(plan['date_to']).replace('Z','+00:00')).replace(tzinfo=None); span=max(cur_to-cur_from,timedelta(days=1)); prev_to=cur_from; prev_from=prev_to-span
            pst=select(Call).where(Call.started_at>=prev_from,Call.started_at<prev_to)
            if plan.get('sentiment')=='negative': pst=pst.where(analysis_ready(),(Call.sentiment=='negative')|(Call.emotion_score<0))
            prev=s.scalars(pst).all(); comparison={'current_count':len(rows),'previous_count':len(prev),'previous_from':prev_from.isoformat(),'previous_to':prev_to.isoformat(),'previous':[{'topic':normalize_topic(c.topic),'summary':c.summary,'emotion':c.emotion_score,'risks':c.risks} for c in prev[:100]]}
        except Exception: comparison=None
    if not key:
        neg=sum(1 for c in rows if is_analysis_ready(c) and (c.emotion_score<0 or c.sentiment=='negative')); extra=f" Предыдущий сопоставимый период: {comparison['previous_count']} звонков." if comparison else ''; return f'В выбранной выборке {len(rows)} звонков, негативных — {neg}.{extra} Для детального объяснения причин настройте DeepSeek API.'
    ctx=company_context(s); model=getset(s,'deepseek_model',os.getenv('DEEPSEEK_MODEL','deepseek-v4-flash'))
    prompt=f'''Ответь на аналитический вопрос пользователя по агрегированным данным звонков. Не выдумывай причины, которых нет в данных. Дай 3-7 конкретных выводов и числа. Контекст компании: {ctx['type']}; {ctx['description']}. Вопрос: {q}. Данные текущего периода: {json.dumps(compact,ensure_ascii=False)}. Сравнение с предыдущим периодом: {json.dumps(comparison,ensure_ascii=False) if comparison else 'нет'}'''
    try:
        release_db_connection(s)
        async with httpx.AsyncClient(timeout=60) as c:
            r=await deepseek_budget.tracked_post(c,'explain_search_results',None,'https://api.deepseek.com/chat/completions',headers={'Authorization':f'Bearer {key}','Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':'Ты аналитик колл-центра. Отвечай кратко, фактами, на русском.'},{'role':'user','content':prompt}],'thinking':{'type':'disabled'}}); r.raise_for_status(); return r.json()['choices'][0]['message']['content']
    except Exception: return ''

@app.get('/api/search')
async def search_calls(q:str, direction:str='', operator:int=0, group_id:int=0, mode:str='keyword', page:int=0, page_size:int=20, u=Depends(current_user),s:Session=Depends(db)):
    require_section(u,'calls')
    q=(q or '').strip()
    if len(q)<2: return {'query':q,'terms':[],'results':[],'count':0,'answer':'','page':0,'page_size':page_size,'pages':0,'total':0}
    def _paged(res, total=None):
        total=len(res) if total is None else total
        if page<=0: return {'query':q,'mode':mode,'terms':terms_holder['t'],'results':res,'count':total,'answer':'','page':0,'page_size':page_size,'pages':0,'total':total}
        ps=max(1,min(page_size,100)); pages=max(1,(total+ps-1)//ps); p=min(max(1,page),pages)
        return res[(p-1)*ps:p*ps], p, ps, pages, total
    terms_holder={'t':[]}
    if mode=='keyword':
        terms=list(dict.fromkeys(re.findall(r'[0-9A-Za-zА-Яа-яЁё-]{2,}',q)))[:12]
        terms_holder['t']=terms
        ids=keyword_call_ids(s,terms,500)
        stmt=apply_user_call_filter(apply_group_filter(select(Call).where(Call.id.in_(ids)),s,group_id),u)
        if direction: stmt=stmt.where(Call.direction==direction)
        if operator: stmt=stmt.where(Call.operator_id==operator)
        found={c.id:c for c in s.scalars(stmt).all()}; rows=[found[i] for i in ids if i in found]
        ops={o.id:o.name for o in s.scalars(select(Operator)).all()}
        results=[{'id':c.id,'phone':display_phone(c.phone),'direction':c.direction,'operator':ops.get(c.operator_id,'—'),'operator_id':c.operator_id,'started_at':msk_iso(c.started_at),'duration':c.duration,'topic':normalize_topic(c.topic),'summary':c.summary,'snippet':make_search_snippet(c,terms),'matches':terms,'semantic_score':0,'semantic_reason':''} for c in rows]
        if page<=0:
            return {'query':q,'mode':'keyword','terms':terms,'results':results,'count':len(results),'answer':'','page':0,'page_size':page_size,'pages':0,'total':len(results)}
        total=len(results); ps=max(1,min(page_size,100)); pages=max(1,(total+ps-1)//ps); p=min(max(1,page),pages)
        return {'query':q,'mode':'keyword','terms':terms,'results':results[(p-1)*ps:p*ps],'count':total,'answer':'','page':p,'page_size':ps,'pages':pages,'total':total}
    plan=await search_plan(s,q); terms=plan.get('terms') or []; retrieval_query=(plan.get('retrieval_query') or q).strip()
    stmt=apply_user_call_filter(apply_group_filter(select(Call),s,group_id),u).order_by(Call.started_at.desc())
    try:
        if plan.get('date_from'): stmt=stmt.where(Call.started_at>=datetime.fromisoformat(str(plan['date_from']).replace('Z','+00:00')).replace(tzinfo=None))
        if plan.get('date_to'): stmt=stmt.where(Call.started_at<=datetime.fromisoformat(str(plan['date_to']).replace('Z','+00:00')).replace(tzinfo=None))
    except Exception: pass
    if direction: stmt=stmt.where(Call.direction==direction)
    if operator: stmt=stmt.where(Call.operator_id==operator)
    if plan.get('sentiment')=='negative': stmt=stmt.where(analysis_ready(),(Call.sentiment=='negative')|(Call.emotion_score<0))
    for fld in ['conversion_success','target','quality_eligible']:
        if plan.get(fld) is not None: stmt=stmt.where(getattr(Call,fld)==bool(plan[fld]),Call.analysis_version>=2)
    candidates=s.scalars(stmt.limit(500)).all(); rows=list(candidates); semantic_meta={}
    semantic_pool=local_context_pool(candidates,terms,plan.get('concepts'),30)
    low=' '+q.lower()+' '
    complex_semantics=any(x in low for x in [' не ','не предлож','не сказал','не сделал',' без ','почему','зачем','хотел','просил','недовол','жалоб','отказ','передум','сравни','стало больше','стало меньше'])
    structured_search=any(plan.get(x) is not None for x in ['upsell_offered','upsell_success','conversion_success','target','quality_eligible'])
    lexical=[]
    if terms and plan.get('intent')!='analysis':
        ids=keyword_call_ids(s,terms,500)
        if ids:
            iset=set(ids); lexical=[c for c in candidates if c.id in iset]
        else:
            lexical=[c for c in candidates if any(t.lower() in (' '.join([c.phone or '',c.transcript or '',c.summary or '',c.topic or '',c.search_tags or '']).lower()) for t in terms if t)]
        source_pool=semantic_pool if (complex_semantics or structured_search or len(lexical)<12) else local_context_pool(lexical,terms,plan.get('concepts'),30)
        sem,semantic_meta=await semantic_filter_candidates(s,retrieval_query,source_pool,30,30,negated=plan.get('negated',False))
        rows=sem if sem else lexical
    elif plan.get('intent')=='calls':
        sem,semantic_meta=await semantic_filter_candidates(s,retrieval_query,semantic_pool,30,30,negated=plan.get('negated',False))
        if sem: rows=sem
    elif plan.get('intent')=='analysis' and plan.get('semantic_scan',True):
        # Analytical questions still need a meaningful call-level sample before explaining causes/trends.
        sem,semantic_meta=await semantic_filter_candidates(s,retrieval_query,semantic_pool,30,30)
        if sem: rows=sem
    ops={o.id:o.name for o in s.scalars(select(Operator)).all()}; results=[]
    for c in rows[:200]:
        hay=' '.join([c.phone or '',c.transcript or '',c.summary or '',c.topic or '',c.search_tags or '']).lower(); matched=[t for t in terms if t and t.lower() in hay]
        sm=semantic_meta.get(c.id,{}); score=float(sm.get('semantic_score',0))*100 + len(matched)
        results.append({'id':c.id,'phone':display_phone(c.phone),'direction':c.direction,'operator':ops.get(c.operator_id,'—'),'operator_id':c.operator_id,'started_at':msk_iso(c.started_at),'duration':c.duration,'topic':normalize_topic(c.topic),'summary':c.summary,'custom_score':c.custom_score,'snippet':make_search_snippet(c,matched or terms),'matches':matched,'score':score,'semantic_score':sm.get('semantic_score',0),'semantic_reason':sm.get('semantic_reason',''),'target':c.target,'quality_eligible':c.quality_eligible,'conversion_success':c.conversion_success,'upsell_offered':c.upsell_offered,'emotion_score':c.emotion_score})
    results.sort(key=lambda x:(x['score'],x['started_at']),reverse=True)
    answer=await explain_search_results(s,q,rows,plan)
    total=len(results)
    if page<=0:
        return {'query':q,'terms':terms,'plan':plan,'results':results,'count':total,'answer':answer,'semantic':bool(semantic_meta),'page':0,'page_size':page_size,'pages':0,'total':total}
    ps=max(1,min(page_size,100)); pages=max(1,(total+ps-1)//ps); p=min(max(1,page),pages)
    return {'query':q,'terms':terms,'plan':plan,'results':results[(p-1)*ps:p*ps],'count':total,'answer':answer,'semantic':bool(semantic_meta),'page':p,'page_size':ps,'pages':pages,'total':total}



@app.get('/api/deepseek/usage')
def deepseek_usage(days:int=7,call_id:int=0,u=Depends(admin),s:Session=Depends(db)):
    days=max(1,min(days,366))
    return deepseek_budget.usage_summary(s,datetime.utcnow()-timedelta(days=days),call_id or None)


def _live_session_payload(row:LiveSession|None):
    if not row: return {'active':False}
    return {'active':row.state=='connected','id':row.id,'state':row.state,'phone':row.phone,
            'transcript':row.transcript,'advice':row.advice,'sources':json.loads(row.sources_json or '[]')}


def _live_agent_user(auth:str,s:Session):
    if not auth.startswith('Bearer '): raise HTTPException(401)
    try:
        claims=jwt.decode(auth[7:],SECRET,algorithms=['HS256'])
        if claims.get('purpose')!='live-agent': raise ValueError()
        user=s.get(User,int(claims['sub']))
    except Exception: raise HTTPException(401)
    if not user or not user.active or not user.operator_id: raise HTTPException(403)
    return user


@app.post('/api/live/agent/login')
def live_agent_login(request:Request,p:dict,s:Session=Depends(db)):
    email=str(p.get('email') or '').strip()
    password=str(p.get('password') or '')
    key=_login_rate_key(request,email); now=time.time()
    attempts=[ts for ts in _LOGIN_ATTEMPTS.get(key,[]) if now-ts<300]
    if len(attempts)>=10: raise HTTPException(429,'Слишком много попыток входа')
    user=s.scalar(select(User).where(func.lower(User.email)==email.lower()))
    if not user or not pverify(password,user.password_hash):
        _LOGIN_ATTEMPTS[key]=attempts+[now]
        raise HTTPException(401,'Неверный логин или пароль')
    if not user.active or not user.operator_id: raise HTTPException(403,'Учётная запись не привязана к сотруднику телефонии')
    _LOGIN_ATTEMPTS.pop(key,None)
    credential=jwt.encode({'sub':str(user.id),'purpose':'live-agent',
                           'exp':datetime.now(timezone.utc)+timedelta(hours=12)},SECRET,algorithm='HS256')
    return {'token':credential,'name':user.name,'operator_id':user.operator_id}


@app.get('/api/live/agent/active')
def live_agent_active(request:Request,s:Session=Depends(db)):
    user=_live_agent_user(request.headers.get('authorization',''),s)
    row=s.scalar(select(LiveSession).where(LiveSession.operator_id==user.operator_id,
                                           LiveSession.state.in_(['connected','onhold']),
                                           LiveSession.updated_at>=datetime.utcnow()-timedelta(hours=4))
                 .order_by(LiveSession.updated_at.desc()))
    return _live_session_payload(row)


@app.get('/api/live/active')
def live_active(u:User=Depends(current_user),s:Session=Depends(db)):
    if not u.operator_id: return {'active':False,'mapped':False}
    row=s.scalar(select(LiveSession).where(LiveSession.operator_id==u.operator_id,
                                           LiveSession.updated_at>=datetime.utcnow()-timedelta(hours=4))
                 .order_by(LiveSession.updated_at.desc()))
    return {**_live_session_payload(row),'mapped':True}


@app.get('/api/live/knowledge')
def live_knowledge(u=Depends(admin),s:Session=Depends(db)):
    return [{'id':d.id,'name':d.name,'characters':len(d.text),'created_at':d.created_at.isoformat()}
            for d in s.scalars(select(LiveKnowledgeDocument).order_by(LiveKnowledgeDocument.id.desc())).all()]


@app.post('/api/live/knowledge')
async def live_knowledge_upload(file:UploadFile=File(...),u=Depends(admin),s:Session=Depends(db)):
    name=Path(file.filename or '').name[:255]
    suffix=Path(name).suffix.lower()
    if suffix not in ('.txt','.md','.pdf','.docx'): raise HTTPException(422,'Допустимы TXT, MD, PDF и DOCX')
    content=await file.read(2*1024*1024+1)
    if len(content)>2*1024*1024: raise HTTPException(413,'Документ больше 2 МБ')
    try:
        if suffix in ('.txt','.md'): value=content.decode('utf-8-sig')
        elif suffix=='.pdf':
            from io import BytesIO
            value='\n'.join(page.extract_text() or '' for page in PdfReader(BytesIO(content)).pages[:100])
        else:
            from io import BytesIO
            value='\n'.join(p.text for p in Document(BytesIO(content)).paragraphs)
    except Exception: raise HTTPException(422,'Не удалось прочитать документ')
    if not value.strip(): raise HTTPException(422,'В документе нет текста')
    if len(value)>200000: raise HTTPException(413,'Документ содержит слишком много текста')
    doc=LiveKnowledgeDocument(name=name,text=value); s.add(doc); s.flush()
    for ordinal,part in enumerate(live_assistant.chunks(value)):
        s.add(LiveKnowledgeChunk(document_id=doc.id,ordinal=ordinal,text=part))
    s.commit()
    return {'id':doc.id,'name':doc.name}


@app.delete('/api/live/knowledge/{document_id}')
def live_knowledge_delete(document_id:int,u=Depends(admin),s:Session=Depends(db)):
    doc=s.get(LiveKnowledgeDocument,document_id)
    if not doc: raise HTTPException(404)
    s.query(LiveKnowledgeChunk).filter(LiveKnowledgeChunk.document_id==document_id).delete()
    s.delete(doc); s.commit()
    return {'ok':True}


async def _live_generate_advice(session_id:int):
    s=SessionLocal()
    try:
        row=s.get(LiveSession,session_id)
        if not row or row.state!='connected' or not row.transcript.strip(): return
        key=getset(s,'deepseek_api_key',os.getenv('DEEPSEEK_API_KEY','')).strip()
        if not key: return
        model=getset(s,'deepseek_model','deepseek-v4-flash')
        recent=row.transcript[-2000:]
        candidates=[{'document_id':chunk.document_id,'name':name,'text':chunk.text}
                    for chunk,name in s.execute(select(LiveKnowledgeChunk,LiveKnowledgeDocument.name)
                        .join(LiveKnowledgeDocument,LiveKnowledgeChunk.document_id==LiveKnowledgeDocument.id)
                        .order_by(LiveKnowledgeChunk.id.desc()).limit(5000)).all()]
        sources=live_assistant.retrieve(recent[-700:],candidates)
        if not sources: return
        context='\n\n'.join(f'[{i+1}] {x["name"]}: {x["text"]}' for i,x in enumerate(sources))
        release_db_connection(s)
        async with httpx.AsyncClient(timeout=25,trust_env=False) as client:
            response=await deepseek_budget.tracked_post(client,'live_assistant',None,
                'https://api.deepseek.com/chat/completions',
                headers={'Authorization':f'Bearer {key}'},
                json={'model':model,'thinking':{'type':'disabled'},
                      'messages':[{'role':'system','content':'Ты помощник оператора. Используй только приведённые фрагменты базы знаний. Не выдумывай цены, условия или обещания. Если полезного совета нет, ответь пустой строкой. Дай одну короткую практическую подсказку на русском и номера источников в квадратных скобках.'},
                                  {'role':'user','content':f'Фрагменты базы:\n{context}\n\nПоследний разговор:\n{recent}'}]})
        response.raise_for_status()
        advice=str(response.json()['choices'][0]['message']['content'] or '').strip()[:1000]
        current=s.get(LiveSession,session_id)
        if current and current.state=='connected':
            current.advice=advice
            current.sources_json=json.dumps([{'name':x['name'],'document_id':x['document_id']} for x in sources],ensure_ascii=False)
            s.commit()
    except Exception as exc:
        print('Live assistant advice warning:',type(exc).__name__)
    finally:
        s.close()


@app.websocket('/api/live/stream/{session_id}')
async def live_stream(ws:WebSocket,session_id:int):
    # WebSocket clients cannot set a cookie from the desktop app. The short-lived agent
    # credential is sent as a subprotocol, never as a URL query parameter.
    protocols=ws.scope.get('subprotocols') or []
    credential=next((p[6:] for p in protocols if p.startswith('agent.')),None)
    s=SessionLocal()
    try:
        user=_live_agent_user('Bearer '+(credential or ''),s)
        row=s.get(LiveSession,session_id)
        if not row or row.operator_id!=user.operator_id or row.state!='connected':
            await ws.close(code=1008); return
    except HTTPException:
        await ws.close(code=1008); return
    finally:
        s.close()
    await ws.accept(subprotocol='agent.'+credential)
    asr_url=os.getenv('LIVE_ASR_URL','ws://live-asr:8081/stream')
    last_advice=0.0
    async def read_asr(channel,asr):
        nonlocal last_advice
        async for message in asr:
            data=json.loads(message)
            if data.get('type')!='final' or not str(data.get('text') or '').strip(): continue
            text_value=str(data['text']).strip()[:1000]
            with SessionLocal() as dbs:
                current=dbs.get(LiveSession,session_id)
                if not current or current.state!='connected': break
                current.transcript=(current.transcript+f'\n{channel}: {text_value}')[-20000:]
                current.updated_at=datetime.utcnow(); dbs.commit()
            if time.monotonic()-last_advice>=15:
                last_advice=time.monotonic()
                asyncio.create_task(_live_generate_advice(session_id))
    try:
        async with websockets.connect(asr_url,max_size=65536,proxy=None) as operator_asr, websockets.connect(asr_url,max_size=65536,proxy=None) as client_asr:
            readers=[asyncio.create_task(read_asr('Оператор',operator_asr)),asyncio.create_task(read_asr('Клиент',client_asr))]
            try:
                while True:
                    frame=await ws.receive_bytes()
                    if len(frame)<3 or len(frame)>64001 or frame[0] not in (0,1) or len(frame)%2!=1:
                        await ws.close(code=1003); break
                    with SessionLocal() as dbs:
                        current=dbs.get(LiveSession,session_id)
                        if not current or current.state!='connected':
                            await ws.close(code=1000); break
                    await (operator_asr if frame[0]==0 else client_asr).send(frame[1:])
            except WebSocketDisconnect:
                pass
            finally:
                for task in readers: task.cancel()
                await asyncio.gather(*readers,return_exceptions=True)
    except Exception as exc:
        print('Live ASR stream warning:',type(exc).__name__)
        try: await ws.close(code=1011)
        except Exception: pass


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
