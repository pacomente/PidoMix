"""Asignacion de pedidos a repartidores, estilo Uber.

Cuando un pedido de delivery esta confirmado (o en preparacion, o listo) y no tiene repartidor,
se le ofrece a UN repartidor por vez durante unos segundos (configurables): primero los propios del local y
despues los de la flota de Trappi, del mas cercano al mas lejano. Si rechaza o se le vence,
pasa al siguiente. Si ninguno acepta, el pedido queda "sin repartidor" y el local lo puede
asignar a mano desde comandas o el panel (y la oferta sigue para quien se conecte despues).

Varios pedidos a la vez (opcional, dispatch_batch): al repartidor que todavia no retiro se le puede
ofrecer otro pedido del mismo local con la entrega cerca de las suyas. Retira todos juntos y los entrega
en el orden en que los acepto (current_trip devuelve siempre el que tiene que hacer ahora).

No hay un proceso aparte: tick() avanza las ofertas y lo llaman el pulso de la app del
repartidor (cada pocos segundos), la pantalla de comandas y cada cambio de estado.
"""
import secrets
import logging
import threading
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..models import Courier, DeliveryOffer, Order, OrderEvent, OrderStatus
from . import cities, demand, finance, logistics, payments, plans, platform, push, routing
from .geo import distance_km
from .orders import record

# Los tiempos y distancias se configuran desde el panel (services/platform.py, seccion Repartidores)


def offer_seconds(db: Session) -> int:
    return platform.get(db, 'dispatch_offer_seconds')


def location_fresh(db: Session) -> timedelta:
    return timedelta(minutes=platform.get(db, 'dispatch_location_minutes'))
DISPATCH_STATUSES = (OrderStatus.CONFIRMADO, OrderStatus.PREPARANDO, OrderStatus.LISTO)
ACTIVE_TRIP_STATUSES = (OrderStatus.CONFIRMADO, OrderStatus.PREPARANDO, OrderStatus.LISTO, OrderStatus.EN_CAMINO)

_lock = threading.Lock()  # un solo proceso: evita dos ofertas simultaneas para el mismo pedido


class DispatchError(Exception):
    pass


SCHEDULED_LEAD = timedelta(minutes=25)  # un pedido programado se le ofrece al repartidor recien cerca de la hora


def waiting_schedule(order: Order, now: datetime | None = None) -> bool:
    return bool(order.scheduled_for and order.scheduled_for - SCHEDULED_LEAD > (now or datetime.utcnow()))


def needs_courier(order: Order) -> bool:
    # un pedido online sin pago aprobado no se despacha; uno programado espera a que se acerque la hora
    return (order.delivery_method == 'delivery' and order.status in DISPATCH_STATUSES and order.courier_id is None
            and not payments.awaiting_online(order) and not waiting_schedule(order))


def busy_courier_ids(db: Session) -> set[int]:
    rows = db.scalars(select(Order.courier_id).where(Order.courier_id.is_not(None), Order.status.in_(ACTIVE_TRIP_STATUSES)))
    return set(rows)


def available(db: Session, now: datetime | None = None) -> list[Courier]:
    """Repartidores conectados, con ubicacion reciente y sin un viaje en curso."""
    now = now or datetime.utcnow()
    busy = busy_courier_ids(db)
    rows = db.scalars(select(Courier).where(Courier.active.is_(True), Courier.online.is_(True), Courier.ride_company_id.is_(None),
                                            Courier.location_at >= now - location_fresh(db)))
    return [c for c in rows if c.id not in busy]


def courier_distance(courier: Courier, order: Order) -> float | None:
    from .errands import origin
    store = origin(order)  # el local, o la direccion de retiro de un mandado
    if store.lat is None or courier.lat is None:
        return None
    return distance_km(courier.lat, courier.lng, store.lat, store.lng)


def allowed(order: Order, courier: Courier) -> bool:
    """Si este cadete puede llevar el pedido, segun la logistica del plan con que se hizo:
    propia = solo los del comercio; trappi = solo la flota; mixta o sin plan = los del comercio y la flota."""
    if courier.ride_company_id is not None:
        return False  # conductor de una empresa de viajes: solo hace viajes de su empresa
    own = courier.store_id == order.store_id
    if courier.store_id is not None and not own:
        return False
    if courier.store_id is None and not cities.same_city(courier.city_id, cities.of_order(order)):
        return False  # la flota de cada ciudad lleva los pedidos de su ciudad
    effective = 'propia' if (order.delivery_mode == 'store' and order.logistics == 'trappi') else order.logistics
    if effective == 'propia':
        return own
    if effective == 'trappi':
        return courier.store_id is None
    return True


