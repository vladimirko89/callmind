from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, LargeBinary, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


def now():
    return datetime.now(timezone.utc)


class KnowledgeSource(Base):
    __tablename__ = 'knowledge_sources'
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(20))
    filename: Mapped[str] = mapped_column(String(255), default='')
    folder_path: Mapped[str] = mapped_column(Text, default='', server_default='')
    original: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    body: Mapped[str] = mapped_column(Text)
    valid_until: Mapped[str] = mapped_column(String(10), default='', server_default='')
    status: Mapped[str] = mapped_column(String(20), default='queued', index=True)
    operation: Mapped[str] = mapped_column(String(20), default='publish')
    engine_path: Mapped[str] = mapped_column(Text, default='')
    pending_path: Mapped[str] = mapped_column(Text, default='')
    error: Mapped[str] = mapped_column(Text, default='')
    revision: Mapped[int] = mapped_column(Integer, default=1)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KnowledgeRevision(Base):
    __tablename__ = 'knowledge_revisions'
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('knowledge_sources.id'), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text)
    valid_until: Mapped[str] = mapped_column(String(10), default='', server_default='')
    original: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    filename: Mapped[str] = mapped_column(String(255), default='')
    changed_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KnowledgeMessage(Base):
    __tablename__ = 'knowledge_messages'
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    conversation_id: Mapped[str] = mapped_column(String(36), index=True)
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    sources_json: Mapped[str] = mapped_column(Text, default='[]')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KnowledgeScan(Base):
    __tablename__ = 'knowledge_scans'
    __table_args__ = (UniqueConstraint('source_id', 'revision'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('knowledge_sources.id'), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    cursor: Mapped[int] = mapped_column(Integer, default=0)
    candidate_offset: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    candidate_order: Mapped[str] = mapped_column(Text, default='', server_default='')
    prompt_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    cache_hit_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    completion_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    usage_requests: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    status: Mapped[str] = mapped_column(String(20), default='queued')
    error: Mapped[str] = mapped_column(Text, default='')


class KnowledgeConflict(Base):
    __tablename__ = 'knowledge_conflicts'
    id: Mapped[int] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    rule_key: Mapped[str] = mapped_column(String(64), default='', server_default='', index=True)
    source_a: Mapped[int] = mapped_column(ForeignKey('knowledge_sources.id'))
    revision_a: Mapped[int] = mapped_column(Integer)
    source_b: Mapped[int] = mapped_column(ForeignKey('knowledge_sources.id'))
    revision_b: Mapped[int] = mapped_column(Integer)
    quote_a: Mapped[str] = mapped_column(Text)
    quote_b: Mapped[str] = mapped_column(Text)
    explanation: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default='open')
    reason: Mapped[str] = mapped_column(Text, default='')
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KnowledgeDecision(Base):
    __tablename__ = 'knowledge_decisions'
    id: Mapped[int] = mapped_column(primary_key=True)
    conflict_id: Mapped[int] = mapped_column(ForeignKey('knowledge_conflicts.id'), index=True)
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KnowledgeCandidate(Base):
    __tablename__ = 'knowledge_candidates'
    id: Mapped[int] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    source_a: Mapped[int] = mapped_column(ForeignKey('knowledge_sources.id'))
    revision_a: Mapped[int] = mapped_column(Integer)
    source_b: Mapped[int] = mapped_column(ForeignKey('knowledge_sources.id'))
    revision_b: Mapped[int] = mapped_column(Integer)
    quote_a: Mapped[str] = mapped_column(Text)
    quote_b: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default='pending', index=True)
    error: Mapped[str] = mapped_column(Text, default='')
    triage_state: Mapped[str] = mapped_column(String(20), default='pending', server_default='pending', index=True)
    category: Mapped[str] = mapped_column(String(20), default='attention', server_default='attention', index=True)
    triage_reason: Mapped[str] = mapped_column(Text, default='', server_default='')
    priority: Mapped[int] = mapped_column(Integer, default=50, server_default='50')
    duplicate_of: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    rule_key: Mapped[str] = mapped_column(String(64), default='', server_default='', index=True)
    context_a: Mapped[str] = mapped_column(Text, default='', server_default='')
    context_b: Mapped[str] = mapped_column(Text, default='', server_default='')
    requested_by: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KnowledgeCharge(Base):
    __tablename__ = 'knowledge_charges'
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default='reserved', index=True)
    price_per_1000: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    reserved: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    charged: Mapped[Decimal] = mapped_column(Numeric(14, 6), default=Decimal('0'))
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
