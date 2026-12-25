import json
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only
from app.core.database import db
from app.modules.identity.auth import current_user, manager
from .models import KnowledgeSource as Source, KnowledgeRevision as Revision, KnowledgeMessage as Message
from . import service, provider
from .policy import require_knowledge

router = APIRouter(prefix='/api/knowledge', dependencies=[Depends(require_knowledge)])


class TextInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    body: str = Field(min_length=1, max_length=service.MAX_TEXT)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = Field(default=None, max_length=36)


@router.get('/status')
def status(user=Depends(current_user)):
    return {'configured': provider.configured(), 'can_manage': user.role in ('admin', 'supervisor'), 'file_limit': service.MAX_FILES}


@router.get('/sources')
def sources(q: str = '', user=Depends(manager), s: Session = Depends(db)):
    stmt = select(Source).options(load_only(
        Source.id, Source.title, Source.kind, Source.filename, Source.body, Source.status,
        Source.error, Source.revision, Source.updated_by, Source.updated_at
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
             'changed_by': r.changed_by} for r in s.scalars(select(Revision).where(Revision.source_id == id).order_by(Revision.revision.desc()))]


@router.post('/texts')
def add_text(p: TextInput, user=Depends(manager), s: Session = Depends(db)):
    return service.create(s, user, p.title, p.body, 'text')


async def read_file(file):
    name = (file.filename or '').replace('\\', '/').split('/')[-1][:255]
    content = await file.read(service.MAX_BYTES + 1)
    return name, content, service.extract(name, content)


@router.post('/documents')
async def add_document(file: UploadFile = File(...), user=Depends(manager), s: Session = Depends(db)):
    name, content, body = await read_file(file)
    return service.create(s, user, name, body, 'file', name, content)


@router.patch('/sources/{id}')
def edit_text(id: int, p: TextInput, user=Depends(manager), s: Session = Depends(db)):
    row = service.source_or_404(s, id)
    if row.kind != 'text':
        raise HTTPException(422, 'Для документа загрузите новую редакцию файла')
    return service.change(s, user, id, title=p.title, body=p.body)


@router.patch('/sources/{id}/content')
def edit_extracted_content(id: int, p: TextInput, user=Depends(manager), s: Session = Depends(db)):
    # Original file remains available in revision history; only indexed text changes.
    return service.change(s, user, id, title=p.title, body=p.body)


@router.post('/sources/{id}/document')
async def replace_document(id: int, file: UploadFile = File(...), user=Depends(manager), s: Session = Depends(db)):
    row = service.source_or_404(s, id)
    if row.kind != 'file':
        raise HTTPException(422, 'Источник не является документом')
    name, content, body = await read_file(file)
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
def history(user=Depends(current_user), s: Session = Depends(db)):
    rows = s.scalars(select(Message).where(Message.user_id == user.id).order_by(Message.id.desc()).limit(200)).all()
    return [{'id': r.id, 'conversation_id': r.conversation_id, 'question': r.question, 'answer': r.answer,
             'sources': json.loads(r.sources_json), 'created_at': r.created_at.isoformat()} for r in reversed(rows)]
