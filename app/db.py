from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from .config import settings


def normalize_database_url(url: str) -> str:
    # Render may expose postgres:// or postgresql://; force SQLAlchemy to use Psycopg 3.
    if url.startswith('postgres://'):
        return 'postgresql+psycopg://' + url[len('postgres://'):]
    if url.startswith('postgresql://'):
        return 'postgresql+psycopg://' + url[len('postgresql://'):]
    return url


_url = normalize_database_url(settings.database_url)
# Postgres: 10 conexiones fijas + 10 de sobra; si están todas ocupadas, se espera como mucho 10 s y la visita recibe un
# error (en vez de quedar en una cola que no termina nunca). SQLite (las pruebas) usa su propio pool.
_pool = {} if _url.startswith('sqlite') else {'pool_size': settings.db_pool_size, 'max_overflow': settings.db_max_overflow, 'pool_timeout': 10}
engine = create_engine(_url, pool_pre_ping=True, pool_recycle=1800, **_pool)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
