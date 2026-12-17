"""Notificaciones push a la app movil via Firebase Cloud Messaging (API HTTP v1).

Se activa con FIREBASE_SERVICE_ACCOUNT (el JSON de la cuenta de servicio). Sin esa variable
no se manda nada y el resto funciona igual. El envio corre en un hilo aparte para que el
cambio de estado en el panel o en comandas no espere a Firebase.
"""
import json
import logging
import threading
import time
import urllib.error
import urllib.request

import jwt
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal
from ..models import Order, OrderStatus, PushToken

logger = logging.getLogger(__name__)

SCOPE = 'https://www.googleapis.com/auth/firebase.messaging'
MAX_TOKENS_PER_ORDER = 5

# (titulo, texto) para cada estado que le interesa al cliente
MESSAGES = {
    'CONFIRMADO': ('¡Pedido confirmado! ✅', '{store} confirmó tu pedido #{id}.'),
    'PREPARANDO': ('Preparando tu pedido 🍳', '{store} ya está preparando tu pedido #{id}.'),
    'LISTO': ('¡Tu pedido está listo! 🛍', 'Ya podés pasar a retirar tu pedido #{id} por {store}.'),
    'LISTO_DELIVERY': ('Tu pedido está listo 📦', 'Tu pedido #{id} de {store} sale en breve.'),
    'EN_CAMINO': ('Tu pedido va en camino 🛵', 'El pedido #{id} de {store} ya salió para tu casa.'),
    'ENTREGADO': ('¡Pedido entregado! ⭐', '¿Qué tal estuvo? Calificá tu pedido #{id} de {store}.'),
    'CANCELADO': ('Pedido cancelado', '{store} canceló tu pedido #{id}. Escribile si tenés dudas.'),
}

_token_cache: dict = {}
_lock = threading.Lock()


def _service_account() -> dict | None:
    raw = settings.firebase_service_account.strip()
    if not raw:
        return None
    try:
        info = json.loads(raw)
        return info if info.get('private_key') and info.get('client_email') and info.get('project_id') else None
    except ValueError:
        logger.error('FIREBASE_SERVICE_ACCOUNT no es un JSON valido')
        return None


def enabled() -> bool:
    return _service_account() is not None


def _access_token(info: dict) -> str:
    """Token OAuth de Google para FCM, firmado con la cuenta de servicio (dura 1 hora)."""
    with _lock:
        if _token_cache.get('exp', 0) > time.time() + 60:
            return _token_cache['token']
        now = int(time.time())
        assertion = jwt.encode({'iss': info['client_email'], 'scope': SCOPE, 'aud': info.get('token_uri', 'https://oauth2.googleapis.com/token'),
                                'iat': now, 'exp': now + 3600}, info['private_key'], algorithm='RS256')
        body = f'grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer&assertion={assertion}'.encode()
        req = urllib.request.Request(info.get('token_uri', 'https://oauth2.googleapis.com/token'), data=body, headers={'Content-Type': 'application/x-www-form-urlencoded'})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.load(resp)
        _token_cache.update(token=data['access_token'], exp=now + int(data.get('expires_in', 3600)))
        return data['access_token']


def message_for(order: Order) -> tuple[str, str] | None:
    key = order.status.value
    if key == 'LISTO' and order.delivery_method == 'delivery':
        key = 'LISTO_DELIVERY'
    if key not in MESSAGES:
        return None
    title, text = MESSAGES[key]
    text = text.format(store=order.store.name, id=order.id)
    if key == 'EN_CAMINO' and order.delivery_pin:  # el push le llega solo al telefono del cliente
        text += f' Tu PIN de entrega es {order.delivery_pin}.'
    return title, text


def build_payload(token: str, order: Order, title: str, text: str) -> dict:
    # mensaje solo de datos: la app (expo-notifications) lo muestra y al tocarlo abre el seguimiento
    return {'message': {'token': token, 'android': {'priority': 'high'}, 'data': {
        'title': title, 'message': text, 'channelId': 'seguimiento', 'sound': 'trappi_pedido.wav', 'tag': f'pedido-{order.id}', 'color': '#6C2BD9',
        'body': json.dumps({'order_id': order.id, 'status': order.status.value}),
    }}}


