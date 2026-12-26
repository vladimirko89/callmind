"""Source lifecycle and durable indexing queue."""
from datetime import datetime, timezone, date
from io import BytesIO
from pathlib import Path
import json
import uuid
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import load_only
from .models import KnowledgeSource as Source, KnowledgeRevision as Revision, KnowledgeMessage as Message
from . import provider
from .limits import limits

MAX_FILES = 10
MAX_BYTES = 20 * 1024 * 1024
MAX_TEXT = 2_000_000


def source_or_404(s, id):
    row = s.get(Source, id)
    if not row:
        raise HTTPException(404, 'Источник не найден')
    return row


def serialize(row):
    return {k: getattr(row, k) for k in ('id', 'title', 'kind', 'filename', 'status', 'error', 'revision', 'updated_by')} | {
        'updated_at': row.updated_at.isoformat(), 'valid_until': row.valid_until or '', 'folder_path': row.folder_path or ''}


def validity(value):
    value = str(value or '').strip()
    if value:
        try:
            if date.fromisoformat(value).isoformat() != value:
                raise ValueError()
        except ValueError:
            raise HTTPException(422, 'Укажите дату в формате ГГГГ-ММ-ДД') from None
    return value


def is_expired(row):
    # The source remains valid through the specified UTC calendar day.
    return bool(row.valid_until and row.valid_until < datetime.now(timezone.utc).date().isoformat())


def lock_writes(s):
    # Serialize quota checks and source changes across web processes on PostgreSQL.
    if s.get_bind().dialect.name == 'postgresql':
        from sqlalchemy import text
        s.execute(text('SELECT pg_advisory_xact_lock(78144201)'))


def extract(filename, content, *, max_bytes=MAX_BYTES, max_text=MAX_TEXT):
    ext = Path(filename).suffix.lower()
    if ext not in ('.pdf', '.docx', '.txt', '.md'):
        raise HTTPException(422, 'Допустимы PDF, DOCX, TXT и MD')
    if len(content) > max_bytes:
        raise HTTPException(413, 'Превышен лимит размера файла')
    try:
        if ext == '.pdf':
            from pypdf import PdfReader
            value = '\n'.join(p.extract_text() or '' for p in PdfReader(BytesIO(content)).pages)
        elif ext == '.docx':
            from zipfile import ZipFile
            from xml.etree import ElementTree as ET
            ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
            with ZipFile(BytesIO(content)) as archive:
                names = ['word/document.xml'] + sorted(n for n in archive.namelist()
                    if n.startswith(('word/header', 'word/footer', 'word/footnotes', 'word/endnotes'))
                    and n.endswith('.xml'))
                parts = []
                budget = max(1024 * 1024, max_text * 20)
                for name in names:
                    info = archive.getinfo(name)
                    budget -= info.file_size
                    if budget < 0:
                        raise HTTPException(413, 'Слишком большой объём XML документа')
                    root = ET.fromstring(archive.read(name))
                    from .formatting import docx_text
                    parts.extend(docx_text(root, ns))
                value = '\n'.join(parts)
        else:
            value = content.decode('utf-8-sig')
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, 'Не удалось прочитать документ') from exc
    return validate_text(value, max_text)


def validate_text(value, max_text=MAX_TEXT):
    if not value.strip():
        raise HTTPException(422, 'В источнике нет текста. Для сканов требуется OCR')
    if len(value) > max_text:
        raise HTTPException(413, 'Слишком большой объём текста')
    return value.strip()


def snapshot(s, row):
    s.add(Revision(source_id=row.id, revision=row.revision, title=row.title, body=row.body,
                   original=row.original, filename=row.filename, changed_by=row.updated_by, valid_until=row.valid_until))


def create(s, user, title, body, kind, filename='', original=None, valid_until='', *, commit=True, folder_path=''):
    lock_writes(s)
    config = limits(s)
    count = len(s.scalars(select(Source.id).where(Source.status != 'deleted')).all())
    if count >= config['knowledge_source_limit']:
        raise HTTPException(409, 'Достигнут лимит источников')
    row = Source(title=title.strip()[:255] or 'Без названия', body=validate_text(body, config['knowledge_text_limit']), kind=kind,
                 filename=filename, original=original, updated_by=user.id, valid_until=validity(valid_until),
                 folder_path=folder_path)
    s.add(row)
    s.flush()
    snapshot(s, row)
    if commit:
        s.commit()
    return serialize(row)


