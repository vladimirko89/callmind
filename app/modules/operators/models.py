"""Operator tables, sharing the existing ORM registry and unchanged schema."""
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Integer, Float, Boolean, Text, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class Operator(Base):
    beeline_user_id:Mapped[Optional[str]]=mapped_column(String(255),unique=True,index=True)
    __tablename__='operators'; id:Mapped[int]=mapped_column(primary_key=True); name:Mapped[str]=mapped_column(String(120)); extension:Mapped[str]=mapped_column(String(50),default=''); sip:Mapped[str]=mapped_column(String(100),default=''); mango_user_id:Mapped[str]=mapped_column(String(80),default=''); analysis_enabled:Mapped[bool]=mapped_column(Boolean,default=True); ai_score:Mapped[float]=mapped_column(Float,default=0); custom_score:Mapped[float]=mapped_column(Float,default=0)

class MangoGroup(Base):
    __tablename__='mango_groups'; id:Mapped[int]=mapped_column(primary_key=True); mango_id:Mapped[str]=mapped_column(String(80),unique=True); name:Mapped[str]=mapped_column(String(180)); extension:Mapped[str]=mapped_column(String(50),default=''); enabled:Mapped[bool]=mapped_column(Boolean,default=True)

class OperatorGroup(Base):
    __tablename__='operator_groups'; __table_args__=(UniqueConstraint('operator_id','group_id',name='uq_operator_groups_operator_group'),); id:Mapped[int]=mapped_column(primary_key=True); operator_id:Mapped[int]=mapped_column(ForeignKey('operators.id')); group_id:Mapped[int]=mapped_column(ForeignKey('mango_groups.id'))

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
