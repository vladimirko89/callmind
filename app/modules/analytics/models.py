"""Daily statistics in the existing shared ORM registry; no schema changes."""
from datetime import datetime
from typing import Optional
from sqlalchemy import Date, Integer, String, Text, Float, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class DailyCallStat(Base):
    __tablename__='daily_call_stats'; __table_args__=(UniqueConstraint('day','operator_id','direction','topic',name='uq_daily_call_stats_dimensions'),)
    id:Mapped[int]=mapped_column(primary_key=True); day:Mapped[datetime]=mapped_column(Date,index=True); operator_id:Mapped[Optional[int]]=mapped_column(Integer,index=True); direction:Mapped[str]=mapped_column(String(20)); topic:Mapped[str]=mapped_column(Text); calls:Mapped[int]=mapped_column(Integer,default=0); duration:Mapped[int]=mapped_column(Integer,default=0); eligible:Mapped[int]=mapped_column(Integer,default=0); score_sum:Mapped[float]=mapped_column(Float,default=0); target_calls:Mapped[int]=mapped_column(Integer,default=0); converted:Mapped[int]=mapped_column(Integer,default=0); upsell_offered:Mapped[int]=mapped_column(Integer,default=0); upsell_success:Mapped[int]=mapped_column(Integer,default=0); negative:Mapped[int]=mapped_column(Integer,default=0); no_speech:Mapped[int]=mapped_column(Integer,default=0)
