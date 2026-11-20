import os
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

os.environ['DATABASE_URL']='sqlite:////tmp/callmind_task_workflow_tests.sqlite3'
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app import main as m


class TaskWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        m.Base.metadata.create_all(self.engine)
        self.s=Session(self.engine)
        self.s.add(m.Operator(id=1,name='Оператор'))
        self.s.commit()
        m.app.dependency_overrides[m.db]=lambda:self.s
        m.app.dependency_overrides[m.current_user]=lambda:SimpleNamespace(id=1,name='Администратор',role='admin')
        self.client=TestClient(m.app)

    def tearDown(self):
        m.app.dependency_overrides.clear()
        self.client.close()
        self.s.close()
        self.engine.dispose()

    def ready_call(self,call_id,started_at,phone='79990001122',direction='incoming'):
        call=m.Call(id=call_id,external_id=f'call-{call_id}',operator_id=1,phone=phone,direction=direction,
                    started_at=started_at,duration=45,status='processed',analysis_progress=100,analysis_version=4,
                    transcript='Оператор и клиент содержательно обсудили вопрос и согласовали дальнейшие действия.')
        self.s.add(call);self.s.flush();return call

    def test_only_explicit_company_callback_is_actionable(self):
        transcript='Оператор: Я лично перезвоню вам завтра после десяти и сообщу результат.'
        valid={'needed':True,'responsible_party':'operator','kind':'personal_callback','explicit_commitment':True,
               'confidence':0.96,'evidence':'Я лично перезвоню вам завтра после десяти','reason':'Оператор обещал связаться'}
        self.assertTrue(m.actionable_callback(valid,transcript))
        self.assertFalse(m.actionable_callback({**valid,'responsible_party':'client'},transcript))
        requested={**valid,'evidence':'Клиент попросил оператора перезвонить','reason':'Оператор согласился перезвонить'}
        self.assertTrue(m.actionable_callback(requested,'Клиент попросил оператора перезвонить, оператор согласился перезвонить.'))
        routine={**valid,'evidence':'Мы позвоним вам за день перед записью','reason':'Подтвердить запись'}
        self.assertFalse(m.actionable_callback(routine,'Оператор: Мы позвоним вам за день перед записью.'))
        automated={**valid,'evidence':'Абонент недоступен, оставьте сообщение после сигнала','reason':'Перезвонить'}
        self.assertFalse(m.actionable_callback(automated,'Абонент недоступен, оставьте сообщение после сигнала.'))

    def test_verified_creation_deduplicates_active_task_for_phone(self):
        call=self.ready_call(1,datetime(2026,11,1,10))
        callback={'needed':True,'responsible_party':'operator','kind':'personal_callback','explicit_commitment':True,
                  'confidence':0.9,'evidence':'содержательно обсудили вопрос','reason':'Перезвонить клиенту'}
        first=m.create_verified_callback_task(self.s,call,callback)
        second=m.create_verified_callback_task(self.s,call,callback)
        self.s.commit()
        self.assertEqual(first.id,second.id)
        self.assertEqual(self.s.query(m.Task).count(),1)
        self.assertEqual(first.evidence,'содержательно обсудили вопрос')

    def test_existing_open_task_is_refreshed_with_latest_obligation_context(self):
        first_call=self.ready_call(1,datetime(2026,11,1,10))
        second_call=self.ready_call(2,datetime(2026,11,2,10))
        callback={'needed':True,'responsible_party':'operator','kind':'personal_callback','explicit_commitment':True,
                  'confidence':0.9,'evidence':'содержательно обсудили вопрос','reason':'Сообщить новый результат'}
        task=m.create_verified_callback_task(self.s,first_call,callback)
        task.status='cancel_requested';task.analyst_comment='Старый запрос отмены';self.s.flush()
        refreshed=m.create_verified_callback_task(self.s,second_call,{**callback,'due_at':'2026-11-03T12:00:00'})
        self.s.commit()
        self.assertEqual(task.id,refreshed.id)
        self.assertEqual(task.status,'active')
        self.assertEqual(task.analyst_comment,'')
        self.assertEqual(task.call_id,second_call.id)
        self.assertEqual(task.description,'Сообщить новый результат')
        self.assertIsNone(task.due_at)
        history=self.s.query(m.TaskStatusHistory).filter_by(task_id=task.id,source='duplicate_updated').all()
        self.assertTrue(history)

    def test_later_incoming_conversation_completes_task_but_short_call_does_not(self):
        source=self.ready_call(1,datetime(2026,11,1,10),direction='outgoing')
        task=m.Task(call_id=source.id,phone=source.phone,phone_normalized=source.phone,operator_id=1,
                    title='Перезвонить',status='active',created_at=source.started_at)
        self.s.add(task);self.s.flush()
        short=self.ready_call(2,datetime(2026,11,1,11));short.duration=9
        self.assertEqual(m.complete_callback_tasks(self.s,short),0)
        self.assertEqual(task.status,'active')
        incoming=self.ready_call(3,datetime(2026,11,1,12),direction='incoming')
        self.assertEqual(m.complete_callback_tasks(self.s,incoming),1)
        self.s.commit()
        self.assertEqual(task.status,'done')
        self.assertEqual(task.completed_by_call_id,incoming.id)
        self.assertEqual(task.closure_reason,'contact_occurred')
        self.assertEqual(task.completion_source,'system_call')

    def test_analyst_completion_closes_immediately_with_audit(self):
        source=self.ready_call(1,datetime(2026,11,1,10))
        task=m.Task(call_id=source.id,phone=source.phone,phone_normalized=source.phone,operator_id=1,
                    title='Перезвонить',status='active')
        self.s.add(task);self.s.commit()
        permissions={'operator_ids':[1],'sections':{key:True for key in m.ANALYST_SECTION_KEYS},'manage_tasks':True}
        analyst=SimpleNamespace(id=20,name='Аналитик',role='analyst',permissions_json=m.json.dumps(permissions))
        m.app.dependency_overrides[m.current_user]=lambda:analyst
        response=self.client.patch(f'/api/tasks/{task.id}',json={'status':'done'})
        self.assertEqual(response.status_code,200,response.text)
        self.s.refresh(task);self.assertEqual(task.status,'done')
        self.assertEqual(task.closure_reason,'analyst_completed')
        self.assertEqual(task.completion_source,'analyst_completed')
        self.assertEqual(self.client.delete(f'/api/tasks/{task.id}').status_code,403)
        history=self.client.get(f'/api/tasks/{task.id}/history').json()
        self.assertEqual(history[0]['source'],'analyst_completed')

    def test_analyst_cancellation_still_requires_manager_review(self):
        task=m.Task(phone='79990001122',phone_normalized='79990001122',operator_id=1,title='Перезвонить',status='active')
        self.s.add(task);self.s.commit()
        permissions={'operator_ids':[1],'sections':{key:True for key in m.ANALYST_SECTION_KEYS},'manage_tasks':True}
        analyst=SimpleNamespace(id=20,name='Аналитик',role='analyst',permissions_json=m.json.dumps(permissions))
        m.app.dependency_overrides[m.current_user]=lambda:analyst
        self.assertEqual(self.client.patch(f'/api/tasks/{task.id}',json={'status':'cancelled'}).status_code,422)
        response=self.client.patch(f'/api/tasks/{task.id}',json={'status':'cancelled','comment':'Клиент отказался'})
        self.assertEqual(response.status_code,200,response.text)
        self.s.refresh(task);self.assertEqual(task.status,'cancel_requested')
        supervisor=SimpleNamespace(id=21,name='Руководитель',role='supervisor')
        m.app.dependency_overrides[m.current_user]=lambda:supervisor
        response=self.client.patch(f'/api/tasks/{task.id}',json={'status':'cancelled','comment':'Подтверждено'})
        self.assertEqual(response.status_code,200,response.text)
        self.s.refresh(task)
        self.assertEqual(task.status,'cancelled')
        self.assertEqual(task.closure_reason,'cancelled')
        self.assertEqual(task.confirmed_by_user_id,21)

    def test_analyst_cannot_reopen_final_task_through_bulk_action(self):
        task=m.Task(phone='79990001122',phone_normalized='79990001122',operator_id=1,
                    title='Завершённая',status='done')
        self.s.add(task);self.s.commit()
        permissions={'operator_ids':[1],'sections':{key:True for key in m.ANALYST_SECTION_KEYS},'manage_tasks':True}
        analyst=SimpleNamespace(id=20,name='Аналитик',role='analyst',permissions_json=m.json.dumps(permissions))
        m.app.dependency_overrides[m.current_user]=lambda:analyst
        response=self.client.patch('/api/tasks/bulk',json={'ids':[task.id],'status':'active'})
        self.assertEqual(response.status_code,403,response.text)
        self.s.refresh(task);self.assertEqual(task.status,'done')

    def test_task_api_returns_source_conversation_date(self):
        source=self.ready_call(1,datetime(2026,11,1,10))
        self.s.add(m.Task(call_id=source.id,phone=source.phone,phone_normalized=source.phone,
                          operator_id=1,title='Перезвонить',status='active'))
        self.s.commit()
        with patch.object(m,'check_due_tasks'):
            data=self.client.get('/api/tasks?page=1&page_size=25').json()
        self.assertEqual(data['items'][0]['call_started_at'],'2026-11-01T13:00:00')

    def test_new_task_ignores_legacy_due_date(self):
        response=self.client.post('/api/tasks',json={
            'title':'Связаться с клиентом','phone':'79990001122','operator_id':1,'due_at':'not-a-date'
        })
        self.assertEqual(response.status_code,200,response.text)
        task=self.s.get(m.Task,response.json()['id'])
        self.assertEqual(task.status,'active')
        self.assertIsNone(task.due_at)

    def test_manual_task_can_derive_context_and_deduplicates(self):
        call=self.ready_call(1,datetime(2026,11,1,10),phone='89990001122')
        self.s.commit()
        first=self.client.post('/api/tasks',json={'call_id':call.id,'description':'Сообщить результат'})
        self.assertEqual(first.status_code,200,first.text)
        second=self.client.post('/api/tasks',json={'phone':'79990001122','operator_id':1,'description':'Уточнить результат'})
        self.assertEqual(second.status_code,200,second.text)
        self.assertEqual(first.json()['id'],second.json()['id'])
        self.assertTrue(second.json()['existing'])
        task=self.s.get(m.Task,first.json()['id'])
        self.assertEqual(task.phone_normalized,'79990001122')
        self.assertEqual(task.operator_id,1)
        self.assertEqual(task.description,'Уточнить результат')

    def test_reopening_clears_stale_completion_proof(self):
        task=m.Task(phone='79990001122',phone_normalized='79990001122',operator_id=1,title='Закрытая',status='done',
                    completed_at=datetime(2026,11,1,12),completed_by_call_id=None,completion_source='supervisor_confirmed',
                    closure_reason='manager_completed',confirmed_by_user_id=21,confirmed_at=datetime(2026,11,1,12),analyst_comment='Старый комментарий')
        self.s.add(task);self.s.commit()
        response=self.client.patch(f'/api/tasks/{task.id}',json={'status':'active'})
        self.assertEqual(response.status_code,200,response.text)
        self.s.refresh(task)
        self.assertEqual(task.status,'active')
        self.assertIsNone(task.completed_at)
        self.assertEqual(task.completion_source,'')
        self.assertEqual(task.closure_reason,'')
        self.assertIsNone(task.confirmed_by_user_id)
        self.assertIsNone(task.confirmed_at)
        self.assertEqual(task.analyst_comment,'')

    def test_only_admin_can_physically_delete_task(self):
        task=m.Task(phone='79990001122',phone_normalized='79990001122',operator_id=1,title='Удаление',status='active')
        self.s.add(task);self.s.commit()
        supervisor=SimpleNamespace(id=21,name='Руководитель',role='supervisor')
        m.app.dependency_overrides[m.current_user]=lambda:supervisor
        self.assertEqual(self.client.delete(f'/api/tasks/{task.id}').status_code,403)
        self.assertIsNotNone(self.s.get(m.Task,task.id))

    def test_task_groups_counts_age_and_phone_canonicalization(self):
        now=datetime.utcnow()
        self.s.add_all([
            m.Task(phone='89990001122',phone_normalized='79990001122',operator_id=1,title='Открытая',status='active',created_at=now-timedelta(days=2)),
            m.Task(phone='79990002233',phone_normalized='79990002233',operator_id=1,title='Проверка',status='cancel_requested',created_at=now-timedelta(days=4)),
            m.Task(phone='79990003344',phone_normalized='79990003344',operator_id=1,title='Закрытая',status='done',created_at=now-timedelta(days=8)),
        ])
        self.s.commit()
        response=self.client.get('/api/tasks?page=1&page_size=25&view=active&age=1_3')
        self.assertEqual(response.status_code,200,response.text)
        data=response.json()
        self.assertEqual(data['total'],1)
        self.assertEqual(data['items'][0]['state'],'action')
        self.assertGreaterEqual(data['items'][0]['age_seconds'],86400)
        self.assertEqual(data['view_counts'],{'active':1,'review':0,'closed':0})
        self.assertEqual(m.clean_phone('8 (999) 000-11-22'),'79990001122')

    def test_legacy_due_filters_are_accepted_but_ignored(self):
        task=m.Task(phone='79990001122',phone_normalized='79990001122',operator_id=1,title='Без срока',
                    status='active',due_at=datetime(2026,11,20,12))
        self.s.add(task);self.s.commit()
        response=self.client.get('/api/tasks?view=active&page=1&page_size=25&date_from=bad&date_to=bad&overdue=true')
        self.assertEqual(response.status_code,200,response.text)
        data=response.json()
        self.assertEqual(data['total'],1)
        self.assertIsNone(data['items'][0]['due_at'])
        self.assertFalse(data['items'][0]['overdue'])

    def test_updating_task_preserves_legacy_due_date_without_accepting_a_new_one(self):
        task=m.Task(phone='79990001122',phone_normalized='79990001122',operator_id=1,title='Со сроком',
                    status='active',due_at=datetime(2026,11,20,12))
        self.s.add(task);self.s.commit()
        response=self.client.patch(f'/api/tasks/{task.id}',json={'title':'Обновлённая','due_at':'2026-12-01T12:00:00'})
        self.assertEqual(response.status_code,200,response.text)
        self.s.refresh(task)
        self.assertEqual(task.title,'Обновлённая')
        self.assertEqual(task.due_at,datetime(2026,11,20,12))

    def test_task_views_sort_newest_first_and_closed_by_last_update(self):
        base=datetime(2026,11,1,10)
        rows=[
            m.Task(phone='79990000001',phone_normalized='79990000001',operator_id=1,title='Активная старая',status='active',created_at=base,updated_at=base),
            m.Task(phone='79990000002',phone_normalized='79990000002',operator_id=1,title='Активная новая',status='active',created_at=base+timedelta(hours=2),updated_at=base+timedelta(hours=2)),
            m.Task(phone='79990000003',phone_normalized='79990000003',operator_id=1,title='Проверка старая',status='cancel_requested',created_at=base,updated_at=base),
            m.Task(phone='79990000004',phone_normalized='79990000004',operator_id=1,title='Проверка новая',status='cancel_requested',created_at=base+timedelta(hours=2),updated_at=base+timedelta(hours=2)),
            m.Task(phone='79990000005',phone_normalized='79990000005',operator_id=1,title='Закрытая недавно изменена',status='done',created_at=base,updated_at=base+timedelta(hours=3)),
            m.Task(phone='79990000006',phone_normalized='79990000006',operator_id=1,title='Закрытая давно изменена',status='done',created_at=base+timedelta(hours=4),updated_at=base+timedelta(hours=1)),
        ]
        self.s.add_all(rows);self.s.commit()
        active=self.client.get('/api/tasks?view=active').json()
        review=self.client.get('/api/tasks?view=review').json()
        closed=self.client.get('/api/tasks?view=closed').json()
        self.assertEqual([row['id'] for row in active],[rows[1].id,rows[0].id])
        self.assertEqual([row['id'] for row in review],[rows[3].id,rows[2].id])
        self.assertEqual([row['id'] for row in closed],[rows[4].id,rows[5].id])

    def test_client_page_keeps_notes_saved_with_legacy_russian_prefix(self):
        self.s.add(m.ClientNote(phone='89990001122',note='Старая заметка'))
        self.s.commit()
        response=self.client.get('/api/clients/79990001122')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual([row['note'] for row in response.json()['notes']],['Старая заметка'])

    def test_call_card_returns_only_task_created_by_ai_for_that_call(self):
        first=self.ready_call(101,datetime(2026,11,1,10))
        second=self.ready_call(102,datetime(2026,11,2,10))
        callback={'needed':True,'responsible_party':'operator','kind':'personal_callback','explicit_commitment':True,
                  'confidence':0.95,'evidence':'согласовали дальнейшие действия','reason':'Сообщить результат клиенту'}
        task=m.create_verified_callback_task(self.s,first,callback)
        m.create_verified_callback_task(self.s,second,{**callback,'reason':'Сообщить обновлённый результат'})
        self.s.commit()
        origin=self.client.get('/api/calls/101/auto-task')
        self.assertEqual(origin.status_code,200,origin.text)
        self.assertEqual(origin.json()['id'],task.id)
        self.assertEqual(origin.json()['origin_call_id'],101)
        self.assertEqual(origin.json()['call_id'],102)
        self.assertTrue(origin.json()['auto_created'])
        not_created_here=self.client.get('/api/calls/102/auto-task')
        self.assertEqual(not_created_here.status_code,200,not_created_here.text)
        self.assertIsNone(not_created_here.json())


if __name__=='__main__':
    unittest.main()
