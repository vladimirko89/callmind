"""Report tables in the existing ORM registry, with unchanged columns and indexes."""
from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from sqlalchemy import String, Text, Boolean, Numeric, BigInteger, Integer, Date, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class Report(Base):
    __tablename__='reports'
    id:Mapped[int]=mapped_column(primary_key=True)
    kind:Mapped[str]=mapped_column(String(30),default='collection',server_default='collection',index=True)
    distribution_json:Mapped[str]=mapped_column(Text,default='{}',server_default='{}')
    monitor_after_call_id:Mapped[int]=mapped_column(BigInteger,default=0,server_default='0')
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

class ReportClassificationJob(Base):
    __tablename__='report_classification_jobs'; id:Mapped[int]=mapped_column(primary_key=True); call_id:Mapped[int]=mapped_column(ForeignKey('calls.id'),unique=True,index=True); status:Mapped[str]=mapped_column(String(30),default='queued',index=True); attempts:Mapped[int]=mapped_column(Integer,default=0); available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); last_error:Mapped[str]=mapped_column(Text,default='')


class DistributionResult(Base):
    __tablename__='distribution_results'
    __table_args__=(UniqueConstraint('report_id','call_id',name='uq_distribution_call'),)
    id:Mapped[int]=mapped_column(primary_key=True)
    report_id:Mapped[int]=mapped_column(ForeignKey('reports.id',ondelete='CASCADE'),index=True)
    call_id:Mapped[int]=mapped_column(ForeignKey('calls.id',ondelete='CASCADE'),index=True)
    status:Mapped[str]=mapped_column(String(24),index=True)
    payload_json:Mapped[str]=mapped_column(Text,default='{}')
    original_json:Mapped[str]=mapped_column(Text,default='{}')
    manual:Mapped[bool]=mapped_column(Boolean,default=False)
    audit_json:Mapped[str]=mapped_column(Text,default='[]')
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)


class DistributionMatch(Base):
    __tablename__='distribution_matches'
    __table_args__=(UniqueConstraint('result_id','category_key',name='uq_distribution_category'),)
    id:Mapped[int]=mapped_column(primary_key=True)
    result_id:Mapped[int]=mapped_column(ForeignKey('distribution_results.id',ondelete='CASCADE'),index=True)
    category_key:Mapped[str]=mapped_column(String(20),index=True)
