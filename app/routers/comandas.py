"""Modo comandas: pantalla de pedidos para dejar abierta en la PC o tablet del local.

Se instala como app (PWA) desde el navegador, avisa con alarma y notificacion cuando
entra un pedido e imprime el ticket. Reusa las reglas de estado del panel de pedidos.
"""
import json
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..db import get_db
from ..models import DeliveryOffer, ModifierGroup, ModifierOption, Order, OrderMessage, OrderStatus, Product, ProductStatus, Role, Store, StorePushSubscription, StoreSection, StoreStatus
from ..services import audit, dispatch, picking, substitutes, platform, owner_alerts, pos, pos_salon, push, schedule, verticals, webpush
from ..services.stock import restock
from ..services.ratelimit import client_ip
from ..services.orders import FINAL, advance, ready_at, set_status
from ..services.store_hours import to_local
from .admin import ORDER_CARD, _order_scope, can_manage_store, courier_options, guard, templates

router = APIRouter()


def _active_orders(db: Session, u):
    return db.scalars(select(Order).options(*ORDER_CARD).where(*_order_scope(u), Order.status.not_in(FINAL)).order_by(Order.created_at)).all()


# Columnas de la pantalla de cocina: que hay que aceptar, que se esta cocinando, que hay que despachar
COLUMNS = (
    ('nuevos', 'Nuevos', ('PENDIENTE',)),
    ('cocina', 'En cocina', ('CONFIRMADO', 'PREPARANDO')),
    ('entregar', 'Para entregar', ('LISTO', 'EN_CAMINO')),
)


BUSY_HINT_AT = 6  # pedidos nuevos + en cocina a partir de los cuales se sugiere "Estoy a full"


def _board_context(db: Session, u):
    orders = _active_orders(db, u)  # ya vienen del mas viejo al mas nuevo: lo urgente arriba
    columns = [{'key': key, 'title': title, 'orders': [o for o in orders if o.status.value in statuses]} for key, title, statuses in COLUMNS]
    # repartidores: a quien se le esta ofreciendo cada delivery y a quien se lo puede asignar a mano
    deliveries = [o for o in orders if o.delivery_method == 'delivery' and o.status.value != 'PENDIENTE']
    offers = {}
    if deliveries:
        for off in db.scalars(select(DeliveryOffer).options(joinedload(DeliveryOffer.courier)).where(
                DeliveryOffer.order_id.in_([o.id for o in deliveries]), DeliveryOffer.status == 'pending')):
            offers[off.order_id] = off
    options = {o.id: courier_options(db, o) for o in deliveries if o.status.value != 'EN_CAMINO'}
    # chat con el cadete: ultimo mensaje que no es del local (para el aviso en la tarjeta)
    chats = {}
    with_courier = [o.id for o in deliveries if o.courier_id]
    if with_courier:
        for oid, last in db.execute(select(OrderMessage.order_id, func.max(OrderMessage.id)).where(
                OrderMessage.order_id.in_(with_courier), OrderMessage.thread == 'local', OrderMessage.sender != 'store').group_by(OrderMessage.order_id)):
            chats[oid] = last
    # muchos pedidos abiertos y el local en lo normal: se le sugiere "+15 min" (lo decide el dueño)
    hint = None
    if u.role != Role.SUPERADMIN and u.store_id:
        open_now = sum(len(c['orders']) for c in columns[:2])
        store = db.get(Store, u.store_id)
        if store and open_now >= BUSY_HINT_AT and not store.busy_extra and not store.is_paused and store.status == StoreStatus.ACTIVA:
            hint = open_now
    # ventas del mostrador (Trappi Caja) que la cocina prepara: "En cocina" y despues "Para entregar"
    own = u.role != Role.SUPERADMIN and u.store_id
    counter = pos.kitchen_sales(db, u.store_id) if own else []
    tickets = pos_salon.kitchen_tickets(db, u.store_id) if own else []  # tandas de las mesas
    for col in columns:
        want = 'cocina' if col['key'] == 'cocina' else 'listo' if col['key'] == 'entregar' else ''
        col['counter'] = [s for s in counter if s.kitchen == want]
        col['tickets'] = [t for t in tickets if t.kitchen == want]
    stations = _stations(db, orders, counter + tickets)
    # "Para entregar": arriba los listos (hay que despacharlos), abajo una tira con los que ya salieron
    entregar = columns[2]
    entregar['on_way'] = [o for o in entregar['orders'] if o.status.value == 'EN_CAMINO']
    entregar['orders'] = [o for o in entregar['orders'] if o.status.value != 'EN_CAMINO']
    kds = _kitchen_tickets(columns[1], stations)
    return {'user': u, 'columns': columns, 'pending': columns[0]['orders'], 'to_local': to_local, 'offers': offers, 'courier_options': options, 'chats': chats,
            'busy_hint': hint, 'pos': pos, 'json': json, 'ready_at': ready_at, 'since': _status_since, 'origin_badge': origin_badge, 'has_allergy': has_allergy,
            'stations': stations, 'station_names': sorted(set(stations.values()), key=str.lower), 'kds': kds, 'kstats': _kitchen_stats(kds)}


