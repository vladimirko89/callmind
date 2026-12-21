import json
from datetime import timedelta
from types import SimpleNamespace
from copy import deepcopy
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_conversion_chain import db, add, START, PHONE
from app import main as m, conversion_appeals as appeals


def decision(source=1, action='order_completion', **extra):
    return json.dumps(dict(source_call_id=source, same_request=True, action=action, **extra))


def row(cid, hours=0, **extra):
    return dict(id=cid, started_at=START+timedelta(hours=hours), phone=PHONE, operator_id=1,
        direction='incoming', duration=30, status='processed', analysis_progress=100, analysis_version=4,
        target=True, conversion_success=False, callback_promised=False, conversion_context_json='{}', **extra)


def build(rows, hours=48):
    return appeals.build(rows, dict(conversion_chain_days=1, conversion_chain_calls=2), m.clean_phone, START+timedelta(hours=hours))


def test_second_call_completes_one_appeal_and_keeps_closing_operator():
    first=row(1); first['callback_promised']=True
    second=row(2,1); second.update(conversion_success=True,operator_id=2,direction='outgoing',conversion_context_json=decision())
    before=deepcopy([first,second]); items,membership=build([first,second])
    assert len(items)==1 and items[0]['call_ids']==[1,2]
    assert items[0]['closing_call_id']==2 and items[0]['closing_operator_id']==2
    assert items[0]['source_operator_id']==1 and items[0]['direction']=='incoming'
    assert appeals.summarize(items)['appeal_conversion_rate']==100
    assert membership=={1:1,2:1} and [first,second]==before


def test_pending_and_no_closed_denominator_until_window_expires():
    first=row(1); first['callback_promised']=True
    pending,_=build([first],23)
    assert appeals.summarize(pending)['pending_appeals']==1
    assert appeals.summarize(pending)['appeal_conversion_rate'] is None
    closed,_=build([first],24)
    assert closed[0]['status']=='not_converted'
    assert appeals.summarize(closed)['appeal_conversion_rate']==0


def test_wait_for_unprocessed_followup_even_after_expiry():
    first=row(1); first['callback_promised']=True
    waiting=row(2,1); waiting.update(status='processing',analysis_progress=40)
    items,_=build([first,waiting])
    assert items[0]['status']=='awaiting_analysis'
    assert appeals.summarize(items)['closed_appeals']==0


def test_new_order_same_phone_is_independent_and_confirmation_not_a_second_success():
    first=row(1);first['callback_promised']=True
    second=row(2,1); second.update(conversion_context_json=decision(),conversion_success=True)
    confirmation=row(3,2);confirmation.update(target=False,conversion_context_json=decision(action='existing_order_service'))
    another=row(4,3);another.update(conversion_context_json=decision(action='new_order'),conversion_success=True)
    items,_=build([first,second,confirmation,another])
    assert len(items)==2 and items[0]['call_ids']==[1,2,3]
    assert appeals.summarize(items)['converted_appeals']==2
    assert items[0]['closing_call_id']==2


def test_new_order_action_can_close_the_same_unfinished_request():
    first=row(1);first['callback_promised']=True
    second=row(2,1);second.update(conversion_context_json=decision(action='new_order'),conversion_success=True)
    items,_=build([first,second])
    assert len(items)==1 and items[0]['closing_call_id']==2


def test_same_number_new_question_twenty_days_later_is_a_new_appeal():
    first=row(1); first['callback_promised']=True
    followup=row(2,20); followup.update(conversion_context_json=decision(),conversion_success=True)
    new_question=row(3,20*24); new_question.update(conversion_success=True)
    items,_=build([first,followup,new_question],21*24)
    assert len(items)==2
    assert items[0]['call_ids']==[1,2] and items[0]['closing_call_id']==2
    assert items[1]['call_ids']==[3] and items[1]['closing_call_id']==3

    # Even with a 30-day window, a new order after the first was completed
    # remains independent if the AI identifies it as a new order.
    first['conversion_context_json']=json.dumps({'conversion_chain_days':30,'conversion_chain_calls':2})
    new_question['conversion_context_json']=decision(action='new_order')
    items,_=build([first,followup,new_question],21*24)
    assert len(items)==2 and items[1]['call_ids']==[3]


def test_do_not_guess_links_by_phone_or_missing_context():
    first=row(1);first['callback_promised']=True
    second=row(2,1);second['conversion_success']=True
    items,_=build([first,second]);assert len(items)==2
    second['conversion_context_json']=decision(source=999)
    items,_=build([second]);assert items[0]['status']=='context_missing'
    assert appeals.summarize(items)['closed_appeals']==0


def test_window_count_phone_and_future_bounds():
    first=row(1);first['callback_promised']=True
    second=row(2,1);second['conversion_context_json']=decision(action='pending')
    third=row(3,2);third.update(conversion_context_json=decision(),conversion_success=True)
    assert build([first,second,third])[0][0]['status']=='converted'
    first['conversion_context_json']=json.dumps({'conversion_chain_days':1,'conversion_chain_calls':1})
    assert build([first,second,third])[0][1]['status']=='context_missing'
    first['conversion_context_json']='{}';third['phone']='79990000000'
    assert build([first,third])[0][1]['status']=='context_missing'
    third['phone']=PHONE;third['started_at']=START+timedelta(hours=25)
    assert build([first,third])[0][1]['status']=='context_missing'
    assert len(build([first,third],12)[0])==1


