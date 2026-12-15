from decimal import Decimal
from urllib.parse import quote, urlencode
from pathlib import Path
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload
from markupsafe import Markup, escape

from ..asset_version import ASSET_VERSION
from ..config import settings
from xml.sax.saxutils import escape
from ..services import platform as platform_settings
from ..services import accounts, cities, deals, delivery_safety, logistics, mercadopago, plans, recommendations, retention, search, table_orders
from ..services.images import cdn
from ..db import get_db
from ..models import Banner, Category, Order, OrderStatus, Product, ProductStatus, Review, Setting, Store, StoreCategory, StoreStatus
from ..services.cart import build_cart, save_cart
from ..services.checkout import resolve_discount, CheckoutError, find_coupon, place_order, points_preview, resolve_coupon
from ..services.formatting import money, visual
from ..services.forms import form_float
from ..services import payments
from ..services.geo import coverage, format_km, parse_location
from ..services.ratelimit import client_ip, order_limiter
from ..services.whatsapp import whatsapp_url
from ..services.store_hours import is_open, local_now, open_text, to_local
from ..services.reviews import MAX_TEXT, public_name, rating_summary, refresh_store_rating

_signer = URLSafeSerializer(settings.secret_key, salt="trappi-order")


def order_token(order_id: int) -> str:
    return _signer.dumps(order_id)


def valid_order_token(token: str, order_id: int) -> bool:
    try:
        return _signer.loads(token) == order_id
    except BadSignature:
        return False


# Las tarjetas de producto solo necesitan saber si hay modificadores (no sus opciones) y
# las de tienda necesitan los horarios para saber si esta abierta. Las colecciones van con
# selectinload: un joinedload multiplicaria filas (productos x horarios) y rompe los LIMIT.
PRODUCT_CARD = (joinedload(Product.store), joinedload(Product.category), selectinload(Product.modifier_groups))
STORE_CARD = (joinedload(Store.store_category), selectinload(Store.hours), selectinload(Store.zones))

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / 'templates'))
templates.env.filters['cdn'] = cdn
templates.env.globals['platform'] = platform_settings.current  # mapas, mantenimiento (con cache)
templates.env.globals['ASSET_VERSION'] = ASSET_VERSION


def icon(name: str, cls: str = '') -> Markup:
    """Icono del juego de la web (public/_sprite.html): {{ icon('pin') }}."""
    name = ''.join(ch for ch in name if ch.isalnum() or ch == '-')
    return Markup(f'<svg class="i {escape(cls)}" aria-hidden="true" focusable="false"><use href="#i-{name}"/></svg>')


templates.env.globals['icon'] = icon
templates.env.globals['current_year'] = lambda: local_now().year
# la web institucional: en su dominio propio si está configurado (SITE_HOST), si no en /nosotros
templates.env.globals['SITE_URL'] = f'https://{settings.site_host}' if settings.site_host else '/nosotros'
templates.env.globals.setdefault('to_local', to_local)
templates.env.globals['fleet_kind'] = plans.fleet_kind
from ..services import addresses, schedule as _schedule  # noqa: E402
templates.env.globals['schedule_options'] = _schedule.options
templates.env.globals['schedule_label'] = _schedule.label
templates.env.globals['schedule_hint'] = _schedule.hint
templates.env.globals['store_is_open'] = is_open
from ..services.store_hours import product_closed_text as _pct  # noqa: E402
templates.env.globals['product_hours'] = _pct
from ..services.menu3d import visible as _model3d  # noqa: E402
templates.env.globals['model3d'] = _model3d
templates.env.globals['table_label'] = table_orders.label
from ..services.orders import eta_text as _eta_text  # noqa: E402
templates.env.globals['order_eta'] = _eta_text
templates.env.globals['FLEET_LABELS'] = plans.FLEET_LABELS


def initials(name: str | None) -> str:
    """Iniciales para el logo de un comercio sin foto: "Burger Mix" -> "BM"."""
    words = [w for w in (name or '').replace('-', ' ').split() if w[:1].isalnum()]
    return ''.join(w[0] for w in words[:2]).upper() or 'T'


templates.env.filters['initials'] = initials
templates.env.globals['open_text'] = open_text
templates.env.globals['public_name'] = public_name
templates.env.globals['visual'] = visual
templates.env.globals['free_shipping_from'] = logistics.free_shipping_from
from ..services import weight as _weight  # noqa: E402
from ..services import rubro_ui as _rubro_ui  # noqa: E402
from ..services import online_promos as _online_promos  # noqa: E402
from datetime import datetime as _dt, timezone as _tz  # noqa: E402
templates.env.globals['catalog_style'] = _weight.catalog_style
templates.env.globals['rubro_theme'] = _weight.theme
templates.env.globals['weight_preview'] = _weight.preview
templates.env.globals['pickup_info'] = _rubro_ui.pickup  # para retirar: el numero grande y para cuando esta
templates.env.globals['cold_info'] = lambda o: _rubro_ui.cold(o, _dt.now(_tz.utc))  # heladeria en camino: hace cuanto salio
templates.env.globals['weight_label'] = _weight.label
templates.env.globals['unit_price_text'] = _weight.unit_price_text
templates.env.globals['rubro_look'] = _weight.look
from ..services.ill import ill as _ill, ill_url as _ill_url  # noqa: E402
templates.env.globals['ill'] = _ill
templates.env.globals['ill_url'] = _ill_url


def _store_coupons():
    from ..db import SessionLocal
    from ..services import coupons
    with SessionLocal() as db:
        return coupons.offers(db)


def _store_coupon(store_id: int):
    from ..db import SessionLocal
    from ..services import coupons
    with SessionLocal() as db:
        return coupons.offer_for(db, store_id)


templates.env.globals['store_coupons'] = _store_coupons  # etiqueta del cupon automatico en las tarjetas (con cache)
templates.env.globals['store_coupon'] = _store_coupon
templates.env.globals['coverage'] = coverage
templates.env.globals['MAP_CENTER'] = settings.map_default_center
templates.env.globals['city_of'] = cities.for_request  # ciudad del visitante (multi-ciudad)
from ..services import seo as _seo
templates.env.globals.update(seo_org=_seo.organization, seo_base=_seo.base, seo_noindex=_seo.noindex, seo_footer_links=_seo.footer_links)
templates.env.globals['multi_city'] = cities.multi_for_templates
templates.env.globals['gtm_id'] = platform_settings.gtm_id  # Google Tag Manager (solo la web pública)
templates.env.filters['km'] = format_km


def _ai_available() -> bool:
    """Para el encabezado: con la configuracion en cache (no abre una sesion de base en cada pagina)."""
    from ..ai import providers
    return providers.configured() and bool(platform_settings.current().get("ai_enabled"))


templates.env.globals['ai_available'] = _ai_available
templates.env.filters['money'] = money
store_open = is_open


def opt_int(value: str | None) -> int | None:
    """Los formularios GET mandan "" para "Todos": eso es "sin filtro", no un error 422."""
    value = (value or "").strip()
    return int(value) if value.isdigit() else None


