"""Live assistant reads/writes; application operations own transactions."""
from sqlalchemy import select, func
from app.modules.identity.models import User
from .models import LiveSession, LiveKnowledgeDocument, LiveKnowledgeChunk


def user(s, user_id):
    return s.get(User, user_id)


def user_by_email(s, email):
    return s.scalar(select(User).where(func.lower(User.email)==email.lower()))


def session(s, session_id):
    return s.get(LiveSession, session_id)


def latest_session(s, operator_id, since, *, desktop=False):
    stmt=select(LiveSession).where(LiveSession.operator_id==operator_id)
    if desktop:
        stmt=stmt.where(LiveSession.state.in_(['connected','onhold']))
    return s.scalar(stmt.where(LiveSession.updated_at>=since).order_by(LiveSession.updated_at.desc()))


def documents(s):
    return s.scalars(select(LiveKnowledgeDocument).order_by(LiveKnowledgeDocument.id.desc())).all()


def document(s, document_id):
    return s.get(LiveKnowledgeDocument, document_id)


def add_document(s, doc, parts):
    s.add(doc); s.flush()
    for ordinal, part in enumerate(parts):
        s.add(LiveKnowledgeChunk(document_id=doc.id,ordinal=ordinal,text=part))


def delete_document(s, doc):
    s.query(LiveKnowledgeChunk).filter(LiveKnowledgeChunk.document_id==doc.id).delete()
    s.delete(doc)
