"""Páginas para Google por ciudad y rubro: /delivery/bahia-blanca y /delivery/bahia-blanca/pizzerias.

Son las búsquedas que hace la gente ("delivery bahía blanca", "pizzería con delivery en bahía blanca"):
cada página lista los locales publicados de esa ciudad (y rubro), con texto propio, preguntas frecuentes y
datos estructurados. No cambian la ciudad elegida del visitante: solo muestran.
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Store, StoreCategory
from ..services import cities, deals, plans, platform, seo
from .public import STORE_CARD, ctx, get_favorites, not_found, store_open, templates

router = APIRouter()


def _faq(city, rubro, cfg) -> list[tuple[str, str]]:
    what = f'{rubro.name.lower()} ' if rubro else ''
    return [
        (f'¿Cómo pido {what}con delivery en {city.name}?',
         f'Entrá a Trappi, elegí el local, armá tu pedido y confirmalo. Podés pedir con envío a tu casa o retirarlo en el local. '
         f'También podés descargar la app de Trappi en Google Play.'),
        ('¿Cómo se paga?', 'Según el local: en efectivo al recibir, por transferencia o con Mercado Pago. Lo ves antes de confirmar.'),
        ('¿Cuánto cuesta el envío?', 'Depende de la distancia y del local, y lo ves antes de pedir. Hay locales con envío gratis desde cierto monto.'),
        ('¿Puedo seguir mi pedido?', 'Sí: te avisamos cuando el local lo acepta, cuando sale y lo seguís en el mapa hasta que llega.'),
        (f'Tengo un local en {city.name}, ¿cómo lo sumo a Trappi?',
         'Entrá a «Sumá tu comercio», cargás tus datos y tu menú y nosotros lo revisamos y lo publicamos. Tenés panel, caja y delivery propio o con la flota de Trappi.'),
    ]


@router.get('/delivery')
def delivery_root(request: Request, db: Session = Depends(get_db)):
    c = seo.landing_city(db, cities.for_request(request, db))
    return RedirectResponse(f'/delivery/{c.slug}' if c else '/tiendas', 301 if c else 302)


@router.get('/delivery/{city_slug}', response_class=HTMLResponse)
def delivery_city(city_slug: str, request: Request, db: Session = Depends(get_db)):
    return _page(request, db, city_slug, None)


@router.get('/delivery/{city_slug}/{rubro_slug}', response_class=HTMLResponse)
def delivery_rubro(city_slug: str, rubro_slug: str, request: Request, db: Session = Depends(get_db)):
    return _page(request, db, city_slug, rubro_slug)


def _page(request: Request, db: Session, city_slug: str, rubro_slug: str | None):
    city = cities.by_ref(db, city_slug)
    if not city or not city.active:
        return not_found(request, 'Todavía no estamos en esa ciudad.')
    rubro = None
    if rubro_slug:
        rubro = db.scalar(select(StoreCategory).where(StoreCategory.slug == rubro_slug, StoreCategory.active))
        if not rubro:
            return RedirectResponse(f'/delivery/{city.slug}', 301)
    stmt = select(Store).options(*STORE_CARD).where(plans.visible_clause(), cities.store_clause(city.id))
    if rubro:
        stmt = stmt.where(Store.store_category_id == rubro.id)
    stores = db.scalars(stmt.order_by(Store.featured.desc(), Store.rating_avg.desc(), Store.name)).all()
    rubros = seo._rubros(db, city.id)
    b = seo.base(request)
    cfg = platform.get_all(db)
    faq = _faq(city, rubro, cfg)
    crumbs = [('Inicio', b + '/'), (f'Delivery en {city.name}', f'{b}/delivery/{city.slug}')]
    if rubro:
        crumbs.append((f'{rubro.name} en {city.name}', f'{b}/delivery/{city.slug}/{rubro.slug}'))
    jsonld = [seo.breadcrumbs(crumbs), seo.faq(faq)] + ([seo.item_list(stores, b)] if stores else [])
    names = [r.name.lower() for r, _ in rubros[:5]]
    return templates.TemplateResponse(request, 'public/seo_city.html', ctx(
        request, city=city, rubro=rubro, stores=stores, rubros=rubros, faq=faq, jsonld=jsonld, rubro_names=names,
        store_open=store_open, deals=deals.max_discounts(db, [s.id for s in stores]), favorites=get_favorites(request)),
        status_code=200)
