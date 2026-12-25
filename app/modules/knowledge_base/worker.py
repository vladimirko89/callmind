import asyncio
import logging
from sqlalchemy import text
from app.core.database import engine, SessionLocal
from .service import process_one
from .policy import knowledge_enabled
from .conflicts import scan_one

log = logging.getLogger(__name__)


def tick():
    if engine.dialect.name == 'postgresql':
        # A separate transaction holds the lock through external calls.
        with engine.begin() as connection:
            if not connection.scalar(text('SELECT pg_try_advisory_xact_lock(78144202)')):
                return False
            with SessionLocal() as session:
                if not knowledge_enabled(session):
                    return False
                session.commit()
                return process_one(session) or scan_one(session)
    with SessionLocal() as session:
        if not knowledge_enabled(session):
            return False
        return process_one(session) or scan_one(session)


async def run():
    while True:
        try:
            worked = await asyncio.to_thread(tick)
        except Exception:
            log.exception('Knowledge indexing failed')
            worked = False
        if not worked:
            await asyncio.sleep(3)
