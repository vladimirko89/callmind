"""One shared engine, session factory and ORM registry; no schema creation on import."""
import os
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from .config import DATABASE_URL

_ENGINE_OPTIONS={'connect_args':{'check_same_thread':False}} if DATABASE_URL.startswith('sqlite') else {
    # Keep the current capacity explicit and reject pathological waits quickly.
    # Long ASR/AI operations must release their transaction before awaiting I/O.
    'pool_size':max(2,min(int(os.getenv('DB_POOL_SIZE','5')),30)),
    'max_overflow':max(0,min(int(os.getenv('DB_MAX_OVERFLOW','10')),50)),
    'pool_timeout':max(3,min(int(os.getenv('DB_POOL_TIMEOUT','15')),120)),
    'pool_recycle':max(300,min(int(os.getenv('DB_POOL_RECYCLE','1800')),7200)),
    'pool_pre_ping':True,
}
engine = create_engine(DATABASE_URL, **_ENGINE_OPTIONS)
SessionLocal = sessionmaker(engine, expire_on_commit=False)

def release_db_connection(s:Session):
    """Return a read-only transaction to the pool before slow network/ASR I/O.

    Call only after all intended mutations have already been committed. With
    expire_on_commit=False, already loaded settings and ORM values stay usable.
    """
    if s is not None and s.in_transaction(): s.commit()


class Base(DeclarativeBase):
    pass

def db():
    s=SessionLocal()
    try: yield s
    finally: s.close()