def opt_decimal(value: str | None) -> Decimal | None:
    try:
        return Decimal((value or "").strip().replace(",", ".")) if (value or "").strip() else None
    except ArithmeticError:
        return None


def get_location(request) -> dict | None:
    return parse_location(request.session.get("loc") or {})


def ctx(request, **kwargs): return {"request": request, "loc": get_location(request), **kwargs}


def get_favorites(request) -> set[int]:
    return set(request.session.get("favorites", []))


def not_found(request, message='No encontramos lo que buscás.'):
    return templates.TemplateResponse(request, 'public/404.html', ctx(request, message=message), status_code=404)


def menu_groups(products, sections, categories):
    """Agrupa el menu una sola vez en Python: [(ancla, titulo, productos), ...].

    Con secciones propias del local se agrupa por seccion; si no, por categoria global.
    Los productos sin grupo van a "Otros"; los de una seccion/categoria inactiva no se muestran.
    """
    if sections:
        key, prefix, groups = 'section_id', 'sec', sections
    else:
        key, prefix, groups = 'category_id', 'cat', categories
    by_group = {}
    for p in products:
        by_group.setdefault(getattr(p, key), []).append(p)
    result = [(f'{prefix}-{g.id}', g.name, by_group[g.id]) for g in groups if g.id in by_group]
    if None in by_group:
        result.append((f'{prefix}-otros', 'Otros', by_group[None]))
    return result


@router.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    city = cities.for_request(request, db)
    cid = city.id if city else None
    banners = db.scalars(select(Banner).where(Banner.active).order_by(Banner.display_order, Banner.id)).all()
    cats = db.scalars(select(Category).where(Category.active).order_by(Category.display_order, Category.name)).all()
    stores = db.scalars(select(Store).options(*STORE_CARD).where(plans.visible_clause(), cities.store_clause(cid)).order_by(Store.featured.desc(), Store.name).limit(24)).all()
    store_cats = db.scalars(select(StoreCategory).where(StoreCategory.active).order_by(StoreCategory.name)).all()
    active = select(Product).options(*PRODUCT_CARD).where(Product.status == ProductStatus.ACTIVO, plans.visible_product_clause(), cities.product_clause(cid)).order_by(Product.featured.desc(), Product.display_order)
    promos = db.scalars(active.where(Product.previous_price.is_not(None), Product.previous_price > Product.price).limit(10)).all()
    acct = accounts.from_session(request, db)
    picks = recommendations.recommend(db, acct, cid, get_location(request), get_favorites(request), limit=10)
    # lo más pedido de verdad, sin repetir lo que ya sale en «Ofertas de hoy» y «Recomendado para vos»
    from ..services.bestsellers import best_sellers
    products = best_sellers(db, cid, 12, PRODUCT_CARD, exclude=[p.id for p in promos] + [x.product.id for x in picks])
    comeback = retention.offer(db, acct) if acct else {'reminder': None, 'voucher': None}
    from ..services import upsell
    last = upsell.last_delivered(db, [int(i) for i, _ in request.session.get("orders", [])], acct.id if acct else None)
    again = {'order': last, 'token': order_token(last.id), 'summary': ', '.join(f"{it.quantity}× {it.product_name}" for it in last.items[:3]) + ('…' if len(last.items) > 3 else '')} if last else None
    if again and comeback.get('reminder') and comeback['reminder'].get('order_id') == last.id:
        comeback = {**comeback, 'reminder': None}  # ya está «Pedí de nuevo» con ese mismo pedido
    live = home_live(db, city, stores)
    return templates.TemplateResponse(request, "public/home.html", ctx(request, picks=picks, comeback=comeback, again=again, banners=banners, categories=cats, store_categories=store_cats, stores=stores, promos=promos, products=products, store_open=store_open, deals=deals.max_discounts(db, [s.id for s in stores]), favorites=get_favorites(request), join=join_trappi(db, city), city=city, live=live))


MAP_SPAN = 0.035  # grados alrededor del centro de la ciudad que entran en el mapa del inicio (unos 4 km)


def home_live(db: Session, city, stores) -> dict:
    """Lo que pasa ahora en la ciudad, para el inicio: locales abiertos (primero los que tardan menos), los que abren
    más tarde, cuántos repartidores están conectados y dónde quedan los locales abiertos en el mapa.
    De los repartidores solo se muestra cuántos hay, nunca dónde están."""
    from ..services.store_hours import open_text
    open_now = sorted((s for s in stores if store_open(s)), key=lambda s: (s.prep_minutes, s.name))
    later = [{'store': s, 'text': open_text(s)} for s in stores if not store_open(s)][:6]
    from ..services.live_map import couriers_online
    couriers = couriers_online(db, city)
    pins = []
    if city and city.center_lat is not None:
        for s in open_now:
            if s.lat is None or s.lng is None:
                continue
            x = 50 + (s.lng - city.center_lng) / MAP_SPAN * 50
            y = 50 - (s.lat - city.center_lat) / MAP_SPAN * 50
            if 4 <= x <= 96 and 6 <= y <= 94:
                pins.append({'store': s, 'x': round(x, 1), 'y': round(y, 1)})
    avg = round(sum(s.prep_minutes for s in open_now) / len(open_now)) if open_now else None
    return {'open': open_now, 'later': later, 'couriers': couriers, 'avg': avg, 'pins': pins[:12]}


def join_trappi(db: Session, city=None) -> dict:
    """Boton "Sumá tu comercio": abre WhatsApp con el numero y el mensaje de la configuracion comercial
    (o el contacto de la ciudad). No hay registro publico: el alta la hace el administrador despues de hablar."""
    cfg = platform_settings.get_all(db)
    number = (city.whatsapp if city and city.whatsapp else None) or cfg["platform_whatsapp"]
    link = whatsapp_url(number, cfg["commercial_message"]) if number else None
    return {"open": cfg["new_stores_open"], "link": link if cfg["new_stores_open"] else None}


@router.get("/ciudades", response_class=HTMLResponse)
def city_list(request: Request, db: Session = Depends(get_db)):
    """Elegir la ciudad (solo tiene sentido con mas de una)."""
    return templates.TemplateResponse(request, "public/cities.html", ctx(request, cities=cities.all_cities(db), city=cities.for_request(request, db)))


@router.get("/ciudad/{slug}")
def city_choose(slug: str, request: Request, db: Session = Depends(get_db)):
    city = cities.by_ref(db, slug)
    if not city:
        return not_found(request, "Todavía no estamos en esa ciudad.")
    request.session["city"] = city.slug
    loc = get_location(request)
    if loc and cities.detect(db, loc["lat"], loc["lng"]) not in (None, city):
        request.session.pop("loc", None)  # la ubicacion guardada es de otra ciudad
    return RedirectResponse("/", 303)


