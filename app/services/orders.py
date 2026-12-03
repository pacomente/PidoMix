"""Flujo de estados de los pedidos: que cambios se permiten y su historial."""
import logging
from datetime import datetime, timedelta

from ..models import Order, OrderEvent, OrderStatus

FLOW = [OrderStatus.PENDIENTE, OrderStatus.CONFIRMADO, OrderStatus.PREPARANDO, OrderStatus.LISTO, OrderStatus.EN_CAMINO, OrderStatus.ENTREGADO]
FINAL = (OrderStatus.ENTREGADO, OrderStatus.CANCELADO)
ADVANCE_LABEL = {'CONFIRMADO': 'Confirmar pedido', 'PREPARANDO': 'Empezar a preparar', 'LISTO': 'Marcar listo', 'EN_CAMINO': 'Enviar con repartidor', 'ENTREGADO': 'Marcar entregado'}

# Mensaje sugerido para avisarle al cliente por WhatsApp en cada etapa
CUSTOMER_MESSAGE = {
    'CONFIRMADO': 'Hola {name}, confirmamos tu pedido #{id} en {store}. ¡Ya lo empezamos a preparar!',
    'PREPARANDO': 'Hola {name}, tu pedido #{id} en {store} se está preparando.',
    'LISTO': 'Hola {name}, tu pedido #{id} está listo. ¡Te esperamos en {store}!',
    'LISTO_DELIVERY': 'Hola {name}, tu pedido #{id} de {store} está listo y sale en breve.',
    'EN_CAMINO': 'Hola {name}, tu pedido #{id} de {store} ya está en camino.',
    'ENTREGADO': '¡Gracias por pedir en {store}, {name}! Si querés, calificá tu pedido #{id} desde el seguimiento.',
    'CANCELADO': 'Hola {name}, lamentablemente tuvimos que cancelar tu pedido #{id} en {store}. Escribinos si tenés dudas.',
}


def sequence(order: Order) -> list[OrderStatus]:
    """Etapas del pedido: el retiro en el local no pasa por 'En camino'. Un mandado no tiene local que lo acepte ni lo prepare."""
    if getattr(order, 'pickup_lat', None) is not None:
        return [OrderStatus.LISTO, OrderStatus.EN_CAMINO, OrderStatus.ENTREGADO]
    return [s for s in FLOW if not (s == OrderStatus.EN_CAMINO and order.delivery_method == 'retiro')]


def advance(order: Order):
    """(estado siguiente, texto del boton) o None si ya no avanza."""
    seq = sequence(order)
    if order.status not in seq or seq.index(order.status) + 1 >= len(seq):
        return None
    nxt = seq[seq.index(order.status) + 1]
    return nxt.value, ADVANCE_LABEL[nxt.value]


def previous(order: Order):
    """Estado anterior, para deshacer un clic equivocado (solo en pedidos activos)."""
    seq = sequence(order)
    if order.status in FINAL or order.status not in seq or seq.index(order.status) == 0:
        return None
    return seq[seq.index(order.status) - 1]


def allowed_statuses(order: Order) -> set[OrderStatus]:
    if order.status in FINAL:
        return set()
    allowed = {OrderStatus.CANCELADO}
    if nxt := advance(order):
        allowed.add(OrderStatus(nxt[0]))
    if (prev := previous(order)) and not (order.status == OrderStatus.EN_CAMINO and order.pickup_paid is not None):
        allowed.add(prev)  # si el cadete ya le pago al local, el retiro no se puede deshacer
    return allowed


def store_may_cancel(order: Order) -> bool:
    """El local solo cancela (rechaza) un pedido antes de aceptarlo. Despues lo cancela Trappi, o se cancela solo
    cuando el cadete no puede entregar: si el cadete reporto que no pudo y vuelve con el pedido, el local confirma la devolucion."""
    if order.status == OrderStatus.PENDIENTE or getattr(order, 'delivery_failed_at', None):
        return True
    return order.delivery_method == 'retiro' and order.status == OrderStatus.LISTO  # listo para retirar y el cliente no vino


STORE_CANCEL_ERROR = ('Una vez aceptado, el pedido lo cancela Trappi: escribinos por WhatsApp. '
                      'Si el cliente no aparece, el cadete lo cancela desde su app con una foto.')


