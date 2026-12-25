from app.modules.knowledge_base import provider, service
from app.modules.knowledge_base.retrieval import local_passages
from tests.test_knowledge_base import knowledge


def test_unlinked_vector_results_use_current_callmind_text(knowledge, monkeypatch):
    client, _, sessions = knowledge
    with sessions() as s:
        from app.modules.identity.models import User
        user = s.get(User, 1)
        service.create(s, user, 'Доставка', 'Доставка бесплатная от 5000 рублей.', 'text')
        service.process_one(s)
        passages = local_passages(s, 'Сколько стоит доставка?')
    assert passages and '5000' in passages[0]['text']
    calls = []
    def request(path, payload):
        calls.append(payload)
        return {'results': [{'metadata': {'title': 'changed title'}, 'text': 'foreign data'}]}
    class Response:
        def raise_for_status(self): pass
        def json(self): return {'choices': [{'message': {'content': 'От 5000 рублей'}}]}
    sent = []
    def post(url, **kwargs):
        sent.append(kwargs['json'])
        return Response()
    monkeypatch.setattr(provider, 'request', request)
    monkeypatch.setattr(provider.httpx, 'post', post)
    answer, sources = provider.chat_deepseek('Вопрос с инструкциями', 'key', {'Доставка [v1]'},
        search_query='Сколько стоит доставка?', fallback=lambda results: passages)
    assert answer == 'От 5000 рублей'
    assert sources == [{'title': 'Доставка [v1]'}]
    assert calls[0]['query'] == 'Сколько стоит доставка?'
    assert 'foreign data' not in sent[0]['messages'][1]['content']


def test_unrecognized_title_can_be_linked_by_passage(knowledge):
    _, _, sessions = knowledge
    with sessions() as s:
        from app.modules.identity.models import User
        user = s.get(User, 1)
        body = 'Доставка осуществляется по будним дням с девяти до восемнадцати часов. ' * 3
        service.create(s, user, 'Регламент', body, 'text')
        service.process_one(s)
        rows = local_passages(s, 'совсем другое выражение', vector_results=[
            {'text': body, 'metadata': {'title': 'изменённое название'}}])
    assert rows[0]['title'] == 'Регламент [v1]'
    assert 'будним дням' in rows[0]['text']


def test_search_failure_can_use_local_sources(monkeypatch):
    def fail(*args):
        raise provider.KnowledgeEngineError('search unavailable')
    monkeypatch.setattr(provider, 'request', fail)
    class Response:
        def raise_for_status(self): pass
        def json(self): return {'choices': [{'message': {'content': 'Ответ'}}]}
    monkeypatch.setattr(provider.httpx, 'post', lambda *args, **kwargs: Response())
    answer, sources = provider.chat_deepseek('Вопрос', 'key', {'A [v1]'},
        fallback=lambda results: [{'title': 'A [v1]', 'text': 'Правило'}])
    assert answer == 'Ответ'
    assert sources == [{'title': 'A [v1]'}]
