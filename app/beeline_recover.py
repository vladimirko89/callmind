"""Review a missing-record manifest, then import it without historical Telegram alerts.

python -m app.beeline_recover --since 2026-12-16T00:00:00Z --manifest /root/missing.json
python -m app.beeline_recover --manifest /root/missing.json --apply
The manifest contains customer metadata. Keep it on the server, outside Git.
"""
import argparse
import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from app import beeline, beeline_sync


async def collect(s, start, end):
    from app import main as m
    token = m.getset(s, 'beeline_api_token')
    existing = set(s.scalars(select(m.Call.external_id).where(m.Call.external_id.like('beeline-%'))))
    missing = {}
    cursor = None
    async with beeline.client(token) as api:
        for _ in range(10000):
            m.release_db_connection(s)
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


def apply(s, manifest):
    from app import main as m
    if manifest.get('version') != 1 or manifest.get('provider') != 'beeline':
        raise ValueError('Неверный формат списка восстановления')
    start = beeline_sync.utc(manifest['since'])
    imported = 0
    for row in manifest['records']:
        s.expire_all()
        if m.telephony_provider(s) != 'beeline':
            raise beeline.BeelineError('Провайдер телефонии изменён')
        imported += int(m._import_beeline_record(s, row, notify=False))
    beeline_sync.lock_state(s)
    current = m.getset(s, 'beeline_import_since')
    if not current or start < beeline_sync.utc(current):
        m.setset(s, 'beeline_import_since', start.isoformat())
        m.setset(s, 'beeline_reconcile_window', '')
        m.setset(s, 'beeline_reconcile_at', '')
    s.commit()
    return imported


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--since')
    parser.add_argument('--until')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    from app import main as m
    with m.SessionLocal() as s:
        if m.telephony_provider(s) != 'beeline':
            raise beeline.BeelineError('Выберите подключение Билайна')
        if args.apply:
            manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
            count = apply(s, manifest)
            print(json.dumps({'imported': count, 'already_present': len(manifest['records']) - count,
                              'historical_telegram': False}))
        else:
            if not args.since:
                parser.error('--since is required when creating a manifest')
            start = beeline_sync.utc(args.since)
            end = beeline_sync.utc(args.until) if args.until else datetime.now(timezone.utc)
            if not start < end:
                parser.error('--since must be earlier than --until')
            rows = asyncio.run(collect(s, start, end))
            with args.manifest.open('x', encoding='utf-8') as f:
                json.dump(dict(version=1, provider='beeline', since=start.isoformat(),
                               until=end.isoformat(), records=rows), f, ensure_ascii=False)
            print(json.dumps({'missing': len(rows), 'applied': False}))


if __name__ == '__main__':
    main()