def collects_cash(order: Order) -> bool:
    """El cadete va a cobrar al entregar (no esta pagado y no es online)."""
    return not payments.is_paid(order) and order.payment_method not in payments.ONLINE


def cash_keeps(db: Session, order: Order, courier: Courier) -> Decimal:
    """El efectivo que le queda en la mano al entregar: el total menos lo que le paga al local al retirar (si es de la flota)."""
    if not collects_cash(order):
        return Decimal('0')
    return Decimal(order.total or 0) - ((finance.store_cash_amount(db, order) or 0) if courier.store_id is None else 0)


def eligible(db: Session, order: Order, courier: Courier, in_flight: Decimal = Decimal('0')) -> tuple[bool, str]:
    """allowed() + limite de efectivo / pedidos online del cadete de la flota.
    in_flight: el efectivo de los pedidos que ya lleva en este viaje (todavia no figura en su caja)."""
    if not allowed(order, courier):
        return False, 'Con el plan de este local ese pedido lo lleva ' + ('un cadete propio.' if order.logistics == 'propia' else 'la flota de Trappi.')
    if collects_cash(order):
        keeps = cash_keeps(db, order, courier)
        if not finance.can_take_cash(db, courier, keeps + in_flight):
            return False, f'{courier.name} llegó a su límite de efectivo (o no toma pedidos en efectivo).'
    elif not finance.can_take_online(db, courier):
        return False, f'{courier.name} no está tomando pedidos pagados online.'
    return True, ''


def active_trips(db: Session, courier: Courier) -> list[Order]:
    """Los pedidos que lleva ahora, en el orden de trabajo: primero los que falta retirar y despues
    las entregas, cada grupo en el orden en que los acepto."""
    rows = db.scalars(select(Order).options(joinedload(Order.store), joinedload(Order.customer)).where(
        Order.courier_id == courier.id, Order.status.in_(ACTIVE_TRIP_STATUSES)).order_by(Order.courier_assigned_at, Order.id)).all()
    return [o for o in rows if o.status != OrderStatus.EN_CAMINO] + [o for o in rows if o.status == OrderStatus.EN_CAMINO]


def batch_rules(db: Session, order: Order, courier: Courier) -> tuple[bool, int, float]:
    """(prendido, maximo de pedidos, km entre entregas). Los repartidores propios del local siguen lo que
    eligio el local; la flota de Trappi, el panel general."""
    if courier.store_id is not None and courier.store_id == order.store_id:
        s = order.store
        return bool(s.own_batch), max(2, min(3, s.own_batch_max or 2)), max(0.2, min(10.0, s.own_batch_km or 1.5))
    cfg = platform.for_city(db, cities.of_order(order))
    return bool(cfg['dispatch_batch']), cfg['dispatch_batch_max'], cfg['dispatch_batch_km']


def batchable(db: Session, order: Order, courier: Courier, trips: list[Order]) -> bool:
    """Se le puede sumar este pedido al viaje que ya tiene: mismo local, todavia no retiro nada,
    no llego al maximo y la entrega queda cerca de alguna de las suyas."""
    on, most, km = batch_rules(db, order, courier)
    if not trips or not on or len(trips) >= most:
        return False
    if any(t.store_id != order.store_id or t.status == OrderStatus.EN_CAMINO or t.id == order.id for t in trips):
        return False
    if order.lat is None or order.lng is None:
        return False
    near = [distance_km(order.lat, order.lng, t.lat, t.lng) for t in trips if t.lat is not None and t.lng is not None]
    if not near or min(near) > km:
        return False
    in_flight = sum((cash_keeps(db, t, courier) for t in trips), Decimal('0'))
    return eligible(db, order, courier, in_flight)[0]