def _send(info: dict, payloads: list[tuple[str, dict]]) -> list[str]:
    """Manda cada mensaje y devuelve los tokens que Firebase ya no reconoce (app desinstalada)."""
    dead = []
    url = f"https://fcm.googleapis.com/v1/projects/{info['project_id']}/messages:send"
    try:
        access = _access_token(info)
    except Exception:
        logger.exception('No se pudo obtener el token de Firebase')
        return dead
    for token, payload in payloads:
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={'Authorization': f'Bearer {access}', 'Content-Type': 'application/json'})
        try:
            urllib.request.urlopen(req, timeout=10).close()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors='ignore')
            if exc.code == 404 or 'UNREGISTERED' in detail or ('INVALID_ARGUMENT' in detail and 'registration token' in detail):
                dead.append(token)
            else:
                logger.warning('FCM respondio %s: %s', exc.code, detail[:300])
        except Exception:
            logger.exception('Fallo el envio de una notificacion push')
    return dead


def _deliver(info: dict, order_id: int, payloads: list[tuple[str, dict]]) -> None:
    dead = _send(info, payloads)
    if dead:
        with SessionLocal() as db:
            db.execute(delete(PushToken).where(PushToken.order_id == order_id, PushToken.token.in_(dead)))
            db.commit()


def notify_status(db: Session, order: Order) -> bool:
    """Avisa al cliente el nuevo estado del pedido. Devuelve True si hubo algo para mandar."""
    info = _service_account()
    msg = message_for(order)
    if not info or not msg:
        return False
    tokens = db.scalars(select(PushToken.token).where(PushToken.order_id == order.id)).all()
    if not tokens:
        return False
    payloads = [(t, build_payload(t, order, *msg)) for t in tokens]
    threading.Thread(target=_deliver, args=(info, order.id, payloads), daemon=True).start()
    return True


def notify_order(db: Session, order: Order, title: str, text: str, kind: str = 'status') -> bool:
    """Aviso al cliente de un pedido con un texto propio (llegó el repartidor, mensaje del chat, no se pudo entregar)."""
    info = _service_account()
    if not info:
        return False
    tokens = db.scalars(select(PushToken.token).where(PushToken.order_id == order.id)).all()
    if not tokens:
        return False
    payloads = [(t, {'message': {'token': t, 'android': {'priority': 'high'}, 'data': {
        'title': title, 'message': text, 'channelId': 'seguimiento', 'sound': 'trappi_pedido.wav', 'tag': f'pedido-{order.id}-{kind}', 'color': '#6C2BD9',
        'body': json.dumps({'order_id': order.id, 'status': order.status.value, 'kind': kind}),
    }}}) for t in tokens]
    threading.Thread(target=_deliver, args=(info, order.id, payloads), daemon=True).start()
    return True


def notify_courier_message(courier, order, title: str, text: str) -> bool:
    """Mensaje nuevo del chat para el repartidor (canal normal, no el de ofertas)."""
    info = _service_account()
    if not info or not courier or not courier.push_token:
        return False
    token = courier.push_token
    payload = {'message': {'token': token, 'android': {'priority': 'high'}, 'data': {
        'title': title, 'message': text, 'channelId': 'mensajes', 'tag': f'chat-{order.id}', 'color': '#06C167',
        'body': json.dumps({'kind': 'chat', 'order_id': order.id}),
    }}}
    threading.Thread(target=_send, args=(info, [(token, payload)]), daemon=True).start()
    return True


def notify_account(db: Session, account_id: int, title: str, text: str, store_slug: str | None = None) -> bool:
    """Aviso de Trappi a los telefonos con los que el cliente hizo pedidos (solo si acepto novedades; lo valida quien llama)."""
    info = _service_account()
    if not info:
        return False
    rows = db.execute(select(PushToken.token, PushToken.order_id).join(Order, Order.id == PushToken.order_id)
                      .where(Order.account_id == account_id).order_by(PushToken.created_at.desc()).limit(5)).all()
    seen, payloads, last_order = set(), [], None
    for token, order_id in rows:
        if token in seen:
            continue
        seen.add(token)
        last_order = last_order or order_id
        payloads.append((token, {'message': {'token': token, 'android': {'priority': 'normal'}, 'data': {
            'title': title, 'message': text, 'channelId': 'novedades', 'sound': 'trappi_pedido.wav', 'tag': 'trappi-novedades', 'color': '#6C2BD9',
            'body': json.dumps({'store_slug': store_slug} if store_slug else {}),
        }}}))
    if not payloads:
        return False
    threading.Thread(target=_deliver, args=(info, last_order, payloads), daemon=True).start()
    return True


