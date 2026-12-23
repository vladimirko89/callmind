"""Shared ORM models, kept together during the incremental module migration.

Importing this registry does not create tables or connect to the database.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional
from sqlalchemy import String, Integer, BigInteger, Float, Numeric, Boolean, Text, Date, DateTime, ForeignKey, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class User(Base):
    __tablename__='users'; id:Mapped[int]=mapped_column(primary_key=True); email:Mapped[str]=mapped_column(String(180),unique=True); name:Mapped[str]=mapped_column(String(120)); role:Mapped[str]=mapped_column(String(30),default='analyst'); password_hash:Mapped[str]=mapped_column(String(255)); active:Mapped[bool]=mapped_column(Boolean,default=True); permissions_json:Mapped[str]=mapped_column(Text,default='{}'); operator_id:Mapped[Optional[int]]=mapped_column(ForeignKey('operators.id'),nullable=True,index=True)

class ActivityLog(Base):
    __tablename__='activity_logs'
    id:Mapped[int]=mapped_column(primary_key=True)
    user_id:Mapped[Optional[int]]=mapped_column(Integer,index=True,nullable=True)
    user_name:Mapped[str]=mapped_column(String(120),default='')
    user_email:Mapped[str]=mapped_column(String(180),default='',index=True)
    user_role:Mapped[str]=mapped_column(String(30),default='')
    action:Mapped[str]=mapped_column(String(40),index=True)
    section:Mapped[str]=mapped_column(String(40),default='',index=True)
    entity_type:Mapped[str]=mapped_column(String(40),default='')
    entity_id:Mapped[str]=mapped_column(String(120),default='',index=True)
    path:Mapped[str]=mapped_column(String(500),default='')
    ip_address:Mapped[str]=mapped_column(String(64),default='')
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)

class Setting(Base):
    __tablename__='settings'; key:Mapped[str]=mapped_column(String(100),primary_key=True); value:Mapped[str]=mapped_column(Text,default='')

class Operator(Base):
    beeline_user_id:Mapped[Optional[str]]=mapped_column(String(255),unique=True,index=True)
    __tablename__='operators'; id:Mapped[int]=mapped_column(primary_key=True); name:Mapped[str]=mapped_column(String(120)); extension:Mapped[str]=mapped_column(String(50),default=''); sip:Mapped[str]=mapped_column(String(100),default=''); mango_user_id:Mapped[str]=mapped_column(String(80),default=''); analysis_enabled:Mapped[bool]=mapped_column(Boolean,default=True); ai_score:Mapped[float]=mapped_column(Float,default=0); custom_score:Mapped[float]=mapped_column(Float,default=0)

class MangoGroup(Base):
    __tablename__='mango_groups'; id:Mapped[int]=mapped_column(primary_key=True); mango_id:Mapped[str]=mapped_column(String(80),unique=True); name:Mapped[str]=mapped_column(String(180)); extension:Mapped[str]=mapped_column(String(50),default=''); enabled:Mapped[bool]=mapped_column(Boolean,default=True)

class MissedCall(Base):
    __tablename__='missed_calls'
    id:Mapped[int]=mapped_column(primary_key=True)
    provider:Mapped[str]=mapped_column(String(30),nullable=False)
    external_key:Mapped[str]=mapped_column(String(255),nullable=False,unique=True)
    phone:Mapped[str]=mapped_column(String(60),nullable=False,index=True)
    dialed_number:Mapped[str]=mapped_column(String(60),default='')
    operator_id:Mapped[Optional[int]]=mapped_column(ForeignKey('operators.id'),nullable=True)
    started_at:Mapped[datetime]=mapped_column(DateTime,nullable=False,index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)

class OperatorGroup(Base):
    __tablename__='operator_groups'; __table_args__=(UniqueConstraint('operator_id','group_id',name='uq_operator_groups_operator_group'),); id:Mapped[int]=mapped_column(primary_key=True); operator_id:Mapped[int]=mapped_column(ForeignKey('operators.id')); group_id:Mapped[int]=mapped_column(ForeignKey('mango_groups.id'))

class Call(Base):
    __tablename__='calls'; id:Mapped[int]=mapped_column(primary_key=True); external_id:Mapped[str]=mapped_column(String(180),unique=True); recording_id:Mapped[str]=mapped_column(String(255),default=''); direction:Mapped[str]=mapped_column(String(20),default='incoming'); phone:Mapped[str]=mapped_column(String(60),default=''); operator_id:Mapped[Optional[int]]=mapped_column(ForeignKey('operators.id')); started_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); duration:Mapped[int]=mapped_column(Integer,default=0); audio_path:Mapped[str]=mapped_column(String(500),default=''); transcript:Mapped[str]=mapped_column(Text,default=''); segments_json:Mapped[str]=mapped_column(Text,default='[]'); summary:Mapped[str]=mapped_column(Text,default=''); agreements:Mapped[str]=mapped_column(Text,default=''); topic:Mapped[str]=mapped_column(Text,default='Другое'); sentiment:Mapped[str]=mapped_column(Text,default='neutral'); laarc_json:Mapped[str]=mapped_column(Text,default='{}'); ai_score:Mapped[float]=mapped_column(Float,default=0); custom_score:Mapped[float]=mapped_column(Float,default=0); custom_details_json:Mapped[str]=mapped_column(Text,default='[]'); admin_note:Mapped[str]=mapped_column(Text,default=''); favorite:Mapped[bool]=mapped_column(Boolean,default=False); folder_id:Mapped[Optional[int]]=mapped_column(ForeignKey('folders.id')); status:Mapped[str]=mapped_column(Text,default='processed'); conversion_success:Mapped[bool]=mapped_column(Boolean,default=False); upsell_success:Mapped[bool]=mapped_column(Boolean,default=False); upsell_offered:Mapped[bool]=mapped_column(Boolean,default=False); conversion_note:Mapped[str]=mapped_column(Text,default=''); upsell_note:Mapped[str]=mapped_column(Text,default=''); upsell_evidence:Mapped[str]=mapped_column(Text,default=''); upsell_initiator:Mapped[str]=mapped_column(String(20),default='none'); target:Mapped[bool]=mapped_column(Boolean,default=True); non_target_reason:Mapped[str]=mapped_column(Text,default=''); complete_conversation:Mapped[bool]=mapped_column(Boolean,default=True); quality_eligible:Mapped[bool]=mapped_column(Boolean,default=True); emotion_score:Mapped[float]=mapped_column(Float,default=0); emotion_label:Mapped[str]=mapped_column(Text,default='neutral'); emotion_note:Mapped[str]=mapped_column(Text,default=''); key_facts:Mapped[str]=mapped_column(Text,default=''); risks:Mapped[str]=mapped_column(Text,default=''); next_step:Mapped[str]=mapped_column(Text,default=''); search_tags:Mapped[str]=mapped_column(Text,default='[]'); analysis_version:Mapped[int]=mapped_column(Integer,default=1); analysis_progress:Mapped[int]=mapped_column(Integer,default=0); analysis_stage:Mapped[str]=mapped_column(Text,default='')
    sale_amount:Mapped[float]=mapped_column(Float,default=0)
    audio_size_bytes:Mapped[int]=mapped_column(Integer,default=0)
    callback_promised:Mapped[Optional[bool]]=mapped_column(Boolean,nullable=True)
    callback_evidence:Mapped[str]=mapped_column(Text,default='')
    conversion_context_json:Mapped[str]=mapped_column(Text,default='{}')

class MicrophonePoint(Base):
    __tablename__='microphone_points'
    id:Mapped[int]=mapped_column(primary_key=True)
    name:Mapped[str]=mapped_column(String(160),unique=True)
    active:Mapped[bool]=mapped_column(Boolean,default=True,index=True)
    activation_hash:Mapped[str]=mapped_column(String(64),default='',index=True)
    activation_expires_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)
    token_id:Mapped[Optional[str]]=mapped_column(String(32),nullable=True,unique=True,index=True)
    token_hash:Mapped[str]=mapped_column(String(64),default='')
    device_id:Mapped[str]=mapped_column(String(160),default='')
    app_version:Mapped[str]=mapped_column(String(40),default='')
    last_seen_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True,index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)

class MicrophoneConversation(Base):
    __tablename__='microphone_conversations'
    id:Mapped[int]=mapped_column(primary_key=True)
    point_id:Mapped[int]=mapped_column(ForeignKey('microphone_points.id',ondelete='RESTRICT'),index=True)
    started_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    ended_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    duration:Mapped[int]=mapped_column(Integer,default=0)
    fragment_count:Mapped[int]=mapped_column(Integer,default=0)
    transcript:Mapped[str]=mapped_column(Text,default='')
    segments_json:Mapped[str]=mapped_column(Text,default='[]')
    summary:Mapped[str]=mapped_column(Text,default='')
    topic:Mapped[str]=mapped_column(String(200),default='')
    sentiment:Mapped[str]=mapped_column(String(30),default='neutral')
    analysis_json:Mapped[str]=mapped_column(Text,default='{}')
    status:Mapped[str]=mapped_column(String(30),default='collecting',index=True)
    progress:Mapped[int]=mapped_column(Integer,default=0)
    stage:Mapped[str]=mapped_column(String(240),default='Собираем фрагменты')
    error:Mapped[str]=mapped_column(Text,default='')
    transcript_characters:Mapped[int]=mapped_column(Integer,default=0)
    analyzed_characters:Mapped[int]=mapped_column(Integer,default=0)
    billable_characters:Mapped[int]=mapped_column(Integer,default=0)
    price_per_1000_characters:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    charged_amount:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    billing_status:Mapped[str]=mapped_column(String(30),default='pending',index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    processed_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)

class MicrophoneRecording(Base):
    __tablename__='microphone_recordings'; __table_args__=(UniqueConstraint('point_id','external_id',name='uq_microphone_recordings_point_external'),)
    id:Mapped[int]=mapped_column(primary_key=True)
    point_id:Mapped[int]=mapped_column(ForeignKey('microphone_points.id',ondelete='RESTRICT'),index=True)
    conversation_id:Mapped[Optional[int]]=mapped_column(ForeignKey('microphone_conversations.id',ondelete='CASCADE'),nullable=True,index=True)
    external_id:Mapped[str]=mapped_column(String(160),index=True)
    started_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    duration:Mapped[int]=mapped_column(Integer,default=0)
    audio_path:Mapped[str]=mapped_column(String(500),default='')
    audio_size_bytes:Mapped[int]=mapped_column(BigInteger,default=0)
    transcript:Mapped[str]=mapped_column(Text,default='')
    segments_json:Mapped[str]=mapped_column(Text,default='[]')
    summary:Mapped[str]=mapped_column(Text,default='')
    topic:Mapped[str]=mapped_column(String(200),default='')
    sentiment:Mapped[str]=mapped_column(String(30),default='neutral')
    analysis_json:Mapped[str]=mapped_column(Text,default='{}')
    status:Mapped[str]=mapped_column(String(30),default='queued',index=True)
    progress:Mapped[int]=mapped_column(Integer,default=0)
    stage:Mapped[str]=mapped_column(String(240),default='В очереди')
    error:Mapped[str]=mapped_column(Text,default='')
    transcript_characters:Mapped[int]=mapped_column(Integer,default=0)
    analyzed_characters:Mapped[int]=mapped_column(Integer,default=0)
    billable_characters:Mapped[int]=mapped_column(Integer,default=0)
    price_per_1000_characters:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    charged_amount:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    billing_status:Mapped[str]=mapped_column(String(30),default='pending',index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    processed_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)

class TranscriptionUsage(Base):
    __tablename__='transcription_usage'; __table_args__=(UniqueConstraint('call_id',name='uq_transcription_usage_call'),)
    id:Mapped[int]=mapped_column(primary_key=True); call_id:Mapped[int]=mapped_column(Integer,index=True); period_start:Mapped[date]=mapped_column(Date,index=True); seconds:Mapped[int]=mapped_column(Integer,default=0); status:Mapped[str]=mapped_column(String(20),default='reserved',index=True); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True); consumed_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)
    within_limit_seconds:Mapped[int]=mapped_column(Integer,default=0); over_limit_seconds:Mapped[int]=mapped_column(Integer,default=0)
    price_within_limit:Mapped[Decimal]=mapped_column(Numeric(12,6),default=Decimal('0')); price_over_limit:Mapped[Decimal]=mapped_column(Numeric(12,6),default=Decimal('0'))
    charged_amount:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0')); balance_before:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0')); balance_after:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))

class TranscriptionBillingAccount(Base):
    __tablename__='transcription_billing_accounts'
    id:Mapped[int]=mapped_column(Integer,primary_key=True,default=1)
    balance:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    price_within_limit:Mapped[Decimal]=mapped_column(Numeric(12,6),default=Decimal('0'))
    price_over_limit:Mapped[Decimal]=mapped_column(Numeric(12,6),default=Decimal('0'))
    package_price:Mapped[Decimal]=mapped_column(Numeric(14,2),default=Decimal('0'))
    fixed_monthly_payment:Mapped[Decimal]=mapped_column(Numeric(14,2),default=Decimal('0'))
    package_charged_amount:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    package_pricing_base_seconds:Mapped[int]=mapped_column(BigInteger,default=0)
    package_pricing_base_amount:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    period_start:Mapped[date]=mapped_column(Date)
    next_renewal_date:Mapped[date]=mapped_column(Date)
    renewal_day:Mapped[int]=mapped_column(Integer,default=1)
    used_seconds:Mapped[int]=mapped_column(BigInteger,default=0)
    configured:Mapped[bool]=mapped_column(Boolean,default=False)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)

class TranscriptionBalanceAdjustment(Base):
    __tablename__='transcription_balance_adjustments'
    id:Mapped[int]=mapped_column(primary_key=True)
    user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True,index=True)
    balance_before:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    balance_after:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    delta:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)

class DailyCallStat(Base):
    __tablename__='daily_call_stats'; __table_args__=(UniqueConstraint('day','operator_id','direction','topic',name='uq_daily_call_stats_dimensions'),)
    id:Mapped[int]=mapped_column(primary_key=True); day:Mapped[datetime]=mapped_column(Date,index=True); operator_id:Mapped[Optional[int]]=mapped_column(Integer,index=True); direction:Mapped[str]=mapped_column(String(20)); topic:Mapped[str]=mapped_column(Text); calls:Mapped[int]=mapped_column(Integer,default=0); duration:Mapped[int]=mapped_column(Integer,default=0); eligible:Mapped[int]=mapped_column(Integer,default=0); score_sum:Mapped[float]=mapped_column(Float,default=0); target_calls:Mapped[int]=mapped_column(Integer,default=0); converted:Mapped[int]=mapped_column(Integer,default=0); upsell_offered:Mapped[int]=mapped_column(Integer,default=0); upsell_success:Mapped[int]=mapped_column(Integer,default=0); negative:Mapped[int]=mapped_column(Integer,default=0); no_speech:Mapped[int]=mapped_column(Integer,default=0)

class Report(Base):
    __tablename__='reports'
    id:Mapped[int]=mapped_column(primary_key=True)
    name:Mapped[str]=mapped_column(String(160))
    description:Mapped[str]=mapped_column(Text)
    system:Mapped[bool]=mapped_column(Boolean,default=False)
    active:Mapped[bool]=mapped_column(Boolean,default=True)
    report_type:Mapped[str]=mapped_column(String(30),default='live',index=True)
    monitor_new_calls:Mapped[bool]=mapped_column(Boolean,default=True,index=True)
    paid_over_limit:Mapped[bool]=mapped_column(Boolean,default=False,index=True)
    price_per_minute:Mapped[Decimal]=mapped_column(Numeric(12,6),default=Decimal('0'))
    billing_status:Mapped[str]=mapped_column(String(30),default='included',index=True)
    billing_error:Mapped[str]=mapped_column(Text,default='')
    billing_pause_call_id:Mapped[int]=mapped_column(BigInteger,default=0)
    creation_key:Mapped[Optional[str]]=mapped_column(String(160),nullable=True,unique=True,index=True)
    creation_hash:Mapped[str]=mapped_column(String(64),default='')
    created_by_user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)

class ReportCall(Base):
    __tablename__='report_calls'; __table_args__=(UniqueConstraint('report_id','call_id',name='uq_report_calls_report_call'),)
    id:Mapped[int]=mapped_column(primary_key=True); report_id:Mapped[int]=mapped_column(ForeignKey('reports.id',ondelete='CASCADE')); call_id:Mapped[int]=mapped_column(ForeignKey('calls.id',ondelete='CASCADE')); reason:Mapped[str]=mapped_column(Text,default='')

class HistoricalReportOrder(Base):
    __tablename__='historical_report_orders'
    id:Mapped[int]=mapped_column(primary_key=True)
    idempotency_key:Mapped[str]=mapped_column(String(80),unique=True,index=True)
    request_hash:Mapped[str]=mapped_column(String(64),default='')
    report_id:Mapped[Optional[int]]=mapped_column(ForeignKey('reports.id',ondelete='SET NULL'),nullable=True,index=True)
    report_id_snapshot:Mapped[int]=mapped_column(BigInteger,default=0,index=True)
    requested_by_user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True,index=True)
    requested_by_name:Mapped[str]=mapped_column(String(160),default='')
    requested_by_email:Mapped[str]=mapped_column(String(180),default='')
    requested_by_role:Mapped[str]=mapped_column(String(30),default='')
    report_name_snapshot:Mapped[str]=mapped_column(String(160))
    report_description_snapshot:Mapped[str]=mapped_column(Text)
    status:Mapped[str]=mapped_column(String(30),default='queued',index=True)
    date_from:Mapped[date]=mapped_column(Date,index=True)
    date_to:Mapped[date]=mapped_column(Date,index=True)
    from_utc:Mapped[datetime]=mapped_column(DateTime)
    to_utc:Mapped[datetime]=mapped_column(DateTime)
    cutoff_call_id:Mapped[int]=mapped_column(BigInteger,default=0)
    continue_new_calls:Mapped[bool]=mapped_column(Boolean,default=False)
    eligible_call_count:Mapped[int]=mapped_column(Integer,default=0)
    eligible_seconds:Mapped[int]=mapped_column(BigInteger,default=0)
    price_per_minute:Mapped[Decimal]=mapped_column(Numeric(12,6),default=Decimal('0.15'))
    reserved_amount:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    captured_amount:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    refunded_amount:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    balance_before:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    balance_after:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    processed_count:Mapped[int]=mapped_column(Integer,default=0)
    matched_count:Mapped[int]=mapped_column(Integer,default=0)
    failed_count:Mapped[int]=mapped_column(Integer,default=0)
    stage:Mapped[str]=mapped_column(String(200),default='В очереди')
    error:Mapped[str]=mapped_column(Text,default='')
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    started_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)
    finished_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)

class HistoricalReportOrderCall(Base):
    __tablename__='historical_report_order_calls'; __table_args__=(UniqueConstraint('order_id','source_call_id',name='uq_historical_report_order_call'),)
    id:Mapped[int]=mapped_column(primary_key=True)
    order_id:Mapped[int]=mapped_column(ForeignKey('historical_report_orders.id',ondelete='CASCADE'),index=True)
    call_id:Mapped[Optional[int]]=mapped_column(ForeignKey('calls.id',ondelete='SET NULL'),nullable=True,index=True)
    source_call_id:Mapped[int]=mapped_column(Integer)
    source_started_at:Mapped[datetime]=mapped_column(DateTime)
    duration_seconds:Mapped[int]=mapped_column(Integer,default=0)
    status:Mapped[str]=mapped_column(String(30),default='queued',index=True)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    matched:Mapped[Optional[bool]]=mapped_column(Boolean,nullable=True)
    reason:Mapped[str]=mapped_column(Text,default='')
    last_error:Mapped[str]=mapped_column(Text,default='')
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    finished_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)

class BillingTransaction(Base):
    __tablename__='billing_transactions'
    id:Mapped[int]=mapped_column(primary_key=True)
    account_id:Mapped[int]=mapped_column(ForeignKey('transcription_billing_accounts.id',ondelete='RESTRICT'),default=1,index=True)
    idempotency_key:Mapped[str]=mapped_column(String(160),unique=True,index=True)
    kind:Mapped[str]=mapped_column(String(50),index=True)
    reference_type:Mapped[str]=mapped_column(String(50),index=True)
    reference_id:Mapped[int]=mapped_column(BigInteger,index=True)
    amount_delta:Mapped[Decimal]=mapped_column(Numeric(14,6))
    balance_before:Mapped[Decimal]=mapped_column(Numeric(14,6))
    balance_after:Mapped[Decimal]=mapped_column(Numeric(14,6))
    category:Mapped[str]=mapped_column(String(50),default='',index=True)
    effective_day:Mapped[Optional[date]]=mapped_column(Date,nullable=True,index=True)
    created_by_user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True,index=True)
    description:Mapped[str]=mapped_column(String(500),default='')
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)

class BillingInvoice(Base):
    __tablename__='billing_invoices'
    id:Mapped[int]=mapped_column(primary_key=True)
    idempotency_key:Mapped[str]=mapped_column(String(160),unique=True,index=True)
    number:Mapped[str]=mapped_column(String(80),unique=True,index=True)
    amount:Mapped[Decimal]=mapped_column(Numeric(14,2))
    customer_json:Mapped[str]=mapped_column(Text)
    created_by_user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True,index=True)
    created_by_name:Mapped[str]=mapped_column(String(160),default='')
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)

class ResearchReportOrder(Base):
    __tablename__='research_report_orders'
    id:Mapped[int]=mapped_column(primary_key=True)
    idempotency_key:Mapped[str]=mapped_column(String(160),unique=True,index=True)
    request_hash:Mapped[str]=mapped_column(String(64),default='')
    research_report_id:Mapped[Optional[int]]=mapped_column(ForeignKey('research_reports.id',ondelete='SET NULL'),nullable=True,unique=True,index=True)
    research_report_id_snapshot:Mapped[int]=mapped_column(BigInteger,default=0,index=True)
    requested_by_user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True,index=True)
    requested_by_name:Mapped[str]=mapped_column(String(160),default='')
    requested_by_email:Mapped[str]=mapped_column(String(180),default='')
    requested_by_role:Mapped[str]=mapped_column(String(30),default='')
    research_name_snapshot:Mapped[str]=mapped_column(String(160))
    research_question_snapshot:Mapped[str]=mapped_column(Text)
    status:Mapped[str]=mapped_column(String(40),default='discovery_queued',index=True)
    stage:Mapped[str]=mapped_column(String(240),default='В очереди на подготовку категорий')
    date_from:Mapped[date]=mapped_column(Date,index=True)
    date_to:Mapped[date]=mapped_column(Date,index=True)
    eligible_call_count:Mapped[int]=mapped_column(Integer,default=0)
    eligible_seconds:Mapped[int]=mapped_column(BigInteger,default=0)
    price_per_minute:Mapped[Decimal]=mapped_column(Numeric(12,6),default=Decimal('0.15'))
    reserved_amount:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    captured_amount:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    refunded_amount:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    balance_before:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    balance_after:Mapped[Decimal]=mapped_column(Numeric(14,6),default=Decimal('0'))
    processed_count:Mapped[int]=mapped_column(Integer,default=0)
    relevant_count:Mapped[int]=mapped_column(Integer,default=0)
    failed_count:Mapped[int]=mapped_column(Integer,default=0)
    error:Mapped[str]=mapped_column(Text,default='')
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    started_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)
    finished_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)

class ResearchReport(Base):
    __tablename__='research_reports'
    pipeline_version:Mapped[int]=mapped_column(Integer,default=1,server_default='1')
    id:Mapped[int]=mapped_column(primary_key=True)
    idempotency_key:Mapped[str]=mapped_column(String(80),unique=True,index=True)
    request_hash:Mapped[str]=mapped_column(String(64),default='')
    name:Mapped[str]=mapped_column(String(160))
    question:Mapped[str]=mapped_column(Text)
    status:Mapped[str]=mapped_column(String(40),default='discovery_queued',index=True)
    stage:Mapped[str]=mapped_column(String(240),default='В очереди на подготовку категорий')
    filters_json:Mapped[str]=mapped_column(Text,default='{}')
    categories_json:Mapped[str]=mapped_column(Text,default='[]')
    summary_json:Mapped[str]=mapped_column(Text,default='{}')
    analytics_json:Mapped[str]=mapped_column(Text,default='{}')
    date_from:Mapped[date]=mapped_column(Date,index=True)
    date_to:Mapped[date]=mapped_column(Date,index=True)
    from_utc:Mapped[datetime]=mapped_column(DateTime)
    to_utc:Mapped[datetime]=mapped_column(DateTime)
    cutoff_call_id:Mapped[int]=mapped_column(BigInteger,default=0)
    eligible_call_count:Mapped[int]=mapped_column(Integer,default=0)
    processed_count:Mapped[int]=mapped_column(Integer,default=0)
    relevant_count:Mapped[int]=mapped_column(Integer,default=0)
    failed_count:Mapped[int]=mapped_column(Integer,default=0)
    discovery_sample_size:Mapped[int]=mapped_column(Integer,default=0)
    generation:Mapped[int]=mapped_column(Integer,default=1)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    created_by_user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True,index=True)
    created_by_name:Mapped[str]=mapped_column(String(160),default='')
    error:Mapped[str]=mapped_column(Text,default='')
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    started_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)
    finished_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)

class ResearchReportCall(Base):
    __tablename__='research_report_calls'; __table_args__=(UniqueConstraint('research_report_id','source_call_id',name='uq_research_report_call'),)
    id:Mapped[int]=mapped_column(primary_key=True)
    research_report_id:Mapped[int]=mapped_column(ForeignKey('research_reports.id',ondelete='CASCADE'),index=True)
    call_id:Mapped[Optional[int]]=mapped_column(ForeignKey('calls.id',ondelete='SET NULL'),nullable=True,index=True)
    source_call_id:Mapped[int]=mapped_column(Integer)
    source_started_at:Mapped[datetime]=mapped_column(DateTime,index=True)
    operator_id:Mapped[Optional[int]]=mapped_column(ForeignKey('operators.id',ondelete='SET NULL'),nullable=True,index=True)
    operator_name:Mapped[str]=mapped_column(String(160),default='')
    direction:Mapped[str]=mapped_column(String(20),default='')
    duration_seconds:Mapped[int]=mapped_column(Integer,default=0)
    status:Mapped[str]=mapped_column(String(30),default='pending',index=True)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    relevant:Mapped[Optional[bool]]=mapped_column(Boolean,nullable=True)
    category_key:Mapped[str]=mapped_column(String(80),default='')
    category_name:Mapped[str]=mapped_column(String(160),default='')
    confidence:Mapped[float]=mapped_column(Float,default=0)
    reason:Mapped[str]=mapped_column(Text,default='')
    evidence:Mapped[str]=mapped_column(Text,default='')
    last_error:Mapped[str]=mapped_column(Text,default='')
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    finished_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)

class ResearchAnalysis(Base):
    __tablename__='research_analysis'
    item_id:Mapped[int]=mapped_column(ForeignKey('research_report_calls.id',ondelete='CASCADE'),primary_key=True)
    snapshot_text:Mapped[str]=mapped_column(Text,default='')
    cursor:Mapped[int]=mapped_column(Integer,default=0)
    parts_json:Mapped[str]=mapped_column(Text,default='[]')
    stage:Mapped[str]=mapped_column(String(30),default='extract')
    verdict:Mapped[str]=mapped_column(String(30),default='')

class ResearchFinding(Base):
    __tablename__='research_findings'
    __table_args__=(UniqueConstraint('item_id','label_key',name='uq_research_finding_item_label'),Index('ix_research_findings_report_label','report_id','label_key'))
    id:Mapped[int]=mapped_column(primary_key=True)
    report_id:Mapped[int]=mapped_column(ForeignKey('research_reports.id',ondelete='CASCADE'))
    item_id:Mapped[int]=mapped_column(ForeignKey('research_report_calls.id',ondelete='CASCADE'))
    label_key:Mapped[str]=mapped_column(String(32))
    label:Mapped[str]=mapped_column(String(160))
    reason:Mapped[str]=mapped_column(Text)
    evidence:Mapped[str]=mapped_column(Text)
    confidence:Mapped[float]=mapped_column(Float)

class Criterion(Base):
    __tablename__='criteria'; id:Mapped[int]=mapped_column(primary_key=True); name:Mapped[str]=mapped_column(String(120)); description:Mapped[str]=mapped_column(Text); active:Mapped[bool]=mapped_column(Boolean,default=True)

class Trigger(Base):
    __tablename__='triggers'; id:Mapped[int]=mapped_column(primary_key=True); name:Mapped[str]=mapped_column(String(120)); description:Mapped[str]=mapped_column(Text); active:Mapped[bool]=mapped_column(Boolean,default=True); backfill_status:Mapped[str]=mapped_column(String(30),default='idle'); backfill_progress:Mapped[int]=mapped_column(Integer,default=0); backfill_stage:Mapped[str]=mapped_column(String(160),default=''); backfill_matched:Mapped[int]=mapped_column(Integer,default=0)

class Notification(Base):
    __tablename__='notifications'; id:Mapped[int]=mapped_column(primary_key=True); trigger_id:Mapped[Optional[int]]=mapped_column(ForeignKey('triggers.id')); call_id:Mapped[Optional[int]]=mapped_column(ForeignKey('calls.id')); title:Mapped[str]=mapped_column(String(180)); body:Mapped[str]=mapped_column(Text); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); read:Mapped[bool]=mapped_column(Boolean,default=False)

class Folder(Base):
    __tablename__='folders'; id:Mapped[int]=mapped_column(primary_key=True); name:Mapped[str]=mapped_column(String(120)); parent_id:Mapped[Optional[int]]=mapped_column(ForeignKey('folders.id'),nullable=True)

class Script(Base):
    __tablename__='scripts'; id:Mapped[int]=mapped_column(primary_key=True); name:Mapped[str]=mapped_column(String(180)); text:Mapped[str]=mapped_column(Text); criteria_json:Mapped[str]=mapped_column(Text,default='[]'); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)

class ScriptScore(Base):
    __tablename__='script_scores'; id:Mapped[int]=mapped_column(primary_key=True); script_id:Mapped[int]=mapped_column(ForeignKey('scripts.id')); call_id:Mapped[int]=mapped_column(ForeignKey('calls.id')); score:Mapped[float]=mapped_column(Float); details_json:Mapped[str]=mapped_column(Text,default='[]'); conversion_success:Mapped[bool]=mapped_column(Boolean,default=False)

class Task(Base):
    __tablename__='tasks'; id:Mapped[int]=mapped_column(primary_key=True); call_id:Mapped[Optional[int]]=mapped_column(ForeignKey('calls.id')); phone:Mapped[str]=mapped_column(String(60),default=''); phone_normalized:Mapped[str]=mapped_column(String(20),default='',index=True); operator_id:Mapped[Optional[int]]=mapped_column(ForeignKey('operators.id')); title:Mapped[str]=mapped_column(String(200),default='Перезвонить клиенту'); description:Mapped[str]=mapped_column(Text,default=''); evidence:Mapped[str]=mapped_column(Text,default=''); due_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True); status:Mapped[str]=mapped_column(String(30),default='active'); auto_created:Mapped[bool]=mapped_column(Boolean,default=True); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); completed_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True); completed_by_call_id:Mapped[Optional[int]]=mapped_column(ForeignKey('calls.id',ondelete='SET NULL'),nullable=True); completion_source:Mapped[str]=mapped_column(String(40),default=''); closure_reason:Mapped[str]=mapped_column(String(50),default=''); status_changed_by_user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True); status_changed_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True); analyst_comment:Mapped[str]=mapped_column(Text,default=''); confirmed_by_user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True); confirmed_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)

class TaskStatusHistory(Base):
    __tablename__='task_status_history'
    id:Mapped[int]=mapped_column(primary_key=True)
    task_id:Mapped[int]=mapped_column(ForeignKey('tasks.id',ondelete='CASCADE'),index=True)
    user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True,index=True)
    actor_name:Mapped[str]=mapped_column(String(160),default='Система')
    from_status:Mapped[str]=mapped_column(String(30),default='')
    to_status:Mapped[str]=mapped_column(String(30),default='')
    source:Mapped[str]=mapped_column(String(40),default='user')
    comment:Mapped[str]=mapped_column(Text,default='')
    related_call_id:Mapped[Optional[int]]=mapped_column(ForeignKey('calls.id',ondelete='SET NULL'),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)

class ClientNote(Base):
    __tablename__='client_notes'; id:Mapped[int]=mapped_column(primary_key=True); phone:Mapped[str]=mapped_column(String(60),index=True); note:Mapped[str]=mapped_column(Text); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id'),nullable=True)

class AnalysisJob(Base):
    __tablename__='analysis_jobs'; id:Mapped[int]=mapped_column(primary_key=True); call_id:Mapped[int]=mapped_column(ForeignKey('calls.id'),unique=True,index=True); priority:Mapped[int]=mapped_column(Integer,default=0,index=True); status:Mapped[str]=mapped_column(String(30),default='queued',index=True); attempts:Mapped[int]=mapped_column(Integer,default=0); available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); last_error:Mapped[str]=mapped_column(Text,default='')

class ReportClassificationJob(Base):
    __tablename__='report_classification_jobs'; id:Mapped[int]=mapped_column(primary_key=True); call_id:Mapped[int]=mapped_column(ForeignKey('calls.id'),unique=True,index=True); status:Mapped[str]=mapped_column(String(30),default='queued',index=True); attempts:Mapped[int]=mapped_column(Integer,default=0); available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); last_error:Mapped[str]=mapped_column(Text,default='')

class MicrophoneProcessingJob(Base):
    __tablename__='microphone_processing_jobs'
    id:Mapped[int]=mapped_column(primary_key=True)
    recording_id:Mapped[int]=mapped_column(ForeignKey('microphone_recordings.id',ondelete='CASCADE'),unique=True,index=True)
    status:Mapped[str]=mapped_column(String(30),default='queued',index=True)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    last_error:Mapped[str]=mapped_column(Text,default='')

class MicrophoneConversationJob(Base):
    __tablename__='microphone_conversation_jobs'
    id:Mapped[int]=mapped_column(primary_key=True)
    conversation_id:Mapped[int]=mapped_column(ForeignKey('microphone_conversations.id',ondelete='CASCADE'),unique=True,index=True)
    status:Mapped[str]=mapped_column(String(30),default='queued',index=True)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    last_error:Mapped[str]=mapped_column(Text,default='')

class OperatorProfile(Base):
    __tablename__='operator_profiles'
    id:Mapped[int]=mapped_column(primary_key=True)
    operator_id:Mapped[int]=mapped_column(ForeignKey('operators.id'),unique=True,index=True)
    status:Mapped[str]=mapped_column(String(30),default='idle',index=True)
    requested_limit:Mapped[int]=mapped_column(Integer,default=100)
    sample_size:Mapped[int]=mapped_column(Integer,default=0)
    processed_batches:Mapped[int]=mapped_column(Integer,default=0)
    total_batches:Mapped[int]=mapped_column(Integer,default=0)
    last_call_id:Mapped[int]=mapped_column(Integer,default=0,index=True)
    source_from:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)
    source_to:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)
    profile_json:Mapped[str]=mapped_column(Text,default='{}')
    last_error:Mapped[str]=mapped_column(Text,default='')
    generated_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)

class OperatorProfileJob(Base):
    __tablename__='operator_profile_jobs'
    id:Mapped[int]=mapped_column(primary_key=True)
    operator_id:Mapped[int]=mapped_column(ForeignKey('operators.id'),unique=True,index=True)
    status:Mapped[str]=mapped_column(String(30),default='queued',index=True)
    requested_limit:Mapped[int]=mapped_column(Integer,default=100)
    generation:Mapped[int]=mapped_column(Integer,default=1)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    reason:Mapped[str]=mapped_column(String(80),default='settings_saved')
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    last_error:Mapped[str]=mapped_column(Text,default='')

from app.modules.exports.models import ExportJob

class MangoWebhookEvent(Base):
    __tablename__='mango_webhook_events'
    id:Mapped[int]=mapped_column(primary_key=True)
    dedup_key:Mapped[str]=mapped_column(String(64),unique=True)
    recording_id:Mapped[str]=mapped_column(String(255),index=True)
    event_type:Mapped[str]=mapped_column(String(80))
    event_at:Mapped[datetime]=mapped_column(DateTime)
    received_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    status:Mapped[str]=mapped_column(String(30),default='pending',index=True)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    last_error:Mapped[str]=mapped_column(String(200),default='')

class TelephonyWebhookEvent(Base):
    __tablename__='telephony_webhook_events'
    id:Mapped[int]=mapped_column(primary_key=True)
    dedup_key:Mapped[str]=mapped_column(String(64),unique=True)
    provider:Mapped[str]=mapped_column(String(30),index=True)
    external_id:Mapped[str]=mapped_column(String(255),index=True)
    event_type:Mapped[str]=mapped_column(String(80))
    event_at:Mapped[datetime]=mapped_column(DateTime)
    payload_json:Mapped[str]=mapped_column(Text,default='{}')
    received_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    status:Mapped[str]=mapped_column(String(30),default='pending',index=True)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    last_error:Mapped[str]=mapped_column(String(500),default='')

class LiveSession(Base):
    __tablename__='live_sessions'
    id:Mapped[int]=mapped_column(primary_key=True)
    entry_id:Mapped[str]=mapped_column(String(128),index=True)
    call_id:Mapped[str]=mapped_column(String(128),unique=True,index=True)
    operator_id:Mapped[Optional[int]]=mapped_column(ForeignKey('operators.id'),nullable=True,index=True)
    phone:Mapped[str]=mapped_column(String(60),default='')
    state:Mapped[str]=mapped_column(String(20),default='connected',index=True)
    sequence:Mapped[int]=mapped_column(BigInteger,default=0)
    started_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    transcript:Mapped[str]=mapped_column(Text,default='')
    advice:Mapped[str]=mapped_column(Text,default='')
    sources_json:Mapped[str]=mapped_column(Text,default='[]')

class LiveKnowledgeDocument(Base):
    __tablename__='live_knowledge_documents'
    id:Mapped[int]=mapped_column(primary_key=True)
    name:Mapped[str]=mapped_column(String(255))
    text:Mapped[str]=mapped_column(Text)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)

class LiveKnowledgeChunk(Base):
    __tablename__='live_knowledge_chunks'
    id:Mapped[int]=mapped_column(primary_key=True)
    document_id:Mapped[int]=mapped_column(ForeignKey('live_knowledge_documents.id',ondelete='CASCADE'),index=True)
    ordinal:Mapped[int]=mapped_column(Integer)
    text:Mapped[str]=mapped_column(Text)
