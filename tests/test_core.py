import os
import unittest
from datetime import datetime, timedelta
from uuid import uuid4

os.environ.setdefault('DATABASE_URL','sqlite:////tmp/call_analytics_tests.sqlite3')
from app.main import Call, MangoWebhookEvent, SessionLocal, call_recording_exists, is_analysis_ready, normalize_topic, object_list, operator_analysis_enabled, parse_money, parse_number, purge_service_history, require_object, activity_from_path, selected_operator_ids

class CoreHelpersTest(unittest.TestCase):
    def test_money_formats(self):
        self.assertEqual(parse_money('15 000 руб.'),15000)
        self.assertEqual(parse_money('12 500,50'),12500.5)
        self.assertEqual(parse_money('-100'),0)
        self.assertEqual(parse_money('не указана'),0)

    def test_signed_number(self):
        self.assertEqual(parse_number('-2'),-2)

    def test_ai_root_must_be_object(self):
        with self.assertRaises(RuntimeError): require_object('not an object')

    def test_topic_normalization(self):
        self.assertEqual(normalize_topic('жалоба на обслуживание'),'Жалоба / претензия')

    def test_invalid_nested_items_are_ignored(self):
        self.assertEqual(object_list([{'match':True},'bad',7]),[{'match':True}])

    def test_activity_path_classification(self):
        self.assertEqual(activity_from_path('/app/calls'),('open_section','calls','',''))
        self.assertEqual(activity_from_path('/app/calls/123'),('open_call','calls','call','123'))
        self.assertEqual(activity_from_path('/app/analytics/operator/25'),('open_operator','operators','operator','25'))

    def test_operator_analysis_switch(self):
        class FakeSession:
            def __init__(self,value): self.value=value
            def get(self,model,operator_id):
                return None if self.value is None else type('OperatorRow',(),{'analysis_enabled':self.value})()
        self.assertTrue(operator_analysis_enabled(FakeSession(True),12))
        self.assertFalse(operator_analysis_enabled(FakeSession(False),12))
        self.assertFalse(operator_analysis_enabled(FakeSession(None),12))
        self.assertTrue(operator_analysis_enabled(FakeSession(False),None))

    def test_selected_operators_only_include_enabled_rows(self):
        class ScalarRows:
            def all(self): return [2,7]
        class FakeSession:
            def scalars(self,statement): return ScalarRows()
        self.assertEqual(selected_operator_ids(FakeSession()),{2,7})

    def test_unfinished_call_is_not_ready_for_conversion_metrics(self):
        queued=type('CallRow',(),{'status':'queued','analysis_progress':3,'analysis_version':1,'transcript':'','target':True})()
        processed=type('CallRow',(),{'status':'processed','analysis_progress':100,'analysis_version':4,'transcript':'текст','target':True})()
        self.assertFalse(is_analysis_ready(queued))
        self.assertTrue(is_analysis_ready(processed))

    def test_ready_state_does_not_read_large_transcript(self):
        processed=type('CallRow',(),{'status':'processed','analysis_progress':100,'analysis_version':4})()
        self.assertTrue(is_analysis_ready(processed))

    def test_service_retention_only_removes_old_completed_webhooks(self):
        prefix=f'test-retention-{uuid4()}'
        session=SessionLocal()
        try:
            old=datetime.utcnow()-timedelta(days=91)
            session.add_all([
                MangoWebhookEvent(dedup_key=prefix+'-old-done',recording_id='',event_type='test',event_at=old,received_at=old,status='done'),
                MangoWebhookEvent(dedup_key=prefix+'-old-pending',recording_id='',event_type='test',event_at=old,received_at=old,status='pending'),
                MangoWebhookEvent(dedup_key=prefix+'-recent-done',recording_id='',event_type='test',event_at=datetime.utcnow(),received_at=datetime.utcnow(),status='done'),
            ])
            session.commit()
            self.assertGreaterEqual(purge_service_history(session),1)
            statuses={row.dedup_key:row.status for row in session.query(MangoWebhookEvent).filter(MangoWebhookEvent.dedup_key.like(prefix+'%')).all()}
            self.assertNotIn(prefix+'-old-done',statuses)
            self.assertEqual(statuses[prefix+'-old-pending'],'pending')
            self.assertEqual(statuses[prefix+'-recent-done'],'done')
        finally:
            session.query(MangoWebhookEvent).filter(MangoWebhookEvent.dedup_key.like(prefix+'%')).delete(synchronize_session=False)
            session.commit()
            session.close()

    def test_recording_deduplication_selects_only_call_id(self):
        class FakeSession:
            def scalar(self,statement):
                selected=list(statement.selected_columns)
                self.assertion=(len(selected),selected[0].key)
                return 42
        session=FakeSession()
        self.assertTrue(call_recording_exists(session,'recording-42'))
        self.assertEqual(session.assertion,(1,Call.id.key))

if __name__=='__main__': unittest.main()
