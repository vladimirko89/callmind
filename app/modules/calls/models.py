"""Call-owned tables, using the existing shared metadata and unchanged DDL."""
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Integer, Float, Boolean, Text, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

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

class Call(Base):
    __tablename__='calls'; id:Mapped[int]=mapped_column(primary_key=True); external_id:Mapped[str]=mapped_column(String(180),unique=True); recording_id:Mapped[str]=mapped_column(String(255),default=''); direction:Mapped[str]=mapped_column(String(20),default='incoming'); phone:Mapped[str]=mapped_column(String(60),default=''); operator_id:Mapped[Optional[int]]=mapped_column(ForeignKey('operators.id')); started_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); duration:Mapped[int]=mapped_column(Integer,default=0); audio_path:Mapped[str]=mapped_column(String(500),default=''); transcript:Mapped[str]=mapped_column(Text,default=''); segments_json:Mapped[str]=mapped_column(Text,default='[]'); summary:Mapped[str]=mapped_column(Text,default=''); agreements:Mapped[str]=mapped_column(Text,default=''); topic:Mapped[str]=mapped_column(Text,default='Другое'); sentiment:Mapped[str]=mapped_column(Text,default='neutral'); laarc_json:Mapped[str]=mapped_column(Text,default='{}'); ai_score:Mapped[float]=mapped_column(Float,default=0); custom_score:Mapped[float]=mapped_column(Float,default=0); custom_details_json:Mapped[str]=mapped_column(Text,default='[]'); admin_note:Mapped[str]=mapped_column(Text,default=''); favorite:Mapped[bool]=mapped_column(Boolean,default=False); folder_id:Mapped[Optional[int]]=mapped_column(ForeignKey('folders.id')); status:Mapped[str]=mapped_column(Text,default='processed'); conversion_success:Mapped[bool]=mapped_column(Boolean,default=False); upsell_success:Mapped[bool]=mapped_column(Boolean,default=False); upsell_offered:Mapped[bool]=mapped_column(Boolean,default=False); conversion_note:Mapped[str]=mapped_column(Text,default=''); upsell_note:Mapped[str]=mapped_column(Text,default=''); upsell_evidence:Mapped[str]=mapped_column(Text,default=''); upsell_initiator:Mapped[str]=mapped_column(String(20),default='none'); target:Mapped[bool]=mapped_column(Boolean,default=True); non_target_reason:Mapped[str]=mapped_column(Text,default=''); complete_conversation:Mapped[bool]=mapped_column(Boolean,default=True); quality_eligible:Mapped[bool]=mapped_column(Boolean,default=True); emotion_score:Mapped[float]=mapped_column(Float,default=0); emotion_label:Mapped[str]=mapped_column(Text,default='neutral'); emotion_note:Mapped[str]=mapped_column(Text,default=''); key_facts:Mapped[str]=mapped_column(Text,default=''); risks:Mapped[str]=mapped_column(Text,default=''); next_step:Mapped[str]=mapped_column(Text,default=''); search_tags:Mapped[str]=mapped_column(Text,default='[]'); analysis_version:Mapped[int]=mapped_column(Integer,default=1); analysis_progress:Mapped[int]=mapped_column(Integer,default=0); analysis_stage:Mapped[str]=mapped_column(Text,default='')
    sale_amount:Mapped[float]=mapped_column(Float,default=0)
    audio_size_bytes:Mapped[int]=mapped_column(Integer,default=0)
    callback_promised:Mapped[Optional[bool]]=mapped_column(Boolean,nullable=True)
    callback_evidence:Mapped[str]=mapped_column(Text,default='')
    conversion_context_json:Mapped[str]=mapped_column(Text,default='{}')

class Folder(Base):
    __tablename__='folders'; id:Mapped[int]=mapped_column(primary_key=True); name:Mapped[str]=mapped_column(String(120)); parent_id:Mapped[Optional[int]]=mapped_column(ForeignKey('folders.id'),nullable=True)

class ClientNote(Base):
    __tablename__='client_notes'; id:Mapped[int]=mapped_column(primary_key=True); phone:Mapped[str]=mapped_column(String(60),index=True); note:Mapped[str]=mapped_column(Text); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id'),nullable=True)
