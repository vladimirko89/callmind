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
from app.modules.settings.service import getset, setset

router = APIRouter(prefix='/api/knowledge', dependencies=[Depends(require_knowledge)])


class TextInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    body: str = Field(min_length=1, max_length=service.MAX_TEXT)
    valid_until: str | None = None


class ValidityInput(BaseModel):
    valid_until: str = ''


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


@router.post('/chat/stream')
def ask_stream(p: Question, user=Depends(current_user)):
    from fastapi.responses import StreamingResponse
    from app.core.database import SessionLocal
    from queue import Queue, Empty
    from threading import Thread
    from types import SimpleNamespace
    import logging

    events = Queue()
    user_id = user.id

    def run():
        try:
            with SessionLocal() as session:
                result = service.chat(session, SimpleNamespace(id=user_id), p.question, p.conversation_id,
                                      on_delta=lambda text: events.put({'type': 'delta', 'text': text}))
            events.put({'type': 'done', 'result': result})
        except HTTPException as exc:
            logging.getLogger(__name__).warning('Knowledge chat failed: status=%s detail=%s',
                                                exc.status_code, exc.detail)
            events.put({'type': 'error', 'message': str(exc.detail)})
        except Exception:
            logging.getLogger(__name__).exception('Knowledge chat failed')
            events.put({'type': 'error', 'message': 'Не удалось получить ответ'})
        finally:
            events.put(None)

    def generate():
        Thread(target=run, daemon=True).start()
        while True:
            try:
                event = events.get(timeout=15)
            except Empty:
                yield '\n'
                continue
            if event is None:
                break
            yield json.dumps(event, ensure_ascii=False) + '\n'

    return StreamingResponse(generate(), media_type='application/x-ndjson',
                             headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})


@router.get('/history')
def history(conversation_id: str = '', user=Depends(current_user), s: Session = Depends(db)):
    stmt = select(Message).where(Message.user_id == user.id)
    if conversation_id:
        stmt = stmt.where(Message.conversation_id == conversation_id)
    rows = s.scalars(stmt.order_by(Message.id.desc()).limit(1000 if conversation_id else 200)).all()
    return [{'id': r.id, 'conversation_id': r.conversation_id, 'question': r.question, 'answer': r.answer,
             'sources': json.loads(r.sources_json), 'created_at': r.created_at.isoformat()} for r in reversed(rows)]
