"""Unchanged identity HTTP signatures and authorization dependencies."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from app.core.database import db
from .models import User
from .auth import current_user, admin, manager
from . import sessions, activity, http
from . import users as user_service

def create_router(web_sessions, profile):
    router = APIRouter()

    @router.post('/api/login')
    def login(request:Request,payload:dict,s:Session=Depends(db)):
        return http.login(web_sessions,request=request, payload=payload, s=s)

    @router.post('/api/logout')
    def logout(request:Request,u:User=Depends(current_user),s:Session=Depends(db)):
        return http.logout(request=request, u=u, s=s)

    @router.get('/api/me')
    def me(u:User=Depends(current_user),s:Session=Depends(db)):
        return profile.me(u=u, s=s)

    @router.post('/api/activity/view')
    def activity_view(request:Request,p:dict,u:User=Depends(current_user),s:Session=Depends(db)):
        return http.activity_view(request=request, p=p, u=u, s=s)

    @router.get('/api/activity-logs')
    def activity_logs(page:int=1,page_size:int=50,user_id:int=0,action:str='',section:str='',date_from:str='',date_to:str='',q:str='',u:User=Depends(admin),s:Session=Depends(db)):
        return activity.activity_logs(page=page, page_size=page_size, user_id=user_id, action=action, section=section, date_from=date_from, date_to=date_to, q=q, u=u, s=s)

    @router.get('/api/users')
    def users(u=Depends(manager),s:Session=Depends(db)):
        return user_service.users(u=u, s=s)

    @router.post('/api/users/{uid}/password')
    def user_set_password(uid:int,p:dict,u=Depends(admin),s:Session=Depends(db)):
        return user_service.user_set_password(uid=uid, p=p, u=u, s=s)

    @router.post('/api/me/password')
    def me_set_password(p:dict,u:User=Depends(current_user),s:Session=Depends(db)):
        return user_service.me_set_password(p=p, u=u, s=s)

    @router.post('/api/users')
    def user_add(p:dict,u=Depends(manager),s:Session=Depends(db)):
        return user_service.user_add(p=p, u=u, s=s)

    @router.patch('/api/users/{uid}')
    def user_patch(uid:int,p:dict,u=Depends(manager),s:Session=Depends(db)):
        return user_service.user_patch(uid=uid, p=p, u=u, s=s)

    @router.delete('/api/users/{uid}')
    def user_delete(uid:int,u=Depends(manager),s:Session=Depends(db)):
        return user_service.user_delete(uid=uid, u=u, s=s)

    return router
