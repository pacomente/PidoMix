"""Mapa en vivo del panel (/admin/mapa): pedidos en curso, repartidores y locales en un solo mapa.

Cada pedido con envío lleva un color según cómo viene contra lo que se le prometió al cliente
(la hora de "Llega aprox. HH:MM–HH:MM": la de listo + PROMISE_MINUTES):
- late  (rojo): ya pasó la hora prometida
- wait  (gris): necesita repartidor y todavía no tiene
- slow  (amarillo): faltan menos de SLOW_MARGIN minutos para la hora prometida
- ok    (verde): a tiempo
El superadmin ve todo (o la ciudad elegida); cada comercio ve solo sus pedidos y los repartidores que los llevan o son suyos.
Solo lee: asignar se hace con el mismo POST de comandas (/admin/orders/{id}/courier), con sus reglas.
"""
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..models import Courier, Order, OrderEvent, OrderStatus, Store
from . import dispatch, orders as orders_svc
from .errands import origin
from .store_hours import local_day_start_utc, to_local

PROMISE_MINUTES = 20  # igual que el final de la franja de eta_text()
SLOW_MARGIN = 8
LIVE = (OrderStatus.PENDIENTE, OrderStatus.CONFIRMADO, OrderStatus.PREPARANDO, OrderStatus.LISTO, OrderStatus.EN_CAMINO)
KITCHEN = (OrderStatus.PENDIENTE, OrderStatus.CONFIRMADO, OrderStatus.PREPARANDO, OrderStatus.LISTO)
RANK = {'late': 0, 'wait': 1, 'slow': 2, 'ok': 3}
VEHICLE = {'moto': '🛵', 'bici': '🚲', 'auto': '🚗', 'pie': '🚶'}


def _pt(lat, lng):
    return [round(lat, 5), round(lng, 5)] if lat is not None and lng is not None else None


