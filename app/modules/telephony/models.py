"""Existing durable webhook tables in the shared ORM registry."""
from datetime import datetime
from sqlalchemy import String, Text, Integer, DateTime
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class MangoWebhookEvent(Base):
    __tablename__='mango_webhook_events'
    id:Mapped[int]=mapped_column(primary_key=True)
    dedup_key:Mapped[str]=mapped_column(String(64),unique=True)
    recording_id:Mapped[str]=mapped_column(String(255),index=True)
    event_type:Mapped[str]=mapped_column(String(80))
    event_at:Mapped[datetime]=mapped_column(DateTime)
    received_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    status:Mapped[str]=mapped_column(String(30),default='pending',index=True)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    last_error:Mapped[str]=mapped_column(String(200),default='')


class TelephonyWebhookEvent(Base):
    __tablename__='telephony_webhook_events'
    id:Mapped[int]=mapped_column(primary_key=True)
    dedup_key:Mapped[str]=mapped_column(String(64),unique=True)
    provider:Mapped[str]=mapped_column(String(30),index=True)
    external_id:Mapped[str]=mapped_column(String(255),index=True)
    event_type:Mapped[str]=mapped_column(String(80))
    event_at:Mapped[datetime]=mapped_column(DateTime)
    payload_json:Mapped[str]=mapped_column(Text,default='{}')
    received_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    status:Mapped[str]=mapped_column(String(30),default='pending',index=True)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    last_error:Mapped[str]=mapped_column(String(500),default='')
