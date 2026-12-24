"""Domain models sharing the application ORM registry."""
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Boolean, Text, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class Task(Base):
    __tablename__='tasks'; id:Mapped[int]=mapped_column(primary_key=True); call_id:Mapped[Optional[int]]=mapped_column(ForeignKey('calls.id')); phone:Mapped[str]=mapped_column(String(60),default=''); phone_normalized:Mapped[str]=mapped_column(String(20),default='',index=True); operator_id:Mapped[Optional[int]]=mapped_column(ForeignKey('operators.id')); title:Mapped[str]=mapped_column(String(200),default='Перезвонить клиенту'); description:Mapped[str]=mapped_column(Text,default=''); evidence:Mapped[str]=mapped_column(Text,default=''); due_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True); status:Mapped[str]=mapped_column(String(30),default='active'); auto_created:Mapped[bool]=mapped_column(Boolean,default=True); created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); updated_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow); completed_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True); completed_by_call_id:Mapped[Optional[int]]=mapped_column(ForeignKey('calls.id',ondelete='SET NULL'),nullable=True); completion_source:Mapped[str]=mapped_column(String(40),default=''); closure_reason:Mapped[str]=mapped_column(String(50),default=''); status_changed_by_user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True); status_changed_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True); analyst_comment:Mapped[str]=mapped_column(Text,default=''); confirmed_by_user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True); confirmed_at:Mapped[Optional[datetime]]=mapped_column(DateTime,nullable=True)

class TaskStatusHistory(Base):
    __tablename__='task_status_history'
    id:Mapped[int]=mapped_column(primary_key=True)
    task_id:Mapped[int]=mapped_column(ForeignKey('tasks.id',ondelete='CASCADE'),index=True)
    user_id:Mapped[Optional[int]]=mapped_column(ForeignKey('users.id',ondelete='SET NULL'),nullable=True,index=True)
    actor_name:Mapped[str]=mapped_column(String(160),default='Система')
    from_status:Mapped[str]=mapped_column(String(30),default='')
    to_status:Mapped[str]=mapped_column(String(30),default='')
    source:Mapped[str]=mapped_column(String(40),default='user')
    comment:Mapped[str]=mapped_column(Text,default='')
    related_call_id:Mapped[Optional[int]]=mapped_column(ForeignKey('calls.id',ondelete='SET NULL'),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow,index=True)
