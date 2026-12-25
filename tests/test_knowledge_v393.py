from datetime import datetime, timezone, timedelta
from io import BytesIO
import json
import zipfile
import struct
import zlib
import pytest
from fastapi import HTTPException
from app.modules.knowledge_base import archives, service, provider, conflicts
from app.modules.knowledge_base.models import KnowledgeSource, KnowledgeConflict
from app.modules.settings.service import setset
from tests.test_knowledge_base import knowledge


def archive_bytes(items):
    out = BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, body in items:
            z.writestr(name, body)
    return out.getvalue()


def test_archive_preview_import_and_traversal(knowledge):
    client, _, _ = knowledge
    data = archive_bytes([('rules/a.txt', 'First'), ('b.md', 'Second'), ('bad.exe', 'skip')])
    preview = client.post('/api/knowledge/archives/preview', files={'file': ('rules.zip', data)})
    assert preview.status_code == 200
    assert [r['supported'] for r in preview.json()['entries']] == [True, True, False]
    result = client.post('/api/knowledge/archives/import', files={'file': ('rules.zip', data)},
                         data={'indices': json.dumps([0, 1])})
    assert result.status_code == 200
    assert len(result.json()['imported']) == 2
    bad = archive_bytes([('../escape.txt', 'bad')])
    assert client.post('/api/knowledge/archives/preview', files={'file': ('bad.zip', bad)}).status_code == 422
    assert client.post('/api/knowledge/archives/import', files={'file': ('rules.zip', data)},
                       data={'indices': '[2]'}).status_code == 422


def test_stored_rar_import():
    try:
        import libarchive  # noqa: F401
    except (ImportError, OSError, TypeError):
        pytest.skip('Native libarchive is unavailable on this host')

    def header(data):
        return struct.pack('<H', zlib.crc32(data) & 0xffff) + data

    name, body = b'rules.txt', b'Rules'
    main = header(struct.pack('<BHHHI', 0x73, 0, 13, 0, 0))
    file_header = struct.pack('<BHHIIBIIBBHI', 0x74, 0x8000, 32 + len(name),
        len(body), len(body), 3, zlib.crc32(body), 0, 20, 0x30, len(name), 0o100644) + name
    end = header(struct.pack('<BHH', 0x7b, 0, 7))
    data = b'Rar!\x1a\x07\x00' + main + header(file_header) + body + end
    entries, files = archives.inspect('rules.rar', data, 1024 * 1024, {0})
    assert entries[0]['supported']
    assert files == [(0, 'rules.txt', body)]


def test_limits_expiry_and_reactivation(knowledge):
    client, actor, sessions = knowledge
    with sessions() as s:
        setset(s, 'knowledge_source_limit', '1')
        setset(s, 'knowledge_text_limit', '20')
        s.commit()
    yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    row = client.post('/api/knowledge/texts', json={'title': 'Rules', 'body': 'abc', 'valid_until': yesterday}).json()
    assert client.post('/api/knowledge/texts', json={'title': 'Other', 'body': 'abc'}).status_code == 409
    with sessions() as s:
        assert service.process_one(s)
        assert s.get(KnowledgeSource, row['id']).status == 'expired'
    assert client.post('/api/knowledge/chat', json={'question': 'Q'}).status_code == 409
    assert client.patch(f"/api/knowledge/sources/{row['id']}/validity", json={'valid_until': ''}).status_code == 200
    with sessions() as s:
        assert service.process_one(s)
        assert s.get(KnowledgeSource, row['id']).status == 'ready'
    assert client.patch(f"/api/knowledge/sources/{row['id']}/validity", json={'valid_until': 'bad'}).status_code == 422


def test_dedicated_key_and_conflict_review(knowledge, monkeypatch):
    client, actor, sessions = knowledge
    with sessions() as s:
        setset(s, 'knowledge_deepseek_api_key', 'dedicated')
        s.commit()
    rows = [client.post('/api/knowledge/texts', json={'title': title, 'body': body}).json()
            for title, body in [('A', 'Discount 10%'), ('B', 'Discount 15%')]]
    with sessions() as s:
        assert service.process_one(s)
        assert service.process_one(s)
    monkeypatch.setattr(provider, 'chat_deepseek', lambda q, key, titles, **kwargs: ('Answer ' + key, []))
    assert client.post('/api/knowledge/chat', json={'question': 'Q'}).json()['answer'] == 'Answer dedicated'
    monkeypatch.setattr(provider, 'search', lambda q: [
        {'metadata': {'title': 'B [v1]'}, 'text': 'Discount 15%'}])
    monkeypatch.setattr(provider, 'compare', lambda *args: [
        {'candidate': 0, 'quote_a': 'Discount 10%', 'quote_b': 'Discount 15%', 'explanation': 'Different rates'}])
    with sessions() as s:
        assert conflicts.scan_one(s)
    data = client.get('/api/knowledge/conflicts').json()
    assert len(data['conflicts']) == 1
    cid = data['conflicts'][0]['id']
    assert client.post(f'/api/knowledge/conflicts/{cid}/review',
                       json={'status': 'dismissed', 'reason': 'Different categories'}).status_code == 200
    actor.role = 'analyst'
    assert client.get('/api/knowledge/conflicts').status_code == 403
