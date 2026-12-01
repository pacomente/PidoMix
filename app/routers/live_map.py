"""Mapa en vivo (/admin/mapa): los datos salen de app/services/live_map.py."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..db import get_db
from ..models import Order, Role
from ..services import live_map
from .admin import _courier_scope, can_manage_store, city_filter, courier_options, guard, templates

router = APIRouter()


def _scope(u):
    return {'store_id': None if u.role == Role.SUPERADMIN else u.store_id, 'city_id': city_filter(u) if u.role == Role.SUPERADMIN else None}


@router.get('/mapa', response_class=HTMLResponse)
def live_page(request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse):
        return u
    return templates.TemplateResponse(request, 'admin/live_map.html', {'user': u, 'is_super': u.role == Role.SUPERADMIN})


@router.get('/mapa.json')
def live_data(request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse):
        return JSONResponse({'error': 'Tu sesión expiró. Volvé a ingresar.'}, status_code=401)
    return live_map.snapshot(db, _courier_scope(u), **_scope(u))


@router.get('/mapa/candidatos/{order_id}')
def live_candidates(order_id: int, request: Request, db: Session = Depends(get_db)):
    """Los repartidores libres más cerca del local para asignar desde el mapa (mismas reglas que comandas)."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse):
        return JSONResponse({'error': 'Tu sesión expiró. Volvé a ingresar.'}, status_code=401)
    o = db.scalar(select(Order).options(joinedload(Order.store)).where(Order.id == order_id))
    if not o or not can_manage_store(u, o.store_id):
        return JSONResponse({'error': 'No encontramos ese pedido.'}, status_code=404)
    free = [c for c in courier_options(db, o) if c['connected'] and not c['busy']][:4]
    return {'couriers': [{'id': c['id'], 'name': c['name'], 'own': c['own'], 'km': round(c['km'], 1) if c['km'] is not None else None} for c in free]}
