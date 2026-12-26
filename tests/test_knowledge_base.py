from types import SimpleNamespace
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.core.database import Base, db
from app.modules.identity.auth import current_user
from app.modules.identity.models import User
from app.modules.knowledge_base.api import router
from app.modules.knowledge_base import service, provider


def test_embeddings_requires_confirmation_before_removing_previous_revision(monkeypatch):
    calls = []
    def request(path, payload=None):
        calls.append(payload)
        return {'workspace': [{'documents': []}]} if payload is None else {'workspace': {'id': 1}}
    monkeypatch.setattr(provider, 'request', request)
    with pytest.raises(provider.KnowledgeEngineError, match='не подтвердил индексацию'):
        provider.embeddings(['new.json'], ['old.json'])
    assert calls == [{'adds': ['new.json'], 'deletes': []}, None]


def test_embeddings_verifies_additions_and_deletions(monkeypatch):
    paths = {'old.json'}
    def request(path, payload=None):
        if payload is None:
            return {'workspace': [{'documents': [{'docpath': p} for p in paths]}]}
        paths.update(payload['adds'])
        paths.difference_update(payload['deletes'])
        return {'workspace': {'id': 1}}
    monkeypatch.setattr(provider, 'request', request)
    provider.embeddings(['new.json'], ['old.json'])
    assert paths == {'new.json'}


