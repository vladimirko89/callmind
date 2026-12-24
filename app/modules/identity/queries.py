"""Identity persistence and audit queries; callers own transactions."""
from sqlalchemy import select, func, or_
from app.modules.operators.models import Operator
from app.modules.calls.models import ClientNote
from .models import User, ActivityLog


def user(s, uid):
    return s.get(User, uid)


def user_by_email(s, email):
    return s.scalar(select(User).where(func.lower(User.email)==email.lower()))


def users(s, *, with_email_order=False):
    stmt=select(User).order_by(User.name)
    if with_email_order: stmt=stmt.order_by(User.email)
    return s.scalars(stmt).all()


def operator(s, operator_id):
    return s.get(Operator, operator_id)


def operator_ids(s):
    return set(s.scalars(select(Operator.id)).all())


def other_operator_user(s, operator_id, uid):
    return s.scalar(select(User.id).where(User.operator_id==operator_id,User.id!=uid))


def admin_count(s):
    return s.scalar(select(func.count(User.id)).where(User.role=='admin')) or 0


def add(s, entity):
    s.add(entity)


def delete_user(s, user):
    s.query(ClientNote).filter(ClientNote.user_id==user.id).update({'user_id':None})
    s.delete(user)


def activity_page(s, *, page, page_size, user_id, action, section, since, until, q):
    stmt=select(ActivityLog)
    if user_id: stmt=stmt.where(ActivityLog.user_id==user_id)
    if action: stmt=stmt.where(ActivityLog.action==action)
    if section: stmt=stmt.where(ActivityLog.section==section)
    if since: stmt=stmt.where(ActivityLog.created_at>=since)
    if until: stmt=stmt.where(ActivityLog.created_at<until)
    if q:
        term=f'%{q.strip()}%'
        stmt=stmt.where(or_(ActivityLog.user_name.ilike(term),ActivityLog.user_email.ilike(term),ActivityLog.path.ilike(term),ActivityLog.entity_id.ilike(term),ActivityLog.ip_address.ilike(term)))
    total=s.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    pages=max(1,(total+page_size-1)//page_size); page=min(page,pages)
    rows=s.scalars(stmt.order_by(ActivityLog.created_at.desc(),ActivityLog.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
    return rows,total,pages,page
