"""Domain models sharing the application ORM registry."""
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Integer, Boolean, Text, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class Trigger(Base):
    __tablename__='triggers'; id:Mapped[int]=mapped_column(primary_key=True); name:Mapped[str]=mapped_column(String(120)); description:Mapped[str]=mapped_column(Text); active:Mapped[bool]=mapped_column(Boolean,default=True); backfill_status:Mapped[str]=mapped_column(String(30),default='idle'); backfill_progress:Mapped[int]=mapped_column(Integer,default=0); backfill_stage:Mapped[str]=mapped_column(String(160),default=''); backfill_matched:Mapped[int]=mapped_column(Integer,default=0)

class Notification(Base):
    __tablename__='notifications'; id:Mapped[int]=mapped_column(primary_key=True); trigger_id:Mapped[Optional[int]]=mapped_column(ForeignKey('triggers.id')); call_id:Mapped[Optional[int]]=mapped_column(ForeignKey('calls.id')); title:Mapped[str]=mapped_column(String(180)); body:Mapped[str]=mapped_column(Text); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); read:Mapped[bool]=mapped_column(Boolean,default=False)
