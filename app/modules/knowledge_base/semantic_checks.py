"""Local semantic discovery and explicitly requested cloud confirmation."""
import hashlib
import json
import re
from sqlalchemy import select
from sqlalchemy.orm import load_only
from fastapi import HTTPException
from app.modules.settings.service import getset
from .models import KnowledgeSource as Source, KnowledgeScan as Scan, KnowledgeCandidate as Candidate
from .models import KnowledgeConflict as Conflict
from . import provider
from .conflicts import enqueue, verified_quote
from .service import is_expired

SIZE = 2200
STEP = 1900


def mode(s):
    return 'cloud' if getset(s, 'knowledge_check_mode', 'local') == 'cloud' else 'local'


def paused(s):
    return getset(s, 'knowledge_check_paused', '0') == '1'


def normalized(text):
    return ' '.join(text.split()).casefold()


def locate_chunk(body, text):
    """Find a verifiable anchor even when the engine reformats the surrounding chunk."""
    from difflib import SequenceMatcher

    text = re.sub(r'^\s*<document_metadata>.*?</document_metadata>\s*', '', text, flags=re.S).strip()
    words = re.findall(r'\w+', text, flags=re.UNICODE)
    if not body or len(words) < 3:
        return None
    width = min(8, len(words))
    last = len(words) - width
    # Spread anchors across the chunk, including its end. Limit work per result.
    starts = sorted({round(last * n / 11) for n in range(12)})
    wanted = [word.casefold() for word in words]
    best = None
    for start in starts:
        pattern = r'(?<!\w)' + r'[\W_]+'.join(re.escape(w) for w in words[start:start + width]) + r'(?!\w)'
        for number, match in enumerate(re.finditer(pattern, body, flags=re.I | re.UNICODE)):
            if number >= 3:
                break
            # Compare nearby words to select the most informative anchor.
            left = max(0, match.start() - min(1200, start * 9))
            right = min(len(body), match.end() + 1200)
            nearby = [w.casefold() for w in re.findall(r'\w+', body[left:right])]
            score = SequenceMatcher(None, wanted, nearby, autojunk=False).find_longest_match().size
            if best is None or score > best[0]:
                best = (score, match.start(), match.end())
    if best is None:
        return None
    _, start, end = best
    # Return only text from the authoritative current revision, including the anchor.
    offset = max(0, start - min(300, max(0, SIZE - (end - start))))
    return body[offset:max(end, offset + SIZE)]


_UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', re.I)
_REF = re.compile(r'^callmind:source:(\d+):revision:(\d+)$')


def source_index(rows):
    """Index current revisions by the stored engine location and document UUID."""
    index = {}
    for row in rows:
        path = row.engine_path or ''
        if not path:
            continue
        keys = {path}
        keys.update(m.group().lower() for m in _UUID.finditer(path))
        for key in keys:
            index.setdefault(key, []).append(row)
    return index


def resolve_source(result, index, by_id):
    meta = result.get('metadata') or {}
    if not isinstance(meta, dict):
        return None
    ref = meta.get('docSource')
    if isinstance(ref, str) and ref.startswith('callmind:'):
        match = _REF.fullmatch(ref)
        row = by_id.get(int(match[1])) if match else None
        return row if row and row.revision == int(match[2]) else None
    matches = set()
    rows = {}
    for value in (meta.get('docpath'), meta.get('docPath'), meta.get('source'),
                  meta.get('id'), meta.get('docId'), result.get('id')):
        if not isinstance(value, str):
            continue
        keys = [value] + [m.group().lower() for m in _UUID.finditer(value)]
        for key in keys:
            for row in index.get(key, []):
                matches.add(row.id)
                rows[row.id] = row
    return rows[next(iter(matches))] if len(matches) == 1 else None


