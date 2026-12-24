"""Live HTTP/WS contracts and persistence, with local ASR/provider substitutes."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import jwt
import pytest
from docx import Document
from fastapi import FastAPI, WebSocketDisconnect
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas
from sqlalchemy import select, func

from app.core.config import SECRET
from app.core.database import db
from app.models import User, Operator
from app.modules.identity.auth import phash
from app.modules.live_assistant import advice, streaming
from app.modules.live_assistant.advice import LiveAdvice
from app.modules.live_assistant.api import create_router
from app.modules.live_assistant.auth import LiveAgentAuth
from app.modules.live_assistant.events import handle_live_mango_event
from app.modules.live_assistant.models import LiveSession, LiveKnowledgeDocument, LiveKnowledgeChunk
from app.modules.live_assistant.streaming import LiveStream
from app.modules.settings.service import setset
from test_reports_module import reports


@pytest.fixture
def live(reports):
    from app import main as m
    with reports.sessions() as s:
        op = s.get(Operator, reports.ids.anna); op.extension = '401'
        user = s.scalar(select(User).where(User.role == 'analyst'))
        user.operator_id = op.id; user.password_hash = phash('live-test-password')
        s.commit(); uid = user.id
    attempts = {}
    auth = LiveAgentAuth(login_rate_key=m._login_rate_key, login_attempts=attempts)
    service = LiveAdvice(session_factory=reports.sessions)
    stream = LiveStream(generate_advice=AsyncMock(), session_factory=reports.sessions)
    app = FastAPI(); app.include_router(create_router(auth, stream))
    def session_dependency():
        with reports.sessions() as s: yield s
    app.dependency_overrides[db] = session_dependency
    client = TestClient(app); client.cookies.set('session', reports.tokens['admin'])
    credential = jwt.encode({'sub':str(uid), 'purpose':'live-agent',
                             'exp':datetime.now(timezone.utc)+timedelta(hours=12)}, SECRET, algorithm='HS256')
    try:
        yield SimpleNamespace(client=client, sessions=reports.sessions, tokens=reports.tokens, uid=uid,
                              op=reports.ids.anna, credential=credential, auth=auth, attempts=attempts,
                              service=service, stream=stream)
    finally: client.close()


def session(live, **values):
    with live.sessions() as s:
        row = LiveSession(call_id='call-'+str(s.scalar(select(func.count(LiveSession.id)))),
                          entry_id='entry', operator_id=live.op, **values)
        s.add(row); s.commit(); return row.id


def upload(live, name='guide.txt', content='Доставка осуществляется бесплатно в течение недели.'):
    if isinstance(content, str): content = content.encode('utf-8-sig')
    return live.client.post('/api/live/knowledge', files={'file':(name, content)})


def test_disabled_live_rejects_browser_desktop_and_new_mango_sessions(live):
    with live.sessions() as s:
        setset(s,'live_enabled','0');s.commit()
    assert live.client.get('/api/live/active').status_code==404
    assert live.client.get('/api/live/agent/active',headers={'Authorization':'Bearer '+live.credential}).status_code==404
    assert live.client.post('/api/live/agent/login',json={'email':'analyst@example.test','password':'live-test-password'}).status_code==404
    assert live.client.post('/api/live/agent/audio-activity',json={'active':True},headers={'Authorization':'Bearer '+live.credential}).status_code==404
    assert live.client.get('/api/live/knowledge').status_code==404
    with pytest.raises(WebSocketDisconnect):
        with live.client.websocket_connect('/api/live/stream/1',subprotocols=['agent.'+live.credential]): pass
    with live.sessions() as s:
        result=handle_live_mango_event(s,{'call_id':'disabled-call','state':'connected'})
        assert result=={'ok':True,'ignored':True}
        assert s.scalar(select(func.count(LiveSession.id)))==0


def test_aliases_models_and_shared_web_login_window():
    from app import main as m, models, live_assistant as legacy
    from app.modules.live_assistant import protocol, retrieval
    from app.modules.telephony.live import handle_live_mango_event as old_event
    assert m.live_agent_auth.login_attempts is m._LOGIN_ATTEMPTS
    assert m.live_agent_auth.login_rate_key is m._login_rate_key
    assert m.live_streaming.generate_advice == m._live_generate_advice
    assert old_event is handle_live_mango_event is m.handle_live_mango_event
    assert legacy.chunks is retrieval.chunks and legacy.retrieve is retrieval.retrieve
    assert legacy.mango_state is protocol.mango_state and legacy.mango_parties is protocol.mango_parties
    for model in (LiveSession, LiveKnowledgeDocument, LiveKnowledgeChunk):
        assert getattr(models, model.__name__) is getattr(m, model.__name__) is model


def test_login_rate_limit_reset_and_account_mapping(live):
    payload = {'email':' ANALYST@example.test ', 'password':'wrong'}
    for _ in range(10): assert live.client.post('/api/live/agent/login', json=payload).status_code == 401
    assert live.client.post('/api/live/agent/login', json=payload).status_code == 429
    key = next(iter(live.attempts)); live.attempts[key] = [0]
    response = live.client.post('/api/live/agent/login', json={**payload, 'password':'live-test-password'})
    assert response.status_code == 200 and response.json()['operator_id'] == live.op
    claims = jwt.decode(response.json()['token'], SECRET, algorithms=['HS256'])
    assert claims['sub'] == str(live.uid) and claims['purpose'] == 'live-agent'
    assert 43190 <= claims['exp']-datetime.now(timezone.utc).timestamp() <= 43200
    assert key not in live.attempts
    for active, operator in [(False, live.op), (True, None)]:
        with live.sessions() as s:
            user = s.get(User, live.uid); user.active = active; user.operator_id = operator; s.commit()
        assert live.client.post('/api/live/agent/login', json={**payload, 'password':'live-test-password'}).status_code == 403


def test_active_views_keep_desktop_and_browser_state_filters(live):
    session(live, state='connected', updated_at=datetime.utcnow()-timedelta(hours=5))
    headers = {'Authorization':'Bearer '+live.credential}
    assert live.client.get('/api/live/agent/active', headers=headers).json() == {'active':False}
    assert live.client.get('/api/live/active').json() == {'active':False, 'mapped':False}
    held = session(live, state='onhold', updated_at=datetime.utcnow()-timedelta(minutes=1), transcript='Клиент: доставка',
                   advice='Уточните адрес [1]', sources_json='[{"name":"guide.txt","document_id":1}]')
    ended = session(live, state='disconnected')
    desktop = live.client.get('/api/live/agent/active', headers=headers).json()
    assert desktop['id'] == held and desktop['active'] is False and desktop['state'] == 'onhold'
    assert desktop['sources'] == [{'name':'guide.txt','document_id':1}]
    live.client.cookies.set('session', live.tokens['analyst'])
    browser = live.client.get('/api/live/active').json()
    assert browser['id'] == ended and browser['mapped'] is True and browser['state'] == 'disconnected'
    live.client.cookies.clear()
    assert live.client.get('/api/live/active').status_code == 401
    assert live.client.get('/api/live/agent/active').status_code == 401
    assert live.client.get('/api/live/agent/active', headers={'Authorization':'Bearer '+live.tokens['analyst']}).status_code == 401
    with live.sessions() as s:
        s.get(User, live.uid).active = False; s.commit()
    assert live.client.get('/api/live/agent/active', headers=headers).status_code == 403


def test_knowledge_formats_chunks_catalog_and_delete(live):
    docx = BytesIO(); document = Document(); document.add_paragraph('Delivery is free.'); document.save(docx)
    pdf = BytesIO(); writer = canvas.Canvas(pdf); writer.drawString(20, 700, 'Delivery is free.'); writer.save()
    cases = [('guide.txt', 'Доставка '+('бесплатная доставка. '*120)), ('guide.md','# Доставка бесплатно'),
             ('guide.docx',docx.getvalue()), ('guide.pdf',pdf.getvalue())]
    ids = []
    for name, content in cases:
        response = upload(live, name, content); assert response.status_code == 200, response.text
        ident = response.json()['id']; ids.append(ident)
        with live.sessions() as s:
            doc = s.get(LiveKnowledgeDocument, ident)
            parts = s.scalars(select(LiveKnowledgeChunk).where(LiveKnowledgeChunk.document_id==ident)
                              .order_by(LiveKnowledgeChunk.ordinal)).all()
            assert parts and [p.ordinal for p in parts] == list(range(len(parts)))
            assert all(p.text in ' '.join(doc.text.split()) and len(p.text)<=850 for p in parts)
    listing = live.client.get('/api/live/knowledge').json()
    assert [row['id'] for row in listing] == ids[::-1]
    assert all(row['characters']>0 and row['created_at'] for row in listing)
    for ident in ids:
        assert live.client.delete(f'/api/live/knowledge/{ident}').json() == {'ok':True}
    with live.sessions() as s:
        assert s.scalar(select(func.count(LiveKnowledgeDocument.id))) == 0
        assert s.scalar(select(func.count(LiveKnowledgeChunk.id))) == 0
    assert live.client.delete(f'/api/live/knowledge/{ids[0]}').status_code == 404


def test_knowledge_rejects_bad_documents_and_non_admins(live):
    for name, content, status in [('guide.exe',b'no',422),('guide.txt',b'x'*(2*1024*1024+1),413),
                                 ('guide.txt',b'\xff',422),('guide.pdf',b'broken',422),('guide.docx',b'broken',422),
                                 ('guide.md',b' \n ',422),('guide.txt',b'x'*200001,413)]:
        assert upload(live, name, content).status_code == status
    live.client.cookies.set('session', live.tokens['analyst'])
    assert live.client.get('/api/live/knowledge').status_code == 403
    assert upload(live).status_code == 403
    assert live.client.delete('/api/live/knowledge/1').status_code == 403
    live.client.cookies.clear()
    assert live.client.get('/api/live/knowledge').status_code == 401
    with live.sessions() as s: assert s.scalar(select(func.count(LiveKnowledgeDocument.id))) == 0


def test_advice_retrieves_sources_limits_output_and_persists(live, monkeypatch):
    doc_id = upload(live).json()['id']
    upload(live, 'unrelated.txt', 'Автомобиль синего цвета.')
    ident = session(live, transcript='x'*3000+'\nКлиент: доставка бесплатно?')
    tracked = AsyncMock(return_value=httpx.Response(200, request=httpx.Request('POST','https://example.test'),
                        json={'choices':[{'message':{'content':'  '+('Совет [1]. '*120)+'  '}}]}))
    monkeypatch.setattr(advice.deepseek_budget, 'tracked_post', tracked)
    asyncio.run(live.service._live_generate_advice(ident))
    args, kwargs = tracked.call_args
    assert args[1:3] == ('live_assistant', None)
    assert kwargs['json']['model'] == 'deepseek-v4-flash' and kwargs['json']['thinking'] == {'type':'disabled'}
    prompt = kwargs['json']['messages'][1]['content']
    assert '[1] guide.txt:' in prompt and 'unrelated.txt' not in prompt
    assert len(prompt.split('Последний разговор:\n')[1]) == 2000
    with live.sessions() as s:
        row = s.get(LiveSession, ident)
        assert len(row.advice) == 1000 and row.transcript.endswith('доставка бесплатно?')
        assert json.loads(row.sources_json) == [{'name':'guide.txt','document_id':doc_id}]


def test_advice_skips_ineligible_sessions_and_survives_provider_error(live, monkeypatch):
    tracked = AsyncMock(side_effect=httpx.ConnectError('test provider unavailable'))
    monkeypatch.setattr(advice.deepseek_budget, 'tracked_post', tracked)
    ident = session(live, transcript='доставка бесплатно')
    for target in [999999, session(live, state='onhold', transcript='доставка'), session(live, transcript=''), ident]:
        asyncio.run(live.service._live_generate_advice(target))
    tracked.assert_not_called()
    upload(live)
    with live.sessions() as s: setset(s, 'deepseek_api_key', ''); s.commit()
    asyncio.run(live.service._live_generate_advice(ident)); tracked.assert_not_called()
    with live.sessions() as s: setset(s, 'deepseek_api_key', 'test-key'); s.commit()
    asyncio.run(live.service._live_generate_advice(ident)); tracked.assert_awaited_once()
    with live.sessions() as s:
        row = s.get(LiveSession, ident); assert row.advice == '' and row.sources_json == '[]'


class ASR:
    def __init__(self): self.queue = asyncio.Queue(); self.sent = []; self.closed = False; self.reader_closed = False
    async def __aenter__(self): return self
    async def __aexit__(self, *exc): self.closed = True
    async def send(self, value): self.sent.append(value)
    def __aiter__(self): return self.read()
    async def read(self):
        try:
            while True:
                value = await self.queue.get()
                yield value
                self.queue.task_done()
        finally: self.reader_closed = True
    async def emit(self, kind, value):
        await self.queue.put(json.dumps({'type':kind, 'text':value}))
        await asyncio.wait_for(self.queue.join(), 3)


class Socket:
    def __init__(self, credential, steps):
        self.scope = {'subprotocols':['agent.'+credential]}; self.steps = iter(steps)
        self.accepted = None; self.closed = None
    async def accept(self, subprotocol): self.accepted = subprotocol
    async def close(self, code): self.closed = code
    async def receive_bytes(self):
        value = next(self.steps, None)
        if callable(value): value = await value()
        if value is None: raise WebSocketDisconnect()
        return value


def connect_channels(monkeypatch, channels):
    calls = []; remaining = iter(channels)
    def connect(url, **kwargs): calls.append((url, kwargs)); return next(remaining)
    monkeypatch.setattr(streaming.websockets, 'connect', connect)
    return calls


def test_websocket_routes_credentials_ownership_and_state(live, monkeypatch):
    ident = session(live)
    other = session(live)
    with live.sessions() as s:
        s.get(LiveSession, other).operator_id = None; s.commit()
    held = session(live, state='onhold')
    for target, protocols, query in [(ident, [], '?token='+live.credential), (ident, ['agent.'+live.tokens['analyst']], ''),
                                     (other, ['agent.'+live.credential], ''), (held, ['agent.'+live.credential], ''),
                                     (999999, ['agent.'+live.credential], '')]:
        with pytest.raises(WebSocketDisconnect) as error:
            with live.client.websocket_connect(f'/api/live/stream/{target}'+query, subprotocols=protocols): pass
        assert error.value.code == 1008
    channels = [ASR()]; calls = connect_channels(monkeypatch, channels)
    with live.client.websocket_connect(f'/api/live/stream/{ident}', subprotocols=['agent.'+live.credential]) as socket:
        assert socket.accepted_subprotocol == 'agent.'+live.credential
        socket.send_bytes(b'bad')
        with pytest.raises(WebSocketDisconnect) as error: socket.receive_bytes()
        assert error.value.code == 1003
    assert len(calls) == 1 and all(c.closed for c in channels)


@pytest.mark.parametrize('frame', [b'\x00', b'\x00\x01', b'\x02\x01\x02', b'\x00\x01\x02\x03', b'\x01'+b'x'*64002])
def test_stream_rejects_invalid_pcm_frames(live, monkeypatch, frame):
    ident = session(live); channels = [ASR()]; connect_channels(monkeypatch, channels)
    socket = Socket(live.credential, [frame])
    asyncio.run(live.stream.live_stream(socket, ident))
    assert socket.closed == 1003 and not any(c.sent for c in channels)
    assert all(c.closed for c in channels)


def test_stream_two_channels_final_transcripts_limits_and_advice_cadence(live, monkeypatch):
    ident = session(live, transcript='x'*19990)
    channels = [ASR()]; calls = connect_channels(monkeypatch, channels)
    clock = SimpleNamespace(value=100.0); monkeypatch.setattr(streaming, 'time', SimpleNamespace(monotonic=lambda:clock.value))
    monkeypatch.setenv('LIVE_ASR_URL', 'ws://asr.test/stream')
    async def feed():
        await channels[0].emit('partial', 'НЕ СОХРАНЯТЬ')
        await channels[0].emit('final', '  ')
        await channels[0].emit('final', 'Доставка '+('я'*1100))
        await channels[0].emit('final', ' Спасибо ')
        clock.value = 116
        await channels[0].emit('final', 'До свидания')
        return b'\x01\x01\x02'
    socket = Socket(live.credential, [feed, b'\x01'+b'a'*64000])
    asyncio.run(live.stream.live_stream(socket, ident))
    assert socket.closed is None and socket.accepted == 'agent.'+live.credential
    assert channels[0].sent == [b'\x01\x02',b'a'*64000]
    assert calls == [('ws://asr.test/stream', {'max_size':65536,'proxy':None})]
    assert all(c.closed and c.reader_closed for c in channels)
    assert live.stream.generate_advice.await_count == 2
    with live.sessions() as s:
        transcript = s.get(LiveSession, ident).transcript
        assert len(transcript) == 20000 and 'НЕ СОХРАНЯТЬ' not in transcript
        assert '\nКлиент: '+('Доставка '+('я'*1100))[:1000] in transcript
        assert transcript.endswith('\nКлиент: Спасибо\nКлиент: До свидания')


def test_stream_stops_after_session_ends_and_reports_asr_failure(live, monkeypatch):
    ident = session(live); channels = [ASR()]; connect_channels(monkeypatch, channels)
    async def end_call():
        with live.sessions() as s: s.get(LiveSession, ident).state = 'disconnected'; s.commit()
        return b'\x01\x01\x02'
    socket = Socket(live.credential, [end_call])
    asyncio.run(live.stream.live_stream(socket, ident))
    assert socket.closed == 1000 and not any(c.sent for c in channels) and all(c.closed for c in channels)
    def unavailable(*args, **kwargs): raise OSError('ASR unavailable')
    monkeypatch.setattr(streaming.websockets, 'connect', unavailable)
    socket = Socket(live.credential, [])
    asyncio.run(live.stream.live_stream(socket, session(live)))
    assert socket.closed == 1011


@pytest.mark.parametrize('name', ['guide.txt', 'guide.md'])
def test_knowledge_application_accepts_bytes_and_persists_chunks(live, name):
    from app.modules.live_assistant import knowledge
    text='Доставка заказа бесплатная. '*100
    with live.sessions() as s:
        result=knowledge.add_document(name,text.encode('utf-8-sig'),s)
    with live.sessions() as s:
        doc=s.get(LiveKnowledgeDocument,result['id'])
        assert doc.name==name and doc.text==text
        chunks=s.scalars(select(LiveKnowledgeChunk).where(LiveKnowledgeChunk.document_id==doc.id).order_by(LiveKnowledgeChunk.ordinal)).all()
        assert len(chunks)>1 and [c.ordinal for c in chunks]==list(range(len(chunks)))
        assert knowledge.live_knowledge_delete(doc.id,s=s)=={'ok':True}
    with live.sessions() as s:
        assert s.scalar(select(func.count(LiveKnowledgeDocument.id)))==0
        assert s.scalar(select(func.count(LiveKnowledgeChunk.id)))==0


def test_knowledge_failed_commit_leaves_no_document_or_chunks(live, monkeypatch):
    from app.modules.live_assistant import knowledge
    with live.sessions() as s:
        def fail(): raise RuntimeError('storage unavailable')
        monkeypatch.setattr(s,'commit',fail)
        with pytest.raises(RuntimeError,match='storage unavailable'):
            knowledge.add_document('guide.txt',b'knowledge text',s)
    with live.sessions() as s:
        assert s.scalar(select(func.count(LiveKnowledgeDocument.id)))==0
        assert s.scalar(select(func.count(LiveKnowledgeChunk.id)))==0


def test_http_upload_rejects_format_before_reading_stream():
    from fastapi import HTTPException
    from app.modules.live_assistant import http as live_http
    file=SimpleNamespace(filename='guide.exe',read=AsyncMock())
    with pytest.raises(HTTPException) as caught:
        asyncio.run(live_http.live_knowledge_upload(file))
    assert caught.value.status_code==422
    file.read.assert_not_awaited()


@pytest.mark.parametrize('state', ['connected', 'disconnected'])
def test_transcript_application_commits_only_for_connected_session(live, state):
    from app.modules.live_assistant import sessions
    original='x'*20000
    ident=session(live,state=state,transcript=original)
    with live.sessions() as s:
        assert sessions.append_final_transcript(ident,'Клиент','доставка',s)==(state=='connected')
    with live.sessions() as s:
        row=s.get(LiveSession,ident)
        expected=(original+'\nКлиент: доставка')[-20000:] if state=='connected' else original
        assert row.transcript==expected
        assert sessions.stream_connected(ident,s)==(state=='connected')
