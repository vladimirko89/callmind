import json
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only
from app.core.database import db
from app.modules.identity.auth import current_user, manager
from .models import KnowledgeSource as Source, KnowledgeRevision as Revision, KnowledgeMessage as Message
from . import service, provider
from .policy import require_knowledge
from .limits import limits
from . import archives
from . import conflicts
from .models import KnowledgeConflict as Conflict, KnowledgeScan as Scan, KnowledgeDecision as Decision, KnowledgeCandidate as Candidate
from app.modules.settings.service import getset, setset

router = APIRouter(prefix='/api/knowledge', dependencies=[Depends(require_knowledge)])


class TextInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    body: str = Field(min_length=1, max_length=service.MAX_TEXT)
    valid_until: str | None = None


class ValidityInput(BaseModel):
    valid_until: str = ''


class ReviewInput(BaseModel):
    status: str
    reason: str = Field(min_length=1, max_length=2000)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = Field(default=None, max_length=36)

class FolderInput(BaseModel):
    path: str = Field(max_length=1000)

def folder_path(value):
    value = str(value or '').replace('\\', '/').strip('/')
    if not value:
        return ''
    parts = value.split('/')
    if len(parts) > 12 or len(value) > 1000 or any(not p.strip() or p in ('.','..') or ':' in p for p in parts):
        raise HTTPException(422, 'Некорректный путь папки')
    return '/'.join(p.strip() for p in parts)

@router.get('/folders')
def folders(user=Depends(manager), s: Session = Depends(db)):
    return json.loads(getset(s, 'knowledge_folders', '[]'))

@router.post('/folders')
def add_folder(p: FolderInput, user=Depends(manager), s: Session = Depends(db)):
    path = folder_path(p.path)
    if not path:
        raise HTTPException(422, 'Укажите имя папки')
    service.lock_writes(s)
    paths = json.loads(getset(s, 'knowledge_folders', '[]'))
    parts = path.split('/')
    paths = sorted(set(paths) | {'/'.join(parts[:i]) for i in range(1,len(parts)+1)})
    setset(s, 'knowledge_folders', json.dumps(paths, ensure_ascii=False))
    s.commit()
    return {'path':path}

@router.delete('/folders')
def delete_folder(path: str, user=Depends(manager), s: Session = Depends(db)):
    path = folder_path(path)
    if not path:
        raise HTTPException(422, 'Корневую папку удалить нельзя')
    service.lock_writes(s)
    def inside(value):
        return value == path or (value or '').startswith(path + '/')
    rows = [r for r in s.scalars(select(Source).where(Source.status != 'deleted'))
            if inside(r.folder_path)]
    if any(r.status in ('queued', 'processing') for r in rows):
        raise HTTPException(409, 'В папке есть источники в обработке. Повторите после её завершения')
    paths = json.loads(getset(s, 'knowledge_folders', '[]'))
    setset(s, 'knowledge_folders', json.dumps([p for p in paths if not inside(p)], ensure_ascii=False))
    from datetime import datetime, timezone
    for row in rows:
        row.status, row.operation, row.error = 'queued', 'delete', ''
        row.updated_by = user.id
        row.updated_at = datetime.now(timezone.utc)
    s.commit()
    return {'ok': True, 'sources_queued': len(rows)}


@router.patch('/sources/{id}/folder')
def move_source(id: int, p: FolderInput, user=Depends(manager), s: Session = Depends(db)):
    service.lock_writes(s)
    row = service.source_or_404(s, id)
    row.folder_path = folder_path(p.path)
    s.commit()
    return service.serialize(row)


@router.get('/status')
def status(user=Depends(current_user), s: Session = Depends(db)):
    config = limits(s)
    return {'configured': provider.configured(), 'can_manage': user.role in ('admin', 'supervisor'),
            'file_limit': config['knowledge_source_limit'], **config}


class CheckModeInput(BaseModel):
    mode: str


