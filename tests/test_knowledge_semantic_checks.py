from tests.test_knowledge_base import knowledge
from app.modules.knowledge_base import service, provider, semantic_checks
from app.modules.identity.models import User
from app.modules.settings.service import setset


def test_locate_reformatted_chunk_uses_authoritative_text():
    body = ('Порядок возврата товара устанавливается внутренним регламентом компании. '
            'Покупатель вправе направить заявление в письменной форме в течение 14 дней. '
            'Ответственный сотрудник регистрирует заявление в журнале обращений.')
    result = ('<document_metadata>sourceDocument: rules.txt</document_metadata>\n'
              'ПОРЯДОК возврата товара устанавливается внутренним регламентом компании! '
              'Дополнительная вставка. Покупатель вправе направить заявление в письменной форме '
              'в течение 14 дней. Ответственный сотрудник регистрирует заявление в журнале обращений.')
    chunk = semantic_checks.locate_chunk(body, result)
    assert chunk == body
    assert semantic_checks.locate_chunk(body, 'Совершенно другой текст без общих положений') is None


def test_discovery_accepts_reformatted_engine_chunks(knowledge, monkeypatch):
    _, _, sessions = knowledge
    original = ('Покупатель вправе вернуть товар в течение 14 дней после получения заказа. '
                'Заявление рассматривается ответственным сотрудником компании.')
    engine_text = ('Покупатель вправе вернуть товар в течение 14 дней после получения заказа! '
                   'Вставка движка. Заявление рассматривается ответственным сотрудником компании.')
    monkeypatch.setattr(provider, 'configured', lambda: True)
    monkeypatch.setattr(provider, 'search', lambda q: [
        {'text': engine_text, 'score': .98, 'metadata': {'docpath': 'doc/B [v1]', 'title': 'b.txt'}}])
    with sessions() as s:
        user = s.get(User, 1)
        service.create(s, user, 'A', 'Срок возврата товара составляет семь дней.', 'text')
        service.create(s, user, 'B', original, 'text')
        while service.process_one(s):
            pass
        while semantic_checks.discover_one(s):
            pass
        from app.modules.knowledge_base.models import KnowledgeCandidate
        from sqlalchemy import select
        candidates = list(s.scalars(select(KnowledgeCandidate)))
        assert candidates
        assert all(c.quote_b == original for c in candidates)


def test_source_identity_ignores_transliterated_title_and_rejects_old_revision():
    from types import SimpleNamespace
    row = SimpleNamespace(id=12, revision=3, engine_path='custom-documents/raw-file-12345678-abcd-1234-abcd-123456789abc.json')
    index = semantic_checks.source_index([row])
    by_id = {row.id: row}
    result = {'id': '12345678-abcd-1234-abcd-123456789abc',
              'metadata': {'title': 'transliterated.txt'}}
    assert semantic_checks.resolve_source(result, index, by_id) is row
    result['metadata']['docSource'] = 'callmind:source:12:revision:2'
    assert semantic_checks.resolve_source(result, index, by_id) is None
    result['metadata']['docSource'] = 'callmind:source:12:revision:3'
    assert semantic_checks.resolve_source(result, index, by_id) is row
    assert semantic_checks.locate_chunk('Правило действует семь дней.', 'Правило действует десять дней.') is None


def test_pause_and_reset_preserve_usage(knowledge, monkeypatch):
    client, _, sessions = knowledge
    monkeypatch.setattr(provider, 'configured', lambda: True)
    assert client.post('/api/knowledge/conflicts/pause', json={'paused': True}).status_code == 200
    with sessions() as s:
        assert not semantic_checks.discover_one(s)
        assert not semantic_checks.confirm_one(s)
    assert client.post('/api/knowledge/conflicts/reset').json()['paused']
    assert client.get('/api/knowledge/conflicts').json()['paused']
    assert not client.post('/api/knowledge/conflicts/pause', json={'paused': False}).json()['paused']


def test_local_discovery_and_manual_cloud_confirmation(knowledge, monkeypatch):
    client, _, sessions = knowledge
    texts = ['Покупатель вправе вернуть товар в течение 14 дней.',
             'Покупатель вправе вернуть товар в течение 7 дней.']
    monkeypatch.setattr(provider, 'configured', lambda: True)
    monkeypatch.setattr(provider, 'search', lambda q: [
        {'text': texts[0], 'score': .9, 'metadata': {'docpath': 'doc/A [v1]', 'title': 'a.txt'}},
        {'text': texts[1], 'score': .9, 'metadata': {'docpath': 'doc/B [v1]', 'title': 'b.txt'}}])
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
        from app.modules.knowledge_base.triage import triage_one
        while triage_one(s):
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
        {'text': 'Возврат товара разрешен покупателю.', 'metadata': {'docpath': 'doc/B [v1]', 'title': 'b.txt'}}])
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