def batch_pool(db: Session, now: datetime | None = None) -> dict[int, tuple[Courier, list[Order]]]:
    """Repartidores conectados que ya tienen un viaje sin retirar (para sumarles otro pedido)."""
    now = now or datetime.utcnow()
    busy = busy_courier_ids(db)
    if not busy:
        return {}
    rows = db.scalars(select(Courier).where(Courier.id.in_(busy), Courier.active.is_(True), Courier.online.is_(True),
                                            Courier.location_at >= now - location_fresh(db)))
    out = {}
    for c in rows:
        trips = active_trips(db, c)
        if trips and all(t.status != OrderStatus.EN_CAMINO for t in trips):
            out[c.id] = (c, trips)
    return out


def candidates(db: Session, order: Order, pool: list[Courier], now: datetime | None = None,
               batch: dict[int, tuple[Courier, list[Order]]] | None = None) -> list[Courier]:
    """pool: los libres. batch: los que ya van a retirar (solo si se les puede sumar este pedido)."""
    # no se le vuelve a ofrecer a quien lo rechazo o lo libero; a quien se le vencio, recien despues de un rato
    now = now or datetime.utcnow()
    cfg = platform.for_city(db, cities.of_order(order))
    reoffer, radius = timedelta(minutes=cfg['dispatch_reoffer_minutes']), cfg['dispatch_radius_km']
    tried = set(db.scalars(select(DeliveryOffer.courier_id).where(DeliveryOffer.order_id == order.id, (DeliveryOffer.status == 'rejected') | (
        DeliveryOffer.status.in_(('expired', 'pending')) & (DeliveryOffer.created_at > now - reoffer)))))
    out = []
    for c in pool:
        if c.id in tried or not eligible(db, order, c)[0]:
            continue
        d = courier_distance(c, order)
        if d is not None and d > radius:
            continue
        out.append((0 if c.store_id == order.store_id else 1, d if d is not None else 999, c))
    for c, trips in (batch or {}).values():
        if c.id in tried or not batchable(db, order, c, trips):
            continue
        d = courier_distance(c, order)
        out.append((0 if c.store_id == order.store_id else 1, d if d is not None else 999, c))
    return [c for *_, c in sorted(out, key=lambda x: (x[0], x[1]))]


def pending_offer(db: Session, order_id: int) -> DeliveryOffer | None:
    return db.scalar(select(DeliveryOffer).where(DeliveryOffer.order_id == order_id, DeliveryOffer.status == 'pending'))


def tick(db: Session, now: datetime | None = None) -> int:
    """Vence ofertas viejas y crea las siguientes. Devuelve cuantas ofertas nuevas creo. Hace commit."""
    now = now or datetime.utcnow()
    with _lock:
        for offer in db.scalars(select(DeliveryOffer).options(joinedload(DeliveryOffer.order)).where(DeliveryOffer.status == 'pending')):
            if offer.expires_at <= now:
                offer.status = 'expired'
            elif not needs_courier(offer.order):  # lo cancelaron o lo asignaron a mano
                offer.status = 'cancelled'
        db.flush()
        cfg = platform.get_all(db)
        seconds = cfg['dispatch_offer_seconds']
        auto = cfg['dispatch_auto'] and cfg['app_repartidor_enabled']  # sin ofertas automaticas los locales asignan a mano
        orders = [] if not auto else [o for o in db.scalars(select(Order).options(joinedload(Order.store)).where(
            Order.delivery_method == 'delivery', Order.status.in_(DISPATCH_STATUSES), Order.courier_id.is_(None)).order_by(Order.created_at)).all()
            if not payments.awaiting_online(o) and not waiting_schedule(o, now)]
        created = 0
        notify = []
        if orders:
            pool = available(db, now)
            batch = batch_pool(db, now) if any(o.store.own_batch or platform.for_city(db, cities.of_order(o))['dispatch_batch'] for o in orders) else {}
            offered_now = {o.courier_id for o in db.scalars(select(DeliveryOffer).where(DeliveryOffer.status == 'pending'))}
            for order in orders:
                if pending_offer(db, order.id):
                    continue
                free = [c for c in pool if c.id not in offered_now]
                extra = {k: v for k, v in batch.items() if k not in offered_now}
                for courier in candidates(db, order, free, now, extra):
                    surge = demand.surge_for(db, order, courier, now)  # queda fijo en la oferta: lo que ve es lo que cobra
                    db.add(DeliveryOffer(order_id=order.id, courier_id=courier.id, created_at=now, expires_at=now + timedelta(seconds=seconds), surge=surge))
                    offered_now.add(courier.id)
                    notify.append((courier, order, surge))
                    created += 1
                    break
        db.commit()
    for courier, order, surge in notify:
        push.notify_offer(courier, order, seconds, payout_for(platform.for_city(db, cities.of_order(order)), order, surge)[0])
    return created


