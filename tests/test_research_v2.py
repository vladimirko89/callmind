import asyncio
import json
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import select, func, insert
import test_research_reports as fixtures
from app import main as m, research_v2 as v2, research_pipeline as pipeline


def result(cid, name='МРТ сердца', quote='Клиент отказался из-за высокой цены.', verdict='match'):
    return {'call_id':cid, 'verdict':verdict, 'reason':'Подтверждённый ответ на вопрос',
        'facts':[{'name':name,'reason':'Подтверждено разговором','evidence':quote,'confidence':.95}] if verdict=='match' else [],'context':[]}


class ResearchV2PureTests(unittest.TestCase):
    def test_additive_migration_preserves_existing_report_and_is_repeatable(self):
        import importlib.util
        from pathlib import Path
        from sqlalchemy import create_engine
        from alembic.operations import Operations
        from alembic.migration import MigrationContext
        engine=create_engine('sqlite://')
        with engine.begin() as conn:
            conn.exec_driver_sql('CREATE TABLE research_reports(id INTEGER PRIMARY KEY, name TEXT)')
            conn.exec_driver_sql('CREATE TABLE research_report_calls(id INTEGER PRIMARY KEY)')
            conn.exec_driver_sql("INSERT INTO research_reports VALUES(1,'Существующий оплаченный отчёт')")
            path=Path(m.__file__).resolve().parents[1]/'migrations/versions/20261220_32_research_answer.py'
            spec=importlib.util.spec_from_file_location('research_v2_migration_test',path)
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            module.op=Operations(MigrationContext.configure(conn));module.upgrade();module.upgrade()
            self.assertEqual(conn.exec_driver_sql('SELECT name,pipeline_version FROM research_reports').one(),('Существующий оплаченный отчёт',1))
            conn.exec_driver_sql('UPDATE research_reports SET pipeline_version=2')
            with self.assertRaises(RuntimeError):module.downgrade()
        engine.dispose()

    def test_fragmentation_covers_every_character_with_bounded_overlap(self):
        text=''.join(chr(0x400+(i%200)) for i in range(45000)); cursor=0; fragments=[]
        while cursor<len(text):
            part,next_cursor=v2.next_fragment(text,cursor); fragments.append((cursor,part)); self.assertLessEqual(len(part),v2.CHUNK_CHARS)
            self.assertGreater(next_cursor,cursor); cursor=next_cursor
        rebuilt=fragments[0][1]+''.join(part[v2.CHUNK_OVERLAP:] for _,part in fragments[1:])
        self.assertEqual(rebuilt,text)

    def test_quote_failure_is_not_irrelevant_and_yo_punctuation_are_supported(self):
        self.assertTrue(v2.supported('Приём — завтра!','Прием завтра, пожалуйста'))
        with self.assertRaisesRegex(ValueError,'Цитата'):
            v2.parse_result(result(1,quote='Выдуманная цитата'), 'Настоящий текст разговора')

    def test_multilabel_duplicate_normalization_and_insufficient_are_distinct(self):
        raw=result(1); raw['facts'] += [dict(raw['facts'][0],name='МРТ  сердца'),dict(raw['facts'][0],name='КТ сердца')]
        value=v2.parse_result(raw,'Клиент отказался из-за высокой цены.')
        self.assertEqual([x['name'] for x in value['facts']],['МРТ сердца','КТ сердца'])
        low=result(1);low['facts'][0]['confidence']=.4
        self.assertEqual(v2.parse_result(low,'Клиент отказался из-за высокой цены.')['verdict'],'insufficient')
        self.assertEqual(v2.parse_result(result(1,verdict='irrelevant'),'текст')['verdict'],'irrelevant')

    def test_prompt_is_question_driven_and_has_no_discovery(self):
        prompt=v2.make_prompt('Топ-10 услуг, которые не оказываем',{},[{'call_id':1,'mode':'full','content':'Текст'}])
        self.assertIn('название конкретной услуги',prompt)
        self.assertIn('нет свободного времени',prompt)
        self.assertEqual(v2.top_limit('Топ-10 услуг'),10)
        with self.assertRaises(ValueError): v2.make_prompt('Вопрос',{},[{'content':'x'*100000}])


