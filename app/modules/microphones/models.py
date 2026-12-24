"""Five existing microphone tables in the shared ORM registry."""
from datetime import datetime
from decimal import Decimal
from typing import Optional
from sqlalchemy import String, Text, Integer, BigInteger, Numeric, Boolean, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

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