def _mins(delta: timedelta) -> int:
    return max(0, int(delta.total_seconds() // 60))


def state(o: Order, now: datetime) -> tuple[str, datetime]:
    promise = orders_svc.ready_at(o) + timedelta(minutes=PROMISE_MINUTES)
    if now > promise:
        return 'late', promise
    if dispatch.needs_courier(o):
        return 'wait', promise
    if now > promise - timedelta(minutes=SLOW_MARGIN):
        return 'slow', promise
    return 'ok', promise


def _note(o: Order, st: str, promise: datetime, now: datetime) -> str:
    if st == 'late':
        return f'+{max(1, _mins(now - promise))} min'
    if o.status == OrderStatus.EN_CAMINO:
        return 'en camino'
    if o.status == OrderStatus.LISTO:
        return f'listo hace {_mins(now - orders_svc.ready_at(o))} min' if now > orders_svc.ready_at(o) else 'listo'
    return {'PENDIENTE': 'sin aceptar', 'CONFIRMADO': 'aceptado', 'PREPARANDO': 'en cocina'}.get(o.status.value, '')


def _median_delivery(db: Session, scope, now: datetime) -> int | None:
    rows = db.execute(select(Order.created_at, func.max(OrderEvent.created_at)).join(OrderEvent, OrderEvent.order_id == Order.id)
                      .where(*scope, Order.status == OrderStatus.ENTREGADO, Order.delivery_method == 'delivery',
                             Order.created_at >= local_day_start_utc(0), OrderEvent.status == OrderStatus.ENTREGADO.value)
                      .group_by(Order.id).limit(2000)).all()
    mins = sorted((done - made).total_seconds() / 60 for made, done in rows if done and made and 2 <= (done - made).total_seconds() / 60 <= 240)
    return round(mins[len(mins) // 2]) if mins else None


def snapshot(db: Session, courier_scope: list, store_id: int | None = None, city_id: int | None = None, now: datetime | None = None) -> dict:
    now = now or datetime.utcnow()
    scope = [Order.store_id == store_id] if store_id else ([Order.city_id == city_id] if city_id else [])
    rows = db.scalars(select(Order).options(joinedload(Order.store), joinedload(Order.courier))
                      .where(*scope, Order.status.in_(LIVE), Order.created_at >= now - timedelta(hours=12))
                      .order_by(Order.id)).unique().all()
    out_orders, stores, trips = [], {}, {}
    kitchen = 0
    for o in rows:
        if dispatch.waiting_schedule(o, now):
            continue  # programado para más tarde: todavía no cuenta
        if o.status in KITCHEN:
            kitchen += 1
        s = o.store
        src = origin(o)
        if s and s.id not in stores:
            stores[s.id] = {'id': s.id, 'name': s.name, 'at': _pt(s.lat, s.lng), 'kitchen': 0}
        if s and o.status in KITCHEN:
            stores[s.id]['kitchen'] += 1
        if o.delivery_method != 'delivery':
            continue
        st, promise = state(o, now)
        c = o.courier
        if c:
            trips.setdefault(c.id, []).append(o)
        out_orders.append({
            'id': o.id, 'state': st, 'status': o.status.value, 'store': src.name, 'store_id': o.store_id, 'address': o.address or '',
            'at': _pt(o.lat, o.lng), 'from': _pt(src.lat, src.lng), 'promise': to_local(promise).strftime('%H:%M'),
            'note': _note(o, st, promise, now), 'total': float(o.total or 0),
            'courier': {'id': c.id, 'name': c.name.split()[0], 'vehicle': VEHICLE.get(c.vehicle, '🛵')} if c else None,
            'can_assign': o.status != OrderStatus.EN_CAMINO and not o.courier_id and dispatch.needs_courier(o)})
    out_orders.sort(key=lambda x: (RANK[x['state']], x['id']))

    fresh = dispatch.location_fresh(db)
    seen = db.scalars(select(Courier).where(*courier_scope, Courier.active.is_(True), Courier.online.is_(True),
                                            Courier.location_at >= now - fresh, Courier.lat.is_not(None))).all()
    extra = [cid for cid in trips if cid not in {c.id for c in seen}]  # cadetes de la flota que llevan pedidos de este local
    if extra:
        seen += db.scalars(select(Courier).where(Courier.id.in_(extra), Courier.online.is_(True), Courier.lat.is_not(None))).all()
    busy = dispatch.busy_courier_ids(db)
    couriers, free = [], 0
    for c in seen:
        mine = sorted(trips.get(c.id, []), key=lambda t: (t.status == OrderStatus.EN_CAMINO, t.courier_assigned_at or t.created_at, t.id))
        path = [_pt(c.lat, c.lng)]
        for t in mine:
            if t.status != OrderStatus.EN_CAMINO:
                src = origin(t)
                if (p := _pt(src.lat, src.lng)) and p not in path:
                    path.append(p)
        path += [p for t in mine if (p := _pt(t.lat, t.lng))]
        is_free = c.id not in busy
        free += is_free
        couriers.append({'id': c.id, 'name': c.name.split()[0], 'vehicle': VEHICLE.get(c.vehicle, '🛵'), 'at': _pt(c.lat, c.lng),
                         'free': is_free, 'own': c.store_id is not None, 'orders': [t.id for t in mine], 'path': path if len(path) > 1 else [],
                         'seconds_ago': int((now - c.location_at).total_seconds()) if c.location_at else None})
    if store_id and store_id not in stores:
        s = db.get(Store, store_id)
        if s:
            stores[s.id] = {'id': s.id, 'name': s.name, 'at': _pt(s.lat, s.lng), 'kitchen': 0}

    counts = {k: sum(1 for o in out_orders if o['state'] == k) for k in RANK}
    return {
        'now': to_local(now).strftime('%H:%M:%S'),
        'kpis': {'on_the_way': sum(1 for o in out_orders if o['status'] == 'EN_CAMINO'), 'kitchen': kitchen, 'waiting': counts['wait'],
                 'late': counts['late'], 'free': free, 'median': _median_delivery(db, scope, now)},
        'orders': out_orders, 'couriers': couriers, 'stores': [s for s in stores.values() if s['at']],
    }


def couriers_online(db: Session, city=None, minutes: int = 10) -> int:
    """Cuántos repartidores están conectados ahora (con ubicación de los últimos minutos) en la ciudad.
    Para el público: solo el número, nunca dónde están."""
    q = select(func.count(Courier.id)).where(Courier.active.is_(True), Courier.online.is_(True),
                                             Courier.location_at >= datetime.utcnow() - timedelta(minutes=minutes))
    if city is not None:
        q = q.where((Courier.city_id == city.id) | Courier.city_id.is_(None))
    return db.scalar(q) or 0
