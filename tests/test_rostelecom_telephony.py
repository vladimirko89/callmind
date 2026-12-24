import asyncio
import hashlib
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ['DATABASE_URL']='sqlite:////tmp/callmind_rostelecom_tests.sqlite3'
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app import main as m
from app.modules.telephony import rostelecom


class RostelecomTelephonyTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        m.Base.metadata.create_all(self.engine)
        self.session=Session(self.engine)
        self.admin=SimpleNamespace(id=1,name='Администратор',email='admin@test.local',role='admin')
        m.setset(self.session,'telephony_provider','rostelecom')
        m.setset(self.session,'rostelecom_client_id','client-42')
        m.setset(self.session,'rostelecom_signing_key','secret-key')
        m.setset(self.session,'public_base_url','https://client.callmind.ru')
        self.session.commit()
        m.app.dependency_overrides[m.db]=lambda:self.session
        m.app.dependency_overrides[m.current_user]=lambda:self.admin
        self.client=TestClient(m.app)

    def tearDown(self):
        m.app.dependency_overrides.clear()
        self.client.close(); self.session.close(); self.engine.dispose()

    def signed_post(self,payload,signature=None):
        raw=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode('utf-8')
        headers={'Content-Type':'application/json','X-Client-ID':'client-42','X-Client-Sign':signature or m.rostelecom_sign('client-42','secret-key',raw)}
        return self.client.post('/api/integrations/rostelecom/call_events',content=raw,headers=headers)

    def test_signature_uses_exact_raw_json(self):
        raw=b'{"session_id":"abc", "state":"end"}'
        expected=hashlib.sha256(b'client-42'+raw+b'secret-key').hexdigest()
        self.assertEqual(m.rostelecom_sign('client-42','secret-key',raw),expected)
        self.assertNotEqual(expected,m.rostelecom_sign('client-42','secret-key',raw.replace(b' ',b'')))
        self.assertLessEqual(len(m.rostelecom_call_external_id('x'*255)),180)

    def test_valid_recording_event_is_durable_and_idempotent(self):
        payload={'state':'end','type':'incoming','session_id':'session-1','timestamp':'2026-11-24 10:30:00.000','from_number':'sip:79990001122@example.ru','request_pin':'317','is_record':'true'}
        first=self.signed_post(payload); second=self.signed_post(payload)
        self.assertEqual(first.status_code,200,first.text)
        self.assertTrue(first.json()['accepted'])
        self.assertTrue(second.json()['duplicate'])
        event=self.session.query(m.TelephonyWebhookEvent).one()
        self.assertEqual(event.external_id,'session-1')
        self.assertEqual(json.loads(event.payload_json)['request_pin'],'317')

    def test_worker_turns_call_info_into_analysis_job(self):
        payload={'state':'end','type':'incoming','session_id':'session-worker','timestamp':'2026-11-24 10:30:00.000','from_number':'sip:79990001122@example.ru','request_pin':'317','is_record':'true'}
        response=self.signed_post(payload)
        self.assertEqual(response.status_code,200,response.text)
        event=self.session.query(m.TelephonyWebhookEvent).one()
        api_response={'result':0,'info':{'direction':1,'orig_number':'sip:79990001122@example.ru','answering_pin':'317','start_call_date':'1795516200','duration':42,'is_record':True}}
        with patch.object(rostelecom,'_rostelecom_api',new=AsyncMock(return_value=api_response)):
            asyncio.run(m._process_rostelecom_webhook_event(self.session,event))
        call=self.session.query(m.Call).filter_by(external_id='rostelecom-session-worker').one()
        operator=self.session.get(m.Operator,call.operator_id)
        self.assertEqual((call.direction,call.phone,call.duration),('incoming','79990001122',42))
        self.assertEqual(operator.extension,'317')
        self.assertIsNotNone(self.session.query(m.AnalysisJob).filter_by(call_id=call.id).one_or_none())

    def test_invalid_signature_is_rejected_without_queueing(self):
        response=self.signed_post({'state':'end','type':'incoming','session_id':'bad','is_record':'true'},signature='0'*64)
        self.assertEqual(response.status_code,401,response.text)
        self.assertEqual(self.session.query(m.TelephonyWebhookEvent).count(),0)

    def test_non_recording_event_is_acknowledged_without_queueing(self):
        response=self.signed_post({'state':'connected','type':'incoming','session_id':'active'})
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(response.json()['ignored'])
        self.assertEqual(self.session.query(m.TelephonyWebhookEvent).count(),0)

    def test_settings_validate_provider_and_expose_callback(self):
        view=m.settings(self.admin,self.session)
        self.assertEqual(view['telephony_provider'],'rostelecom')
        self.assertEqual(view['rostelecom_external_system_url'],'https://client.callmind.ru/api/integrations/rostelecom')
        self.assertEqual(view['rostelecom_callback_url'],'https://client.callmind.ru/api/integrations/rostelecom/call_events')
        with self.assertRaises(m.HTTPException):
            m.settings_save({'telephony_provider':'unknown'},self.admin,self.session)
        with self.assertRaises(m.HTTPException):
            m.settings_save({'rostelecom_api_url':'http://api.cloudpbx.rt.ru'},self.admin,self.session)

    def test_rostelecom_custom_ca_is_optional_and_appended_to_default_trust(self):
        with patch.dict(os.environ,{'ROSTELECOM_CA_CERT':''}):
            self.assertIs(m.rostelecom_tls_verify(),True)
        context=Mock(); context.verify_flags=0
        with patch.dict(os.environ,{'ROSTELECOM_CA_CERT':'/run/callmind-certs/rostelecom-api.crt'}), \
             patch.object(m.certifi,'where',return_value='/default/certifi.pem'), \
             patch.object(m.ssl,'create_default_context',return_value=context) as create_context:
            self.assertIs(m.rostelecom_tls_verify(),context)
        create_context.assert_called_once_with(cafile='/default/certifi.pem')
        context.load_verify_locations.assert_called_once_with(cafile='/run/callmind-certs/rostelecom-api.crt')
        self.assertEqual(context.verify_flags,m.ssl.VERIFY_X509_PARTIAL_CHAIN)

    def test_rostelecom_operator_selection_is_scoped_to_rostelecom_calls(self):
        first=m.Operator(name='Сотрудник 101',extension='101',analysis_enabled=True)
        second=m.Operator(name='Сотрудник 102',extension='102',analysis_enabled=True)
        mango=m.Operator(name='Mango сотрудник',extension='201',mango_user_id='mango-201',analysis_enabled=True)
        self.session.add_all([first,second,mango]); self.session.flush()
        self.session.add_all([
            m.Call(external_id='rostelecom-call-1',operator_id=first.id,status='processed'),
            m.Call(external_id='rostelecom-call-2',operator_id=second.id,status='processed'),
            m.Call(external_id='mango-call-1',operator_id=mango.id,status='processed'),
        ]); self.session.commit()
        view=m.settings(self.admin,self.session)
        self.assertEqual({x['extension'] for x in view['rostelecom_operators']},{'101','102'})
        response=self.client.post('/api/rostelecom/operators/selection',json={'operator_ids':[first.id]})
        self.assertEqual(response.status_code,200,response.text)
        self.session.refresh(first); self.session.refresh(second); self.session.refresh(mango)
        self.assertTrue(first.analysis_enabled); self.assertFalse(second.analysis_enabled); self.assertTrue(mango.analysis_enabled)
        source=(m.BASE/'app'/'static'/'settings-pages.js').read_text(encoding='utf-8')
        self.assertIn('rostelecom-operator-check',source)
        self.assertIn('/api/rostelecom/operators/selection',source)

    def test_old_mango_is_default_and_ui_offers_both_providers(self):
        self.session.query(m.Setting).filter(m.Setting.key=='telephony_provider').delete()
        self.session.commit()
        self.assertEqual(m.telephony_provider(self.session),'mango')
        source=(m.BASE/'app'/'static'/'settings-pages.js').read_text(encoding='utf-8')
        self.assertIn("title:'Интеграция телефонии'",source)
        self.assertIn('Mango телефония',source)
        self.assertIn('Ростелеком Виртуальная АТС',source)


if __name__=='__main__': unittest.main()