def test_saved_window_survives_admin_setting_change():
    first=row(1);first.update(callback_promised=True,conversion_context_json=json.dumps({'conversion_chain_days':3,'conversion_chain_calls':2}))
    items,_=build([first],48)
    assert items[0]['status']=='pending' and not items[0]['legacy_window']


def test_source_period_and_direction_keep_followup_outside_selected_filters(db):
    add(db,1,callback_promised=True)
    add(db,2,20,operator_id=2,direction='outgoing',conversion_success=True,conversion_context_json=decision())
    user=SimpleNamespace(id=1,role='admin')
    data=appeals.response(db,user,dict(date_from='2026-12-19',date_to='2026-12-19',direction='incoming'),START+timedelta(days=2))
    assert data['totals']['total_appeals']==1 and data['totals']['appeal_conversion_rate']==100
    assert data['call_metrics']['conversion_rate']==0
    ops={x['operator_id']:x for x in data['operators']}
    assert ops[1]['converted_appeals']==1 and ops[1]['closed_by_operator']==0
    assert ops[2]['total_appeals']==0 and ops[2]['closed_by_operator']==1
    exported=appeals.response(db,user,dict(direction='incoming'),START+timedelta(days=2),cutoff_call_id=1)
    assert exported['totals']['appeal_conversion_rate']==100
    assert appeals.response(db,user,dict(date_from='2026-12-20',date_to='2026-12-20'),START+timedelta(days=2))['totals']['total_appeals']==0


def test_api_keeps_call_metric_and_renders_paginated_appeals(db):
    add(db,1,callback_promised=True)
    add(db,2,1,operator_id=2,direction='outgoing',conversion_success=True,conversion_context_json=decision())
    m.app.dependency_overrides[m.db]=lambda:db
    m.app.dependency_overrides[m.current_user]=lambda:SimpleNamespace(id=1,role='admin')
    client=TestClient(m.app)
    response=client.get('/api/conversion')
    assert response.status_code==200,response.text
    data=response.json()
    assert data['totals']['conversion_rate']==50
    assert data['appeals']['totals']['appeal_conversion_rate']==100
    assert data['appeals']['items'][0]['closing_call_id']==2
    call_only=client.get('/api/conversion?include_appeals=false').json()
    assert call_only['totals']==data['totals']
    assert 'appeals' not in call_only
    assert client.get('/api/conversion?appeal_state=wrong').status_code==422
    assert client.get('/api/conversion?appeal_state=pending').json()['appeals']['total']==0
    client.close()


def test_restricted_analyst_cannot_read_other_operator_context(db):
    add(db,1,callback_promised=True)
    add(db,2,1,operator_id=2,conversion_success=True,conversion_context_json=decision())
    user=SimpleNamespace(id=3,role='analyst',permissions_json=json.dumps({'operator_ids':[2]}))
    data=appeals.response(db,user,{},START+timedelta(days=2))
    assert data['totals']['incomplete_appeals']==1
    assert data['items'][0]['call_ids']==[2]
    assert data['items'][0]['closing_call_id'] is None
    assert all(x['operator_id']==2 for x in data['operators'])


def test_pagination_all_statuses_and_no_transcript_loading(db):
    for i in range(1,32):add(db,i,hours=i,phone=str(79990000000+i))
    m.app.dependency_overrides[m.db]=lambda:db
    m.app.dependency_overrides[m.current_user]=lambda:SimpleNamespace(id=1,role='admin')
    client=TestClient(m.app)
    data=client.get('/api/conversion?appeal_page=2').json()['appeals']
    assert data['total']==31 and len(data['items'])==6
    assert data['totals']['closed_appeals']==31
    assert 'transcript' not in json.dumps(data)
    client.close()


def test_chain_analysis_uses_original_window_after_settings_change(db):
    from test_conversion_chain import history
    add(db,1,callback_promised=True,conversion_context_json=json.dumps({'conversion_chain_days':3,'conversion_chain_calls':2}))
    followup=add(db,2,48)
    m.setset(db,'conversion_chain_days','1');db.commit()
    assert [c['call_id'] for c in history(db,followup)]==[1]
    source=db.get(m.Call,1)
    source.conversion_context_json=json.dumps({'conversion_chain_days':1,'conversion_chain_calls':1})
    m.setset(db,'conversion_chain_days','3');db.commit()
    assert history(db,followup)==[]


def test_export_contains_appeals_and_operator_attribution(tmp_path):
    from app.excel_exports import build_export_workbook
    from zipfile import ZipFile
    path=tmp_path/'appeals.xlsx'
    build_export_workbook(path,title='Конверсия',subtitle='Конверсия',filters=[],metrics=[('Конверсия обращений',100)],call_rows=[],
        appeal_rows=[dict(source_call_id=1,started_at=START,direction='incoming',source_operator='Начавший',call_ids=[1,2],status='converted',closing_call_id=2,closing_operator='Закрывший')],
        appeal_operator_rows=[dict(operator='Закрывший',total_appeals=0,converted_appeals=0,closed_appeals=0,pending_appeals=0,appeal_conversion_rate=None,closed_by_operator=1)])
    with ZipFile(path) as archive:
        workbook=archive.read('xl/workbook.xml').decode()
        assert 'Обращения' in workbook and 'Обращения по сотрудникам' in workbook
        xml=''.join(archive.read(name).decode() for name in archive.namelist() if name.startswith('xl/worksheets/'))
        assert 'Закрывший' in xml and 'Лично завершил успешно' in xml
