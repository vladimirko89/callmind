"""CI helper: compare an actual baseline checkout with this refactor on the same test DB.

Run with the target checkout as cwd, then capture/verify into a temporary JSON file.
Only CI-owned databases should be used: capture inserts clearly labelled fixture rows.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

# The script can live in the new checkout while cwd selects the baseline package.
sys.path.insert(0, str(Path.cwd()))

from sqlalchemy import inspect, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable
from app import main as m


def contract():
    dialect = postgresql.dialect()
    return {
        'openapi': m.app.openapi(),
        'tables': {name: str(CreateTable(table).compile(dialect=dialect))
                   for name, table in sorted(m.Base.metadata.tables.items())},
        'indexes': sorted(str(CreateIndex(index).compile(dialect=dialect))
                          for table in m.Base.metadata.tables.values() for index in table.indexes),
        'websockets': [r.path for r in m.app.routes if r.__class__.__name__ == 'APIWebSocketRoute'],
        'database_tables': sorted(inspect(m.engine).get_table_names()),
    }


mode, filename = sys.argv[1:]
path = Path(filename)
if mode == 'capture':
    with m.SessionLocal() as s:
        m.setset(s, 'module_refactor_test_marker', 'preserve-me')
        user = m.User(email='module-upgrade@example.test', name='Upgrade fixture',
                      role='admin', password_hash='unused', active=True)
        call = m.Call(external_id='module-upgrade-fixture', phone='79990000001',
                      started_at=datetime(2026, 9, 15), transcript='Сохранённый разговор',
                      status='processed', analysis_progress=100, analysis_version=4)
        s.add_all([user, call]); s.flush()
        job = m.ExportJob(user_id=user.id, source_type='calls', status='queued',
                          row_count=1, cutoff_call_id=call.id,
                          filters_json=json.dumps({'date_from': '2026-09-01', 'date_to': '2026-09-30'}))
        s.add(job); s.commit()
    path.write_text(json.dumps(contract(), ensure_ascii=False, sort_keys=True), encoding='utf-8')
    print('Baseline PostgreSQL schema, HTTP contract and pending export captured')
elif mode == 'verify':
    expected = json.loads(path.read_text(encoding='utf-8'))
    actual = contract()
    for key in expected:
        assert actual[key] == expected[key], 'Contract changed: ' + key
    with m.SessionLocal() as s:
        assert m.getset(s, 'module_refactor_test_marker') == 'preserve-me'
        user = s.scalar(select(m.User).where(m.User.email == 'module-upgrade@example.test'))
        call = s.scalar(select(m.Call).where(m.Call.external_id == 'module-upgrade-fixture'))
        job = s.scalar(select(m.ExportJob).where(m.ExportJob.user_id == user.id))
        assert call.transcript == 'Сохранённый разговор' and call.status == 'processed'
        assert job.status == 'queued' and job.cutoff_call_id == call.id
        job_id = job.id
    m._run_export_job(job_id)
    with m.SessionLocal() as s:
        job = s.get(m.ExportJob, job_id)
        assert job.status == 'ready', job.error
        assert Path(job.file_path).is_file()
    print('Upgrade verified: identical schema/API, preserved records, old queued export completed')
else:
    raise SystemExit('Expected capture or verify')