def record(order: Order, status: OrderStatus, user=None) -> None:
    order.events.append(OrderEvent(status=status.value, user_id=user.id if user else None, created_at=datetime.utcnow()))
    from .observability import order_log  # historia del pedido en los logs (sin datos personales)
    order_log(order.id, 'estado', logging.WARNING if status == OrderStatus.CANCELADO else logging.INFO, status=status.value,
              store_id=order.store_id, by_user=user.id if user else None, method=order.delivery_method, total=float(order.total or 0))
    from sqlalchemy.orm import object_session as _session
    if _session(order) is not None:  # avisos al navegador del cliente (si los activo en el seguimiento)
        from . import client_push
        client_push.queue(_session(order), order, status)
    if getattr(order, 'wa_conversation_id', None):  # pedido armado por WhatsApp: al cliente le llega el aviso por el mismo chat
        from sqlalchemy.orm import object_session
        from . import wa_agent
        if object_session(order) is not None:
            wa_agent.queue_status(object_session(order), order, status)
    if status == OrderStatus.CANCELADO and order.stock_reserved:  # vuelve el stock que desconto el pedido
        from sqlalchemy.orm import object_session
        from . import stock
        if object_session(order) is not None:
            stock.release(object_session(order), order)
    if status == OrderStatus.CANCELADO and (order.points_used or order.voucher_id):  # vuelven los puntos y el descuento de Trappi
        from sqlalchemy.orm import object_session
        from . import loyalty, retention
        session = object_session(order)
        if session is not None:
            loyalty.on_cancelled(session, order)
            retention.on_cancelled(session, order)
    if status == OrderStatus.CANCELADO and getattr(order, 'coupon', None) is not None and order.coupon.account_id:
        from . import stamps
        stamps.on_cancelled(None, order)  # el premio de la tarjeta de sellos vuelve


def set_status(order: Order, status: OrderStatus, user=None) -> bool:
    """Aplica el cambio si es valido desde el estado actual. Devuelve False si no se permite."""
    if status not in allowed_statuses(order):
        return False
    from . import payments
    if status in (OrderStatus.CONFIRMADO, OrderStatus.PREPARANDO, OrderStatus.LISTO, OrderStatus.EN_CAMINO, OrderStatus.ENTREGADO) and payments.awaiting_online(order):
        return False  # pago online sin aprobar: solo se puede cancelar
    order.status = status
    record(order, status, user)
    return True


def minutes_since(dt: datetime | None, now: datetime | None = None) -> int:
    return max(0, int(((now or datetime.utcnow()) - dt).total_seconds() // 60)) if dt else 0


def minutes_until(dt: datetime | None, now: datetime | None = None) -> int:
    """Minutos que faltan (negativo si ya paso), redondeando para arriba como el cronometro de comandas."""
    if not dt:
        return 0
    seconds = (dt - (now or datetime.utcnow())).total_seconds()
    return -int(-seconds // 60)


def ready_choices(prep: int) -> list[int]:
    """Los tres botones de "Listo en..." al aceptar: un poco menos, lo habitual y un poco mas (de a 5 minutos)."""
    p = max(10, int(round((prep or 30) / 5.0)) * 5)
    return sorted({max(10, p - 10), p, p + 15})


def ready_at(order: Order) -> datetime:
    """Cuando va a estar listo (UTC): lo programado, lo que eligio el local al aceptar, o la demora del local."""
    if order.scheduled_for:
        return order.scheduled_for
    if order.confirmed_at and order.ready_minutes:
        return order.confirmed_at + timedelta(minutes=order.ready_minutes)
    return order.created_at + timedelta(minutes=order.store.prep_minutes)


def eta_text(order: Order) -> str | None:
    """'Listo aprox. a las 21:40' / 'Llega aprox. 21:40–21:50' para el cliente (None si ya termino)."""
    if order.status in FINAL:
        return None
    from .store_hours import to_local
    at = ready_at(order)
    if order.delivery_method == 'delivery':
        return f'Llega aprox. {to_local(at + timedelta(minutes=5)).strftime("%H:%M")}–{to_local(at + timedelta(minutes=20)).strftime("%H:%M")}'
    return f'Listo para retirar aprox. a las {to_local(at).strftime("%H:%M")}'


def customer_message(order: Order) -> str | None:
    key = order.status.value
    if key == 'LISTO' and order.delivery_method == 'delivery':
        key = 'LISTO_DELIVERY'
    template = CUSTOMER_MESSAGE.get(key)
    if not template:
        return None
    name = order.customer.first_name.strip().split()[0].capitalize() if order.customer and order.customer.first_name.strip() else ''
    return template.format(name=name, id=order.id, store=order.store.name).replace('Hola ,', 'Hola,').replace(', !', '!')
