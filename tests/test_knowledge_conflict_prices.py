from app.modules.knowledge_base import conflicts, service, provider
from app.modules.identity.models import User
from tests.test_knowledge_base import knowledge


def test_full_scan_finds_changed_fruit_prices_without_vector_titles(knowledge, monkeypatch):
    client, _, sessions = knowledge
    from app.modules.settings.service import setset
    with sessions() as s:
        setset(s, 'knowledge_deepseek_api_key', 'test-key')
        s.commit()
        user = s.get(User, 1)
        template = 'Есть у нас фрукты:\n- манго\n- персики\n- яблоки\n- груши\n\nвсе по {} руб за штуку, кроме манго - оно {} руб за шт'
        service.create(s, user, 'Первый прайс', template.format(100, 140), 'text')
        service.create(s, user, 'Второй прайс', template.format(180, 190), 'text')
        service.process_one(s)
        service.process_one(s)
        monkeypatch.setattr(provider, 'search', lambda *args: [{'text': 'irrelevant', 'metadata': {'title': 'changed'}}])
        monkeypatch.setattr(provider, 'compare', lambda *args: [])
        assert conflicts.scan_one(s)
        assert conflicts.scan_one(s)
    rows = client.get('/api/knowledge/conflicts').json()['conflicts']
    assert len(rows) == 1
    assert '100' in rows[0]['a']['quote'] and '180' in rows[0]['b']['quote']


def test_equal_prices_and_different_contexts_are_not_rule_conflicts():
    assert not conflicts.price_difference('Манго 140 руб', {'text': 'Манго 140 руб'})
    assert not conflicts.price_difference('Манго 140 руб', {'text': 'Манго  140 руб'})
    assert not conflicts.price_difference('Манго оптом 140 руб', {'text': 'Манго в розницу 190 руб'})


def test_non_price_facts_and_semantic_comparison(knowledge, monkeypatch):
    assert conflicts.fact_difference('Возврат в течение 14 дней', {'text': 'Возврат в течение 30 дней'})
    assert conflicts.fact_difference('Скидка 10%', {'text': 'Скидка 15%'})
    assert conflicts.fact_difference('Начало 2026-01-01', {'text': 'Начало 2026-02-01'})
    assert not conflicts.fact_difference('Возврат оптом 14 дней', {'text': 'Возврат в розницу 30 дней'})
    client, _, sessions = knowledge
    from app.modules.settings.service import setset
    with sessions() as s:
        setset(s, 'knowledge_deepseek_api_key', 'test-key')
        s.commit()
        user = s.get(User, 1)
        service.create(s, user, 'A', 'Сотруднику разрешено удалять заявки.', 'text')
        service.create(s, user, 'B', 'Сотруднику запрещено удалять заявки.', 'text')
        service.process_one(s)
        service.process_one(s)
        def compare(passage, candidates, key):
            return [{'candidate': 0, 'quote_a': passage, 'quote_b': candidates[0]['text'],
                     'explanation': 'Разрешение и запрет противоречат друг другу.'}]
        monkeypatch.setattr(provider, 'compare', compare)
        assert conflicts.scan_one(s)
    assert len(client.get('/api/knowledge/conflicts').json()['conflicts']) == 1


def test_semantic_results_prioritize_matching_source_without_title():
    from types import SimpleNamespace
    sources = [SimpleNamespace(id=i, revision=1, body='Общие сведения ' * 8) for i in range(1, 8)]
    special = 'Приём заявок осуществляется исключительно уполномоченным сотрудником.'
    sources.append(SimpleNamespace(id=20, revision=1, body=special))
    rows = conflicts.candidate_passages('Кто вправе принимать обращения?', sources,
        semantic_results=[{'text': special, 'metadata': {'title': 'changed'}}])
    assert rows[0]['metadata']['source_id'] == 20


def test_search_failure_uses_local_text_and_invalid_evidence_is_visible(knowledge, monkeypatch):
    client, _, sessions = knowledge
    from app.modules.settings.service import setset
    with sessions() as s:
        setset(s, 'knowledge_deepseek_api_key', 'test-key')
        s.commit()
        user = s.get(User, 1)
        service.create(s, user, 'A', 'Удаление заявок разрешено.', 'text')
        service.create(s, user, 'B', 'Удаление заявок запрещено.', 'text')
        service.process_one(s)
        service.process_one(s)
        def unavailable(query):
            raise provider.KnowledgeEngineError('search unavailable')
        monkeypatch.setattr(provider, 'search', unavailable)
        monkeypatch.setattr(provider, 'compare', lambda *args: [
            {'candidate': 0, 'quote_a': 'Несуществующая цитата', 'quote_b': 'Удаление заявок запрещено.'}])
        assert conflicts.scan_one(s)
    data = client.get('/api/knowledge/conflicts').json()
    assert data['progress']['errors'] == 1
    assert data['scans'][0]['error']
    assert not data['conflicts']
    monkeypatch.setattr(provider, 'configured', lambda: True)
    assert client.post('/api/knowledge/conflicts/scan').status_code == 200
    assert client.get('/api/knowledge/conflicts').json()['progress']['queued'] == 2


def test_verified_quote_accepts_line_wrapping():
    assert conflicts.verified_quote('Возврат\nвозможен', 'Возврат возможен') == 'Возврат\nвозможен'


def test_review_history_keeps_each_decision(knowledge, monkeypatch):
    client, _, sessions = knowledge
    from app.modules.settings.service import setset
    with sessions() as s:
        setset(s, 'knowledge_deepseek_api_key', 'test-key')
        s.commit()
        user = s.get(User, 1)
        service.create(s, user, 'A', 'Срок возврата 14 дней', 'text')
        service.create(s, user, 'B', 'Срок возврата 30 дней', 'text')
        service.process_one(s)
        service.process_one(s)
        monkeypatch.setattr(provider, 'search', lambda query: [])
        assert conflicts.scan_one(s)
    conflict = client.get('/api/knowledge/conflicts').json()['conflicts'][0]
    endpoint = f"/api/knowledge/conflicts/{conflict['id']}"
    assert client.post(endpoint + '/review', json={'status': 'deferred', 'reason': 'Уточнить'}).status_code == 200
    assert client.post(endpoint + '/review', json={'status': 'dismissed', 'reason': 'Разные периоды'}).status_code == 200
    history = client.get(endpoint + '/decisions').json()
    assert [r['status'] for r in history] == ['dismissed', 'deferred']


def test_scan_compares_all_sources_in_batches(knowledge, monkeypatch):
    _, _, sessions = knowledge
    from app.modules.settings.service import setset
    from app.modules.knowledge_base.models import KnowledgeScan
    with sessions() as s:
        setset(s, 'knowledge_deepseek_api_key', 'test-key')
        s.commit()
        user = s.get(User, 1)
        for i in range(8):
            service.create(s, user, f'Источник {i}', f'Правило номер {i} об обработке заявок', 'text')
            service.process_one(s)
        monkeypatch.setattr(provider, 'search', lambda query: [])
        batches = []
        monkeypatch.setattr(provider, 'compare', lambda p, candidates, key: batches.append(len(candidates)) or [])
        assert conflicts.scan_one(s)
        job = s.query(KnowledgeScan).filter_by(source_id=1).one()
        assert job.status == 'queued' and job.candidate_offset == 6
        assert conflicts.scan_one(s)
        assert job.status == 'done' and batches == [6, 1]