def register(db: Session, order: Order, token: str, platform: str = 'android') -> bool:
    """Guarda el telefono para avisarle de este pedido. No hace commit."""
    token = (token or '').strip()
    if not token or len(token) > 512 or order.status in (OrderStatus.ENTREGADO, OrderStatus.CANCELADO):
        return False
    if order.id is None:  # pedido recien creado, todavia sin id
        db.flush()
    existing = db.scalars(select(PushToken).where(PushToken.order_id == order.id)).all()
    if any(p.token == token for p in existing):
        return True
    if len(existing) >= MAX_TOKENS_PER_ORDER:
        db.delete(min(existing, key=lambda p: p.created_at))
    db.add(PushToken(order_id=order.id, token=token, platform=platform if platform in ('android', 'ios') else 'android'))
    return True


# canal de Android de la app del repartidor -> su sonido. Las apps viejas no avisan el canal: usan 'ofertas'.
OFFER_CHANNELS = {'viajes_nuevos': 'trappi_repartidor_nuevo.wav', 'ofertas': 'trappi_viaje.wav'}


def _send_offer(courier, seconds: int, title: str, text: str, tag: str, color: str, body: dict) -> bool:
    """Aviso de una oferta al repartidor o conductor (suena aunque la app este en segundo plano). Si el token murio, se borra."""
    info = _service_account()
    if not info or not courier.push_token:
        return False
    courier_id, token = courier.id, courier.push_token  # se leen aca: el hilo no puede usar la sesion del request
    channel = courier.push_channel if courier.push_channel in OFFER_CHANNELS else 'ofertas'
    payload = {'message': {'token': token, 'android': {'priority': 'high', 'ttl': f'{seconds}s'}, 'data': {
        'title': title, 'message': text, 'channelId': channel, 'sound': OFFER_CHANNELS[channel], 'tag': tag, 'color': color,
        'body': json.dumps(body),
    }}}

    def run():
        dead = _send(info, [(token, payload)])
        if dead:
            with SessionLocal() as db:
                from ..models import Courier
                c = db.get(Courier, courier_id)
                if c and c.push_token in dead:
                    c.push_token = None
                    db.commit()
    threading.Thread(target=run, daemon=True).start()
    return True


def notify_offer(courier, order, seconds: int, pay=None) -> bool:
    """Le avisa al repartidor que tiene un viaje para aceptar."""
    title = f'Nuevo viaje · ${int(pay if pay is not None else order.shipping):,}'.replace(',', '.')
    from .errands import is_errand
    where = f'un mandado en {order.pickup_address}' if is_errand(order) else order.store.name
    text = f'Retirar en {where}. Tenés {seconds} segundos para aceptar.'
    return _send_offer(courier, seconds, title, text, f'oferta-{order.id}', '#06C167', {'kind': 'offer', 'order_id': order.id})


def notify_ride_offer(courier, ride, seconds: int) -> bool:
    """Le avisa al conductor que tiene un viaje de su empresa para aceptar."""
    title = f'Nuevo viaje · ${int(ride.price):,}'.replace(',', '.')
    text = f'Buscar en {ride.origin_address or "la ubicación del pasajero"}. Tenés {seconds} segundos para aceptar.'
    return _send_offer(courier, seconds, title, text, f'viaje-{ride.id}', '#2563EB', {'kind': 'ride_offer', 'ride_id': ride.id})


# ---------- diagnóstico para el panel ----------

def _probe(info: dict, token: str, payload: dict, dry: bool) -> str:
    """'ok', 'dead' (app desinstalada o token vencido) o el error de Firebase. dry: Firebase lo valida sin mostrarlo en el teléfono."""
    url = f"https://fcm.googleapis.com/v1/projects/{info['project_id']}/messages:send"
    body = {**payload, 'validate_only': True} if dry else payload
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={'Authorization': f'Bearer {_access_token(info)}', 'Content-Type': 'application/json'})
    try:
        urllib.request.urlopen(req, timeout=10).close()
        return 'ok'
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors='ignore')
        if exc.code == 404 or 'UNREGISTERED' in detail or ('INVALID_ARGUMENT' in detail and 'registration token' in detail):
            return 'dead'
        return f'HTTP {exc.code}: {detail[:200]}'


