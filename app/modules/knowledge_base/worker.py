import asyncio
import logging
import time
from datetime import datetime, timezone, timedelta
from sqlalchemy import text, select, delete, func
from app.core.database import engine, SessionLocal
from .service import process_one
from .policy import knowledge_enabled
from .semantic_checks import discover_one, confirm_one
from .triage import triage_one
from .tariff import recover
from .limits import limits
from .models import KnowledgeMessage as Message

log = logging.getLogger(__name__)
_last_cleanup = 0

def cleanup_history(session):
    global _last_cleanup
    if time.monotonic() - _last_cleanup < 60:
        return
    days = limits(session)['knowledge_history_days']
    if days:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        expired = select(Message.user_id, Message.conversation_id).group_by(
            Message.user_id, Message.conversation_id).having(func.max(Message.created_at) < cutoff)
        from sqlalchemy import tuple_
        session.execute(delete(Message).where(tuple_(Message.user_id, Message.conversation_id).in_(expired)))
        session.commit()
    _last_cleanup = time.monotonic()


def tick():
    if engine.dialect.name == 'postgresql':
        # A separate transaction holds the lock through external calls.
        with engine.begin() as connection:
            if not connection.scalar(text('SELECT pg_try_advisory_xact_lock(78144202)')):
                return False
            with SessionLocal() as session:
                recover(session)
                if not knowledge_enabled(session):
                    return False
                session.commit()
                cleanup_history(session)
                return process_one(session) or triage_one(session) or discover_one(session) or confirm_one(session)
    with SessionLocal() as session:
        recover(session)
        if not knowledge_enabled(session):
            return False
        cleanup_history(session)
        return process_one(session) or triage_one(session) or discover_one(session) or confirm_one(session)


async def run():
    while True:
        try:
            worked = await asyncio.to_thread(tick)
        except Exception:
            log.exception('Knowledge indexing failed')
            worked = False
        if not worked:
            await asyncio.sleep(3)
