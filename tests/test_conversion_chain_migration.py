"""Exercise both published database upgrade paths without a production database."""
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

ROOT=Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('previous', ['20261216_27','20261218_30'])
def test_upgrade_from_1110_and_245_preserves_rows_and_legacy_links(tmp_path,monkeypatch,previous):
    db_path=tmp_path/'migration.sqlite3'
    url='sqlite:///'+db_path.as_posix()
    engine=sa.create_engine(url)
    with engine.begin() as conn:
        # Reports already exist at both published baselines. Include their
        # minimum preserved surface as newer revisions also migrate this table.
        conn.exec_driver_sql("CREATE TABLE reports (id INTEGER PRIMARY KEY, name TEXT)")
        conn.exec_driver_sql("INSERT INTO reports VALUES (1,'Preserved report')")
        conn.exec_driver_sql("CREATE TABLE calls (id INTEGER PRIMARY KEY, started_at DATETIME, status TEXT, analysis_progress INTEGER, analysis_version INTEGER, direction TEXT, target BOOLEAN, conversion_success BOOLEAN, transcript TEXT, phone TEXT)")
        conn.exec_driver_sql("INSERT INTO calls VALUES (1,'2026-12-19 10:00:00','processed',100,4,'incoming',1,0,'Preserved source','')")
        conn.exec_driver_sql("INSERT INTO calls VALUES (2,'2026-12-19 11:00:00','processed',100,4,'outgoing',1,1,'Preserved success','')")
    monkeypatch.setenv('DATABASE_URL',url)
    config=Config(str(ROOT/'alembic.ini'))
    config.set_main_option('script_location',str(ROOT/'migrations'))
    command.stamp(config,'20261216_27')
    if previous=='20261218_30':
        command.upgrade(config,previous)
        with engine.begin() as conn:
            conn.exec_driver_sql("UPDATE calls SET callback_promised=1,callback_evidence='Saved evidence' WHERE id=1")
            conn.exec_driver_sql("INSERT INTO conversion_overrides VALUES (2,1,'2026-12-19',1)")
    command.upgrade(config,'head')
    command.upgrade(config,'head')
    with engine.connect() as conn:
        assert conn.exec_driver_sql('SELECT version_num FROM alembic_version').scalar()=='20261230_47'
        assert conn.exec_driver_sql('SELECT name,kind,monitor_after_call_id FROM reports').all()==[('Preserved report','collection',0)]
        assert sa.inspect(conn).has_table('distribution_results')
        assert 'ix_calls_callback_lookup' in {i['name'] for i in sa.inspect(conn).get_indexes('calls')}
        assert sa.inspect(conn).has_table('knowledge_sources')
        assert sa.inspect(conn).has_table('missed_calls')
        assert conn.exec_driver_sql('SELECT id,transcript,conversion_success FROM calls ORDER BY id').all()==[(1,'Preserved source',0),(2,'Preserved success',1)]
        assert conn.exec_driver_sql('SELECT conversion_context_json FROM calls').all()==[('{}',),('{}',)]
        if previous=='20261218_30':
            assert conn.exec_driver_sql('SELECT source_call_id FROM conversion_overrides').scalar()==1
            assert conn.exec_driver_sql('SELECT callback_evidence FROM calls WHERE id=1').scalar()=='Saved evidence'
    engine.dispose()