# ---- datos para la comandera: de donde vino el pedido, estaciones, tiempo objetivo ----
ORIGINS = {'app': ('📱', 'App'), 'web': ('🌐', 'Web'), 'whatsapp': ('💬', 'WhatsApp'), 'caja': ('📞', 'Teléfono')}
ALLERGY_WORDS = ('alerg', 'celiac', 'celíac', 'sin tacc', 'gluten', 'intoler', 'vegan', 'vegetarian', 'sin lactosa', 'mani', 'maní', 'frutos secos')
COUNTER_MINUTES = 20  # lo que se espera que tarde una venta del mostrador o una tanda de mesa


def origin_badge(o: Order):
    """(emoji, texto) de por donde entro el pedido. Mesa gana: se pidio sentado en el local."""
    if o.table_name:
        return '🍽', 'Mesa'
    return ORIGINS.get(o.origin or '', ('🌐', 'Web'))


def has_allergy(*texts) -> bool:
    t = ' '.join(x for x in texts if x).lower()
    return any(w in t for w in ALLERGY_WORDS)


def _status_since(o: Order, status: str):
    """Cuando paso a ese estado por ultima vez (del historial), o None."""
    at = [e.created_at for e in o.events if e.status == status]
    return max(at) if at else None


def _stations(db: Session, orders, kitchen_rows) -> dict[int, str]:
    """Producto -> seccion del menu ("Hamburguesas", "Bebidas"...): cada pantalla de cocina filtra las que prepara."""
    pids = {it.product_id for o in orders for it in o.items if it.product_id}
    for row in kitchen_rows:
        pids |= {int(i['product_id']) for i in json.loads(row.items or '[]') if i.get('product_id')}
    if not pids:
        return {}
    return dict(db.execute(select(Product.id, StoreSection.name).join(StoreSection, Product.section_id == StoreSection.id).where(Product.id.in_(pids))).all())


def _kitchen_tickets(col, stations) -> list[dict]:
    """Lo que hay en cocina (pedidos, mostrador y mesas) como comandas iguales para la vista cocina,
    ordenadas por hora objetivo; las programadas para mas adelante van al final."""
    now = datetime.utcnow()
    out = []
    for o in col['orders']:
        nxt = advance(o)
        items = [{'qty': it.quantity, 'name': it.product_name, 'mods': it.modifiers_text, 'note': None, 'station': stations.get(it.product_id, '')} for it in o.items]
        due = ready_at(o)
        out.append({'key': f'o{o.id}', 'label': f'#{o.id}', 'who': (o.customer.first_name if o.customer else ''), 'kind': o.delivery_method,
                    'type': '🛵 Delivery' if o.delivery_method == 'delivery' else ('🍽 ' + o.table_name if o.table_name else '🛍 Retira'),
                    'origin': origin_badge(o), 'start': o.confirmed_at or o.created_at, 'due': due, 'status': o.status.value,
                    'later': bool(o.scheduled_for and o.scheduled_for - now > timedelta(minutes=o.store.prep_minutes + 15)),
                    'items': items, 'notes': o.notes, 'allergy': has_allergy(o.notes, *(i['mods'] for i in items)),
                    'url': f'/admin/orders/{o.id}/status', 'next': nxt[0] if nxt else None, 'back': 'PREPARANDO', 'order': o.id,
                    'call': o.call_if_missing})
    for kind, rows in (('caja', col['counter']), ('mesa', col['tickets'])):
        for r in rows:
            raw = json.loads(r.items or '[]')
            items = [{'qty': i.get('quantity'), 'name': i.get('name'), 'mods': i.get('modifiers_text'), 'note': i.get('note'),
                      'station': stations.get(int(i['product_id']), '') if i.get('product_id') else ''} for i in raw]
            start = r.sold_at if kind == 'caja' else r.sent_at
            out.append({'key': f'{kind}{r.id}', 'label': pos.call_label(r) if kind == 'caja' else r.label, 'who': '', 'kind': kind,
                        'type': ('🍽 Acá' if r.service == 'aca' else '🛍 Llevar' if r.service == 'llevar' else '🧾 Mostrador') if kind == 'caja' else '🍽 Mesa',
                        'origin': ('🧾', 'Caja') if kind == 'caja' else ('🍽', 'Mesa'), 'start': start, 'due': start + timedelta(minutes=COUNTER_MINUTES),
                        'status': 'cocina', 'later': False, 'items': items, 'notes': None,
                        'allergy': has_allergy(*(i['mods'] for i in items), *(i['note'] for i in items)),
                        'url': f'/admin/comandas/{kind}/{r.id}', 'next': 'listo', 'back': 'cocina', 'order': None, 'call': False})
    out.sort(key=lambda t: (t['later'], t['due']))
    return out


