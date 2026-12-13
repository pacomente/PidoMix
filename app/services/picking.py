"""Trappi Market: armado de pedidos producto por producto.

En un almacén no se cocina: se junta mercadería. La lista se ordena por sección del menú (el pasillo)
y lo frío va al final para que no se caliente mientras se arma el resto. Cada producto se marca
"en la bolsa" o "falta"; el tablero muestra el avance y quien arma lo hace desde el celular.
Marcar un faltante no cambia lo que se cobra: avisarle al cliente sigue siendo del local.
"""
import re
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Order, OrderEvent, OrderItem, OrderStatus, Product, StoreSection
from .store_hours import to_local

COLD_WORDS = ('hielo', 'helad', 'congel', 'frío', 'frio', 'refriger', 'lácteo', 'lacteo')
PICKING = (OrderStatus.CONFIRMADO, OrderStatus.PREPARANDO)  # se puede tildar mientras se arma
TARGET_MINUTES = 5  # lo que se espera que tarde armar un pedido


def is_cold(*texts) -> bool:
    t = ' '.join(x for x in texts if x).lower()
    return any(w in t for w in COLD_WORDS)


def keep_unit(name: str) -> str:
    """'Papas fritas 150\u00a0g': la unidad no queda sola en otro renglón."""
    return re.sub(r' (\S{1,3})$', '\u00a0\\1', name or '')


def _sections(db: Session, items) -> dict[int, tuple[str, int, str | None, str | None]]:
    """product_id -> (sección, orden de la sección, código de barras, foto)."""
    pids = {it.product_id for it in items if it.product_id}
    if not pids:
        return {}
    rows = db.execute(select(Product.id, StoreSection.name, StoreSection.display_order, Product.barcode, Product.image_url)
                      .outerjoin(StoreSection, Product.section_id == StoreSection.id).where(Product.id.in_(pids))).all()
    return {pid: (name or 'Otros', order if order is not None else 999, code, img) for pid, name, order, code, img in rows}


def groups(db: Session, order: Order) -> list[dict]:
    """Los productos del pedido agrupados por pasillo; lo frío al final."""
    info = _sections(db, order.items)
    out: dict[tuple, dict] = {}
    for it in order.items:
        name, pos, code, img = info.get(it.product_id, ('Otros', 999, None, None))
        cold = is_cold(name, it.product_name)
        key = (cold, pos, name)
        g = out.setdefault(key, {'name': 'Heladera · al final' if cold else name, 'cold': cold, 'items': []})
        g['items'].append({'item': it, 'barcode': code, 'image': img, 'name': keep_unit(it.product_name)})
    ordered = [out[k] for k in sorted(out)]
    for n, g in enumerate([g for g in ordered if not g['cold']], start=1):
        g['label'] = f"Pasillo {n} · {g['name']}"
    for g in ordered:
        g.setdefault('label', g['name'])
    return ordered


def progress(order: Order) -> dict:
    total = len(order.items)
    picked = sum(1 for it in order.items if it.picked)
    missing = [it for it in order.items if it.missing and not it.sub_status]  # falta y todavia no se resolvio con el cliente
    pending = [it for it in order.items if not it.picked and (not it.missing or it.sub_status == 'asked')]  # esperando al cliente: todavia no
    return {'total': total, 'picked': picked, 'missing': missing, 'pending': pending,
            'asked': [it for it in order.items if it.sub_status == 'asked'], 'removed': [it for it in order.items if it.sub_status == 'removed'],
            'swapped': [it for it in order.items if it.sub_status == 'accepted'], 'done': total - len(pending),
            'pct': round(100 * (total - len(pending)) / total) if total else 0, 'cold': any(is_cold(it.product_name) for it in order.items)}


def mark(order: Order, item_id: int, action: str) -> OrderItem | None:
    """'pick' (a la bolsa), 'missing' (no hay), 'reset' (volver a pendiente). Solo mientras se arma."""
    if order.status not in PICKING or action not in ('pick', 'missing', 'reset'):
        return None
    item = next((it for it in order.items if it.id == item_id), None)
    if item is None or item.sub_status in ('asked', 'removed') or (item.sub_status == 'accepted' and action == 'missing'):
        return None  # esperando al cliente, o ya sacado del pedido (la plata ya se ajustó)
    item.picked = action == 'pick'
    item.missing = action == 'missing'
    return item


def stats(db: Session, store_id: int, now: datetime | None = None) -> dict:
    """Números de hoy para la barra del tablero: pedidos, ventas, armado promedio y faltantes."""
    now = now or datetime.utcnow()
    local = to_local(now)
    start = now - timedelta(hours=local.hour, minutes=local.minute, seconds=local.second)
    orders = db.scalars(select(Order).where(Order.store_id == store_id, Order.created_at >= start, Order.status != OrderStatus.CANCELADO)).all()
    ids = [o.id for o in orders]
    times = []
    if ids:
        ev = {}
        for oid, status, at in db.execute(select(OrderEvent.order_id, OrderEvent.status, OrderEvent.created_at)
                                          .where(OrderEvent.order_id.in_(ids), OrderEvent.status.in_(('PREPARANDO', 'LISTO')))):
            ev.setdefault(oid, {})[status] = at
        times = [(e['LISTO'] - e['PREPARANDO']).total_seconds() for e in ev.values() if 'LISTO' in e and 'PREPARANDO' in e and e['LISTO'] >= e['PREPARANDO']]
    missing = db.scalar(select(func.count(OrderItem.id)).where(OrderItem.order_id.in_(ids), OrderItem.missing.is_(True))) if ids else 0
    avg = sum(times) / len(times) if times else None
    return {'orders': len(orders), 'sales': sum(float(o.total or 0) for o in orders), 'missing': missing or 0,
            'avg': f'{int(avg // 60)}:{int(avg % 60):02d}' if avg is not None else '—'}
