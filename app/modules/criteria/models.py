"""Criterion in the shared ORM registry; table definition unchanged."""
from sqlalchemy import String, Text, Boolean
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class Criterion(Base):
    __tablename__='criteria'; id:Mapped[int]=mapped_column(primary_key=True); name:Mapped[str]=mapped_column(String(120)); description:Mapped[str]=mapped_column(Text); active:Mapped[bool]=mapped_column(Boolean,default=True)
