"""API de la app del repartidor (/api/courier/v1).

El repartidor entra con su telefono y un PIN. La app, mientras esta conectado, manda cada pocos
segundos un "pulso" con su ubicacion y recibe la oferta que tenga para aceptar o el viaje en curso.
"""
import json
from datetime import datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, Header, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..config import settings
from ..db import get_db
from ..models import CashRemittance, Courier, CourierSettlement, Order, OrderEvent, OrderStatus, Ride
from ..services import cities, courier_style, delivery_safety, demand, dispatch, errands, finance, payments, plans, platform, push, rides, routing
from ..services.auth import verify_password
from ..services.geo import distance_km
from ..services.ratelimit import PersistentRateLimiter, client_ip
from ..services.store_hours import local_day_start_utc, to_local

router = APIRouter()
_signer = URLSafeTimedSerializer(settings.secret_key, salt='trappi-courier')
TOKEN_DAYS = 60
login_limiter = PersistentRateLimiter('courier-login', limit=8, window_seconds=600)
route_limiter = PersistentRateLimiter('courier-route', limit=60, window_seconds=600)
chat_limiter = PersistentRateLimiter('courier-chat', limit=40, window_seconds=300)
assistant_limiter = PersistentRateLimiter('courier-assistant', limit=30, window_seconds=300)  # cada pedido de ruta consulta al servidor de rutas
pin_limiter = PersistentRateLimiter('courier-pin', limit=payments.PIN_ATTEMPTS, window_seconds=600)  # por pedido: que no se pueda adivinar el PIN


def digits(phone: str) -> str:
    return ''.join(ch for ch in (phone or '') if ch.isdigit())


def wa_link(phone: str | None) -> str | None:
    d = digits(phone or '')
    return f'https://wa.me/{d}' if d else None


def courier_token(c: Courier) -> str:
    return _signer.dumps({'id': c.id, 'v': c.token_version})


class AuthError(Exception):
    pass


class AppDisabled(Exception):
    def __init__(self, message: str):
        self.message = message


def current_courier(authorization: str = Header(''), x_trappi_chat: str = Header(''), db: Session = Depends(get_db)) -> Courier:
    cfg = platform.get_all(db)
    if not cfg['app_repartidor_enabled']:
        raise AppDisabled(platform.app_status(cfg, 'repartidor')['message'])
    token = authorization.removeprefix('Bearer ').strip()
    try:
        data = _signer.loads(token, max_age=TOKEN_DAYS * 86400)
    except (BadSignature, SignatureExpired):
        raise AuthError()
    c = db.get(Courier, int(data.get('id', 0)))
    if not c or not c.active or c.token_version != data.get('v'):
        raise AuthError()
    if x_trappi_chat == '1':
        delivery_safety.mark_chat_app(c.id)  # esta app lee el chat del pedido
    return c


def num(v) -> float:
    return float(v or 0)


def courier_json(c: Courier, db: Session | None = None) -> dict:
    data = {'id': c.id, 'name': c.name, 'phone': c.phone, 'vehicle': c.vehicle, 'online': c.online,
            'fleet': 'empresa' if c.ride_company_id else ('local' if c.store_id else 'trappi'), 'store': c.store.name if c.store else None,
            'style': courier_style.public(c)}
    if c.ride_company_id:
        # conductor de una empresa de viajes (Trappi Viajes): solo viajes de su empresa, sin caja de Trappi
        data.update(company=c.ride_company.name if c.ride_company else None, plate=c.plate, car_model=c.car_model,
                    rating=num(c.rating_avg) if c.rating_avg else None)
        return data
    if db is not None and c.store_id is None:
        box = finance.courier_box(db, c)
        data['cash'] = {'pending': num(box['pending']), 'limit': num(box['limit']), 'available': num(box['available']), 'blocked': box['blocked'],
                        'online_enabled': c.online_orders_enabled}
    return data


def payout_json(detail, total) -> dict:
    """Detalle de lo que gana el repartidor (base, km, bonos...). detail: dict o el JSON guardado en el pedido."""
    import json
    if isinstance(detail, dict):
        d = detail
    else:
        try:
            d = json.loads(detail or '{}')
        except ValueError:
            d = {}
    lines = []
    if d.get('mode') == 'formula':
        for key, label in (('base', 'Base'), ('per_km', 'Por km'), ('delivery', 'Por entrega')):
            if float(d.get(key) or 0):
                lines.append({'label': label, 'amount': float(d[key])})
        for key, value in (d.get('bonuses') or {}).items():
            lines.append({'label': {'nocturno': 'Bono nocturno', 'alta_demanda': 'Bono alta demanda'}.get(key, key), 'amount': float(value)})
        for key, value in (d.get('extras') or {}).items():
            lines.append({'label': {'viaje_largo': 'Adicional viaje largo'}.get(key, key), 'amount': float(value)})
    if d.get('mode') != 'formula' and d.get('before_surge'):
        lines.append({'label': 'Viaje', 'amount': float(d['before_surge'])})
    if float(d.get('surge') or 0):
        lines.append({'label': f"Multiplicador {demand.mult_text(Decimal(str(d['multiplier'])))} (alta demanda)", 'amount': float(d['surge'])})
    return {'total': num(total), 'lines': lines, 'distance_km': d.get('distance_km'),
            'multiplier': float(d['multiplier']) if d.get('multiplier') else None}