def change(s, user, id, *, title=None, body=None, filename=None, original=None, restore=None, valid_until=None):
    lock_writes(s)
    row = source_or_404(s, id)
    if row.status in ('queued', 'processing', 'error', 'deleted') or row.operation == 'delete':
        raise HTTPException(409, 'Источник занят обработкой или удалён')
    if restore is not None:
        rev = s.scalar(select(Revision).where(Revision.source_id == id, Revision.revision == restore))
        if not rev:
            raise HTTPException(404, 'Версия не найдена')
        title, body, filename, original = rev.title, rev.body, rev.filename, rev.original
        valid_until = rev.valid_until
    if title is not None:
        row.title = title.strip()[:255] or row.title
    if body is not None:
        row.body = validate_text(body, limits(s)['knowledge_text_limit'])
    if valid_until is not None:
        row.valid_until = validity(valid_until)
    if filename is not None:
        row.filename, row.original = filename, original
    row.revision += 1
    row.updated_by = user.id
    row.updated_at = datetime.now(timezone.utc)
    row.status, row.operation, row.error = 'queued', 'publish', ''
    snapshot(s, row)
    s.commit()
    return serialize(row)


def remove(s, user, id):
    lock_writes(s)
    row = source_or_404(s, id)
    if row.status in ('queued', 'processing', 'deleted'):
        raise HTTPException(409, 'Источник занят обработкой или удалён')
    row.status, row.operation, row.error = 'queued', 'delete', ''
    row.updated_by = user.id
    row.updated_at = datetime.now(timezone.utc)
    s.commit()
    return {'ok': True}


def retry(s, id):
    lock_writes(s)
    row = source_or_404(s, id)
    if row.status != 'error':
        raise HTTPException(409, 'Повтор доступен после ошибки')
    row.status, row.error = 'queued', ''
    s.commit()
    return serialize(row)


def process_one(s):
    """Caller holds the worker lock. Persist engine paths before changing the index."""
    today = datetime.now(timezone.utc).date().isoformat()
    for expired in s.scalars(select(Source).where(Source.status == 'ready', Source.valid_until != '', Source.valid_until < today)):
        expired.status, expired.operation = 'queued', 'expire'
    s.commit()
    row = s.scalar(select(Source).where(Source.status.in_(('queued', 'processing'))).order_by(Source.id).limit(1))
    if not row:
        return False
    row.status = 'processing'
    s.commit()
    try:
        if row.operation in ('delete', 'expire') or is_expired(row):
            if row.engine_path or row.pending_path:
                provider.embeddings([], list(dict.fromkeys(p for p in (row.engine_path, row.pending_path) if p)))
            row.engine_path = row.pending_path = ''
            row.status = 'deleted' if row.operation == 'delete' else 'expired'
        else:
            if not row.pending_path:
                row.pending_path = provider.upload_text(row.title + f' [v{row.revision}]', row.body, row.id, row.revision)
                s.commit()
            provider.embeddings([row.pending_path], [row.engine_path] if row.engine_path else [])
            row.engine_path, row.pending_path = row.pending_path, ''
            row.status = 'ready'
        row.error = ''
        s.commit()
    except provider.KnowledgeEngineError as exc:
        s.rollback()
        row.status, row.error = 'error', str(exc)
        s.commit()
    return True


