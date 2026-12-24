import io
import importlib.util
import json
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
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import main as m
from app.modules.microphones import service as microphone_service
from app.modules.microphones.api import create_router


class MicrophoneFeatureTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        m.Base.metadata.create_all(self.engine);self.s=Session(self.engine)
        today=m._msk_today();self.admin=SimpleNamespace(id=1,name='Администратор',email='admin@test.local',role='admin')
        self.account=m.TranscriptionBillingAccount(id=1,balance=Decimal('10'),price_within_limit=Decimal('0'),price_over_limit=Decimal('0'),
            period_start=today,next_renewal_date=today+timedelta(days=20),renewal_day=1,configured=True)
        self.s.add_all([self.account,m.Setting(key='microphone_price_per_1000_characters',value='0.05'),
            m.Setting(key='microphones_enabled',value='1'),m.Setting(key='microphone_conversation_gap_seconds',value='20'),
            m.Setting(key='microphone_speech_end_silence_seconds',value='4'),
            m.Setting(key='microphone_audio_retention_days',value='30'),
            m.Setting(key='microphone_transcript_retention_days',value='365')]);self.s.commit()
        self.app=FastAPI();self.app.include_router(create_router(m.microphone_uploads))
        self.app.dependency_overrides[m.db]=lambda:self.s;self.app.dependency_overrides[m.current_user]=lambda:self.admin
        self.client=TestClient(self.app);self.tmp=tempfile.TemporaryDirectory();self.uploads=Path(self.tmp.name)
        self.upload_patch=patch.object(m.microphone_uploads,'upload_dir',self.uploads);self.upload_patch.start()

    def tearDown(self):
        self.upload_patch.stop();self.tmp.cleanup();self.app.dependency_overrides.clear();self.client.close();self.s.close();self.engine.dispose()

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

    def test_public_status_and_device_disconnect_report_actual_connection_state(self):
        status=self.client.get('/api/microphones/v1/status')
        self.assertEqual(status.status_code,200,status.text);self.assertEqual(status.json()['service'],'CallMind')
        created=self.client.post('/api/microphones',json={'name':'Статус EXE'}).json();point_id=created['id']
        before=self.client.get('/api/microphones').json()['points'][0]
        self.assertEqual(before['connection_status'],'unconfigured');self.assertFalse(before['online'])
        activated=self.client.post('/api/microphones/v1/activate',json={'activation_code':created['activation_code'],'device_id':'status-device','app_version':'1.3.0'})
        token=activated.json()['token'];headers={'Authorization':f'Bearer {token}'}
        working=next(row for row in self.client.get('/api/microphones').json()['points'] if row['id']==point_id)
        self.assertEqual(working['connection_status'],'working');self.assertTrue(working['online'])
        disconnected=self.client.delete('/api/microphones/v1/connection',headers=headers)
        self.assertEqual(disconnected.status_code,200,disconnected.text);self.assertTrue(disconnected.json()['data_preserved'])
        point=self.s.get(m.MicrophonePoint,point_id);self.s.refresh(point)
        self.assertFalse(point.token_hash);self.assertFalse(point.device_id);self.assertIsNone(point.last_seen_at)
        self.assertEqual(self.client.post('/api/microphones/v1/heartbeat',headers=headers,json={}).status_code,401)
        after=next(row for row in self.client.get('/api/microphones').json()['points'] if row['id']==point_id)
        self.assertEqual(after['connection_status'],'unconfigured')

    def test_upload_is_idempotent_and_snapshots_tariff(self):
        point,token=self.create_and_activate();headers={'Authorization':f'Bearer {token}'}
        with patch.object(m.microphone_uploads,'probe_audio_duration',return_value=12):
            first=self.client.post('/api/microphones/v1/recordings',headers=headers,data={'external_id':'segment-0001','started_at':'2026-12-01T10:00:00Z'},files={'audio':('part.wav',io.BytesIO(b'RIFF-audio'), 'audio/wav')})
            replay=self.client.post('/api/microphones/v1/recordings',headers=headers,data={'external_id':'segment-0001'},files={'audio':('part.wav',io.BytesIO(b'different'), 'audio/wav')})
        self.assertEqual(first.status_code,200,first.text);self.assertFalse(first.json()['replayed']);self.assertTrue(replay.json()['replayed'])
        self.assertEqual(self.s.query(m.MicrophoneRecording).count(),1);recording=self.s.query(m.MicrophoneRecording).one()
        self.assertEqual(recording.duration,12);self.assertIsNotNone(recording.conversation_id)
        conversation=self.s.get(m.MicrophoneConversation,recording.conversation_id);self.assertEqual(conversation.price_per_1000_characters,Decimal('0.050000'))
        self.assertEqual(self.s.query(m.MicrophoneProcessingJob).count(),1)
        self.assertEqual(self.s.query(m.MicrophoneConversationJob).count(),1)

    def test_upload_groups_nearby_fragments_and_splits_after_configured_gap(self):
        point,token=self.create_and_activate('Касса группировки');headers={'Authorization':f'Bearer {token}'}
        starts=('2026-12-01T10:00:00Z','2026-12-01T10:00:10Z','2026-12-01T10:01:00Z')
        with patch.object(m.microphone_uploads,'probe_audio_duration',return_value=2):
            for index,started in enumerate(starts,1):
                response=self.client.post('/api/microphones/v1/recordings',headers=headers,
                    data={'external_id':f'grouped-segment-{index:02d}','started_at':started},
                    files={'audio':('part.wav',io.BytesIO(b'RIFF-audio'),'audio/wav')})
                self.assertEqual(response.status_code,200,response.text)
        conversations=self.s.scalars(select(m.MicrophoneConversation).where(m.MicrophoneConversation.point_id==point.id).order_by(m.MicrophoneConversation.id)).all()
        self.assertEqual(len(conversations),2);self.assertEqual(conversations[0].fragment_count,2);self.assertEqual(conversations[1].fragment_count,1)

    def test_fragments_are_grouped_and_conversation_is_analyzed_and_charged_once(self):
        point=m.MicrophonePoint(name='Касса 1');self.s.add(point);self.s.flush()
        start=m.datetime(2026,12,1,10,0,0);conversation=m.MicrophoneConversation(point_id=point.id,started_at=start,ended_at=start+timedelta(seconds=18),
            duration=18,fragment_count=2,price_per_1000_characters=Decimal('0.05'),status='collecting');self.s.add(conversation);self.s.flush()
        recordings=[]
        for index,offset in enumerate((0,10),1):
            path=self.uploads/f'audio-{index}.wav';path.write_bytes(b'audio')
            row=m.MicrophoneRecording(point_id=point.id,conversation_id=conversation.id,external_id=f'segment-000{index}',started_at=start+timedelta(seconds=offset),
                duration=8,audio_path=str(path),price_per_1000_characters=Decimal('0.05'),status='queued');self.s.add(row);recordings.append(row)
        self.s.commit();analysis={'summary':'Консультация клиента','topic':'Консультация','sentiment':'neutral','key_facts':['Вопрос клиента'],'agreements':[],'risks':[],'service_quality':{'score':8,'comment':'Хорошо'}}
        deep=AsyncMock(return_value=(analysis,100))
        with patch.object(m.microphone_processor,'transcribe',new=AsyncMock(side_effect=[('Добрый день',[]),('Чем помочь?',[])])),patch.object(m.microphone_processor,'boundary_decision',new=AsyncMock(return_value=(True,0.96,'прямое продолжение'))),patch.object(m.microphone_processor,'deep_analysis',new=deep):
            for row in recordings: asyncio.run(m.process_microphone_recording(self.s,row))
            asyncio.run(m.process_microphone_conversation(self.s,conversation))
        self.s.refresh(conversation);self.s.refresh(self.account);expected=m._money(Decimal(100)*Decimal('0.05')/Decimal(1000))
        self.assertEqual(conversation.status,'processed');self.assertEqual(conversation.charged_amount,expected)
        self.assertEqual(self.account.balance,m._money(Decimal('10')-expected));self.assertEqual(deep.await_count,1)
        self.assertEqual(conversation.topic,'');self.assertNotIn('topic',json.loads(conversation.analysis_json))
        self.assertEqual(self.s.query(m.BillingTransaction).filter_by(category='microphones').count(),1)
        self.assertTrue(m.charge_microphone_conversation(self.s,conversation));self.s.commit()
        self.assertEqual(self.s.query(m.BillingTransaction).filter_by(category='microphones').count(),1)

    def test_ai_boundary_splits_a_new_customer_even_after_five_seconds(self):
        point=m.MicrophonePoint(name='Касса быстрой очереди');self.s.add(point);self.s.flush()
        start=m.datetime(2026,12,1,10,0,0)
        conversation=m.MicrophoneConversation(point_id=point.id,started_at=start,ended_at=start+timedelta(seconds=7),
            duration=7,fragment_count=2,price_per_1000_characters=Decimal('0.05'),status='collecting')
        self.s.add(conversation);self.s.flush();recordings=[]
        for index,offset in enumerate((0,5),1):
            path=self.uploads/f'queue-{index}.wav';path.write_bytes(b'audio')
            row=m.MicrophoneRecording(point_id=point.id,conversation_id=conversation.id,external_id=f'queue-segment-{index:02d}',
                started_at=start+timedelta(seconds=offset),duration=2,audio_path=str(path),status='queued',billing_status='conversation')
            self.s.add(row);recordings.append(row)
        self.s.commit()
        with patch.object(m.microphone_processor,'transcribe',new=AsyncMock(side_effect=[('Спасибо, до свидания',[]),('Здравствуйте, мне нужно оплатить заказ',[])])),patch.object(m.microphone_processor,'boundary_decision',new=AsyncMock(return_value=(False,0.98,'новое приветствие и независимый запрос'))):
            for row in recordings: asyncio.run(m.process_microphone_recording(self.s,row))
        conversations=self.s.scalars(select(m.MicrophoneConversation).where(m.MicrophoneConversation.point_id==point.id).order_by(m.MicrophoneConversation.id)).all()
        self.assertEqual(len(conversations),2)
        self.assertNotEqual(recordings[0].conversation_id,recordings[1].conversation_id)
        self.assertEqual([row.fragment_count for row in conversations],[1,1])

    def test_ai_boundary_can_continue_after_a_minute_of_silence(self):
        setting=self.s.scalar(select(m.Setting).where(m.Setting.key=='microphone_conversation_gap_seconds'));setting.value='300'
        point=m.MicrophonePoint(name='Касса долгой проверки');self.s.add(point);self.s.flush()
        start=m.datetime(2026,12,1,10,0,0)
        conversation=m.MicrophoneConversation(point_id=point.id,started_at=start,ended_at=start+timedelta(seconds=72),
            duration=72,fragment_count=2,price_per_1000_characters=Decimal('0.05'),status='collecting')
        self.s.add(conversation);self.s.flush();recordings=[]
        for index,offset in enumerate((0,70),1):
            path=self.uploads/f'pause-{index}.wav';path.write_bytes(b'audio')
            row=m.MicrophoneRecording(point_id=point.id,conversation_id=conversation.id,external_id=f'pause-segment-{index:02d}',
                started_at=start+timedelta(seconds=offset),duration=2,audio_path=str(path),status='queued',billing_status='conversation')
            self.s.add(row);recordings.append(row)
        self.s.commit();boundary=AsyncMock(return_value=(True,0.94,'ответ после проверки ранее названного заказа'))
        with patch.object(m.microphone_processor,'transcribe',new=AsyncMock(side_effect=[('Сейчас проверю ваш заказ, это займёт время',[]),('Нашёл: заказ уже готов к выдаче',[])])),patch.object(m.microphone_processor,'boundary_decision',new=boundary):
            for row in recordings: asyncio.run(m.process_microphone_recording(self.s,row))
        self.assertEqual(self.s.query(m.MicrophoneConversation).filter_by(point_id=point.id).count(),1)
        self.assertEqual(recordings[0].conversation_id,recordings[1].conversation_id)
        self.assertEqual(boundary.await_count,1)

    def test_insufficient_balance_withholds_content_until_resume(self):
        self.account.balance=Decimal('0.01');point=m.MicrophonePoint(name='Ресепшн 2');self.s.add(point);self.s.flush()
        now=m.datetime.utcnow();conversation=m.MicrophoneConversation(point_id=point.id,started_at=now,ended_at=now+timedelta(seconds=5),duration=5,fragment_count=1,
            transcript='Текст',summary='Скрытый результат',billable_characters=1000,analyzed_characters=1000,transcript_characters=1000,
            price_per_1000_characters=Decimal('1'),status='processing',billing_status='pending');self.s.add(conversation);self.s.flush()
        recording=m.MicrophoneRecording(point_id=point.id,conversation_id=conversation.id,external_id='segment-0003',started_at=now,audio_path=str(self.uploads/'audio.wav'),transcript='Текст',status='transcribed')
        self.s.add(recording);self.s.commit();Path(recording.audio_path).write_bytes(b'audio')
        self.assertFalse(m.charge_microphone_conversation(self.s,conversation));self.s.commit();self.assertEqual(conversation.status,'awaiting_balance')
        hidden=self.client.get(f'/api/microphones/conversations/{conversation.id}').json();self.assertTrue(hidden['content_withheld']);self.assertNotIn('transcript',hidden)
        self.account.balance=Decimal('2');self.s.commit();resumed=self.client.post(f'/api/microphones/conversations/{conversation.id}/resume')
        self.assertEqual(resumed.status_code,200,resumed.text);visible=self.client.get(f'/api/microphones/conversations/{conversation.id}').json()
        self.assertFalse(visible['content_withheld']);self.assertEqual(visible['summary'],'Скрытый результат')

    def test_settings_and_ui_expose_separate_microphone_tariff(self):
        saved=self.client.post('/api/microphones/settings',json={'enabled':True,'price_per_1000_characters':'0.075','conversation_gap_seconds':30,'speech_end_silence_seconds':4,'audio_retention_days':14,'transcript_retention_days':180})
        self.assertEqual(saved.status_code,200,saved.text);settings=self.client.get('/api/microphones/settings').json();self.assertEqual(settings['price_per_1000_characters'],0.075)
        self.assertEqual(settings['audio_retention_days'],14);self.assertEqual(settings['transcript_retention_days'],180)
        settings_js=(m.BASE/'app'/'static'/'paused-desktop-settings.js').read_text(encoding='utf-8')
        app_js=(m.BASE/'app'/'static'/'app-microphones-reports.js').read_text(encoding='utf-8')
        self.assertNotIn("key:'microphones'",(m.BASE/'app'/'static'/'settings-pages.js').read_text(encoding='utf-8'))
        self.assertIn('microphone_price_per_1000_characters',settings_js);self.assertIn('microphones_enabled',settings_js)
        self.assertIn('microphone_audio_retention_days',settings_js);self.assertIn('microphone_transcript_retention_days',settings_js);self.assertIn("'/app/microphones'",app_js)
        self.assertIn('function newMicrophonePoint(){modal(`',app_js);self.assertIn('function showMicrophoneCode(data){modal(`',app_js);self.assertNotIn('showModal(',app_js)
        self.assertIn('function microphoneDuration(value)',app_js);self.assertNotIn('fmtDuration(',app_js)
        self.assertIn('function microphoneTranscriptCanvas(fragments)',app_js);self.assertNotIn('<th>Списано</th>',app_js);self.assertNotIn('microphoneRecordingsHtml',app_js)
        self.assertIn('function applyMicrophoneFilters(page=1)',app_js);self.assertIn('function deleteMicrophonePoint(id,count,btn)',app_js)
        self.assertIn('function microphoneConnectionState(point)',app_js);self.assertIn("label:'Работает'",app_js);self.assertIn("label:'Нет связи с EXE'",app_js)
        self.assertIn('function microphoneGuideHtml(downloadAvailable)',app_js);self.assertIn('function microphoneCanvasHtml(rows)',app_js)
        self.assertIn('Показывать нераспознанную речь',app_js);self.assertIn('event.stopPropagation();deleteMicrophoneConversation',app_js)
        self.assertNotIn('id="microphoneFilterTopic"',app_js);self.assertNotIn('>Требует внимания</option>',app_js)
        self.assertNotIn('>Ожидает оплаты</option>',app_js);self.assertNotIn('Тема и тон',app_js);self.assertNotIn('<b>Тема:</b>',app_js)
        self.assertNotIn('"topic":"краткая тема"',(m.BASE/'app'/'main.py').read_text(encoding='utf-8'))
        self.assertNotIn('<label>Окно ИИ</label>',app_js);self.assertIn('/api/microphones/client/download',app_js)
        labels=m._billing_daily_rows(self.s,m._msk_today(),m._msk_today());self.assertIsInstance(labels,list)

    def test_conversations_are_listed_and_searched_only_inside_selected_point(self):
        first=m.MicrophonePoint(name='Касса поиска 1');second=m.MicrophonePoint(name='Касса поиска 2');self.s.add_all([first,second]);self.s.flush();now=m.datetime.utcnow()
        matching=m.MicrophoneConversation(point_id=first.id,started_at=now,ended_at=now+timedelta(seconds=5),duration=5,fragment_count=1,
            transcript='Клиент спросил про витамины',summary='Консультация',topic='Товары',status='processed',billing_status='free')
        other=m.MicrophoneConversation(point_id=second.id,started_at=now,ended_at=now+timedelta(seconds=5),duration=5,fragment_count=1,
            transcript='Витамины для другого клиента',summary='Другая точка',topic='Товары',status='processed',billing_status='free')
        self.s.add_all([matching,other]);self.s.commit()
        overview=self.client.get('/api/microphones').json();self.assertEqual(overview['conversations'],[]);self.assertEqual(overview['all_conversations_total'],2)
        found=self.client.get(f'/api/microphones?point_id={first.id}&q=витамины').json()
        self.assertEqual(found['total'],1);self.assertEqual([row['id'] for row in found['conversations']],[matching.id]);self.assertEqual(found['selected_point']['id'],first.id)
        missing=self.client.get(f'/api/microphones?point_id={first.id}&q=несуществующее').json();self.assertEqual(missing['total'],0)
        self.assertEqual(self.client.get('/api/microphones?point_id=999999').status_code,404)

    def test_microphone_filters_and_daily_canvas_mode(self):
        point=m.MicrophonePoint(name='Касса с фильтрами');self.s.add(point);self.s.flush();now=m.datetime.utcnow();old=now-timedelta(days=4)
        ready=m.MicrophoneConversation(point_id=point.id,started_at=now,ended_at=now+timedelta(seconds=45),duration=45,fragment_count=1,
            transcript='Клиент пожаловался на ожидание',summary='Жалоба на ожидание',topic='Жалоба',sentiment='negative',status='processed',billing_status='free')
        silent=m.MicrophoneConversation(point_id=point.id,started_at=now+timedelta(minutes=1),ended_at=now+timedelta(minutes=1,seconds=8),duration=8,fragment_count=1,
            transcript='',summary='',topic='',sentiment='neutral',status='no_speech',billing_status='free')
        archived=m.MicrophoneConversation(point_id=point.id,started_at=old,ended_at=old+timedelta(seconds=30),duration=30,fragment_count=1,
            transcript='Старый разговор',summary='Старый разговор',topic='Архив',sentiment='neutral',status='processed',billing_status='free')
        self.s.add_all([ready,silent,archived]);self.s.flush()
        self.s.add_all([
            m.MicrophoneRecording(point_id=point.id,conversation_id=ready.id,external_id='filter-ready-1',started_at=now,duration=45,transcript='Клиент пожаловался на ожидание',status='transcribed'),
            m.MicrophoneRecording(point_id=point.id,conversation_id=silent.id,external_id='filter-silent-1',started_at=now+timedelta(minutes=1),duration=8,transcript='',status='no_speech'),
            m.MicrophoneRecording(point_id=point.id,conversation_id=archived.id,external_id='filter-old-1',started_at=old,duration=30,transcript='Старый разговор',status='transcribed')])
        self.s.commit();today=m._msk_today().isoformat()
        filtered=self.client.get(f'/api/microphones?point_id={point.id}&date_from={today}&date_to={today}&status=ready&sentiment=negative&min_duration=40').json()
        self.assertEqual(filtered['total'],1);self.assertEqual(filtered['conversations'][0]['id'],ready.id);self.assertFalse(filtered['include_no_speech'])
        self.assertNotIn('topic',filtered['conversations'][0]);self.assertNotIn('topics',filtered)
        hidden=self.client.get(f'/api/microphones?point_id={point.id}&date_from={today}&date_to={today}&mode=canvas').json()
        self.assertEqual(hidden['mode'],'canvas');self.assertEqual(hidden['total'],1);self.assertEqual(hidden['recordings'][0]['transcript'],'Клиент пожаловался на ожидание')
        visible=self.client.get(f'/api/microphones?point_id={point.id}&date_from={today}&date_to={today}&mode=canvas&include_no_speech=true').json()
        self.assertEqual(visible['total'],2);self.assertEqual({row['status'] for row in visible['recordings']},{'transcribed','no_speech'})
        no_speech=self.client.get(f'/api/microphones?point_id={point.id}&status=no_speech').json()
        self.assertEqual(no_speech['total'],1);self.assertEqual(no_speech['conversations'][0]['id'],silent.id)

    def test_callspeech_download_prefers_latest_dedicated_release(self):
        executable=self.uploads/'CallSpeech.exe';executable.write_bytes(b'callspeech-test-binary')
        latest='https://github.com/vladimirko89/CallSpeech/releases/latest/download/CallSpeech.exe'
        with patch.object(microphone_service,'CALLSPEECH_DOWNLOAD',executable),patch.object(microphone_service,'CALLSPEECH_DOWNLOAD_OVERRIDE',''),patch.object(microphone_service,'CALLSPEECH_DOWNLOAD_URL',latest):
            overview=self.client.get('/api/microphones').json();self.assertTrue(overview['client_download_available'])
            response=self.client.get('/api/microphones/client/download',follow_redirects=False)
        self.assertEqual(response.status_code,307,response.text);self.assertEqual(response.headers['location'],latest)
        with patch.object(microphone_service,'CALLSPEECH_DOWNLOAD',executable),patch.object(microphone_service,'CALLSPEECH_DOWNLOAD_OVERRIDE',str(executable)),patch.object(microphone_service,'CALLSPEECH_DOWNLOAD_URL',latest):
            response=self.client.get('/api/microphones/client/download')
        self.assertEqual(response.status_code,200,response.text);self.assertEqual(response.content,b'callspeech-test-binary')
        self.assertIn('CallSpeech.exe',response.headers.get('content-disposition',''))
        with patch.object(microphone_service,'CALLSPEECH_DOWNLOAD',executable),patch.object(microphone_service,'CALLSPEECH_DOWNLOAD_OVERRIDE',''),patch.object(microphone_service,'CALLSPEECH_DOWNLOAD_URL',''):
            fallback=self.client.get('/api/microphones/client/download')
        self.assertEqual(fallback.status_code,200);self.assertEqual(fallback.content,b'callspeech-test-binary')

    def test_callspeech_is_released_only_from_its_dedicated_repository(self):
        workflow=(m.BASE/'.github'/'workflows'/'release.yml').read_text(encoding='utf-8')
        self.assertNotIn('build_callspeech:',workflow);self.assertNotIn('CallSpeech.exe#',workflow)
        self.assertIn('vladimirko89/CallSpeech/releases/latest/download/CallSpeech.exe',(m.BASE/'app'/'core'/'config.py').read_text(encoding='utf-8'))

    def test_microphone_transcript_service_label_is_removed(self):
        self.assertEqual(m.clean_microphone_transcript('Общий канал: Добрый день'),'Добрый день')
        self.assertEqual(m.clean_microphone_transcript('  Общий   канал :   Первая строка\nОбщий канал: Вторая строка'),'Первая строка\nВторая строка')

    def test_microphone_retention_removes_audio_and_text_but_keeps_analytics_and_billing(self):
        for key in ('microphone_audio_retention_days','microphone_transcript_retention_days'):
            self.s.scalar(select(m.Setting).where(m.Setting.key==key)).value='1'
        point=m.MicrophonePoint(name='Архивная касса');self.s.add(point);self.s.flush();old=m.datetime.utcnow()-timedelta(days=2)
        conversation=m.MicrophoneConversation(point_id=point.id,started_at=old,ended_at=old+timedelta(seconds=30),duration=30,
            fragment_count=1,transcript='Старый текст',segments_json='[{"text":"Старый текст"}]',summary='Сохранённая аналитика',
            analysis_json='{"key_facts":["Факт"]}',status='processed',billing_status='paid')
        self.s.add(conversation);self.s.flush();audio=self.uploads/'expired.wav';audio.write_bytes(b'audio')
        recording=m.MicrophoneRecording(point_id=point.id,conversation_id=conversation.id,external_id='expired-1',started_at=old,
            audio_path=str(audio),audio_size_bytes=5,transcript='Общий канал: Старый текст',segments_json='[{"text":"Старый текст"}]',
            status='transcribed',billing_status='conversation')
        self.s.add(recording);self.s.add(m.BillingTransaction(account_id=1,idempotency_key='microphone:archive:1',kind='debit',
            reference_type='microphone_conversation',reference_id=conversation.id,amount_delta=Decimal('-0.01'),
            balance_before=Decimal('10'),balance_after=Decimal('9.99'),category='microphones',description='Архив'));self.s.commit()
        result=m.purge_microphone_retention(self.s);self.s.refresh(conversation);self.s.refresh(recording)
        self.assertEqual(result,{'audio_removed':1,'transcripts_removed':1});self.assertFalse(audio.exists());self.assertFalse(recording.audio_path)
        self.assertEqual(recording.transcript,'');self.assertEqual(conversation.transcript,'');self.assertEqual(conversation.summary,'Сохранённая аналитика')
        self.assertEqual(self.s.query(m.BillingTransaction).filter_by(reference_id=conversation.id,category='microphones').count(),1)

    def test_only_admin_can_delete_conversation_and_billing_history_is_preserved(self):
        point=m.MicrophonePoint(name='Удаляемая касса');self.s.add(point);self.s.flush();now=m.datetime.utcnow()
        conversation=m.MicrophoneConversation(point_id=point.id,started_at=now,ended_at=now+timedelta(seconds=10),duration=10,
            fragment_count=1,transcript='Текст',status='processed',billing_status='paid');self.s.add(conversation);self.s.flush()
        audio=self.uploads/'delete.wav';audio.write_bytes(b'audio');recording=m.MicrophoneRecording(point_id=point.id,conversation_id=conversation.id,
            external_id='delete-1',started_at=now,audio_path=str(audio),audio_size_bytes=5,transcript='Текст',status='transcribed')
        self.s.add(recording);self.s.add(m.BillingTransaction(account_id=1,idempotency_key='microphone:delete:1',kind='debit',
            reference_type='microphone_conversation',reference_id=conversation.id,amount_delta=Decimal('-0.01'),
            balance_before=Decimal('10'),balance_after=Decimal('9.99'),category='microphones',description='Списание'));self.s.commit();conversation_id=conversation.id
        supervisor=SimpleNamespace(id=2,name='Руководитель',email='supervisor@test.local',role='supervisor')
        self.app.dependency_overrides[m.current_user]=lambda:supervisor
        self.assertEqual(self.client.delete(f'/api/microphones/conversations/{conversation_id}').status_code,403)
        self.app.dependency_overrides[m.current_user]=lambda:self.admin
        deleted=self.client.delete(f'/api/microphones/conversations/{conversation_id}')
        self.assertEqual(deleted.status_code,200,deleted.text);self.assertTrue(deleted.json()['billing_history_preserved'])
        self.assertIsNone(self.s.get(m.MicrophoneConversation,conversation_id));self.assertFalse(audio.exists())
        self.assertEqual(self.s.query(m.BillingTransaction).filter_by(reference_id=conversation_id,category='microphones').count(),1)

    def test_only_admin_can_delete_point_with_all_data_and_keep_billing_history(self):
        point=m.MicrophonePoint(name='Удаляемая точка целиком');self.s.add(point);self.s.flush();now=m.datetime.utcnow()
        conversation=m.MicrophoneConversation(point_id=point.id,started_at=now,ended_at=now+timedelta(seconds=8),duration=8,
            fragment_count=1,transcript='Текст точки',status='processed',billing_status='paid');self.s.add(conversation);self.s.flush()
        audio=self.uploads/'delete-point.wav';audio.write_bytes(b'audio');recording=m.MicrophoneRecording(point_id=point.id,conversation_id=conversation.id,
            external_id='delete-point-1',started_at=now,audio_path=str(audio),audio_size_bytes=5,transcript='Текст точки',status='transcribed')
        self.s.add(recording);self.s.add(m.BillingTransaction(account_id=1,idempotency_key='microphone:delete-point:1',kind='debit',
            reference_type='microphone_conversation',reference_id=conversation.id,amount_delta=Decimal('-0.02'),
            balance_before=Decimal('10'),balance_after=Decimal('9.98'),category='microphones',description='Списание точки'));self.s.commit()
        point_id=point.id;conversation_id=conversation.id;supervisor=SimpleNamespace(id=2,name='Руководитель',email='supervisor@test.local',role='supervisor')
        self.app.dependency_overrides[m.current_user]=lambda:supervisor
        self.assertEqual(self.client.delete(f'/api/microphones/{point_id}').status_code,403)
        self.app.dependency_overrides[m.current_user]=lambda:self.admin
        deleted=self.client.delete(f'/api/microphones/{point_id}')
        self.assertEqual(deleted.status_code,200,deleted.text);self.assertEqual(deleted.json()['conversations_deleted'],1)
        self.assertIsNone(self.s.get(m.MicrophonePoint,point_id));self.assertEqual(self.s.query(m.MicrophoneRecording).filter_by(point_id=point_id).count(),0)
        self.assertFalse(audio.exists());self.assertEqual(self.s.query(m.BillingTransaction).filter_by(reference_id=conversation_id,category='microphones').count(),1)

    def test_admin_can_disable_microphone_feature_without_deleting_points(self):
        point,token=self.create_and_activate('Отключаемая точка')
        saved=self.client.post('/api/microphones/settings',json={'enabled':False,'price_per_1000_characters':'0.05','conversation_gap_seconds':300,'speech_end_silence_seconds':4})
        self.assertEqual(saved.status_code,200,saved.text);self.assertFalse(saved.json()['enabled'])
        self.assertEqual(self.client.get('/api/microphones').status_code,404)
        self.assertEqual(self.client.post('/api/microphones/v1/heartbeat',headers={'Authorization':f'Bearer {token}'},json={}).status_code,503)
        self.assertIsNotNone(self.s.get(m.MicrophonePoint,point.id))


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

    def test_conversation_migration_adds_grouping_tables_and_recording_link(self):
        root=Path(__file__).resolve().parents[1];engine=create_engine('sqlite:///:memory:')
        modules=[]
        for filename,name in (('20261201_22_microphones.py','microphone_base_migration'),('20261201_23_microphone_conversations.py','microphone_conversation_migration')):
            spec=importlib.util.spec_from_file_location(name,root/'migrations'/'versions'/filename);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);modules.append(module)
        with engine.begin() as connection:
            connection.exec_driver_sql('CREATE TABLE settings (key VARCHAR(100) PRIMARY KEY,value TEXT NOT NULL)')
            operations=Operations(MigrationContext.configure(connection))
            with patch.object(modules[0],'op',operations): modules[0].upgrade()
            with patch.object(modules[1],'op',operations): modules[1].upgrade();modules[1].upgrade()
            inspector=inspect(connection);tables=set(inspector.get_table_names())
            self.assertTrue({'microphone_conversations','microphone_conversation_jobs'}<=tables)
            self.assertIn('conversation_id',{column['name'] for column in inspector.get_columns('microphone_recordings')})
            with patch.object(modules[1],'op',operations): modules[1].downgrade()
            self.assertFalse({'microphone_conversations','microphone_conversation_jobs'}&set(inspect(connection).get_table_names()))
        engine.dispose()

    def test_retention_settings_migration_is_repeatable(self):
        path=Path(__file__).resolve().parents[1]/'migrations'/'versions'/'20261202_25_microphone_retention.py'
        spec=importlib.util.spec_from_file_location('microphone_retention_migration',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        engine=create_engine('sqlite:///:memory:')
        with engine.begin() as connection:
            connection.exec_driver_sql('CREATE TABLE settings (key VARCHAR(100) PRIMARY KEY,value TEXT NOT NULL)')
            operations=Operations(MigrationContext.configure(connection))
            with patch.object(module,'op',operations): module.upgrade();module.upgrade()
            rows=dict(connection.exec_driver_sql('SELECT key,value FROM settings').all())
            self.assertEqual(rows['microphone_audio_retention_days'],'30');self.assertEqual(rows['microphone_transcript_retention_days'],'365')
            with patch.object(module,'op',operations): module.downgrade()
            self.assertFalse(connection.exec_driver_sql("SELECT 1 FROM settings WHERE key LIKE 'microphone_%retention_days'").first())
        engine.dispose()


if __name__=='__main__':
    unittest.main()
