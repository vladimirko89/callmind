"""Bounded, resumable recording scans. Old recordings never send Telegram alerts."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from app import beeline

RECENT_HOURS = 48
HISTORY_DAYS = 30
PAGES_PER_TICK = 10
STATE_KEYS = ('beeline_last_sync', 'beeline_window', 'beeline_sync_error',
              'beeline_import_since', 'beeline_notify_since',
              'beeline_reconcile_window', 'beeline_reconcile_at', 'beeline_reconcile_error',
              'beeline_missed_last_sync', 'beeline_missed_sync_error')


def utc(value):
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)


def lock_state(s):
    if s.get_bind().dialect.name == 'postgresql':
        s.execute(text('SELECT pg_advisory_xact_lock(341946, 0)'))
        s.expire_all()


def floor(s, now):
    from app import main as m
    lock_state(s)
    saved = m.getset(s, 'beeline_import_since')
    if not saved:
        earliest = s.scalar(select(func.min(m.Call.started_at)).where(m.Call.external_id.like('beeline-%')))
        saved = utc(earliest or now - timedelta(hours=1)).isoformat()
        m.setset(s, 'beeline_import_since', saved)
    # Do not recreate data removed by the configured retention policy.
    days = max(1, int(float(m.getset(s, 'analytics_retention_days', '365') or 365)))
    return max(utc(saved), now - timedelta(days=days))


async def poll(s, *, history=False):
    from app import main as m
    if m.telephony_provider(s) != 'beeline' or m.getset(s, 'system_enabled', '1') == '0':
        return 0
    token = m.getset(s, 'beeline_api_token')
    now = datetime.now(timezone.utc)
    minimum = floor(s, now)
    if not m.getset(s, 'beeline_notify_since'):
        m.setset(s, 'beeline_notify_since', now.isoformat())
    notify_since = max(utc(m.getset(s, 'beeline_notify_since')), now - timedelta(hours=1))
    key = 'beeline_reconcile_window' if history else 'beeline_window'
    window = json.loads(m.getset(s, key, '') or '{}')
    if history:
        completed = m.getset(s, 'beeline_reconcile_at')
        if not window and completed and now - utc(completed) < timedelta(days=1):
            s.commit()
            return 0
        start = utc(window['start']) if window else max(minimum, now - timedelta(days=HISTORY_DAYS))
        stop = utc(window['stop']) if window else now
        end = utc(window['end']) if window else min(stop, start + timedelta(days=1))
    else:
        previous = utc(m.getset(s, 'beeline_last_sync') or now)
        start = utc(window['start']) if window else max(minimum, previous - timedelta(hours=RECENT_HOURS))
        end = utc(window['end']) if window else min(now, previous + timedelta(days=1))
        stop = end
    cursor = window.get('id')
    window = dict(start=start.isoformat(), end=end.isoformat(), stop=stop.isoformat(), id=cursor,
                  invalid=int(window.get('invalid', 0)))
    # Persist the exact period even if the first request fails.
    m.setset(s, key, json.dumps(window))
    s.commit()
    imported = 0
    async with beeline.client(token) as api:
        for _ in range(PAGES_PER_TICK):
            m.release_db_connection(s)
            page = await beeline.records(api, start, end, cursor)
            s.expire_all()
            if (m.telephony_provider(s) != 'beeline' or m.getset(s, 'system_enabled', '1') == '0'
                    or token != m.getset(s, 'beeline_api_token')):
                return imported
            for row in page:
                try:
                    fields = beeline.parse_record(row)
                    notify = not history and utc(fields['started_at']) >= notify_since
                    imported += int(m._import_beeline_record(s, row, notify=notify))
                except beeline.BeelineError:
                    s.rollback()
                    window['invalid'] += 1
                await asyncio.sleep(0)
            if len(page) < 100:
                if history:
                    if end >= stop:
                        m.setset(s, 'beeline_reconcile_at', now.isoformat())
                        m.setset(s, key, '')
                    else:
                        m.setset(s, key, json.dumps(dict(start=end.isoformat(),
                            end=min(stop, end + timedelta(days=1)).isoformat(), stop=stop.isoformat())))
                else:
                    m.setset(s, 'beeline_last_sync', end.isoformat())
                    m.setset(s, key, '')
                break
            next_id = beeline.record_id(page[-1].get('id'))
            if cursor and int(next_id) <= int(cursor):
                raise beeline.BeelineError('Билайн повторил страницу записей')
            cursor = next_id
            window['id'] = cursor
            m.setset(s, key, json.dumps(window))
            s.commit()
    error_key = 'beeline_reconcile_error' if history else 'beeline_sync_error'
    m.setset(s, error_key, f'Пропущено некорректных записей: {window["invalid"]}' if window['invalid'] else '')
    s.commit()
    if imported:
        m._API_CACHE.clear()
        m._CHARTS_CACHE.clear()
    return imported
