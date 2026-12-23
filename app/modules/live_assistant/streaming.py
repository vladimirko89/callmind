"""Two-channel PCM transport, final transcripts and advice scheduling."""
import asyncio
import json
import os
import time
from datetime import datetime
import websockets
from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from app.core.database import SessionLocal
from .auth import _live_agent_user
from .models import LiveSession


class LiveStream:
    def __init__(self, *, generate_advice, session_factory=SessionLocal):
        self.generate_advice = generate_advice
        self.session_factory = session_factory

    async def live_stream(self,ws:WebSocket,session_id:int):
        # WebSocket clients cannot set a cookie from the desktop app. The short-lived agent
        # credential is sent as a subprotocol, never as a URL query parameter.
        protocols=ws.scope.get('subprotocols') or []
        credential=next((p[6:] for p in protocols if p.startswith('agent.')),None)
        s=self.session_factory()
        try:
            user=_live_agent_user('Bearer '+(credential or ''),s)
            row=s.get(LiveSession,session_id)
            if not row or row.operator_id!=user.operator_id or row.state!='connected':
                await ws.close(code=1008); return
        except HTTPException:
            await ws.close(code=1008); return
        finally:
            s.close()
        await ws.accept(subprotocol='agent.'+credential)
        asr_url=os.getenv('LIVE_ASR_URL','ws://live-asr:8081/stream')
        last_advice=0.0
        async def read_asr(channel,asr):
            nonlocal last_advice
            async for message in asr:
                data=json.loads(message)
                if data.get('type')!='final' or not str(data.get('text') or '').strip(): continue
                text_value=str(data['text']).strip()[:1000]
                with self.session_factory() as dbs:
                    current=dbs.get(LiveSession,session_id)
                    if not current or current.state!='connected': break
                    current.transcript=(current.transcript+f'\n{channel}: {text_value}')[-20000:]
                    current.updated_at=datetime.utcnow(); dbs.commit()
                if time.monotonic()-last_advice>=15:
                    last_advice=time.monotonic()
                    asyncio.create_task(self.generate_advice(session_id))
        try:
            async with websockets.connect(asr_url,max_size=65536,proxy=None) as operator_asr, websockets.connect(asr_url,max_size=65536,proxy=None) as client_asr:
                readers=[asyncio.create_task(read_asr('Оператор',operator_asr)),asyncio.create_task(read_asr('Клиент',client_asr))]
                try:
                    while True:
                        frame=await ws.receive_bytes()
                        if len(frame)<3 or len(frame)>64001 or frame[0] not in (0,1) or len(frame)%2!=1:
                            await ws.close(code=1003); break
                        with self.session_factory() as dbs:
                            current=dbs.get(LiveSession,session_id)
                            if not current or current.state!='connected':
                                await ws.close(code=1000); break
                        await (operator_asr if frame[0]==0 else client_asr).send(frame[1:])
                except WebSocketDisconnect:
                    pass
                finally:
                    for task in readers: task.cancel()
                    await asyncio.gather(*readers,return_exceptions=True)
        except Exception as exc:
            print('Live ASR stream warning:',type(exc).__name__)
            try: await ws.close(code=1011)
            except Exception: pass
