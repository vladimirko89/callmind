"""Telegram tables retain their original independent metadata registry."""
import os
from datetime import datetime
from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

DEFAULT_SITE_URL=(os.getenv('PUBLIC_BASE_URL','https://example.com').strip().rstrip('/') or 'https://example.com')

class Base(DeclarativeBase): pass

class Config(Base):
    __tablename__='telegram_config'
    id:Mapped[int]=mapped_column(primary_key=True,default=1)
    token:Mapped[str]=mapped_column(Text,default='')
    bot_name:Mapped[str]=mapped_column(String(100),default='')
    chat_id:Mapped[str]=mapped_column(String(80),default='')
    chat_title:Mapped[str]=mapped_column(String(255),default='')
    enabled:Mapped[bool]=mapped_column(Boolean,default=False)
    audio:Mapped[bool]=mapped_column(Boolean,default=False)
    summary:Mapped[bool]=mapped_column(Boolean,default=True)
    since:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    cutoff:Mapped[int]=mapped_column(Integer,default=0)
    revision:Mapped[int]=mapped_column(Integer,default=1)
    site_url:Mapped[str]=mapped_column(String(255),default=DEFAULT_SITE_URL)

class TriggerConfig(Base):
    __tablename__='telegram_trigger_config'
    id:Mapped[int]=mapped_column(primary_key=True)
    enabled:Mapped[bool]=mapped_column(Boolean,default=False)
    since:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    cutoff:Mapped[int]=mapped_column(Integer,default=0)

class Seen(Base):
    __tablename__='telegram_analysis_seen'
    id:Mapped[int]=mapped_column(primary_key=True)
    eligible:Mapped[bool]=mapped_column(Boolean,default=False)

class Delivery(Base):
    __tablename__='telegram_deliveries'
    __table_args__=(UniqueConstraint('call_id','trigger_id',name='uq_telegram_call_trigger'),)
    id:Mapped[int]=mapped_column(primary_key=True)
    call_id:Mapped[int]=mapped_column(Integer,index=True)
    trigger_id:Mapped[int]=mapped_column(Integer,index=True)
    notification_id:Mapped[int]=mapped_column(Integer)
    revision:Mapped[int]=mapped_column(Integer)
    chat_id:Mapped[str]=mapped_column(String(80))
    message:Mapped[str]=mapped_column(Text)
    audio:Mapped[bool]=mapped_column(Boolean,default=False)
    status:Mapped[str]=mapped_column(String(20),default='pending',index=True)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    error:Mapped[str]=mapped_column(Text,default='')
    message_id:Mapped[str]=mapped_column(String(80),default='')
