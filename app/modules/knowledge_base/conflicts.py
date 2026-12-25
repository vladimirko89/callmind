"""Incremental, reviewable conflict detection over indexed source passages."""
import hashlib
import json
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.orm import load_only
from fastapi import HTTPException
from app.modules.settings.service import getset
from .models import KnowledgeSource as Source, KnowledgeScan as Scan, KnowledgeConflict as Conflict
from . import provider

WINDOW = 6000
STEP = 5600


def enqueue(s, source, reset=False):
    job = s.scalar(select(Scan).where(Scan.source_id == source.id, Scan.revision == source.revision))
    if not job:
        s.add(Scan(source_id=source.id, revision=source.revision))
    elif reset and job.status in ('done', 'error'):
        job.cursor, job.status, job.error = 0, 'queued', ''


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
    titles = {r.title + f' [v{r.revision}]': r for r in ready if r.id != source.id}
    try:
        candidates = provider.search(passage[:4000]) if titles else []
        candidates = [c for c in candidates if (c.get('metadata') or {}).get('title') in titles
                      and isinstance(c.get('text'), str)][:6]
        findings = provider.compare(passage, candidates, key) if candidates else []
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
                    other = titles[candidate['metadata']['title']]
                    s.refresh(other, attribute_names=['status', 'revision', 'valid_until', 'title'])
                    a, b = finding['quote_a'], finding['quote_b']
                    if (other.status != 'ready' or candidate['metadata']['title'] != other.title + f' [v{other.revision}]'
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
            job.cursor += STEP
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
    s.commit()
    return {'ok': True}
