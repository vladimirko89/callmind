"""Read model SSE while preserving the response shape used by billing."""
import json
import httpx
from .provider import KnowledgeEngineError


def stream_post(on_delta, url, **kwargs):
    payload = dict(kwargs['json'])
    payload.update(stream=True, stream_options={'include_usage': True})
    kwargs['json'] = payload
    content, usage, completed, truncated = [], {}, False, False
    with httpx.stream('POST', url, **kwargs) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith('data:'):
                continue
            data = line[5:].strip()
            if data == '[DONE]':
                completed = True
                break
            event = json.loads(data)
            if event.get('usage'):
                usage = event['usage']
            for choice in event.get('choices') or []:
                if choice.get('finish_reason') == 'length':
                    truncated = True
                if choice.get('finish_reason') == 'stop':
                    completed = True
                delta = (choice.get('delta') or {}).get('content')
                if isinstance(delta, str) and delta:
                    content.append(delta)
                    on_delta(delta)
    if truncated:
        raise KnowledgeEngineError('Ответ достиг ограничения длины. Уточните вопрос или повторите запрос.')
    if not content or not completed:
        raise KnowledgeEngineError('Поток ответа прерван. Повторите запрос.')
    # The caller invokes raise_for_status(), which requires an attached request.
    return httpx.Response(200, request=httpx.Request('POST', url),
                          json={'choices': [{'message': {'content': ''.join(content)}}], 'usage': usage})
