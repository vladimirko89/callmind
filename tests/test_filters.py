import os
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

os.environ['DATABASE_URL'] = 'sqlite:////tmp/callmind_filter_tests.sqlite3'
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app import main as m
from app.modules.analytics import service as analytics


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        m.Base.metadata.create_all(self.engine)
        self.s = Session(self.engine)
        self.s.add_all([m.Operator(id=1, name='Анна', custom_score=2), m.Operator(id=2, name='Борис')])
        self.s.add_all([
            m.Call(id=1, external_id='one', operator_id=1, started_at=datetime(2026,9,20,12), duration=120, target=True, quality_eligible=True, custom_score=9, upsell_offered=True, upsell_success=True, conversion_success=True, status='processed', analysis_progress=100, analysis_version=4),
            m.Call(id=2, external_id='two', operator_id=1, started_at=datetime(2026,9,21,12), duration=40, target=False, quality_eligible=False, upsell_offered=False, upsell_success=False, status='processed', analysis_progress=100, analysis_version=4),
            m.Call(id=3, external_id='three', operator_id=2, started_at=datetime(2026,9,20,12), target=True, upsell_offered=True, upsell_success=False, status='processed', analysis_progress=100, analysis_version=4),
        ])
        self.s.add(m.Trigger(id=1,name='Тест',description='Тест'))
        for i in range(1,24):
            self.s.add(m.Notification(id=i,call_id=1,trigger_id=1,title='Событие',body='Тест',created_at=datetime(2026,9,21),read=False))
        self.s.add(m.Notification(id=24,call_id=3,title='Другое',body='Тест',read=True))
        self.s.add_all([
            m.Task(id=1, operator_id=1, title='Просроченная', due_at=datetime(2020,1,1), auto_created=True),
            m.Task(id=2, operator_id=1, title='Без срока', due_at=None, auto_created=False),
            m.Task(id=3, operator_id=2, title='Готово', due_at=datetime(2020,1,1), status='done', auto_created=False),
        ])
        self.s.commit()
        m.app.dependency_overrides[m.db] = lambda: self.s
        m.app.dependency_overrides[m.current_user] = lambda: SimpleNamespace(id=1,role='admin')
        # These tests exercise filter composition, not the product's rolling
        # 30-day default window.
        self.period_patcher=patch.object(m,'default_analytics_period',side_effect=lambda date_from='',date_to='':(date_from,date_to))
        self.period_patcher.start()
        self.analytics_period_patcher=patch.object(analytics,'default_analytics_period',m.default_analytics_period)
        self.analytics_period_patcher.start()
        self.operator_period_patcher=patch.object(m.operators_service,'dependencies',replace(
            m.operators_service.dependencies,default_analytics_period=m.default_analytics_period))
        self.operator_period_patcher.start()
        # No lifespan context: tests must not start polling or AI workers.
        self.client = TestClient(m.app)

    def tearDown(self):
        self.analytics_period_patcher.stop()
        self.operator_period_patcher.stop()
        self.period_patcher.stop()
        m.app.dependency_overrides.clear()
        self.client.close()
        self.s.close()
        self.engine.dispose()

    def get(self,path):
        r=self.client.get(path)
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def test_employee_filters_match_metrics(self):
        for query,expected in [('','2'),('&upsell_offered=true','1'),('&upsell_success=false','1'),('&target=false','1'),('&date_from=2026-09-21','1'),('&min_duration=100','1'),('&target=false&upsell_success=true','0')]:
            calls=self.get('/api/calls?page=1&operator=1'+query)
            employee=self.get('/api/operators/1?'+query.lstrip('&'))
            self.assertEqual(calls['total'],int(expected))
            self.assertEqual(employee['count'],calls['total'])
            self.assertNotIn('best',employee)
            self.assertNotIn('worst',employee)
        self.assertTrue(self.get('/api/calls?page=1&operator=1&upsell_success=true')['items'][0]['upsell_offered'])

    def test_employee_respects_selected_group(self):
        self.s.add(m.MangoGroup(id=1,mango_id='group',name='Группа'))
        self.s.add(m.OperatorGroup(operator_id=2,group_id=1))
        self.s.commit()
        self.assertEqual(self.get('/api/operators/1?group_id=1')['count'],0)

    def test_dashboard_filtered_score(self):
        data=self.get('/api/dashboard?operator=1&date_to=2026-09-20&upsell_success=true')
        self.assertEqual(data['total'],1)
        self.assertEqual(data['operators'][0]['custom_score'],9)

    def test_conversion_rate_uses_all_target_calls_everywhere(self):
        self.s.add_all([
            m.Call(id=4, external_id='target-incomplete', operator_id=1, direction='incoming', target=True, quality_eligible=False, conversion_success=False, status='processed', analysis_progress=100, analysis_version=4),
            m.Call(id=5, external_id='non-target-converted', operator_id=1, direction='incoming', target=False, quality_eligible=False, conversion_success=True, status='processed', analysis_progress=100, analysis_version=4),
            m.Call(id=6, external_id='outgoing-converted', operator_id=1, direction='outgoing', target=True, quality_eligible=True, conversion_success=True, status='processed', analysis_progress=100, analysis_version=4),
        ])
        self.s.commit()
        dashboard=self.get('/api/dashboard?operator=1')
        employee=self.get('/api/operators/1')
        conversion=self.get('/api/conversion?operator=1&direction=incoming')
        self.assertEqual(dashboard['operators'][0]['conversion_rate'],66.7)
        self.assertEqual(employee['conversion_rate'],66.7)
        self.assertEqual(self.get('/api/conversion?operator=1')['totals']['conversion_rate'],66.7)
        self.assertEqual(conversion['rows'][0]['conversion_rate'],50.0)
        self.assertEqual(conversion['totals']['converted_calls'],1)

    def test_conversion_combined_filters(self):
        data=self.get('/api/conversion?operator=1&target=true&upsell_offered=true&upsell_success=true')
        self.assertEqual(data['totals']['total_calls'],1)
        self.assertEqual(data['totals']['converted_calls'],1)
        self.assertEqual(self.get('/api/conversion?operator=1&target=false&upsell_success=true')['totals']['total_calls'],0)

    def test_notification_pages_are_stable_and_complete(self):
        ids=[]
        for page in range(1,4):
            data=self.get(f'/api/notifications?page={page}&page_size=10&operator=1&read=false&trigger_id=1')
            self.assertEqual(data['total'],23)
            ids.extend(x['id'] for x in data['items'])
        self.assertEqual(ids,list(range(23,0,-1)))
        self.assertEqual(self.get('/api/notifications?page=99&operator=1')['page'],3)

    def test_notifications_date_search_and_empty(self):
        data=self.get('/api/notifications?page=1&operator=2&read=false')
        self.assertEqual(data['items'],[])
        self.assertEqual(data['pages'],1)
        self.assertEqual(self.get('/api/notifications?page=1&date_from=2026-09-21&date_to=2026-09-21&q=Событие')['total'],23)
        self.assertEqual(self.get('/api/notifications?page=1&read=true')['total'],0)

    def test_overdue_tasks_do_not_create_notifications(self):
        before=self.s.query(m.Notification).count()
        self.assertEqual(m.check_due_tasks(self.s),0)
        self.assertEqual(self.s.query(m.Notification).count(),before)

    def test_startup_callback_backfill_completes_matching_task(self):
        task=self.s.get(m.Task,1); task.phone='79990001122'; task.created_at=datetime(2026,9,19)
        call=self.s.get(m.Call,1); call.phone='79990001122'; call.direction='incoming'; call.started_at=datetime(2026,9,20)
        call.status='processed'; call.analysis_progress=100; call.analysis_version=4; call.duration=60
        call.transcript='Оператор и клиент обсудили вопрос и успешно договорились о дальнейших действиях.'
        self.s.commit()
        stats=m.complete_callback_tasks_backfill(self.s)
        self.assertEqual(stats['completed'],1)
        self.assertEqual(task.status,'done')

    def test_task_filters_and_ignored_legacy_deadline_params(self):
        with patch.object(m,'check_due_tasks'):
            self.assertEqual([x['id'] for x in self.get('/api/tasks?operator=1&overdue=true&auto_created=true')],[1])
            self.assertEqual({x['id'] for x in self.get('/api/tasks?overdue=false')},{1,2,3})
            self.assertEqual({x['id'] for x in self.get('/api/tasks?status=active')},{1,2})
            self.assertEqual({x['id'] for x in self.get('/api/tasks?status=planned')},{1,2})
            self.assertEqual([x['id'] for x in self.get('/api/tasks?status=done&auto_created=false')],[3])
            self.assertEqual({x['id'] for x in self.get('/api/tasks?date_from=2027-01-01')},{1,2,3})

    def test_task_pagination_and_bulk_actions(self):
        with patch.object(m,'check_due_tasks'):
            first=self.get('/api/tasks?page=1&page_size=2')
            self.assertEqual(first['total'],3)
            self.assertEqual(first['pages'],2)
            self.assertEqual(len(first['items']),2)
        r=self.client.patch('/api/tasks/bulk',json={'ids':[1,2],'status':'active'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['updated'],2)
        self.assertEqual({self.s.get(m.Task,1).status,self.s.get(m.Task,2).status},{'active'})
        r=self.client.request('DELETE','/api/tasks/bulk',json={'ids':[1,2]})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['deleted'],2)
        self.assertEqual(self.s.query(m.Task).count(),1)

    def test_invalid_date_returns_validation_error(self):
        for path in ['/api/operators/1','/api/calls','/api/dashboard','/api/conversion','/api/notifications']:
            self.assertEqual(self.client.get(path+'?date_from=bad').status_code,422)

    def test_report_chart_filters_open_matching_calls(self):
        ready=m.Call(id=7,external_id='ready-negative',operator_id=1,status='processed',analysis_progress=100,
                     analysis_version=4,transcript='Недовольный клиент',emotion_score=-3,topic='Жалоба / претензия')
        self.s.add(ready)
        self.s.add(m.Task(id=10,call_id=7,operator_id=1,title='Перезвонить',status='active'))
        self.s.commit()
        self.assertEqual([x['id'] for x in self.get('/api/calls?emotion=negative')],[7])
        self.assertEqual([x['id'] for x in self.get('/api/calls?task_status=active')],[7])
        self.assertEqual(self.client.get('/api/calls?task_status=unknown').status_code,422)

    def test_report_call_table_is_paginated_and_has_table_fields(self):
        report=m.Report(id=2,name='Проверка',description='Условие')
        self.s.add(report)
        for call_id in (1,2):
            call=self.s.get(m.Call,call_id)
            call.status='processed'; call.analysis_progress=100; call.transcript='Текст разговора'
        self.s.add_all([m.ReportCall(report_id=2,call_id=1,reason='Причина 1'),m.ReportCall(report_id=2,call_id=2,reason='Причина 2')])
        self.s.commit()
        first=self.get('/api/reports/2/calls?page=1&page_size=1')
        self.assertEqual(first['total'],2)
        self.assertEqual(first['pages'],2)
        self.assertEqual(len(first['items']),1)
        self.assertIn('operator',first['items'][0])
        self.assertIn('direction',first['items'][0])
        self.assertIn('duration',first['items'][0])

    def test_analyst_can_open_call_without_reports_or_favorites(self):
        report=m.Report(id=8,name='Скрытый отчёт',description='Тест')
        self.s.add(report)
        self.s.add(m.ReportCall(report_id=8,call_id=1,reason='Тест'))
        self.s.commit()
        permissions={
            'operator_ids':[1],
            'sections':{k:k=='calls' for k in m.ANALYST_SECTION_KEYS},
            'listen_audio':True,
            'manage_tasks':False,
            'manage_favorites':True,
        }
        analyst=SimpleNamespace(id=30,role='analyst',permissions_json=m.json.dumps(permissions))
        m.app.dependency_overrides[m.current_user]=lambda: analyst
        response=self.client.get('/api/calls/1')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['reports'],[])
        denied=self.client.patch('/api/calls/1',json={'favorite':True})
        self.assertEqual(denied.status_code,403,denied.text)

    def test_only_admin_can_change_user_role(self):
        admin=m.User(id=10,email='admin@test.local',name='Админ',role='admin',password_hash='x')
        supervisor=m.User(id=11,email='supervisor@test.local',name='Руководитель',role='supervisor',password_hash='x')
        analyst=m.User(id=12,email='analyst@test.local',name='Аналитик',role='analyst',password_hash='x')
        self.s.add_all([admin,supervisor,analyst]);self.s.commit()
        m.app.dependency_overrides[m.current_user]=lambda: SimpleNamespace(id=11,role='supervisor')
        denied=self.client.patch('/api/users/12',json={'role':'admin'})
        self.assertEqual(denied.status_code,403,denied.text)
        self.s.refresh(analyst);self.assertEqual(analyst.role,'analyst')
        m.app.dependency_overrides[m.current_user]=lambda: SimpleNamespace(id=10,role='admin')
        changed=self.client.patch('/api/users/12',json={'role':'supervisor'})
        self.assertEqual(changed.status_code,200,changed.text)
        self.s.refresh(analyst);self.assertEqual(analyst.role,'supervisor')

    def test_role_change_validation_and_admin_safeguards(self):
        admin=m.User(id=20,email='only-admin@test.local',name='Админ',role='admin',password_hash='x')
        analyst=m.User(id=21,email='other@test.local',name='Другой',role='analyst',password_hash='x')
        self.s.add_all([admin,analyst]);self.s.commit()
        m.app.dependency_overrides[m.current_user]=lambda: SimpleNamespace(id=20,role='admin')
        self.assertEqual(self.client.patch('/api/users/21',json={'role':'owner'}).status_code,422)
        self.assertEqual(self.client.patch('/api/users/20',json={'role':'analyst'}).status_code,400)


if __name__=='__main__': unittest.main()
