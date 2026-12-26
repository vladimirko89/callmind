from tests.test_knowledge_base import knowledge
from app.modules.knowledge_base import service
from app.modules.knowledge_base.models import KnowledgeSource
from app.modules.identity.models import User


def test_delete_folder_only_removes_descendants(knowledge):
    client, _, sessions = knowledge
    for path in ('Rules', 'Rules/Sub', 'RulesExtra'):
        assert client.post('/api/knowledge/folders', json={'path': path}).status_code == 200
    with sessions() as s:
        user = s.get(User, 1)
        ids = [service.create(s, user, path, 'Text', 'text', folder_path=path)['id']
               for path in ('Rules', 'Rules/Sub', 'RulesExtra')]
        while service.process_one(s):
            pass
    response = client.delete('/api/knowledge/folders', params={'path': 'Rules'})
    assert response.status_code == 200
    assert response.json()['sources_queued'] == 2
    assert client.get('/api/knowledge/folders').json() == ['RulesExtra']
    with sessions() as s:
        assert s.get(KnowledgeSource, ids[0]).operation == 'delete'
        assert s.get(KnowledgeSource, ids[1]).operation == 'delete'
        assert s.get(KnowledgeSource, ids[2]).status == 'ready'
        while service.process_one(s):
            pass
        assert s.get(KnowledgeSource, ids[0]).status == 'deleted'
        assert s.get(KnowledgeSource, ids[1]).status == 'deleted'


def test_folder_deletion_rejects_root_and_busy_sources(knowledge):
    client, _, sessions = knowledge
    assert client.delete('/api/knowledge/folders', params={'path': '/'}).status_code == 422
    with sessions() as s:
        service.create(s, s.get(User, 1), 'Rules', 'Text', 'text', folder_path='Rules')
    assert client.delete('/api/knowledge/folders', params={'path': 'Rules'}).status_code == 409
