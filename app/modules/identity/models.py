"""Existing users and activity tables in the shared ORM registry."""
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Text, Integer, Boolean, DateTime, ForeignKey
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
