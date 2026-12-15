"""Reemplazos de faltantes (Trappi Market).

Si no hay un producto, quien arma le ofrece al cliente otro parecido, o se lo saca del pedido.
El cliente contesta desde la app; si no contesta en ANSWER_MINUTES, se saca solo.

Reglas de plata (siempre las calcula el servidor, nunca la app):
- Paga al recibir (efectivo, o transferencia sin confirmar): el total se ajusta al reemplazo o se descuenta lo que falta.
- Pagó online: solo se ofrecen reemplazos que cuestan lo mismo o menos. Nunca se le cobra más. Lo que hay que
  devolverle queda anotado en `refund_due` y lo devuelve Trappi a mano desde Mercado Pago (no hay transferencias automáticas).
"""
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Order, OrderItem, OrderStatus, Product, ProductStatus
from . import audit, payments, plans
from .weight import adjusts_price

ANSWER_MINUTES = 3
MAX_OPTIONS = 4
OPEN = (OrderStatus.CONFIRMADO, OrderStatus.PREPARANDO)


class SubError(ValueError):
    pass


def _line(price, qty) -> Decimal:
    return (Decimal(price or 0) * qty).quantize(Decimal('0.01'))


def online_paid(order: Order) -> bool:
    return not adjusts_price(order) and payments.is_paid(order)


def options(db: Session, order: Order, item: OrderItem) -> list[Product]:
    """Productos parecidos para ofrecer: misma sección, a la venta, con stock. Si pagó online, que no cuesten más."""
    orig = db.get(Product, item.product_id) if item.product_id else None
    q = select(Product).where(Product.store_id == order.store_id, Product.deleted.is_(False), Product.status == ProductStatus.ACTIVO,
                              Product.sold_by_weight.is_(False), Product.id != item.product_id)
    if orig is not None and orig.section_id:
        q = q.where(Product.section_id == orig.section_id)
    if not adjusts_price(order):
        q = q.where(Product.price <= item.unit_price)
    rows = [p for p in db.scalars(q) if p.stock is None or p.stock >= item.quantity]
    rows.sort(key=lambda p: (abs(Decimal(p.price) - Decimal(item.unit_price)), p.name))
    return rows[:MAX_OPTIONS]


def _item(order: Order, item_id: int) -> OrderItem:
    item = next((it for it in order.items if it.id == item_id), None)
    if item is None:
        raise SubError('Ese producto no es de este pedido.')
    return item


def ask(db: Session, order: Order, item_id: int, product_id: int | None, user=None) -> OrderItem:
    """Quien arma ofrece un reemplazo (product_id) o lo saca directo (None)."""
    if order.status not in OPEN:
        raise SubError('El pedido ya no se está armando.')
    item = _item(order, item_id)
    if item.sub_status in ('accepted', 'removed'):
        raise SubError('Ese producto ya se resolvió.')
    item.missing, item.picked = True, False
    if product_id is None:
        _remove(db, order, item, by='local', user=user)
        return item
    p = db.get(Product, product_id)
    if p is None or p not in options(db, order, item):
        raise SubError('Ese reemplazo no está disponible.')
    item.sub_product_id, item.sub_name, item.sub_price = p.id, p.name, Decimal(p.price)
    item.sub_status, item.sub_asked_at = 'asked', datetime.utcnow()
    audit.log(db, 'reemplazo_ofrecido', 'order', order.id, user=user,
              new={'item': item.id, 'de': item.product_name, 'por': p.name, 'precio': str(p.price)})
    _notify_customer(db, order, item)
    return item


def answer(db: Session, order: Order, item_id: int, accept: bool) -> OrderItem:
    """El cliente acepta el reemplazo o pide que lo saquen."""
    item = _item(order, item_id)
    expire(db, order)
    if item.sub_status != 'asked':
        raise SubError('Ya no hay nada para contestar: se sacó del pedido o ya lo resolviste.')
    if order.status not in OPEN:
        raise SubError('El pedido ya salió.')
    if accept:
        _accept(db, order, item)
    else:
        _remove(db, order, item, by='cliente')
    return item


def expire(db: Session, order: Order, now: datetime | None = None) -> int:
    """Los que el cliente no contestó a tiempo se sacan del pedido. Devuelve cuántos."""
    now = now or datetime.utcnow()
    n = 0
    for it in order.items:
        if it.sub_status == 'asked' and it.sub_asked_at and now - it.sub_asked_at >= timedelta(minutes=ANSWER_MINUTES):
            _remove(db, order, it, by='sin respuesta')
            n += 1
    return n


def expires_at(item: OrderItem) -> datetime | None:
    return item.sub_asked_at + timedelta(minutes=ANSWER_MINUTES) if item.sub_status == 'asked' and item.sub_asked_at else None


