"""Estado del sistema (/admin/sistema, solo superadmin): cómo anda el servidor ahora mismo.

Pedidos por minuto, latencia, errores, rutas lentas (últimos 15 minutos, en memoria), la base de datos
(cuánto tarda en responder, conexiones en uso, tamaño) y la memoria del proceso.
"""
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import settings
from ..db import engine, get_db
from ..models import Role
from ..services import observability
from .admin import guard, templates

router = APIRouter()


def _super(request: Request, db: Session):
    u = guard(request, db)
    if isinstance(u, RedirectResponse):
        return u
    return u if u.role == Role.SUPERADMIN else RedirectResponse('/admin', 303)


def snapshot(db: Session) -> dict:
    start = time.perf_counter()
    db_ok, size = True, None
    try:
        db.execute(text('SELECT 1'))
        if engine.dialect.name == 'postgresql':
            size = db.scalar(text('SELECT pg_database_size(current_database())'))
    except Exception:
        db_ok = False
    db_ms = round((time.perf_counter() - start) * 1000, 1)
    pool = engine.pool
    conns = {'in_use': pool.checkedout(), 'size': pool.size(), 'overflow': max(0, pool.overflow())} if hasattr(pool, 'checkedout') and hasattr(pool, 'size') else None
    m = observability.metrics.snapshot()
    return {**m, 'db': {'ok': db_ok, 'ms': db_ms, 'size_mb': round(size / 1048576, 1) if size else None, 'connections': conns},
            'memory_mb': observability.memory_mb(), 'memory_limit_mb': 512, 'sentry': bool(settings.sentry_dsn.strip()),
            'environment': settings.environment, 'release': settings.release or None}


@router.get('/sistema', response_class=HTMLResponse)
def system_page(request: Request, db: Session = Depends(get_db)):
    u = _super(request, db)
    if isinstance(u, RedirectResponse):
        return u
    return templates.TemplateResponse(request, 'admin/system.html', {'user': u, 's': snapshot(db)})


@router.get('/sistema.json')
def system_json(request: Request, db: Session = Depends(get_db)):
    u = _super(request, db)
    if isinstance(u, RedirectResponse):
        return JSONResponse({'error': 'Tu sesión expiró.'}, status_code=401)
    return snapshot(db)
