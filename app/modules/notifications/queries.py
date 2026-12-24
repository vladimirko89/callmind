"""Database reads for the notification list."""
from datetime import datetime, timedelta
from fastapi import HTTPException
from sqlalchemy import select, func

from app.modules.calls.models import Call
from app.modules.identity.access import apply_user_call_filter
from .models import Notification


class NotificationQueries:
    def __init__(self, *, apply_group_filter):
        self.apply_group_filter = apply_group_filter

    def filtered(self, s, u, *, group_id, trigger_id, date_from, date_to, q, operator, read):
        ids = apply_user_call_filter(self.apply_group_filter(select(Call.id), s, group_id), u)
        base = select(Notification).where(Notification.call_id.in_(ids), Notification.trigger_id.is_not(None))
        if operator: base = base.where(Notification.call_id.in_(select(Call.id).where(Call.operator_id == operator)))
        if read in ('true', 'false'): base = base.where(Notification.read == (read == 'true'))
        if trigger_id: base = base.where(Notification.trigger_id == trigger_id)
        if q: base = base.where((Notification.title.ilike(f'%{q}%')) | (Notification.body.ilike(f'%{q}%')))
        try:
            if date_from: base = base.where(Notification.created_at >= datetime.fromisoformat(date_from))
            if date_to: base = base.where(Notification.created_at < datetime.fromisoformat(date_to) + timedelta(days=1))
        except ValueError:
            raise HTTPException(422, 'Неверный формат даты')
        return base

    def counts(self, s, base):
        total = s.scalar(select(func.count()).select_from(base.subquery())) or 0
        filtered = base.subquery()
        call_count = s.scalar(select(func.count(func.distinct(filtered.c.call_id)))) or 0
        return total, call_count

    def rows(self, s, base, *, page, page_size):
        stmt = base.order_by(Notification.created_at.desc(), Notification.id.desc())
        if page > 0: stmt = stmt.offset((page - 1) * page_size).limit(page_size)
        return s.scalars(stmt).all()
