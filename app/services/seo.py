"""Lo que lee Google: canonical, noindex de las páginas privadas, datos estructurados (schema.org),
links de "Delivery en {ciudad}" del pie y las páginas por ciudad y rubro (/delivery/...).

Todo sale de la base (locales publicados, ciudades, rubros): no hay que cargar nada a mano.
Los links del pie se guardan 10 minutos para no consultar la base en cada página.
"""
import threading
import time

from sqlalchemy import func, select

from ..config import settings
from ..models import City, Store, StoreCategory
from . import cities, plans

# páginas personales o de un solo uso: Google no las tiene que mostrar (igual siguen los links)
PRIVATE = ('/checkout', '/pedido', '/mis-pedidos', '/favoritos', '/cuenta', '/ingresar', '/buscar', '/mesa', '/llamador', '/sin-conexion',
           '/novedades', '/resumen-semanal', '/asistente', '/wa', '/puntos', '/invitar', '/plato', '/push', '/ciudad/', '/ciudades', '/eliminar-cuenta')
ROBOTS_DISALLOW = ('/admin', '/api', '/checkout', '/pedido', '/mis-pedidos', '/favoritos', '/cuenta', '/ingresar', '/buscar', '/mesa', '/llamador',
                   '/wa', '/tareas', '/novedades', '/resumen-semanal', '/push', '/sin-conexion', '/puntos', '/invitar', '/ciudad/')
FOOD = ('restaur', 'pizz', 'hambur', 'burger', 'sushi', 'parrill', 'resto', 'comida', 'empanad', 'helad', 'cafe', 'café', 'panad', 'rotis', 'lomo',
        'pasta', 'cervec', 'bar', 'vegan', 'mexic', 'árabe', 'arabe', 'pollo', 'sandwich', 'dulce', 'pastel', 'confit', 'milanes', 'taco')
_cache: dict = {}
_lock = threading.Lock()
CACHE_SECONDS = 600


def base(request) -> str:
    b = (settings.public_base_url or str(request.base_url)).rstrip('/')
    if settings.is_production and b.startswith('http://'):
        b = 'https://' + b[len('http://'):]
    return b


def noindex(request) -> bool:
    return request.url.path.startswith(PRIVATE)


def is_food(category_name: str | None) -> bool:
    n = (category_name or '').lower()
    return any(k in n for k in FOOD)


def _rubros(db, city_id: int | None) -> list[tuple[StoreCategory, int]]:
    """Rubros con al menos un local publicado en la ciudad, del que más locales tiene al que menos."""
    rows = db.execute(select(StoreCategory, func.count(Store.id)).join(Store, Store.store_category_id == StoreCategory.id)
                      .where(StoreCategory.active, plans.visible_clause(), cities.store_clause(city_id))
                      .group_by(StoreCategory.id).order_by(func.count(Store.id).desc(), StoreCategory.name)).all()
    return [(c, n) for c, n in rows]


def landing_city(db, city: City | None) -> City | None:
    return city or cities.default(db)


def footer_links(city: City | None) -> dict | None:
    """Pie de página: "Delivery en Bahía Blanca" + los rubros que hay (links que Google sigue)."""
    from ..db import SessionLocal
    key = city.id if city else 0
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        with SessionLocal() as db:
            c = landing_city(db, db.get(City, city.id) if city else None)
            if not c:
                value = None
            else:
                links = [(f'/delivery/{c.slug}', f'Delivery en {c.name}')]
                links += [(f'/delivery/{c.slug}/{r.slug}', f'{r.name} en {c.name}') for r, _ in _rubros(db, c.id)[:6]]
                value = {'city': c.name, 'links': links}
    except Exception:  # el pie nunca rompe la página
        value = None
    with _lock:
        _cache[key] = (time.monotonic(), value)
    return value


def invalidate() -> None:
    with _lock:
        _cache.clear()


# ---------- datos estructurados (schema.org, JSON-LD) ----------

