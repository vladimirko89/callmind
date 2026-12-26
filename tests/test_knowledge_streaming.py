import json
import pytest
from app.modules.knowledge_base import streaming, provider
from tests.test_knowledge_base import knowledge
from app.modules.billing.account import _billing_account


class Stream:
    def __init__(self, events):
        self.events = events

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self):
        pass

    def iter_lines(self):
        return iter(self.events)


def event(content, reason=None):
    return 'data: ' + json.dumps({'choices': [{'delta': {'content': content}, 'finish_reason': reason}]})


def test_stream_returns_text_and_usage(monkeypatch):
    monkeypatch.setattr(streaming.httpx, 'stream', lambda *args, **kwargs: Stream([
        event('Краткий '), event('ответ', 'stop'),
        'data: {"usage":{"prompt_tokens":12,"completion_tokens":3}}', 'data: [DONE]']))
    parts = []
    response = streaming.stream_post(parts.append, 'https://example.test', json={})
    response.raise_for_status()
    assert parts == ['Краткий ', 'ответ']
    assert response.json()['usage']['completion_tokens'] == 3


@pytest.mark.parametrize('ending', [[], [event('', 'length'), 'data: [DONE]']])
def test_stream_reports_incomplete_without_discarding_deltas(monkeypatch, ending):
    monkeypatch.setattr(streaming.httpx, 'stream', lambda *args, **kwargs: Stream([event('Часть')] + ending))
    parts = []
    with pytest.raises(provider.KnowledgeEngineError):
        streaming.stream_post(parts.append, 'https://example.test', json={})
    assert parts == ['Часть']


@pytest.mark.parametrize('price', ['0', '10'])
def test_stream_completes_and_persists_history(knowledge, monkeypatch, price):
    from decimal import Decimal
    from app.modules.knowledge_base import service
    from app.modules.identity.models import User
    from app.modules.settings.service import setset

    client, _, sessions = knowledge
    monkeypatch.setattr('app.core.database.SessionLocal', sessions)
    with sessions() as s:
        setset(s, 'knowledge_deepseek_api_key', 'test-key')
        setset(s, 'knowledge_price_per_1000', price)
        account = _billing_account(s, lock=True)
        account.balance = Decimal('1000')
        s.commit()
        service.create(s, s.get(User, 1), 'A', 'Rule', 'text')
        service.process_one(s)
    monkeypatch.setattr(provider, 'request', lambda *args: {
        'results': [{'text': 'Rule', 'metadata': {'title': 'A [v1]'}}]})
    monkeypatch.setattr(streaming.httpx, 'stream', lambda *args, **kwargs: Stream([
        event('Answer', 'stop'), 'data: {"usage":{"prompt_tokens":12,"completion_tokens":2}}', 'data: [DONE]']))
    import json
    events = [json.loads(line) for line in client.post('/api/knowledge/chat/stream', json={'question': 'Q'}).text.splitlines() if line]
    assert [item['type'] for item in events] == ['delta', 'done']
    history = client.get('/api/knowledge/history').json()
    assert history[0]['answer'] == 'Answer'
    assert history[0]['conversation_id'] == events[-1]['result']['conversation_id']
