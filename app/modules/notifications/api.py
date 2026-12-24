"""Notification list and deletion API with an explicit group-filter dependency."""
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.database import db
from app.core.values import msk_iso
from app.modules.calls.models import Call
from app.modules.identity.auth import current_user, manager
from app.modules.identity.access import require_section, apply_user_call_filter
from .models import Notification

def create_router(*, apply_group_filter):
    router = APIRouter()

    @router.get('/api/notifications')
    def notifications(group_id:int=0,page:int=0,page_size:int=10,trigger_id:int=0,date_from:str='',date_to:str='',q:str='',operator:int=0,read:str='',u=Depends(current_user),s:Session=Depends(db)):
        require_section(u,'notifications')
        ids=apply_user_call_filter(apply_group_filter(select(Call.id),s,group_id),u)
        base=select(Notification).where(Notification.call_id.in_(ids),Notification.trigger_id.is_not(None))
        if operator: base=base.where(Notification.call_id.in_(select(Call.id).where(Call.operator_id==operator)))
        if read in ('true','false'): base=base.where(Notification.read==(read=='true'))
        if trigger_id: base=base.where(Notification.trigger_id==trigger_id)
        if q: base=base.where((Notification.title.ilike(f'%{q}%'))|(Notification.body.ilike(f'%{q}%')))
        try:
            if date_from: base=base.where(Notification.created_at>=datetime.fromisoformat(date_from))
            if date_to: base=base.where(Notification.created_at<datetime.fromisoformat(date_to)+timedelta(days=1))
        except ValueError: raise HTTPException(422,'Неверный формат даты')
        total=s.scalar(select(func.count()).select_from(base.subquery())) or 0
        filtered=base.subquery()
        call_count=s.scalar(select(func.count(func.distinct(filtered.c.call_id)))) or 0
        if page>0:
            page_size=max(1,min(page_size,100)); pages=max(1,(total+page_size-1)//page_size); page=min(max(1,page),pages)
            stmt=base.order_by(Notification.created_at.desc(),Notification.id.desc()).offset((page-1)*page_size).limit(page_size)
        else:
            stmt=base.order_by(Notification.created_at.desc(),Notification.id.desc())
        items=[{'id':n.id,'trigger_id':n.trigger_id,'title':n.title,'body':n.body,'call_id':n.call_id,'created_at':msk_iso(n.created_at),'read':n.read} for n in s.scalars(stmt).all()]
        return {'items':items,'page':page,'page_size':page_size,'total':total,'pages':pages,'call_count':call_count} if page>0 else items

    @router.delete('/api/notifications/{nid}')
    def notification_del(nid:int,u=Depends(manager),s:Session=Depends(db)):
        x=s.get(Notification,nid)
        if not x: raise HTTPException(404,'Уведомление не найдено')
        s.delete(x); s.commit(); return {'ok':True}

    return router