def organization(b: str) -> list[dict]:
    return [
        {'@context': 'https://schema.org', '@type': 'Organization', 'name': 'Trappi', 'url': b + '/', 'logo': b + '/static/icons/trappi-512.png',
         'sameAs': ['https://play.google.com/store/apps/details?id=ar.trappi.app']},
        {'@context': 'https://schema.org', '@type': 'WebSite', 'name': 'Trappi', 'url': b + '/', 'inLanguage': 'es-AR',
         'potentialAction': {'@type': 'SearchAction', 'target': {'@type': 'EntryPoint', 'urlTemplate': b + '/buscar?q={search_term_string}'},
                             'query-input': 'required name=search_term_string'}},
    ]


DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


def store(s: Store, b: str, city: City | None) -> list[dict]:
    """El local como negocio (Restaurant o Store): nombre, dirección, ubicación, horarios, puntaje y su menú."""
    cat = s.store_category.name if s.store_category else None
    url = f'{b}/tienda/{s.slug}'
    data = {'@context': 'https://schema.org', '@type': 'Restaurant' if is_food(cat) else 'Store', '@id': url, 'name': s.name, 'url': url,
            'image': [x for x in (s.cover_url, s.logo_url) if x] or [f'{url}/compartir.png']}
    if s.description:
        data['description'] = s.description[:300]
    if s.address or city:
        data['address'] = {'@type': 'PostalAddress', 'addressCountry': 'AR', **({'streetAddress': s.address} if s.address else {}),
                           **({'addressLocality': city.name} if city else {}), **({'addressRegion': city.province} if city and city.province else {})}
    if s.lat is not None and s.lng is not None:
        data['geo'] = {'@type': 'GeoCoordinates', 'latitude': round(s.lat, 5), 'longitude': round(s.lng, 5)}
    if cat:
        data['servesCuisine' if is_food(cat) else 'category'] = cat
    if is_food(cat):
        data['hasMenu'] = url
        data['acceptsReservations'] = False
    hours = [h for h in (s.hours or []) if not h.closed and h.open_time and h.close_time]
    if hours:
        data['openingHoursSpecification'] = [{'@type': 'OpeningHoursSpecification', 'dayOfWeek': DAYS[h.weekday % 7],
                                              'opens': h.open_time[:5], 'closes': h.close_time[:5]} for h in hours]
    if s.rating_count and s.rating_avg:
        data['aggregateRating'] = {'@type': 'AggregateRating', 'ratingValue': round(float(s.rating_avg), 1), 'reviewCount': int(s.rating_count),
                                   'bestRating': 5, 'worstRating': 1}
    data['potentialAction'] = {'@type': 'OrderAction', 'target': url}
    crumbs = [('Inicio', b + '/')]
    if city:
        crumbs.append((f'Delivery en {city.name}', f'{b}/delivery/{city.slug}'))
        if s.store_category:
            crumbs.append((f'{cat} en {city.name}', f'{b}/delivery/{city.slug}/{s.store_category.slug}'))
    crumbs.append((s.name, url))
    return [data, breadcrumbs(crumbs)]


def breadcrumbs(items: list[tuple[str, str]]) -> dict:
    return {'@context': 'https://schema.org', '@type': 'BreadcrumbList',
            'itemListElement': [{'@type': 'ListItem', 'position': i + 1, 'name': n, 'item': u} for i, (n, u) in enumerate(items)]}


def faq(items: list[tuple[str, str]]) -> dict:
    return {'@context': 'https://schema.org', '@type': 'FAQPage',
            'mainEntity': [{'@type': 'Question', 'name': q, 'acceptedAnswer': {'@type': 'Answer', 'text': a}} for q, a in items]}


def item_list(stores: list[Store], b: str) -> dict:
    return {'@context': 'https://schema.org', '@type': 'ItemList',
            'itemListElement': [{'@type': 'ListItem', 'position': i + 1, 'url': f'{b}/tienda/{s.slug}', 'name': s.name} for i, s in enumerate(stores[:50])]}