@router.get("/tiendas", response_class=HTMLResponse)
def stores(request: Request, q: str | None = None, delivery: bool | None = None, featured: bool | None = None, category_id: str | None = None, sort: str = "",
           promos: bool | None = None, gratis: bool | None = None, db: Session = Depends(get_db)):
    category_id = opt_int(category_id)
    city = cities.for_request(request, db)
    stmt = select(Store).options(*STORE_CARD).where(plans.visible_clause(), cities.store_clause(city.id if city else None))
    if q: stmt = stmt.where(Store.name.ilike(f"%{q}%"))
    if delivery is True: stmt = stmt.where(Store.delivery_enabled.is_(True))
    if featured is True: stmt = stmt.where(Store.featured.is_(True))
    if category_id: stmt = stmt.where(Store.store_category_id == category_id)
    order = {"rapidos": (Store.estimated_minutes, Store.name), "envio": (Store.delivery_cost, Store.name),
             "puntuados": (Store.rating_avg.desc(), Store.rating_count.desc(), Store.name)}.get(sort, (Store.featured.desc(), Store.name))
    stores = db.scalars(stmt.order_by(*order)).all()
    if sort == "rapidos":  # con la demora real: un local "a full" no aparece como rapido
        stores = sorted(stores, key=lambda s: (s.prep_minutes, s.name))
    loc = get_location(request)
    if loc:
        covs = {s.id: logistics.delivery_quote(db, s, loc, precise=False) for s in stores}
        if delivery is True:  # con ubicacion, "con delivery" significa "que llegue hasta aca"
            stores = [s for s in stores if covs[s.id].delivers]
        if sort == "cerca":
            stores.sort(key=lambda s: (covs[s.id].distance is None, covs[s.id].distance or 0))
    discounts = deals.max_discounts(db, [s.id for s in stores])
    if promos is True:  # con productos en oferta
        stores = [s for s in stores if discounts.get(s.id)]
    if gratis is True:  # envío gratis (a tu dirección) o desde un monto
        free = (lambda s: covs[s.id].delivers and covs[s.id].cost is not None and covs[s.id].cost == 0) if loc else (lambda s: s.delivery_enabled and not s.delivery_cost)
        stores = [s for s in stores if free(s) or logistics.free_shipping_from(s) is not None]
    categories = db.scalars(select(StoreCategory).where(StoreCategory.active).order_by(StoreCategory.name)).all()
    return templates.TemplateResponse(request, "public/stores.html", ctx(request, stores=stores, categories=categories, q=q, delivery=delivery, featured=featured, category_id=category_id, sort=sort, promos=promos, gratis=gratis,
        store_open=store_open, deals=discounts, favorites=get_favorites(request)))


