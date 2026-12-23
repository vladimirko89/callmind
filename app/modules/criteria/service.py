"""Existing criterion catalogue, active limit and deletion behavior."""
from fastapi import Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.identity.auth import current_user, manager
from app.modules.identity.access import require_section
from .models import Criterion

def criteria(u=Depends(current_user),s:Session=Depends(db)):
    require_section(u,'criteria')
    return [{'id':c.id,'name':c.name,'description':c.description,'active':c.active} for c in s.scalars(select(Criterion)).all()]

def criterion_add(p:dict,u=Depends(manager),s:Session=Depends(db)):
    if (s.scalar(select(func.count(Criterion.id)).where(Criterion.active==True)) or 0)>=5: raise HTTPException(400,'Можно создать не более 5 активных критериев')
    c=Criterion(name=p['name'],description=p['description']); s.add(c); s.commit(); return {'id':c.id}

def criterion_del(cid:int,u=Depends(manager),s:Session=Depends(db)): s.delete(s.get(Criterion,cid)); s.commit(); return {'ok':True}