def point(lat, lng) -> dict | None:
    return {'lat': lat, 'lng': lng} if lat is not None and lng is not None else None


def km_between(a: dict | None, b: dict | None) -> float | None:
    return round(distance_km(a['lat'], a['lng'], b['lat'], b['lng']), 1) if a and b else None


def offer_json(db: Session, offer, courier: Courier, trips: list | None = None) -> dict:
    o = offer.order
    trips = trips or []
    src = errands.origin(o)  # el local, o donde se retira el mandado
    store_at, drop_at, me = point(src.lat, src.lng), point(o.lat, o.lng), point(courier.lat, courier.lng)
    return {
        'id': offer.id, 'order_id': o.id,
        'expires_in': max(0, int((offer.expires_at - datetime.utcnow()).total_seconds())),
        'seconds': dispatch.offer_seconds(db),
        'earnings': num(dispatch.pay_for(db, o, offer.surge)),
        'multiplier_text': demand.mult_text(offer.surge) if offer.surge and offer.surge > 1 else None,
        'store': {'name': src.name, 'address': src.address, **(store_at or {})},
        'errand': errands.for_courier(o),
        'dropoff': {'address': o.address, **(drop_at or {})},
        'to_store_km': km_between(me, store_at),
        'trip_km': o.distance_km if o.distance_km is not None else km_between(store_at, drop_at),
        'items': sum(it.quantity for it in o.items),
        'own_store': courier.store_id == o.store_id,
        'paid_online': o.payment_method in payments.ONLINE,
        'collect': 0 if (payments.is_paid(o) or o.payment_method in payments.ONLINE) else num(o.total),
        'pay_store': store_payment(db, o, courier),
        'discounts': num((o.points_discount or 0) + (o.voucher_discount or 0)),
        'payout': payout_json(*reversed(dispatch.payout_for(platform.for_city(db, cities.of_order(o)), o, offer.surge))),
        # se suma a un viaje que ya tiene (varios pedidos a la vez): retira todo junto en el mismo local
        'batch': bool(trips), 'batch_count': len(trips) + 1 if trips else None,
    }


def store_payment(db: Session, o: Order, courier: Courier) -> float:
    """Efectivo que este cadete le paga al local al retirar (solo la flota, en pedidos que se cobran en efectivo)."""
    if courier.store_id is not None:
        return 0
    if o.pickup_paid is not None:
        return num(o.pickup_paid)
    return num(finance.store_cash_amount(db, o) or 0)


def payment_json(o: Order) -> dict:
    change = payments.change_for(o)
    return {'method': o.payment_method, 'label': payments.method_label(o), 'paid': payments.is_paid(o),
            'cash_with': num(o.cash_with) if o.cash_with else None, 'change': num(change) if change else None,
            # eligio transferencia pero el local todavia no la confirmo: hay que cobrarle o esperar la confirmacion
            'transfer_pending': o.payment_method == 'transferencia' and not payments.is_paid(o)}


def photo_url(o: Order):
    return lambda pid: f'/api/courier/v1/photos/{o.id}/{pid}'


def safety_json(db: Session, o: Order) -> dict:
    """Llegada a la puerta, espera y fotos (solo en camino)."""
    cfg = delivery_safety.cfg_for(db, o)
    return {'arrived': o.courier_arrived_at is not None, 'wait_left': delivery_safety.wait_left(db, o), 'wait_minutes': cfg['noshow_wait_minutes'],
            'radius_m': cfg['arrive_radius_m'], 'photo_required': cfg['delivery_photo_required'],
            'photo': photo_url(o)(o.proof_photo_id) if o.proof_photo_id else None}


