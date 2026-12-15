"""Lo más pedido de verdad: lo que más unidades vendió en pedidos entregados (últimos 30 días), y si faltan, los destacados.
Lo usan el inicio de la web, el de la app y Buscar."""
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Order, OrderItem, OrderStatus, Product, ProductStatus
from . import cities, plans

DAYS = 30


def best_sellers(db: Session, city_id: int | None, limit: int = 12, options=(), exclude=()) -> list[Product]:
    """exclude: ids que ya se muestran en otra sección de la misma pantalla (para no repetir las mismas fotos)."""
    since = datetime.utcnow() - timedelta(days=DAYS)
    skip = set(exclude)
    live = [Product.status == ProductStatus.ACTIVO, Product.deleted.is_(False), plans.visible_product_clause(), cities.product_clause(city_id)]
    ranked = [pid for pid, _ in db.execute(
        select(OrderItem.product_id, func.sum(OrderItem.quantity)).join(Order, Order.id == OrderItem.order_id)
        .where(Order.status == OrderStatus.ENTREGADO, Order.created_at >= since, OrderItem.product_id.is_not(None))
        .group_by(OrderItem.product_id).order_by(func.sum(OrderItem.quantity).desc()).limit((limit + len(skip)) * 3)).all() if pid not in skip]
    found = {p.id: p for p in db.scalars(select(Product).options(*options).where(Product.id.in_(ranked), *live)).all()} if ranked else {}
    out = [found[i] for i in ranked if i in found][:limit]
    if len(out) < limit:
        taken = skip | {p.id for p in out}
        out += db.scalars(select(Product).options(*options).where(*live, Product.id.not_in(list(taken) or [0]))
                          .order_by(Product.featured.desc(), Product.display_order).limit(limit - len(out))).all()
    return out
