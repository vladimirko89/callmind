"""Persistent export jobs; table definition unchanged."""
from datetime import datetime, timedelta
from typing import Optional
from sqlalchemy import String, Integer, Text, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class ExportJob(Base):
    __tablename__='export_jobs'
    id:Mapped[int]=mapped_column(primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey('users.id'),index=True)
    source_type:Mapped[str]=mapped_column(String(30),index=True)
    report_id:Mapped[Optional[int]]=mapped_column(Integer,nullable=True,index=True)
    status:Mapped[str]=mapped_column(String(30),default='queued',index=True)
    progress:Mapped[int]=mapped_column(Integer,default=0)
    stage:Mapped[str]=mapped_column(String(180),default='В очереди')
    filters_json:Mapped[str]=mapped_column(Text,default='{}')
    options_json:Mapped[str]=mapped_column(Text,default='{}')
    row_count:Mapped[int]=mapped_column(Integer,default=0)
    cutoff_call_id:Mapped[int]=mapped_column(Integer,default=0)
    file_path:Mapped[str]=mapped_column(String(500),default='')
    file_name:Mapped[str]=mapped_column(String(255),default='')
    file_size:Mapped[int]=mapped_column(Integer,default=0)
    error:Mapped[str]=mapped_column(Text,default='')
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    started_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)
    finished_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)
    expires_at:Mapped[datetime]=mapped_column(DateTime,default=lambda:datetime.utcnow()+timedelta(hours=24),index=True)