def trip_json(db: Session, o: Order, courier: Courier) -> dict:
    s, cu = errands.origin(o), o.customer
    picked = o.status == OrderStatus.EN_CAMINO
    return {
        'order_id': o.id, 'status': o.status.value, 'stage': 'dropoff' if picked else 'pickup',
        'ready': o.status == OrderStatus.LISTO, 'earnings': num(o.courier_pay if o.courier_pay is not None else o.shipping), 'total': num(o.total),
        'collect': num(payments.to_collect(o)),  # 0 si ya esta pagado
        # puntos Trappi y descuentos de Trappi que usó el cliente: ya están restados de lo que se cobra y de lo que se le paga al local
        'discounts': num((o.points_discount or 0) + (o.voucher_discount or 0)),
        'payment': payment_json(o),
        'pin_required': dispatch.pin_required(db, o),
        # codigo de retiro: lo tiene el local en la comanda; se lo dicta al cadete, que lo carga para confirmar el retiro
        'pickup_code_required': (not picked) and dispatch.pickup_code_required(db, o, courier),
        # reporto que no pudo entregar: vuelve al local con el pedido (y el local le devuelve lo que pago)
        'failed': o.delivery_fail_reason if o.delivery_failed_at else None,
        'fail_reasons': [{'code': k, 'label': v} for k, v in dispatch.FAIL_REASONS.items()] if (picked and plans.fleet_security(o)) else [],
        'safety': safety_json(db, o) if picked else None,
        'chat': delivery_safety.chat_open(db, o)[1],
        # ultimo mensaje que le mandaron (cliente / local): la app marca "mensaje nuevo"
        'chat_last': delivery_safety.last_incoming(db, o),
        'chat_preview': delivery_safety.last_message_preview(db, o) if delivery_safety.chat_open(db, o)[0] else None,
        'pay_store': store_payment(db, o, courier),
        'payout': payout_json(o.courier_pay_breakdown, o.courier_pay if o.courier_pay is not None else o.shipping),
        'route_km': o.route_km, 'zone': o.zone_name,
        'store': {'name': s.name, 'address': s.address, 'phone': s.phone, 'whatsapp': wa_link(s.whatsapp or s.phone or ''), **(point(s.lat, s.lng) or {})},
        'errand': errands.for_courier(o),
        'customer': {'name': ' '.join(x for x in [cu.first_name if cu else '', cu.last_name if cu else ''] if x).strip() or 'Cliente',
                     'phone': cu.phone if cu else None, 'whatsapp': wa_link(cu.phone) if cu and cu.phone else None,
                     'address': o.address, 'reference': o.reference, **(point(o.lat, o.lng) or {})},
        'items': [{'quantity': it.quantity, 'name': it.product_name, 'modifiers_text': it.modifiers_text} for it in o.items],
        'notes': o.notes,
        'trip_km': o.distance_km,
    }


def earnings_json(db: Session, c: Courier) -> dict:
    today, trips_today = dispatch.earnings(db, c, local_day_start_utc(0))
    week, trips_week = dispatch.earnings(db, c, local_day_start_utc(6))
    return {'today': num(today), 'trips_today': trips_today, 'week': num(week), 'trips_week': trips_week,
            'cash_today': num(dispatch.cash_collected(db, c, local_day_start_utc(0)))}


def stop_json(o: Order) -> dict:
    """Una parada del viaje (para la lista cuando lleva varios pedidos)."""
    cu = o.customer
    return {'order_id': o.id, 'stage': 'dropoff' if o.status == OrderStatus.EN_CAMINO else 'pickup',
            'customer': (cu.first_name if cu and cu.first_name else 'Cliente'), 'address': o.address,
            'collect': num(payments.to_collect(o)), 'earnings': num(o.courier_pay if o.courier_pay is not None else o.shipping)}


def ride_point(address, lat, lng, note=None) -> dict:
    return {'address': address, 'note': note, 'lat': lat, 'lng': lng}


def ride_offer_json(db: Session, offer, c: Courier) -> dict:
    r = offer.ride
    me = point(c.lat, c.lng)
    pickup = point(r.origin_lat, r.origin_lng)
    return {'id': offer.id, 'ride_id': r.id, 'expires_in': max(0, int((offer.expires_at - datetime.utcnow()).total_seconds())),
            'seconds': platform.get(db, 'rides_offer_seconds'), 'price': num(r.price), 'vehicle': r.vehicle, 'night': r.night,
            'company': r.company.name, 'payment': 'efectivo',
            'pickup': ride_point(r.origin_address, r.origin_lat, r.origin_lng, r.origin_note),
            'dropoff': ride_point(r.dest_address, r.dest_lat, r.dest_lng),
            'to_pickup_km': km_between(me, pickup), 'trip_km': r.km, 'trip_minutes': r.minutes}


def ride_json(db: Session, r: Ride) -> dict:
    """El viaje en curso del conductor. El telefono del pasajero solo se ve mientras el viaje esta activo."""
    free = platform.get(db, 'rides_wait_free_minutes')
    waited = int((datetime.utcnow() - r.arrived_at).total_seconds()) if r.arrived_at and r.status == 'en_puerta' else None
    return {'id': r.id, 'status': r.status, 'label': rides.STATUS_LABEL[r.status], 'vehicle': r.vehicle,
            'price': num(r.price), 'collect': num(r.price), 'payment': 'efectivo', 'night': r.night,
            'passenger': {'name': r.passenger_name or 'Pasajero', 'phone': r.passenger_phone, 'whatsapp': wa_link(r.passenger_phone)},
            'pickup': ride_point(r.origin_address, r.origin_lat, r.origin_lng, r.origin_note),
            'dropoff': ride_point(r.dest_address, r.dest_lat, r.dest_lng),
            'trip_km': r.km, 'trip_minutes': r.minutes,
            'waited_seconds': waited, 'wait_free_minutes': free,
            'per_wait_min': num(json.loads(r.tariff_snapshot or '{}').get('per_wait_min')),
            'company': {'name': r.company.name, 'phone': r.company.phone, 'whatsapp': wa_link(r.company.phone)},
            'cancel_reasons': [{'code': k, 'label': v} for k, v in rides.DRIVER_CANCEL_REASONS.items()] if r.status in ('asignado', 'en_puerta') else []}


