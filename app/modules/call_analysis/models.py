"""The existing durable analysis_jobs table in the shared ORM registry."""
from datetime import datetime
from sqlalchemy import Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class AnalysisJob(Base):
    __tablename__='analysis_jobs'; id:Mapped[int]=mapped_column(primary_key=True); call_id:Mapped[int]=mapped_column(ForeignKey('calls.id'),unique=True,index=True); priority:Mapped[int]=mapped_column(Integer,default=0,index=True); status:Mapped[str]=mapped_column(String(30),default='queued',index=True); attempts:Mapped[int]=mapped_column(Integer,default=0); available_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); last_error:Mapped[str]=mapped_column(Text,default='')
