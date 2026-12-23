"""Explicit directory/database initialization; importing this module does no work."""
from app.core.config import DATA, UPLOADS, EXPORTS, MICROPHONE_UPLOADS
from app.core.database import engine
from app.models import Base
from app import deepseek_budget
from .schema import migrate_schema

def initialize_runtime():
    for path in (DATA, UPLOADS, EXPORTS, MICROPHONE_UPLOADS):
        path.mkdir(exist_ok=True)
    deepseek_budget.configure(engine)
    Base.metadata.create_all(engine)
    migrate_schema()