def fingerprint(a, b):
    parts = sorted([a, b], key=lambda x: (x[0], x[1], x[2]))
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def discover_one(s):
    if paused(s) or not provider.configured():
        return False
    ready = [r for r in s.scalars(select(Source).options(load_only(
        Source.id, Source.title, Source.revision, Source.status, Source.valid_until, Source.engine_path
    )).where(Source.status == 'ready')) if not is_expired(r)]
    for row in ready:
        enqueue(s, row)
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
    passage = source.body[job.cursor:job.cursor + SIZE]
    try:
        index = source_index(ready)
        by_id = {row.id: row for row in ready}
        bodies = {}
        from .focus import focused_pairs
        from .triage import duplicate
        from .hygiene import substantive_parts, context_for
        query_text = ' '.join(substantive_parts(passage)).strip()
        if not query_text:
            job.cursor += STEP
            if job.cursor >= len(source.body):
                job.status = 'done'
            s.commit()
            return True
        results = provider.search(query_text)
        for result in results:
            if not isinstance(result, dict):
                continue
            score = result.get('score')
            if isinstance(score, (float, int)) and score < 0.50:
                continue
            other = resolve_source(result, index, by_id)
            if not other or other.id == source.id:
                continue
            text = result.get('text')
            if not isinstance(text, str):
                continue
            if other.id not in bodies:
                bodies[other.id] = s.scalar(select(Source.body).where(Source.id == other.id)) or ''
            chunk = locate_chunk(bodies[other.id], text)
            if not chunk:
                continue
            for qa, qb, shared in focused_pairs(passage, chunk):
                a = (source.id, source.revision, qa)
                b = (other.id, other.revision, qb)
                key = fingerprint(a, b)
                if s.scalar(select(Candidate.id).where(Candidate.fingerprint == key)):
                    continue
                if duplicate(s, a, b, include_pending=True):
                    continue
                ca = context_for(source.body, qa, job.cursor)
                cb = context_for(bodies[other.id], qb)
                s.add(Candidate(fingerprint=key, source_a=a[0], revision_a=a[1], quote_a=a[2],
                    source_b=b[0], revision_b=b[1], quote_b=b[2],
                    context_a=ca, context_b=cb,
                    category='attention' if shared else 'related'))
        job.cursor += STEP
        job.candidate_offset, job.candidate_order = 0, ''
        if job.cursor >= len(source.body):
            job.status = 'done'
        s.commit()
    except provider.KnowledgeEngineError as exc:
        s.rollback()
        job.status, job.error = 'error', str(exc)
        s.commit()
    return True


def current_pair(s, candidate):
    from .service import is_expired
    a, b = s.get(Source, candidate.source_a), s.get(Source, candidate.source_b)
    return bool(a and b and a.status == b.status == 'ready'
        and a.revision == candidate.revision_a and b.revision == candidate.revision_b
        and not is_expired(a) and not is_expired(b))


def confirm_one(s):
    if paused(s) or mode(s) != 'cloud':
        return False
    row = s.scalar(select(Candidate).where(Candidate.status == 'queued').order_by(Candidate.id).limit(1))
    if not row:
        return False
    key = getset(s, 'knowledge_deepseek_api_key', '').strip()
    if not current_pair(s, row):
        row.status = 'obsolete'
        s.commit()
        return True
    if not key:
        row.status, row.error = 'error', 'Токен ИИ не подключён'
        s.commit()
        return True
    try:
        from .tariff import make_post
        post = make_post(s, row.requested_by, 'check')
        options = {'post': post} if post else {}
        if row.context_a or row.context_b:
            options['context_a'] = row.context_a
        result = provider.compare(row.quote_a, [{'text': row.quote_b, 'metadata': {'context': row.context_b}}], key, **options)
        usage = getattr(result, 'usage', None) or {}
        scan = s.scalar(select(Scan).where(Scan.source_id == row.source_a, Scan.revision == row.revision_a))
        if scan:
            scan.prompt_tokens += max(0, int(usage.get('prompt_tokens') or 0))
            scan.cache_hit_tokens += max(0, int(usage.get('prompt_cache_hit_tokens') or 0))
            scan.completion_tokens += max(0, int(usage.get('completion_tokens') or 0))
            scan.usage_requests += 1
        s.commit()
        # The source may have changed during the external request.
        s.expire_all()
        if not current_pair(s, row):
            row.status = 'obsolete'
        else:
            for finding in result:
                if int(finding.get('candidate', -1)) != 0:
                    continue
                a = verified_quote(row.quote_a, finding.get('quote_a'))
                b = verified_quote(row.quote_b, finding.get('quote_b'))
                digest = fingerprint((row.source_a, row.revision_a, a), (row.source_b, row.revision_b, b))
                if not s.scalar(select(Conflict.id).where(Conflict.fingerprint == digest)):
                    s.add(Conflict(fingerprint=digest, rule_key=row.rule_key, source_a=row.source_a, revision_a=row.revision_a,
                        source_b=row.source_b, revision_b=row.revision_b, quote_a=a, quote_b=b,
                        explanation=str(finding.get('explanation', ''))[:2000]))
            row.status = 'confirmed' if result else 'no_conflict'
        row.error = ''
        s.commit()
    except (provider.KnowledgeEngineError, HTTPException, ValueError, TypeError, KeyError) as exc:
        s.rollback()
        row.status, row.error = 'error', str(getattr(exc, 'detail', exc))[:1000]
        s.commit()
    return True