def _kitchen_stats(kds) -> dict:
    now = datetime.utcnow()
    active = [t for t in kds if not t['later']]
    mins = [(now - t['start']).total_seconds() / 60 for t in active]
    return {'cooking': len(active), 'late': sum(1 for t in active if t['due'] < now), 'later': len(kds) - len(active),
            'avg': round(sum(mins) / len(mins)) if mins else 0}


@router.get('', response_class=HTMLResponse)
def comandas(request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if u.role == Role.SUPERADMIN and request.query_params.get('market') in ('0', '1'):
        request.session['comandas_market'] = request.query_params['market'] == '1'  # Trappi superadmin: ver el armado del Market
    store = db.scalar(select(Store).options(joinedload(Store.hours)).where(Store.id == u.store_id)) if u.role != Role.SUPERADMIN and u.store_id else None
    mk = _market_store(db, u, request)
    if mk is not None:
        store = store or db.scalar(select(Store).options(joinedload(Store.hours)).where(Store.id == mk.id))
        return templates.TemplateResponse(request, 'admin/comandas.html', {**_market_context(db, u, request), 'store': store, 'market': True})
    slug = verticals.market_slug()
    market_info = None
    if u.role == Role.SUPERADMIN and slug:  # el botón "Ver armado del Market" (o por qué no aparece)
        market_info = {'slug': slug, 'found': bool(db.scalar(select(Store.id).where(Store.slug == slug)))}
    return templates.TemplateResponse(request, 'admin/comandas.html', {**_board_context(db, u), 'store': store, 'market': False, 'market_info': market_info})


@router.get('/board', response_class=HTMLResponse)
def comandas_board(request: Request, vista: str = '', db: Session = Depends(get_db)):
    """Solo las tarjetas: la pantalla las vuelve a pedir cuando cambia algun pedido. vista=cocina: comandas en fila (KDS)."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return Response(status_code=401)
    if _market_store(db, u, request):  # Trappi Market: tablero de armado (sin vista cocina)
        response = templates.TemplateResponse(request, 'admin/_market_board.html', _market_context(db, u, request))
        response.headers['Cache-Control'] = 'no-store'
        return response
    page = 'admin/_comandas_kds.html' if vista == 'cocina' else 'admin/_comandas_board.html'
    response = templates.TemplateResponse(request, page, _board_context(db, u))
    response.headers['Cache-Control'] = 'no-store'
    return response


# ---- Trappi Market: tablero de armado y armado desde el celular ----
def _market_store(db: Session, u, request: Request | None = None):
    """El local del Market si esta pantalla es la suya: el usuario del local, o el superadmin que eligió "Ver armado del Market"."""
    if u.role == Role.SUPERADMIN:
        if request is None or not request.session.get('comandas_market'):
            return None
        slug = verticals.market_slug()
        return db.scalar(select(Store).where(Store.slug == slug)) if slug else None
    if not u.store_id:
        return None
    store = db.get(Store, u.store_id)
    return store if verticals.is_market(store) else None


def _as_store(u, store):
    """El superadmin mira el tablero como si fuera el local (solo para filtrar los pedidos; sus permisos no cambian)."""
    if u.role != Role.SUPERADMIN:
        return u
    from types import SimpleNamespace
    return SimpleNamespace(id=u.id, role=Role.STORE_ADMIN, store_id=store.id, city_id=getattr(u, 'city_id', None))


def _market_context(db: Session, u, request: Request | None = None):
    store = _market_store(db, u, request)
    if store is not None:  # reemplazos que el cliente no contestó a tiempo: se sacan antes de dibujar
        open_orders = db.scalars(select(Order).where(Order.store_id == store.id, Order.status.in_(substitutes.OPEN))).all()
        if sum(substitutes.expire(db, o) for o in open_orders):
            db.commit()
    ctx = _board_context(db, _as_store(u, store) if store is not None else u)
    ctx['user'] = u
    nuevos, armando, listos = ctx['columns']
    ctx.update({'mk_new': nuevos['orders'], 'mk_picking': armando['orders'], 'mk_ready': listos['orders'], 'mk_on_way': listos['on_way'],
                'pk': {o.id: _picking_info(o) for o in nuevos['orders'] + armando['orders']},
                'mstats': picking.stats(db, store.id if store is not None else u.store_id), 'target': picking.TARGET_MINUTES})
    return ctx


def _picking_info(o: Order) -> dict:
    """Avance del armado y su reloj: arranca al pasar a "armando" y apunta a TARGET_MINUTES."""
    p = picking.progress(o)
    p['started'] = _status_since(o, 'PREPARANDO') or o.confirmed_at or o.created_at
    p['due'] = p['started'] + timedelta(minutes=picking.TARGET_MINUTES)
    return p


def _market_order(db: Session, u, order_id: int, request: Request | None = None):
    store = _market_store(db, u, request)
    order = db.scalar(select(Order).options(*ORDER_CARD).where(Order.id == order_id)) if store else None
    return order if order is not None and order.store_id == store.id and can_manage_store(u, order.store_id) else None


@router.post('/armar/{order_id}/empezar')
def market_start(order_id: int, request: Request, db: Session = Depends(get_db)):
    """"Empezar a armar": acepta el pedido (si estaba nuevo) y lo pasa a "armando" de una."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return JSONResponse({'ok': False, 'error': 'Tu sesión expiró. Volvé a ingresar.'}, status_code=401)
    order = _market_order(db, u, order_id, request)
    if order is None:
        return JSONResponse({'ok': False, 'error': 'No encontramos ese pedido.'}, status_code=404)
    ok = True
    if order.status == OrderStatus.PENDIENTE:
        ok = set_status(order, OrderStatus.CONFIRMADO, u)
        if ok:
            order.confirmed_at = datetime.utcnow()
            order.ready_minutes = max(5, order.store.prep_minutes or picking.TARGET_MINUTES)
    if ok and order.status == OrderStatus.CONFIRMADO:
        ok = set_status(order, OrderStatus.PREPARANDO, u)
    if not ok:
        db.rollback()
        return JSONResponse({'ok': False, 'error': 'Todavía no se puede armar: el pago online no está aprobado o alguien más lo cambió.'}, status_code=409)
    db.commit()
    push.notify_status(db, order)
    dispatch.tick(db)  # al aceptarse un delivery arranca la oferta a repartidores
    return JSONResponse({'ok': True, 'url': f'/admin/comandas/armar/{order.id}'})


@router.get('/armar/{order_id}', response_class=HTMLResponse)
def market_pick_page(order_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    order = _market_order(db, u, order_id, request)
    if order is None:
        return RedirectResponse('/admin/comandas', status_code=303)
    if substitutes.expire(db, order):
        db.commit()
    return templates.TemplateResponse(request, 'admin/market_armar.html', {
        'user': u, 'o': order, 'groups': picking.groups(db, order), 'p': picking.progress(order), 'editable': order.status in picking.PICKING,
        'target': picking.TARGET_MINUTES, 'started': _status_since(order, 'PREPARANDO') or order.confirmed_at or order.created_at,
        'online_paid': substitutes.online_paid(order), 'expires_at': substitutes.expires_at, 'answer_minutes': substitutes.ANSWER_MINUTES})


@router.post('/armar/{order_id}/item/{item_id}')
def market_pick_item(order_id: int, item_id: int, request: Request, action: str = Form(...), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return JSONResponse({'ok': False, 'error': 'Tu sesión expiró. Volvé a ingresar.'}, status_code=401)
    order = _market_order(db, u, order_id, request)
    if order is None or picking.mark(order, item_id, action) is None:
        return JSONResponse({'ok': False, 'error': 'Este pedido ya no se está armando.'}, status_code=409)
    db.commit()
    p = picking.progress(order)
    return JSONResponse({'ok': True, 'done': p['done'], 'total': p['total'], 'missing': len(p['missing'])})


def _item_state(it) -> dict:
    exp = substitutes.expires_at(it)
    return {'id': it.id, 'picked': it.picked, 'missing': it.missing, 'sub': it.sub_status, 'name': it.product_name, 'sub_name': it.sub_name,
            'expires_at': exp.isoformat() + 'Z' if exp else None}


@router.get('/armar/{order_id}/estado')
def market_pick_state(order_id: int, request: Request, db: Session = Depends(get_db)):
    """Lo consulta el celular de quien arma: si el cliente contestó un reemplazo (o venció), se vuelve a dibujar."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return JSONResponse({'ok': False}, status_code=401)
    order = _market_order(db, u, order_id, request)
    if order is None:
        return JSONResponse({'ok': False}, status_code=404)
    if substitutes.expire(db, order):
        db.commit()
    return JSONResponse({'ok': True, 'status': order.status.value, 'items': [_item_state(it) for it in order.items]}, headers={'Cache-Control': 'no-store'})


@router.get('/armar/{order_id}/item/{item_id}/opciones')
def market_sub_options(order_id: int, item_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return JSONResponse({'ok': False}, status_code=401)
    order = _market_order(db, u, order_id, request)
    item = next((it for it in order.items if it.id == item_id), None) if order else None
    if item is None:
        return JSONResponse({'ok': False, 'error': 'No encontramos ese producto.'}, status_code=404)
    line = item.unit_price * item.quantity
    return JSONResponse({'ok': True, 'name': item.product_name, 'quantity': item.quantity, 'line': float(line),
                         'online_paid': substitutes.online_paid(order), 'minutes': substitutes.ANSWER_MINUTES,
                         'customer': order.customer.first_name if order.customer else 'el cliente',
                         'options': [{'id': p.id, 'name': p.name, 'price': float(p.price), 'diff': float(p.price * item.quantity - line),
                                      'stock': p.stock} for p in substitutes.options(db, order, item)]})


@router.post('/armar/{order_id}/item/{item_id}/reemplazo')
def market_sub_ask(order_id: int, item_id: int, request: Request, product_id: str = Form(''), db: Session = Depends(get_db)):
    """Ofrecerle un reemplazo al cliente (product_id) o sacarlo del pedido (product_id vacío)."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return JSONResponse({'ok': False, 'error': 'Tu sesión expiró. Volvé a ingresar.'}, status_code=401)
    order = _market_order(db, u, order_id, request)
    if order is None:
        return JSONResponse({'ok': False, 'error': 'No encontramos ese pedido.'}, status_code=404)
    try:
        item = substitutes.ask(db, order, item_id, int(product_id) if product_id.isdigit() else None, user=u)
    except substitutes.SubError as exc:
        db.rollback()
        return JSONResponse({'ok': False, 'error': str(exc)}, status_code=409)
    db.commit()
    p = picking.progress(order)
    return JSONResponse({'ok': True, 'item': _item_state(item), 'done': p['done'], 'total': p['total']})


@router.post('/caja/{sale_id}')
def comandas_counter_sale(sale_id: int, request: Request, status: str = Form(...), db: Session = Depends(get_db)):
    """Venta del mostrador: lista para entregar, o ya entregada (sale del tablero)."""
    u, store = _own_store(request, db)
    if isinstance(u, RedirectResponse): return JSONResponse({'ok': False}, status_code=401)
    if not store: return JSONResponse({'ok': False, 'error': 'Solo el local.'}, status_code=404)
    try:
        sale = pos.set_kitchen(db, store.id, sale_id, status)
        audit.log(db, f'pos.kitchen.{status}', 'pos_sale', sale.id, user=u, ip=client_ip(request))
        db.commit()
    except pos.PosError as e:
        db.rollback()
        return JSONResponse({'ok': False, 'error': str(e)}, status_code=e.status)
    return {'ok': True}


@router.post('/mesa/{ticket_id}')
def comandas_table_ticket(ticket_id: int, request: Request, status: str = Form(...), db: Session = Depends(get_db)):
    """Tanda de una mesa: lista para llevar, o ya llevada (sale del tablero)."""
    u, store = _own_store(request, db)
    if isinstance(u, RedirectResponse): return JSONResponse({'ok': False}, status_code=401)
    if not store: return JSONResponse({'ok': False, 'error': 'Solo el local.'}, status_code=404)
    try:
        pos_salon.set_ticket(db, store.id, ticket_id, status)
        db.commit()
    except pos.PosError as e:
        db.rollback()
        return JSONResponse({'ok': False, 'error': str(e)}, status_code=e.status)
    return {'ok': True}


# ---- "Estoy a full": mas demora o pausa por un rato, y agotar productos con un toque ----
BUSY_MODES = {'15': 15, '30': 30}
BUSY_FOR = timedelta(minutes=60)  # despues vuelve solo a lo normal


def _own_store(request: Request, db: Session):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u, None
    store = db.get(Store, u.store_id) if u.role != Role.SUPERADMIN and u.store_id else None
    return u, store


@router.post('/demora')
def comandas_busy(request: Request, mode: str = Form(...), db: Session = Depends(get_db)):
    u, store = _own_store(request, db)
    if isinstance(u, RedirectResponse): return u
    if store and store.status == StoreStatus.ACTIVA and mode in ('normal', 'pause', *BUSY_MODES):
        old = {'busy_minutes': store.busy_extra or None, 'paused': store.is_paused}
        now = datetime.utcnow()
        store.busy_minutes, store.busy_until = (BUSY_MODES[mode], now + BUSY_FOR) if mode in BUSY_MODES else (None, None)
        store.paused_until = now + BUSY_FOR if mode == 'pause' else None
        audit.log(db, f'store.busy.{mode}', 'store', store.id, user=u, old=old, new={'busy_minutes': store.busy_minutes, 'paused_until': store.paused_until},
                  ip=client_ip(request))
        db.commit()
        if mode in BUSY_MODES and BUSY_MODES[mode] > (old['busy_minutes'] or 0):
            notify_delay(db, store)
    return RedirectResponse('/admin/comandas', 303)


def notify_delay(db: Session, store: Store) -> int:
    """Los pedidos abiertos que todavia usan la demora del local (sin "listo en X" ni horario) ven la hora nueva y reciben un aviso."""
    from ..models import OrderStatus
    from ..services import push
    from ..services.orders import eta_text
    rows = db.scalars(select(Order).options(joinedload(Order.store)).where(
        Order.store_id == store.id, Order.status.in_((OrderStatus.PENDIENTE, OrderStatus.CONFIRMADO, OrderStatus.PREPARANDO)),
        Order.ready_minutes.is_(None), Order.scheduled_for.is_(None))).all()
    for o in rows:
        push.notify_order(db, o, f'{store.name} tiene mucha demanda ⏳', f'Tu pedido #{o.id} va a tardar un poco más. {eta_text(o)}.', kind='delay')
    return len(rows)


def _stock_page(request: Request, db: Session, store: Store):
    products = db.scalars(select(Product).options(joinedload(Product.section)).where(
        Product.store_id == store.id, Product.deleted.is_(False), Product.status == ProductStatus.ACTIVO)
        .order_by(Product.display_order, Product.name)).all()
    groups = {}
    for p in products:
        groups.setdefault(p.section.name if p.section else 'Otros', []).append(p)
    # opciones de los productos (Cheddar, Papas grandes...): se agotan igual, con un toque
    options = db.execute(select(ModifierOption, ModifierGroup.name, Product.name).join(ModifierGroup, ModifierGroup.id == ModifierOption.group_id)
                         .join(Product, Product.id == ModifierGroup.product_id).where(Product.store_id == store.id, Product.deleted.is_(False),
                                                                                       Product.status == ProductStatus.ACTIVO)
                         .order_by(Product.name, ModifierGroup.display_order, ModifierOption.display_order)).all()
    return templates.TemplateResponse(request, 'admin/_comandas_stock.html', {'groups': groups, 'when': schedule.label, 'options': options})


@router.get('/stock', response_class=HTMLResponse)
def comandas_stock(request: Request, db: Session = Depends(get_db)):
    u, store = _own_store(request, db)
    if isinstance(u, RedirectResponse) or not store: return Response(status_code=401 if isinstance(u, RedirectResponse) else 404)
    return _stock_page(request, db, store)


@router.post('/stock/{product_id}', response_class=HTMLResponse)
def comandas_stock_toggle(product_id: int, request: Request, hasta: str = '', db: Session = Depends(get_db)):
    """Agotado (stock 0) o de nuevo disponible: vuelve a lo que tenia cargado antes de agotarlo, o sin limite.
    Con ?hasta=manana queda agotado hasta que el local abra el proximo dia y despues vuelve solo."""
    u, store = _own_store(request, db)
    if isinstance(u, RedirectResponse) or not store: return Response(status_code=401 if isinstance(u, RedirectResponse) else 404)
    p = db.get(Product, product_id)
    if p and p.store_id == store.id and not p.deleted:
        old = p.stock
        if p.stock is not None and p.stock <= 0:
            restock(p)
        else:
            p.stock_before_out, p.stock = p.stock, 0
            p.out_until = schedule.next_day_opening(store) if hasta == 'manana' else None
        audit.log(db, 'product.stock.quick', 'product', p.id, user=u, old={'stock': old}, new={'stock': p.stock}, ip=client_ip(request))
        db.commit()
    return _stock_page(request, db, store)


# ---- avisos al celular del dueño (notificacion web) ----
ALERTS = {'alert_new_order': 'Pedido nuevo', 'alert_late': 'Pedido sin aceptar a los 3 minutos', 'alert_summary': 'Resumen del día (23 h)',
          'weekly_report': 'Resumen semanal por mail (lunes)'}


@router.get('/push/key')
def push_key(request: Request, endpoint: str = '', db: Session = Depends(get_db)):
    u, store = _own_store(request, db)
    if isinstance(u, RedirectResponse) or not store: return JSONResponse({'ok': False}, status_code=401 if isinstance(u, RedirectResponse) else 404)
    count = db.scalar(select(func.count(StorePushSubscription.id)).where(StorePushSubscription.store_id == store.id)) or 0
    this = bool(endpoint) and bool(db.scalar(select(StorePushSubscription.id).where(StorePushSubscription.store_id == store.id, StorePushSubscription.endpoint == endpoint)))
    return {'ok': True, 'key': webpush.vapid_keys(db)[1], 'devices': count, 'subscribed': this,
            'alerts': {k: getattr(store, k) for k in ALERTS}, 'whatsapp': owner_alerts.whatsapp_enabled()}


@router.post('/push/subscribe')
async def push_subscribe(request: Request, db: Session = Depends(get_db)):
    u, store = _own_store(request, db)
    if isinstance(u, RedirectResponse) or not store: return JSONResponse({'ok': False}, status_code=401 if isinstance(u, RedirectResponse) else 404)
    try:
        body = await request.json()
        endpoint, keys = str(body['endpoint'])[:1000], body.get('keys') or {}
        p256dh, auth = str(keys['p256dh'])[:255], str(keys['auth'])[:255]
        if len(webpush.unb64u(p256dh)) != 65 or len(webpush.unb64u(auth)) != 16: raise ValueError
    except (ValueError, KeyError, TypeError):
        return JSONResponse({'ok': False, 'error': 'Suscripción inválida.'}, status_code=400)
    if not webpush.allowed_endpoint(endpoint):
        return JSONResponse({'ok': False, 'error': 'Este navegador no es compatible con las notificaciones.'}, status_code=400)
    row = db.scalar(select(StorePushSubscription).where(StorePushSubscription.endpoint == endpoint))
    if not row:
        count = db.scalar(select(func.count(StorePushSubscription.id)).where(StorePushSubscription.store_id == store.id)) or 0
        if count >= owner_alerts.MAX_SUBSCRIPTIONS:
            return JSONResponse({'ok': False, 'error': f'Ya hay {count} dispositivos con avisos. Desactivá alguno primero.'}, status_code=400)
        row = StorePushSubscription(endpoint=endpoint)
        db.add(row)
    row.store_id, row.user_id, row.p256dh, row.auth = store.id, u.id, p256dh, auth
    row.label = (str(body.get('label') or '')[:120] or None)
    audit.log(db, 'store.push.subscribe', 'store', store.id, user=u, new={'label': row.label}, ip=client_ip(request))
    db.commit()
    owner_alerts.push_store_later(store.id, {'title': '✅ Avisos activados', 'body': f'Te vamos a avisar acá cuando entre un pedido en {store.name}.',
                                      'tag': 'push-test', 'url': '/admin/comandas'})
    return {'ok': True}


@router.post('/push/unsubscribe')
async def push_unsubscribe(request: Request, db: Session = Depends(get_db)):
    u, store = _own_store(request, db)
    if isinstance(u, RedirectResponse) or not store: return JSONResponse({'ok': False}, status_code=401 if isinstance(u, RedirectResponse) else 404)
    try:
        endpoint = str((await request.json())['endpoint'])
    except (ValueError, KeyError, TypeError):
        return JSONResponse({'ok': False}, status_code=400)
    row = db.scalar(select(StorePushSubscription).where(StorePushSubscription.endpoint == endpoint, StorePushSubscription.store_id == store.id))
    if row:
        db.delete(row)
        audit.log(db, 'store.push.unsubscribe', 'store', store.id, user=u, ip=client_ip(request))
        db.commit()
    return {'ok': True}


@router.post('/push/alerts')
async def push_alerts(request: Request, db: Session = Depends(get_db)):
    """Que avisos quiere recibir el local (los tres vienen prendidos)."""
    u, store = _own_store(request, db)
    if isinstance(u, RedirectResponse) or not store: return JSONResponse({'ok': False}, status_code=401 if isinstance(u, RedirectResponse) else 404)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({'ok': False}, status_code=400)
    changed = {k: bool(body[k]) for k in ALERTS if k in body and bool(body[k]) != getattr(store, k)}
    if changed:
        for k, v in changed.items():
            setattr(store, k, v)
        audit.log(db, 'store.alerts', 'store', store.id, user=u, new=changed, ip=client_ip(request))
        db.commit()
    return {'ok': True, 'alerts': {k: getattr(store, k) for k in ALERTS}}


@router.post('/stock/opcion/{option_id}', response_class=HTMLResponse)
def comandas_option_toggle(option_id: int, request: Request, db: Session = Depends(get_db)):
    """Una opcion agotada (por ejemplo "Cheddar") deja de aparecer para elegir; otro toque la vuelve a mostrar."""
    u, store = _own_store(request, db)
    if isinstance(u, RedirectResponse) or not store: return Response(status_code=401 if isinstance(u, RedirectResponse) else 404)
    o = db.get(ModifierOption, option_id)
    owner_id = db.scalar(select(Product.store_id).join(ModifierGroup, ModifierGroup.product_id == Product.id).where(ModifierGroup.id == o.group_id)) if o else None
    if o and owner_id == store.id:
        o.active = not o.active
        audit.log(db, 'modifier.stock.quick', 'modifier_option', o.id, user=u, new={'active': o.active}, ip=client_ip(request))
        db.commit()
    return _stock_page(request, db, store)


@router.get('/manifest.webmanifest')
def comandas_manifest():
    return JSONResponse({
        'name': 'Trappi Comandas', 'short_name': 'Comandas', 'id': '/admin/comandas',
        'description': 'Recibí los pedidos de Trappi en la PC del local',
        'start_url': '/admin/comandas', 'scope': '/admin/comandas', 'display': 'standalone',
        'background_color': '#1B1230', 'theme_color': '#1B1230', 'lang': 'es-AR',
        'icons': [
            {'src': '/static/icons/comandas-192.png', 'sizes': '192x192', 'type': 'image/png'},
            {'src': '/static/icons/comandas-512.png', 'sizes': '512x512', 'type': 'image/png'},
            {'src': '/static/icons/comandas.svg', 'sizes': 'any', 'type': 'image/svg+xml'},
        ],
    }, media_type='application/manifest+json')


SERVICE_WORKER = """
// Trappi Comandas: necesario para instalar la app y para que el clic en la notificacion
// traiga la ventana al frente. No cachea nada: los pedidos siempre vienen del servidor.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {});
// Avisos al dueño (pedido nuevo, sin aceptar, resumen): llegan aunque la pantalla de comandas este cerrada
self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = { body: e.data && e.data.text() }; }
  e.waitUntil(self.registration.showNotification(d.title || 'Trappi Comandas', {
    body: d.body || '', tag: d.tag || 'trappi', renotify: true, requireInteraction: !!d.urgent,
    icon: '/static/icons/comandas-192.png', badge: '/static/icons/comandas-192.png', vibrate: d.urgent ? [300, 120, 300, 120, 300] : undefined,
    data: { url: d.url || '/admin/comandas' },
  }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || '/admin/comandas';
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
    const win = list.find(c => c.url.includes('/admin/comandas'));
    return win ? win.focus() : self.clients.openWindow(url);
  }));
});
"""


@router.get('/sw.js')
def comandas_sw():
    return Response(SERVICE_WORKER, media_type='application/javascript', headers={'Service-Worker-Allowed': '/admin/comandas', 'Cache-Control': 'no-cache'})


@router.get('/ticket/{order_id}', response_class=HTMLResponse)
def comandas_ticket(order_id: int, request: Request, db: Session = Depends(get_db)):
    """Ticket para impresora termica de 80 mm (tambien sirve en 58 mm)."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    o = db.scalar(select(Order).options(*ORDER_CARD, joinedload(Order.coupon)).where(Order.id == order_id))
    if not o or not can_manage_store(u, o.store_id): return Response('Pedido no encontrado', status_code=404)
    # publicidad de la app al final (solo si el pedido no se hizo desde la app: esos ya la tienen)
    promo = platform.app_promo(db, o.store.name) if o.origin != 'app' and not o.table_name else None
    qr = None
    if promo:
        import segno
        qr = segno.make(promo['url'], error='m').svg_inline(scale=3, border=2)
    return templates.TemplateResponse(request, 'admin/ticket.html', {'o': o, 'to_local': to_local, 'promo': promo, 'promo_qr': qr})