@router.get("/tienda/{slug}/compartir.png")
def store_share_image(slug: str, request: Request, db: Session = Depends(get_db)):
    """La imagen que muestran WhatsApp, Instagram y Facebook cuando se comparte el link del local."""
    from ..services import share_card
    s = db.scalar(select(Store).options(joinedload(Store.store_category)).where(Store.slug == slug, plans.visible_clause()))
    if not s:
        return Response(status_code=404)
    png = share_card.render(s, s.store_category.name if s.store_category else None, public_base(request))
    return Response(png, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@router.get("/tienda/{slug}", response_class=HTMLResponse)
def store(slug: str, request: Request, db: Session = Depends(get_db)):
    s = db.scalar(select(Store).options(
        joinedload(Store.store_category), selectinload(Store.hours), selectinload(Store.sections), selectinload(Store.zones),
    ).where(Store.slug == slug, plans.visible_clause()))
    if not s: return not_found(request, "Ese comercio no existe o ya no está disponible.")
    products = db.scalars(
        select(Product).options(joinedload(Product.category), selectinload(Product.modifier_groups))
        .where(Product.store_id == s.id, Product.status == ProductStatus.ACTIVO)
        .order_by(Product.display_order, Product.name)
    ).all()
    sections = [sec for sec in s.sections if sec.active]
    categories = [] if sections else db.scalars(select(Category).where(Category.active).order_by(Category.display_order, Category.name)).all()
    menu = menu_groups(products, sections, categories)
    from ..services import upsell
    popular = upsell.popular(db, s.id, [p for _, _, items in menu for p in items])
    reviews = db.scalars(visible_reviews(s.id).where(Review.comment.is_not(None), Review.comment != "").limit(4)).all() if s.rating_count else []
    from ..services import stamps
    stamp_card = stamps.info(s)
    if stamp_card:
        stamp_card["mine"] = stamps.progress(db, s, accounts.from_session(request, db))
    store_city = s.city or cities.for_request(request, db)
    store_jsonld = _seo.store(s, _seo.base(request), store_city)
    response = templates.TemplateResponse(request, "public/store.html", ctx(request, store=s, store_jsonld=store_jsonld, store_city=store_city, promos=_online_promos.badges(db, s), menu=menu, products=products, reviews=reviews, store_open=store_open, favorites=get_favorites(request), share_base=public_base(request), stamp_card=stamp_card, popular=popular,
        table=table_orders.current(request, db, s.id)))
    if s.ar_enabled:
        from ..csp import with_3d_viewer
        with_3d_viewer(response)  # el visor del menu en 3D
    return response


def visible_reviews(store_id):
    return select(Review).options(joinedload(Review.order).joinedload(Order.customer)).where(Review.store_id == store_id, Review.hidden.is_(False)).order_by(Review.created_at.desc())


REVIEWS_PER_PAGE = 20


@router.get("/tienda/{slug}/opiniones", response_class=HTMLResponse)
def store_reviews(slug: str, request: Request, page: int = 1, db: Session = Depends(get_db)):
    s = db.scalar(select(Store).where(Store.slug == slug, plans.visible_clause()))
    if not s: return not_found(request, "Ese comercio no existe o ya no está disponible.")
    page = max(1, page)
    summary = rating_summary(db, Review.store_id == s.id, Review.hidden.is_(False))
    reviews = db.scalars(visible_reviews(s.id).offset((page - 1) * REVIEWS_PER_PAGE).limit(REVIEWS_PER_PAGE)).all()
    has_next = summary["count"] > page * REVIEWS_PER_PAGE
    return templates.TemplateResponse(request, "public/reviews.html", ctx(request, store=s, summary=summary, reviews=reviews, page=page, has_next=has_next))


@router.get("/categoria/{slug}", response_class=HTMLResponse)
def category(slug: str, request: Request, q: str | None = None, min_price: str | None = None, max_price: str | None = None, featured: bool | None = None, db: Session = Depends(get_db)):
    min_price, max_price = opt_decimal(min_price), opt_decimal(max_price)
    cat = db.scalar(select(Category).where(Category.slug == slug, Category.active.is_(True)))
    if cat is None:  # "milaneseria" o "milanesería": la misma categoría (las viejas se guardaron con tilde)
        from .admin import safe_slug
        alt = next((c for c in db.scalars(select(Category).where(Category.active.is_(True))) if safe_slug(c.slug) == safe_slug(slug)), None)
        if alt is not None:
            return RedirectResponse(f"/categoria/{quote(alt.slug)}", status_code=301)
    if not cat: return not_found(request, "Esa categoría no existe.")
    city = cities.for_request(request, db)
    stmt = select(Product).options(*PRODUCT_CARD).where(Product.category_id == cat.id, Product.status == ProductStatus.ACTIVO, plans.visible_product_clause(),
                                                       cities.product_clause(city.id if city else None))
    if q: stmt = stmt.where(or_(Product.name.ilike(f"%{q}%"), Product.description.ilike(f"%{q}%")))
    if min_price is not None: stmt = stmt.where(Product.price >= min_price)
    if max_price is not None: stmt = stmt.where(Product.price <= max_price)
    if featured is True: stmt = stmt.where(Product.featured.is_(True))
    products = db.scalars(stmt.order_by(Product.display_order, Product.name)).all()
    return templates.TemplateResponse(request, "public/category.html", ctx(request, category=cat, products=products, q=q, min_price=min_price, max_price=max_price, featured=featured))


@router.get("/buscar", response_class=HTMLResponse)
def search_page(request: Request, q: str = "", db: Session = Depends(get_db)):
    """Busqueda inteligente (errores de tipeo, sinonimos y lenguaje natural): solo resultados reales."""
    q = q.strip()[:100]
    res = None
    if q:
        city = cities.for_request(request, db)
        cid = city.id if city else None
        res = search.run(db, q, cid, get_location(request))
        search.log(db, q, res, cid, 'web')
    stores = res.stores if res else []
    return templates.TemplateResponse(request, "public/search.html", ctx(request, q=q, products=res.products if res else [], stores=stores,
                                      categories=res.categories if res else [], understood=res.query.labels if res else [],
                                      corrected=res.query.corrected if res else None,
                                      suggestion=search.suggestion(db, q, cid) if res is not None and res.empty else None,
                                      store_open=store_open, deals=deals.max_discounts(db, [s.id for s in stores]), favorites=get_favorites(request)))


def checkout_account(request: Request, db: Session):
    """(cuenta, redireccion): con la cuenta obligatoria, sin sesion se manda a ingresar."""
    acct = accounts.from_session(request, db)
    if acct is None and accounts.required(db):
        return None, RedirectResponse("/ingresar?next=/checkout", 303)
    return acct, None


def checkout_page(request: Request, db: Session, cart: dict, acct, error: str | None = None, status_code: int = 200, form: dict | None = None):
    """La pantalla de confirmar pedido. La usan la carga normal y la vuelta con error (asi no se pierde nada)."""
    coupon_code = request.session.get("coupon", "")
    discount = Decimal("0"); coupon_error = None; coupon_auto = False
    if cart["store"]:
        c, discount, coupon_error, coupon_auto = resolve_discount(db, cart, coupon_code, acct, getattr(acct, "phone", "") or "")
        if coupon_error: request.session["coupon"] = ""
        coupon_code = c.code if c else ""
    together = recommendations.bought_together(db, cart["store"].id, [i["product"].id for i in cart["items"]], limit=3) if cart["store"] and cart["items"] else []
    return templates.TemplateResponse(request, "public/checkout.html", ctx(
        request, **cart, together=together, mp_available=bool(cart["store"]) and mercadopago.available_for(db, cart["store"]),
        accepts_transfer=plans.accepts_transfer(cart["store"]), error=error, coupon_code=coupon_code if discount else "", coupon_error=coupon_error,
        coupon_auto=coupon_auto, discount=discount, coupon_discount=discount - cart.get("promo_discount", 0), grand_total=cart["total"] - discount, acct=acct, points=_points_offer(db, cart, discount, acct),
        saved=addresses.for_account(db, acct.id) if acct else [], form=form or {},
        table=table_orders.current(request, db, cart["store"].id) if cart["store"] else None), status_code=status_code)


def _wa_order(request: Request, cart: dict) -> dict | None:
    """El pedido que armo el agente de WhatsApp del local (si el carrito sigue siendo de ese local)."""
    wa = request.session.get("wa_order")
    return wa if isinstance(wa, dict) and cart.get("store") and wa.get("store") == cart["store"].id else None


@router.get("/wa/pedido/{token}")
def whatsapp_order_link(token: str, request: Request, db: Session = Depends(get_db)):
    """Link que manda el agente de WhatsApp: carga el pedido armado en el carrito y lleva a confirmarlo."""
    import json
    from ..ai.wa_tools import read_link
    from ..models import WaConversation
    data = read_link(token)
    conv = db.get(WaConversation, data["c"]) if data else None
    if conv is None or conv.store_id != data["s"]:
        return not_found(request, "Ese link venció. Escribile de nuevo al local por WhatsApp y te manda uno nuevo.")
    try:
        lines = json.loads(conv.cart or "[]"); plan = json.loads(conv.plan or "{}")
    except ValueError:
        lines, plan = [], {}
    if not lines:
        return not_found(request, "Ese pedido ya se hizo o está vacío. Escribile de nuevo al local por WhatsApp.")
    save_cart(request, lines); request.session["coupon"] = ""
    request.session["wa_order"] = {"conv": conv.id, "store": conv.store_id, "delivery_method": plan.get("delivery") or "",
                                   "scheduled_for": plan.get("scheduled_for") or ""}
    return RedirectResponse("/checkout", 303)


@router.get("/plato/{product_id}/3d", response_class=HTMLResponse)
def product_3d(product_id: int, request: Request, db: Session = Depends(get_db)):
    """El plato en 3D a pantalla completa (lo abre la app): girarlo y "Ver en tu mesa" con la camara."""
    from ..csp import with_3d_viewer
    from ..services import menu3d
    p = db.scalar(select(Product).options(joinedload(Product.store)).where(Product.id == product_id))
    if p is None or p.deleted or not menu3d.visible(p) or not plans.is_visible(p.store):
        return not_found(request, "Este plato no tiene vista en 3D.")
    return with_3d_viewer(templates.TemplateResponse(request, "public/plato3d.html", ctx(request, p=p)))


@router.get("/mesa/cuenta", response_class=HTMLResponse)
def table_account(request: Request, n: int = 0, db: Session = Depends(get_db)):
    """La cuenta de la mesa (la sube la caja): lo que se pidió, el total, dividir en partes iguales y llamar al mozo."""
    from ..services import table_tab
    data = request.session.get(table_orders.SESSION_KEY) or {}
    t = table_orders.current(request, db, data.get("store") if isinstance(data, dict) else None)
    if t is None:
        return not_found(request, "Escaneá el QR de tu mesa para ver la cuenta.")
    store = db.get(Store, t.store_id)
    return templates.TemplateResponse(request, "public/table_tab.html", ctx(request, store=store, tab=table_tab.tab_json(db, t, max(0, min(30, n))), people=n,
                                                                            called=request.query_params.get("ok")))


@router.post("/mesa/llamar")
def table_call(request: Request, kind: str = Form(""), db: Session = Depends(get_db)):
    """"Llamar al mozo" / "Pedir la cuenta": la caja lo ve en el salón y le avisamos al local."""
    from ..services import table_tab
    data = request.session.get(table_orders.SESSION_KEY) or {}
    t = table_orders.current(request, db, data.get("store") if isinstance(data, dict) else None)
    if t is None or kind not in table_tab.KINDS:
        return RedirectResponse("/mesa/cuenta", 303)
    _, new = table_tab.call(db, t, kind)
    db.commit()
    if new:
        table_tab.notify(db, t, kind)
    return RedirectResponse(f"/mesa/cuenta?ok={kind}", 303)


@router.get("/mesa/{code}")
def table_qr(code: str, request: Request, db: Session = Depends(get_db)):
    """QR de la mesa: queda anotada la mesa y se abre el menu del local para pedir desde ahi."""
    t = table_orders.by_code(db, code)
    if t is None:
        return not_found(request, "Este QR de mesa ya no está activo. Pedile la carta al mozo.")
    table_orders.remember(request, t)
    return RedirectResponse(f"/tienda/{db.get(Store, t.store_id).slug}", 303)


@router.post("/mesa/salir")
def table_leave(request: Request, db: Session = Depends(get_db)):
    """Ya no esta en el local: vuelve a pedir con envio o retiro."""
    data = request.session.get(table_orders.SESSION_KEY) or {}
    s = db.get(Store, data.get("store")) if isinstance(data, dict) and data.get("store") else None
    table_orders.forget(request)
    return RedirectResponse(f"/tienda/{s.slug}" if s else "/", 303)


@router.get("/checkout", response_class=HTMLResponse)
def checkout(request: Request, db: Session = Depends(get_db)):
    cart = build_cart(db, request)
    acct, go = checkout_account(request, db)
    if go and cart["items"]: return go
    wa = _wa_order(request, cart)
    return checkout_page(request, db, cart, acct, form={"delivery_method": wa["delivery_method"], "scheduled_for": wa["scheduled_for"]} if wa else None)


def _points_offer(db: Session, cart: dict, discount: Decimal, acct) -> dict | None:
    """Puntos Trappi que puede usar (con envío y retirando); None si no hay puntos o no tiene cuenta."""
    if acct is None or not cart.get("store"):
        return None
    pickup = points_preview(db, cart, "retiro", discount, acct)
    delivery = points_preview(db, cart, "delivery", discount, acct) if cart["store"].delivery_enabled else pickup
    voucher = retention.active_voucher(db, acct.id)
    if not pickup["enabled"] and voucher is None:
        return None
    return {"enabled": pickup["enabled"], "balance": pickup["balance"], "delivery": delivery, "pickup": pickup,
            "voucher": voucher, "voucher_delivery": delivery["voucher_discount"], "voucher_pickup": pickup["voucher_discount"]}


@router.post("/checkout/coupon")
def checkout_coupon(request: Request, code: str = Form(""), db: Session = Depends(get_db)):
    cart = build_cart(db, request)
    if cart["store"]:
        acct = accounts.from_session(request, db)
        c, _ = find_coupon(db, cart["store"].id, code, cart["subtotal"], acct, getattr(acct, "phone", "") or "")
        request.session["coupon"] = code.strip().upper() if c else ""
    return RedirectResponse("/checkout", 303)


@router.post("/checkout")
def checkout_post(request: Request, db: Session = Depends(get_db), first_name: str = Form(...), last_name: str = Form(...), phone: str = Form(...), address: str = Form(""), reference: str = Form(""), delivery_method: str = Form(...), notes: str = Form(""), payment_method: str = Form("efectivo"), cash_with: str = Form(""), use_points: str = Form(""), voucher_choice: str = Form(""), use_voucher: str = Form(""), scheduled_for: str = Form(""), call_if_missing: str = Form("")):
    cart = build_cart(db, request)
    if not cart["items"]: return RedirectResponse("/", 303)
    acct, go = checkout_account(request, db)
    if go: return go
    ip = client_ip(request)
    # lo que escribio vuelve a aparecer si hay un error
    typed = {"first_name": first_name, "last_name": last_name, "phone": phone, "address": address, "reference": reference, "notes": notes,
             "payment_method": payment_method, "cash_with": cash_with, "delivery_method": delivery_method, "scheduled_for": scheduled_for}
    if order_limiter.blocked(ip):
        return checkout_page(request, db, cart, acct, "Hiciste muchos pedidos seguidos. Esperá unos minutos y probá de nuevo.", 429, typed)
    wa = _wa_order(request, cart)
    table = None
    if delivery_method == "mesa":  # pedido desde la mesa (QR): la mesa sale de lo que escaneo, no del formulario
        table = table_orders.current(request, db, cart["store"].id if cart["store"] else None)
        if table is None:
            return checkout_page(request, db, cart, acct, "Tu mesa ya no está activa. Escaneá de nuevo el QR de la mesa o elegí envío o retiro.", 400, typed)
    try:
        order = place_order(db, cart, get_location(request), first_name=first_name, last_name=last_name, phone=phone, delivery_method=delivery_method,
                            address=address, reference=reference, notes=notes, coupon_code=request.session.get("coupon", ""),
                            payment_method=payment_method, cash_with=form_float(cash_with), account=acct, origin="whatsapp" if wa else "web", ip=ip,
                            use_points=use_points == "1", use_voucher=use_voucher == "1" or not voucher_choice, scheduled_for=scheduled_for, table=table,
                            call_if_missing=call_if_missing == "1")
    except CheckoutError as exc:
        db.rollback()  # lo que se alcanzo a tocar (por ejemplo el stock) no queda
        return checkout_page(request, db, build_cart(db, request), acct, str(exc), 400, typed)
    if wa:
        from ..models import WaConversation
        from ..services import wa_agent
        conv = db.get(WaConversation, wa["conv"])
        if conv is not None and conv.store_id == order.store_id:
            order.wa_conversation_id = conv.id
            if acct is not None and conv.account_id is None:
                conv.account_id = acct.id
            db.flush()
            wa_agent.order_placed(db, order)
        request.session.pop("wa_order", None)
    db.commit()
    order_limiter.hit(ip)
    token = order_token(order.id)
    request.session["cart"] = []; request.session["coupon"] = ""
    request.session["orders"] = (request.session.get("orders", []) + [[order.id, token]])[-10:]
    if order.payment_method == "mercadopago":
        return RedirectResponse(f"/pedido/{order.id}/pagar?t={token}", 303)
    return RedirectResponse(f"/pedido/{order.id}?t={token}", 303)


def _app_return(url: str) -> str | None:
    """La vuelta a la app después de pagar: solo el esquema propio (trappi://, y Expo Go en desarrollo)."""
    from .accounts_web import allowed_app_redirect
    return url if url and len(url) <= 300 and allowed_app_redirect(url) else None


@router.get("/pedido/{order_id}", response_class=HTMLResponse)
def order_tracking(order_id: int, request: Request, t: str = "", vuelta: str = "", db: Session = Depends(get_db)):
    if not valid_order_token(t, order_id): return not_found(request, "No encontramos ese pedido.")
    order = db.scalar(select(Order).options(joinedload(Order.store), selectinload(Order.items), selectinload(Order.events), joinedload(Order.customer), joinedload(Order.coupon), joinedload(Order.review)).where(Order.id == order_id))
    if not order: return not_found(request, "No encontramos ese pedido.")
    if request.query_params.get("pago") and payments.awaiting_online(order):
        # volvio de Mercado Pago: se pregunta el estado real (por si el aviso todavia no llego)
        try:
            mercadopago.reconcile(db, order); db.commit()
        except mercadopago.MPError:
            db.rollback()
    back_to_app = _app_return(vuelta) if request.query_params.get("pago") else None
    if back_to_app:
        # pagó desde la app: se cierra la ventana de Mercado Pago y vuelve al pedido (el estado lo lee la app del servidor)
        sep = "&" if "?" in back_to_app else "?"
        return RedirectResponse(f"{back_to_app}{sep}{urlencode({'order': order.id})}", 303)
    return templates.TemplateResponse(request, "public/order_success.html", ctx(request, order=order, to_local=to_local, payments=payments,
        mp_ready=payments.awaiting_online(order) and order.status.value == "PENDIENTE" and mercadopago.available_for(db, order.store), token=t,
        # el PIN solo a quien hizo el pedido (desde ese navegador o con su cuenta): el link de seguimiento lo puede tener el local
        show_pin=_owns_order(request, db, order),
        chat=delivery_safety.chat_open(db, order)[0],  # el chat apagado en el panel no se muestra
        claim=_claim_box(request, db, order)))


def _claim_box(request: Request, db: Session, order: Order) -> dict | None:
    """El reclamo del pedido (si hay) o si todavia se puede reclamar; solo para quien hizo el pedido."""
    from ..services import claims
    if not _owns_order(request, db, order):
        return None
    c = claims.of_order(db, order.id)
    if c is None and not claims.can_claim(order):
        return None
    return {"claim": c, "reasons": claims.REASONS, "resolutions": claims.RESOLUTIONS, "error": request.session.pop("claim_error", None)}


def public_base(request: Request) -> str:
    base = (settings.public_base_url or str(request.base_url)).rstrip("/")
    if settings.is_production and base.startswith("http://"):
        base = "https://" + base[len("http://"):]  # Render termina el HTTPS antes de la app: el request llega como http
    return base


@router.get("/pedido/{order_id}/pagar")
def order_pay(order_id: int, request: Request, t: str = "", vuelta: str = "", db: Session = Depends(get_db)):
    """Manda a pagar a Mercado Pago (crea el link con el Split en el backend).
    vuelta: desde la app, adónde volver al terminar (trappi://pago): la ventana de pago se cierra sola."""
    if not valid_order_token(t, order_id): return not_found(request, "No encontramos ese pedido.")
    order = db.scalar(select(Order).options(joinedload(Order.store), joinedload(Order.customer)).where(Order.id == order_id))
    app_back = _app_return(vuelta)
    back = f"/pedido/{order_id}?t={t}" + (f"&{urlencode({'vuelta': app_back})}" if app_back else "")
    if not order or not payments.awaiting_online(order) or order.status != OrderStatus.PENDIENTE:
        return RedirectResponse(back + ("&pago=1" if app_back else ""), 303)
    try:
        payment = mercadopago.create_preference(db, order, public_base(request), f"{public_base(request)}{back}&pago=1")
        db.commit()
    except mercadopago.MPError as exc:
        db.rollback()
        return templates.TemplateResponse(request, "public/404.html", ctx(request, message=f"No pudimos abrir Mercado Pago: {exc} Probá de nuevo en un momento."), status_code=502)
    return RedirectResponse(payment.checkout_url, 303)


def _owns_order(request: Request, db: Session, order: Order) -> bool:
    """Quien hizo el pedido: desde el mismo navegador o con su cuenta (el link de seguimiento lo puede tener el local)."""
    if any(ref[0] == order.id for ref in request.session.get("orders", [])):
        return True
    acct = accounts.from_session(request, db)
    return acct is not None and order.account_id == acct.id


@router.post("/pedido/{order_id}/peso")
def order_weight_answer(order_id: int, request: Request, t: str = Form(""), accept: str = Form(""), db: Session = Depends(get_db)):
    """Productos por peso: el cliente acepta (o no) el peso real cuando se pasó del margen."""
    from ..services import weight
    order = db.scalar(select(Order).options(joinedload(Order.store), selectinload(Order.items)).where(Order.id == order_id)) if valid_order_token(t, order_id) else None
    if order is None or not _owns_order(request, db, order):
        return not_found(request, "No encontramos ese pedido.")
    try:
        weight.customer_answer(db, order, accept == "1")
    except weight.WeightError:
        db.rollback()
        return RedirectResponse(f"/pedido/{order_id}?t={t}", 303)
    db.commit()
    return RedirectResponse(f"/pedido/{order_id}?t={t}#peso", 303)


@router.post("/pedido/{order_id}/reclamo")
async def order_claim(order_id: int, request: Request, t: str = Form(""), reason: str = Form(""), text: str = Form(""),
                      photo: UploadFile | None = File(None), db: Session = Depends(get_db)):
    from ..services import claims
    back = f"/pedido/{order_id}?t={t}#reclamo"
    order = db.scalar(select(Order).options(joinedload(Order.store), selectinload(Order.events)).where(Order.id == order_id)) if valid_order_token(t, order_id) else None
    if order is None or not _owns_order(request, db, order):
        return not_found(request, "No encontramos ese pedido.")
    raw = await photo.read(claims_max_photo()) if photo is not None and photo.filename else None
    try:
        claims.create(db, order, reason, text, raw)
    except claims.ClaimError as exc:
        db.rollback()
        request.session["claim_error"] = str(exc)
        return RedirectResponse(back, 303)
    db.commit()
    return RedirectResponse(back, 303)


def claims_max_photo() -> int:
    from ..services.delivery_safety import MAX_UPLOAD
    return MAX_UPLOAD + 1


@router.post("/pedido/{order_id}/review")
def order_review(order_id: int, request: Request, t: str = Form(""), rating: int = Form(...), comment: str = Form(""), db: Session = Depends(get_db)):
    back = RedirectResponse(f"/pedido/{order_id}?t={t}#resena", 303)
    order = db.get(Order, order_id) if valid_order_token(t, order_id) else None
    if not order or order.status != OrderStatus.ENTREGADO or order.review or not 1 <= rating <= 5:
        return back
    db.add(Review(order_id=order.id, store_id=order.store_id, rating=rating, comment=comment.strip()[:MAX_TEXT] or None))
    try:
        db.flush()
    except IntegrityError:  # doble envio del formulario: la primera reseña ya quedo guardada
        db.rollback()
        return back
    refresh_store_rating(db, order.store_id)
    from ..services import owner_alerts
    owner_alerts.bad_review(order.store_id, order.id, rating)
    db.commit()
    return back


@router.post("/tienda/{slug}/favorito")
def toggle_favorite(slug: str, request: Request, back: str = Form("/tiendas"), db: Session = Depends(get_db)):
    s = db.scalar(select(Store.id).where(Store.slug == slug))
    if s:
        favs = get_favorites(request)
        favs.symmetric_difference_update({s})
        request.session["favorites"] = list(favs)
    return RedirectResponse(back if back.startswith("/") and not back.startswith("//") and "://" not in back else "/tiendas", 303)


@router.get("/.well-known/assetlinks.json")
def android_asset_links():
    """Le dice a Android que la app de Trappi puede abrir los links de trappi.com.ar (App Links verificados).
    Sin huellas configuradas devuelve una lista vacia: los links siguen abriendo la web."""
    prints = [p.strip().upper() for p in settings.android_app_sha256.split(",") if p.strip()]
    data = [{"relation": ["delegate_permission/common.handle_all_urls"],
             "target": {"namespace": "android_app", "package_name": settings.android_package, "sha256_cert_fingerprints": prints}}] if prints else []
    return JSONResponse(data, headers={"Cache-Control": "public, max-age=3600"})


@router.get("/tareas/pulso")
def pulse(db: Session = Depends(get_db)):
    """Para un cron externo cada ~10 min: despierta el servidor (Render gratis se duerme a los 15 min sin visitas)
    y hace correr los avisos al dueño y las ofertas a repartidores. Es inofensivo: todo lo que corre tiene su propio limite."""
    from ..services import owner_alerts
    owner_alerts.tick(db)
    owner_alerts.background_dispatch()
    return {"ok": True}


@router.post("/tareas/retencion")
def retention_cron(request: Request, db: Session = Depends(get_db)):
    """Para un cron externo (por ejemplo GitHub Actions una vez por dia): manda los recordatorios que correspondan.
    Necesita el header X-Cron-Token igual a RETENTION_CRON_TOKEN (sin esa variable no hace nada)."""
    import hmac
    token = request.headers.get("x-cron-token", "")
    if not settings.retention_cron_token or not hmac.compare_digest(token, settings.retention_cron_token):
        return JSONResponse({"ok": False}, status_code=403)
    r = retention.run(db, public_base(request))
    from ..services import loyalty
    expiring = loyalty.remind_expiring(db)  # "tus puntos vencen el …" (una vez por vencimiento)
    return {"ok": True, "recordatorios": r.candidates, "emails": r.emails, "push": r.pushes, "descuentos": r.vouchers, "puntos_por_vencer": expiring}


@router.get("/novedades/baja", response_class=HTMLResponse)
def marketing_unsubscribe(request: Request, t: str = "", db: Session = Depends(get_db)):
    """Link de los emails de novedades: deja de recibirlas sin tener que entrar."""
    from ..models import ClientAccount
    aid = retention.account_from_token(t)
    acct = db.get(ClientAccount, aid) if aid else None
    if acct is None:
        return not_found(request, "Ese link no es válido.")
    acct.marketing_opt_in = False
    db.commit()
    return templates.TemplateResponse(request, "public/message.html", ctx(request, title="Listo", message="No te vamos a mandar más novedades ni promociones. Lo podés volver a prender cuando quieras desde Mi cuenta."))


SERVICE_WORKER = """
// Trappi en la web: se puede instalar en el celular, muestra una pantalla sin conexion y recibe los avisos del pedido.
// No guarda paginas ni datos: todo viene siempre del servidor (solo la pantalla "sin conexion").
const OFFLINE = '/sin-conexion';
self.addEventListener('install', e => { e.waitUntil(caches.open('trappi-v1').then(c => c.add(OFFLINE)).catch(() => {})); self.skipWaiting(); });
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== 'GET' || r.mode !== 'navigate' || u.origin !== location.origin || u.pathname.startsWith('/admin/') || u.pathname.startsWith('/api/')) return;
  e.respondWith(fetch(r).catch(() => caches.match(OFFLINE)));
});
self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = { body: e.data && e.data.text() }; }
  e.waitUntil(self.registration.showNotification(d.title || 'Trappi', {
    body: d.body || '', tag: d.tag || 'trappi', renotify: true, icon: '/static/icons/trappi-192.png', badge: '/static/icons/trappi-192.png',
    data: { url: d.url || '/mis-pedidos' } }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || '/mis-pedidos';
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
    const win = list.find(c => new URL(c.url).pathname === new URL(url, location.origin).pathname);
    return win ? win.focus() : self.clients.openWindow(url);
  }));
});
"""


@router.get("/sw.js")
def service_worker():
    return Response(SERVICE_WORKER, media_type="application/javascript", headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})


