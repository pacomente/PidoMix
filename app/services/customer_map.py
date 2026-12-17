"""Mapa de clientes (solo superadmin): de qué parte de la ciudad piden con envío, para decidir dónde sumar locales,
dónde hacer promociones y qué zona anda peor.

Privacidad: nunca sale un punto exacto ni un nombre. Los pedidos se agrupan en cuadraditos de unas 3 cuadras
(~300 m). El color de cada cuadradito sale de los pedidos (cuánto se pide ahí), pero los clientes se cuentan una vez por
persona: el que pide 50 veces suma 50 pedidos y 1 cliente. Un cuadradito con menos de MIN_CELL clientes distintos no se
muestra (aunque tenga muchos pedidos), así no se puede deducir quién es.
"""
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..models import Order, OrderStatus, Store, StoreStatus
from .analytics import customer_aliases, customer_key
from .store_hours import to_local

MIN_CELL = 3        # menos clientes distintos que esto en un cuadradito: no se muestra
CELL_M = 300        # lado del cuadradito, en metros
FAR_KM = 2.0        # "ningún local cerca": el local del rubro más cercano está más lejos que esto
PERIODS = {'7d': 7, '30d': 30, '90d': 90}
TIMES = {'': 'Todo el día', 'mediodia': 'Mediodía (11 a 15)', 'tarde': 'Tarde (15 a 19)', 'noche': 'Noche (19 a 1)'}


def _km(a_lat, a_lng, b_lat, b_lng) -> float:
    r = 6371.0
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lng - a_lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def _steps(lat: float) -> tuple[float, float]:
    """Tamaño del cuadradito en grados (en latitud y en longitud) para esa latitud."""
    dlat = CELL_M / 111_320
    dlng = CELL_M / (111_320 * max(0.2, math.cos(math.radians(lat))))
    return dlat, dlng


def _time_ok(o: Order, time: str, weekend: bool) -> bool:
    t = to_local(o.created_at)
    if weekend and t.weekday() not in (4, 5):  # viernes y sábados
        return False
    h = t.hour
    return {'': True, 'mediodia': 11 <= h < 15, 'tarde': 15 <= h < 19, 'noche': h >= 19 or h < 1}.get(time, True)


@dataclass
class MapReport:
    days: int
    orders: int = 0
    prev_orders: int = 0
    customers: int = 0
    prev_customers: int = 0
    avg_km: float | None = None
    top_zone: str | None = None
    top_zone_pct: int = 0
    cells: list = field(default_factory=list)      # [{lat, lng, lat2, lng2, n (clientes), orders, level (por pedidos)}] solo con MIN_CELL clientes o más
    hidden: int = 0                                # pedidos en cuadraditos chicos (no se muestran)
    zones: list = field(default_factory=list)
    stores: list = field(default_factory=list)
    opportunities: list = field(default_factory=list)
    far: dict | None = None                        # el cuadradito marcado en el mapa (mucha demanda, ningún local cerca)

    @staticmethod
    def change(now: int, before: int) -> int | None:
        return round((now - before) / before * 100) if before else None


def _load(db: Session, start: datetime, end: datetime, city_id, category_id, store_id) -> list[Order]:
    q = (select(Order).options(joinedload(Order.store), joinedload(Order.customer))
         .where(Order.created_at >= start, Order.created_at < end, Order.delivery_method == 'delivery',
                Order.status.in_((OrderStatus.ENTREGADO, OrderStatus.CANCELADO))))
    if city_id:
        q = q.where(Order.store_id.in_(select(Store.id).where(Store.city_id == city_id)))
    if category_id:
        q = q.where(Order.store_id.in_(select(Store.id).where(Store.store_category_id == category_id)))
    if store_id:
        q = q.where(Order.store_id == store_id)
    return list(db.scalars(q).unique().all())