def chat(s, user, question, conversation_id=None, *, on_delta=None):
    question = question.strip()
    if not question or len(question) > 4000:
        raise HTTPException(422, 'Введите вопрос до 4000 символов')
    # An unindexed change can leave obsolete material in the engine.
    def fingerprint():
        s.expire_all()
        return list(s.execute(select(Source.id, Source.revision, Source.status).order_by(Source.id)).all())
    before = fingerprint()
    if any(status not in ('ready', 'deleted', 'expired') for _, _, status in before):
        raise HTTPException(409, 'База обновляется или содержит ошибку обработки. Проверьте источники')
    if any(is_expired(r) for r in s.scalars(select(Source).options(load_only(Source.valid_until)).where(Source.status == 'ready'))):
        raise HTTPException(409, 'Обновляется индекс просроченных источников. Повторите вопрос позже')
    if not any(status == 'ready' for _, _, status in before):
        raise HTTPException(409, 'База знаний пока пуста')
    standalone = not conversation_id
    context = []
    if conversation_id:
        from sqlalchemy import func
        count = s.scalar(select(func.count(Message.id)).where(Message.user_id == user.id,
            Message.conversation_id == conversation_id)) or 0
        if count * 2 + 2 > limits(s)['knowledge_chat_messages']:
            raise HTTPException(409, 'Достигнут лимит сообщений. Начните новый чат')
        rows = list(s.scalars(select(Message).where(Message.user_id == user.id,
            Message.conversation_id == conversation_id).order_by(Message.id.desc()).limit(4)))
        if not rows:
            raise HTTPException(404, 'Диалог не найден')
        context = [r.question for r in reversed(rows)]
    else:
        conversation_id = str(uuid.uuid4())
    prompt = question
    if context:
        prompt = 'Предыдущие вопросы для уточнения контекста: ' + json.dumps(context, ensure_ascii=False) + '\nТекущий вопрос: ' + question
    prompt += ('\nОтвечай по доступным источникам. Если данных недостаточно, сообщи об этом. '
               'Используй Markdown и указывай расхождения между источниками, если они есть. '
               'Отвечай кратко по существу. Подробности давай по просьбе пользователя.')
    search_query = ' '.join(context[-2:] + [question]) if context and len(question.split()) < 4 else question
    from app.modules.settings.service import getset
    key = getset(s, 'knowledge_deepseek_api_key', '').strip()
    from . import answer_cache
    import hashlib
    from .tariff import make_post, tariff
    cache_key = (user.id, question, tuple(before), hashlib.sha256(key.encode()).hexdigest(), str(tariff(s)))
    cached = answer_cache.get(cache_key) if standalone else None
    active = list(s.scalars(select(Source).options(
        load_only(Source.id, Source.title, Source.revision, Source.engine_path)).where(Source.status == 'ready')))
    titles = {r.title + f' [v{r.revision}]' for r in active}
    paths_by_title = {}
    for row in active:
        title = row.title + f' [v{row.revision}]'
        paths_by_title[f'callmind:source:{row.id}:revision:{row.revision}'] = title
        if row.engine_path:
            paths_by_title[row.engine_path] = title
    s.commit()  # Do not hold a database connection during the model request.
    def fallback(vector_results):
        from .retrieval import local_passages
        try:
            return local_passages(s, search_query,
                                  vector_results=vector_results)
        finally:
            s.commit()
    if not key and tariff(s):
        raise HTTPException(409, 'Для тарифицируемого чата подключите отдельный токен ИИ')
    transport = None
    if key and on_delta:
        from .streaming import stream_post
        from functools import partial
        transport = partial(stream_post, on_delta)
    post = make_post(s, user.id, 'chat', transport=transport) if key else None
    options = {'post': post} if post else {}
    if transport and not post:
        options['post'] = transport
    try:
        if cached is not None:
            answer, sources = cached
        else:
            answer, sources = provider.chat_deepseek(prompt, key, titles, search_query=search_query,
                fallback=fallback, allowed_paths=paths_by_title, **options) if key else provider.chat(prompt)
    except provider.KnowledgeEngineError as exc:
        raise HTTPException(503, str(exc)) from exc
    if fingerprint() != before:
        raise HTTPException(409, 'База изменилась во время ответа. Повторите вопрос')
    if any(is_expired(r) for r in s.scalars(select(Source).options(load_only(Source.valid_until)).where(Source.status == 'ready'))):
        raise HTTPException(409, 'Срок действия источника истёк во время ответа. Повторите вопрос позже')
    if standalone and cached is None and sources:
        answer_cache.put(cache_key, (answer, sources))
    # Expose only sources belonging to the current Callmind index.
    paths = {r.engine_path: r for r in s.scalars(select(Source).options(
        load_only(Source.id, Source.title, Source.revision, Source.engine_path)).where(Source.status == 'ready'))}
    citations = []
    seen = set()
    for item in sources:
        if not isinstance(item, dict):
            continue
        meta = item.get('metadata') or {}
        path = meta.get('source') or meta.get('id') or item.get('id')
        row = paths.get(path)
        if not row:
            title = meta.get('title') or item.get('title')
            row = next((r for r in paths.values() if title == r.title + f' [v{r.revision}]'), None)
        if row and row.id not in seen:
            seen.add(row.id)
            citations.append({'id': row.id, 'title': row.title, 'revision': row.revision})
    msg = Message(user_id=user.id, conversation_id=conversation_id, question=question,
                  answer=answer, sources_json=json.dumps(citations, ensure_ascii=False))
    s.add(msg)
    s.commit()
    return {'id': msg.id, 'conversation_id': conversation_id, 'question': question, 'answer': answer, 'sources': citations}