@router.get("/sin-conexion", response_class=HTMLResponse)
def offline_page():
    return HTMLResponse('<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                        '<title>Sin conexión — Trappi</title><body style="font-family:system-ui,sans-serif;background:#F7F5FB;color:#1E1433;display:grid;place-items:center;min-height:90vh;margin:0">'
                        '<div style="text-align:center;padding:24px;max-width:360px"><div style="width:64px;height:64px;border-radius:16px;background:#6C2BD9;color:#fff;'
                        'display:grid;place-items:center;font:800 34px system-ui;margin:0 auto 16px">T</div><h1 style="font-size:22px">Estás sin conexión</h1>'
                        '<p style="color:#5E6676">Revisá el wifi o los datos y probá de nuevo. Tus pedidos siguen en curso.</p>'
                        '<button onclick="location.reload()" style="background:#6C2BD9;color:#fff;border:0;border-radius:12px;padding:12px 20px;font:700 15px system-ui">Reintentar</button></div></body></html>')


@router.get("/push/clave")
def push_public_key(db: Session = Depends(get_db)):
    from ..services import webpush
    return {"key": webpush.vapid_keys(db)[1]}


@router.post("/pedido/{order_id}/avisos")
async def order_push_subscribe(order_id: int, request: Request, db: Session = Depends(get_db)):
    """El cliente toca "Avisarme" en el seguimiento: le llegan los cambios de estado al celular (gratis)."""
    from ..services import client_push, webpush
    try:
        body = await request.json()
        t, sub = str(body.get("t") or ""), body.get("subscription") or {}
        endpoint, keys = str(sub["endpoint"])[:1000], sub.get("keys") or {}
        p256dh, auth = str(keys["p256dh"])[:255], str(keys["auth"])[:255]
        if len(webpush.unb64u(p256dh)) != 65 or len(webpush.unb64u(auth)) != 16: raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError):
        return JSONResponse({"ok": False, "error": "Este navegador no es compatible con los avisos."}, status_code=400)
    order = db.get(Order, order_id) if valid_order_token(t, order_id) else None
    if order is None or not _owns_order(request, db, order):
        return JSONResponse({"ok": False, "error": "No encontramos ese pedido."}, status_code=404)
    if order.status in (OrderStatus.ENTREGADO, OrderStatus.CANCELADO):
        return JSONResponse({"ok": False, "error": "Este pedido ya terminó."}, status_code=400)
    if not webpush.allowed_endpoint(endpoint):
        return JSONResponse({"ok": False, "error": "Este navegador no es compatible con los avisos."}, status_code=400)
    try:
        client_push.subscribe(db, order, endpoint, p256dh, auth)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    db.commit()
    return {"ok": True}