def offer_for(db: Session, courier: Courier, now: datetime | None = None) -> DeliveryOffer | None:
    now = now or datetime.utcnow()
    return db.scalar(select(DeliveryOffer).options(joinedload(DeliveryOffer.order).joinedload(Order.store)).where(
        DeliveryOffer.courier_id == courier.id, DeliveryOffer.status == 'pending', DeliveryOffer.expires_at > now))


def current_trip(db: Session, courier: Courier) -> Order | None:
    """El pedido que tiene que hacer ahora (con varios: el proximo a retirar o, si ya retiro todos, a entregar)."""
    trips = active_trips(db, courier)
    return trips[0] if trips else None


def payout_for(cfg: dict, order: Order, multiplier=None):
    """(pago, detalle) del repartidor con la regla de hoy, sobre el envio real y los km por ruta del pedido."""
    fee = order.delivery_fee if order.delivery_fee is not None else order.shipping
    return logistics.courier_payout(cfg, fee, order.route_km, multiplier=multiplier)


def pay_for(db: Session, order: Order, multiplier=None):
    """Lo que gana el repartidor por este pedido con la regla actual (se fija al asignarlo)."""
    return payout_for(platform.for_city(db, cities.of_order(order)), order, multiplier)[0]


def _assign(db: Session, order: Order, courier: Courier, now: datetime, multiplier=None) -> None:
    from .observability import order_log
    order_log(order.id, 'cadete asignado', courier_id=courier.id, fleet=courier.store_id is None)
    import json
    pay, detail = payout_for(platform.for_city(db, cities.of_order(order)), order, multiplier)
    order.courier_id, order.courier_assigned_at, order.courier_pay = courier.id, now, pay
    order.courier_pay_breakdown = json.dumps(detail, ensure_ascii=False)
    order.courier_start_lat, order.courier_start_lng = courier.lat, courier.lng
    order.courier = courier
    plans.settle(order)  # quien reparte define a quien va el envio
    for other in db.scalars(select(DeliveryOffer).where(DeliveryOffer.order_id == order.id, DeliveryOffer.status == 'pending')):
        other.status = 'cancelled'


def accept(db: Session, courier: Courier, offer_id: int, now: datetime | None = None) -> Order:
    now = now or datetime.utcnow()
    with _lock:
        offer = db.get(DeliveryOffer, offer_id)
        if not offer or offer.courier_id != courier.id or offer.status != 'pending' or offer.expires_at <= now:
            raise DispatchError('Esta oferta ya no está disponible.')
        order = db.get(Order, offer.order_id)
        if not needs_courier(order):
            offer.status = 'cancelled'; db.commit()
            raise DispatchError('Este pedido ya no necesita repartidor.')
        trips = active_trips(db, courier)
        if trips and not batchable(db, order, courier, trips):
            raise DispatchError('Primero terminá el viaje que tenés en curso.')
        offer.status = 'accepted'
        _assign(db, order, courier, now, offer.surge)
        db.commit()
        return order


def reject(db: Session, courier: Courier, offer_id: int) -> None:
    offer = db.get(DeliveryOffer, offer_id)
    if offer and offer.courier_id == courier.id and offer.status == 'pending':
        offer.status = 'rejected'
        db.commit()


def assign_manual(db: Session, order: Order, courier: Courier, now: datetime | None = None) -> None:
    """El local elige el repartidor. No hace commit."""
    if order.delivery_method != 'delivery' or order.status not in ACTIVE_TRIP_STATUSES:
        raise DispatchError('Este pedido no se puede asignar.')
    if not courier.active or (courier.store_id is not None and courier.store_id != order.store_id):
        raise DispatchError('Ese repartidor no puede llevar pedidos de este local.')
    if payments.awaiting_online(order):
        raise DispatchError('El pedido todavía no tiene el pago online aprobado.')
    ok, why = eligible(db, order, courier)
    if not ok:
        raise DispatchError(why)
    if courier.id in busy_courier_ids(db) and order.courier_id != courier.id:
        raise DispatchError(f'{courier.name} ya está haciendo otro viaje.')
    now = now or datetime.utcnow()
    _assign(db, order, courier, now, demand.surge_for(db, order, courier, now))


