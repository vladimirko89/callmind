from app.modules.knowledge_base.usage import estimate_cost


def test_scan_cost_uses_cache_and_output(monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_DEEPSEEK_INPUT_MISS_USD_PER_M', '2')
    monkeypatch.setenv('KNOWLEDGE_DEEPSEEK_INPUT_HIT_USD_PER_M', '1')
    monkeypatch.setenv('KNOWLEDGE_DEEPSEEK_OUTPUT_USD_PER_M', '4')
    assert estimate_cost(1000, 400, 100) == 0.002


def test_scan_cost_requires_valid_rates(monkeypatch):
    monkeypatch.setenv('KNOWLEDGE_DEEPSEEK_INPUT_MISS_USD_PER_M', '')
    assert estimate_cost(1000, 0, 0) is None

from tests.test_knowledge_base import knowledge
from app.modules.knowledge_base import conflicts, provider, service
from app.modules.identity.models import User
from app.modules.settings.service import setset


def test_edit_only_queues_changed_revision_and_tracks_usage(knowledge, monkeypatch):
    client, _, sessions = knowledge
    monkeypatch.setattr(provider, 'search', lambda query: [])
    def compare(*args):
        result = provider.ComparisonFindings()
        result.usage = {'prompt_tokens': 100, 'prompt_cache_hit_tokens': 40, 'completion_tokens': 10}
        return result
    monkeypatch.setattr(provider, 'compare', compare)
    with sessions() as s:
        setset(s, 'knowledge_deepseek_api_key', 'test-key')
        s.commit()
        user = s.get(User, 1)
        ids = [service.create(s, user, str(i), 'Правило ' + str(i), 'text')['id'] for i in range(3)]
        while service.process_one(s):
            pass
        while conflicts.scan_one(s):
            pass
        before = client.get('/api/knowledge/conflicts').json()['usage']
        assert before['prompt_tokens'] > 0
        service.change(s, user, ids[1], body='Новое правило')
        assert service.process_one(s)
        while conflicts.scan_one(s):
            pass
        from app.modules.knowledge_base.models import KnowledgeScan
        jobs = s.query(KnowledgeScan).all()
        assert [(j.source_id, j.revision) for j in jobs if j.revision > 1] == [(ids[1], 2)]
        after = client.get('/api/knowledge/conflicts').json()['usage']
        assert after['prompt_tokens'] - before['prompt_tokens'] == 100
        assert after['completion_tokens'] - before['completion_tokens'] == 10