class CandidateSelection(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


@router.post('/conflicts/mode')
def set_check_mode(p: CheckModeInput, user=Depends(manager), s: Session = Depends(db)):
    if p.mode not in ('local', 'cloud'):
        raise HTTPException(422, 'Неизвестный режим проверки')
    service.lock_writes(s)
    setset(s, 'knowledge_check_mode', p.mode)
    s.commit()
    return {'mode': p.mode}


def current_candidates():
    from .models import KnowledgeCandidate as Candidate
    from sqlalchemy.orm import aliased
    from sqlalchemy import or_
    from datetime import datetime, timezone
    a, b = aliased(Source), aliased(Source)
    today = datetime.now(timezone.utc).date().isoformat()
    return (select(Candidate).join(a, Candidate.source_a == a.id).join(b, Candidate.source_b == b.id)
        .where(Candidate.status.not_in(('removed', 'obsolete')),
               a.status == 'ready', b.status == 'ready',
               a.revision == Candidate.revision_a, b.revision == Candidate.revision_b,
               or_(a.valid_until == '', a.valid_until >= today),
               or_(b.valid_until == '', b.valid_until >= today)))


@router.get('/conflicts/candidates/summary')
def candidate_summary(user=Depends(manager), s: Session = Depends(db)):
    from sqlalchemy import func, case, distinct
    counts = dict.fromkeys(('likely', 'attention', 'similar', 'related', 'duplicates', 'priority', 'pending_triage'), 0)
    duplicate = Candidate.duplicate_of.is_not(None)
    key = case((Candidate.rule_key != '', Candidate.rule_key), else_=Candidate.fingerprint)
    grouped = current_candidates().with_only_columns(Candidate.category, duplicate, func.count(distinct(key))).group_by(
        Candidate.category, duplicate)
    for category, is_duplicate, count in s.execute(grouped):
        key = 'duplicates' if is_duplicate else category
        if key in counts:
            counts[key] += count
    counts['pending_triage'] = s.scalar(current_candidates().with_only_columns(func.count())
        .where(Candidate.triage_state == 'pending')) or 0
    counts['priority'] = counts['likely'] + counts['attention']
    return counts


@router.get('/conflicts/candidates')
def list_candidates(offset: int = 0, limit: int = 500, category: str = 'all',
                    grouped: bool = False, rule_key: str = '',
                    user=Depends(manager), s: Session = Depends(db)):
    from sqlalchemy import case, func
    import re
    if offset < 0 or not 1 <= limit <= 500 or category not in ('all', 'priority', 'likely', 'attention', 'similar', 'related', 'duplicates'):
        raise HTTPException(422, 'Некорректный фильтр или страница')
    query = current_candidates()
    if rule_key:
        if not re.fullmatch(r'[0-9a-f]{64}', rule_key):
            raise HTTPException(422, 'Некорректный ключ правила')
        query = query.where(Candidate.rule_key == rule_key)
    if category == 'duplicates':
        query = query.where(Candidate.duplicate_of.is_not(None))
    elif category != 'all':
        query = query.where(Candidate.duplicate_of.is_(None))
        query = query.where(Candidate.category.in_(('likely', 'attention'))) if category == 'priority' else query.where(Candidate.category == category)
    order = (case((Candidate.category == 'likely', 0), (Candidate.category == 'attention', 1), else_=2),
             Candidate.priority.desc(), Candidate.id.desc())
    if grouped:
        key = case((Candidate.rule_key != '', Candidate.rule_key), else_=Candidate.fingerprint)
        ranked = query.with_only_columns(Candidate.id,
            func.row_number().over(partition_by=key, order_by=order).label('rn'),
            func.count().over(partition_by=key).label('members')).order_by(None).subquery()
        query = select(Candidate, ranked.c.members).join(ranked, Candidate.id == ranked.c.id).where(ranked.c.rn == 1)
    query = query.order_by(*order).offset(offset).limit(limit)
    result = []
    for item in s.execute(query):
        row, members = (item[0], item[1]) if grouped else (item[0], 1)
        a, b = s.get(Source, row.source_a), s.get(Source, row.source_b)
        result.append({'id': row.id, 'status': row.status, 'error': row.error,
            'category': row.category, 'reason': row.triage_reason, 'priority': row.priority,
            'duplicate_of': row.duplicate_of, 'triage_state': row.triage_state,
            'rule_key': row.rule_key, 'members': members,
            'a': {'id': a.id, 'title': a.title, 'quote': row.quote_a},
            'b': {'id': b.id, 'title': b.title, 'quote': row.quote_b},
            'context_a': row.context_a, 'context_b': row.context_b})
    return result


@router.post('/conflicts/candidates/confirm')
def confirm_candidates(p: CandidateSelection, user=Depends(manager), s: Session = Depends(db)):
    from .models import KnowledgeCandidate as Candidate
    from .semantic_checks import mode, current_pair
    service.lock_writes(s)
    if mode(s) != 'cloud' or not getset(s, 'knowledge_deepseek_api_key', '').strip():
        raise HTTPException(409, 'Включите облачный режим и подключите токен ИИ')
    rows = list(s.scalars(select(Candidate).where(Candidate.id.in_(set(p.ids)))))
    if len(rows) != len(set(p.ids)) or any(r.status not in ('pending', 'error') or r.duplicate_of
            or r.triage_state != 'done' or not current_pair(s, r) for r in rows):
        raise HTTPException(409, 'Часть положений изменилась или уже проверяется. Обновите список')
    keys = [r.rule_key for r in rows if r.rule_key]
    if len(keys) != len(set(keys)):
        raise HTTPException(409, 'Выберите одну пару для каждого правила')
    for row in rows:
        row.status, row.error, row.requested_by = 'queued', '', user.id
    s.commit()
    return {'queued': len(rows)}


@router.post('/conflicts/candidates/confirm-remaining')
def confirm_remaining(category: str = 'priority', user=Depends(manager), s: Session = Depends(db)):
    from .models import KnowledgeCandidate as Candidate
    from .semantic_checks import mode, current_pair
    service.lock_writes(s)
    if mode(s) != 'cloud' or not getset(s, 'knowledge_deepseek_api_key', '').strip():
        raise HTTPException(409, 'Включите облачный режим и подключите токен ИИ')
    if category not in ('priority', 'likely'):
        raise HTTPException(422, 'Некорректная категория')
    count = 0
    seen = set(s.scalars(current_candidates().with_only_columns(Candidate.rule_key).where(Candidate.rule_key != '',
        Candidate.status.in_(('queued', 'confirmed', 'no_conflict')))))
    for row in s.scalars(select(Candidate).where(Candidate.status.in_(('pending', 'error')),
            Candidate.duplicate_of.is_(None), Candidate.category.in_(('likely', 'attention') if category == 'priority' else ('likely',)),
            Candidate.triage_state == 'done').order_by(Candidate.priority.desc(), Candidate.id)):
        if row.rule_key and row.rule_key in seen:
            continue
        if current_pair(s, row):
            row.status, row.error, row.requested_by = 'queued', '', user.id
            if row.rule_key:
                seen.add(row.rule_key)
            count += 1
    s.commit()
    return {'queued': count}


@router.delete('/conflicts/candidates/{id}')
def remove_candidate(id: int, user=Depends(manager), s: Session = Depends(db)):
    from .models import KnowledgeCandidate as Candidate
    service.lock_writes(s)
    row = s.get(Candidate, id)
    if not row:
        raise HTTPException(404, 'Пара не найдена')
    if row.status not in ('pending', 'error'):
        raise HTTPException(409, 'Пара уже обрабатывается или проверена')
    row.status = 'removed'
    s.commit()
    return {'ok': True}


@router.get('/conflicts')
def list_conflicts(grouped: bool = False, user=Depends(manager), s: Session = Depends(db)):
    rows = []
    for c in s.scalars(select(Conflict).order_by(Conflict.id.desc()).limit(500)):
        a, b = s.get(Source, c.source_a), s.get(Source, c.source_b)
        if not a or not b:
            continue
        current = (a.revision == c.revision_a and b.revision == c.revision_b and a.status == 'ready'
                   and b.status == 'ready' and not service.is_expired(a) and not service.is_expired(b))
        rows.append({'id': c.id, 'rule_key': c.rule_key, 'a': {'id': a.id, 'title': a.title, 'quote': c.quote_a},
                     'b': {'id': b.id, 'title': b.title, 'quote': c.quote_b},
                     'explanation': c.explanation, 'status': c.status if current else 'obsolete', 'reason': c.reason,
                     'reviewed_by': c.reviewed_by,
                     'reviewed_at': c.reviewed_at.isoformat() if c.reviewed_at else None})
    if grouped:
        groups = {}
        for row in rows:
            key = (row['rule_key'] or str(row['id']), row['status'])
            if key not in groups:
                groups[key] = dict(row, members=[])
            groups[key]['members'].append(row)
        rows = list(groups.values())
    active = {(r.id, r.revision) for r in s.scalars(select(Source).options(
        load_only(Source.id, Source.revision, Source.valid_until)).where(Source.status == 'ready'))
        if not service.is_expired(r)}
    current_jobs = [j for j in s.scalars(select(Scan)) if (j.source_id, j.revision) in active]
    jobs = [{'source_id': j.source_id, 'revision': j.revision, 'status': j.status, 'error': j.error}
            for j in current_jobs if j.status in ('queued', 'error')]
    progress = {'total': len(active), 'done': sum(j.status == 'done' for j in current_jobs),
                'queued': sum(j.status == 'queued' for j in current_jobs),
                'errors': sum(j.status == 'error' for j in current_jobs),
                'waiting': len(active) - len(current_jobs)}
    from sqlalchemy import func
    from .usage import estimate_cost
    totals = s.execute(select(func.coalesce(func.sum(Scan.prompt_tokens), 0),
        func.coalesce(func.sum(Scan.cache_hit_tokens), 0),
        func.coalesce(func.sum(Scan.completion_tokens), 0),
        func.coalesce(func.sum(Scan.usage_requests), 0))).one()
    prompt, cached, completion, requests = map(int, totals)
    from .models import KnowledgeCharge
    charged = s.scalar(select(func.coalesce(func.sum(KnowledgeCharge.charged), 0)))
    usage = {'prompt_tokens': prompt, 'cache_hit_tokens': cached,
             'completion_tokens': completion, 'requests': requests,
             'charged_rub': float(charged),
             'estimated_usd': estimate_cost(prompt, cached, completion)}
    from .semantic_checks import mode, paused
    return {'configured': bool(getset(s, 'knowledge_deepseek_api_key', '').strip()),
            'mode': mode(s), 'paused': paused(s), 'semantic_available': provider.configured(), 'conflicts': rows, 'scans': jobs, 'progress': progress, 'usage': usage}


@router.post('/conflicts/scan')
def scan_conflicts(user=Depends(manager), s: Session = Depends(db)):
    if not provider.configured():
        raise HTTPException(409, 'AnythingLLM не настроен')
    service.lock_writes(s)
    for source in s.scalars(select(Source).where(Source.status == 'ready')):
        if not service.is_expired(source):
            conflicts.enqueue(s, source, reset=True)
    s.commit()
    return {'ok': True}


def lock_check_control(s):
    # Wait for the current background operation before changing its state.
    if s.get_bind().dialect.name == 'postgresql':
        from sqlalchemy import text
        s.execute(text('SELECT pg_advisory_xact_lock(78144202)'))


@router.post('/conflicts/triage/rebuild')
def rebuild_triage(user=Depends(manager), s: Session = Depends(db)):
    lock_check_control(s)
    from sqlalchemy import update
    result = s.execute(update(Candidate).where(Candidate.status.in_(('pending', 'error')))
        .values(triage_state='pending', duplicate_of=None, category='attention',
                triage_reason='', priority=50, rule_key=''))
    s.commit()
    return {'queued': result.rowcount}


class CheckPauseInput(BaseModel):
    paused: bool


@router.post('/conflicts/pause')
def pause_check(p: CheckPauseInput, user=Depends(manager), s: Session = Depends(db)):
    lock_check_control(s)
    setset(s, 'knowledge_check_paused', '1' if p.paused else '0')
    s.commit()
    return {'paused': p.paused}


@router.post('/conflicts/reset')
def reset_check(user=Depends(manager), s: Session = Depends(db)):
    from sqlalchemy import delete
    lock_check_control(s)
    setset(s, 'knowledge_check_paused', '1')
    s.execute(delete(Candidate))
    for job in s.scalars(select(Scan)):
        job.cursor, job.candidate_offset, job.candidate_order = 0, 0, ''
        job.status, job.error = 'queued', ''
    # Keep confirmed conflicts, review history and usage accounting.
    s.commit()
    return {'paused': True}


@router.post('/conflicts/{id}/review')
def review_conflict(id: int, p: ReviewInput, user=Depends(manager), s: Session = Depends(db)):
    return conflicts.review(s, id, user, p.status, p.reason)


@router.get('/conflicts/{id}/decisions')
def conflict_decisions(id: int, user=Depends(manager), s: Session = Depends(db)):
    if not s.get(Conflict, id):
        raise HTTPException(404, 'Противоречие не найдено')
    return [{'status': d.status, 'reason': d.reason, 'reviewed_by': d.reviewed_by,
             'reviewed_at': d.reviewed_at.isoformat()}
            for d in s.scalars(select(Decision).where(Decision.conflict_id == id).order_by(Decision.id.desc()).limit(200))]


@router.get('/sources')
def sources(q: str = '', user=Depends(manager), s: Session = Depends(db)):
    stmt = select(Source).options(load_only(
        Source.id, Source.title, Source.kind, Source.filename, Source.body, Source.status,
        Source.error, Source.revision, Source.updated_by, Source.updated_at, Source.valid_until, Source.folder_path
    )).where(Source.status != 'deleted').order_by(Source.updated_at.desc())
    if q.strip():
        term = q.strip().lower()
        from sqlalchemy import func, or_
        # Escape SQL wildcard characters for literal search.
        stmt = stmt.where(or_(func.lower(Source.title).contains(term, autoescape=True),
                              func.lower(Source.body).contains(term, autoescape=True)))
    rows = s.scalars(stmt.limit(500)).all()
    result = []
    for row in rows:
        item = service.serialize(row)
        lines = [line.strip() for line in (row.body or '').splitlines() if line.strip()]
        item['preview'] = '\n'.join(lines[:3])[:360]
        if q.strip():
            pos = row.body.lower().find(q.strip().lower())
            item['excerpt'] = row.body[max(0, pos-100):max(0, pos)+300]
        result.append(item)
    return result


@router.get('/sources/{id}')
def source(id: int, user=Depends(manager), s: Session = Depends(db)):
    row = service.source_or_404(s, id)
    return service.serialize(row) | {'body': row.body}


@router.get('/sources/{id}/revisions')
def revisions(id: int, user=Depends(manager), s: Session = Depends(db)):
    service.source_or_404(s, id)
    return [{'revision': r.revision, 'title': r.title, 'body': r.body, 'created_at': r.created_at.isoformat(),
             'changed_by': r.changed_by, 'valid_until': r.valid_until} for r in s.scalars(select(Revision).where(Revision.source_id == id).order_by(Revision.revision.desc()))]


@router.post('/texts')
def add_text(p: TextInput, user=Depends(manager), s: Session = Depends(db)):
    return service.create(s, user, p.title, p.body, 'text', valid_until=p.valid_until)


async def read_file(file, s):
    config = limits(s)
    max_bytes = config['knowledge_file_mb'] * 1024 * 1024
    name = (file.filename or '').replace('\\', '/').split('/')[-1][:255]
    content = await file.read(max_bytes + 1)
    return name, content, service.extract(name, content, max_bytes=max_bytes, max_text=config['knowledge_text_limit'])


@router.post('/documents')
async def add_document(file: UploadFile = File(...), valid_until: str = Form(''), user=Depends(manager), s: Session = Depends(db)):
    name, content, body = await read_file(file, s)
    return service.create(s, user, name, body, 'file', name, content, valid_until)


async def read_archive(file, s, selected=None):
    config = limits(s)
    ext = (file.filename or '').lower().rsplit('.', 1)[-1]
    max_bytes = config.get('knowledge_' + ext + '_mb', config['knowledge_file_mb']) * 1024 * 1024
    content = await file.read(max_bytes + 1)
    return archives.inspect(file.filename or '', content, max_bytes, selected, config['knowledge_file_mb'] * 1024 * 1024)


@router.post('/archives/preview')
async def archive_preview(file: UploadFile = File(...), user=Depends(manager), s: Session = Depends(db)):
    entries, _ = await read_archive(file, s)
    return {'entries': entries}


@router.post('/archives/import')
async def archive_import(file: UploadFile = File(...), indices: str = Form(...), valid_until: str = Form(''),
                         user=Depends(manager), s: Session = Depends(db)):
    try:
        selected = json.loads(indices)
        if not isinstance(selected, list) or not selected or any(type(i) is not int or i < 0 for i in selected):
            raise ValueError()
        selected = set(selected)
    except (ValueError, TypeError):
        raise HTTPException(422, 'Выберите файлы для импорта') from None
    entries, files = await read_archive(file, s, selected)
    if {i for i, _, _ in files} != selected:
        raise HTTPException(422, 'Некоторые выбранные файлы недоступны')
    config = limits(s)
    entries_by_index = {e['index']: e for e in entries}
    prepared, skipped = [], []
    for index, name, data in files:
        try:
            body = service.extract(name, data, max_bytes=config['knowledge_file_mb'] * 1024 * 1024,
                                   max_text=config['knowledge_text_limit'])
            prepared.append((index, name, data, body))
        except HTTPException as exc:
            if exc.status_code not in (413, 422):
                raise
            skipped.append({'name': entries_by_index[index]['name'], 'reason': str(exc.detail)})
    if not prepared:
        raise HTTPException(422, 'Не удалось прочитать выбранные документы: ' +
                            '; '.join(x['name'] + ': ' + x['reason'] for x in skipped[:5]))
    service.validity(valid_until)
    try:
        from pathlib import PurePosixPath
        paths = {e['index']: e['name'] for e in entries}
        rows = [service.create(s, user, name, body, 'file', name, data, valid_until, commit=False,
                folder_path=folder_path(str(PurePosixPath(paths[index]).parent) if '/' in paths[index] else ''))
                for index, name, data, body in prepared]
        s.commit()
    except Exception:
        s.rollback()
        raise
    return {'imported': rows, 'skipped': skipped}


@router.patch('/sources/{id}/validity')
def set_validity(id: int, p: ValidityInput, user=Depends(manager), s: Session = Depends(db)):
    return service.change(s, user, id, valid_until=p.valid_until)


@router.patch('/sources/{id}')
def edit_text(id: int, p: TextInput, user=Depends(manager), s: Session = Depends(db)):
    row = service.source_or_404(s, id)
    if row.kind != 'text':
        raise HTTPException(422, 'Для документа загрузите новую редакцию файла')
    return service.change(s, user, id, title=p.title, body=p.body, valid_until=p.valid_until)


@router.patch('/sources/{id}/content')
def edit_extracted_content(id: int, p: TextInput, user=Depends(manager), s: Session = Depends(db)):
    # Original file remains available in revision history; only indexed text changes.
    return service.change(s, user, id, title=p.title, body=p.body, valid_until=p.valid_until)


@router.post('/sources/{id}/document')
async def replace_document(id: int, file: UploadFile = File(...), user=Depends(manager), s: Session = Depends(db)):
    row = service.source_or_404(s, id)
    if row.kind != 'file':
        raise HTTPException(422, 'Источник не является документом')
    name, content, body = await read_file(file, s)
    return service.change(s, user, id, title=name, body=body, filename=name, original=content)


@router.post('/sources/{id}/restore/{revision}')
def restore(id: int, revision: int, user=Depends(manager), s: Session = Depends(db)):
    return service.change(s, user, id, restore=revision)


@router.delete('/sources/{id}')
def delete(id: int, user=Depends(manager), s: Session = Depends(db)):
    return service.remove(s, user, id)


@router.post('/sources/{id}/retry')
def retry(id: int, user=Depends(manager), s: Session = Depends(db)):
    return service.retry(s, id)


@router.post('/chat')
def ask(p: Question, user=Depends(current_user), s: Session = Depends(db)):
    return service.chat(s, user, p.question, p.conversation_id)


@router.get('/history')
def history(conversation_id: str = '', user=Depends(current_user), s: Session = Depends(db)):
    stmt = select(Message).where(Message.user_id == user.id)
    if conversation_id:
        stmt = stmt.where(Message.conversation_id == conversation_id)
    rows = s.scalars(stmt.order_by(Message.id.desc()).limit(1000 if conversation_id else 200)).all()
    return [{'id': r.id, 'conversation_id': r.conversation_id, 'question': r.question, 'answer': r.answer,
             'sources': json.loads(r.sources_json), 'created_at': r.created_at.isoformat()} for r in reversed(rows)]
