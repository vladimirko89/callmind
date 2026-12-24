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

from app.modules.telephony.providers import beeline
from app.modules.telephony import beeline_sync
from app.modules.telephony.recovery import collect
from app.modules.telephony import recovery

def apply(s, manifest):
    from app.modules.application.instance import get_default_application
    beeline_integration = get_default_application().services.beeline_integration
    return recovery.apply(s, manifest, import_record=beeline_integration._import_beeline_record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--since')
    parser.add_argument('--until')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    from app.core.database import SessionLocal
    from app.modules.settings.integrations import telephony_provider
    with SessionLocal() as s:
        if telephony_provider(s) != 'beeline':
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
