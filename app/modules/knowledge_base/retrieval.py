"""Fallback passage search over the current, active Callmind sources."""
import heapq
import re
from sqlalchemy import select
from sqlalchemy.orm import load_only
from .models import KnowledgeSource as Source
from .service import is_expired

STOP = set('что как для при или это этот эта какие какой какая когда где кто чем почему ли на по из от до в во с со к о об у и а не the is of to and'.split())


def terms(text):
    words = re.findall(r'[^\W_]+', text.casefold(), flags=re.UNICODE)
    return {word[:5] for word in words if len(word) >= 3 and word not in STOP}


def local_passages(session, query, limit=8, vector_results=()):
    wanted = terms(query)
    anchors = []
    for rank, item in enumerate(vector_results):
        if not isinstance(item, dict) or not isinstance(item.get('text'), str):
            continue
        text = ' '.join(item['text'].split()).casefold()
        if len(text) >= 48:
            for offset in {0, max(0, len(text) // 2 - 48), max(0, len(text) - 96)}:
                anchors.append((rank, text[offset:offset + 96]))
    if not wanted and not anchors:
        return []
    best = []
    rows = session.scalars(select(Source).options(load_only(
        Source.id, Source.title, Source.revision, Source.body, Source.valid_until
    )).where(Source.status == 'ready').execution_options(yield_per=20))
    for row in rows:
        if is_expired(row):
            continue
        body = row.body
        if anchors:
            normalized = ' '.join(body.split())
            folded = normalized.casefold()
            for rank, anchor in anchors:
                pos = folded.find(anchor)
                if pos >= 0:
                    start = max(0, pos - 1000)
                    entry = (1000 - rank, -row.id, -start, row.title + f' [v{row.revision}]',
                             normalized[start:start + 4000])
                    if len(best) < limit:
                        heapq.heappush(best, entry)
                    elif entry > best[0]:
                        heapq.heapreplace(best, entry)
                    break
        for offset in range(0, len(body), 3500):
            passage = body[offset:offset + 4000]
            hits = wanted & terms(passage)
            if not hits:
                continue
            score = len(hits) + 0.25 * len(wanted & terms(row.title))
            entry = (score, -row.id, -offset, row.title + f' [v{row.revision}]', passage)
            if len(best) < limit:
                heapq.heappush(best, entry)
            elif entry > best[0]:
                heapq.heapreplace(best, entry)
    return [{'title': item[3], 'text': item[4]} for item in sorted(best, reverse=True)]
