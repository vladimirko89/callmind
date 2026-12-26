from tests.test_knowledge_base import knowledge
from app.modules.knowledge_base import service, provider, semantic_checks
from app.modules.identity.models import User
from app.modules.settings.service import setset


def test_local_discovery_and_manual_cloud_confirmation(knowledge, monkeypatch):
    client, _, sessions = knowledge
    texts = ['Покупатель вправе вернуть товар в течение 14 дней.',
             'Покупатель вправе вернуть товар в течение 7 дней.']
    monkeypatch.setattr(provider, 'configured', lambda: True)
    monkeypatch.setattr(provider, 'search', lambda q: [
        {'text': texts[0], 'score': .9, 'metadata': {'title': 'A [v1]'}},
        {'text': texts[1], 'score': .9, 'metadata': {'title': 'B [v1]'}}])
    calls = []
    def compare(passage, candidates, key):
        calls.append((passage, candidates))
        return [{'candidate': 0, 'quote_a': passage, 'quote_b': candidates[0]['text'],
                 'explanation': 'Разные сроки'}]
    monkeypatch.setattr(provider, 'compare', compare)
    with sessions() as s:
        setset(s, 'knowledge_deepseek_api_key', 'test-key')
        s.commit()
        user = s.get(User, 1)
        for title, body in zip(('A', 'B'), texts):
            service.create(s, user, title, body, 'text')
        while service.process_one(s):
            pass
        while semantic_checks.discover_one(s):
            pass
        assert not calls
        assert not semantic_checks.confirm_one(s)
    candidates = client.get('/api/knowledge/conflicts/candidates').json()
    assert candidates
    candidate_id = candidates[0]['id']
    assert client.post('/api/knowledge/conflicts/candidates/confirm', json={'ids': [candidate_id]}).status_code == 409
    assert client.post('/api/knowledge/conflicts/mode', json={'mode': 'cloud'}).status_code == 200
    assert client.post('/api/knowledge/conflicts/candidates/confirm', json={'ids': [candidate_id]}).status_code == 200
    with sessions() as s:
        assert semantic_checks.confirm_one(s)
    assert len(calls) == 1
    assert client.get('/api/knowledge/conflicts').json()['conflicts']


def test_remove_candidate_and_local_mode_never_send(knowledge, monkeypatch):
    client, _, sessions = knowledge
    monkeypatch.setattr(provider, 'configured', lambda: True)
    monkeypatch.setattr(provider, 'search', lambda q: [
        {'text': 'Возврат товара разрешен покупателю.', 'metadata': {'title': 'B [v1]'}}])
    monkeypatch.setattr(provider, 'compare', lambda *args: (_ for _ in ()).throw(AssertionError('cloud called')))
    with sessions() as s:
        user = s.get(User, 1)
        service.create(s, user, 'A', 'Возврат товара запрещен покупателю.', 'text')
        service.create(s, user, 'B', 'Возврат товара разрешен покупателю.', 'text')
        while service.process_one(s):
            pass
        while semantic_checks.discover_one(s):
            pass
        assert not semantic_checks.confirm_one(s)
    candidates = client.get('/api/knowledge/conflicts/candidates').json()
    assert len(candidates) == 1
    assert client.delete('/api/knowledge/conflicts/candidates/' + str(candidates[0]['id'])).status_code == 200
    assert client.get('/api/knowledge/conflicts/candidates').json() == []
