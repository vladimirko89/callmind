"""Capture/replay a fixed conversion comparison without AI or call mutations.

python -m app.compare_conversion --output /tmp/conversion-500.json
python -m app.compare_conversion --replay /tmp/conversion-500.json
"""
import argparse
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from . import conversion_appeals as appeals


def replay(data):
    if data.get('schema_version') != 1:
        raise ValueError('Unsupported snapshot version')
    calls = [{**c, 'started_at': datetime.fromisoformat(c['started_at'])} for c in data['snapshot_calls']]
    rows, membership = appeals.build(calls, data['config'], lambda phone: phone, datetime.fromisoformat(data['as_of']))
    roots = {membership[cid] for cid in data['selected_call_ids'] if cid in membership}
    selected = [a for a in rows if a['id'] in roots]
    return appeals.summarize(selected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--output', type=Path)
    mode.add_argument('--replay', type=Path)
    parser.add_argument('--limit', type=int, default=500)
    args = parser.parse_args()
    if args.replay:
        data = json.loads(args.replay.read_text(encoding='utf-8'))
        new = replay(data)
        print(json.dumps({'call_metrics':data['call_metrics'], 'appeal_metrics':new,
            'matches_saved_result':new == data['appeal_metrics']}, ensure_ascii=False, indent=2))
        return
    if not 1 <= args.limit <= 500:
        parser.error('--limit must be 1..500')
    if args.output.exists():
        parser.error('Output already exists; choose a new snapshot path')
    from . import main as m
    with m.SessionLocal() as s:
        if s.bind.dialect.name == 'postgresql':
            s.execute(m.text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        data = appeals.comparison(s, SimpleNamespace(id=0, role='admin'), args.limit)
        s.rollback()
    with args.output.open('x', encoding='utf-8') as output:
        json.dump(data, output, ensure_ascii=False, indent=2, default=lambda value: value.isoformat())
    print(json.dumps({key:data[key] for key in ('selected_count','context_count','call_metrics','appeal_metrics')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
