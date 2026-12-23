"""Script tables in the shared ORM registry; schema unchanged."""
from datetime import datetime
from sqlalchemy import String, Text, DateTime, Float, Boolean, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class Script(Base):
    __tablename__='scripts'; id:Mapped[int]=mapped_column(primary_key=True); name:Mapped[str]=mapped_column(String(180)); text:Mapped[str]=mapped_column(Text); criteria_json:Mapped[str]=mapped_column(Text,default='[]'); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)

class ScriptScore(Base):
    __tablename__='script_scores'; id:Mapped[int]=mapped_column(primary_key=True); script_id:Mapped[int]=mapped_column(ForeignKey('scripts.id')); call_id:Mapped[int]=mapped_column(ForeignKey('calls.id')); score:Mapped[float]=mapped_column(Float); details_json:Mapped[str]=mapped_column(Text,default='[]'); conversion_success:Mapped[bool]=mapped_column(Boolean,default=False)
