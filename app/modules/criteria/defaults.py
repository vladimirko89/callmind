"""Existing initial criteria, in the caller's startup transaction."""
from sqlalchemy import select
from sqlalchemy.orm import Session
from .models import Criterion

def ensure_default_criteria(s: Session):
    if not s.scalar(select(Criterion).limit(1)):
        s.add_all([Criterion(name='Вежливость',description='Оператор общается уважительно, не перебивает и сохраняет профессиональный тон.'),Criterion(name='Конкретность',description='Оператор фиксирует понятный следующий шаг и сроки.'),Criterion(name='Выявление потребности',description='Оператор задаёт достаточные уточняющие вопросы.')])
