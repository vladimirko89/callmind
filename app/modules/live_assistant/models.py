"""Existing live-session and knowledge tables in the shared ORM registry."""
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Text, Integer, BigInteger, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class LiveSession(Base):
    __tablename__='live_sessions'
    id:Mapped[int]=mapped_column(primary_key=True)
    entry_id:Mapped[str]=mapped_column(String(128),index=True)
    call_id:Mapped[str]=mapped_column(String(128),unique=True,index=True)
    operator_id:Mapped[Optional[int]]=mapped_column(ForeignKey('operators.id'),nullable=True,index=True)
    phone:Mapped[str]=mapped_column(String(60),default='')
    state:Mapped[str]=mapped_column(String(20),default='connected',index=True)
    sequence:Mapped[int]=mapped_column(BigInteger,default=0)
    started_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
    updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
    transcript:Mapped[str]=mapped_column(Text,default='')
    advice:Mapped[str]=mapped_column(Text,default='')
    sources_json:Mapped[str]=mapped_column(Text,default='[]')


class LiveKnowledgeDocument(Base):
    __tablename__='live_knowledge_documents'
    id:Mapped[int]=mapped_column(primary_key=True)
    name:Mapped[str]=mapped_column(String(255))
    text:Mapped[str]=mapped_column(Text)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)


class LiveKnowledgeChunk(Base):
    __tablename__='live_knowledge_chunks'
    id:Mapped[int]=mapped_column(primary_key=True)
    document_id:Mapped[int]=mapped_column(ForeignKey('live_knowledge_documents.id',ondelete='CASCADE'),index=True)
    ordinal:Mapped[int]=mapped_column(Integer)
    text:Mapped[str]=mapped_column(Text)
