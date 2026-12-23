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

from app.modules.settings.models import Setting

from app.modules.operators.models import Operator

from app.modules.operators.models import MangoGroup

from app.modules.calls.models import MissedCall

from app.modules.operators.models import OperatorGroup

from app.modules.calls.models import Call







from app.modules.analytics.models import DailyCallStat












from app.modules.criteria.models import Criterion

from app.modules.notifications.models import Trigger

from app.modules.notifications.models import Notification

from app.modules.calls.models import Folder



from app.modules.tasks.models import Task

from app.modules.tasks.models import TaskStatusHistory

from app.modules.calls.models import ClientNote

class AnalysisJob(Base):
    __tablename__='analysis_jobs'; id:Mapped[int]=mapped_column(primary_key=True); call_id:Mapped[int]=mapped_column(ForeignKey('calls.id'),unique=True,index=True); priority:Mapped[int]=mapped_column(Integer,default=0,index=True); status:Mapped[str]=mapped_column(String(30),default='queued',index=True); attempts:Mapped[int]=mapped_column(Integer,default=0); available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); last_error:Mapped[str]=mapped_column(Text,default='')




from app.modules.operators.models import OperatorProfile

from app.modules.operators.models import OperatorProfileJob

from app.modules.exports.models import ExportJob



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

from app.modules.reports.models import Report, ReportCall, HistoricalReportOrder, HistoricalReportOrderCall, ReportClassificationJob

from app.modules.research.models import ResearchReportOrder, ResearchReport, ResearchReportCall, ResearchAnalysis, ResearchFinding

from app.modules.scripts.models import Script, ScriptScore

from app.modules.billing.models import TranscriptionUsage, TranscriptionBillingAccount, TranscriptionBalanceAdjustment, BillingTransaction, BillingInvoice

from app.modules.telephony.models import MangoWebhookEvent, TelephonyWebhookEvent

from app.modules.microphones.models import MicrophonePoint, MicrophoneConversation, MicrophoneRecording, MicrophoneProcessingJob, MicrophoneConversationJob