def diagnose(db: Session, order_id: int | None = None, now=None) -> dict:
    """¿Llegan las notificaciones de la app de clientes? Revisa la cuenta de Firebase, cuántos pedidos de la app dejaron su
    teléfono y valida (sin que suene nada) los últimos teléfonos. Con order_id manda una prueba de verdad a ese pedido."""
    from datetime import datetime, timedelta
    from sqlalchemy import func
    now = now or datetime.utcnow()
    since = now - timedelta(days=30)
    app_orders = db.scalar(select(func.count(Order.id)).where(Order.created_at >= since, Order.origin == 'app')) or 0
    with_phone = db.scalar(select(func.count(func.distinct(PushToken.order_id))).join(Order, Order.id == PushToken.order_id)
                           .where(Order.created_at >= since, Order.origin == 'app')) or 0
    out = {'ok': False, 'app_orders': app_orders, 'with_phone': with_phone, 'checked': 0, 'valid': 0, 'dead': 0, 'errors': [], 'test': None,
           'project': None, 'detail': '', 'hint': ''}
    info = _service_account()
    if not info:
        out['detail'] = 'Falta FIREBASE_SERVICE_ACCOUNT en Render: sin eso no sale ninguna notificación.'
        out['hint'] = 'Firebase → Configuración del proyecto → Cuentas de servicio → Generar nueva clave privada, y pegá el JSON entero en Render.'
        return out
    out['project'] = info['project_id']
    try:
        _access_token(info)
    except Exception as exc:  # la clave privada o el email de la cuenta de servicio no sirven
        out['detail'] = f'Google no aceptó la cuenta de servicio: {type(exc).__name__}.'
        out['hint'] = 'Generá una clave nueva en Firebase (Cuentas de servicio) y reemplazá FIREBASE_SERVICE_ACCOUNT en Render.'
        return out
    tokens = []
    for t, in db.execute(select(PushToken.token).where(PushToken.created_at >= since).order_by(PushToken.created_at.desc()).limit(60)):
        if t not in tokens:
            tokens.append(t)
        if len(tokens) == 15:
            break
    for t in tokens:
        r = _probe(info, t, {'message': {'token': t, 'data': {'title': 'Prueba', 'message': 'Prueba'}}}, dry=True)
        out['checked'] += 1
        if r == 'ok':
            out['valid'] += 1
        elif r == 'dead':
            out['dead'] += 1
        elif len(out['errors']) < 3:
            out['errors'].append(r)
    if order_id:
        order = db.get(Order, order_id)
        mine = db.scalars(select(PushToken.token).where(PushToken.order_id == order_id)).all() if order else []
        if not order:
            out['test'] = {'ok': False, 'detail': f'No existe el pedido #{order_id}.'}
        elif not mine:
            out['test'] = {'ok': False, 'detail': f'El pedido #{order_id} no tiene ningún teléfono registrado: se hizo desde la web, o la app no tenía permiso de notificaciones.'}
        else:
            res = [_probe(info, t, build_payload(t, order, '🔔 Prueba de Trappi', f'Si ves esto, las notificaciones del pedido #{order.id} llegan bien.'), dry=False) for t in mine]
            okn = res.count('ok')
            out['test'] = {'ok': okn > 0, 'detail': f'Firebase aceptó {okn} de {len(res)} teléfonos del pedido #{order_id}. Fijate que suene en el celular.'
                           + (f' Respuesta: {next(r for r in res if r != "ok")}' if okn < len(res) else '')}
    if out['errors'] and not out['valid']:
        out['detail'] = 'Firebase rechaza los envíos: ' + out['errors'][0]
        out['hint'] = 'Revisá que la cuenta de servicio sea del mismo proyecto de Firebase que el google-services.json de la app.'
    else:
        out['ok'] = True
        out['detail'] = (f'Firebase responde ({info["project_id"]}). De los últimos {out["checked"]} teléfonos, {out["valid"]} reciben bien'
                         + (f' y {out["dead"]} ya no (desinstalaron la app o cambió el teléfono).' if out['dead'] else '.')
                         if out['checked'] else f'Firebase responde ({info["project_id"]}). Todavía no hay teléfonos registrados en los últimos 30 días.')
        if app_orders and with_phone < app_orders * 0.6:
            out['hint'] = (f'Solo {with_phone} de {app_orders} pedidos de la app dejaron su teléfono: muchos clientes no dieron permiso de notificaciones '
                           'o tienen una versión vieja de la app.')
    return out
