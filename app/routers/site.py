"""Web institucional "Conocé Trappi", aparte de la tienda (que sigue siendo lo primero que ve el que quiere pedir).

GET  /nosotros                 portada: qué es Trappi, números (si se prenden), zonas, locales destacados, quiénes somos
GET  /nosotros/repartidores    cómo es ser repartidor + formulario de postulación
POST /nosotros/repartidores
GET  /nosotros/empresas        empresas de transporte / flotas + formulario
POST /nosotros/empresas

Con SITE_HOST (ej. somos.trappi.com.ar) la misma web vive en su propio dominio: ahí "/" es la portada (ver main.py).
Las postulaciones no crean nada solas: quedan en /admin/postulaciones para que Trappi contacte y dé de alta a mano.
No se piden fotos ni números de documento por la web.
"""
import re
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..config import settings
from ..db import get_db
from ..models import City, Courier, Order, OrderEvent, OrderStatus, PartnerApplication, Store, StoreCategory
from ..services import csrf, email, plans, platform
from ..services.ratelimit import PersistentRateLimiter, client_ip
from .join import EMAIL_RE, digits, match_city
from .public import ctx, templates

router = APIRouter()
apply_limiter = PersistentRateLimiter('partner-apply', limit=4, window_seconds=3600)
VEHICLES = {'moto': 'Moto', 'auto': 'Auto', 'bici': 'Bici'}
FLEET_KINDS = {'motos': 'Motos', 'autos': 'Autos', 'utilitarios': 'Utilitarios / camionetas', 'mixta': 'Mixta'}


def base_path(request: Request) -> str:
    """En el dominio propio la web cuelga de "/"; en el de la tienda, de "/nosotros"."""
    return '' if settings.site_host and request.headers.get('host', '').split(':')[0] == settings.site_host else '/nosotros'


def _cities(db: Session) -> list[dict]:
    rows = db.execute(select(City, func.count(Store.id)).outerjoin(Store, (Store.city_id == City.id) & plans.visible_clause())
                      .where(City.active).group_by(City.id).order_by(City.display_order, City.name)).all()
    out = [{'city': c, 'stores': n} for c, n in rows]
    if out:  # posición de cada ciudad en el mapa (proporcional a su latitud y longitud)
        lats, lngs = [r['city'].center_lat for r in out], [r['city'].center_lng for r in out]
        la0, la1, lo0, lo1 = min(lats), max(lats), min(lngs), max(lngs)
        for r in out:
            r['x'] = 50 if lo1 == lo0 else 14 + 72 * (r['city'].center_lng - lo0) / (lo1 - lo0)
            r['y'] = 50 if la1 == la0 else 18 + 64 * (la1 - r['city'].center_lat) / (la1 - la0)
    return out


_STATS: dict = {}  # cache de los números (se recalculan cada 5 minutos)


