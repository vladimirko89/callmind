"""Criterion use cases and transaction boundaries, without HTTP injection or SQL."""
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.modules.identity.access import require_section
from .models import Criterion
from . import queries

def criteria(u=None,s:Session=None):
    require_section(u,'criteria')
    return [{'id':c.id,'name':c.name,'description':c.description,'active':c.active} for c in queries.catalog(s)]

def criterion_add(p:dict,u=None,s:Session=None):
    if queries.active_count(s)>=5: raise HTTPException(400,'Можно создать не более 5 активных критериев')
    c=Criterion(name=p['name'],description=p['description']); s.add(c); s.commit(); return {'id':c.id}

def criterion_del(cid:int,u=None,s:Session=None):
    s.delete(queries.criterion(s,cid)); s.commit(); return {'ok':True}
