"""Panel: postulaciones de repartidores y empresas de transporte (/admin/postulaciones, solo superadmin).

Llegan desde la web institucional (/nosotros/repartidores y /nosotros/empresas). No crean nada solas: el superadmin
contacta por WhatsApp, las marca y, si avanza, da de alta al repartidor en Repartidores (con su teléfono y PIN).
"""
from datetime import datetime

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..config import settings
from ..db import SessionLocal, get_db
from ..models import PartnerApplication, Role
from ..services import audit
from ..services.ratelimit import client_ip
from .admin import guard, templates, wa_link
from .site import FLEET_KINDS, VEHICLES

router = APIRouter()
STATUSES = {'nueva': 'Nuevas', 'contactada': 'Contactadas', 'aprobada': 'Aprobadas', 'rechazada': 'Rechazadas'}
KINDS = {'repartidor': 'Repartidores', 'empresa': 'Empresas'}


def pending_count() -> int:
    """Para el número al lado de "Postulaciones" en el menú."""
    try:
        with SessionLocal() as db:
            return db.scalar(select(func.count(PartnerApplication.id)).where(PartnerApplication.status == 'nueva')) or 0
    except Exception:
        return 0


templates.env.globals['partners_pending'] = pending_count
templates.env.globals['SITE_URL'] = f'https://{settings.site_host}' if settings.site_host else '/nosotros'


def _super(request: Request, db: Session):
    u = guard(request, db)
    if isinstance(u, RedirectResponse):
        return u
    return u if u.role == Role.SUPERADMIN else RedirectResponse('/admin', 303)


def contact_message(a: PartnerApplication) -> str:
    first = a.name.split()[0] if a.name else ''
    if a.kind == 'repartidor':
        return f'Hola {first}, te escribo de Trappi. Recibimos tu postulación para repartir ({a.code}). ¿Tenés unos minutos para charlar?'
    return f'Hola {first}, te escribo de Trappi por la postulación de {a.company or "tu empresa"} ({a.code}). ¿Cuándo podemos hablar?'


@router.get('/postulaciones', response_class=HTMLResponse)
def partners_page(request: Request, tipo: str = '', estado: str = 'nueva', db: Session = Depends(get_db)):
    u = _super(request, db)
    if isinstance(u, RedirectResponse): return u
    estado = estado if estado in STATUSES else 'nueva'
    where = [PartnerApplication.status == estado] + ([PartnerApplication.kind == tipo] if tipo in KINDS else [])
    rows = db.scalars(select(PartnerApplication).options(joinedload(PartnerApplication.city)).where(*where)
                      .order_by(PartnerApplication.id.desc()).limit(200)).all()
    counts = dict(db.execute(select(PartnerApplication.status, func.count(PartnerApplication.id))
                             .where(*([PartnerApplication.kind == tipo] if tipo in KINDS else [])).group_by(PartnerApplication.status)).all())
    return templates.TemplateResponse(request, 'admin/partners.html', {
        'user': u, 'rows': rows, 'estado': estado, 'tipo': tipo if tipo in KINDS else '', 'statuses': STATUSES, 'kinds': KINDS, 'counts': counts,
        'labels': {**VEHICLES, **FLEET_KINDS}, 'wa': lambda a: wa_link(a.phone, contact_message(a)), 'okmsg': request.query_params.get('m')})


@router.post('/postulaciones/{app_id}')
def partner_update(app_id: int, request: Request, action: str = Form(...), note: str = Form(''), db: Session = Depends(get_db)):
    u = _super(request, db)
    if isinstance(u, RedirectResponse): return u
    a = db.get(PartnerApplication, app_id)
    if not a:
        return RedirectResponse('/admin/postulaciones', 303)
    old = a.status
    a.notes = note.strip()[:4000] or None
    new = {'contactada': 'contactada', 'aprobar': 'aprobada', 'rechazar': 'rechazada', 'reabrir': 'nueva'}.get(action)
    if new and not (action == 'reabrir' and old == 'nueva'):
        a.status = new
    if a.status != old or action == 'nota':
        a.reviewed_by, a.reviewed_at = u.id, datetime.utcnow()
        audit.log(db, f'partner.application.{action}', 'partner_application', a.id, user=u, old={'status': old}, new={'status': a.status}, ip=client_ip(request))
    db.commit()
    return RedirectResponse(f'/admin/postulaciones?estado={a.status}&m=Guardado.', 303)