class ResearchV2Tests(unittest.TestCase):
    setUp=fixtures.ResearchApiTests.setUp
    tearDown=fixtures.ResearchApiTests.tearDown
    create=fixtures.ResearchApiTests.create
    preview=fixtures.ResearchApiTests.preview

    def step(self,rid,reply):
        self.s.expire_all(); report=self.s.get(m.ResearchReport,rid)
        async def fake(*args):
            return reply(*args) if callable(reply) else reply
        with patch.object(m.research_engine,'_research_ai',side_effect=fake): asyncio.run(m.research_pipeline.step(self.s,report))
        self.s.expire_all()

    def test_complete_research_no_category_stage_no_extra_charge(self):
        created,payload=self.create();rid=created['report']['id']
        self.assertEqual(created['report']['pipeline_version'],2)
        self.assertEqual(created['report']['status'],'classification_queued')
        self.step(rid,{'results':[result(1),result(2,verdict='irrelevant')]})
        self.assertEqual(self.s.get(m.ResearchReport,rid).status,'summarizing')
        self.step(rid,{'summary':'Прямой ответ','findings':['МРТ сердца'],'recommendations':[],'limitations':[]})
        report=self.s.get(m.ResearchReport,rid);self.assertEqual(report.status,'ready')
        self.assertEqual(report.processed_count,2);self.assertEqual(report.relevant_count,1)
        self.assertEqual(report.discovery_sample_size,0)
        self.s.refresh(self.account);self.assertEqual(self.account.balance,Decimal('999.625000'));self.assertEqual(self.account.used_seconds,321)
        self.assertEqual(self.s.scalar(select(func.count()).select_from(m.BillingTransaction)),1)
        data=self.client.get(f'/api/research/{rid}').json()['analytics']
        self.assertEqual(data['irrelevant'],1);self.assertEqual(data['insufficient'],0)
        self.assertEqual(data['categories'][0]['name'],'МРТ сердца')
        key=data['categories'][0]['key'];calls=self.client.get(f'/api/research/{rid}/calls?category_key={key}').json()
        self.assertEqual(calls['total'],1);self.assertEqual(calls['items'][0]['facts'][0]['name'],'МРТ сердца')
        replay=self.client.post('/api/research',json=payload).json();self.assertTrue(replay['replayed'])
        self.assertEqual(self.s.scalar(select(func.count()).select_from(m.BillingTransaction)),1)

    def test_quote_failures_retry_only_failed_call_and_refund_once(self):
        created,_=self.create();rid=created['report']['id']
        self.step(rid,{'results':[result(1),result(2,quote='несуществующая цитата')]})
        rows=self.s.scalars(select(m.ResearchReportCall).where(m.ResearchReportCall.research_report_id==rid).order_by(m.ResearchReportCall.source_call_id)).all()
        self.assertEqual([x.status for x in rows],['done','queued'])
        self.assertIsNone(rows[1].relevant)
        for _ in range(m.RESEARCH_MAX_ATTEMPTS-1):
            rows[1].available_at=datetime.utcnow()-timedelta(seconds=1);self.s.commit()
            self.step(rid,{'results':[result(2,quote='несуществующая цитата')]})
        self.step(rid,{'summary':'Часть данных готова'})
        report=self.s.get(m.ResearchReport,rid);self.assertEqual(report.status,'ready_partial');self.assertEqual(report.failed_count,1)
        self.s.refresh(self.account);self.assertEqual(self.account.balance,Decimal('999.850000'))
        m._settle_research_order(self.s,report);self.s.commit();self.s.refresh(self.account)
        self.assertEqual(self.account.balance,Decimal('999.850000'))
        self.assertEqual(self.s.scalar(select(func.count()).select_from(m.BillingTransaction)),2)

    def test_long_call_retains_middle_and_resumes_using_snapshot(self):
        text=('Начало разговора. '*650)+'Середина: МРТ сердца не оказываем. '+('Обсуждение деталей. '*650)+'В конце уточнили: МРТ сердца всё-таки оказываем.'
        self.s.get(m.Call,1).transcript=text;self.s.commit();created,_=self.create();rid=created['report']['id']
        submitted=[]
        def responder(s,stage,system,prompt):
            jobs=json.loads(prompt.split('ДАННЫЕ: ',1)[1]);submitted.extend(jobs)
            return {'results':[result(j['call_id'],verdict='irrelevant') for j in jobs]}
        self.step(rid,responder)
        item=self.s.scalar(select(m.ResearchReportCall).where(m.ResearchReportCall.research_report_id==rid,m.ResearchReportCall.source_call_id==1))
        state=self.s.get(m.ResearchAnalysis,item.id);self.assertGreater(state.cursor,0);self.assertEqual(item.status,'queued')
        self.s.get(m.Call,1).transcript='Транскрипт изменился после начала исследования';self.s.commit()
        for _ in range(10):
            if self.s.get(m.ResearchReport,rid).status=='summarizing':break
            self.step(rid,responder)
        self.assertEqual(self.s.get(m.ResearchReport,rid).processed_count,2)
        parts=[j['content'] for j in submitted if j['call_id']==1 and j['mode']=='fragment']
        self.assertEqual(parts[0]+''.join(x[v2.CHUNK_OVERLAP:] for x in parts[1:]),text)
        self.assertTrue(any(j['mode']=='reconcile' for j in submitted))
        self.assertEqual(self.s.get(m.ResearchAnalysis,item.id).snapshot_text,'')

    def test_cancel_during_inflight_ai_cannot_resurrect_or_charge(self):
        created,_=self.create();rid=created['report']['id']
        def cancelled(*args):
            reply=self.client.delete(f'/api/research/{rid}');self.assertEqual(reply.status_code,200)
            return {'results':[result(1),result(2,verdict='irrelevant')]}
        self.step(rid,cancelled)
        self.assertIsNone(self.s.get(m.ResearchReport,rid));self.s.refresh(self.account)
        self.assertEqual(self.account.balance,Decimal('1000.000000'))
        self.assertEqual(self.s.scalar(select(func.count()).select_from(m.ResearchFinding)),0)
        self.assertEqual(self.s.scalar(select(func.count()).select_from(m.ResearchAnalysis)),0)

    def test_expired_request_cannot_overwrite_newer_lease(self):
        created,_=self.create();rid=created['report']['id']
        def reclaimed(*args):
            report=self.s.get(m.ResearchReport,rid)
            report.generation+=1;report.stage='Новая попытка после восстановления';self.s.commit()
            return {'results':[result(1),result(2,verdict='irrelevant')]}
        self.step(rid,reclaimed)
        self.assertEqual(self.s.get(m.ResearchReport,rid).stage,'Новая попытка после восстановления')
        self.assertEqual(self.s.scalar(select(func.count()).select_from(m.ResearchFinding)),0)
        self.assertEqual(self.s.scalar(select(func.count()).select_from(m.BillingTransaction)),1)

    def test_summary_retry_never_creates_second_debit(self):
        created,_=self.create();rid=created['report']['id']
        self.step(rid,{'results':[result(1),result(2,verdict='irrelevant')]})
        def unavailable(*args):raise RuntimeError('Synthetic timeout')
        self.step(rid,unavailable)
        self.assertEqual(self.s.get(m.ResearchReport,rid).status,'ready_partial')
        retry=self.client.post(f'/api/research/{rid}/retry',json={});self.assertEqual(retry.status_code,200,retry.text)
        self.assertEqual(retry.json()['report']['status'],'summarizing')
        self.step(rid,{'summary':'Итог готов'})
        self.assertEqual(self.s.get(m.ResearchReport,rid).status,'ready')
        self.s.refresh(self.account);self.assertEqual(self.account.balance,Decimal('999.625000'))
        self.assertEqual(self.s.scalar(select(func.count()).select_from(m.BillingTransaction)),1)

    def test_filters_quote_and_snapshot_are_identical(self):
        a=self.s.get(m.Call,1);a.direction='incoming';a.target=True;a.conversion_success=False;a.emotion_score=-1;a.topic='Диагностика';a.upsell_offered=False;a.upsell_success=False
        b=self.s.get(m.Call,2);b.target=False;b.conversion_success=True;b.emotion_score=1;b.direction='outgoing';self.s.commit()
        self.payload.update(direction='incoming',target='true',conversion='false',emotion='negative',topic='Диагностика',min_duration=50,max_duration=70,upsell_offered='false',upsell_success='false',q='высокой цены')
        preview=self.preview();self.assertEqual(preview['call_count'],1);self.assertEqual(preview['seconds'],60);self.assertEqual(preview['amount'],.15)
        created,_=self.create();rid=created['report']['id']
        ids=self.s.scalars(select(m.ResearchReportCall.source_call_id).where(m.ResearchReportCall.research_report_id==rid)).all();self.assertEqual(ids,[1])
        detail=self.client.get(f'/api/research/{rid}').json();self.assertEqual(detail['filters']['conversion'],'false')

    def test_changed_filters_invalidate_price_consent(self):
        quote=self.preview()
        response=self.client.post('/api/research',json={**self.payload,'min_duration':1,'scope_hash':quote['scope_hash'],'quote_hash':quote['quote_hash'],'idempotency_key':'changed-filters-00000001'})
        self.assertEqual(response.status_code,409);self.s.refresh(self.account);self.assertEqual(self.account.balance,Decimal('1000'))

    def test_10000_calls_global_counts_no_batch_top_truncation(self):
        created,_=self.create();rid=created['report']['id'];report=self.s.get(m.ResearchReport,rid)
        now=datetime.utcnow()
        entries=[dict(id=10000+i,research_report_id=rid,source_call_id=100000+i,source_started_at=now,operator_id=1,operator_name='Оператор Один',duration_seconds=60,status='done',relevant=True) for i in range(10000)]
        self.s.execute(insert(m.ResearchReportCall),entries)
        self.s.execute(insert(m.ResearchAnalysis),[dict(item_id=10000+i,stage='done',verdict='match') for i in range(10000)])
        self.s.execute(insert(m.ResearchFinding),[dict(report_id=rid,item_id=10000+i,label_key=v2.label_key('Услуга '+str(i%37)),label='Услуга '+str(i%37),reason='Причина',evidence='Подтверждённая цитата',confidence=.9) for i in range(10000)])
        self.s.commit();data=pipeline.analytics(self.s,report)
        self.assertEqual(data['processed'],10000);self.assertEqual(data['relevant'],10000)
        self.assertEqual(sum(x['count'] for x in data['categories']),10000)
        self.assertEqual(data['categories'][0]['count'],271);self.assertEqual(data['category_count'],37)
        self.assertLess(len(v2.summary_prompt(report.question,data)),v2.MAX_PROMPT_CHARS)
        page=self.client.get(f'/api/research/{rid}/results?page_size=10&page=4').json();self.assertEqual(len(page['items']),7)
