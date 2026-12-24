"""Existing SQLite FTS and PostgreSQL search indexes and keyword lookups."""
import re
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from app.core.config import DATABASE_URL
from app.modules.calls.queries import normalize_topic
from app.modules.calls.models import Call


def index_call(s:Session, call):
    if not DATABASE_URL.startswith('sqlite'): return
    content='\n'.join([call.phone or '',call.transcript or '',call.summary or '',call.key_facts or '',call.risks or '',call.next_step or '',call.conversion_note or '',normalize_topic(call.topic),call.admin_note or '',call.non_target_reason or '',call.emotion_note or '',call.search_tags or ''])
    try:
        s.execute(text('DELETE FROM call_search_fts WHERE call_id=:id'),{'id':call.id})
        s.execute(text('INSERT INTO call_search_fts(call_id,content) VALUES (:id,:content)'),{'id':call.id,'content':content})
    except Exception: pass

def init_search_index(s:Session):
    if DATABASE_URL.startswith('postgresql'):
        try:
            s.execute(text('CREATE EXTENSION IF NOT EXISTS pg_trgm'))
            # One compact full-text index replaces ten independent wildcard scans.
            search_document="coalesce(phone,'')||' '||coalesce(transcript,'')||' '||coalesce(summary,'')||' '||coalesce(key_facts,'')||' '||coalesce(risks,'')||' '||coalesce(next_step,'')||' '||coalesce(conversion_note,'')||' '||coalesce(topic,'')||' '||coalesce(admin_note,'')||' '||coalesce(search_tags,'')"
            s.execute(text(f"CREATE INDEX IF NOT EXISTS ix_calls_search_vector ON calls USING gin (to_tsvector('simple'::regconfig,{search_document}))"))
            s.execute(text('CREATE INDEX IF NOT EXISTS ix_calls_phone_trgm ON calls USING gin (phone gin_trgm_ops)'))
            s.execute(text('CREATE INDEX IF NOT EXISTS ix_calls_started_at ON calls (started_at DESC)'))
            s.execute(text('CREATE INDEX IF NOT EXISTS ix_calls_operator_started ON calls (operator_id, started_at DESC)'))
            s.execute(text('CREATE INDEX IF NOT EXISTS ix_calls_topic_started ON calls (topic, started_at DESC)'))
            s.commit()
        except Exception as e:
            s.rollback(); print('PostgreSQL search index warning:',e)
        return
    if not DATABASE_URL.startswith('sqlite'): return
    try:
        s.execute(text("CREATE VIRTUAL TABLE IF NOT EXISTS call_search_fts USING fts5(call_id UNINDEXED, content, tokenize='unicode61')"))
        s.execute(text('DELETE FROM call_search_fts'))
        for c in s.scalars(select(Call)).all(): index_call(s,c)
        s.commit()
    except Exception as e: print('FTS init warning:',e)

def keyword_call_ids(s:Session, terms, limit=500):
    """Fast indexed SQLite FTS or PostgreSQL text search fallback."""
    tokens=[t for t in terms if re.fullmatch(r'[0-9A-Za-zА-Яа-яЁё-]+',t)]
    if not tokens: return []
    if DATABASE_URL.startswith('sqlite'):
        match=' AND '.join('"'+t.replace('"','')+'"*' for t in tokens)
        try: return [int(r[0]) for r in s.execute(text('SELECT call_id FROM call_search_fts WHERE call_search_fts MATCH :q ORDER BY bm25(call_search_fts) LIMIT :limit'),{'q':match,'limit':limit}).all()]
        except Exception: return []
    query=' '.join(tokens)
    sql="""SELECT id FROM calls
      WHERE to_tsvector('simple',coalesce(phone,'')||' '||coalesce(transcript,'')||' '||coalesce(summary,'')||' '||coalesce(key_facts,'')||' '||coalesce(risks,'')||' '||coalesce(next_step,'')||' '||coalesce(conversion_note,'')||' '||coalesce(topic,'')||' '||coalesce(admin_note,'')||' '||coalesce(search_tags,''))
            @@ plainto_tsquery('simple',:query)
      ORDER BY started_at DESC LIMIT :limit"""
    return [int(r[0]) for r in s.execute(text(sql),{'query':query,'limit':limit}).all()]
