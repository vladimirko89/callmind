"""Complete ORM registry and backwards-compatible imports of domain-owned models.

Importing this registry does not create tables or connect to the database.
Domain code imports model owners directly; application runtime imports this
registry to populate all shared metadata before creating tables.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional
from sqlalchemy import String, Integer, BigInteger, Float, Numeric, Boolean, Text, Date, DateTime, ForeignKey, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

from app.modules.identity.models import User

from app.modules.identity.models import ActivityLog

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

from app.modules.call_analysis.models import AnalysisJob




from app.modules.operators.models import OperatorProfile

from app.modules.operators.models import OperatorProfileJob

from app.modules.exports.models import ExportJob






from app.modules.reports.models import Report, ReportCall, HistoricalReportOrder, HistoricalReportOrderCall, ReportClassificationJob, DistributionResult, DistributionMatch

from app.modules.research.models import ResearchReportOrder, ResearchReport, ResearchReportCall, ResearchAnalysis, ResearchFinding

from app.modules.scripts.models import Script, ScriptScore

from app.modules.billing.models import TranscriptionUsage, TranscriptionBillingAccount, TranscriptionBalanceAdjustment, BillingTransaction, BillingInvoice

from app.modules.telephony.models import MangoWebhookEvent, TelephonyWebhookEvent

from app.modules.microphones.models import MicrophonePoint, MicrophoneConversation, MicrophoneRecording, MicrophoneProcessingJob, MicrophoneConversationJob

from app.modules.live_assistant.models import LiveSession, LiveKnowledgeDocument, LiveKnowledgeChunk

from app.modules.knowledge_base.models import KnowledgeSource, KnowledgeRevision, KnowledgeMessage, KnowledgeScan, KnowledgeConflict, KnowledgeDecision, KnowledgeCandidate, KnowledgeCharge
