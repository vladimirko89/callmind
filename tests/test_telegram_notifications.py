import asyncio
import os
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.modules.notifications import telegram as tg


class TelegramDeliveryTests(unittest.TestCase):
    def test_uncertain_delivery_is_retried_after_ten_minutes(self):
        now=datetime(2026,11,6,19,0,0)
        row=SimpleNamespace(attempts=1,status='sending',error='',available_at=now,updated_at=now)
        tg.apply_delivery_error(row,tg.TelegramError('Нет подтверждения.',uncertain=True),now)
        self.assertEqual(row.status,'uncertain')
        self.assertEqual(row.available_at,now+timedelta(minutes=10))
        self.assertIn('1/5',row.error)

    def test_uncertain_delivery_stops_after_attempt_limit(self):
        now=datetime(2026,11,6,19,0,0)
        row=SimpleNamespace(attempts=5,status='sending',error='',available_at=now,updated_at=now)
        tg.apply_delivery_error(row,tg.TelegramError('Нет подтверждения.',uncertain=True),now)
        self.assertEqual(row.status,'failed')

    def test_delivery_is_always_text_only(self):
        row=SimpleNamespace(chat_id='-1001',message='Тест',audio=True)
        result={'message_id':123}
        with patch.object(tg,'request',new=AsyncMock(return_value=result)) as request:
            self.assertEqual(asyncio.run(tg.deliver('token',row,'/tmp/record.mp3')),result)
        request.assert_awaited_once_with('token','sendMessage',{'chat_id':'-1001','text':'Тест','disable_web_page_preview':'true'})

    def test_delivery_history_is_deleted_after_thirty_days(self):
        engine=create_engine('sqlite://')
        tg.Base.metadata.create_all(engine)
        now=datetime(2026,11,6,19,0,0)
        with Session(engine) as session:
            session.add_all([
                tg.Delivery(call_id=1,trigger_id=1,notification_id=1,revision=1,chat_id='-1',message='old',created_at=now-timedelta(days=31)),
                tg.Delivery(call_id=2,trigger_id=1,notification_id=2,revision=1,chat_id='-1',message='new',created_at=now-timedelta(days=29)),
            ])
            session.commit()
            self.assertEqual(tg.cleanup_delivery_history(session,now),1)
            session.commit()
            self.assertEqual([row.call_id for row in session.query(tg.Delivery).all()],[2])
        engine.dispose()

    def test_delivery_history_keeps_only_newest_thousand_rows(self):
        engine=create_engine('sqlite://')
        tg.Base.metadata.create_all(engine)
        now=datetime(2026,11,6,19,0,0)
        with Session(engine) as session:
            session.add_all([
                tg.Delivery(call_id=i,trigger_id=1,notification_id=i,revision=1,chat_id='-1',message=str(i),created_at=now)
                for i in range(1,1006)
            ])
            session.commit()
            self.assertEqual(tg.cleanup_delivery_history(session,now),5)
            session.commit()
            rows=session.query(tg.Delivery).order_by(tg.Delivery.id).all()
            self.assertEqual(len(rows),1000)
            self.assertEqual(rows[0].call_id,6)
            self.assertEqual(rows[-1].call_id,1005)
        engine.dispose()


    def test_request_uses_only_explicit_telegram_proxy(self):
        response=SimpleNamespace(status_code=200,json=lambda:{'ok':True,'result':{'id':1}})
        client=AsyncMock()
        client.__aenter__.return_value=client
        client.post.return_value=response
        with patch.dict(os.environ,{'TELEGRAM_PROXY_URL':'http://telegram-proxy:7890'},clear=False):
            with patch.object(tg.httpx,'AsyncClient',return_value=client) as factory:
                self.assertEqual(asyncio.run(tg.request('token','getMe'))['id'],1)
        self.assertEqual(factory.call_args.kwargs['proxy'],'http://telegram-proxy:7890')

if __name__=='__main__': unittest.main()
