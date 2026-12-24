import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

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

    def test_application_version_is_semver_and_returned_by_me(self):
        self.assertRegex(m.APP_VERSION,r'^v\d+\.\d+\.\d+$')
        response=self.client.get('/api/me')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['app_version'],m.APP_VERSION)
        template=(m.BASE/'app'/'templates'/'index.html').read_text(encoding='utf-8')
        self.assertIn('id="appVersion"',template)

    def test_application_version_accepts_build_argument_without_v(self):
        with patch.dict(os.environ,{'APP_VERSION':'3.5.2'}):
            self.assertEqual(m._load_app_version(),'v3.5.2')
        with patch.dict(os.environ,{'APP_VERSION':'v3.5.2'}):
            self.assertEqual(m._load_app_version(),'v3.5.2')
        with patch.dict(os.environ,{'APP_VERSION':'invalid'}):
            self.assertEqual(m._load_app_version(),(m.BASE/'VERSION').read_text(encoding='utf-8').strip())

    def test_public_base_url_rejects_unsafe_or_nested_urls(self):
        for value in ('http://client.callmind.ru','https://user:secret@client.callmind.ru','https://client.callmind.ru/app','https://client.callmind.ru?x=1'):
            with self.subTest(value=value),self.assertRaises(m.HTTPException) as error:
                m.settings_save({'public_base_url':value},self.admin,self.s)
            self.assertEqual(error.exception.status_code,422)

    def test_provider_requisites_are_visible_only_to_admin(self):
        payload={
            'invoice_provider_name':'ООО «Поставщик»','invoice_provider_short_name':'Петров П.П.',
            'invoice_provider_legal_address':'г. Москва','invoice_provider_inn':'7701234567',
            'invoice_provider_kpp':'770101001','invoice_provider_ogrn':'1237700123456',
            'invoice_provider_settlement_account':'40702810900000000001',
            'invoice_provider_bank_name':'ПАО «Банк»','invoice_provider_correspondent_account':'30101810400000000001',
            'invoice_provider_bik':'044525001',
        }
        m.settings_save(payload,self.admin,self.s)
        admin_view=m.settings(self.admin,self.s)
        self.assertEqual(admin_view['invoice_provider_name'],'ООО «Поставщик»')
        self.assertTrue(admin_view['invoice_provider_requisites_complete'])
        supervisor=SimpleNamespace(id=2,name='Руководитель',email='boss@test.local',role='supervisor')
        supervisor_view=m.settings(supervisor,self.s)
        self.assertNotIn('invoice_provider_name',supervisor_view)
        self.assertNotIn('invoice_provider_requisites_complete',supervisor_view)

    def test_provider_requisites_validate_numeric_fields(self):
        with self.assertRaises(m.HTTPException) as error:
            m.settings_save({'invoice_provider_bik':'123'},self.admin,self.s)
        self.assertEqual(error.exception.status_code,422)
        self.assertIn('БИК поставщика',error.exception.detail)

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
        response=self.client.post('/api/historical-report-settings',json={'enabled':False,'price_per_minute':'0.21','extra_report_price_per_minute':'0.07','reports_limit':7})
        self.assertEqual(response.status_code,200,response.text)
        self.assertFalse(response.json()['enabled'])
        self.assertEqual(response.json()['price_per_minute'],0.21)
        self.assertEqual(response.json()['extra_report_price_per_minute'],0.07)
        self.assertEqual(response.json()['reports_limit'],7)
        view=self.client.get('/api/historical-report-settings')
        self.assertEqual(view.status_code,200,view.text)
        self.assertFalse(view.json()['enabled'])
        self.assertEqual(view.json()['reports_limit'],7)
        self.assertEqual(view.json()['extra_report_price_per_minute'],0.07)

    def test_report_at_limit_requires_paid_consent_and_deletion_frees_included_slot(self):
        self.assertEqual(m.reports_limit(self.s),5)
        m.setset(self.s,'reports_limit','2')
        self.s.add_all([
            m.Report(name='Обычный',description='Условие',system=False,report_type='live'),
            m.Report(name='Исторический',description='Условие',system=False,report_type='historical'),
        ])
        self.s.commit()
        blocked=self.client.post('/api/reports',json={'name':'Лишний','description':'Условие'})
        self.assertEqual(blocked.status_code,422,blocked.text)
        self.assertIn('платного дополнительного отчёта',blocked.json()['detail'].lower())
        historical=self.s.query(m.Report).filter(m.Report.report_type=='historical').one()
        deleted=self.client.delete(f'/api/reports/{historical.id}')
        self.assertEqual(deleted.status_code,200,deleted.text)
        created=self.client.post('/api/reports',json={'name':'Новый','description':'Условие'})
        self.assertEqual(created.status_code,200,created.text)
        self.assertEqual(m.reports_count(self.s),2)

    def test_report_limit_validation_and_ui_labels(self):
        for value in (0,1001,'не число'):
            response=self.client.post('/api/historical-report-settings',json={'reports_limit':value})
            self.assertEqual(response.status_code,422,response.text)
        static=m.BASE/'app'/'static'
        research=(static/'research.js').read_text(encoding='utf-8')
        settings_pages=(static/'settings-pages.js').read_text(encoding='utf-8')
        self.assertNotIn("['tasks'].forEach",research)
        self.assertNotIn("['analytics','tasks']",research)
        self.assertIn("{key:'historical',title:'Отчёты'",settings_pages)
        self.assertIn('id="reports_limit"',settings_pages)
        self.assertIn('class="reports-limit-setting',settings_pages)
        self.assertIn('id="extra_report_price_per_minute"',settings_pages)
        self.assertIn('Дополнительный отчёт сверх лимита',settings_pages)
        self.assertIn('</div><div class="settings-feature-card">',settings_pages)

    def test_trigger_limit_defaults_to_five_and_blocks_creation(self):
        main_source=(m.BASE/'app'/'main.py').read_text(encoding='utf-8')
        self.assertNotIn("@app.get('/api/triggers')",main_source)
        trigger_routes=[route for route in m.app.routes if route.path.startswith('/api/triggers')]
        self.assertEqual(len(trigger_routes),5)
        self.assertTrue(all(route.endpoint.__module__=='app.modules.notifications.trigger_api' for route in trigger_routes))
        self.assertEqual(m.triggers_limit(self.s),5)
        self.s.add_all([m.Trigger(name=f'Триггер {index}',description='Условие') for index in range(5)])
        self.s.commit()
        blocked=self.client.post('/api/triggers',json={'name':'Лишний','description':'Условие'})
        self.assertEqual(blocked.status_code,409,blocked.text)
        self.assertEqual(blocked.json()['detail'],'достигнут лимит создания триггеров - обратитесь к администратору системы')
        self.s.delete(self.s.query(m.Trigger).first());self.s.commit()
        with patch.object(m.asyncio,'create_task',side_effect=lambda coroutine:coroutine.close()):
            created=self.client.post('/api/triggers',json={'name':'Новый','description':'Условие'})
        self.assertEqual(created.status_code,200,created.text)
        self.assertEqual(m.triggers_count(self.s),5)

    def test_trigger_limit_setting_is_admin_only_and_validated(self):
        saved=self.client.post('/api/telegram/trigger-limit',json={'trigger_limit':7})
        self.assertEqual(saved.status_code,200,saved.text)
        self.assertEqual(saved.json()['trigger_limit'],7)
        self.assertEqual(m.triggers_limit(self.s),7)
        for value in (0,1001,'не число'):
            response=self.client.post('/api/telegram/trigger-limit',json={'trigger_limit':value})
            self.assertEqual(response.status_code,422,response.text)
        supervisor=SimpleNamespace(id=2,name='Руководитель',email='boss@test.local',role='supervisor')
        m.app.dependency_overrides[m.current_user]=lambda:supervisor
        forbidden=self.client.post('/api/telegram/trigger-limit',json={'trigger_limit':8})
        self.assertEqual(forbidden.status_code,403,forbidden.text)

    def test_telegram_limit_and_history_ui_labels(self):
        static=m.BASE/'app'/'static'
        settings_pages=(static/'settings-pages.js').read_text(encoding='utf-8')
        telegram=(static/'telegram.js').read_text(encoding='utf-8')
        research=(static/'research.js').read_text(encoding='utf-8')
        research_css=(static/'research.css').read_text(encoding='utf-8')
        self.assertIn("{key:'telegram',title:'Уведомления в telegram'",settings_pages)
        self.assertNotIn('Уведомления и интеграция TG',settings_pages+telegram)
        self.assertNotIn('nav-new-badge',research+research_css)
        self.assertIn("</div>${settingsSaveButton('saveResearchSettings')}`",research)
        self.assertIn('id="trigger_limit"',settings_pages)
        self.assertIn("ME.role==='admin'",settings_pages)
        self.assertIn('по 10 записей',settings_pages)
        self.assertIn("page_size=10",telegram)
        self.assertIn('лимит ${meta.trigger_limit??5} уведомлений',telegram)
        self.assertEqual(m.telegram_notifications.DELIVERY_PAGE_SIZE,10)


if __name__=='__main__':
    unittest.main()
