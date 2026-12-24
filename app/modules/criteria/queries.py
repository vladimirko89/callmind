"""Criterion SQL reads; application operations own writes and transactions."""
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from .models import Criterion


def catalog(s:Session):
    return s.scalars(select(Criterion)).all()


def active_count(s:Session):
    return s.scalar(select(func.count(Criterion.id)).where(Criterion.active==True)) or 0


def criterion(s:Session,cid:int):
    return s.get(Criterion,cid)
