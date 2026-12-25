"""Server-only AnythingLLM REST client."""
import os
from urllib.parse import quote
import httpx


class KnowledgeEngineError(Exception):
    pass


def configured():
    return all(os.getenv(k, '').strip() for k in
               ('ANYTHINGLLM_URL', 'ANYTHINGLLM_API_KEY', 'ANYTHINGLLM_WORKSPACE'))


def request(path, payload):
    if not configured():
        raise KnowledgeEngineError('AnythingLLM не настроен')
    url = os.environ['ANYTHINGLLM_URL'].rstrip('/') + '/api/v1' + path
    try:
        response = httpx.post(url, json=payload, headers={
            'Authorization': 'Bearer ' + os.environ['ANYTHINGLLM_API_KEY']
        }, timeout=180, follow_redirects=False)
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
    result = request(workspace() + '/update-embeddings', {'adds': adds, 'deletes': deletes})
    if not result.get('workspace'):
        raise KnowledgeEngineError('Не удалось обновить индекс AnythingLLM')


def chat(message):
    result = request(workspace() + '/chat', {'message': message, 'mode': 'query'})
    if not result.get('textResponse'):
        raise KnowledgeEngineError('AnythingLLM не вернул ответ')
    return result['textResponse'], result.get('sources') or []
