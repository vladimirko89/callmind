from io import BytesIO
from types import SimpleNamespace

from docx import Document
from app.modules.knowledge_base import service, provider, answer_cache
from tests.test_knowledge_base import knowledge


def test_docx_structure():
    doc = Document()
    doc.add_heading('Приём', level=1)
    doc.add_paragraph('Проверить документы', style='List Bullet')
    p = doc.add_paragraph()
    p.add_run('Важно').bold = True
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = 'Услуга'
    table.cell(1, 0).text = 'Осмотр'
    data = BytesIO()
    doc.save(data)
    body = service.extract('rules.docx', data.getvalue())
    assert '# Приём' in body
    assert '**Важно**' in body
    assert '| Услуга |' in body
    assert 'Осмотр' in body


def test_vector_results_keep_repeated_and_conflicting_passages(monkeypatch):
    monkeypatch.setattr(provider, 'request', lambda *args: {'results': [
        {'metadata': {'source': 'path/a'}, 'text': 'Начало в 9:00'},
        {'metadata': {'source': 'path/b'}, 'text': 'Начало в 9:30'},
        {'metadata': {'source': 'path/a'}, 'text': 'Начало в 9:00'},
    ]})
    sent = []
    def post(url, **kwargs):
        sent.append(kwargs['json'])
        return SimpleNamespace(raise_for_status=lambda: None,
            json=lambda: {'choices': [{'message': {'content': 'Две версии'}}]})
    answer, sources = provider.chat_deepseek('Когда?', 'key', {'A [v1]', 'B [v1]'},
        allowed_paths={'path/a': 'A [v1]', 'path/b': 'B [v1]'}, post=post)
    assert answer == 'Две версии'
    assert len(sources) == 3
    assert '9:30' in sent[0]['messages'][1]['content']
    assert 'обе версии' in sent[0]['messages'][0]['content']


def test_standalone_cache_invalidated_on_revision(knowledge, monkeypatch):
    from app.modules.identity.models import User
    _, actor, sessions = knowledge
    answer_cache._entries.clear()
    calls = []
    monkeypatch.setattr(provider, 'chat', lambda q: (calls.append(q) or 'Ответ', [{'title': 'A [v1]'}]))
    with sessions() as s:
        user = s.get(User, actor.id)
        row = service.create(s, user, 'A', 'Правило', 'text')
        service.process_one(s)
        service.chat(s, user, 'Вопрос')
        service.chat(s, user, 'Вопрос')
        assert len(calls) == 1
        service.change(s, user, row['id'], body='Новое правило')
        service.process_one(s)
        service.chat(s, user, 'Вопрос')
        assert len(calls) == 2
    answer_cache._entries.clear()