@router.get("/resumen-semanal/baja", response_class=HTMLResponse)
def weekly_unsubscribe(request: Request, t: str = "", db: Session = Depends(get_db)):
    """Link del mail del resumen semanal: el local deja de recibirlo (se vuelve a prender en Comandas → Avisos)."""
    from ..services import weekly_report
    sid = weekly_report.store_from_token(t)
    s = db.get(Store, sid) if sid else None
    if s is None:
        return not_found(request, "Ese link no es válido.")
    s.weekly_report = False
    db.commit()
    return templates.TemplateResponse(request, "public/message.html", ctx(request, title="Listo", message=f"{s.name} no va a recibir más el resumen semanal. Lo podés volver a prender en Comandas → Avisos."))


@router.get("/favoritos", response_class=HTMLResponse)
def favorites_page(request: Request, db: Session = Depends(get_db)):
    favs = get_favorites(request)
    stores = db.scalars(select(Store).options(*STORE_CARD).where(Store.id.in_(favs))).all() if favs else []
    return templates.TemplateResponse(request, "public/favorites.html", ctx(request, stores=stores, store_open=store_open, deals=deals.max_discounts(db, [s.id for s in stores]), favorites=favs))


@router.get("/mis-pedidos", response_class=HTMLResponse)
def my_orders(request: Request, db: Session = Depends(get_db)):
    tokens = {int(i): t for i, t in request.session.get("orders", [])}
    acct = accounts.from_session(request, db)
    if acct:  # con cuenta: tambien los pedidos hechos desde otros dispositivos
        for oid in db.scalars(select(Order.id).where(Order.account_id == acct.id).order_by(Order.id.desc()).limit(50)):
            tokens.setdefault(oid, order_token(oid))
    orders = db.scalars(select(Order).options(joinedload(Order.store), selectinload(Order.items), joinedload(Order.review)).where(Order.id.in_(tokens.keys())).order_by(Order.created_at.desc())).all() if tokens else []
    return templates.TemplateResponse(request, "public/my_orders.html", ctx(request, orders=orders, tokens=tokens))


