"""Incremental, reviewable conflict detection over indexed source passages."""
import hashlib
import json
import re
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.orm import load_only
from fastapi import HTTPException
from app.modules.settings.service import getset
from .models import KnowledgeSource as Source, KnowledgeScan as Scan, KnowledgeConflict as Conflict, KnowledgeDecision
from . import provider

WINDOW = 6000
STEP = 5600


def candidate_passages(source, others, limit=6, semantic_results=()):
    """Compare current Callmind text directly, including unindexed search results."""
    from .retrieval import terms
    wanted = terms(source)
    anchors = []
    for rank, result in enumerate(semantic_results):
        if not isinstance(result, dict) or not isinstance(result.get('text'), str):
            continue
        text = ' '.join(result['text'].casefold().split())
        if 12 <= len(text) < 48:
            anchors.append((rank, text))
        elif len(text) >= 48:
            anchors.extend((rank, text[i:i + 96]) for i in
                           {0, max(0, len(text) // 2 - 48), max(0, len(text) - 96)})
    ranked = []
    for other in others:
        body = other.body
        if not body:
            continue
        windows = (body[i:i + WINDOW] for i in range(0, len(body), STEP))
        def relevance(text):
            normalized = ' '.join(text.casefold().split())
            ranks = [rank for rank, anchor in anchors if anchor in normalized]
            return (1000 - min(ranks) if ranks else 0) + len(wanted & terms(text))
        best = max(windows, key=relevance)
        score = relevance(best)
        ranked.append((score, -other.id, other, best))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [{'text': text, 'metadata': {'source_id': row.id, 'revision': row.revision,
                                      'title': getattr(row, 'title', '')}}
            for _, _, row, text in ranked[:limit]]


_PRICE = re.compile(r'(?<!\w)(\d+(?:[.,]\d+)?)\s*(руб(?:лей|ля|ль)?\.?|₽)', re.IGNORECASE)
_FACT = re.compile(
    r'(?<!\w)(?:\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|'
    r'\d{4}-\d{2}-\d{2}|'
    r'\d+(?:[.,]\d+)?\s*(?:%|процент(?:ов|а)?\b|д(?:ень|ня|ней|ни)\b|'
    r'сут(?:ки|ок)\b|час(?:а|ов)?\b|минут(?:а|ы|у)?\b|'
    r'кг\b|грамм(?:а|ов)?\b|литр(?:а|ов)?\b|'
    r'штук(?:а|и|у)?\b|единиц(?:а|ы|у)?\b|руб(?:лей|ля|ль)?\.?|₽))',
    re.IGNORECASE)


def price_difference(passage, candidate):
    """Flag changed prices in otherwise identical wording for human review."""
    other = candidate['text']
    if len(passage) > 1500 or len(other) > 1500:
        return False
    def signature(text):
        return ' '.join(_PRICE.sub('# руб', text.casefold()).split())
    def amounts(text):
        return [match.group(1).replace(',', '.') for match in _PRICE.finditer(text)]
    return (bool(amounts(passage)) and bool(amounts(other))
            and amounts(passage) != amounts(other) and signature(passage) == signature(other))


def fact_difference(passage, candidate):
    """Detect changed measurements or dates in otherwise identical statements."""
    other = candidate['text']
    if len(passage) > 1500 or len(other) > 1500:
        return False
    def values(text):
        return [re.sub(r'\s+', '', m.group()).casefold().replace(',', '.') for m in _FACT.finditer(text)]
    def signature(text):
        # Preserve units so different measures remain different conditions.
        def mask(match):
            value = match.group()
            if re.fullmatch(r'\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d{2}-\d{2}', value):
                return '#дата'
            return re.sub(r'^\d+(?:[.,]\d+)?', '#', value)
        return ' '.join(_FACT.sub(mask, text.casefold()).split())
    return bool(values(passage)) and values(passage) != values(other) and signature(passage) == signature(other)


def verified_quote(text, quote):
    if not isinstance(quote, str) or not quote.strip() or len(quote) > 1500:
        raise provider.KnowledgeEngineError('ИИ вернул некорректную цитату. Повторите проверку')
    quote = quote.strip()
    if quote in text:
        return quote
    pattern = r'\s+'.join(re.escape(part) for part in quote.split())
    match = re.search(pattern, text)
    if not match:
        raise provider.KnowledgeEngineError('Не удалось подтвердить цитату ИИ. Повторите проверку')
    return match.group()


def enqueue(s, source, reset=False):
    job = s.scalar(select(Scan).where(Scan.source_id == source.id, Scan.revision == source.revision))
    if not job:
        s.add(Scan(source_id=source.id, revision=source.revision))
    elif job.status == 'obsolete' or (reset and job.status in ('done', 'error')):
        job.cursor, job.candidate_offset, job.status, job.error = 0, 0, 'queued', ''
        job.candidate_order = ''


def scan_one(s):
    key = getset(s, 'knowledge_deepseek_api_key', '').strip()
    if not key:
        return False
    ready = list(s.scalars(select(Source).options(load_only(
        Source.id, Source.title, Source.revision, Source.status, Source.valid_until
    )).where(Source.status == 'ready')))
    from .service import is_expired
    ready = [r for r in ready if not is_expired(r)]
    for source in ready:
        enqueue(s, source)
    s.commit()
    job = s.scalar(select(Scan).where(Scan.status == 'queued').order_by(Scan.id).limit(1))
    if not job:
        return False
    source = next((r for r in ready if r.id == job.source_id and r.revision == job.revision), None)
    if not source:
        job.status = 'obsolete'
        s.commit()
        return True
    if job.cursor >= len(source.body):
        job.status = 'done'
        s.commit()
        return True
    passage = source.body[job.cursor:job.cursor + WINDOW]
    try:
        others = [r for r in ready if r.id != source.id]
        # Snapshot the ranked source IDs for this window. Search prioritizes
        # candidates, while the remaining sources are still checked in batches.
        if job.candidate_order:
            order = json.loads(job.candidate_order)
            by_id = {r.id: r for r in others}
            # Keep offsets stable when a source is removed during the scan.
            batch_ids = order[job.candidate_offset:job.candidate_offset + 6]
            batch = [by_id[i] for i in batch_ids if i in by_id]
            try:
                semantic = provider.search(passage[:4000]) if batch else []
            except provider.KnowledgeEngineError:
                semantic = []
            candidates = candidate_passages(passage, batch, semantic_results=semantic)
            total = len(order)
        else:
            semantic = []
            if others:
                try:
                    semantic = provider.search(passage[:4000])
                except provider.KnowledgeEngineError:
                    pass  # Fall back to the full local comparison.
            ranked = candidate_passages(passage, others, limit=None, semantic_results=semantic)
            order = [c['metadata']['source_id'] for c in ranked]
            job.candidate_order = json.dumps(order)
            candidates = ranked[:6]
            total = len(order)
        findings, remaining, indexes = [], [], []
        for index, candidate in enumerate(candidates):
            if price_difference(passage, candidate):
                findings.append({'candidate': index, 'quote_a': passage.strip(),
                    'quote_b': candidate['text'].strip(),
                    'explanation': 'В одинаково сформулированных условиях указаны разные цены.'})
            elif fact_difference(passage, candidate):
                findings.append({'candidate': index, 'quote_a': passage.strip(),
                    'quote_b': candidate['text'].strip(),
                    'explanation': 'В одинаково сформулированных условиях указаны разные значения или даты.'})
            else:
                remaining.append(candidate)
                indexes.append(index)
        if remaining:
            result = provider.compare(passage, remaining, key)
            usage = getattr(result, 'usage', None) or {}
            job.prompt_tokens += max(0, int(usage.get('prompt_tokens') or 0))
            job.cache_hit_tokens += max(0, int(usage.get('prompt_cache_hit_tokens') or 0))
            job.completion_tokens += max(0, int(usage.get('completion_tokens') or 0))
            job.usage_requests += 1
            s.commit()  # Preserve paid usage even if evidence validation fails.
            for finding in result:
                try:
                    index = int(finding['candidate'])
                    if not 0 <= index < len(indexes):
                        raise ValueError()
                    findings.append(dict(finding, candidate=indexes[index]))
                except (KeyError, TypeError, ValueError):
                    raise provider.KnowledgeEngineError('ИИ вернул некорректный результат проверки') from None
        # A concurrent edit invalidates the comparison.
        s.expire_all()
        current = s.get(Source, source.id)
        if current.status != 'ready' or current.revision != job.revision:
            job.status = 'obsolete'
        else:
            for finding in findings:
                try:
                    index = int(finding['candidate'])
                    if not 0 <= index < len(candidates):
                        continue
                    candidate = candidates[index]
                    other = s.get(Source, candidate['metadata']['source_id'])
                    if not other:
                        continue
                    s.refresh(other, attribute_names=['status', 'revision', 'valid_until', 'title'])
                    a = verified_quote(passage, finding.get('quote_a'))
                    b = verified_quote(candidate['text'], finding.get('quote_b'))
                    if (other.status != 'ready' or candidate['metadata']['revision'] != other.revision
                            or is_expired(other) or not a or not b or
                            len(a) > 1500 or len(b) > 1500 or a not in passage or b not in candidate['text']):
                        continue
                    pairs = sorted([(source.id, source.revision, a), (other.id, other.revision, b)])
                    digest = hashlib.sha256(json.dumps(pairs, ensure_ascii=False).encode()).hexdigest()
                    if not s.scalar(select(Conflict.id).where(Conflict.fingerprint == digest)):
                        s.add(Conflict(fingerprint=digest, source_a=source.id, revision_a=source.revision,
                            source_b=other.id, revision_b=other.revision, quote_a=a, quote_b=b,
                            explanation=str(finding.get('explanation', ''))[:2000]))
                except (KeyError, IndexError, TypeError, ValueError):
                    continue
            job.candidate_offset += 6
            if job.candidate_offset >= total:
                job.cursor += STEP
                job.candidate_offset = 0
                job.candidate_order = ''
                if job.cursor >= len(source.body):
                    job.status = 'done'
        s.commit()
    except provider.KnowledgeEngineError as exc:
        s.rollback()
        job.status, job.error = 'error', str(exc)
        s.commit()
    return True


def review(s, id, user, status, reason):
    if status not in ('dismissed', 'deferred', 'resolved') or not reason.strip() or len(reason) > 2000:
        raise HTTPException(422, 'Укажите решение и причину до 2000 символов')
    row = s.get(Conflict, id)
    if not row:
        raise HTTPException(404, 'Противоречие не найдено')
    row.status, row.reason = status, reason.strip()
    row.reviewed_by, row.reviewed_at = user.id, datetime.now(timezone.utc)
    s.add(KnowledgeDecision(conflict_id=row.id, status=status, reason=row.reason,
                            reviewed_by=user.id, reviewed_at=row.reviewed_at))
    s.commit()
    return {'ok': True}
