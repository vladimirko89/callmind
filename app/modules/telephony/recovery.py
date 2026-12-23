"""Manifest collection and application with an explicit historical importer."""
import asyncio
from sqlalchemy import select
from app.core.database import release_db_connection
from app.modules.calls.models import Call
from app.modules.settings.service import getset, setset
from app.modules.settings.integrations import telephony_provider
from .providers import beeline
from . import beeline_sync

async def collect(s, start, end):
    token = getset(s, 'beeline_api_token')
    existing = set(s.scalars(select(Call.external_id).where(Call.external_id.like('beeline-%'))))
    missing = {}
    cursor = None
    async with beeline.client(token) as api:
        for _ in range(10000):
            release_db_connection(s)
            page = await beeline.records(api, start, end, cursor)
            for row in page:
                fields = beeline.parse_record(row)
                if fields['external_id'] not in existing:
                    missing[fields['external_id']] = row
            if len(page) < 100:
                return list(missing.values())
            next_id = beeline.record_id(page[-1].get('id'))
            if cursor and int(next_id) <= int(cursor):
                raise beeline.BeelineError('Билайн повторил страницу записей')
            cursor = next_id
            await asyncio.sleep(.2)
    raise beeline.BeelineError('Превышен размер периода. Разделите его на части.')


def apply(s, manifest, *, import_record):
    if manifest.get('version') != 1 or manifest.get('provider') != 'beeline':
        raise ValueError('Неверный формат списка восстановления')
    start = beeline_sync.utc(manifest['since'])
    imported = 0
    for row in manifest['records']:
        s.expire_all()
        if telephony_provider(s) != 'beeline':
            raise beeline.BeelineError('Провайдер телефонии изменён')
        imported += int(import_record(s, row, notify=False))
    beeline_sync.lock_state(s)
    current = getset(s, 'beeline_import_since')
    if not current or start < beeline_sync.utc(current):
        setset(s, 'beeline_import_since', start.isoformat())
        setset(s, 'beeline_reconcile_window', '')
        setset(s, 'beeline_reconcile_at', '')
    s.commit()
    return imported
