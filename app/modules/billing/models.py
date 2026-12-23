"""Five existing billing tables in the shared ORM registry; DDL unchanged."""
from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from sqlalchemy import String, Text, Integer, BigInteger, Numeric, Boolean, Date, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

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