def ride_earnings_json(db: Session, c: Courier) -> dict:
    def total(since):
        row = db.execute(select(func.coalesce(func.sum(Ride.final_price), 0), func.count(Ride.id)).where(
            Ride.courier_id == c.id, Ride.status == 'finalizado', Ride.finished_at >= since)).one()
        return Decimal(row[0] or 0), row[1]
    today, n_today = total(local_day_start_utc(0))
    week, n_week = total(local_day_start_utc(6))
    return {'today': num(today), 'trips_today': n_today, 'week': num(week), 'trips_week': n_week, 'cash_today': num(today)}


def ride_state_json(db: Session, c: Courier) -> dict:
    ride = rides.current_for(db, c)
    offer = None if ride else rides.offer_for(db, c)
    return {'mode': 'rides', 'courier': courier_json(c, db), 'trip': None, 'trips': [], 'offer': None, 'demand': None,
            'ride': ride_json(db, ride) if ride else None, 'ride_offer': ride_offer_json(db, offer, c) if offer else None,
            'earnings': ride_earnings_json(db, c)}


def state_json(db: Session, c: Courier) -> dict:
    if c.ride_company_id:
        return ride_state_json(db, c)
    trips = dispatch.active_trips(db, c)
    trip = trips[0] if trips else None
    # con un viaje solo le llega una oferta si es para sumar otro pedido al mismo viaje
    offer = dispatch.offer_for(db, c)
    return {'courier': courier_json(c, db), 'trip': trip_json(db, trip, c) if trip else None,
            'trips': [stop_json(o) for o in trips] if len(trips) > 1 else [],
            'offer': offer_json(db, offer, c, trips) if offer else None, 'earnings': earnings_json(db, c),
            'demand': demand.for_courier(db, c, busy=bool(trip or offer)) if c.online else None}


def error(message: str, status: int = 400):
    return JSONResponse({'ok': False, 'error': message}, status_code=status)


# ---------- configuracion (la app la consulta al abrir) ----------

@router.get('/config')
def config(db: Session = Depends(get_db)):
    cfg = platform.get_all(db)
    return {'app': platform.app_status(cfg, 'repartidor'), 'map_style': platform.map_style_url(cfg),
            'map_style_night': platform.map_style_night_url(cfg),
            'pulse_seconds': cfg['courier_pulse_seconds'], 'support_whatsapp': cfg['platform_whatsapp'] or None}


# ---------- sesion ----------

class LoginIn(BaseModel):
    phone: str = Field(max_length=40)
    pin: str = Field(max_length=12)


@router.post('/login')
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    cfg = platform.get_all(db)
    if not cfg['app_repartidor_enabled']:
        raise AppDisabled(platform.app_status(cfg, 'repartidor')['message'])
    key = f'{client_ip(request)}|{digits(body.phone)}'
    if login_limiter.blocked(key):
        return error('Demasiados intentos. Esperá unos minutos.', 429)
    c = db.scalar(select(Courier).where(Courier.phone == digits(body.phone)))
    if not c or not c.active or not verify_password(body.pin.strip(), c.pin_hash):
        login_limiter.hit(key)
        return error('Teléfono o PIN incorrectos.', 401)
    login_limiter.reset(key)
    return {'ok': True, 'token': courier_token(c), 'courier': courier_json(c)}