def unassign(db: Session, order: Order, by_courier: bool = False, now: datetime | None = None) -> None:
    """Saca al repartidor (lo libera el local o el repartidor no puede). Vuelve a ofrecerse. No hace commit."""
    if order.status == OrderStatus.EN_CAMINO:
        raise DispatchError('El pedido ya salió con el repartidor.')
    now = now or datetime.utcnow()
    from .observability import order_log
    order_log(order.id, 'cadete liberado', logging.WARNING, courier_id=order.courier_id, by_courier=by_courier)
    if by_courier and order.courier_id:  # a el no se le vuelve a ofrecer este pedido
        db.add(DeliveryOffer(order_id=order.id, courier_id=order.courier_id, status='rejected', created_at=now, expires_at=now))
    order.courier_id = order.courier_assigned_at = order.courier_pay = None
    order.courier = None
    plans.settle(order)


def pickup_code_required(db: Session, order: Order, courier: Courier) -> bool:
    """El cadete de la flota tiene que cargar el codigo de retiro que le dicta el local (anti robo)."""
    return courier.store_id is None and pickup_code_on(db, order)


def pickup(db: Session, courier: Courier, order: Order, code: str = '') -> None:
    """El repartidor retiró el pedido del local: pasa a "En camino". No hace commit.
    En Trappi Delivery, el cadete de la flota confirma con el codigo de retiro que le pasa el local
    (lo tiene en la comanda): sin el codigo correcto no puede marcarlo retirado."""
    if order.courier_id != courier.id or order.status not in DISPATCH_STATUSES:
        raise DispatchError('Este pedido no está para retirar.')
    if pickup_code_required(db, order, courier):
        given = ''.join(ch for ch in (code or '') if ch.isdigit())
        if not given:
            raise DispatchError('Pedile al local el código de retiro (lo tiene en la comanda).')
        if not secrets.compare_digest(given, order.pickup_code or ''):
            raise DispatchError('El código de retiro no coincide. Pedíselo de nuevo al local.')
    order.status = OrderStatus.EN_CAMINO
    record(order, OrderStatus.EN_CAMINO)
    finance.on_pickup(db, order, courier)  # si es efectivo y de la flota: le pago al local


FAIL_REASONS = {
    'no_answer': 'El cliente no atiende',
    'wrong_address': 'La dirección no existe o está mal',
    'rejected': 'El cliente rechazó el pedido',
    'other': 'Otro problema',
}


def report_failed(db: Session, courier: Courier, order: Order, reason: str, note: str = '', now: datetime | None = None) -> None:
    """El cadete no pudo entregar: queda avisado en la comanda para que el local (o Trappi) lo cancele.
    El pedido sigue siendo suyo: si el cliente aparece, lo puede entregar igual. No hace commit."""
    from .observability import order_log
    order_log(order.id, 'no se pudo entregar', logging.WARNING, courier_id=courier.id, reason=reason)
    if order.courier_id != courier.id or order.status != OrderStatus.EN_CAMINO:
        raise DispatchError('Solo se puede reportar un pedido que llevás en camino.')
    if not plans.fleet_security(order):
        raise DispatchError('Si no pudiste entregar, avisale al local.')
    if reason not in FAIL_REASONS:
        raise DispatchError('Elegí qué pasó.')
    text = FAIL_REASONS[reason] + (f': {note.strip()}' if note.strip() else '')
    order.delivery_failed_at, order.delivery_fail_reason = now or datetime.utcnow(), text[:160]


def cancel_after_pickup(db: Session, order: Order, resolution: str | None, user=None, ip=None) -> None:
    """Movimientos de plata al cancelar un pedido ya retirado por la flota (llamar antes de pasarlo a cancelado). No hace commit."""
    if order.status == OrderStatus.EN_CAMINO and order.courier is not None:
        finance.on_cancelled_after_pickup(db, order, order.courier, resolution, user=user, ip=ip)


def pickup_code_on(db: Session, order: Order) -> bool:
    """Se usa el codigo de retiro (sale en la comanda y en la app del cadete asignado)."""
    return bool(order.pickup_code) and plans.fleet_security(order) and platform.for_city(db, cities.of_order(order))['pickup_code_enabled']


