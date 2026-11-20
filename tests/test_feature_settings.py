import os
import unittest
from types import SimpleNamespace

os.environ['DATABASE_URL']='sqlite:////tmp/callmind_feature_settings_tests.sqlite3'
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app import main as m


class FeatureSettingsTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        m.Base.metadata.create_all(self.engine)
        self.s=Session(self.engine)
        self.admin=SimpleNamespace(id=1,name='Администратор',email='admin@test.local',role='admin')
        m.app.dependency_overrides[m.db]=lambda:self.s
        m.app.dependency_overrides[m.current_user]=lambda:self.admin
        self.client=TestClient(m.app)

    def tearDown(self):
        m.app.dependency_overrides.clear()
        self.client.close()
        self.s.close()
        self.engine.dispose()

    def test_partial_feature_save_does_not_require_company_fields(self):
        result=m.settings_save({'conversion_enabled':'0','tasks_enabled':'0','task_ai_creation_enabled':'0'},self.admin,self.s)
        self.assertTrue(result['ok'])
        self.assertFalse(m.conversion_enabled(self.s))
        self.assertFalse(m.tasks_enabled(self.s))
        self.assertFalse(m.task_ai_creation_enabled(self.s))

    def test_public_base_url_can_be_saved_and_is_returned(self):
        result=m.settings_save({'public_base_url':'https://client.callmind.ru/'},self.admin,self.s)
        self.assertTrue(result['ok'])
        self.assertEqual(m.public_base_url(self.s),'https://client.callmind.ru')
        self.assertEqual(m.settings(self.admin,self.s)['public_base_url'],'https://client.callmind.ru')

    def test_public_base_url_rejects_unsafe_or_nested_urls(self):
        for value in ('http://client.callmind.ru','https://user:secret@client.callmind.ru','https://client.callmind.ru/app','https://client.callmind.ru?x=1'):
            with self.subTest(value=value),self.assertRaises(m.HTTPException) as error:
                m.settings_save({'public_base_url':value},self.admin,self.s)
            self.assertEqual(error.exception.status_code,422)

    def test_disabled_sections_are_hidden_in_me_and_blocked_by_api(self):
        for key in ('conversion_enabled','tasks_enabled','historical_reports_enabled'):
            m.setset(self.s,key,'0')
        self.s.commit()
        features=m.me(self.admin,self.s)['features']
        self.assertFalse(features['conversion'])
        self.assertFalse(features['tasks'])
        self.assertFalse(features['historical_reports'])
        self.assertEqual(self.client.get('/api/conversion').status_code,404)
        self.assertEqual(self.client.get('/api/tasks').status_code,404)
        self.assertEqual(self.client.post('/api/reports/historical/quote',json={'date_from':'2026-11-01','date_to':'2026-11-02'}).status_code,404)

    def test_disabling_tasks_preserves_existing_rows(self):
        self.s.add(m.Operator(id=1,name='Оператор'))
        self.s.add(m.Task(id=1,phone='79990001122',phone_normalized='79990001122',operator_id=1,title='Связаться',status='active'))
        m.setset(self.s,'tasks_enabled','0')
        self.s.commit()
        self.assertEqual(self.s.query(m.Task).count(),1)
        m.setset(self.s,'tasks_enabled','1')
        self.s.commit()
        response=self.client.get('/api/tasks')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(len(response.json()),1)

    def test_historical_settings_toggle_and_price_share_one_save(self):
        response=self.client.post('/api/historical-report-settings',json={'enabled':False,'price_per_minute':'0.21'})
        self.assertEqual(response.status_code,200,response.text)
        self.assertFalse(response.json()['enabled'])
        self.assertEqual(response.json()['price_per_minute'],0.21)
        view=self.client.get('/api/historical-report-settings')
        self.assertEqual(view.status_code,200,view.text)
        self.assertFalse(view.json()['enabled'])


if __name__=='__main__':
    unittest.main()
