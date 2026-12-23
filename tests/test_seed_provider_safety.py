import asyncio
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from app import main as m
from app.modules.application import lifecycle


def test_seed_preserves_real_operators_and_call_links():
    engine = create_engine('sqlite://')
    m.Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as s:
        s.add(m.User(email='seed@test.local', name='Admin', role='admin', password_hash='test'))
        mango = m.Operator(name='Real Mango', extension='101', mango_user_id='402969497')
        beeline = m.Operator(name='Real Beeline', extension='102', beeline_user_id='real-agent')
        demo = m.Operator(name='Legacy demo', extension='103')
        s.add_all([mango, beeline, demo]); s.flush()
        ids = (mango.id, beeline.id, demo.id)
        s.add_all([m.Call(external_id='seed-mango', operator_id=mango.id),
                   m.Call(external_id='seed-beeline', operator_id=beeline.id)])
        s.commit()
    with patch.object(m.application_lifecycle, 'session_factory', sessions), patch.object(lifecycle, 'init_search_index'), patch.dict(m.os.environ, {'PROCESS_ROLE': 'web'}):
        asyncio.run(m.seed())
        asyncio.run(m.seed())
    with sessions() as s:
        assert s.get(m.Operator, ids[0]) is not None
        assert s.get(m.Operator, ids[1]) is not None
        assert s.get(m.Operator, ids[2]) is None
        assert s.scalar(select(m.Call.operator_id).where(m.Call.external_id=='seed-mango')) == ids[0]
        assert s.scalar(select(m.Call.operator_id).where(m.Call.external_id=='seed-beeline')) == ids[1]
    engine.dispose()
