from types import SimpleNamespace

from app.modules.knowledge_base import triage, service, provider, semantic_checks
from app.modules.knowledge_base.models import KnowledgeCandidate as Candidate
from app.modules.identity.models import User
from tests.test_knowledge_base import knowledge


def test_classification_is_conservative():
    assert triage.classify('Возврат товара разрешен в течение 14 дней.',
                           'Возврат товара разрешен в течение 7 дней.')[0] == 'likely'
    assert triage.classify('Сотрудник обязан передать заявление руководителю.',
                           'Сотрудник не обязан передать заявление руководителю.')[0] == 'likely'
    assert triage.classify('Оплата до 15 числа.', 'Оплата до 15 числа.')[0] == 'similar'
    assert triage.classify('Оплата до 15 числа.', 'Оплата после 15 числа следующего месяца.')[0] == 'attention'


def test_duplicate_checks_both_directions_and_versions():
    a = 'Покупатель вправе вернуть товар в течение четырнадцати дней после получения заказа.'
    b = 'Покупатель вправе вернуть товар в течение семи дней после получения заказа.'
    row = SimpleNamespace(source_a=1, revision_a=2, source_b=2, revision_b=1, quote_a=a, quote_b=b)
    assert triage.same_pair((2, 1, b), (1, 2, a), row)
    assert not triage.same_pair((2, 2, b), (1, 2, a), row)
    assert not triage.overlaps('Возврат разрешен в течение 14 дней.',
                               'Возврат разрешен в течение 7 дней.')


def test_triage_filters_and_preserves_pairs(knowledge, monkeypatch):
    client, _, sessions = knowledge
    monkeypatch.setattr(provider, 'configured', lambda: True)
    monkeypatch.setattr(triage, 'local_model', lambda a, b: None)
    with sessions() as s:
        user = s.get(User, 1)
        a = service.create(s, user, 'A', 'Возврат товара разрешен в течение 14 дней.', 'text')
        b = service.create(s, user, 'B', 'Возврат товара разрешен в течение 7 дней.', 'text')
        while service.process_one(s):
            pass
        x, y = a['id'], b['id']
        for key, left, right, qa, qb in [('a'*64, x, y, 'Возврат товара разрешен в течение 14 дней.',
                                          'Возврат товара разрешен в течение 7 дней.'),
                                         ('b'*64, y, x, 'Возврат товара разрешен в течение 7 дней.',
                                          'Возврат товара разрешен в течение 14 дней.')]:
            s.add(Candidate(fingerprint=key, source_a=left, revision_a=1, source_b=right,
                            revision_b=1, quote_a=qa, quote_b=qb))
        s.commit()
        while triage.triage_one(s):
            pass
    summary = client.get('/api/knowledge/conflicts/candidates/summary').json()
    assert summary['likely'] == 1 and summary['duplicates'] == 1
    assert len(client.get('/api/knowledge/conflicts/candidates?category=priority').json()) == 1
    assert len(client.get('/api/knowledge/conflicts/candidates?category=duplicates').json()) == 1
    assert len(client.get('/api/knowledge/conflicts/candidates?category=all').json()) == 2
    assert client.get('/api/knowledge/conflicts/candidates?category=invalid').status_code == 422


def test_local_model_never_calls_remote_host(monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_LOCAL_MODEL_URL', 'https://example.com')
    monkeypatch.setenv('KNOWLEDGE_LOCAL_MODEL', 'qwen2.5:7b')
    monkeypatch.setattr(triage.httpx, 'post', lambda *a, **k: (_ for _ in ()).throw(AssertionError()))
    assert triage.local_model('a', 'b') is None


def test_local_model_validates_response(monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_LOCAL_MODEL_URL', 'http://knowledge-ollama:11434')
    monkeypatch.setenv('KNOWLEDGE_LOCAL_MODEL', 'qwen2.5:7b')
    response = SimpleNamespace(raise_for_status=lambda: None,
        json=lambda: {'response': '{"category":"attention","reason":"Разные условия"}'})
    monkeypatch.setattr(triage.httpx, 'post', lambda *args, **kwargs: response)
    assert triage.local_model('Первое', 'Второе')[0] == 'attention'
    response.json = lambda: {'response': '[]'}
    assert triage.local_model('Первое', 'Второе') is None