def _money_change(db: Session, order: Order, diff: Decimal, why: str) -> None:
    """Aplica una diferencia de precio: al total si paga al recibir; a lo que hay que devolver si pagó online."""
    if diff == 0:
        return
    before = order.total
    if adjusts_price(order):
        order.subtotal = (order.subtotal or 0) + diff
        order.total = max(Decimal('0'), (order.total or 0) + diff)
        plans.settle(order)
        audit.log(db, 'reemplazo_ajuste', 'order', order.id, amount_old=before, amount_new=order.total, new={'motivo': why})
    elif diff < 0:  # pagó online: nunca se cobra más (los reemplazos ofrecidos no cuestan más); lo de menos se devuelve
        order.refund_due = (order.refund_due or Decimal('0')) - diff
        audit.log(db, 'reemplazo_a_devolver', 'order', order.id, amount_old=before, amount_new=before, new={'motivo': why, 'a_devolver': str(order.refund_due)})


def _accept(db: Session, order: Order, item: OrderItem) -> None:
    old, new = _line(item.unit_price, item.quantity), _line(item.sub_price, item.quantity)
    if not adjusts_price(order) and new > old:  # por las dudas: con pago online nunca más caro
        raise SubError('Ese reemplazo cuesta más de lo que pagaste.')
    item.replaced_name = item.product_name
    item.product_id, item.product_name, item.unit_price = item.sub_product_id, item.sub_name, item.sub_price
    item.modifiers_text = None
    item.missing, item.picked, item.sub_status = False, False, 'accepted'  # ahora hay que meterlo en la bolsa
    p = db.get(Product, item.product_id)
    item.unit_cost = Decimal(p.cost_price) if p is not None and p.cost_price is not None else None  # el costo del producto nuevo
    if p is not None and p.stock is not None:
        p.stock = max(0, p.stock - item.quantity)
    _money_change(db, order, new - old, f'reemplazo aceptado: {item.replaced_name} por {item.product_name}')


def _remove(db: Session, order: Order, item: OrderItem, by: str, user=None) -> None:
    item.missing, item.picked, item.sub_status = True, False, 'removed'
    _money_change(db, order, -_line(item.unit_price, item.quantity), f'sin {item.product_name} ({by})')
    audit.log(db, 'faltante_sacado', 'order', order.id, user=user, new={'item': item.id, 'producto': item.product_name, 'por': by})
    _cancel_if_empty(db, order, user)


def all_removed(order: Order) -> bool:
    return bool(order.items) and all(it.sub_status == 'removed' for it in order.items)


def _cancel_if_empty(db: Session, order: Order, user=None) -> bool:
    """No quedó ningún producto: el pedido se cancela solo (no sale el repartidor ni se cobra nada).
    Si pagó online, todo lo que pagó queda anotado para devolverle (lo devuelve Trappi a mano desde Mercado Pago)."""
    if not all_removed(order) or order.status not in OPEN:
        return False
    from .orders import set_status
    if not set_status(order, OrderStatus.CANCELADO, user):
        return False
    if online_paid(order):
        order.refund_due = order.total
    audit.log(db, 'pedido_cancelado_sin_productos', 'order', order.id, user=user,
              new={'motivo': 'no había ninguno de los productos', 'a_devolver': str(order.refund_due or 0)})
    try:
        from . import push
        push.notify_order(db, order, 'Cancelamos tu pedido', 'No había ninguno de los productos que pediste. No se te cobra nada.'
                          + (' Te devolvemos lo que pagaste.' if order.refund_due else ''), kind='status')
    except Exception:  # los avisos nunca frenan el pedido
        pass
    return True


def _notify_customer(db: Session, order: Order, item: OrderItem) -> None:
    try:
        from . import push
        push.notify_order(db, order, f'No quedó {item.product_name}',
                          f'¿Te mandamos {item.sub_name}? Contestá en {ANSWER_MINUTES} min; si no, lo sacamos y no te lo cobramos.', kind='substitution')
    except Exception:  # los avisos nunca frenan el pedido
        pass


def public(order: Order) -> list[dict]:
    """Lo que ve el cliente en el seguimiento: qué faltó y qué se hizo (o qué tiene que contestar)."""
    out = []
    for it in order.items:
        if it.sub_status == 'asked':
            old, new = _line(it.unit_price, it.quantity), _line(it.sub_price, it.quantity)
            out.append({'item_id': it.id, 'status': 'asked', 'name': it.product_name, 'quantity': it.quantity, 'sub_name': it.sub_name,
                        'old_price': float(old), 'new_price': float(new), 'diff': float(new - old), 'expires_at': expires_at(it)})
        elif it.sub_status in ('accepted', 'removed'):
            out.append({'item_id': it.id, 'status': it.sub_status, 'name': it.replaced_name if it.sub_status == 'accepted' else it.product_name,
                        'quantity': it.quantity, 'sub_name': it.product_name if it.sub_status == 'accepted' else None})
    return out
