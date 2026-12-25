"""Server-only AnythingLLM REST client."""
import os
from urllib.parse import quote
import httpx


class KnowledgeEngineError(Exception):
    pass


def configured():
    return all(os.getenv(k, '').strip() for k in
               ('ANYTHINGLLM_URL', 'ANYTHINGLLM_API_KEY', 'ANYTHINGLLM_WORKSPACE'))


def request(path, payload=None):
    if not configured():
        raise KnowledgeEngineError('AnythingLLM не настроен')
    url = os.environ['ANYTHINGLLM_URL'].rstrip('/') + '/api/v1' + path
    try:
        options = dict(headers={'Authorization': 'Bearer ' + os.environ['ANYTHINGLLM_API_KEY']},
                       timeout=180, follow_redirects=False)
        response = (httpx.get(url, **options) if payload is None else
                    httpx.post(url, json=payload, **options))
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or data.get('error'):
            raise KnowledgeEngineError('AnythingLLM отклонил запрос')
        return data
    except (httpx.HTTPError, ValueError) as exc:
        raise KnowledgeEngineError('Ошибка связи с AnythingLLM') from exc


def workspace():
    return '/workspace/' + quote(os.environ.get('ANYTHINGLLM_WORKSPACE', ''), safe='')


def upload_text(title, body):
    result = request('/document/raw-text', {
        'textContent': body, 'metadata': {'title': title[:255]}
    })
    try:
        return result['documents'][0]['location']
    except (KeyError, IndexError, TypeError) as exc:
        raise KnowledgeEngineError('AnythingLLM не вернул путь документа') from exc


def embeddings(adds, deletes):
    # AnythingLLM can return HTTP 200 even when vectorization failed. Add and
    # verify first so a failed replacement cannot remove the previous version.
    def update(add, delete):
        result = request(workspace() + '/update-embeddings', {'adds': add, 'deletes': delete})
        if not result.get('workspace'):
            raise KnowledgeEngineError('Не удалось обновить индекс AnythingLLM')

    def indexed_paths():
        result = request(workspace())
        try:
            docs = result['workspace'][0]['documents']
            return {doc['docpath'] for doc in docs}
        except (KeyError, IndexError, TypeError) as exc:
            raise KnowledgeEngineError('Не удалось проверить индекс AnythingLLM') from exc

    if adds:
        update(adds, [])
        if not set(adds).issubset(indexed_paths()):
            raise KnowledgeEngineError('AnythingLLM не подтвердил индексацию документа')
    if deletes:
        update([], deletes)
        if set(deletes) & indexed_paths():
            raise KnowledgeEngineError('AnythingLLM не подтвердил удаление документа из индекса')


def chat(message):
    result = request(workspace() + '/chat', {'message': message, 'mode': 'query'})
    if not result.get('textResponse'):
        raise KnowledgeEngineError('AnythingLLM не вернул ответ')
    return result['textResponse'], result.get('sources') or []