@pytest.fixture
def knowledge(monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_ENABLED', '1')
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    with sessions() as s:
        for i, role in enumerate(('admin', 'supervisor', 'analyst'), 1):
            s.add(User(id=i, email=role+'@test.ru', name=role, role=role, password_hash='unused'))
        s.commit()
    actor = SimpleNamespace(id=1, role='admin')
    app = FastAPI()
    app.include_router(router)
    def session():
        with sessions() as s:
            yield s
    app.dependency_overrides[db] = session
    app.dependency_overrides[current_user] = lambda: actor
    monkeypatch.setattr(provider, 'upload_text', lambda title, body, *args: 'doc/'+title)
    monkeypatch.setattr(provider, 'embeddings', lambda adds, deletes: None)
    monkeypatch.setattr(provider, 'chat', lambda q: ('Ответ', []))
    yield TestClient(app), actor, sessions
    engine.dispose()


def test_analyst_knowledge_access_can_be_disabled(knowledge):
    import json
    client, actor, _ = knowledge
    actor.role='analyst'
    actor.permissions_json=json.dumps({'sections':{'knowledge':False}})
    assert client.get('/api/knowledge/status').status_code==403
    assert client.get('/api/knowledge/history').status_code==403
    actor.permissions_json=json.dumps({'sections':{'knowledge':True}})
    assert client.get('/api/knowledge/status').status_code==200


def test_upload_targets_configured_workspace(monkeypatch):
    from app.modules.knowledge_base import provider
    monkeypatch.setenv('ANYTHINGLLM_WORKSPACE','callmind-knowledge')
    captured={}
    def request(path,payload):
        captured.update(path=path,payload=payload)
        return {'documents':[{'location':'doc/test.json'}]}
    monkeypatch.setattr(provider,'request',request)
    assert provider.upload_text('Название','Текст')=='doc/test.json'
    assert captured['payload']['addToWorkspaces']=='callmind-knowledge'


def test_archive_preserves_nested_folders(knowledge):
    from io import BytesIO
    from zipfile import ZipFile
    client, _, _ = knowledge
    buffer=BytesIO()
    with ZipFile(buffer,'w') as archive:
        archive.writestr('Отдел/Регламенты/Правила.txt','Правила возврата')
    content=buffer.getvalue()
    preview=client.post('/api/knowledge/archives/preview',files={'file':('docs.zip',content)})
    assert preview.status_code==200
    index=preview.json()['entries'][0]['index']
    result=client.post('/api/knowledge/archives/import',files={'file':('docs.zip',content)},data={'indices':str([index])})
    assert result.status_code==200, result.text
    assert result.json()['imported'][0]['folder_path']=='Отдел/Регламенты'


def test_archive_skips_empty_docx_and_imports_valid_files(knowledge):
    from io import BytesIO
    from zipfile import ZipFile
    from docx import Document
    client, _, _ = knowledge
    empty=BytesIO()
    Document().save(empty)
    valid=BytesIO()
    doc=Document()
    doc.add_table(rows=1,cols=1).cell(0,0).text='Правила'
    doc.save(valid)
    archive=BytesIO()
    with ZipFile(archive,'w') as z:
        z.writestr('empty.docx',empty.getvalue())
        z.writestr('valid.docx',valid.getvalue())
    response=client.post('/api/knowledge/archives/import',
        files={'file':('docs.zip',archive.getvalue())},data={'indices':'[0,1]'})
    assert response.status_code==200, response.text
    assert len(response.json()['imported'])==1
    assert response.json()['skipped'][0]['name']=='empty.docx'


def test_folders_and_chat_limits(knowledge, monkeypatch):
    from app.modules.settings.service import setset
    from app.modules.knowledge_base.worker import cleanup_history
    from app.modules.knowledge_base.models import KnowledgeMessage
    from datetime import datetime, timezone, timedelta
    client, actor, sessions = knowledge
    row=client.post('/api/knowledge/texts',json={'title':'Правила','body':'Текст правил'}).json()
    assert client.post('/api/knowledge/folders',json={'path':'Отдел/Правила'}).status_code==200
    assert client.patch(f"/api/knowledge/sources/{row['id']}/folder",json={'path':'Отдел/Правила'}).json()['folder_path']=='Отдел/Правила'
    assert client.patch(f"/api/knowledge/sources/{row['id']}/folder",json={'path':'../escape'}).status_code==422
    with sessions() as s:
        service.process_one(s)
        setset(s,'knowledge_chat_messages','2')
        s.commit()
    first=client.post('/api/knowledge/chat',json={'question':'Какие правила?'}).json()
    assert client.post('/api/knowledge/chat',json={'question':'Подробнее?', 'conversation_id':first['conversation_id']}).status_code==409
    with sessions() as s:
        s.query(KnowledgeMessage).update({KnowledgeMessage.created_at:datetime.now(timezone.utc)-timedelta(days=31)})
        s.commit()
        monkeypatch.setattr('app.modules.knowledge_base.worker._last_cleanup',0)
        cleanup_history(s)
    assert client.get('/api/knowledge/history').json()==[]


def test_roles_revisions_and_chat(knowledge):
    client, actor, sessions = knowledge
    actor.role = 'supervisor'
    row = client.post('/api/knowledge/texts', json={'title': 'Доставка', 'body': 'От 5000'}).json()
    assert row['status'] == 'queued'
    with sessions() as s:
        assert service.process_one(s)


    actor.role, actor.id = 'analyst', 3
    assert client.get('/api/knowledge/sources').status_code == 403
    assert client.post('/api/knowledge/texts', json={'title':'x','body':'y'}).status_code == 403
    response = client.post('/api/knowledge/chat', json={'question':'Условия?'})
    assert response.status_code == 200
    conversation = response.json()['conversation_id']
    actor.role, actor.id = 'admin', 1
    assert client.post('/api/knowledge/chat', json={'question':'Далее', 'conversation_id': conversation}).status_code == 404
    assert client.patch('/api/knowledge/sources/'+str(row['id']), json={'title':'Доставка','body':'От 7000'}).status_code == 200
    assert client.post('/api/knowledge/chat', json={'question':'Условия?'}).status_code == 409
    with sessions() as s:
        assert service.process_one(s)
    versions = client.get('/api/knowledge/sources/'+str(row['id'])+'/revisions').json()
    assert [v['body'] for v in versions] == ['От 7000', 'От 5000']
    assert client.delete('/api/knowledge/sources/'+str(row['id'])).status_code == 200
    with sessions() as s:
        assert service.process_one(s)


def test_file_quota_and_retry(knowledge, monkeypatch):
    client, actor, sessions = knowledge
    for i in range(10):
        assert client.post('/api/knowledge/documents', files={'file':(f'{i}.txt', b'hello')}).status_code == 200
    assert client.post('/api/knowledge/documents', files={'file':('extra.txt', b'hello')}).status_code == 409
    def fail(*args):
        raise provider.KnowledgeEngineError('offline')
    monkeypatch.setattr(provider, 'upload_text', fail)
    with sessions() as s:
        service.process_one(s)
    assert client.get('/api/knowledge/sources/1').json()['status'] == 'error'
    assert client.post('/api/knowledge/sources/1/retry').status_code == 200


def test_document_extracted_text_can_be_updated_without_losing_original(knowledge):
    client, actor, sessions = knowledge
    row = client.post('/api/knowledge/documents', files={'file':('rules.txt', b'Old rule')}).json()
    with sessions() as s:
        service.process_one(s)
    response = client.patch('/api/knowledge/sources/'+str(row['id'])+'/content',
                            json={'title':'Rules', 'body':'New rule'})
    assert response.status_code == 200
    with sessions() as s:
        from app.modules.knowledge_base.models import KnowledgeRevision
        from sqlalchemy import select
        revisions = list(s.scalars(select(KnowledgeRevision).order_by(KnowledgeRevision.revision)))
        assert [r.body for r in revisions] == ['Old rule', 'New rule']
        assert all(r.original == b'Old rule' for r in revisions)


def test_disabled_feature_blocks_api_and_preserves_sources(knowledge):
    client, actor, sessions = knowledge
    assert client.post('/api/knowledge/texts', json={'title':'Правило','body':'Текст'}).status_code == 200
    from app.modules.settings.service import setset
    with sessions() as s:
        setset(s, 'knowledge_enabled', '0')
        s.commit()
    assert client.get('/api/knowledge/sources').status_code == 404
    assert client.post('/api/knowledge/chat', json={'question':'Вопрос'}).status_code == 404
    with sessions() as s:
        setset(s, 'knowledge_enabled', '1')
        s.commit()
    assert len(client.get('/api/knowledge/sources').json()) == 1


def test_source_preview_uses_first_nonempty_lines_and_search(knowledge):
    client, _, _ = knowledge
    body = '\nПервое правило\n\nВторое правило\nТретье правило\nЧетвёртое правило'
    assert client.post('/api/knowledge/texts', json={'title': 'Регламент', 'body': body}).status_code == 200
    rows = client.get('/api/knowledge/sources', params={'q': 'етвёртое'}).json()
    assert rows[0]['preview'] == 'Первое правило\nВторое правило\nТретье правило'
    assert 'Четвёртое' in rows[0]['excerpt']
    assert client.post('/api/knowledge/texts', json={'title': 'Длинный', 'body': 'x' * 500}).status_code == 200
    row = client.get('/api/knowledge/sources', params={'q': 'x' * 20}).json()[0]
    assert len(row['preview']) == 360