def build(db: Session, period: str = '30d', city_id: int | None = None, category_id: int | None = None, store_id: int | None = None,
          time: str = '', weekend: bool = False, now: datetime | None = None) -> MapReport:
    days = PERIODS.get(period, 30)
    now = now or datetime.utcnow()
    start, prev_start = now - timedelta(days=days), now - timedelta(days=2 * days)
    rep = MapReport(days=days)
    rows = [o for o in _load(db, prev_start, now, city_id, category_id, store_id) if _time_ok(o, time, weekend)]
    cur = [o for o in rows if o.created_at >= start]
    prev = [o for o in rows if o.created_at < start]
    done = [o for o in cur if o.status == OrderStatus.ENTREGADO]
    prev_done = [o for o in prev if o.status == OrderStatus.ENTREGADO]
    rep.orders, rep.prev_orders = len(done), len(prev_done)
    aliases = customer_aliases(rows)  # el teléfono que alguna vez pidió con cuenta es esa cuenta

    def key(o):
        return customer_key(o, aliases)
    rep.customers = len({k for k in map(key, done) if k})
    rep.prev_customers = len({k for k in map(key, prev_done) if k})
    kms = [o.distance_km for o in done if o.distance_km]
    rep.avg_km = round(sum(kms) / len(kms), 1) if kms else None

    # ---- cuadraditos ----
    located = [o for o in done if o.lat is not None and o.lng is not None]
    if located:
        dlat, dlng = _steps(sum(o.lat for o in located) / len(located))
        people, orders = defaultdict(set), Counter()
        for o in located:
            cell = (math.floor(o.lat / dlat), math.floor(o.lng / dlng))
            orders[cell] += 1
            k = key(o)
            if k:  # sin cuenta ni teléfono no se sabe quién es: suma pedidos pero no personas
                people[cell].add(k)
        shown = [c for c in orders if len(people.get(c, ())) >= MIN_CELL]
        top = max((orders[c] for c in shown), default=1) or 1  # el color sale de los pedidos (cuánto se pide ahí)
        for (i, j), n_orders in orders.items():
            n = len(people.get((i, j), ()))
            if n < MIN_CELL:
                rep.hidden += n_orders
                continue
            rep.cells.append({'lat': round(i * dlat, 6), 'lng': round(j * dlng, 6), 'lat2': round((i + 1) * dlat, 6), 'lng2': round((j + 1) * dlng, 6),
                              'n': n, 'orders': n_orders, 'level': min(5, int(n_orders / top * 6))})

    # ---- comercios (para el mapa y para "ningún local cerca") ----
    sq = select(Store).where(Store.lat.is_not(None), Store.lng.is_not(None), Store.status == StoreStatus.ACTIVA)
    if city_id:
        sq = sq.where(Store.city_id == city_id)
    if category_id:
        sq = sq.where(Store.store_category_id == category_id)
    stores = db.scalars(sq).all()
    rep.stores = [{'name': s.name, 'lat': s.lat, 'lng': s.lng} for s in stores]

    # ---- zonas de envío ----
    by_zone = defaultdict(list)
    prev_zone = Counter()
    for o in cur:
        by_zone[o.zone_name or 'Sin zona'].append(o)
    for o in prev_done:
        prev_zone[o.zone_name or 'Sin zona'] += 1
    for name, os_ in by_zone.items():
        ok = [o for o in os_ if o.status == OrderStatus.ENTREGADO]
        keys = [k for k in map(key, ok) if k]
        repeat = sum(1 for c in Counter(keys).values() if c > 1)
        rep.zones.append({'name': name, 'orders': len(ok), 'customers': len(set(keys)),
                          'ticket': (sum(float(o.total or 0) for o in ok) / len(ok)) if ok else 0,
                          'change': MapReport.change(len(ok), prev_zone[name]),
                          'cancel_pct': round(100 * (len(os_) - len(ok)) / len(os_)) if os_ else 0,
                          'repeat_pct': round(100 * repeat / len(set(keys))) if keys else 0})
    rep.zones.sort(key=lambda z: -z['orders'])
    if rep.zones and rep.orders:
        rep.top_zone, rep.top_zone_pct = rep.zones[0]['name'], round(100 * rep.zones[0]['orders'] / rep.orders)

    # ---- oportunidades ----
    if rep.cells and stores:
        busy = sorted(rep.cells, key=lambda c: -c['orders'])[:max(3, len(rep.cells) // 5)]
        for c in busy:
            mid = ((c['lat'] + c['lat2']) / 2, (c['lng'] + c['lng2']) / 2)
            near = min(_km(mid[0], mid[1], s.lat, s.lng) for s in stores)
            if near >= FAR_KM:
                rep.far = {**c, 'km': round(near, 1)}
                rep.opportunities.append({'kind': 'locales', 'title': 'Sumar locales en la zona marcada',
                                          'text': f'{c["n"]} clientes distintos ({c["orders"]} pedidos) y el local más cercano está a {str(round(near, 1)).replace(".", ",")} km: '
                                                  'envíos caros y lentos. Conviene buscar un comercio ahí.'})
                break
    sized = [z for z in rep.zones if z['customers'] >= 10 and z['name'] != 'Sin zona']
    if sized:
        z = min(sized, key=lambda z: z['repeat_pct'])
        if z['repeat_pct'] < 35:
            rep.opportunities.append({'kind': 'cupon', 'title': f'Cupón para {z["name"]}',
                                      'text': (f'{z["customers"]} clientes y ninguno volvió a pedir en el período. ' if not z['repeat_pct'] else
                                               f'{z["customers"]} clientes, pero solo el {z["repeat_pct"]} % volvió a pedir. ') +
                                              'Un descuento para la segunda compra rinde más acá.'})
        z = max(sized, key=lambda z: z['cancel_pct'])
        if z['cancel_pct'] >= 8:
            rep.opportunities.append({'kind': 'cancelados', 'title': f'{z["name"]} cancela más',
                                      'text': f'El {z["cancel_pct"]} % de los pedidos con envío a esa zona se cancelaron. '
                                              'Revisá si faltan repartidores o si los locales no llegan.'})
    return rep
