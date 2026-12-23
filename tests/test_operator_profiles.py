import os
import asyncio
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault('DATABASE_URL','sqlite:////tmp/callmind_operator_profile_tests.sqlite3')
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app import main as m


class OperatorProfileTests(unittest.TestCase):
    def setUp(self):
        m._API_CACHE.clear()
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        m.Base.metadata.create_all(self.engine)
        self.session=Session(self.engine)
        self.session.add_all([m.Operator(id=1,name='Анна',extension='101'),m.Operator(id=2,name='Борис',extension='102')])
        self.session.commit()
        m.app.dependency_overrides[m.db]=lambda:self.session
        m.app.dependency_overrides[m.current_user]=lambda:SimpleNamespace(id=1,role='admin')
        self.client=TestClient(m.app)

    def tearDown(self):
        m._API_CACHE.clear(); m.app.dependency_overrides.clear(); self.client.close(); self.session.close(); self.engine.dispose()

    def test_admin_save_enqueues_selected_operators(self):
        before=self.client.get('/api/dashboard')
        self.assertEqual(before.status_code,200,before.text)
        self.assertFalse(any(x['operator_profile_enabled'] for x in before.json()['operators']))
        response=self.client.post('/api/operator-profile-settings',json={
            'enabled':True,'call_limit':100,'operator_ids':[1,2],
            'batch_prompt':m.OPERATOR_PROFILE_BATCH_PROMPT_DEFAULT,
            'synthesis_prompt':m.OPERATOR_PROFILE_SYNTHESIS_PROMPT_DEFAULT,
        })
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['queued'],2)
        self.assertEqual(self.session.query(m.OperatorProfileJob).count(),2)
        self.assertEqual(self.session.query(m.OperatorProfile).filter_by(status='queued').count(),2)
        settings=self.client.get('/api/operator-profile-settings')
        self.assertEqual(settings.status_code,200,settings.text)
        self.assertEqual(settings.json()['operator_ids'],[1,2])
        self.assertEqual(settings.json()['call_limit'],100)
        after=self.client.get('/api/dashboard')
        self.assertEqual(after.status_code,200,after.text)
        self.assertTrue(all(x['operator_profile_enabled'] for x in after.json()['operators']))

    def test_dashboard_marks_only_connected_operator_and_hides_badge_when_feature_is_off(self):
        self.session.add_all([
            m.Setting(key='operator_profile_enabled',value='1'),
            m.Setting(key='operator_profile_operator_ids',value='[1]'),
        ]); self.session.commit()
        connected={x['id']:x['operator_profile_enabled'] for x in self.client.get('/api/dashboard').json()['operators']}
        self.assertEqual(connected,{1:True,2:False})
        self.session.get(m.Setting,'operator_profile_enabled').value='0'; self.session.commit(); m._API_CACHE.clear()
        disabled={x['id']:x['operator_profile_enabled'] for x in self.client.get('/api/dashboard').json()['operators']}
        self.assertEqual(disabled,{1:False,2:False})

    def test_only_admin_can_open_profile_settings(self):
        m.app.dependency_overrides[m.current_user]=lambda:SimpleNamespace(id=2,role='supervisor')
        self.assertEqual(self.client.get('/api/operator-profile-settings').status_code,403)

    def test_final_profile_requires_three_supported_calls(self):
        raw={'summary':'Итог','strengths':[
            {'title':'Подтверждено','description':'Повторяется','confidence':'high','call_ids':[1,2,3]},
            {'title':'Единично','description':'Мало данных','confidence':'high','call_ids':[1,2]},
            {'title':'Выдумано','description':'Нет в источнике','confidence':'high','call_ids':[1,2,99]},
        ]}
        result=m._validated_operator_profile(raw,{1,2,3})
        self.assertEqual([x['title'] for x in result['strengths']],['Подтверждено'])

    def test_ten_new_processed_calls_enqueue_refresh(self):
        self.session.add_all([
            m.Setting(key='operator_profile_enabled',value='1'),
            m.Setting(key='operator_profile_operator_ids',value='[1]'),
            m.OperatorProfile(operator_id=1,status='ready',last_call_id=0,profile_json='{}'),
        ])
        calls=[]
        for call_id in range(1,11):
            calls.append(m.Call(id=call_id,external_id=f'call-{call_id}',operator_id=1,started_at=datetime(2026,11,call_id),
                                transcript='Содержательный разговор',status='processed',analysis_progress=100,analysis_version=4))
        self.session.add_all(calls); self.session.commit()
        m.maybe_enqueue_operator_profile_refresh(self.session,calls[-1]); self.session.commit()
        job=self.session.query(m.OperatorProfileJob).filter_by(operator_id=1).one()
        self.assertEqual(job.reason,'new_calls')
        self.assertEqual(job.status,'queued')

    def test_worker_builds_evidence_based_profile(self):
        calls=[]
        for call_id in range(1,7):
            calls.append(m.Call(id=call_id,external_id=f'profile-{call_id}',operator_id=1,started_at=datetime(2026,11,call_id),
                                transcript=f'Оператор уточнил заказ номер {call_id}',status='processed',analysis_progress=100,analysis_version=4))
        profile=m.OperatorProfile(operator_id=1,status='processing',requested_limit=100)
        job=m.OperatorProfileJob(operator_id=1,status='processing',requested_limit=100,generation=1)
        self.session.add_all(calls+[profile,job]); self.session.commit()
        batch_result={'observations':[{'kind':'strength','title':'Уточняет заказ','description':'Повторяющееся действие',
                                      'call_ids':[1,2,3],'evidence':[{'call_id':1,'quote':'Оператор уточнил заказ номер 1'}]}]}
        final_result={'summary':'Оператор системно уточняет детали заказа.','strengths':[{'title':'Уточнение деталей','description':'Подтверждено несколькими звонками','confidence':'high','call_ids':[1,2,3]}],
                      'risks':[],'features':[],'recommendations':[]}
        ai=AsyncMock(side_effect=[batch_result,final_result])
        with patch.object(m.operator_profiles,'_operator_profile_ai',ai),patch.object(m.asyncio,'sleep',AsyncMock()):
            asyncio.run(m._build_operator_profile(self.session,job,1))
        saved=self.session.query(m.OperatorProfile).filter_by(operator_id=1).one()
        self.assertEqual(saved.status,'ready')
        self.assertEqual(saved.sample_size,6)
        self.assertEqual(saved.last_call_id,6)
        self.assertEqual(self.session.query(m.OperatorProfileJob).count(),0)
        self.assertEqual(m.json.loads(saved.profile_json)['strengths'][0]['call_ids'],[1,2,3])


if __name__=='__main__': unittest.main()