@router.post("/pedido/{order_id}/repetir")
def order_repeat(order_id: int, request: Request, t: str = Form(""), db: Session = Depends(get_db)):
    order = db.scalar(select(Order).options(selectinload(Order.items), joinedload(Order.store)).where(Order.id == order_id)) if valid_order_token(t, order_id) else None
    if not order: return not_found(request, "No encontramos ese pedido.")
    from ..services import upsell
    cart, skipped = upsell.repeat_lines(db, order)  # con las mismas opciones (si siguen existiendo) y solo lo que sigue a la venta
    if not cart: return RedirectResponse(f"/tienda/{order.store.slug}?repetir=0", 303)
    save_cart(request, cart)
    return RedirectResponse("/checkout" + (f"?faltan={skipped}" if skipped else ""), 303)


@router.get("/asistente", response_class=HTMLResponse)
def assistant_page(request: Request, db: Session = Depends(get_db)):
    from .ai_api import ai_status
    status = ai_status(db)
    if not status["available"]:
        return not_found(request, "El asistente no está disponible en este momento.")
    return templates.TemplateResponse(request, "public/assistant.html", ctx(request, welcome=status["welcome"], acct=accounts.from_session(request, db)))


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots(request: Request):
    return "User-agent: *\n" + "".join(f"Disallow: {p}\n" for p in _seo.ROBOTS_DISALLOW) + f"Sitemap: {_seo.base(request)}/sitemap.xml\n"


