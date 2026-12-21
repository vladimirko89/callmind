from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import live_assistant as live
from app import main as m


def db_session():
    engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
    m.Base.metadata.create_all(engine)
    return engine,Session(engine,expire_on_commit=False)


def test_mango_live_events_are_ordered_and_employee_scoped():
    engine,s=db_session()
    try:
        op=m.Operator(name='Мария',extension='1234',mango_user_id='m-1')
        s.add(op);s.commit()
        base={'call_id':'call-1','entry_id':'entry-1','from':{'extension':'1234'},'to':{'number':'79990001122'}}
        assert m.handle_live_mango_event(s,{**base,'seq':'1','call_state':'Appeared'})['ignored']
        assert m.handle_live_mango_event(s,{**base,'seq':'2','call_state':'Connected'})['state']=='connected'
        assert m.handle_live_mango_event(s,{**base,'seq':'3','call_state':'OnHold'})['state']=='onhold'
        assert m.handle_live_mango_event(s,{**base,'seq':'2','call_state':'Connected'})['duplicate']
        assert m.handle_live_mango_event(s,{**base,'seq':'4','call_state':'Disconnected'})['state']=='disconnected'
        row=s.query(m.LiveSession).one()
        assert row.entry_id=='entry-1' and row.operator_id==op.id and row.phone=='79990001122'
    finally:
        s.close();engine.dispose()


def test_knowledge_chunking_and_retrieval_find_relevant_source():
    text='Запись к врачу стоматологу возможна по телефону. '*35
    parts=live.chunks(text,limit=170,overlap=25)
    assert len(parts)>2 and all(len(part)<=170 for part in parts)
    candidates=[{'name':'Услуги','text':'Стоматолог принимает по предварительной записи.'},
                {'name':'Доставка','text':'Курьер доставит заказ на дом.'}]
    assert live.retrieve('Клиенту нужна запись к стоматологу',candidates)[0]['name']=='Услуги'
    assert live.retrieve('абракадабра',candidates)==[]


def test_mango_parts_support_incoming_and_outgoing():
    assert live.mango_parties({'from':{'extension':'1234'},'to':{'number':'79990001122'}})==('1234','79990001122')
    assert live.mango_parties({'from':{'number':'79990001122'},'to':{'extension':'1234'}})==('1234','79990001122')
