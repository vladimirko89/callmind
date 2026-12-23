"""User catalog, role/permission edits, operator mapping and passwords."""
import json
from fastapi import Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.database import db
from app.modules.operators.models import Operator
from app.modules.calls.models import ClientNote
from .models import User
from .auth import current_user, admin, manager, phash, pverify
from .access import user_permissions, normalized_analyst_permissions


def users(u=Depends(manager),s:Session=Depends(db)): return [{'id':x.id,'email':x.email,'name':x.name,'role':x.role,'active':x.active,'operator_id':x.operator_id,'permissions':user_permissions(x)} for x in s.scalars(select(User).order_by(User.name)).all()]

def user_set_password(uid:int,p:dict,u=Depends(admin),s:Session=Depends(db)):
    x=s.get(User,uid)
    if not x: raise HTTPException(404,'Пользователь не найден')
    pwd=(p.get('password') or '').strip()
    if len(pwd)<6: raise HTTPException(400,'Пароль должен быть не короче 6 символов')
    x.password_hash=phash(pwd); s.commit(); return {'ok':True}

def me_set_password(p:dict,u:User=Depends(current_user),s:Session=Depends(db)):
    old=(p.get('old_password') or ''); new=(p.get('new_password') or '').strip()
    if not pverify(old,u.password_hash): raise HTTPException(400,'Неверный текущий пароль')
    if len(new)<6: raise HTTPException(400,'Пароль должен быть не короче 6 символов')
    u.password_hash=phash(new); s.commit(); return {'ok':True}

def user_add(p:dict,u=Depends(manager),s:Session=Depends(db)):
    role=p.get('role','analyst')
    if role not in ('admin','supervisor','analyst'): raise HTTPException(422,'Недопустимая роль пользователя')
    if u.role=='supervisor' and role!='analyst': raise HTTPException(403,'Руководитель может создавать только аналитиков')
    permissions=normalized_analyst_permissions(p.get('permissions') or {},s) if role=='analyst' else {}
    x=User(email=p['email'],name=p['name'],role=role,password_hash=phash(p.get('password','ChangeMe123')),permissions_json=json.dumps(permissions,ensure_ascii=False)); s.add(x); s.commit(); return {'id':x.id}

def user_patch(uid:int,p:dict,u=Depends(manager),s:Session=Depends(db)):
    x=s.get(User,uid)
    if not x: raise HTTPException(404,'Пользователь не найден')
    if u.role=='supervisor' and x.role!='analyst': raise HTTPException(403,'Руководитель может редактировать только аналитиков')
    if 'operator_id' in p:
        if u.role!='admin': raise HTTPException(403)
        operator_id=p['operator_id']
        if operator_id is not None and (not isinstance(operator_id,int) or not s.get(Operator,operator_id)):
            raise HTTPException(422,'Сотрудник Mango не найден')
        if operator_id is not None and s.scalar(select(User.id).where(User.operator_id==operator_id,User.id!=uid)):
            raise HTTPException(409,'Сотрудник Mango уже привязан к другой учётной записи')
        x.operator_id=operator_id
    if 'role' in p:
        new_role=str(p['role'])
        if new_role not in ('admin','supervisor','analyst'): raise HTTPException(422,'Недопустимая роль пользователя')
        if new_role!=x.role:
            if u.role!='admin': raise HTTPException(403,'Только администратор может менять роли пользователей')
            if x.id==u.id: raise HTTPException(400,'Нельзя изменить собственную роль')
            if x.role=='admin' and new_role!='admin' and (s.scalar(select(func.count(User.id)).where(User.role=='admin')) or 0)<=1:
                raise HTTPException(400,'Нельзя понизить последнего администратора')
            x.role=new_role
            x.permissions_json=json.dumps(normalized_analyst_permissions(p.get('permissions') or {},s),ensure_ascii=False) if new_role=='analyst' else '{}'
    for k in ['name','active']:
        if k in p:setattr(x,k,p[k])
    if x.role=='analyst' and 'permissions' in p: x.permissions_json=json.dumps(normalized_analyst_permissions(p['permissions'],s),ensure_ascii=False)
    if p.get('password'):x.password_hash=phash(p['password'])
    s.commit(); return {'ok':True}

def user_delete(uid:int,u=Depends(manager),s:Session=Depends(db)):
    x=s.get(User,uid)
    if not x: raise HTTPException(404,'Пользователь не найден')
    if x.id==u.id: raise HTTPException(400,'Нельзя удалить собственную учётную запись')
    if u.role=='supervisor' and x.role!='analyst': raise HTTPException(403,'Руководитель может удалять только аналитиков')
    if x.role=='admin' and (s.scalar(select(func.count(User.id)).where(User.role=='admin')) or 0)<=1: raise HTTPException(400,'Нельзя удалить последнего администратора')
    s.query(ClientNote).filter(ClientNote.user_id==x.id).update({'user_id':None})
    s.delete(x); s.commit(); return {'ok':True}
