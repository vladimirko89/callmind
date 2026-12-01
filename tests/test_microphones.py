import io
import importlib.util
import os
import asyncio
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

if sys.platform=='win32' and hasattr(asyncio,'WindowsSelectorEventLoopPolicy'):
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

os.environ['DATABASE_URL']='sqlite:///'+(Path(__file__).resolve().parents[1]/'tmp'/'callmind_microphone_tests.sqlite3').as_posix()

from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import main as m


class MicrophoneFeatureTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        m.Base.metadata.create_all(self.engine);self.s=Session(self.engine)
        today=m._msk_today();self.admin=SimpleNamespace(id=1,name='Администратор',email='admin@test.local',role='admin')
        self.account=m.TranscriptionBillingAccount(id=1,balance=Decimal('10'),price_within_limit=Decimal('0'),price_over_limit=Decimal('0'),
            period_start=today,next_renewal_date=today+timedelta(days=20),renewal_day=1,configured=True)
        self.s.add_all([self.account,m.Setting(key='microphone_price_per_1000_characters',value='0.05')]);self.s.commit()
        m.app.dependency_overrides[m.db]=lambda:self.s;m.app.dependency_overrides[m.current_user]=lambda:self.admin
        self.client=TestClient(m.app);self.tmp=tempfile.TemporaryDirectory();self.uploads=Path(self.tmp.name)
        self.upload_patch=patch.object(m,'MICROPHONE_UPLOADS',self.uploads);self.upload_patch.start()

    def tearDown(self):
        self.upload_patch.stop();self.tmp.cleanup();m.app.dependency_overrides.clear();self.client.close();self.s.close();self.engine.dispose()

    def create_and_activate(self,name='Ресепшн 1'):
        created=self.client.post('/api/microphones',json={'name':name})
        self.assertEqual(created.status_code,200,created.text);payload=created.json()
        self.assertIn('activation_code',payload);self.assertNotIn(payload['activation_code'],self.s.get(m.MicrophonePoint,payload['id']).activation_hash)
        activated=self.client.post('/api/microphones/v1/activate',json={'activation_code':payload['activation_code'],'device_id':'windows-device-1','app_version':'1.0.0'})
        self.assertEqual(activated.status_code,200,activated.text);token=activated.json()['token']
        point=self.s.get(m.MicrophonePoint,payload['id']);self.s.refresh(point)
        self.assertFalse(point.activation_hash);self.assertNotEqual(point.token_hash,token)
        return point,token

    def test_point_activation_uses_one_time_code_and_hashed_device_token(self):
        point,token=self.create_and_activate()
        replay=self.client.post('/api/microphones/v1/activate',json={'activation_code':'INVALID-CODE','device_id':'other'})
        self.assertEqual(replay.status_code,401)
        heartbeat=self.client.post('/api/microphones/v1/heartbeat',headers={'Authorization':f'Bearer {token}'},json={'app_version':'1.0.1'})
        self.assertEqual(heartbeat.status_code,200,heartbeat.text);self.s.refresh(point);self.assertEqual(point.app_version,'1.0.1');self.assertIsNotNone(point.last_seen_at)

    def test_upload_is_idempotent_and_snapshots_tariff(self):
        point,token=self.create_and_activate();headers={'Authorization':f'Bearer {token}'}
        with patch.object(m,'probe_audio_duration',return_value=12):
            first=self.client.post('/api/microphones/v1/recordings',headers=headers,data={'external_id':'segment-0001','started_at':'2026-12-01T10:00:00Z'},files={'audio':('part.wav',io.BytesIO(b'RIFF-audio'), 'audio/wav')})
            replay=self.client.post('/api/microphones/v1/recordings',headers=headers,data={'external_id':'segment-0001'},files={'audio':('part.wav',io.BytesIO(b'different'), 'audio/wav')})
        self.assertEqual(first.status_code,200,first.text);self.assertFalse(first.json()['replayed']);self.assertTrue(replay.json()['replayed'])
        self.assertEqual(self.s.query(m.MicrophoneRecording).count(),1);recording=self.s.query(m.MicrophoneRecording).one()
        self.assertEqual(recording.duration,12);self.assertEqual(recording.price_per_1000_characters,Decimal('0.050000'))
        self.assertEqual(self.s.query(m.MicrophoneProcessingJob).count(),1)

    def test_successful_processing_charges_analyzed_characters_once(self):
        point=m.MicrophonePoint(name='Касса 1');self.s.add(point);self.s.flush()
        recording=m.MicrophoneRecording(point_id=point.id,external_id='segment-0002',audio_path=str(self.uploads/'audio.wav'),
            price_per_1000_characters=Decimal('0.05'),status='queued');self.s.add(recording);self.s.commit();Path(recording.audio_path).write_bytes(b'audio')
        transcript='Добрый день, чем помочь?'
        analysis={'summary':'Консультация клиента','topic':'Консультация','sentiment':'neutral','key_facts':['Вопрос клиента'],'agreements':[],'risks':[],'service_quality':{'score':8,'comment':'Хорошо'}}
        with patch.object(m,'transcribe',new=AsyncMock(return_value=(transcript,[]))),patch.object(m,'microphone_deep_analysis',new=AsyncMock(return_value=(analysis,len(transcript)))):
            import asyncio;asyncio.run(m.process_microphone_recording(self.s,recording))
        self.s.refresh(recording);self.s.refresh(self.account);expected=m._money(Decimal(len(transcript))*Decimal('0.05')/Decimal(1000))
        self.assertEqual(recording.status,'processed');self.assertEqual(recording.charged_amount,expected);self.assertEqual(self.account.balance,m._money(Decimal('10')-expected))
        self.assertEqual(self.s.query(m.BillingTransaction).filter_by(category='microphones').count(),1)
        self.assertTrue(m.charge_microphone_recording(self.s,recording));self.s.commit()
        self.assertEqual(self.s.query(m.BillingTransaction).filter_by(category='microphones').count(),1)

    def test_insufficient_balance_withholds_content_until_resume(self):
        self.account.balance=Decimal('0.01');point=m.MicrophonePoint(name='Ресепшн 2');self.s.add(point);self.s.flush()
        recording=m.MicrophoneRecording(point_id=point.id,external_id='segment-0003',audio_path=str(self.uploads/'audio.wav'),transcript='Текст',summary='Скрытый результат',
            billable_characters=1000,analyzed_characters=1000,transcript_characters=1000,price_per_1000_characters=Decimal('1'),status='processing',billing_status='pending')
        self.s.add(recording);self.s.commit();Path(recording.audio_path).write_bytes(b'audio')
        self.assertFalse(m.charge_microphone_recording(self.s,recording));self.s.commit();self.assertEqual(recording.status,'awaiting_balance')
        hidden=self.client.get(f'/api/microphones/recordings/{recording.id}').json();self.assertTrue(hidden['content_withheld']);self.assertNotIn('transcript',hidden)
        self.account.balance=Decimal('2');self.s.commit();resumed=self.client.post(f'/api/microphones/recordings/{recording.id}/resume')
        self.assertEqual(resumed.status_code,200,resumed.text);visible=self.client.get(f'/api/microphones/recordings/{recording.id}').json()
        self.assertFalse(visible['content_withheld']);self.assertEqual(visible['summary'],'Скрытый результат')

    def test_settings_and_ui_expose_separate_microphone_tariff(self):
        saved=self.client.post('/api/microphones/settings',json={'price_per_1000_characters':'0.075'})
        self.assertEqual(saved.status_code,200,saved.text);self.assertEqual(self.client.get('/api/microphones/settings').json()['price_per_1000_characters'],0.075)
        settings_js=(m.BASE/'app'/'static'/'settings-pages.js').read_text(encoding='utf-8');app_js=(m.BASE/'app'/'static'/'app.js').read_text(encoding='utf-8')
        self.assertIn("key:'microphones'",settings_js);self.assertIn('microphone_price_per_1000_characters',settings_js);self.assertIn("'/app/microphones'",app_js)
        self.assertIn('function newMicrophonePoint(){modal(`',app_js);self.assertIn('function showMicrophoneCode(data){modal(`',app_js);self.assertNotIn('showModal(',app_js)
        self.assertIn('function microphoneDuration(value)',app_js);self.assertNotIn('fmtDuration(',app_js)
        labels=m._billing_daily_rows(self.s,m._msk_today(),m._msk_today());self.assertIsInstance(labels,list)


class MicrophoneMigrationTests(unittest.TestCase):
    def test_upgrade_is_repeatable(self):
        path=Path(__file__).resolve().parents[1]/'migrations'/'versions'/'20261201_22_microphones.py'
        spec=importlib.util.spec_from_file_location('microphone_migration',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        engine=create_engine('sqlite:///:memory:')
        with engine.begin() as connection:
            connection.exec_driver_sql('CREATE TABLE settings (key VARCHAR(100) PRIMARY KEY,value TEXT NOT NULL)')
            operations=Operations(MigrationContext.configure(connection))
            with patch.object(module,'op',operations): module.upgrade();module.upgrade()
            tables=set(inspect(connection).get_table_names());self.assertTrue({'microphone_points','microphone_recordings','microphone_processing_jobs'}<=tables)
            self.assertTrue(inspect(connection).get_unique_constraints('microphone_recordings'))
            with patch.object(module,'op',operations): module.downgrade()
            self.assertFalse({'microphone_points','microphone_recordings','microphone_processing_jobs'}&set(inspect(connection).get_table_names()))
        engine.dispose()


if __name__=='__main__':
    unittest.main()