@router.get('/me')
def me(c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    return state_json(db, c)


class PushIn(BaseModel):
    token: str = Field('', max_length=512)
    channel: str = Field('', max_length=30)  # canal de notificaciones de la app (1.5.0+); vacio en las versiones viejas


@router.post('/push')
def register_push(body: PushIn, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    c.push_token = body.token.strip() or None
    c.push_channel = body.channel.strip() if body.channel.strip() in push.OFFER_CHANNELS else None
    db.commit()
    return {'ok': True, 'enabled': push.enabled()}


# ---------- su estilo en el mapa ----------

class StyleIn(BaseModel):
    avatar: str = Field('', max_length=16)
    color: str = Field('', max_length=16)


@router.get('/style')
def style_catalog(c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    return courier_style.catalog(db, c)


@router.post('/style')
def style_choose(body: StyleIn, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    err = courier_style.choose(db, c, body.avatar.strip() or None, body.color.strip() or None)
    if err:
        return error(err)
    db.commit()
    return {'ok': True, **courier_style.catalog(db, c), 'style': courier_style.public(c)}


# ---------- conexion y pulso ----------

class PulseIn(BaseModel):
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    online: bool | None = None


@router.post('/pulse')
def pulse(body: PulseIn, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    """Ubicacion + conectado/desconectado. Devuelve la oferta o el viaje en curso."""
    if body.lat is not None and body.lng is not None:
        c.lat, c.lng, c.location_at = body.lat, body.lng, datetime.utcnow()
    if body.online is not None:
        if not body.online and (rides.current_for(db, c) if c.ride_company_id else dispatch.current_trip(db, c)):
            db.commit()
            return error('Terminá el viaje en curso antes de desconectarte.', 409)
        c.online = body.online
    db.commit()
    if c.ride_company_id and body.lat is not None:
        rides.auto_arrive(db, c)  # sin boton "Llegue": al estar en la puerta se le avisa solo al pasajero
    if c.online:
        rides.tick(db) if c.ride_company_id else dispatch.tick(db)
    return state_json(db, c)


# ---------- ofertas ----------

@router.post('/offers/{offer_id}/accept')
def accept(offer_id: int, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    try:
        dispatch.accept(db, c, offer_id)
    except dispatch.DispatchError as exc:
        return error(str(exc), 409)
    return state_json(db, c)


@router.post('/offers/{offer_id}/reject')
def reject(offer_id: int, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    dispatch.reject(db, c, offer_id)
    dispatch.tick(db)
    return state_json(db, c)


# ---------- viajes (Trappi Viajes: conductores de empresas) ----------

def _ride(db: Session, c: Courier, ride_id: int) -> Ride | None:
    r = db.get(Ride, ride_id)
    return r if r and r.courier_id == c.id else None


def _ride_action(fn):
    try:
        fn()
    except rides.RideError as exc:
        return error(str(exc), 409)
    return None


@router.post('/rides/offers/{offer_id}/accept')
def ride_accept(offer_id: int, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    return _ride_action(lambda: rides.accept(db, c, offer_id)) or state_json(db, c)


@router.post('/rides/offers/{offer_id}/reject')
def ride_reject(offer_id: int, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    rides.reject(db, c, offer_id)
    rides.tick(db, force=True)  # se le ofrece enseguida al siguiente
    return state_json(db, c)


@router.post('/rides/{ride_id}/arrive')
def ride_arrive(ride_id: int, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    return _ride_action(lambda: rides.arrive(db, c, _ride(db, c, ride_id))) or state_json(db, c)


class RidePinIn(BaseModel):
    pin: str = Field('', max_length=8)


@router.post('/rides/{ride_id}/start')
def ride_start(ride_id: int, body: RidePinIn, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    return _ride_action(lambda: rides.start(db, c, _ride(db, c, ride_id), body.pin)) or state_json(db, c)


@router.post('/rides/{ride_id}/finish')
def ride_finish(ride_id: int, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    r = _ride(db, c, ride_id)
    err = _ride_action(lambda: rides.finish(db, c, r))
    if err:
        return err
    return {**state_json(db, c), 'finished': {'ride_id': r.id, 'price': num(r.price), 'wait_charge': num(r.wait_charge), 'total': num(r.final_price)}}


class RideCancelIn(BaseModel):
    reason: str = Field('', max_length=20)


@router.post('/rides/{ride_id}/cancel')
def ride_cancel(ride_id: int, body: RideCancelIn, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    return _ride_action(lambda: rides.cancel_by_driver(db, c, _ride(db, c, ride_id), body.reason)) or state_json(db, c)


# ---------- asistente de voz ----------

class AssistantIn(BaseModel):
    text: str = Field('', max_length=300)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)


@router.post('/assistant')
def assistant(body: AssistantIn, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    """El repartidor habla (la app pasa la voz a texto): se responde en voz alta y, si hace falta, la app hace una acción.
    El asistente solo puede hacer lo que haría el repartidor tocando los botones (ver app/ai/courier_assistant.py)."""
    from ..ai import courier_assistant
    if not body.text.strip():
        return error('No te escuché. Mantené apretado el botón y hablá.', 400)
    if not assistant_limiter.check(f'c{c.id}'):
        return error('Esperá un poquito antes de volver a preguntar.', 429)
    out = courier_assistant.handle(db, c, body.text, body.lat, body.lng)
    return {**out, 'state': state_json(db, c)}


# ---------- ruta e indicaciones ----------

@router.get('/route')
def route(to: str = 'trip', lat: float | None = None, lng: float | None = None, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    """Recorrido por calle y giros hasta el próximo destino: el local o el cliente del viaje en curso,
    o la zona con pedidos esperando que se le sugiere. El destino lo decide el backend, nunca la app."""
    me = (lat, lng) if lat is not None and lng is not None and -90 <= lat <= 90 and -180 <= lng <= 180 else (c.lat, c.lng)
    if me[0] is None or me[1] is None:
        return error('Todavía no tenemos tu ubicación.', 409)
    dest, kind, label = None, None, None
    if to == 'trip' and c.ride_company_id:
        ride = rides.current_for(db, c)
        if ride is None:
            return error('No tenés un viaje en curso.', 404)
        if ride.status == 'en_viaje':
            dest, kind, label = (ride.dest_lat, ride.dest_lng), 'customer', 'Llegaste al destino'
        else:
            dest, kind, label = (ride.origin_lat, ride.origin_lng), 'store', f'Llegaste a buscar a {ride.passenger_name or "el pasajero"}'
    elif to == 'trip':
        trip = dispatch.current_trip(db, c)
        if trip is None:
            return error('No tenés un viaje en curso.', 404)
        if trip.status == OrderStatus.EN_CAMINO:
            dest, kind, label = (trip.lat, trip.lng), 'customer', 'Llegaste a la entrega'
        else:
            src = errands.origin(trip)
            dest, kind, label = (src.lat, src.lng), 'store', f'Llegaste a {src.name}'
    elif to == 'suggestion':
        s = demand.for_courier(db, c, busy=bool(dispatch.current_trip(db, c)))['suggestion']
        if not s:
            return error('Ahora no hay una zona para sugerirte.', 404)
        dest, kind, label = (s['lat'], s['lng']), 'hotspot', 'Llegaste a la zona con pedidos'
    if dest is None or dest[0] is None or dest[1] is None:
        return error('Este destino no tiene ubicación en el mapa: usá la dirección.', 404)
    if not route_limiter.check(f'c{c.id}'):
        return {'kind': kind, 'to': point(*dest), 'directions': None, 'reason': 'rate'}
    d = routing.service.directions(me, dest)
    if d and d['steps']:
        d['steps'][-1]['text'] = label  # "Llegaste a Pizzería X" en vez de solo "Llegaste"
    return {'kind': kind, 'to': point(*dest), 'directions': d}


# ---------- viaje en curso ----------

def _trip(db: Session, c: Courier, order_id: int) -> Order | None:
    o = db.scalar(select(Order).options(joinedload(Order.store), joinedload(Order.customer), selectinload(Order.items), selectinload(Order.events)).where(Order.id == order_id))
    return o if o and o.courier_id == c.id else None


class PickupIn(BaseModel):
    code: str = Field('', max_length=12)


@router.post('/trip/{order_id}/pickup')
def trip_pickup(order_id: int, body: PickupIn | None = None, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    o = _trip(db, c, order_id)
    if not o:
        return error('Ese viaje ya no es tuyo.', 404)
    code = body.code if body else ''
    key = f'pickup:{o.id}'
    if pin_limiter.blocked(key):
        return error('Demasiados códigos incorrectos. Esperá unos minutos o pedile al local que llame a Trappi.', 429)
    try:
        dispatch.pickup(db, c, o, code)
    except dispatch.DispatchError as exc:
        db.rollback()  # nada a medias, y la base queda libre para anotar el intento
        if code.strip():
            pin_limiter.hit(key)
        return error(str(exc), 409)
    db.commit()
    pin_limiter.reset(key)
    push.notify_status(db, o)
    return state_json(db, c)


class DeliverIn(BaseModel):
    pin: str = Field('', max_length=12)


@router.post('/trip/{order_id}/deliver')
def trip_deliver(order_id: int, body: DeliverIn | None = None, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    o = _trip(db, c, order_id)
    if not o:
        return error('Ese viaje ya no es tuyo.', 404)
    pin = body.pin if body else ''
    if delivery_safety.delivery_photo_missing(db, o):
        return error('Antes de marcar la entrega, sacá la foto del pedido entregado.', 409)
    key = f'order:{o.id}'
    if pin_limiter.blocked(key):
        return error('Demasiados PIN incorrectos. Esperá unos minutos o pedile al local que lo marque entregado.', 429)
    try:
        dispatch.deliver(db, c, o, pin)
    except dispatch.DispatchError as exc:
        db.rollback()  # nada a medias, y la base queda libre para anotar el intento
        if pin.strip():
            pin_limiter.hit(key)
        return error(str(exc), 409)
    db.commit()
    pin_limiter.reset(key)
    push.notify_status(db, o)
    dispatch.tick(db)
    collected = num(o.total) if o.paid_by == 'repartidor' else 0
    return {**state_json(db, c), 'delivered': {'order_id': o.id, 'earnings': num(o.courier_pay if o.courier_pay is not None else o.shipping), 'collected': collected}}


class FailIn(BaseModel):
    reason: str = Field(..., max_length=20)
    note: str = Field('', max_length=120)


@router.post('/trip/{order_id}/fail')
def trip_fail(order_id: int, body: FailIn, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    """No pudo entregar (cliente no atiende, direccion mal, rechazo): queda avisado en la comanda del local."""
    o = _trip(db, c, order_id)
    if not o:
        return error('Ese viaje ya no es tuyo.', 404)
    try:
        dispatch.report_failed(db, c, o, body.reason, body.note)
    except dispatch.DispatchError as exc:
        return error(str(exc), 409)
    db.commit()
    return state_json(db, c)


# ---------- llegada, espera en la puerta, fotos y chat ----------

class ArrivedIn(BaseModel):
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)


async def read_photo(photo: UploadFile) -> bytes:
    raw = await photo.read(delivery_safety.MAX_UPLOAD + 1)
    return raw


@router.post('/trip/{order_id}/arrived')
def trip_arrived(order_id: int, body: ArrivedIn, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    """Llegó a la puerta (el GPS tiene que estar cerca de la entrega). Le avisa al cliente y arranca la espera."""
    o = _trip(db, c, order_id)
    if not o:
        return error('Ese viaje ya no es tuyo.', 404)
    first = o.courier_arrived_at is None
    try:
        delivery_safety.arrival(db, c, o, body.lat, body.lng)
    except delivery_safety.SafetyError as exc:
        return error(str(exc), exc.status)
    db.commit()
    if first:
        push.notify_order(db, o, 'Tu repartidor llegó 🛵', f'{c.name.split()[0]} te está esperando en la puerta con tu pedido #{o.id}.', 'llego')
    return state_json(db, c)


@router.post('/trip/{order_id}/noshow')
async def trip_noshow(order_id: int, photo: UploadFile = File(...), c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    """El cliente no apareció después de la espera: con la foto de prueba se cancela el pedido."""
    o = _trip(db, c, order_id)
    if not o:
        return error('Ese viaje ya no es tuyo.', 404)
    raw = await read_photo(photo)
    try:
        result = delivery_safety.no_show(db, c, o, raw)
    except delivery_safety.SafetyError as exc:
        db.rollback()
        return error(str(exc), exc.status)
    db.commit()
    if result == 'cancelled':
        push.notify_order(db, o, 'Pedido cancelado', f'El repartidor te esperó en la puerta y no apareciste. Cancelamos el pedido #{o.id}.', 'no_aparecio')
        dispatch.tick(db)
    else:
        push.notify_order(db, o, 'No pudimos entregarte el pedido', f'El repartidor te esperó en la puerta y no apareciste (pedido #{o.id}).', 'no_aparecio')
    earned = num(o.courier_pay if o.courier_pay is not None else o.shipping) if platform.for_city(db, cities.of_order(o))['failed_delivery_pay_courier'] else 0
    return {**state_json(db, c), 'noshow': {'order_id': o.id, 'result': result, 'earnings': earned}}


@router.post('/trip/{order_id}/photo')
async def trip_photo(order_id: int, photo: UploadFile = File(...), c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    """Foto de la entrega (prueba: el pedido en la puerta o en manos del cliente)."""
    o = _trip(db, c, order_id)
    if not o:
        return error('Ese viaje ya no es tuyo.', 404)
    try:
        delivery_safety.attach_delivery_photo(db, c, o, await read_photo(photo))
    except delivery_safety.SafetyError as exc:
        db.rollback()
        return error(str(exc), exc.status)
    db.commit()
    return state_json(db, c)


@router.get('/trip/{order_id}/chat')
def trip_chat(order_id: int, thread: str = 'cliente', after: int = 0, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    o = _trip(db, c, order_id)
    if not o or thread not in delivery_safety.THREADS:
        return error('Chat no encontrado.', 404)
    can_read, can_write = delivery_safety.chat_open(db, o)
    if not can_read:
        return error('Este chat no está disponible.', 404)
    return {'thread': thread, 'can_write': can_write, 'me': 'courier',
            'messages': [delivery_safety.message_json(m, photo_url(o)) for m in delivery_safety.messages(db, o, thread, after)]}


class ChatIn(BaseModel):
    thread: str = Field('cliente', max_length=10)
    text: str = Field('', max_length=delivery_safety.MAX_TEXT)


def _chat_notify(db: Session, o: Order, thread: str, text: str, c: Courier) -> None:
    if thread == 'cliente':
        push.notify_order(db, o, f'Mensaje de {c.name.split()[0]} (tu repartidor)', text or '📷 Te mandó una foto', 'chat')


@router.post('/trip/{order_id}/chat')
def trip_chat_post(order_id: int, body: ChatIn, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    o = _trip(db, c, order_id)
    if not o:
        return error('Ese viaje ya no es tuyo.', 404)
    if not chat_limiter.check(f'c{c.id}'):
        return error('Mandaste muchos mensajes seguidos. Esperá un poco.', 429)
    try:
        m = delivery_safety.post(db, o, body.thread, 'courier', body.text)
    except delivery_safety.SafetyError as exc:
        return error(str(exc), exc.status)
    db.commit()
    _chat_notify(db, o, body.thread, m.text or '', c)
    return {'ok': True, 'message': delivery_safety.message_json(m, photo_url(o))}


@router.post('/trip/{order_id}/chat/photo')
async def trip_chat_photo(order_id: int, thread: str = Form('cliente'), photo: UploadFile = File(...), c: Courier = Depends(current_courier),
                          db: Session = Depends(get_db)):
    o = _trip(db, c, order_id)
    if not o:
        return error('Ese viaje ya no es tuyo.', 404)
    if not chat_limiter.check(f'c{c.id}'):
        return error('Mandaste muchos mensajes seguidos. Esperá un poco.', 429)
    try:
        delivery_safety.chat_open(db, o)
        p = delivery_safety.save_photo(db, o, await read_photo(photo), 'chat', 'courier')
        m = delivery_safety.post(db, o, thread, 'courier', '', p.id)
    except delivery_safety.SafetyError as exc:
        db.rollback()
        return error(str(exc), exc.status)
    db.commit()
    _chat_notify(db, o, thread, '', c)
    return {'ok': True, 'message': delivery_safety.message_json(m, photo_url(o))}


@router.get('/photos/{order_id}/{photo_id}')
def photo(order_id: int, photo_id: int, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    o = db.get(Order, order_id)
    p = delivery_safety.photo_of(db, o, photo_id) if o and o.courier_id == c.id else None
    if p is None:
        return error('Foto no encontrada.', 404)
    return Response(p.content, media_type=p.mime, headers={'Cache-Control': 'private, max-age=3600'})


@router.post('/trip/{order_id}/release')
def trip_release(order_id: int, c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    """El repartidor no puede llevarlo (antes de retirarlo): se le ofrece a otro."""
    o = _trip(db, c, order_id)
    if not o:
        return error('Ese viaje ya no es tuyo.', 404)
    try:
        dispatch.unassign(db, o, by_courier=True)
    except dispatch.DispatchError as exc:
        return error(str(exc), 409)
    db.commit()
    dispatch.tick(db)
    return state_json(db, c)


# ---------- ganancias ----------

@router.get('/earnings')
def earnings(c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    since = datetime.utcnow() - timedelta(days=30)
    rows = db.scalars(select(Order).options(joinedload(Order.store), selectinload(Order.events)).where(
        Order.courier_id == c.id, Order.status == OrderStatus.ENTREGADO, Order.created_at >= since).order_by(Order.created_at.desc()).limit(60)).all()
    trips = [{'order_id': o.id, 'store': o.store.name, 'address': o.address, 'earnings': num(o.courier_pay if o.courier_pay is not None else o.shipping),
              'payout': payout_json(o.courier_pay_breakdown, o.courier_pay if o.courier_pay is not None else o.shipping),
              'delivered_at': (o.status_time(OrderStatus.ENTREGADO) or o.created_at).isoformat() + 'Z', 'km': o.distance_km} for o in rows]
    month, trips_month = dispatch.earnings(db, c, local_day_start_utc(29))
    return {**earnings_json(db, c), 'month': num(month), 'trips_month': trips_month, 'trips': trips, 'days': earnings_days(db, c)}


WEEKDAYS = ['lun', 'mar', 'mié', 'jue', 'vie', 'sáb', 'dom']


def earnings_days(db: Session, c: Courier, days: int = 7) -> list[dict]:
    """Lo ganado en cada uno de los últimos días (hora de Argentina), del más viejo a hoy: para el gráfico."""
    start = local_day_start_utc(days - 1)
    rows = db.execute(select(OrderEvent.created_at, func.coalesce(Order.courier_pay, Order.shipping)).join(Order, Order.id == OrderEvent.order_id).where(
        Order.courier_id == c.id, Order.status == OrderStatus.ENTREGADO, OrderEvent.status == OrderStatus.ENTREGADO.value,
        OrderEvent.created_at >= start)).all()
    first = to_local(start).date()
    out = [{'date': (first + timedelta(days=i)).isoformat(), 'label': WEEKDAYS[(first + timedelta(days=i)).weekday()], 'earnings': 0.0, 'trips': 0}
           for i in range(days)]
    for at, pay in rows:
        i = (to_local(at).date() - first).days
        if 0 <= i < days:
            out[i]['earnings'] += num(pay)
            out[i]['trips'] += 1
    for d in out:
        d['earnings'] = round(d['earnings'], 2)
    return out


# ---------- mi caja (solo lectura: los valores los calcula y cambia solo Trappi) ----------

@router.get('/caja')
def cash_box(c: Courier = Depends(current_courier), db: Session = Depends(get_db)):
    box = finance.courier_box(db, c)
    moves = finance.movements(db, 'courier_cash', courier_id=c.id, limit=40)
    return {'own_store': c.store_id is not None, **{k: (num(v) if not isinstance(v, bool) else v) for k, v in box.items()},
            'movements': [{'id': m.id, 'kind': m.kind, 'description': m.description, 'amount': num(m.amount), 'settled': m.settled,
                           'order_id': m.order_id, 'at': m.created_at.isoformat() + 'Z'} for m in moves],
            'remittances': remittances_json(db, c), 'settlements': settlements_json(db, c)}


def remittances_json(db: Session, c: Courier, limit: int = 15) -> list[dict]:
    """Rendiciones de efectivo que le registró Trappi (sin el comprobante ni las notas internas)."""
    rows = db.scalars(select(CashRemittance).where(CashRemittance.courier_id == c.id).order_by(CashRemittance.created_at.desc(), CashRemittance.id.desc()).limit(limit)).all()
    return [{'id': r.id, 'at': r.created_at.isoformat() + 'Z', 'expected': num(r.expected), 'received': num(r.received),
             'difference': num(r.difference)} for r in rows]


SETTLEMENT_STATUS = {'pending': 'Pendiente', 'processing': 'En proceso', 'paid': 'Pagada', 'failed': 'Falló el pago', 'cancelled': 'Anulada'}


def settlements_json(db: Session, c: Courier, limit: int = 15) -> list[dict]:
    """Liquidaciones de ganancias: lo que Trappi le paga (o le pagó) y a qué cuenta (enmascarada)."""
    rows = db.scalars(select(CourierSettlement).where(CourierSettlement.courier_id == c.id).order_by(CourierSettlement.created_at.desc(), CourierSettlement.id.desc()).limit(limit)).all()
    return [{'id': s.id, 'at': s.created_at.isoformat() + 'Z', 'paid_at': s.paid_at.isoformat() + 'Z' if s.paid_at else None,
             'earnings': num(s.earnings), 'bonuses': num(s.bonuses), 'adjustments': num(s.adjustments), 'cash_offset': num(s.cash_offset),
             'total': num(s.total), 'trips': s.entries_count, 'status': s.status, 'status_label': SETTLEMENT_STATUS.get(s.status, s.status),
             'account': s.account_masked} for s in rows]
