"""Bounded in-memory ZIP/RAR inspection. Archive paths are never extracted to disk."""
from io import BytesIO
from pathlib import PurePosixPath
import zipfile
from fastapi import HTTPException

SUPPORTED = {'.pdf', '.docx', '.txt', '.md'}
MAX_ENTRIES = 1000


def safe_name(name):
    name = str(name).replace('\\', '/')
    parts = PurePosixPath(name).parts
    if not parts or name.startswith('/') or '..' in parts or ':' in parts[0] or len(parts) > 12:
        raise HTTPException(422, 'Небезопасный путь в архиве')
    return name


def inspect(filename, content, max_bytes, selected=None, max_file_bytes=None):
    max_file_bytes = max_file_bytes or max_bytes
    if len(content) > max_bytes:
        raise HTTPException(413, 'Превышен лимит размера загружаемого файла')
    ext = PurePosixPath(filename.lower()).suffix
    if ext not in ('.zip', '.rar'):
        raise HTTPException(422, 'Ожидается ZIP или RAR')
    if ext == '.rar' and not content.startswith((b'Rar!\x1a\x07\x00', b'Rar!\x1a\x07\x01\x00')):
        raise HTTPException(422, 'Некорректный RAR архив')
    total_limit = min(500 * 1024 * 1024, max_bytes * 10)
    entries, files, total = [], [], 0

    def consume(index, name, size, blocks):
        nonlocal total
        if index >= MAX_ENTRIES:
            raise HTTPException(422, 'В архиве слишком много файлов')
        name = safe_name(name)
        total += max(0, size)
        if total > total_limit:
            raise HTTPException(413, 'Превышен лимит распакованного архива')
        supported = PurePosixPath(name.lower()).suffix in SUPPORTED
        reason = '' if supported else 'Формат не поддерживается'
        if size > max_file_bytes:
            reason = 'Превышен лимит размера файла'
        entries.append({'index': index, 'name': name, 'supported': supported and not reason, 'reason': reason})
        if not reason and selected is not None and index in selected:
            data = bytearray()
            for block in blocks():
                data.extend(block)
                if len(data) > max_file_bytes or len(data) > size:
                    raise HTTPException(413, 'Превышен лимит распакованного файла')
            files.append((index, PurePosixPath(name).name[:255], bytes(data)))

    try:
        if ext == '.zip':
            with zipfile.ZipFile(BytesIO(content)) as archive:
                for index, info in enumerate(archive.infolist()):
                    if index >= MAX_ENTRIES:
                        raise HTTPException(422, 'В архиве слишком много файлов')
                    if info.flag_bits & 1:
                        raise HTTPException(422, 'Зашифрованные архивы не поддерживаются')
                    if info.is_dir():
                        safe_name(info.filename)
                        continue
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise HTTPException(422, 'Ссылки в архиве не поддерживаются')
                    def blocks(info=info):
                        with archive.open(info) as stream:
                            while chunk := stream.read(65536):
                                yield chunk
                    consume(index, info.filename, info.file_size, blocks)
        else:
            import libarchive
            with libarchive.memory_reader(content) as archive:
                for index, entry in enumerate(archive):
                    if index >= MAX_ENTRIES:
                        raise HTTPException(422, 'В архиве слишком много файлов')
                    if entry.isdir:
                        safe_name(entry.pathname)
                        continue
                    if not entry.isfile:
                        raise HTTPException(422, 'Ссылки в архиве не поддерживаются')
                    consume(index, entry.pathname, entry.size or 0, entry.get_blocks)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, 'Не удалось прочитать архив. Проверьте формат и пароль') from exc
    return entries, files
