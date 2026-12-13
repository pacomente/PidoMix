"""Trappi Market y Tiendas: dos entradas propias en el inicio de la app.

- Trappi Market es un local más de la plataforma, pero de Trappi (lo elige el superadmin en Configuración → Apps
  con `market_store_slug`): usa el mismo menú, stock, pagos, comandera y repartidores, con su diseño noche y lima.
- Tiendas junta los comercios que no son comida (el rubro sale de su categoría, como el resto: services/weight.py).
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Store, StoreCategory
from . import cities, plans, platform, weight

# rubros de Tiendas (claves de weight.THEMES): nombre para la app y la ilustración
TIENDA_RUBROS = {
    'ferreteria': ('Ferretería', '🔧'), 'libreria': ('Librería', '📓'), 'regalos': ('Regalos', '🎁'),
    'mascotas': ('Mascotas', '🐾'), 'celulares': ('Celulares', '📱'), 'vivero': ('Vivero', '🪴'), 'ropa': ('Ropa', '👟'),
}


def market_slug(cfg: dict | None = None) -> str:
    cfg = cfg or platform.current()
    return (cfg.get('market_store_slug') or '').strip().lower()


def is_market(store, cfg: dict | None = None) -> bool:
    slug = market_slug(cfg)
    return bool(slug) and store is not None and store.slug == slug


def tienda_key(category: StoreCategory | None) -> str | None:
    """La clave del rubro si es de Tiendas (ferretería, librería…); None si es comida u otro."""
    if category is None:
        return None
    key = weight.theme_for(f'{category.slug} {category.name}')['key']
    return key if key in TIENDA_RUBROS else None


def tienda_category_ids(db: Session) -> dict[int, str]:
    return {c.id: k for c in db.scalars(select(StoreCategory).where(StoreCategory.active)).all() if (k := tienda_key(c))}


def market_store(db: Session, city_id: int | None, options=()) -> Store | None:
    cfg = platform.get_all(db)
    slug = market_slug(cfg)
    if not slug or not cfg.get('market_enabled', True):
        return None
    return db.scalar(select(Store).options(*options).where(Store.slug == slug, plans.visible_clause(), cities.store_clause(city_id)))


def tienda_stores(db: Session, city_id: int | None, options=(), category_id: int | None = None) -> list[Store]:
    if not platform.get_all(db).get('tiendas_enabled', True):
        return []
    ids = tienda_category_ids(db)
    if category_id is not None:
        ids = {category_id: ids[category_id]} if category_id in ids else {}
    if not ids:
        return []
    return db.scalars(select(Store).options(*options).where(Store.store_category_id.in_(list(ids)), plans.visible_clause(),
                                                            cities.store_clause(city_id)).order_by(Store.featured.desc(), Store.name)).all()
