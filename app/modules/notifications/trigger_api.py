"""Semantic trigger API; history execution is injected explicitly."""
import asyncio
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.calls.models import Call
from app.modules.identity.auth import current_user, manager
from app.modules.identity.access import require_section
from .models import Trigger, Notification
from .telegram_models import TriggerConfig
from .triggers import triggers_limit, require_trigger_capacity

def create_router(*, trigger_check_history_job):
    router = APIRouter()

    @router.get('/api/triggers')
    def triggers(page: int = 0, page_size: int = 20, u=Depends(current_user), s: Session = Depends(db)):
        require_section(u, 'notifications')
        rows = s.scalars(select(Trigger).order_by(Trigger.id.desc())).all()
        items = [
            {
                'id': trigger.id,
                'name': trigger.name,
                'description': trigger.description,
                'active': trigger.active,
                'backfill_status': trigger.backfill_status,
                'backfill_progress': trigger.backfill_progress,
                'backfill_stage': trigger.backfill_stage,
                'backfill_matched': trigger.backfill_matched,
                'notification_count': s.scalar(
                    select(func.count(Notification.id)).where(Notification.trigger_id == trigger.id)
                ) or 0,
            }
            for trigger in rows
        ]
        if page <= 0:
            return items
        total = len(items)
        page_size = max(1, min(page_size, 100))
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(max(1, page), pages)
        limit = triggers_limit(s)
        return {
            'items': items[(page - 1) * page_size:page * page_size],
            'page': page,
            'page_size': page_size,
            'total': total,
            'pages': pages,
            'trigger_limit': limit,
            'trigger_remaining': max(0, limit - total),
        }

    @router.post('/api/triggers')
    async def trigger_add(p: dict, u=Depends(manager), s: Session = Depends(db)):
        name = (p.get('name') or '').strip()
        description = (p.get('description') or '').strip()
        if not name or not description:
            raise HTTPException(422, 'Укажите название и условие триггера')
        require_trigger_capacity(s)
        trigger = Trigger(
            name=name[:120],
            description=description,
            backfill_status='queued',
            backfill_progress=1,
            backfill_stage='Ожидает запуска',
            backfill_matched=0,
        )
        s.add(trigger)
        s.commit()
        s.refresh(trigger)
        if p.get('telegram_enabled') is True:
            s.add(
                TriggerConfig(
                    id=trigger.id,
                    enabled=True,
                    since=datetime.utcnow(),
                    cutoff=s.scalar(select(func.max(Call.id))) or 0,
                )
            )
            s.commit()
        asyncio.create_task(trigger_check_history_job(trigger.id, 3))
        return {'id': trigger.id, 'history': True, 'progress': 1}

    @router.get('/api/triggers/{tid}/status')
    def trigger_status(tid: int, u=Depends(current_user), s: Session = Depends(db)):
        trigger = s.get(Trigger, tid)
        if not trigger:
            raise HTTPException(404, 'Триггер не найден')
        return {
            'id': trigger.id,
            'status': trigger.backfill_status,
            'progress': trigger.backfill_progress,
            'stage': trigger.backfill_stage,
            'matched': trigger.backfill_matched,
        }

    @router.delete('/api/triggers/{tid}/notifications')
    def trigger_notifications_clear(tid: int, u=Depends(manager), s: Session = Depends(db)):
        trigger = s.get(Trigger, tid)
        if not trigger:
            raise HTTPException(404, 'Триггер не найден')
        count = s.query(Notification).filter(Notification.trigger_id == tid).delete(synchronize_session=False)
        s.commit()
        return {'ok': True, 'deleted': count}

    @router.delete('/api/triggers/{tid}')
    def trigger_del(tid: int, u=Depends(manager), s: Session = Depends(db)):
        trigger = s.get(Trigger, tid)
        if not trigger:
            raise HTTPException(404, 'Триггер не найден')
        s.query(Notification).filter(Notification.trigger_id == tid).delete(synchronize_session=False)
        s.delete(trigger)
        s.commit()
        return {'ok': True}

    return router
