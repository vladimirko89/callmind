"""Explicit first-administrator initialization; no work happens on import."""
import os
from sqlalchemy import select
from sqlalchemy.orm import Session
from .models import User
from .auth import phash

def ensure_initial_admin(s:Session):
    if not s.scalar(select(User).limit(1)):
        initial_password=os.getenv('INITIAL_ADMIN_PASSWORD','')
        if len(initial_password)<12:
            raise RuntimeError('Для первого запуска задайте INITIAL_ADMIN_PASSWORD длиной не менее 12 символов')
        s.add(User(email=os.getenv('INITIAL_ADMIN_EMAIL','admin@example.ru'),name='Администратор',role='admin',password_hash=phash(initial_password)))
    s.commit()