def _stats(db: Session, cities: list[dict]) -> dict:
    """Los números de la portada, sacados de la base: locales publicados, ciudades, pedidos entregados, repartidores activos
    y el tiempo de entrega promedio de los últimos 30 días (desde que se pidió hasta que se entregó; con 20 envíos o más)."""
    import time
    from datetime import timedelta
    if _STATS.get('at', 0) > time.time() - 300:
        return _STATS['data']
    since = datetime.utcnow() - timedelta(days=30)
    rows = db.execute(select(Order.created_at, func.max(OrderEvent.created_at)).join(OrderEvent, OrderEvent.order_id == Order.id)
                      .where(Order.status == OrderStatus.ENTREGADO, Order.delivery_method == 'delivery', Order.created_at >= since,
                             OrderEvent.status == OrderStatus.ENTREGADO.value).group_by(Order.id).limit(5000)).all()
    mins = sorted((done - made).total_seconds() / 60 for made, done in rows if done and made and 3 <= (done - made).total_seconds() / 60 <= 180)
    data = {'stores': db.scalar(select(func.count(Store.id)).where(plans.visible_clause())) or 0, 'cities': len(cities),
            'orders': db.scalar(select(func.count(Order.id)).where(Order.status == OrderStatus.ENTREGADO)) or 0,
            'couriers': db.scalar(select(func.count(Courier.id)).where(Courier.active)) or 0,
            'minutes': round(mins[len(mins) // 2]) if len(mins) >= 20 else None}  # la mediana: no la arrastran los pedidos raros
    _STATS.update(at=time.time(), data=data)
    return data


def _wa(db: Session, text: str) -> str | None:
    num = digits(platform.get(db, 'platform_whatsapp') or '')
    from urllib.parse import quote
    return f'https://wa.me/{num}?text={quote(text)}' if num else None


def _common(request: Request, db: Session) -> dict:
    cfg = platform.get_all(db)
    base = base_path(request)
    shop = settings.public_base_url.rstrip('/') if base == '' else ''  # en el dominio propio, la tienda está en el dominio principal
    return {'cfg': cfg, 'base': base, 'shop': shop, 'wa': _wa(db, 'Hola, quiero saber más de Trappi.'), 'cities': _cities(db)}


@router.get('/nosotros', response_class=HTMLResponse)
def site_home(request: Request, db: Session = Depends(get_db)):
    data = _common(request, db)
    featured = db.scalars(select(Store).options(joinedload(Store.store_category)).where(plans.visible_clause())
                          .order_by(Store.featured.desc(), Store.rating_avg.desc(), Store.name).limit(4)).all()
    rubros = [c.name for c in db.scalars(select(StoreCategory).where(StoreCategory.active).order_by(StoreCategory.name).limit(12))]
    return templates.TemplateResponse(request, 'public/site_home.html', ctx(request, **data, featured=featured, rubros=rubros,
                                                                            stats=_stats(db, data['cities']) if data['cfg']['site_show_stats'] else None))


def _form_page(request: Request, db: Session, kind: str, **kw):
    data = _common(request, db)
    open_ = data['cfg']['site_couriers_open' if kind == 'repartidor' else 'site_fleets_open']
    tpl = 'public/site_couriers.html' if kind == 'repartidor' else 'public/site_fleets.html'
    return templates.TemplateResponse(request, tpl, ctx(request, **data, page='repartidores' if kind == 'repartidor' else 'empresas', open=open_, form=kw.pop('form', {}), error=kw.pop('error', None),
                                                         done=kw.pop('done', None), vehicles=VEHICLES, fleet_kinds=FLEET_KINDS, **kw))


@router.get('/nosotros/repartidores', response_class=HTMLResponse)
def couriers_page(request: Request, db: Session = Depends(get_db)):
    return _form_page(request, db, 'repartidor')


@router.get('/nosotros/empresas', response_class=HTMLResponse)
def fleets_page(request: Request, db: Session = Depends(get_db)):
    return _form_page(request, db, 'empresa')


def _notify(db: Session, row: PartnerApplication) -> None:
    to = (platform.get(db, 'legal_email') or '').strip() or settings.admin_email
    if not email.configured() or not to or to.endswith('.local'):
        return
    what = 'repartidor' if row.kind == 'repartidor' else f'empresa de transporte ({row.company})'
    try:
        email.send(to, f'Nueva postulación de {what}: {row.name}',
                   f'{row.name} ({row.city_name}) se postuló como {what}.\nWhatsApp: {row.phone}\n\nRevisala en el panel: Postulaciones ({row.code}).')
    except Exception:  # el aviso es opcional: la postulación ya quedó guardada
        pass


async def _apply(request: Request, db: Session, kind: str):
    data = await request.form()
    keys = ('name', 'phone', 'email', 'city', 'city_other', 'vehicle', 'company', 'vehicles', 'fleet_kind', 'comments', 'accept', 'website')
    f = {k: str(data.get(k) or '').strip() for k in keys}
    cfg = platform.get_all(db)
    if not cfg['site_couriers_open' if kind == 'repartidor' else 'site_fleets_open']:
        return _form_page(request, db, kind)
    if f['website']:  # campo oculto: solo lo completan los robots
        return _form_page(request, db, kind, done='POS-RECIBIDA')
    phone, mail = digits(f['phone']), f['email'].lower()
    city = db.get(City, int(f['city'])) if f['city'].isdigit() else None
    city_name = city.name if city else f['city_other']
    errors = []
    if len(f['name']) < 3: errors.append('tu nombre y apellido' if kind == 'repartidor' else 'el nombre de quien contacta')
    if len(phone) < 10: errors.append('tu WhatsApp con código de área (ej. 291 455 6677)')
    if len(city_name) < 2: errors.append('la ciudad')
    if mail and not EMAIL_RE.match(mail): errors.append('un email válido (o dejalo vacío)')
    vehicles = None
    if kind == 'repartidor':
        if f['vehicle'] not in VEHICLES: errors.append('con qué repartís')
    else:
        if len(f['company']) < 2: errors.append('el nombre de la empresa')
        if f['fleet_kind'] not in FLEET_KINDS: errors.append('qué vehículos tienen')
        vehicles = int(f['vehicles']) if f['vehicles'].isdigit() else 0
        if not 1 <= vehicles <= 5000: errors.append('cuántos vehículos tienen')
    if f['accept'] != '1': errors.append('aceptar que te contactemos')
    if errors:
        return _form_page(request, db, kind, form=f, error='Revisá: ' + ', '.join(errors) + '.')
    if not apply_limiter.check(client_ip(request)):
        return _form_page(request, db, kind, form=f, error='Mandaste varias postulaciones seguidas. Esperá un rato o escribinos por WhatsApp.')
    dup = db.scalar(select(PartnerApplication).where(PartnerApplication.kind == kind, PartnerApplication.phone == phone[:40],
                                                     PartnerApplication.status.in_(('nueva', 'contactada'))))
    if dup:
        return _form_page(request, db, kind, done=dup.code)
    code = None
    while not code or db.scalar(select(PartnerApplication.id).where(PartnerApplication.code == code)):
        code = 'POS-' + secrets.token_hex(3).upper()
    if city is None:
        city = match_city(db, city_name)
    row = PartnerApplication(code=code, kind=kind, name=re.sub(r'\s+', ' ', f['name'])[:160], phone=phone[:40], email=mail[:255] or None,
                             city_id=city.id if city else None, city_name=city_name[:120],
                             vehicle=(f['vehicle'] if kind == 'repartidor' else f['fleet_kind'])[:20],
                             company=f['company'][:160] or None if kind == 'empresa' else None, vehicles=vehicles,
                             comments=f['comments'][:2000] or None, ip=client_ip(request)[:64])
    db.add(row)
    db.commit()
    _notify(db, row)
    return _form_page(request, db, kind, done=code)


@router.post('/nosotros/repartidores', response_class=HTMLResponse, dependencies=[Depends(csrf.protect)])
async def couriers_apply(request: Request, db: Session = Depends(get_db)):
    return await _apply(request, db, 'repartidor')


@router.post('/nosotros/empresas', response_class=HTMLResponse, dependencies=[Depends(csrf.protect)])
async def fleets_apply(request: Request, db: Session = Depends(get_db)):
    return await _apply(request, db, 'empresa')