def pickup_info(order: Order) -> dict | None:
    """Lo que el local tiene que ver en la comanda y el ticket de un delivery: codigo de retiro y,
    si lo retira la flota y se cobra en efectivo, cuanto le paga el cadete. None si no es delivery."""
    from sqlalchemy.orm import object_session
    db = object_session(order)
    if db is None or not plans.fleet_security(order):
        return None  # solo Trappi Delivery: en Trappi Comercio entrega el local con sus cadetes
    fleet = fleet_may_pickup(order)
    pay = order.pickup_paid if order.pickup_paid is not None else (finance.store_cash_amount(db, order) if fleet else None)
    return {'code': order.pickup_code if pickup_code_on(db, order) else None, 'fleet': fleet, 'pay_store': pay,
            'paid_store': order.pickup_paid is not None, 'courier': order.courier.name if order.courier else None}


def fleet_may_pickup(order: Order) -> bool:
    """Lo puede retirar un cadete de Trappi (para avisarle al local en la comanda y el ticket)."""
    if order.delivery_method != 'delivery':
        return False
    if order.courier is not None:
        return order.courier.store_id is None
    return order.delivery_mode == 'trappi' or order.logistics in ('trappi', 'mixta')


def pin_required(db: Session, order: Order) -> bool:
    return bool(order.delivery_pin) and platform.get_all(db)['delivery_pin_required']


def deliver(db: Session, courier: Courier, order: Order, pin: str = '', now: datetime | None = None) -> None:
    """Entrega al cliente: con el PIN que le dicta (si se pide). Si no estaba pagado, lo cobro el repartidor."""
    if order.courier_id != courier.id or order.status != OrderStatus.EN_CAMINO:
        raise DispatchError('Primero marcá que retiraste el pedido.')
    if pin_required(db, order) and not payments.pin_matches(order, pin):
        raise DispatchError('El PIN no coincide. Pedíselo de nuevo al cliente (lo ve en su pedido).' if pin.strip() else 'Pedile al cliente el PIN de entrega.')
    payments.mark_paid(order, 'repartidor', now)
    order.delivery_failed_at = order.delivery_fail_reason = None  # al final el cliente aparecio
    order.status = OrderStatus.ENTREGADO
    record(order, OrderStatus.ENTREGADO)
    finish_trip(db, order)


def finish_trip(db: Session, order: Order) -> None:
    """Al entregar: recorrido operativo (cadete -> local -> cliente), costo operativo y movimientos de plata."""
    if order.delivery_method == 'delivery' and order.courier is not None and plans.fleet_delivers(order):
        cfg = platform.for_city(db, cities.of_order(order))
        operational = order.route_km
        from .errands import origin
        store = origin(order)
        if order.courier_start_lat is not None and store.lat is not None:
            to_store = routing.service.route((order.courier_start_lat, order.courier_start_lng), (store.lat, store.lng),
                                             fallback='estimate', detour=cfg['routing_detour_factor'])
            operational = round((to_store.km if to_store else 0) + (order.route_km or 0), 3)
        order.operational_km = operational
        order.operating_cost = logistics.operating_cost(cfg, operational)
        plans.settle(order)
    finance.on_delivered(db, order)


def cash_collected(db: Session, courier: Courier, since: datetime) -> Decimal:
    """Efectivo que cobro el repartidor al entregar (lo tiene que rendir al local)."""
    total = db.scalar(select(func.coalesce(func.sum(Order.total), 0)).where(
        Order.courier_id == courier.id, Order.status == OrderStatus.ENTREGADO, Order.paid_by == 'repartidor', Order.paid_at >= since))
    return Decimal(total or 0)


def earnings(db: Session, courier: Courier, since: datetime) -> tuple[Decimal, int]:
    """Lo que gano el repartidor (lo fijado al asignarle cada pedido entregado) desde una fecha."""
    total, count = db.execute(select(func.coalesce(func.sum(func.coalesce(Order.courier_pay, Order.shipping)), 0), func.count(Order.id))
                              .join(OrderEvent, (OrderEvent.order_id == Order.id) & (OrderEvent.status == OrderStatus.ENTREGADO.value))
                              .where(Order.courier_id == courier.id, Order.status == OrderStatus.ENTREGADO, OrderEvent.created_at >= since)).one()
    return Decimal(total or 0), int(count or 0)
