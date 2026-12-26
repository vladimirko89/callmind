import json
import pytest
from app.modules.knowledge_base import streaming, provider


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
    assert parts == ['Краткий ', 'ответ']
    assert response.json()['usage']['completion_tokens'] == 3


@pytest.mark.parametrize('ending', [[], [event('', 'length'), 'data: [DONE]']])
def test_stream_reports_incomplete_without_discarding_deltas(monkeypatch, ending):
    monkeypatch.setattr(streaming.httpx, 'stream', lambda *args, **kwargs: Stream([event('Часть')] + ending))
    parts = []
    with pytest.raises(provider.KnowledgeEngineError):
        streaming.stream_post(parts.append, 'https://example.test', json={})
    assert parts == ['Часть']