@router.get("/sitemap.xml")
def sitemap(request: Request, db: Session = Depends(get_db)):
    """Todas las páginas que queremos en Google: inicio, delivery por ciudad y rubro, cada local, sumate y la web institucional."""
    base = _seo.base(request)
    urls: list[tuple[str, str | None, str]] = [(f"{base}/", None, "1.0"), (f"{base}/tiendas", None, "0.8"), (f"{base}/sumate", None, "0.7")]
    if not settings.site_host:
        urls += [(f"{base}/nosotros", None, "0.6"), (f"{base}/nosotros/repartidores", None, "0.6"), (f"{base}/nosotros/empresas", None, "0.5")]
    for c in cities.all_cities(db) or ([cities.default(db)] if cities.default(db) else []):
        urls.append((f"{base}/delivery/{c.slug}", None, "0.9"))
        urls += [(f"{base}/delivery/{c.slug}/{r.slug}", None, "0.8") for r, _ in _seo._rubros(db, c.id)]
    for slug, updated in db.execute(select(Store.slug, Store.updated_at).where(plans.visible_clause())).all():
        urls.append((f"{base}/tienda/{slug}", updated.strftime("%Y-%m-%d") if updated else None, "0.8"))
    urls += [(f"{base}/categoria/{quote(slug)}", None, "0.5") for slug in db.scalars(select(Category.slug).where(Category.active)).all()]  # con tilde: %C3%AD
    urls += [(f"{base}/{p}", None, "0.2") for p in ("terminos", "privacidad", "arrepentimiento")]
    body = "".join(f"<url><loc>{escape(u)}</loc>" + (f"<lastmod>{m}</lastmod>" if m else "") + f"<priority>{pr}</priority></url>" for u, m, pr in urls)
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>', media_type="application/xml")


# ---------- llamador: pantalla "pedido listo" para la tele del local ----------

@router.get("/llamador/{code}", response_class=HTMLResponse)
def screen_page(code: str, request: Request, db: Session = Depends(get_db)):
    from ..services import pos_salon
    store = db.scalar(select(Store).where(Store.pos_screen_code == code)) if code else None
    if not store or not pos_salon.has(store, "screen"):
        return not_found(request, "Ese link del llamador no existe o se cambió desde el panel.")
    response = templates.TemplateResponse(request, "public/llamador.html", {"store": store, "code": code, "asset_version": ASSET_VERSION})
    response.headers["X-Robots-Tag"] = "noindex"
    return response


@router.get("/llamador/{code}/data")
def screen_data(code: str, db: Session = Depends(get_db)):
    from ..services import pos_salon
    store = db.scalar(select(Store).where(Store.pos_screen_code == code)) if code else None
    if not store or not pos_salon.has(store, "screen"):
        return JSONResponse({"ok": False}, status_code=404)
    return JSONResponse({"ok": True, **pos_salon.screen_data(db, store)}, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
