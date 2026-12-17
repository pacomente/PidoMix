from pathlib import Path
import csv
import io
import time
from urllib.parse import quote, urlencode
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import and_, case, desc, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload, selectinload
from ..db import get_db
from ..models import Banner, Category, ClientAccount, WithdrawalRequest, Coupon, Courier, Customer, DeliveryZone, ModifierGroup, ModifierOption, Order, OrderEvent, OrderItem, OrderMessage, OrderStatus, Product, ProductStatus, Review, Role, Setting, Store, StoreCategory, StoreHour, StoreSection, StoreStatus, User
from ..services.auth import bump_session, current_user, end_other_sessions, hash_password, start_session, verify_password
from ..services.cloudinary_service import delete, upload
from .public import order_token
from ..services.formatting import money
from ..services.forms import form_float, form_int, required_float
from ..services.geo import MAX_ZONE_KM, parse_location
from ..config import settings
from ..services import platform as platform_settings
from ..services.images import cdn
from ..services.ratelimit import PersistentRateLimiter, client_ip
from ..services.store_hours import LOCAL_TZ, is_open, local_day_start_utc, local_now, to_local
from ..services import coupons as coupons_svc
from ..services import accounts, audit, crypto, csrf, delivery_safety, dispatch, finance, mercadopago, payments, plans, push, totp
from ..services.orders import FINAL, FLOW, STORE_CANCEL_ERROR, advance, allowed_statuses, customer_message, minutes_since, minutes_until, previous, ready_choices, set_status, store_may_cancel
from ..services.reviews import MAX_TEXT as REVIEW_MAX_TEXT, public_name, rating_summary, refresh_store_rating

from ..asset_version import ASSET_VERSION
router = APIRouter()
login_limiter = PersistentRateLimiter('admin-login', limit=5, window_seconds=300)
# X-Forwarded-For lo puede inventar el cliente: ademas de IP+email se limita por cuenta,
# asi rotar el header no permite seguir probando contraseñas contra el mismo email.
account_limiter = PersistentRateLimiter('admin-account', limit=20, window_seconds=900)
# codigos de la verificacion en dos pasos: por usuario, para que no se puedan adivinar
totp_limiter = PersistentRateLimiter('admin-2fa', limit=5, window_seconds=300)
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / 'templates'))
templates.env.filters['cdn'] = cdn
templates.env.globals['platform'] = platform_settings.current  # mapas, mantenimiento (con cache)
templates.env.globals['ASSET_VERSION'] = ASSET_VERSION
templates.env.globals['gtm_id'] = platform_settings.gtm_id  # Google Tag Manager (solo la web pública)
from ..services import weight as _weight  # noqa: E402
templates.env.globals['catalog_style'] = _weight.catalog_style
templates.env.globals['weight_preview'] = _weight.preview
templates.env.globals['weight_label'] = _weight.label
templates.env.globals['weight_margin'] = _weight.margin
templates.env.globals['weight_presets'] = _weight.presets
from ..services.formatting import visual as _visual  # noqa: E402
templates.env.globals.setdefault('visual', _visual)
templates.env.globals['rubro_look'] = _weight.look
from ..services.ill import ill as _ill, ill_url as _ill_url  # noqa: E402
templates.env.globals['ill'] = _ill
templates.env.globals['ill_url'] = _ill_url
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # límite de Cloudinary (plan gratis); al subir se achica y recomprime
ALLOWED_IMAGE_TYPES = {'image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/heic', 'image/heif'}

STATUS_TONE = {
    'ACTIVA': 'good', 'ACTIVO': 'good', 'ENTREGADO': 'good', 'LISTO': 'good',
    'INACTIVA': 'neutral', 'INACTIVO': 'neutral',
    'CERRADA': 'bad', 'CANCELADO': 'bad', 'SIN_STOCK': 'warn',
    'PENDIENTE': 'warn', 'CONFIRMADO': 'accent', 'PREPARANDO': 'accent', 'EN_CAMINO': 'accent',
}


def _human_label(value: str) -> str:
    return str(value).replace('_', ' ').capitalize()


def wa_link(phone, text=None):
    digits = ''.join(ch for ch in (phone or '') if ch.isdigit())
    if not digits: return ''
    if digits.startswith('0'): digits = digits.lstrip('0')
    if len(digits) == 10: digits = '549' + digits  # numero argentino sin codigo de pais (2914556677): WhatsApp lo pide con 549
    return f'https://wa.me/{digits}' + (f'?text={quote(text)}' if text else '')


from ..services import seo as _seo
templates.env.globals.update(seo_base=_seo.base, seo_noindex=_seo.noindex, seo_footer_links=_seo.footer_links)
templates.env.globals['advance'] = advance
templates.env.globals['previous_status'] = previous
templates.env.globals['customer_message'] = customer_message
templates.env.globals['store_may_cancel'] = store_may_cancel
templates.env.globals['minutes_since'] = minutes_since
templates.env.globals['minutes_until'] = minutes_until
templates.env.globals['ready_choices'] = ready_choices
templates.env.globals['wa_link'] = wa_link
templates.env.globals['public_name'] = public_name
templates.env.globals['store_is_open'] = is_open
templates.env.globals['payments'] = payments
templates.env.globals['pickup_info'] = dispatch.pickup_info
templates.env.filters['tone'] = lambda v: STATUS_TONE.get(str(v), 'neutral')
templates.env.filters['human'] = _human_label


templates.env.globals['csrf_input'] = csrf.csrf_input
templates.env.globals['csrf_meta'] = csrf.csrf_meta
templates.env.filters['money'] = money


def auth(request, db):
    u = current_user(request, db)
    if not (u and u.active and u.role in (Role.SUPERADMIN, Role.STORE_ADMIN, Role.STORE_STAFF)):
        return None
    # multi-ciudad: el superadmin puede mirar una sola ciudad (se elige en el menu); los locales ven lo suyo
    u.city_filter = request.session.get('admin_city') if u.role == Role.SUPERADMIN else None
    return u


def city_filter(u) -> int | None:
    return getattr(u, 'city_filter', None)


def stores_in_city(city_id: int):
    return select(Store.id).where(Store.city_id == city_id)


def safe_next(value: str | None) -> str:
    """Destino despues del login: solo rutas internas del panel (evita redirecciones abiertas)."""
    return value if value and value.startswith('/admin') and not value.startswith('/admin/login') and '//' not in value and '\\' not in value else '/admin'


# lo unico que puede usar el superadmin mientras no active la verificacion en dos pasos obligatoria
TWO_FACTOR_SETUP_PATHS = ('/admin/account/2fa', '/admin/logout')


def must_setup_2fa(u) -> bool:
    return u.role == Role.SUPERADMIN and settings.require_admin_2fa and not totp.enabled(u)


# lo unico que puede usar el personal del local (cocina, mostrador): ni plata, ni precios, ni configuracion
STAFF_PATHS = ('/admin/comandas', '/admin/orders', '/admin/account', '/admin/logout', '/admin/ayuda')


def guard(request, db):
    u = auth(request, db)
    if u is None:
        other = current_user(request, db)
        if other and other.active and other.role == Role.RIDE_ADMIN:
            return RedirectResponse('/admin/empresa', 303)  # las empresas de viajes tienen su propio panel
    if u:
        if must_setup_2fa(u) and not request.url.path.startswith(TWO_FACTOR_SETUP_PATHS):
            return RedirectResponse('/admin/account/2fa', 303)
        if u.role == Role.STORE_STAFF and not request.url.path.startswith(STAFF_PATHS):
            return RedirectResponse('/admin/comandas', 303)  # el personal solo ve comandas y pedidos
        return u
    # el formulario de login no tiene action: al enviarse conserva ?next= y vuelve a esta pantalla
    nxt = request.url.path if request.method == 'GET' and request.url.path not in ('/admin', '/admin/') else ''
    if nxt and request.url.query:
        nxt += '?' + request.url.query  # p. ej. la vuelta de Mercado Pago trae ?code=&state=: sin esto se pierden
    return RedirectResponse('/admin/login' + (f'?{urlencode({"next": nxt})}' if nxt else ''), 303)


async def form_data(request: Request):
    return await request.form()


def can_manage_store(user, store_id):
    return user.role == Role.SUPERADMIN or user.store_id == store_id


def image_upload(file: UploadFile | None, folder: str, db: Session | None = None, keep_background: bool = False, request: Request | None = None):
    """Sube la imagen. Con la configuracion de "IA para comercios": la mejora (luz, color, nitidez) y, en fotos de
    productos, le pone fondo blanco (si Cloudinary puede; si no, queda la foto mejorada)."""
    if not file or not file.filename:
        return None, None
    if file.content_type not in ALLOWED_IMAGE_TYPES:
        raise ValueError('Formato de imagen no permitido.')
    content = file.file.read(MAX_IMAGE_BYTES + 1)
    if len(content) > MAX_IMAGE_BYTES:
        raise ValueError('La imagen supera el máximo de 10 MB.')
    cfg = platform_settings.get_all(db) if db is not None else {}
    url, pid = upload(content, folder, enhance=bool(cfg.get('photo_enhance')))
    if folder == 'pidomix/products' and cfg.get('photo_white_bg') and not keep_background:
        from ..services.cloudinary_service import explain, with_white_background
        white, reason = with_white_background(url, pid)
        if white:
            url = white
        elif request is not None:  # la foto se guarda igual; se avisa por que no quedo con fondo blanco
            request.session['white_bg_error'] = explain(reason)[:300]
    return url, pid


def _cost(raw):
    """Precio de costo del formulario: vacío = sin cargar; nunca negativo."""
    value = form_float(raw)
    return None if value is None else max(0, value)


def safe_slug(value: str) -> str:
    """Para la dirección web: sin tildes ni eñes ("Milanesería" -> "milaneseria"), en minúscula y con guiones."""
    import unicodedata
    plain = unicodedata.normalize('NFKD', value).encode('ascii', 'ignore').decode()
    return '-'.join(''.join(c if c.isalnum() else ' ' for c in plain.lower()).split())


@router.get('/login', response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request, 'admin/login.html')


@router.post('/login')
def login(request: Request, email: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    ip = client_ip(request)
    account = email.strip().lower()
    key = f'{ip}|{account}'
    if login_limiter.blocked(key) or account_limiter.blocked(account):
        return templates.TemplateResponse(request, 'admin/login.html', {'error': 'Demasiados intentos. Esperá unos minutos e intentá de nuevo.'}, status_code=429)
    u = db.scalar(select(User).where(User.email == email.strip().lower()))
    if not u or not u.active or not verify_password(password, u.password_hash):
        login_limiter.hit(key); account_limiter.hit(account)
        return templates.TemplateResponse(request, 'admin/login.html', {'error': 'Email o contraseña incorrectos.'}, status_code=401)
    login_limiter.reset(key); account_limiter.reset(account)
    nxt = safe_next(request.query_params.get('next'))
    if totp.enabled(u):
        # falta el segundo paso: la sesion todavia no tiene usuario
        request.session.clear()
        request.session['2fa'] = {'uid': u.id, 'at': int(time.time()), 'next': nxt}
        return RedirectResponse('/admin/login/2fa', 303)
    start_session(request, u)
    if u.role == Role.RIDE_ADMIN:
        return RedirectResponse('/admin/empresa', 303)
    return RedirectResponse('/admin/account/2fa' if must_setup_2fa(u) else nxt, 303)


TWO_FACTOR_WINDOW = 300  # segundos para poner el codigo despues de la contrasena


def _pending_2fa(request, db):
    data = request.session.get('2fa') or {}
    if not data or time.time() - float(data.get('at') or 0) > TWO_FACTOR_WINDOW:
        return None, data
    u = db.get(User, data.get('uid'))
    return (u if u and u.active and totp.enabled(u) else None), data


@router.get('/login/2fa', response_class=HTMLResponse)
def login_2fa_page(request: Request, db: Session = Depends(get_db)):
    u, _ = _pending_2fa(request, db)
    if not u:
        request.session.pop('2fa', None)
        return RedirectResponse('/admin/login', 303)
    return templates.TemplateResponse(request, 'admin/login_2fa.html', {})


@router.post('/login/2fa')
def login_2fa(request: Request, code: str = Form(''), db: Session = Depends(get_db)):
    u, data = _pending_2fa(request, db)
    if not u:
        request.session.pop('2fa', None)
        return templates.TemplateResponse(request, 'admin/login.html', {'error': 'Pasó mucho tiempo. Volvé a poner tu email y contraseña.'}, status_code=401)
    key = str(u.id)
    if totp_limiter.blocked(key):
        return templates.TemplateResponse(request, 'admin/login_2fa.html', {'error': 'Demasiados códigos incorrectos. Esperá unos minutos.'}, status_code=429)
    code = (code or '').strip()
    used_recovery = False
    ok = totp.check_user(u, code)
    if not ok and len(code) > totp.DIGITS:
        ok = used_recovery = totp.use_recovery_code(u, code)
    if not ok:
        totp_limiter.hit(key)
        return templates.TemplateResponse(request, 'admin/login_2fa.html', {'error': 'Código incorrecto o ya usado.'}, status_code=401)
    totp_limiter.reset(key)
    if used_recovery:
        audit.log(db, 'user.2fa.recovery_code', 'user', u.id, user=u, new={'left': totp.recovery_left(u)}, ip=client_ip(request))
    db.commit()
    start_session(request, u)
    if used_recovery:
        request.session['account_flash'] = ['error', f'Entraste con un código de recuperación. Te quedan {totp.recovery_left(u)}. Si perdiste el celular, volvé a configurar la verificación.']
        return RedirectResponse('/admin/account', 303)
    return RedirectResponse(safe_next(data.get('next')), 303)


@router.get('/account', response_class=HTMLResponse)
def account(request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    return templates.TemplateResponse(request, 'admin/account.html', {
        'user': u, 'two_factor': totp.enabled(u), 'recovery_left': totp.recovery_left(u), 'two_factor_required': u.role == Role.SUPERADMIN and settings.require_admin_2fa,
        'recovery_codes': request.session.pop('recovery_codes', None), 'flash': request.session.pop('account_flash', None)})


@router.post('/account/password')
def account_password(request: Request, current: str = Form(...), new: str = Form(...), confirm: str = Form(...), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if not verify_password(current, u.password_hash): return RedirectResponse('/admin/account?error=pw_current', 303)
    if len(new) < 8 or new != confirm: return RedirectResponse('/admin/account?error=pw_new', 303)
    u.password_hash = hash_password(new)
    end_other_sessions(request, u)  # si alguien tenia la contrasena vieja y estaba adentro, queda afuera
    audit.log(db, 'user.password', 'user', u.id, user=u, ip=client_ip(request))
    db.commit()
    request.session['account_flash'] = ['ok', 'Contraseña cambiada. Se cerraron tus sesiones en otros dispositivos.']
    return RedirectResponse('/admin/account', 303)


@router.post('/account/sessions')
def account_sessions(request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    end_other_sessions(request, u)
    audit.log(db, 'user.sessions.close', 'user', u.id, user=u, ip=client_ip(request))
    db.commit()
    request.session['account_flash'] = ['ok', 'Listo: se cerraron tus sesiones en los otros dispositivos.']
    return RedirectResponse('/admin/account', 303)


@router.get('/account/2fa', response_class=HTMLResponse)
def account_2fa_page(request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if totp.enabled(u):
        return RedirectResponse('/admin/account', 303)
    secret = totp.secret_of(u)
    if not secret:  # secreto nuevo (todavia sin activar) guardado cifrado
        secret = totp.new_secret()
        u.totp_secret_enc = crypto.encrypt(secret)
        db.commit()
    uri = totp.provisioning_uri(secret, u.email)
    return templates.TemplateResponse(request, 'admin/account_2fa.html', {
        'user': u, 'qr': totp.qr_svg(uri), 'secret': totp.group(secret), 'required': must_setup_2fa(u),
        'flash': request.session.pop('account_flash', None)})


@router.post('/account/2fa')
def account_2fa_enable(request: Request, code: str = Form(''), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if totp.enabled(u) or not u.totp_secret_enc:
        return RedirectResponse('/admin/account', 303)
    key = str(u.id)
    if totp_limiter.blocked(key):
        request.session['account_flash'] = ['error', 'Demasiados códigos incorrectos. Esperá unos minutos.']
        return RedirectResponse('/admin/account/2fa', 303)
    if not totp.check_user(u, code):
        totp_limiter.hit(key)
        request.session['account_flash'] = ['error', 'El código no coincide. Fijate que la hora del celular esté bien y probá con el código nuevo.']
        return RedirectResponse('/admin/account/2fa', 303)
    totp_limiter.reset(key)
    u.totp_enabled_at = datetime.utcnow()
    codes = totp.new_recovery_codes(u)
    end_other_sessions(request, u)
    audit.log(db, 'user.2fa.enable', 'user', u.id, user=u, ip=client_ip(request))
    db.commit()
    request.session['recovery_codes'] = codes
    request.session['account_flash'] = ['ok', 'Verificación en dos pasos activada. Guardá los códigos de recuperación.']
    return RedirectResponse('/admin/account', 303)


@router.post('/account/2fa/codigos')
def account_2fa_codes(request: Request, code: str = Form(''), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if not totp.enabled(u) or totp_limiter.blocked(str(u.id)) or not totp.check_user(u, code):
        if totp.enabled(u): totp_limiter.hit(str(u.id))
        request.session['account_flash'] = ['error', 'Código incorrecto: no se generaron códigos nuevos.']
        return RedirectResponse('/admin/account', 303)
    codes = totp.new_recovery_codes(u)
    audit.log(db, 'user.2fa.recovery_new', 'user', u.id, user=u, ip=client_ip(request))
    db.commit()
    request.session['recovery_codes'] = codes
    request.session['account_flash'] = ['ok', 'Códigos de recuperación nuevos. Los anteriores ya no sirven.']
    return RedirectResponse('/admin/account', 303)


@router.post('/account/2fa/desactivar')
def account_2fa_disable(request: Request, password: str = Form(''), code: str = Form(''), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if not totp.enabled(u):
        return RedirectResponse('/admin/account', 303)
    if u.role == Role.SUPERADMIN and settings.require_admin_2fa:
        request.session['account_flash'] = ['error', 'Para el superadmin la verificación en dos pasos es obligatoria.']
        return RedirectResponse('/admin/account', 303)
    if totp_limiter.blocked(str(u.id)) or not verify_password(password, u.password_hash) or not totp.check_user(u, code):
        totp_limiter.hit(str(u.id))
        request.session['account_flash'] = ['error', 'Contraseña o código incorrectos: la verificación sigue activa.']
        return RedirectResponse('/admin/account', 303)
    totp.disable(u)
    end_other_sessions(request, u)
    audit.log(db, 'user.2fa.disable', 'user', u.id, user=u, ip=client_ip(request))
    db.commit()
    request.session['account_flash'] = ['ok', 'Verificación en dos pasos desactivada.']
    return RedirectResponse('/admin/account', 303)


@router.get('/logout')
def logout(request: Request):
    request.session.clear()
    return RedirectResponse('/admin/login', 303)


@router.get('', response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    is_super = u.role == Role.SUPERADMIN
    of = _order_scope(u)  # el local ve lo suyo; el superadmin, la ciudad que esta mirando (o todas)
    valid = Order.status != OrderStatus.CANCELADO
    today, month = local_day_start_utc(), local_day_start_utc(local_now().day - 1)
    in_today, in_month = and_(Order.created_at >= today, valid), and_(Order.created_at >= month, valid)
    # Una sola pasada sobre los pedidos (agregacion condicional) en vez de una consulta por numero.
    today_orders, today_revenue, month_orders, month_revenue, pending, in_progress = db.execute(select(
        func.count(case((in_today, 1))),
        func.coalesce(func.sum(case((in_today, Order.total))), 0),
        func.count(case((in_month, 1))),
        func.coalesce(func.sum(case((in_month, Order.total))), 0),
        func.count(case((Order.status == OrderStatus.PENDIENTE, 1))),
        func.count(case((Order.status.in_([OrderStatus.CONFIRMADO, OrderStatus.PREPARANDO, OrderStatus.LISTO, OrderStatus.EN_CAMINO]), 1))),
    ).where(*of)).one()
    stats = {
        'today_orders': today_orders, 'today_revenue': today_revenue, 'pending': pending, 'in_progress': in_progress,
        'month_revenue': month_revenue, 'avg_ticket': (Decimal(month_revenue) / month_orders) if month_orders else 0,
        'products': db.scalar(select(func.count(Product.id)).where(Product.deleted.is_(False), *([] if is_super else [Product.store_id == u.store_id]))) or 0,
        'stores': (db.scalar(select(func.count(Store.id))) or 0) if is_super else 1,
        'customers': (db.scalar(select(func.count(Customer.id))) or 0) if is_super else (db.scalar(select(func.count(func.distinct(Order.customer_id))).where(*of)) or 0),
    }
    top = db.execute(select(OrderItem.product_name, func.sum(OrderItem.quantity).label('qty'), func.sum(OrderItem.quantity * OrderItem.unit_price).label('amount')).join(Order, Order.id == OrderItem.order_id).where(Order.created_at >= month, valid, *of).group_by(OrderItem.product_name).order_by(desc('qty')).limit(5)).all()
    recent = db.scalars(select(Order).options(joinedload(Order.store), joinedload(Order.customer)).where(*of).order_by(Order.created_at.desc()).limit(6)).all()
    my_store = db.scalar(select(Store).options(selectinload(Store.hours)).where(Store.id == u.store_id)) if not is_super and u.store_id else None
    # ventas de los ultimos 7 dias para el mini grafico
    first_day = (local_now() - timedelta(days=6)).date()
    week = {first_day + timedelta(days=i): Decimal(0) for i in range(7)}
    for created, total in db.execute(select(Order.created_at, Order.total).where(Order.created_at >= local_day_start_utc(6), valid, *of)):
        day = to_local(created).date()
        if day in week: week[day] += Decimal(total)
    peak = max(week.values()) or 1
    weekdays = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom']
    week_series = [{'label': 'Hoy' if d == local_now().date() else weekdays[d.weekday()], 'date': d.strftime('%d/%m'), 'revenue': v, 'pct': int(v * 100 / peak)} for d, v in week.items()]
    losses = None
    if is_super:  # aviso: pedidos de la semana en los que Trappi perdio plata
        from ..services import profit
        week_profit = profit.summarize(db, profit.period('7d'), city_filter(u))
        losses = {'orders': week_profit.total.loss_orders, 'amount': week_profit.total.loss_amount, 'profit': week_profit.net}
    from ..services import merchant_todo
    todo = merchant_todo.for_store(db, my_store) if my_store else []
    signup = None
    if my_store and my_store.account_status == 'pendiente':  # se dio de alta solo: lo que falta para que lo publiquemos
        from ..services import self_signup
        app_row = self_signup.application_of(db, my_store)
        signup = {'checklist': self_signup.checklist(db, my_store), 'requested': bool(app_row and app_row.status == 'lista'),
                  'welcome': request.query_params.get('bienvenido') == '1', 'error': request.session.pop('signup_error', None)}
    share_url = f"{(settings.public_base_url or 'https://trappi.com.ar').rstrip('/')}/tienda/{my_store.slug}" if my_store else None
    # mismo dia de la semana pasada, hasta esta misma hora: para comparar las ventas de hoy
    last_week = db.scalar(select(func.coalesce(func.sum(Order.total), 0)).where(
        Order.created_at >= today - timedelta(days=7), Order.created_at < datetime.utcnow() - timedelta(days=7), valid, *of)) or 0
    stats['vs_last_week'] = round((Decimal(today_revenue) - Decimal(last_week)) * 100 / Decimal(last_week)) if last_week else None
    # la semana contra la anterior, y los horarios fuertes de las ultimas 4 semanas (lo que el dueño mira para armar turnos)
    prev_week = db.scalar(select(func.coalesce(func.sum(Order.total), 0)).where(
        Order.created_at >= local_day_start_utc(13), Order.created_at < local_day_start_utc(6), valid, *of)) or 0
    this_week = sum(week.values())
    stats['week_vs'] = round((Decimal(this_week) - Decimal(prev_week)) * 100 / Decimal(prev_week)) if prev_week else None
    heat = peak_hours([to_local(c) for (c,) in db.execute(select(Order.created_at).where(Order.created_at >= local_day_start_utc(27), valid, *of))])
    return templates.TemplateResponse(request, 'admin/dashboard.html', {'heat': heat, 'user': u, 's': stats, 'top': top, 'recent': recent, 'my_store': my_store, 'week': week_series, 'share_url': share_url,
                                                                        'week_total': sum(week.values()), 'hour': local_now().hour, 'losses': losses, 'todo': todo,
                                                                        'signup': signup, 'live': _live_stages(db, of, today)})


LIVE_STAGES = (('pendiente', 'Para aceptar', (OrderStatus.PENDIENTE,)), ('cocina', 'En cocina', (OrderStatus.CONFIRMADO, OrderStatus.PREPARANDO)),
               ('listo', 'Listos para entregar', (OrderStatus.LISTO,)), ('camino', 'En camino', (OrderStatus.EN_CAMINO,)))


def _live_stages(db: Session, of, today) -> dict:
    """«Ahora en tu local»: los pedidos abiertos por etapa (hasta 3 por etapa, del mas viejo al mas nuevo)
    y el tiempo de preparacion de hoy (de aceptado a listo)."""
    from ..services.orders import ready_at
    now = datetime.utcnow()
    orders = db.scalars(select(Order).options(joinedload(Order.customer), joinedload(Order.courier), joinedload(Order.store), selectinload(Order.events))
                        .where(*of, Order.status.in_([st for _, _, sts in LIVE_STAGES for st in sts])).order_by(Order.created_at).limit(200)).all()
    stages = []
    for key, title, sts in LIVE_STAGES:
        rows = []
        mine = [o for o in orders if o.status in sts]
        for o in mine[:3]:
            if key == 'pendiente':
                hint, late = f"hace {minutes_since(o.created_at)}'", minutes_since(o.created_at) >= 3
            elif key == 'cocina':
                left = int((ready_at(o) - now).total_seconds() // 60)
                hint, late = (f"faltan {left}'" if left >= 0 else f"+{-left}' tarde"), left < 0
            elif key == 'listo':
                done = max((e.created_at for e in o.events if e.status == 'LISTO'), default=None)
                hint, late = (f"listo hace {minutes_since(done)}'" if done else 'listo'), False
            else:
                hint, late = (o.courier.name.split()[0] if o.courier else 'en camino'), False
            rows.append({'id': o.id, 'who': o.customer.first_name if o.customer else 'Cliente', 'hint': hint, 'late': late, 'total': o.total})
        stages.append({'key': key, 'title': title, 'count': len(mine), 'rows': rows})
    prep = [(max(e.created_at for e in o.events if e.status == 'LISTO') - o.confirmed_at).total_seconds() / 60
            for o in db.scalars(select(Order).options(selectinload(Order.events)).where(*of, Order.created_at >= today, Order.confirmed_at.is_not(None))).all()
            if any(e.status == 'LISTO' for e in o.events)]
    return {'stages': stages, 'total': len(orders), 'prep': round(sum(prep) / len(prep)) if prep else None}


@router.get('/stores', response_class=HTMLResponse)
def store_list(request: Request, db: Session = Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    stmt=select(Store).options(joinedload(Store.store_category), selectinload(Store.hours), selectinload(Store.admins), selectinload(Store.zones)).order_by(Store.name)
    if u.role != Role.SUPERADMIN: stmt=stmt.where(Store.id==u.store_id)
    elif city_filter(u): stmt=stmt.where(Store.city_id==city_filter(u))
    stores=db.scalars(stmt).all()
    categories=db.scalars(select(StoreCategory).where(StoreCategory.active).order_by(StoreCategory.name)).all()
    return templates.TemplateResponse(request, 'admin/stores.html', {'user':u,'stores':stores,'categories':categories,'today_iso': local_now().date().isoformat()})


@router.post('/stores')
def store_create(request: Request, db: Session = Depends(get_db)):
    """El alta de comercios es una sola: /admin/comercios/nuevo (con plan y acceso)."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    return RedirectResponse('/admin/comercios/nuevo' if u.role == Role.SUPERADMIN else '/admin/stores', 303)


@router.post('/stores/{store_id}/edit')
def store_edit(store_id:int,request:Request,name:str=Form(...),slug:str=Form(...),description:str=Form(''),phone:str=Form(''),whatsapp:str=Form(''),transfer_alias:str=Form(''),address:str=Form(''),store_category_id:str|None=Form(None),delivery_enabled:bool=Form(False),delivery_cost:str=Form('0'),minimum_order:str=Form('0'),estimated_minutes:str=Form('30'),free_shipping_from:str=Form(''),catalog_style:str=Form(''),weight_margin:str=Form(''),featured:bool=Form(False),logo:UploadFile|None=File(None),cover:UploadFile|None=File(None),db:Session=Depends(get_db)):
    store_category_id = form_int(store_category_id); delivery_cost = form_float(delivery_cost, 0); minimum_order = form_float(minimum_order, 0); estimated_minutes = form_int(estimated_minutes, 30)
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    s=db.get(Store,store_id)
    if not s or not can_manage_store(u,store_id): return RedirectResponse('/admin/stores',303)
    slug=safe_slug(slug)
    duplicate=db.scalar(select(Store).where(Store.slug==slug, Store.id!=store_id))
    if duplicate: return RedirectResponse('/admin/stores?error=slug',303)
    try:
        s.name=name.strip(); s.slug=slug; s.description=description.strip(); s.phone=phone.strip(); s.whatsapp=whatsapp.strip(); s.transfer_alias=transfer_alias.strip()[:120] or None; s.address=address.strip(); s.store_category_id=store_category_id
        s.delivery_enabled=delivery_enabled; s.delivery_cost=max(0,delivery_cost); s.minimum_order=max(0,minimum_order); s.estimated_minutes=max(1,estimated_minutes)
        if s.logistics == 'propia':  # envio gratis desde un monto: solo con cadeteria propia (lo regala el local)
            fs = form_float(free_shipping_from, 0); s.free_shipping_from = round(fs, 2) if fs and fs > 0 else None
        s.catalog_style = catalog_style if catalog_style in ('menu', 'grid') else None  # vacio: segun el rubro
        wm = form_int(weight_margin); s.weight_margin = max(0, min(50, wm)) if wm is not None else None  # peso real: % que se ajusta solo
        if u.role == Role.SUPERADMIN: s.featured=featured
        if logo and logo.filename:
            new_url,new_pid=image_upload(logo,'pidomix/stores/logos',db)
            if s.logo_public_id: delete(s.logo_public_id)
            s.logo_url,s.logo_public_id=new_url,new_pid
        if cover and cover.filename:
            new_url,new_pid=image_upload(cover,'pidomix/stores/covers',db)
            if s.cover_public_id: delete(s.cover_public_id)
            s.cover_url,s.cover_public_id=new_url,new_pid
        db.commit()
    except (ValueError, RuntimeError):
        db.rollback(); return RedirectResponse('/admin/stores?error=image',303)
    return RedirectResponse('/admin/stores',303)


@router.get('/stores/{store_id}/zona', response_class=HTMLResponse)
def store_zone(store_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    s = db.scalar(select(Store).options(selectinload(Store.zones)).where(Store.id == store_id))
    if not s or not can_manage_store(u, store_id): return RedirectResponse('/admin/stores', 303)
    zones = [{'max_km': float(z.max_km), 'cost': float(z.cost)} for z in s.zones]
    return templates.TemplateResponse(request, 'admin/store_zone.html', {'user': u, 's': s, 'zones': zones, 'map_center': settings.map_default_center})


@router.post('/stores/{store_id}/zona')
def store_zone_save(store_id: int, request: Request, form=Depends(form_data), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    s = db.scalar(select(Store).options(selectinload(Store.zones)).where(Store.id == store_id))
    if not s or not can_manage_store(u, store_id): return RedirectResponse('/admin/stores', 303)
    back = f'/admin/stores/{store_id}/zona'
    if form.get('clear'):
        s.lat = s.lng = None
        s.zones.clear(); db.commit()
        return RedirectResponse(back + '?ok=1', 303)
    loc = parse_location({'lat': form.get('lat'), 'lng': form.get('lng')})
    if not loc: return RedirectResponse(back + '?error=location', 303)
    tiers = {}
    for km, cost in zip(form.getlist('max_km'), form.getlist('cost')):
        try:
            km_value, cost_value = Decimal(str(km).replace(',', '.')), Decimal(str(form_float(cost, 0)))
        except ArithmeticError:
            continue
        if 0 < km_value <= MAX_ZONE_KM and cost_value >= 0:
            tiers[km_value.quantize(Decimal('0.01'))] = cost_value.quantize(Decimal('0.01'))  # mismo radio dos veces: gana el ultimo
    if not tiers: return RedirectResponse(back + '?error=zones', 303)
    s.lat, s.lng = loc['lat'], loc['lng']
    s.zones.clear(); db.flush()
    s.zones.extend(DeliveryZone(max_km=km, cost=cost) for km, cost in sorted(tiers.items()))
    db.commit()
    return RedirectResponse(back + '?ok=1', 303)


@router.post('/stores/{store_id}/owner')
def store_owner_create(store_id:int,request:Request,owner_email:str=Form(...),owner_password:str=Form(...),db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN or not db.get(Store,store_id): return RedirectResponse('/admin/stores',303)
    owner_email=owner_email.strip().lower()
    if not owner_email or len(owner_password)<8 or db.scalar(select(User).where(User.email==owner_email)):
        return RedirectResponse('/admin/stores?error=owner',303)
    db.add(User(email=owner_email,password_hash=hash_password(owner_password),role=Role.STORE_ADMIN,store_id=store_id)); db.commit()
    return RedirectResponse('/admin/stores?ok=owner_created',303)


@router.post('/stores/{store_id}/toggle')
def store_toggle(store_id:int,request:Request,db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    s=db.get(Store,store_id)
    if not s or not can_manage_store(u,store_id): return RedirectResponse('/admin/stores',303)
    s.status = StoreStatus.INACTIVA if s.status != StoreStatus.INACTIVA else StoreStatus.ACTIVA
    db.commit(); return RedirectResponse('/admin/stores',303)


@router.post('/stores/{store_id}/hours')
def store_hours(store_id: int, request: Request, form=Depends(form_data), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if not can_manage_store(u, store_id) or not db.get(Store, store_id): return RedirectResponse('/admin/stores', 303)
    existing = {h.weekday: h for h in db.scalars(select(StoreHour).where(StoreHour.store_id == store_id))}
    for weekday in range(7):
        op, cl = (form.get(f'd{weekday}_open') or '09:00'), (form.get(f'd{weekday}_close') or '21:00')
        hour = existing.get(weekday)
        if not hour:
            hour = StoreHour(store_id=store_id, weekday=weekday); db.add(hour)
        hour.open_time, hour.close_time, hour.closed = op[:5], cl[:5], form.get(f'd{weekday}_closed') is not None
    db.commit()
    return RedirectResponse('/admin/stores?ok=hours', 303)


@router.post('/stores/{store_id}/demora-real')
def store_real_prep(store_id: int, request: Request, db: Session = Depends(get_db)):
    """Pone como demora la que el local tarda de verdad (medida con sus pedidos)."""
    from ..services import merchant_todo
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    s = db.get(Store, store_id)
    prep = merchant_todo.real_prep(db, s) if s and can_manage_store(u, store_id) else None
    if prep:
        old = s.estimated_minutes
        s.estimated_minutes = prep['suggested']
        audit.log(db, 'store.prep_minutes', 'store', s.id, user=u, old={'minutes': old}, new={'minutes': s.estimated_minutes, 'measured': prep['real']}, ip=client_ip(request))
        db.commit()
    return RedirectResponse('/admin', 303)


@router.post('/stores/{store_id}/cierres')
def store_closures(store_id: int, request: Request, day: str = Form(''), until: str = Form(''), reason: str = Form(''), remove: str = Form(''),
                   db: Session = Depends(get_db)):
    """Dias puntuales cerrado (feriados, vacaciones): ese dia no se puede pedir ni programar."""
    import json
    from datetime import date as _date
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    s = db.get(Store, store_id)
    if not s or not can_manage_store(u, store_id): return RedirectResponse('/admin/stores', 303)
    items = [d for d in s.closures if d['date'] >= local_now().date().isoformat()]  # los pasados se limpian solos
    if remove:
        items = [d for d in items if d['date'] != remove]
    else:
        try:
            first = _date.fromisoformat(day)
            last = _date.fromisoformat(until) if until else first
        except ValueError:
            return RedirectResponse('/admin/stores?error=fecha#horarios', 303)
        if last < first or (last - first).days > 60:
            return RedirectResponse('/admin/stores?error=fecha#horarios', 303)
        have = {d['date'] for d in items}
        while first <= last:
            if first.isoformat() not in have:
                items.append({'date': first.isoformat(), 'reason': reason.strip()[:60] or 'Cerrado'})
            first += timedelta(days=1)
    s.closed_dates = json.dumps(sorted(items, key=lambda d: d['date'])[:120], ensure_ascii=False)
    audit.log(db, 'store.closures', 'store', s.id, user=u, new={'days': len(items)}, ip=client_ip(request))
    db.commit()
    return RedirectResponse('/admin/stores?ok=hours#horarios', 303)


@router.post('/stores/{store_id}/open-close')
def store_open_close(store_id: int, request: Request, back: str = Form('/admin'), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    s = db.get(Store, store_id)
    if s and can_manage_store(u, store_id) and s.status != StoreStatus.INACTIVA:
        s.status = StoreStatus.CERRADA if s.status == StoreStatus.ACTIVA else StoreStatus.ACTIVA; db.commit()
    return RedirectResponse(back if back.startswith('/admin') else '/admin', 303)


@router.get('/store-categories', response_class=HTMLResponse)
def store_categories(request:Request,db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    rows=db.scalars(select(StoreCategory).order_by(StoreCategory.name)).all()
    from ..services import verticals  # los rubros que no son comida van a la sección Tiendas de la app
    tiendas = {c.id: verticals.TIENDA_RUBROS[k] for c in rows if (k := verticals.tienda_key(c))}
    return templates.TemplateResponse(request, 'admin/store_categories.html', {'user':u,'categories':rows,'tiendas':tiendas,
        'tiendas_on': platform_settings.get_all(db).get('tiendas_enabled', True)})


@router.post('/store-categories')
def store_category_create(request:Request,name:str=Form(...),slug:str=Form(...),db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    slug=safe_slug(slug)
    if not db.scalar(select(StoreCategory).where((StoreCategory.slug==slug)|(StoreCategory.name==name.strip()))):
        db.add(StoreCategory(name=name.strip(),slug=slug)); db.commit()
    return RedirectResponse('/admin/store-categories',303)


@router.post('/store-categories/{category_id}/toggle')
def store_category_toggle(category_id:int,request:Request,db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    c=db.get(StoreCategory,category_id)
    if c and u.role==Role.SUPERADMIN: c.active=not c.active; db.commit()
    return RedirectResponse('/admin/store-categories',303)


@router.get('/categories', response_class=HTMLResponse)
def categories(request:Request,db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    rows=db.scalars(select(Category).order_by(Category.display_order,Category.name)).all()
    return templates.TemplateResponse(request, 'admin/categories.html', {'user':u,'categories':rows})


@router.post('/categories')
def category_create(request:Request,name:str=Form(...),slug:str=Form(...),description:str=Form(''),display_order:str=Form('0'),file:UploadFile|None=File(None),db:Session=Depends(get_db)):
    display_order = form_int(display_order, 0)
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    slug=safe_slug(slug)
    if db.scalar(select(Category).where((Category.slug==slug)|(Category.name==name.strip()))): return RedirectResponse('/admin/categories?error=duplicate',303)
    try:
        image_url=image_pid=None
        if file and file.filename: image_url,image_pid=image_upload(file,'pidomix/categories',db)
        db.add(Category(name=name.strip(),slug=slug,description=description.strip(),image_url=image_url,image_public_id=image_pid,display_order=display_order)); db.commit()
    except (ValueError, RuntimeError): db.rollback(); return RedirectResponse('/admin/categories?error=image',303)
    return RedirectResponse('/admin/categories',303)


@router.post('/categories/{category_id}/edit')
def category_edit(category_id:int,request:Request,name:str=Form(...),slug:str=Form(...),description:str=Form(''),display_order:str=Form('0'),file:UploadFile|None=File(None),db:Session=Depends(get_db)):
    display_order = form_int(display_order, 0)
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    c=db.get(Category,category_id)
    if not c: return RedirectResponse('/admin/categories',303)
    slug=safe_slug(slug)
    if db.scalar(select(Category).where(Category.slug==slug,Category.id!=category_id)): return RedirectResponse('/admin/categories?error=duplicate',303)
    try:
        c.name=name.strip(); c.slug=slug; c.description=description.strip(); c.display_order=display_order
        if file and file.filename:
            url,pid=image_upload(file,'pidomix/categories',db)
            if c.image_public_id: delete(c.image_public_id)
            c.image_url,c.image_public_id=url,pid
        db.commit()
    except (ValueError, RuntimeError): db.rollback(); return RedirectResponse('/admin/categories?error=image',303)
    return RedirectResponse('/admin/categories',303)


@router.post('/categories/{category_id}/delete')
def category_delete(category_id:int,request:Request,db:Session=Depends(get_db)):
    """Borra la categoria y su imagen en Cloudinary. Sus productos quedan sin categoria (no se borran)."""
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    c=db.get(Category,category_id)
    if c:
        db.execute(update(Product).where(Product.category_id==c.id).values(category_id=None))
        if c.image_public_id: delete(c.image_public_id)
        db.delete(c); db.commit()
    return RedirectResponse('/admin/categories?ok=deleted',303)


@router.post('/categories/{category_id}/toggle')
def category_toggle(category_id:int,request:Request,db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    c=db.get(Category,category_id)
    if c: c.active=not c.active; db.commit()
    return RedirectResponse('/admin/categories',303)


@router.get('/products', response_class=HTMLResponse)
def products(request:Request,q:str='',db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    stores_stmt=select(Store).order_by(Store.name)
    product_stmt=select(Product).options(joinedload(Product.store),joinedload(Product.category),selectinload(Product.modifier_groups)).order_by(Product.store_id,Product.display_order,Product.name)
    if u.role != Role.SUPERADMIN:
        stores_stmt=stores_stmt.where(Store.id==u.store_id); product_stmt=product_stmt.where(Product.store_id==u.store_id)
    elif city_filter(u):
        stores_stmt=stores_stmt.where(Store.city_id==city_filter(u)); product_stmt=product_stmt.where(Product.store_id.in_(stores_in_city(city_filter(u))))
    product_stmt=product_stmt.where(Product.deleted.is_(False))
    if q.strip(): product_stmt=product_stmt.where(Product.name.ilike(f'%{q.strip()}%'))
    stores=db.scalars(stores_stmt).all(); rows=db.scalars(product_stmt).all(); cats=db.scalars(select(Category).where(Category.active).order_by(Category.name)).all()
    sections=db.scalars(select(StoreSection).where(StoreSection.store_id==u.store_id,StoreSection.active).order_by(StoreSection.display_order)).all() if u.role != Role.SUPERADMIN and u.store_id else []
    return templates.TemplateResponse(request, 'admin/products.html', {'user':u,'products':rows,'stores':stores,'categories':cats,'sections':sections,'q':q,
                                                                       'white_bg_error': request.session.pop('white_bg_error', None),
                                                                       'flash': request.session.pop('products_flash', None)})



def _weight_fields(sold_by_weight: bool, step: str, minimum: str) -> dict:
    """Producto por peso: el precio cargado es por kg; saltos y minimo en gramos (vacios: 250 g)."""
    st = form_int(step) if sold_by_weight else None
    mn = form_int(minimum) if sold_by_weight else None
    return {'sold_by_weight': bool(sold_by_weight), 'weight_step': min(5000, max(10, st)) if st else None,
            'weight_min': min(20000, max(10, mn)) if mn else None}


def _content_fields(amount: str, unit: str) -> dict:
    """Contenido del envase para el precio por litro/kilo ("1 L", "500 g", "12 u"); vacio: no se muestra."""
    a = form_float(amount)
    ok = unit in ('kg', 'g', 'L', 'ml', 'u') and a and a > 0
    return {'content_amount': round(a, 3) if ok else None, 'content_unit': unit if ok else None}


PREP_GROUP = '¿Cómo te lo preparamos?'


def _sync_prep(db, product, text: str) -> None:
    """Opciones de preparación ("Milanesas, Bifes, Entera, Picada"): un grupo de opciones sin costo, elegir una."""
    names = [n.strip()[:80] for n in (text or '').replace('\n', ',').split(',') if n.strip()][:12]
    group = next((g for g in product.modifier_groups if g.name == PREP_GROUP), None)
    if not names:
        if group is not None:
            db.delete(group)
        return
    if group is None:
        group = ModifierGroup(product=product, name=PREP_GROUP, required=False, min_select=0, max_select=1, display_order=-1)
        db.add(group); db.flush()
    current = {o.name: o for o in group.options}
    for i, n in enumerate(names):
        o = current.pop(n, None)
        if o is None:
            group.options.append(ModifierOption(name=n, price_extra=0, display_order=i))
        else:
            o.active, o.display_order = True, i
    for o in current.values():
        o.active = False

@router.post('/products')
def product_create(request:Request,name:str=Form(...),price:str=Form(...),store_id:int=Form(...),category_id:str|None=Form(None),section_id:str|None=Form(None),description:str=Form(''),previous_price:str|None=Form(None),stock:str|None=Form(None),featured:bool=Form(False),display_order:str=Form('0'),file:UploadFile|None=File(None),keep_bg:str=Form(''),barcode:str=Form(''),sold_by_weight:bool=Form(False),weight_step:str=Form(''),weight_min:str=Form(''),content_amount:str=Form(''),content_unit:str=Form(''),prep_options:str=Form(''),cost_price:str|None=Form(None),db:Session=Depends(get_db)):
    price = required_float(price, 'price'); category_id = form_int(category_id); section_id = form_int(section_id); previous_price = form_float(previous_price); stock = form_int(stock); display_order = form_int(display_order, 0)
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if not can_manage_store(u,store_id): return RedirectResponse('/admin/products',303)
    try:
        url=pid=None
        if file and file.filename: url,pid=image_upload(file,'pidomix/products',db,keep_bg=='1',request)
        db.add(Product(name=name.strip(),price=max(0,price),store_id=store_id,category_id=category_id,section_id=section_id,description=description.strip(),previous_price=previous_price, image_url=url,image_public_id=pid,stock=stock,featured=featured,display_order=display_order,barcode=barcode.strip()[:40] or None,**_weight_fields(sold_by_weight,weight_step,weight_min),**_content_fields(content_amount,content_unit),cost_price=_cost(cost_price))); db.commit()
    except (ValueError, RuntimeError): db.rollback(); return RedirectResponse('/admin/products?error=image',303)
    except SQLAlchemyError: db.rollback(); return RedirectResponse('/admin/products?error=db',303)
    return RedirectResponse('/admin/products',303)


@router.post('/products/{product_id}/edit')
def product_edit(product_id:int,request:Request,name:str=Form(...),price:str=Form(...),store_id:int=Form(...),category_id:str|None=Form(None),section_id:str|None=Form(None),description:str=Form(''),previous_price:str|None=Form(None),stock:str|None=Form(None),featured:bool=Form(False),display_order:str=Form('0'),file:UploadFile|None=File(None),keep_bg:str=Form(''),barcode:str=Form(''),sold_by_weight:bool=Form(False),weight_step:str=Form(''),weight_min:str=Form(''),content_amount:str=Form(''),content_unit:str=Form(''),prep_options:str=Form(''),cost_price:str|None=Form(None),db:Session=Depends(get_db)):
    price = required_float(price, 'price'); category_id = form_int(category_id); section_id = form_int(section_id); previous_price = form_float(previous_price); stock = form_int(stock); display_order = form_int(display_order, 0)
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    p=db.get(Product,product_id)
    if not p or p.deleted or not can_manage_store(u,p.store_id) or not can_manage_store(u,store_id): return RedirectResponse('/admin/products',303)
    try:
        p.name=name.strip(); p.price=max(0,price); p.store_id=store_id; p.category_id=category_id; p.section_id=section_id; p.description=description.strip(); p.previous_price=previous_price; p.stock=stock; p.featured=featured; p.display_order=display_order; p.barcode=barcode.strip()[:40] or None
        if cost_price is not None: p.cost_price=_cost(cost_price)  # un formulario sin el campo no lo borra
        for k, v in {**_weight_fields(sold_by_weight,weight_step,weight_min), **_content_fields(content_amount,content_unit)}.items(): setattr(p, k, v)
        _sync_prep(db, p, prep_options)
        if file and file.filename:
            url,pid=image_upload(file,'pidomix/products',db,keep_bg=='1',request)
            if p.image_public_id: delete(p.image_public_id)
            p.image_url,p.image_public_id=url,pid
        db.commit()
    except (ValueError, RuntimeError): db.rollback(); return RedirectResponse('/admin/products?error=image',303)
    except SQLAlchemyError: db.rollback(); return RedirectResponse('/admin/products?error=db',303)
    return RedirectResponse('/admin/products',303)


@router.post('/products/{product_id}/duplicate')
def product_duplicate(product_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    p = db.get(Product, product_id)
    if p and not p.deleted and can_manage_store(u, p.store_id):
        db.add(Product(name=f'{p.name} (copia)'[:180], description=p.description, price=p.price, previous_price=p.previous_price, status=ProductStatus.INACTIVO, stock=p.stock, featured=False, display_order=p.display_order, store_id=p.store_id, category_id=p.category_id)); db.commit()
    return RedirectResponse('/admin/products?ok=duplicated', 303)


ROUNDINGS = {'0': 0, '10': 10, '50': 50, '100': 100}


def _price_plan(db: Session, u, store_id: int | None, section_id: int | None, percent: float, rounding: int):
    """Los productos que toca el cambio de precios y su precio nuevo (redondeado para arriba al multiplo elegido)."""
    import math
    sid = store_id if u.role == Role.SUPERADMIN else u.store_id
    if not sid or not can_manage_store(u, sid):
        return None, []
    stmt = select(Product).options(joinedload(Product.section)).where(Product.store_id == sid, Product.deleted.is_(False))
    if section_id:
        stmt = stmt.where(Product.section_id == section_id)
    factor = Decimal(1) + Decimal(str(percent)) / Decimal(100)
    rows = []
    for p in db.scalars(stmt.order_by(Product.display_order, Product.name)):
        new = Decimal(p.price) * factor
        if rounding:
            new = Decimal(math.ceil(new / rounding) * rounding)
        rows.append((p, Decimal(p.price), max(Decimal(0), new.quantize(Decimal('0.01')))))
    return sid, rows


@router.get('/products/precios', response_class=HTMLResponse)
def products_prices(request: Request, store_id: str = '', section_id: str = '', percent: str = '', rounding: str = '0', db: Session = Depends(get_db)):
    """Subir (o bajar) precios de a muchos, con vista previa antes de guardar."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    sid = form_int(store_id) if u.role == Role.SUPERADMIN else u.store_id
    pct = form_float(percent)
    rnd = ROUNDINGS.get(rounding, 0)
    plan = _price_plan(db, u, sid, form_int(section_id), pct, rnd)[1] if pct and -50 <= pct <= 100 and sid else []
    stores = db.scalars(select(Store).order_by(Store.name)).all() if u.role == Role.SUPERADMIN else []
    sections = db.scalars(select(StoreSection).where(StoreSection.store_id == sid, StoreSection.active).order_by(StoreSection.display_order)).all() if sid else []
    return templates.TemplateResponse(request, 'admin/product_prices.html', {
        'user': u, 'stores': stores, 'sections': sections, 'plan': plan, 'f': {'store_id': sid or '', 'section_id': form_int(section_id) or '',
        'percent': percent, 'rounding': rounding}, 'bad_percent': bool(percent) and not (pct and -50 <= pct <= 100)})


@router.post('/products/precios')
def products_prices_apply(request: Request, store_id: str = Form(''), section_id: str = Form(''), percent: str = Form(...), rounding: str = Form('0'),
                          db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    pct = form_float(percent)
    if not pct or not -50 <= pct <= 100: return RedirectResponse('/admin/products/precios', 303)
    sid, plan = _price_plan(db, u, form_int(store_id), form_int(section_id), pct, ROUNDINGS.get(rounding, 0))
    for p, old, new in plan:
        p.price = new
    if plan:
        audit.log(db, 'product.bulk_price', 'store', sid, user=u, new={'percent': pct, 'section': form_int(section_id), 'rounding': rounding,
                                                                      'products': len(plan)}, ip=client_ip(request))
    db.commit()
    request.session['products_flash'] = f'Listo: se actualizaron {len(plan)} precios.'
    return RedirectResponse('/admin/products', 303)


@router.post('/products/bulk-price')
def products_bulk_price(request: Request, store_id: int = Form(...), percent: str = Form(...), db: Session = Depends(get_db)):
    percent = required_float(percent, 'percent')
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if not can_manage_store(u, store_id) or not -50 <= percent <= 100 or percent == 0: return RedirectResponse('/admin/products?error=percent', 303)
    factor = Decimal(1) + Decimal(str(percent)) / Decimal(100)
    db.execute(update(Product).where(Product.store_id == store_id, Product.deleted.is_(False)).values(price=func.round(Product.price * factor, 2)))
    db.commit()
    return RedirectResponse('/admin/products?ok=prices', 303)


@router.post('/products/{product_id}/quick')
def product_quick(product_id: int, request: Request, price: str = Form(''), stock: str = Form(''), db: Session = Depends(get_db)):
    """Precio y stock editados directo en la tabla de productos (sin abrir el producto)."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return JSONResponse({'ok': False, 'error': 'Tu sesión expiró.'}, status_code=401)
    p = db.get(Product, product_id)
    if not p or p.deleted or not can_manage_store(u, p.store_id):
        return JSONResponse({'ok': False, 'error': 'No encontramos ese producto.'}, status_code=404)
    old = {'price': str(p.price), 'stock': p.stock}
    new_price = form_float(price) if price.strip() else None
    if new_price is not None:
        if new_price <= 0: return JSONResponse({'ok': False, 'error': 'El precio tiene que ser mayor a 0.'}, status_code=400)
        p.price = Decimal(str(new_price)).quantize(Decimal('0.01'))
    if stock.strip() in ('', '-', '—'):
        p.stock = None
    elif stock.strip().isdigit():
        p.stock = int(stock.strip())
    else:
        return JSONResponse({'ok': False, 'error': 'El stock tiene que ser un número (o vacío para sin límite).'}, status_code=400)
    audit.log(db, 'product.quick_edit', 'product', p.id, user=u, old=old, new={'price': str(p.price), 'stock': p.stock}, ip=client_ip(request))
    db.commit()
    return {'ok': True, 'price': float(p.price), 'stock': p.stock}


@router.post('/products/{product_id}/delete')
def product_delete(product_id:int,request:Request,back:str=Form(''),db:Session=Depends(get_db)):
    """El local elimina un producto. Si nunca se vendio se borra; si ya esta en pedidos, se oculta para siempre
    (los pedidos viejos lo siguen mostrando con su nombre y precio)."""
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    p=db.get(Product,product_id)
    if not p or p.deleted or not can_manage_store(u,p.store_id): return RedirectResponse(back if back.startswith('/admin/sections') else '/admin/products',303)
    sold=db.scalar(select(OrderItem.id).where(OrderItem.product_id==p.id).limit(1))
    if p.image_public_id:
        try: delete(p.image_public_id)  # la foto se borra de Cloudinary en los dos casos (los pedidos viejos no la muestran)
        except Exception: pass  # la imagen en Cloudinary no frena el borrado
    if sold:
        p.deleted, p.status, p.featured = True, ProductStatus.INACTIVO, False
        p.image_url = p.image_public_id = None
    else:
        db.delete(p)
    db.commit()
    if back.startswith('/admin/sections'): return RedirectResponse(back + ('&' if '?' in back else '?') + 'ok=product_deleted', 303)
    return RedirectResponse('/admin/products?ok=product_deleted',303)


@router.post('/products/{product_id}/toggle')
def product_toggle(product_id:int,request:Request,db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    p=db.get(Product,product_id)
    if p and not p.deleted and can_manage_store(u,p.store_id): p.status=ProductStatus.INACTIVO if p.status==ProductStatus.ACTIVO else ProductStatus.ACTIVO; db.commit()
    return RedirectResponse('/admin/products',303)


@router.get('/banners', response_class=HTMLResponse)
def banners(request:Request,db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    rows=db.scalars(select(Banner).order_by(Banner.display_order,Banner.id)).all()
    return templates.TemplateResponse(request, 'admin/banners.html', {'user':u,'banners':rows})


@router.post('/banners')
def banner_create(request:Request,file:UploadFile=File(...),title:str=Form(''),subtitle:str=Form(''),button_text:str=Form(''),link:str=Form(''),display_order:str=Form('0'),db:Session=Depends(get_db)):
    display_order = form_int(display_order, 0)
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    try:
        url,pid=image_upload(file,'pidomix/banners',db); db.add(Banner(image_url=url,image_public_id=pid,title=title.strip(),subtitle=subtitle.strip(),button_text=button_text.strip(),link=link.strip(),display_order=display_order)); db.commit()
    except (ValueError, RuntimeError): db.rollback(); return RedirectResponse('/admin/banners?error=image',303)
    return RedirectResponse('/admin/banners',303)


@router.post('/banners/{banner_id}/edit')
def banner_edit(banner_id:int,request:Request,title:str=Form(''),subtitle:str=Form(''),button_text:str=Form(''),link:str=Form(''),display_order:str=Form('0'),file:UploadFile|None=File(None),db:Session=Depends(get_db)):
    display_order = form_int(display_order, 0)
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    b=db.get(Banner,banner_id)
    if not b: return RedirectResponse('/admin/banners',303)
    try:
        b.title=title.strip(); b.subtitle=subtitle.strip(); b.button_text=button_text.strip(); b.link=link.strip(); b.display_order=display_order
        if file and file.filename:
            url,pid=image_upload(file,'pidomix/banners',db)
            if b.image_public_id: delete(b.image_public_id)
            b.image_url,b.image_public_id=url,pid
        db.commit()
    except (ValueError, RuntimeError): db.rollback(); return RedirectResponse('/admin/banners?error=image',303)
    return RedirectResponse('/admin/banners',303)


@router.post('/banners/{banner_id}/delete')
def banner_delete(banner_id:int,request:Request,db:Session=Depends(get_db)):
    """Borra el banner y su imagen en Cloudinary."""
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    b=db.get(Banner,banner_id)
    if b:
        if b.image_public_id: delete(b.image_public_id)
        db.delete(b); db.commit()
    return RedirectResponse('/admin/banners?ok=deleted',303)


@router.post('/banners/{banner_id}/toggle')
def banner_toggle(banner_id:int,request:Request,db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    b=db.get(Banner,banner_id)
    if b: b.active=not b.active; db.commit()
    return RedirectResponse('/admin/banners',303)


def _order_scope(u):
    if u.role != Role.SUPERADMIN:
        return [Order.store_id == u.store_id]
    return [Order.store_id.in_(stores_in_city(city_filter(u)))] if city_filter(u) else []


ORDER_CARD = (joinedload(Order.store), joinedload(Order.customer), selectinload(Order.items), selectinload(Order.events), joinedload(Order.courier))
HISTORY_PER_PAGE = 50


def _history_filters(u, q='', status='', date_from='', date_to='', method=''):
    where = [*_order_scope(u)]
    if method in ('delivery', 'retiro'): where.append(Order.delivery_method == method)
    where.append(Order.status == OrderStatus(status) if status in ('ENTREGADO', 'CANCELADO') else Order.status.in_(FINAL))
    q = q.strip()
    if q:
        term = f'%{q.lstrip("#")}%'
        conds = [Customer.first_name.ilike(term), Customer.last_name.ilike(term), Customer.phone.ilike(term)]
        if q.lstrip('#').isdigit(): conds.append(Order.id == int(q.lstrip('#')))
        where.append(or_(*conds))
    for value, op in ((date_from, '>='), (date_to, '<')):
        try:
            day = datetime.strptime(value, '%Y-%m-%d').replace(tzinfo=LOCAL_TZ)
        except ValueError:
            continue
        if op == '<': day += timedelta(days=1)
        utc = day.astimezone(timezone.utc).replace(tzinfo=None)
        where.append(Order.created_at >= utc if op == '>=' else Order.created_at < utc)
    return where


@router.get('/orders', response_class=HTMLResponse)
def orders(request: Request, q: str = '', status: str = '', date_from: str = '', date_to: str = '', method: str = '', page: int = 1, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    active = db.scalars(select(Order).options(*ORDER_CARD).where(*_order_scope(u), Order.status.not_in(FINAL)).order_by(Order.created_at)).all()
    columns = [(st, [o for o in active if o.status == st]) for st in FLOW[:-1]]
    page = max(1, page)
    where = _history_filters(u, q, status, date_from, date_to, method)
    history = db.scalars(select(Order).outerjoin(Customer, Customer.id == Order.customer_id).options(joinedload(Order.store), joinedload(Order.customer), selectinload(Order.items))
                         .where(*where).order_by(Order.created_at.desc()).offset((page - 1) * HISTORY_PER_PAGE).limit(HISTORY_PER_PAGE + 1)).all()
    has_next = len(history) > HISTORY_PER_PAGE
    filters = {'q': q, 'status': status, 'date_from': date_from, 'date_to': date_to, 'method': method if method in ('delivery', 'retiro') else ''}
    return templates.TemplateResponse(request, 'admin/orders.html', {'user': u, 'columns': columns, 'history': history[:HISTORY_PER_PAGE], 'has_next': has_next, 'page': page, 'filters': filters, 'filtering': any(filters.values()), 'qs': urlencode({k: v for k, v in filters.items() if v}), 'to_local': to_local})


@router.get('/orders/pending')
def orders_pending(request: Request, db: Session = Depends(get_db)):
    u = auth(request, db)
    if not u or must_setup_2fa(u): return JSONResponse({'error': 'auth'}, status_code=401)  # sin los dos pasos obligatorios, nada del panel
    dispatch.tick(db)  # comandas consulta esto cada 10 s: hace avanzar las ofertas a repartidores
    mercadopago.expire_stale_throttled(db)  # y cancela los pedidos online que no se pagaron a tiempo
    if u.role != Role.SUPERADMIN and u.store_id:  # alguien esta mirando los pedidos del local (para el aviso de "abierto sin nadie")
        db.execute(update(Store).where(Store.id == u.store_id, or_(Store.panel_seen_at.is_(None), Store.panel_seen_at < datetime.utcnow() - timedelta(seconds=60)))
                   .values(panel_seen_at=datetime.utcnow()))
        db.commit()
    where = _order_scope(u)
    pending, latest, stamp = db.execute(select(
        func.count(case((Order.status == OrderStatus.PENDIENTE, 1))), func.max(Order.id), func.max(Order.updated_at),
    ).where(*where)).one()
    # un mensaje nuevo del cadete tambien refresca el tablero (aviso en la tarjeta)
    last_msg = db.scalar(select(func.max(OrderMessage.id)).join(Order, Order.id == OrderMessage.order_id).where(
        OrderMessage.thread == 'local', OrderMessage.sender != 'store', *where))
    stamp = f'{stamp or ""}|{last_msg or 0}'
    if u.role != Role.SUPERADMIN and u.store_id:  # ventas de la caja que van a la cocina (tablero de Comandas)
        from ..models import PosSale
        kitchen = db.execute(select(func.count(PosSale.id), func.max(PosSale.kitchen_at)).where(
            PosSale.store_id == u.store_id, PosSale.kitchen.in_(('cocina', 'listo')))).one()
        from ..models import PosKitchenTicket
        tables = db.execute(select(func.count(PosKitchenTicket.id), func.max(PosKitchenTicket.kitchen_at)).where(
            PosKitchenTicket.store_id == u.store_id, PosKitchenTicket.kitchen.in_(('cocina', 'listo')))).one()
        stamp += f'|{kitchen[0]}-{kitchen[1] or ""}|{tables[0]}-{tables[1] or ""}'
    delivery_safety.purge_throttled(db)  # las fotos viejas se borran solas
    # 'stamp' cambia con cualquier pedido nuevo o cambio de estado: el tablero se refresca solo
    return JSONResponse({'pending': pending, 'latest': latest or 0, 'stamp': str(stamp or '')}, headers={'Cache-Control': 'no-store'})


@router.get('/orders/{order_id}', response_class=HTMLResponse)
def order_detail(order_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    o = db.scalar(select(Order).options(*ORDER_CARD, joinedload(Order.coupon), joinedload(Order.review), selectinload(Order.events).joinedload(OrderEvent.user)).where(Order.id == order_id))
    if not o or not can_manage_store(u, o.store_id): return RedirectResponse('/admin/orders', 303)
    timeline = []
    for i, e in enumerate(o.events):
        nxt = o.events[i + 1].created_at if i + 1 < len(o.events) else (None if o.status in FINAL else datetime.utcnow())
        timeline.append({'event': e, 'minutes': minutes_since(e.created_at, nxt) if nxt else None})
    tracking_url = f"{str(request.base_url).rstrip('/')}/pedido/{o.id}?t={order_token(o.id)}"
    chats = {t: delivery_safety.messages(db, o, t, 0, 300) for t in _threads_for(u)}
    return templates.TemplateResponse(request, 'admin/order_detail.html', {'user': u, 'o': o, 'timeline': timeline, 'tracking_url': tracking_url, 'to_local': to_local,
                                                                           'chats': {t: m for t, m in chats.items() if m}})


# ---------- chat con el cadete y fotos del pedido ----------

def _chat_order(request: Request, db: Session, order_id: int):
    u = guard(request, db)
    if isinstance(u, RedirectResponse):
        return None, None
    o = db.get(Order, order_id)
    if not o or not can_manage_store(u, o.store_id):
        return u, None
    return u, o


def _threads_for(u) -> tuple[str, ...]:
    # el local ve su chat con el cadete; Trappi ve los dos (para reclamos)
    return delivery_safety.THREADS if u.role == Role.SUPERADMIN else ('local',)


def _admin_photo_url(o: Order):
    return lambda pid: f'/admin/orders/{o.id}/photos/{pid}'


@router.get('/orders/{order_id}/chat')
def order_chat(order_id: int, request: Request, thread: str = 'local', after: int = 0, db: Session = Depends(get_db)):
    u, o = _chat_order(request, db, order_id)
    if not o or thread not in _threads_for(u):
        return JSONResponse({'ok': False, 'error': 'Chat no encontrado.'}, status_code=404)
    can_read, can_write = delivery_safety.chat_open(db, o)
    return {'ok': True, 'thread': thread, 'can_read': can_read, 'can_write': can_write and thread == 'local', 'me': 'store',
            'courier': o.courier.name if o.courier else None,
            'messages': [delivery_safety.message_json(m, _admin_photo_url(o)) for m in delivery_safety.messages(db, o, thread, after)] if can_read else []}


@router.post('/orders/{order_id}/chat')
async def order_chat_post(order_id: int, request: Request, db: Session = Depends(get_db)):
    u, o = _chat_order(request, db, order_id)
    if not o:
        return JSONResponse({'ok': False, 'error': 'Pedido no encontrado.'}, status_code=404)
    form = await request.form()
    photo = form.get('photo')
    try:
        photo_id = None
        if photo is not None and getattr(photo, 'filename', ''):
            if not delivery_safety.chat_open(db, o)[1]:
                raise delivery_safety.SafetyError('Este chat ya está cerrado.')
            photo_id = delivery_safety.save_photo(db, o, await photo.read(delivery_safety.MAX_UPLOAD + 1), 'chat', 'store').id
        m = delivery_safety.post(db, o, 'local', 'store', str(form.get('text') or ''), photo_id, user_id=u.id)
    except delivery_safety.SafetyError as exc:
        db.rollback()
        return JSONResponse({'ok': False, 'error': str(exc)}, status_code=exc.status)
    db.commit()
    if o.courier is not None:
        push.notify_courier_message(o.courier, o, f'Mensaje de {o.store.name} · pedido #{o.id}', m.text or '📷 Te mandó una foto')
    return {'ok': True, 'message': delivery_safety.message_json(m, _admin_photo_url(o))}


@router.get('/orders/{order_id}/photos/{photo_id}')
def order_photo(order_id: int, photo_id: int, request: Request, db: Session = Depends(get_db)):
    """El local ve las fotos de su chat y la foto de prueba; Trappi, todas las del pedido."""
    u, o = _chat_order(request, db, order_id)
    p = delivery_safety.photo_of(db, o, photo_id) if o else None
    if p is not None and u.role != Role.SUPERADMIN and photo_id != o.proof_photo_id and p.kind != 'reclamo' and db.scalar(select(OrderMessage.id).where(
            OrderMessage.order_id == o.id, OrderMessage.thread == 'local', OrderMessage.photo_id == photo_id).limit(1)) is None:
        p = None
    if p is None:
        return Response('Foto no encontrada', status_code=404)
    return Response(p.content, media_type=p.mime, headers={'Cache-Control': 'private, max-age=3600'})


@router.post('/orders/{order_id}/peso')
async def order_real_weight(order_id: int, request: Request, db: Session = Depends(get_db)):
    """El local carga lo que pesó cada producto por peso; el total lo recalcula el servidor (ver services/weight.py)."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    o = db.scalar(select(Order).options(joinedload(Order.store), selectinload(Order.items)).where(Order.id == order_id))
    if not o or not can_manage_store(u, o.store_id): return RedirectResponse('/admin/orders', 303)
    form = await request.form()
    grams = {int(k[1:]): v for k, v in form.items() if k.startswith('g') and k[1:].isdigit() and str(v).strip()}
    try:
        _weight.set_real(db, o, grams, user=u)
    except _weight.WeightError as exc:
        db.rollback()
        request.session['flash'] = str(exc)
        return RedirectResponse(f'/admin/orders/{order_id}#peso', 303)
    db.commit()
    return RedirectResponse(f'/admin/orders/{order_id}#peso', 303)


@router.post('/orders/{order_id}/status')
def order_status(order_id: int, request: Request, status: OrderStatus = Form(...), back: str = Form('/admin/orders'), resolution: str = Form(''),
                 ready_minutes: str = Form(''), db: Session = Depends(get_db)):
    u = guard(request, db)
    wants_json = request.headers.get('x-requested-with') == 'fetch'
    if isinstance(u, RedirectResponse):
        return JSONResponse({'ok': False, 'error': 'Tu sesión expiró. Volvé a ingresar.'}, status_code=401) if wants_json else u
    order = db.scalar(select(Order).options(selectinload(Order.events)).where(Order.id == order_id))
    error = None
    if order and status == OrderStatus.CANCELADO and u.role != Role.SUPERADMIN and not store_may_cancel(order):
        error = STORE_CANCEL_ERROR
    if not error and order and can_manage_store(u, order.store_id) and status == OrderStatus.CANCELADO and status in allowed_statuses(order):
        # cancelar un pedido que el cadete de Trappi ya retiro: que paso con la plata y el pago del viaje
        if finance.needs_cancel_resolution(order):
            if resolution not in finance.CANCEL_RESOLUTIONS:
                error = 'Elegí qué pasó con la plata que el cadete le pagó al local.'
            elif resolution == 'store_keeps' and u.role != Role.SUPERADMIN:
                error = 'Si el local se queda con la plata, lo tiene que resolver Trappi. Escribinos.'
        if not error:
            try:
                dispatch.cancel_after_pickup(db, order, resolution or None, user=u, ip=client_ip(request))
            except finance.FinanceError as exc:
                error = str(exc)
    if (not error and order and u.role != Role.SUPERADMIN and status in (OrderStatus.EN_CAMINO, OrderStatus.ENTREGADO)
            and order.courier is not None and order.courier.store_id is None and plans.fleet_security(order)):
        # Trappi Delivery: el retiro lo confirma el cadete con el codigo y la entrega con el PIN del cliente
        error = ('Lo marca el cadete de Trappi al cargar el código de retiro que le das.' if status == OrderStatus.EN_CAMINO
                 else 'Lo marca el cadete de Trappi con el PIN del cliente.')
    ok = bool(not error and order and can_manage_store(u, order.store_id) and set_status(order, status, u))
    if not ok:
        db.rollback()
    if ok:
        if status == OrderStatus.CONFIRMADO:  # "listo en X min": el cliente ve esa hora en su pedido
            order.confirmed_at = datetime.utcnow()
            order.ready_minutes = min(180, max(5, int(ready_minutes))) if ready_minutes.isdigit() else None
        if status == OrderStatus.ENTREGADO:  # lo entrego el local (retiro o sin la app): se cobro en ese momento
            payments.mark_paid(order, 'repartidor' if order.courier_id and order.delivery_method == 'delivery' else 'local')
            dispatch.finish_trip(db, order)
        db.commit()
        push.notify_status(db, order)
        dispatch.tick(db)  # al confirmarse un delivery arranca la oferta a repartidores
    if wants_json:
        return JSONResponse({'ok': ok, 'error': None if ok else (error or 'Ese cambio de estado ya no es posible: alguien más actualizó el pedido.')}, status_code=200 if ok else 409)
    back = back if back.startswith('/admin') else '/admin/orders'
    if error:
        request.session['order_error'] = error
    return RedirectResponse(back if ok else f"{back}{'&' if '?' in back else '?'}error=status", 303)


def _csv_safe(v):
    v = '' if v is None else str(v)
    return "'" + v if v[:1] in ('=', '+', '-', '@') else v


@router.get('/reports/export.csv')
def reports_export(request: Request, days: int = 30, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    days = days if days in (7, 14, 30, 90) else 30
    rows = db.scalars(select(Order).options(joinedload(Order.store), joinedload(Order.customer), selectinload(Order.items)).where(Order.created_at >= local_day_start_utc(days - 1), *_order_scope(u)).order_by(Order.created_at.desc())).unique().all()
    # punto y coma y coma decimal: asi lo abre directo el Excel en castellano
    buf = io.StringIO(); w = csv.writer(buf, delimiter=';')
    num = lambda v: '' if v is None else f'{Decimal(v):.2f}'.replace('.', ',')
    w.writerow(['Pedido', 'Fecha', 'Hora', 'Tienda', 'Cliente', 'Telefono', 'Entrega', 'Direccion', 'Productos', 'Subtotal', 'Envio', 'Descuento', 'Total', 'Estado',
                'Plan', 'Comision %', 'Comision', 'Pago cadete', 'Neto comercio', 'Ingreso Trappi'])
    for o in rows:
        c, t = o.customer, to_local(o.created_at)
        w.writerow([o.id, t.strftime('%d/%m/%Y'), t.strftime('%H:%M'), _csv_safe(o.store.name), _csv_safe(f'{c.first_name} {c.last_name}') if c else '', _csv_safe(c.phone) if c else '',
                    'Delivery' if o.delivery_method == 'delivery' else 'Retiro', _csv_safe(o.address),
                    _csv_safe(' + '.join(f'{it.quantity}x {it.product_name}' for it in o.items)), num(o.subtotal), num(o.shipping), num(o.discount), num(o.total), o.status.value,
                    o.plan or '', num(o.commission_rate), num(o.platform_commission or 0), num(o.courier_pay), num(o.store_net), num(o.trappi_income)])
    return Response('\ufeff' + buf.getvalue(), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': f'attachment; filename=trappi-pedidos-{days}d.csv'})


@router.get('/reports', response_class=HTMLResponse)
def reports(request: Request, days: int = 14, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    days = days if days in (7, 14, 30) else 14
    since = local_day_start_utc(days - 1)
    rows = db.execute(select(Order.created_at, Order.total, Order.delivery_method, Order.status).where(Order.created_at >= since, *_order_scope(u))).all()
    first_day = (local_now() - timedelta(days=days - 1)).date()
    by_day = {first_day + timedelta(days=i): [0, Decimal(0)] for i in range(days)}
    delivery = pickup = cancelled = 0
    for created, total, method, status in rows:
        if status == OrderStatus.CANCELADO: cancelled += 1; continue
        slot = by_day.get(to_local(created).date())
        if slot: slot[0] += 1; slot[1] += Decimal(total)
        if method == 'delivery': delivery += 1
        else: pickup += 1
    peak = max((v[1] for v in by_day.values()), default=0) or 1
    series = [{'label': d.strftime('%d/%m'), 'orders': v[0], 'revenue': v[1], 'pct': int(v[1] * 100 / peak)} for d, v in by_day.items()]
    total_orders, total_revenue = sum(x['orders'] for x in series), sum((x['revenue'] for x in series), Decimal(0))
    top = db.execute(select(OrderItem.product_name, func.sum(OrderItem.quantity).label('qty'), func.sum(OrderItem.quantity * OrderItem.unit_price).label('amount')).join(Order, Order.id == OrderItem.order_id).where(Order.created_at >= since, Order.status != OrderStatus.CANCELADO, *_order_scope(u)).group_by(OrderItem.product_name).order_by(desc('qty')).limit(8)).all()
    return templates.TemplateResponse(request, 'admin/reports.html', {'user': u, 'days': days, 'series': series, 'total_orders': total_orders, 'total_revenue': total_revenue, 'avg': (total_revenue / total_orders) if total_orders else 0, 'delivery': delivery, 'pickup': pickup, 'cancelled': cancelled, 'top': top,
                                                                      'heat': peak_hours([to_local(c) for c, _, _, st in rows if st != OrderStatus.CANCELADO])})


HEAT_DAYS = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom']
HEAT_DAYS_FULL = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo']


def peak_hours(moments) -> dict | None:
    """Pedidos por dia de la semana y hora (hora local), para ver cuando reforzar la cocina y los repartidores."""
    if not moments:
        return None
    grid = [[0] * 24 for _ in range(7)]
    for m in moments:
        grid[m.weekday()][m.hour] += 1
    used = [h for h in range(24) if any(grid[d][h] for d in range(7))]
    hours = list(range(min(used), max(used) + 1))
    top = max(((d, h) for d in range(7) for h in hours), key=lambda x: grid[x[0]][x[1]])
    peak = grid[top[0]][top[1]] or 1
    by_day = [sum(r) for r in grid]
    return {'hours': hours, 'rows': [{'day': HEAT_DAYS[d], 'cells': [{'n': grid[d][h], 'pct': int(grid[d][h] * 100 / peak)} for h in hours]} for d in range(7)],
            'top': f'{HEAT_DAYS_FULL[top[0]]} a las {top[1]} h', 'best_day': HEAT_DAYS_FULL[by_day.index(max(by_day))]}


def _coupon_scope(u):
    # los premios personales de la tarjeta de sellos no se listan: se ven en el resumen de la tarjeta
    return [Coupon.account_id.is_(None)] + ([] if u.role == Role.SUPERADMIN else [Coupon.store_id == u.store_id])


@router.post('/coupons/sellos')
def stamps_config(request: Request, on: str = Form(''), goal: str = Form('10'), reward_type: str = Form('percent'), reward_value: str = Form('0'),
                  min_order: str = Form('0'), db: Session = Depends(get_db)):
    """Tarjeta de sellos del local: la paga el local (el premio es un descuento suyo)."""
    from ..services import stamps
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    s = db.get(Store, u.store_id) if u.store_id else None
    if s is None or not can_manage_store(u, s.id): return RedirectResponse('/admin/coupons', 303)
    g, value, minimum = form_int(goal, 10), form_float(reward_value, 0) or 0, form_float(min_order, 0) or 0
    if on == '1':
        if g not in stamps.GOALS or value <= 0 or (reward_type == 'percent' and value > 100) or reward_type not in ('percent', 'fixed'):
            return RedirectResponse('/admin/coupons?error=stamps', 303)
        s.stamps_goal, s.stamps_reward_type, s.stamps_reward_value, s.stamps_min_order = g, reward_type, value, max(0, minimum)
    else:
        s.stamps_goal = None  # apagada: los premios que ya se ganaron siguen valiendo hasta que vencen
    audit.log(db, 'store.stamps', 'store', s.id, user=u, new={'goal': s.stamps_goal, 'type': reward_type, 'value': str(value)}, ip=client_ip(request))
    db.commit()
    return RedirectResponse('/admin/coupons?ok=stamps', 303)


@router.get('/sections', response_class=HTMLResponse)
def sections(request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if u.role != Role.SUPERADMIN and not u.store_id: return RedirectResponse('/admin', 303)
    store_id = u.store_id if u.role != Role.SUPERADMIN else (int(request.query_params.get('store_id')) if request.query_params.get('store_id', '').isdigit() else None)
    stores = db.scalars(select(Store).where(*([Store.city_id == city_filter(u)] if city_filter(u) else [])).order_by(Store.name)).all() if u.role == Role.SUPERADMIN else []
    rows = db.scalars(select(StoreSection).where(StoreSection.store_id == store_id).order_by(StoreSection.display_order, StoreSection.id)).all() if store_id else []
    items = db.scalars(select(Product).where(Product.store_id == store_id, Product.deleted.is_(False)).order_by(Product.display_order, Product.name)).all() if store_id else []
    by_section = {}
    for p in items:
        by_section.setdefault(p.section_id if p.section_id in {r.id for r in rows} else None, []).append(p)
    return templates.TemplateResponse(request, 'admin/sections.html', {'user': u, 'sections': rows, 'stores': stores, 'store_id': store_id,
                                                                       'by_section': by_section, 'ok': request.query_params.get('ok')})


@router.post('/sections/order')
async def sections_order(request: Request, db: Session = Depends(get_db)):
    """Guarda el orden que el local armó arrastrando: secciones y productos (y a qué sección pasó cada uno).
    Body JSON: {"store_id": 1, "sections": [3, 1, 2], "products": {"3": [10, 11], "none": [12]}}"""
    from fastapi.responses import JSONResponse
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return JSONResponse({'ok': False, 'error': 'Tu sesión venció.'}, status_code=401)
    try:
        body = await request.json()
        store_id = u.store_id if u.role != Role.SUPERADMIN else int(body.get('store_id') or 0)
        section_ids = [int(x) for x in body.get('sections') or []]
        groups = {k: [int(x) for x in v] for k, v in (body.get('products') or {}).items()}
    except (ValueError, TypeError, AttributeError):
        return JSONResponse({'ok': False, 'error': 'Datos inválidos.'}, status_code=400)
    if not store_id or not can_manage_store(u, store_id):
        return JSONResponse({'ok': False, 'error': 'No podés editar este menú.'}, status_code=403)
    own_sections = {sec.id: sec for sec in db.scalars(select(StoreSection).where(StoreSection.store_id == store_id)).all()}
    own_products = {p.id: p for p in db.scalars(select(Product).where(Product.store_id == store_id, Product.deleted.is_(False))).all()}
    if any(i not in own_sections for i in section_ids):
        return JSONResponse({'ok': False, 'error': 'Hay una sección que no es de este local.'}, status_code=400)
    for i, sid in enumerate(section_ids):
        own_sections[sid].display_order = (i + 1) * 10
    for key, ids in groups.items():
        target = None if key == 'none' else int(key)
        if target is not None and target not in own_sections:
            return JSONResponse({'ok': False, 'error': 'Hay una sección que no es de este local.'}, status_code=400)
        for i, pid in enumerate(ids):
            p = own_products.get(pid)
            if p is None:
                return JSONResponse({'ok': False, 'error': 'Hay un producto que no es de este local.'}, status_code=400)
            p.section_id, p.display_order = target, (i + 1) * 10
    db.commit()
    return {'ok': True}


@router.post('/sections/{section_id}/horario')
def section_hours(section_id: int, request: Request, available_from: str = Form(''), available_to: str = Form(''), db: Session = Depends(get_db)):
    """Franja horaria de una seccion (desayunos, almuerzo ejecutivo). Las dos vacias: todo el horario del local."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    sec = db.get(StoreSection, section_id)
    if sec and can_manage_store(u, sec.store_id):
        ok = lambda v: len(v) == 5 and v[2] == ':' and v[:2].isdigit() and v[3:].isdigit() and int(v[:2]) < 24 and int(v[3:]) < 60
        a, b = available_from.strip()[:5], available_to.strip()[:5]
        sec.available_from, sec.available_to = (a, b) if ok(a) and ok(b) and a != b else (None, None)
        db.commit()
    back = '/admin/sections' + (f'?store_id={sec.store_id}' if sec and u.role == Role.SUPERADMIN else '')
    return RedirectResponse(back, 303)


@router.post('/sections/{section_id}/rename')
def section_rename(section_id: int, request: Request, name: str = Form(...), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    sec = db.get(StoreSection, section_id)
    if sec and can_manage_store(u, sec.store_id) and name.strip():
        sec.name = name.strip()[:120]; db.commit()
    return RedirectResponse(f'/admin/sections?store_id={sec.store_id}&ok=renamed' if sec else '/admin/sections', 303)


@router.post('/sections/{section_id}/delete')
def section_delete(section_id: int, request: Request, db: Session = Depends(get_db)):
    """Borra la sección. Sus productos no se borran: quedan "Sin sección" (en la tienda salen en "Otros")."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    sec = db.get(StoreSection, section_id)
    if not sec or not can_manage_store(u, sec.store_id): return RedirectResponse('/admin/sections', 303)
    store_id = sec.store_id
    db.execute(update(Product).where(Product.section_id == sec.id).values(section_id=None))
    db.delete(sec); db.commit()
    return RedirectResponse(f'/admin/sections?store_id={store_id}&ok=section_deleted', 303)


@router.post('/sections')
def section_create(request: Request, name: str = Form(...), display_order: str = Form('0'), store_id: str | None = Form(None), db: Session = Depends(get_db)):
    display_order = form_int(display_order, 0); store_id = form_int(store_id)
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    target = store_id if u.role == Role.SUPERADMIN else u.store_id
    if not target or not can_manage_store(u, target): return RedirectResponse('/admin/sections', 303)
    if not display_order:  # la nueva va al final
        display_order = (db.scalar(select(func.max(StoreSection.display_order)).where(StoreSection.store_id == target)) or 0) + 10
    db.add(StoreSection(store_id=target, name=name.strip()[:120], display_order=display_order)); db.commit()
    return RedirectResponse(f'/admin/sections?store_id={target}&ok=1', 303)


@router.post('/sections/{section_id}/toggle')
def section_toggle(section_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    sec = db.get(StoreSection, section_id)
    if sec and can_manage_store(u, sec.store_id): sec.active = not sec.active; db.commit()
    return RedirectResponse(f'/admin/sections?store_id={sec.store_id}' if sec else '/admin/sections', 303)


@router.get('/products/{product_id}/modifiers', response_class=HTMLResponse)
def product_modifiers_page(product_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    p = db.scalar(select(Product).options(selectinload(Product.modifier_groups).selectinload(ModifierGroup.options)).where(Product.id == product_id))
    if not p or p.deleted or not can_manage_store(u, p.store_id): return RedirectResponse('/admin/products', 303)
    return templates.TemplateResponse(request, 'admin/modifiers.html', {'user': u, 'p': p})


@router.post('/products/{product_id}/modifiers')
def modifier_group_create(product_id: int, request: Request, name: str = Form(...), required: bool = Form(False), max_select: str = Form('1'), db: Session = Depends(get_db)):
    max_select = form_int(max_select, 1)
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    p = db.get(Product, product_id)
    if not p or not can_manage_store(u, p.store_id): return RedirectResponse('/admin/products', 303)
    db.add(ModifierGroup(product_id=product_id, name=name.strip(), required=required, min_select=1 if required else 0, max_select=max(1, max_select))); db.commit()
    return RedirectResponse(f'/admin/products/{product_id}/modifiers', 303)


@router.post('/modifier-groups/{group_id}/delete')
def modifier_group_delete(group_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    g = db.get(ModifierGroup, group_id)
    if g and can_manage_store(u, g.product.store_id):
        pid = g.product_id; db.delete(g); db.commit()
        return RedirectResponse(f'/admin/products/{pid}/modifiers', 303)
    return RedirectResponse('/admin/products', 303)


@router.post('/modifier-groups/{group_id}/options')
def modifier_option_create(group_id: int, request: Request, name: str = Form(...), price_extra: str = Form('0'), db: Session = Depends(get_db)):
    price_extra = form_float(price_extra, 0)
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    g = db.get(ModifierGroup, group_id)
    if not g or not can_manage_store(u, g.product.store_id): return RedirectResponse('/admin/products', 303)
    db.add(ModifierOption(group_id=group_id, name=name.strip(), price_extra=max(0, price_extra))); db.commit()
    return RedirectResponse(f'/admin/products/{g.product_id}/modifiers', 303)


@router.post('/modifier-options/{option_id}/toggle')
def modifier_option_toggle(option_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    o = db.get(ModifierOption, option_id)
    if o and can_manage_store(u, o.group.product.store_id):
        o.active = not o.active; db.commit()
        return RedirectResponse(f'/admin/products/{o.group.product_id}/modifiers', 303)
    return RedirectResponse('/admin/products', 303)


@router.get('/settings', response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin', 303)
    return settings_form(request, db, u, platform_settings.GENERAL_SECTIONS, '/admin/settings', 'Configuración de la plataforma')


def settings_form(request: Request, db: Session, u, keys, action: str, title: str, intro: str = '', **extra):
    """Formulario de opciones de la plataforma (una parte de las secciones)."""
    values = platform_settings.get_all(db)
    sections = [(key, title_, help_, [o for o in platform_settings.OPTIONS if o.section == key]) for key, (title_, help_) in platform_settings.SECTIONS.items() if key in keys]
    return templates.TemplateResponse(request, 'admin/settings.html', {'user': u, 'sections': sections, 'values': values, 'action': action, 'title': title, 'intro': intro, **extra})


def settings_store(request: Request, db: Session, u, form, keys) -> None:
    """Guarda una parte de las opciones y deja en la auditoria lo que cambio."""
    from ..services import audit
    changed = platform_settings.save(db, {k: v for k, v in form.items() if isinstance(v, str)}, set(keys))
    for key, (old, new) in changed.items():
        audit.log(db, 'config.update', 'setting', key, user=u, old=old, new=new, ip=client_ip(request))
    db.commit()


@router.post('/settings')
def settings_save(request: Request, form=Depends(form_data), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin', 303)
    settings_store(request, db, u, form, platform_settings.GENERAL_SECTIONS)
    return RedirectResponse('/admin/settings?ok=1', 303)


@router.post('/settings/ai-test', response_class=HTMLResponse)
def settings_ai_test(request: Request, db: Session = Depends(get_db)):
    """Prueba la conexion con el modelo de Trappi AI y muestra el error tal cual (sin claves)."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin', 303)
    from ..ai import assistant, providers
    ping = providers.diagnose()
    # si el modelo contesta, una charla de verdad (reglas, herramientas y una busqueda): ahi aparecen los errores que la pregunta corta no muestra
    talk = assistant.diagnose_chat(db, city_filter(u)) if ping['ok'] else None
    return settings_form(request, db, u, platform_settings.GENERAL_SECTIONS, '/admin/settings', 'Configuración de la plataforma', ai_test=ping, ai_chat=talk)


@router.post('/settings/email-test', response_class=HTMLResponse)
def settings_email_test(request: Request, db: Session = Depends(get_db)):
    """Prueba el envio de emails (el codigo para entrar): dice que variable falta o manda un email de prueba al superadmin."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin', 303)
    from ..services import email as email_service
    return settings_form(request, db, u, platform_settings.GENERAL_SECTIONS, '/admin/settings', 'Configuración de la plataforma',
                         email_test=email_service.diagnose(u.email))


@router.post('/settings/push-test', response_class=HTMLResponse)
async def settings_push_test(request: Request, db: Session = Depends(get_db)):
    """Prueba las notificaciones de la app de clientes: Firebase, teléfonos registrados y, si se pone un pedido, un aviso de verdad."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin', 303)
    from ..services import push
    f = await request.form()
    order_id = form_int(str(f.get('order') or '').strip().lstrip('#'))
    result = push.diagnose(db, order_id)
    audit.log(db, 'push.test', 'order' if order_id else 'platform', order_id, user=u, ip=client_ip(request))
    db.commit()
    return settings_form(request, db, u, platform_settings.GENERAL_SECTIONS, '/admin/settings', 'Configuración de la plataforma', push_test=result)


@router.get('/coupons', response_class=HTMLResponse)
def coupons(request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    stores = db.scalars(select(Store).where(*([Store.city_id == city_filter(u)] if city_filter(u) else [])).order_by(Store.name)).all() if u.role == Role.SUPERADMIN else []
    rows = db.scalars(select(Coupon).options(joinedload(Coupon.store)).where(*_coupon_scope(u)).order_by(Coupon.active.desc(), Coupon.created_at.desc())).all()
    # resultados de cada cupon: pedidos (sin cancelados), lo que se vendio y lo que costo el descuento
    stats = {cid: {'orders': n, 'sales': sales, 'cost': cost} for cid, n, sales, cost in db.execute(
        select(Order.coupon_id, func.count(Order.id), func.coalesce(func.sum(Order.total), 0), func.coalesce(func.sum(Order.discount), 0))
        .where(Order.coupon_id.in_([c.id for c in rows] or [0]), Order.status != OrderStatus.CANCELADO).group_by(Order.coupon_id))}
    from ..services import stamps
    my = db.get(Store, u.store_id) if u.role != Role.SUPERADMIN and u.store_id else None
    return templates.TemplateResponse(request, 'admin/coupons.html', {'user': u, 'coupons': rows, 'stores': stores, 'stats': stats, 'my': my,
                                                                      'stamp_stats': stamps.stats(db, my.id) if my else None, 'stamp_goals': stamps.GOALS})


@router.post('/coupons')
def coupon_create(request: Request, code: str = Form(...), discount_type: str = Form('percent'), discount_value: str = Form(...), min_order: str = Form('0'), max_uses: str | None = Form(None), expires_at: str = Form(''), store_id: str | None = Form(None), auto_apply: str = Form(''), first_order_only: str = Form(''), db: Session = Depends(get_db)):
    discount_value = required_float(discount_value, 'discount_value'); min_order = form_float(min_order, 0); max_uses = form_int(max_uses); store_id = form_int(store_id)
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    target_store = store_id if u.role == Role.SUPERADMIN else u.store_id
    if not target_store or not can_manage_store(u, target_store): return RedirectResponse('/admin/coupons?error=owner', 303)
    code = code.strip().upper()
    if not code or db.scalar(select(Coupon).where(Coupon.store_id == target_store, func.upper(Coupon.code) == code)):
        return RedirectResponse('/admin/coupons?error=duplicate', 303)
    try:
        exp = datetime.fromisoformat(expires_at) if expires_at else None
    except ValueError:
        return RedirectResponse('/admin/coupons?error=date', 303)
    db.add(Coupon(store_id=target_store, code=code, discount_type='fixed' if discount_type == 'fixed' else 'percent', discount_value=max(0, discount_value), min_order=max(0, min_order), max_uses=max_uses if max_uses and max_uses > 0 else None, expires_at=exp,
                     # solo primera compra: no puede ser automatico (se valida con la cuenta o el telefono de cada cliente)
                     first_order_only=first_order_only in ('1', 'on'), auto_apply=auto_apply in ('1', 'on') and first_order_only not in ('1', 'on')))
    db.commit()
    coupons_svc.invalidate()
    return RedirectResponse('/admin/coupons?ok=1', 303)


@router.post('/coupons/{coupon_id}/editar')
def coupon_edit(coupon_id: int, request: Request, code: str = Form(...), discount_type: str = Form('percent'), discount_value: str = Form(...), min_order: str = Form('0'), max_uses: str | None = Form(None), expires_at: str = Form(''), auto_apply: str = Form(''), first_order_only: str = Form(''), db: Session = Depends(get_db)):
    discount_value = required_float(discount_value, 'discount_value'); min_order = form_float(min_order, 0); max_uses = form_int(max_uses)
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    c = db.get(Coupon, coupon_id)
    if not c or not can_manage_store(u, c.store_id): return RedirectResponse('/admin/coupons?error=owner', 303)
    code = code.strip().upper()
    if not code or db.scalar(select(Coupon.id).where(Coupon.store_id == c.store_id, func.upper(Coupon.code) == code, Coupon.id != c.id)):
        return RedirectResponse('/admin/coupons?error=duplicate', 303)
    try:
        exp = datetime.fromisoformat(expires_at) if expires_at else None
    except ValueError:
        return RedirectResponse('/admin/coupons?error=date', 303)
    c.code, c.discount_type = code, 'fixed' if discount_type == 'fixed' else 'percent'
    c.discount_value, c.min_order = max(0, discount_value), max(0, min_order)
    c.max_uses, c.expires_at = (max_uses if max_uses and max_uses > 0 else None), exp
    c.first_order_only = first_order_only in ('1', 'on')
    c.auto_apply = auto_apply in ('1', 'on') and not c.first_order_only
    db.commit()
    coupons_svc.invalidate()
    return RedirectResponse('/admin/coupons?ok=edit', 303)


@router.post('/coupons/{coupon_id}/eliminar')
def coupon_delete(coupon_id: int, request: Request, db: Session = Depends(get_db)):
    """Borra el cupon. Los pedidos donde se uso conservan el descuento que se les aplico (solo pierden el codigo)."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    c = db.get(Coupon, coupon_id)
    if not c or not can_manage_store(u, c.store_id): return RedirectResponse('/admin/coupons?error=owner', 303)
    db.execute(update(Order).where(Order.coupon_id == c.id).values(coupon_id=None))
    db.delete(c)
    db.commit()
    coupons_svc.invalidate()
    return RedirectResponse('/admin/coupons?ok=delete', 303)


@router.post('/coupons/{coupon_id}/toggle')
def coupon_toggle(coupon_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    c = db.get(Coupon, coupon_id)
    if c and can_manage_store(u, c.store_id): c.active = not c.active; db.commit(); coupons_svc.invalidate()
    return RedirectResponse('/admin/coupons', 303)


REVIEW_FILTERS = {
    'sin_respuesta': lambda: [Review.reply.is_(None), Review.hidden.is_(False)],
    'con_comentario': lambda: [Review.comment.is_not(None), Review.comment != ''],
    'negativas': lambda: [Review.rating <= 2],
    'ocultas': lambda: [Review.hidden.is_(True)],
}


@router.get('/reviews', response_class=HTMLResponse)
def reviews_page(request: Request, filter: str = '', rating: int | None = None, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    scope = [] if u.role == Role.SUPERADMIN else [Review.store_id == u.store_id]
    where = scope + (REVIEW_FILTERS[filter]() if filter in REVIEW_FILTERS else [])
    if rating in range(1, 6): where.append(Review.rating == rating)
    rows = db.scalars(select(Review).options(joinedload(Review.store), joinedload(Review.order).joinedload(Order.customer)).where(*where).order_by(Review.created_at.desc()).limit(100)).all()
    summary = rating_summary(db, *scope, Review.hidden.is_(False))
    unanswered = db.scalar(select(func.count(Review.id)).where(*scope, Review.reply.is_(None), Review.hidden.is_(False))) or 0
    return templates.TemplateResponse(request, 'admin/reviews.html', {'user': u, 'reviews': rows, 'summary': summary, 'unanswered': unanswered, 'filter': filter, 'rating': rating})


def _review_back(request):
    back = request.headers.get('referer', '')
    return back[back.index('/admin/reviews'):] if '/admin/reviews' in back else '/admin/reviews'


@router.post('/reviews/{review_id}/reply')
def review_reply(review_id: int, request: Request, reply: str = Form(''), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    r = db.get(Review, review_id)
    if r and can_manage_store(u, r.store_id):
        text = reply.strip()[:REVIEW_MAX_TEXT]
        r.reply, r.replied_at = (text, datetime.utcnow()) if text else (None, None)
        db.commit()
    return RedirectResponse(_review_back(request), 303)


@router.post('/reviews/{review_id}/sugerir')
def review_suggest(review_id: int, request: Request, db: Session = Depends(get_db)):
    """Respuesta sugerida (con la IA del local si esta prendida, si no una plantilla). No se publica: el dueño la revisa."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return JSONResponse({'ok': False}, status_code=401)
    r = db.scalar(select(Review).options(joinedload(Review.store), joinedload(Review.order).joinedload(Order.customer)).where(Review.id == review_id))
    if not r or not can_manage_store(u, r.store_id):
        return JSONResponse({'ok': False}, status_code=404)
    from ..ai import merchant as merchant_ai
    name = r.order.customer.first_name.split()[0] if r.order and r.order.customer and r.order.customer.first_name else None
    return {'ok': True, 'text': merchant_ai.suggest_reply(db, r, r.store, name)}


@router.post('/reviews/{review_id}/hide')
def review_hide(review_id: int, request: Request, db: Session = Depends(get_db)):
    """Solo la plataforma modera: el local no puede esconder sus propias malas reseñas."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    r = db.get(Review, review_id)
    if r and u.role == Role.SUPERADMIN:
        r.hidden = not r.hidden
        refresh_store_rating(db, r.store_id)
        db.commit()
    return RedirectResponse(_review_back(request), 303)


CUSTOMER_GROUPS = {'': 'Todos', 'nuevos': 'Nuevos', 'frecuentes': 'Frecuentes', 'dormidos': 'Hace más de 30 días que no piden'}


def coupon_label(c) -> str:
    return f'{c.discount_value:.0f}% de descuento' if c.discount_type == 'percent' else f'{money(c.discount_value)} de descuento'


def customer_group(order_count: int, last_order, now=None) -> str:
    """nuevos: un solo pedido en los ultimos 30 dias · frecuentes: 3 o mas · dormidos: el ultimo hace mas de 30 dias."""
    now = now or datetime.utcnow()
    if last_order and last_order < now - timedelta(days=30):
        return 'dormidos'
    if order_count >= 3:
        return 'frecuentes'
    return 'nuevos' if order_count == 1 else ''


@router.get('/customers', response_class=HTMLResponse)
def customers(request:Request,q:str='',estado:str='',grupo:str='',cupon:str='',db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    spent = func.coalesce(func.sum(case((Order.status != OrderStatus.CANCELADO, Order.total), else_=0)), 0)
    stmt = select(Customer, func.count(Order.id), spent, func.max(Order.created_at)).join(Order, Order.customer_id == Customer.id)
    if u.role != Role.SUPERADMIN: stmt = stmt.where(Order.store_id == u.store_id)
    if q.strip():
        term = f'%{q.strip()}%'
        stmt = stmt.where((Customer.first_name.ilike(term)) | (Customer.last_name.ilike(term)) | (Customer.phone.ilike(term)))
    rows = db.execute(stmt.group_by(Customer.id).order_by(func.max(Order.created_at).desc()).limit(1000)).all()
    # grupos (por telefono no se juntan: cada pedido sin cuenta es un Customer; se cuenta lo que hay)
    counts = {k: 0 for k in CUSTOMER_GROUPS if k}
    for _, n, _, last in rows:
        g = customer_group(n, last)
        if g: counts[g] += 1
    grupo = grupo if grupo in CUSTOMER_GROUPS else ''
    if grupo:
        rows = [r for r in rows if customer_group(r[1], r[3]) == grupo]
    rows = rows[:300]
    store_coupons = db.scalars(select(Coupon).where(Coupon.store_id == u.store_id, Coupon.active.is_(True), Coupon.auto_apply.is_(False))
                               .order_by(Coupon.code)).all() if u.role != Role.SUPERADMIN and u.store_id else []
    coupon = next((c for c in store_coupons if c.code == cupon), None)
    my_store = db.get(Store, u.store_id) if u.role != Role.SUPERADMIN and u.store_id else None

    def invite(c):  # WhatsApp para invitar a volver (lo manda el local desde su telefono)
        if not my_store or not c.phone: return ''
        name = (c.first_name or '').split()[0] if c.first_name else ''
        deal = f' Tenés {coupon_label(coupon)} con el cupón {coupon.code}.' if coupon else ''
        return wa_link(c.phone, f'¡Hola{" " + name if name else ""}! Te extrañamos en {my_store.name}.{deal} Pedí cuando quieras en trappi.com.ar/tienda/{my_store.slug}')
    account_rows = []
    if u.role == Role.SUPERADMIN:  # cuentas (solo Trappi las ve y las puede bloquear)
        astmt = select(ClientAccount, func.count(Order.id)).outerjoin(Order, Order.account_id == ClientAccount.id)
        if q.strip():
            term = f'%{q.strip()}%'
            astmt = astmt.where(ClientAccount.email.ilike(term) | ClientAccount.name.ilike(term) | ClientAccount.phone.ilike(term)
                                | ClientAccount.first_name.ilike(term) | ClientAccount.last_name.ilike(term))
        if estado == 'bloqueadas':
            astmt = astmt.where(ClientAccount.active.is_(False))
        account_rows = db.execute(astmt.group_by(ClientAccount.id).order_by(ClientAccount.created_at.desc()).limit(300)).all()
    withdrawals = db.scalars(select(WithdrawalRequest).order_by(WithdrawalRequest.status, WithdrawalRequest.id.desc()).limit(100)).all() if u.role == Role.SUPERADMIN else []
    cfg = platform_settings.get_all(db)
    legal_missing = [label for key, label in (('legal_name', 'titular'), ('legal_cuit', 'CUIT'), ('legal_address', 'domicilio'), ('legal_email', 'email legal')) if not (cfg.get(key) or '').strip()]
    return templates.TemplateResponse(request, 'admin/customers.html', {'user':u,'rows':rows,'q':q,'to_local':to_local,'account_rows':account_rows,
                                                                        'login_required': accounts.required(db), 'login_ready': accounts.available(),
                                                                        'withdrawals': withdrawals, 'legal_missing': legal_missing, 'estado': estado,
                                                                        'groups': CUSTOMER_GROUPS, 'group_counts': counts, 'grupo': grupo, 'coupons': store_coupons,
                                                                        'cupon': coupon.code if coupon else '', 'invite': invite, 'group_of': customer_group})


@router.post('/customers/arrepentimiento/{request_id}')
def withdrawal_toggle(request_id:int,request:Request,db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    w=db.get(WithdrawalRequest,request_id)
    if w and u.role==Role.SUPERADMIN:
        w.status='nuevo' if w.status=='resuelto' else 'resuelto'
        audit.log(db,'withdrawal.status','withdrawal_request',w.id,user=u,new={'code':w.code,'status':w.status},ip=client_ip(request))
        db.commit()
    return RedirectResponse('/admin/customers#arrepentimiento',303)


def _super_account(request: Request, db: Session, account_id: int):
    """(usuario, cuenta) para las pantallas de control de clientes: solo el superadmin."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u, None
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin', 303), None
    return u, db.get(ClientAccount, account_id)


@router.get('/customers/accounts/{account_id}', response_class=HTMLResponse)
def client_account_detail(account_id: int, request: Request, db: Session = Depends(get_db)):
    """Ficha completa de un cliente (solo superadmin). Queda en la auditoria quien la miro."""
    from ..services import client_control
    u, acct = _super_account(request, db, account_id)
    if isinstance(u, RedirectResponse): return u
    if acct is None: return RedirectResponse('/admin/customers#cuentas', 303)
    audit.log(db, 'client.view', 'client_account', acct.id, user=u, ip=client_ip(request))
    db.commit()
    data = client_control.profile(db, acct)
    from ..services import loyalty
    pts = loyalty.balance(db, acct.id)
    return templates.TemplateResponse(request, 'admin/customer_account.html', {'user': u, 'to_local': to_local, 'actions': client_control.ACTION_TEXT,
                                                                                'flash': request.session.pop('client_flash', None), **data,
                                                                                'points': pts, 'points_history': list(reversed(loyalty.entries(db, acct.id)))[:15],
                                                                                'tier': loyalty.tier_info(db, acct)})


@router.post('/customers/accounts/{account_id}/cumple')
def client_account_birthday(account_id: int, request: Request, day: str = Form(''), month: str = Form(''), reason: str = Form(''), db: Session = Depends(get_db)):
    """Corrige (o borra, vacío) el cumpleaños del cliente. Solo superadmin, con motivo. No reinicia la espera de 30 días."""
    from ..services import loyalty
    u, acct = _super_account(request, db, account_id)
    if isinstance(u, RedirectResponse): return u
    if acct is None: return RedirectResponse('/admin/customers#cuentas', 303)
    reason = reason.strip()[:255]
    old = {'day': acct.birth_day, 'month': acct.birth_month}
    if not reason:
        request.session['client_flash'] = 'Poné el motivo para corregir el cumpleaños.'
        return RedirectResponse(f'/admin/customers/accounts/{acct.id}#puntos', 303)
    if not day.strip() and not month.strip():
        acct.birth_day = acct.birth_month = acct.birth_set_at = None
    else:
        set_at = acct.birth_set_at
        acct.birth_month = None  # set_birthday solo carga si está vacío
        err = loyalty.set_birthday(acct, day, month)
        if err:
            db.rollback()
            request.session['client_flash'] = err
            return RedirectResponse(f'/admin/customers/accounts/{acct.id}#puntos', 303)
        acct.birth_set_at = set_at or acct.birth_set_at
    audit.log(db, 'client.birthday', 'client_account', acct.id, user=u, old=old, new={'day': acct.birth_day, 'month': acct.birth_month}, reason=reason, ip=client_ip(request))
    db.commit()
    request.session['client_flash'] = 'Cumpleaños corregido.'
    return RedirectResponse(f'/admin/customers/accounts/{acct.id}#puntos', 303)


@router.post('/customers/accounts/{account_id}/descuento')
def client_account_voucher(account_id: int, request: Request, amount: str = Form(''), days: str = Form('14'), reason: str = Form(''), db: Session = Depends(get_db)):
    """Descuento de Trappi a mano (solo superadmin, con motivo): cuenta para el presupuesto del mes."""
    from ..services import retention
    from ..services.forms import form_float, form_int
    u, acct = _super_account(request, db, account_id)
    if isinstance(u, RedirectResponse): return u
    if acct is None: return RedirectResponse('/admin/customers#cuentas', 303)
    value, n, reason = form_float(amount), form_int(days, 14), reason.strip()[:255]
    cfg = retention.config(db)
    if not value or value <= 0 or not reason or not n or n < 1 or n > 180:
        request.session['client_flash'] = 'Para dar un descuento poné el monto, los días que dura (1 a 180) y el motivo.'
    elif retention.active_voucher(db, acct.id):
        request.session['client_flash'] = 'Ya tiene un descuento activo.'
    elif retention.committed(db) + Decimal(str(value)) > cfg['budget']:
        request.session['client_flash'] = 'No alcanza el presupuesto de retención de este mes (Configuración → Retención).'
    else:
        v = retention.grant(db, acct.id, Decimal(str(value)), n, reason, u)
        audit.log(db, 'client.voucher', 'client_account', acct.id, user=u, amount_new=v.amount, reason=reason, ip=client_ip(request))
        db.commit()
        request.session['client_flash'] = f'Listo: tiene {v.amount} de descuento para su próximo pedido.'
    return RedirectResponse(f'/admin/customers/accounts/{acct.id}#puntos', 303)


@router.post('/customers/accounts/{account_id}/puntos')
def client_account_points(account_id: int, request: Request, points: str = Form(''), reason: str = Form(''), db: Session = Depends(get_db)):
    """Ajuste manual de puntos Trappi (solo superadmin, con motivo; queda en la auditoria)."""
    from ..services import loyalty
    from ..services.forms import form_int
    u, acct = _super_account(request, db, account_id)
    if isinstance(u, RedirectResponse): return u
    if acct is None: return RedirectResponse('/admin/customers#cuentas', 303)
    n, reason = form_int(points), reason.strip()[:255]
    if not n or not reason or abs(n) > 1_000_000:
        request.session['client_flash'] = 'Para ajustar puntos poné la cantidad (negativa para restar) y el motivo.'
        return RedirectResponse(f'/admin/customers/accounts/{acct.id}#puntos', 303)
    if n < 0 and loyalty.balance(db, acct.id).points + n < 0:
        request.session['client_flash'] = 'No se le pueden restar más puntos de los que tiene.'
        return RedirectResponse(f'/admin/customers/accounts/{acct.id}#puntos', 303)
    loyalty.adjust(db, acct.id, n, reason, u)
    audit.log(db, 'client.points', 'client_account', acct.id, user=u, new={'points': n}, reason=reason, ip=client_ip(request))
    db.commit()
    request.session['client_flash'] = f'Listo: {"+" if n > 0 else ""}{n} puntos.'
    return RedirectResponse(f'/admin/customers/accounts/{acct.id}#puntos', 303)


@router.post('/customers/accounts/{account_id}/sessions')
def client_account_sessions(account_id: int, request: Request, db: Session = Depends(get_db)):
    """Cierra todas las sesiones del cliente (web y app): tiene que volver a entrar con un codigo."""
    u, acct = _super_account(request, db, account_id)
    if isinstance(u, RedirectResponse): return u
    if acct is None: return RedirectResponse('/admin/customers#cuentas', 303)
    accounts.sign_out_everywhere(acct)
    audit.log(db, 'client.sessions', 'client_account', acct.id, user=u, new={'email': acct.email}, ip=client_ip(request))
    db.commit()
    request.session['client_flash'] = 'Cerramos todas sus sesiones (web y app). Para volver a entrar necesita un código nuevo.'
    return RedirectResponse(f'/admin/customers/accounts/{acct.id}', 303)


@router.get('/customers/accounts/{account_id}/export')
def client_account_export(account_id: int, request: Request, db: Session = Depends(get_db)):
    """Todos sus datos en JSON (pedido de acceso de la Ley 25.326 o para una denuncia). Queda en la auditoria."""
    import json
    from ..services import client_control
    u, acct = _super_account(request, db, account_id)
    if isinstance(u, RedirectResponse): return u
    if acct is None: return RedirectResponse('/admin/customers#cuentas', 303)
    audit.log(db, 'client.export', 'client_account', acct.id, user=u, ip=client_ip(request))
    db.commit()
    body = json.dumps(client_control.export(db, acct), ensure_ascii=False, indent=2)
    return Response(body, media_type='application/json; charset=utf-8', headers={
        'Content-Disposition': f'attachment; filename="trappi-cliente-{acct.id}.json"', 'Cache-Control': 'no-store'})


@router.post('/customers/accounts/{account_id}/block')
def client_account_block(account_id:int,request:Request,reason:str=Form(''),back:str=Form(''),db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    acct=db.get(ClientAccount,account_id)
    if acct and u.role==Role.SUPERADMIN:
        if acct.active:
            accounts.block(acct, reason)
            audit.log(db,'client.block','client_account',acct.id,user=u,new={'email':acct.email},reason=reason,ip=client_ip(request))
        else:
            accounts.unblock(acct)
            audit.log(db,'client.unblock','client_account',acct.id,user=u,new={'email':acct.email},ip=client_ip(request))
        db.commit()
    if acct and back == 'ficha':
        return RedirectResponse(f'/admin/customers/accounts/{acct.id}',303)
    return RedirectResponse('/admin/customers#cuentas',303)


TEAM_MAX = 15


def _team_owner(request, db):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    return u if u.role == Role.STORE_ADMIN and u.store_id else RedirectResponse('/admin', 303)


@router.get('/equipo', response_class=HTMLResponse)
def team_page(request: Request, db: Session = Depends(get_db)):
    """El dueño da acceso a su personal (cocina, mostrador): ven comandas y pedidos, no la plata ni la configuracion."""
    u = _team_owner(request, db)
    if isinstance(u, RedirectResponse): return u
    rows = db.scalars(select(User).where(User.store_id == u.store_id, User.role == Role.STORE_STAFF).order_by(User.active.desc(), User.email)).all()
    return templates.TemplateResponse(request, 'admin/team.html', {'user': u, 'rows': rows, 'flash': request.session.pop('team_flash', None), 'to_local': to_local})


@router.post('/equipo')
def team_add(request: Request, email: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    u = _team_owner(request, db)
    if isinstance(u, RedirectResponse): return u
    email = email.strip().lower()
    count = db.scalar(select(func.count(User.id)).where(User.store_id == u.store_id, User.role == Role.STORE_STAFF)) or 0
    if '@' not in email or len(password) < 8:
        request.session['team_flash'] = ['error', 'Poné un email válido y una contraseña de 8 caracteres o más.']
    elif db.scalar(select(User.id).where(func.lower(User.email) == email)):
        request.session['team_flash'] = ['error', 'Ese email ya tiene una cuenta en el panel. Usá otro.']
    elif count >= TEAM_MAX:
        request.session['team_flash'] = ['error', f'Podés tener hasta {TEAM_MAX} personas en tu equipo.']
    else:
        staff = User(email=email, password_hash=hash_password(password), role=Role.STORE_STAFF, store_id=u.store_id, active=True)
        db.add(staff); db.flush()
        audit.log(db, 'store.staff.add', 'user', staff.id, user=u, new={'email': email}, ip=client_ip(request))
        db.commit()
        request.session['team_flash'] = ['ok', f'Listo: {email} ya puede entrar al panel y ver comandas y pedidos.']
    return RedirectResponse('/admin/equipo', 303)


@router.post('/equipo/{user_id}')
def team_update(user_id: int, request: Request, action: str = Form(...), password: str = Form(''), db: Session = Depends(get_db)):
    u = _team_owner(request, db)
    if isinstance(u, RedirectResponse): return u
    staff = db.get(User, user_id)
    if not staff or staff.store_id != u.store_id or staff.role != Role.STORE_STAFF:
        return RedirectResponse('/admin/equipo', 303)
    if action == 'toggle':
        staff.active = not staff.active
        staff.session_version = (staff.session_version or 1) + 1  # se le cierran las sesiones abiertas
        request.session['team_flash'] = ['ok', 'Acceso ' + ('reactivado.' if staff.active else 'quitado: ya no puede entrar.')]
    elif action == 'password':
        if len(password) < 8:
            request.session['team_flash'] = ['error', 'La contraseña nueva tiene que tener 8 caracteres o más.']
            return RedirectResponse('/admin/equipo', 303)
        staff.password_hash = hash_password(password)
        staff.session_version = (staff.session_version or 1) + 1
        request.session['team_flash'] = ['ok', f'Contraseña de {staff.email} cambiada.']
    audit.log(db, f'store.staff.{action}', 'user', staff.id, user=u, new={'active': staff.active}, ip=client_ip(request))
    db.commit()
    return RedirectResponse('/admin/equipo', 303)


@router.get('/users', response_class=HTMLResponse)
def users(request:Request,db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    rows=db.scalars(select(User).options(joinedload(User.store)).order_by(User.email)).all()
    stores=db.scalars(select(Store).order_by(Store.name)).all()
    return templates.TemplateResponse(request, 'admin/users.html', {'user':u,'users':rows,'stores':stores,'roles':[Role.STORE_ADMIN,Role.REPARTIDOR,Role.CLIENTE]})


@router.post('/users')
def user_create(request:Request,email:str=Form(...),password:str=Form(...),role:Role=Form(Role.STORE_ADMIN),store_id:str|None=Form(None),db:Session=Depends(get_db)):
    store_id = form_int(store_id)
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    if u.role != Role.SUPERADMIN: return RedirectResponse('/admin',303)
    email=email.strip().lower()
    if db.scalar(select(User).where(User.email==email)) or len(password)<8: return RedirectResponse('/admin/users?error=invalid',303)
    db.add(User(email=email,password_hash=hash_password(password),role=role,store_id=store_id if role==Role.STORE_ADMIN else None)); db.commit()
    return RedirectResponse('/admin/users',303)


@router.post('/users/{user_id}/toggle')
def user_toggle(user_id:int,request:Request,db:Session=Depends(get_db)):
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    target=db.get(User,user_id)
    if target and u.role==Role.SUPERADMIN and target.id != u.id:
        target.active=not target.active
        bump_session(target)  # desactivado: se cierra su sesion
        db.commit()
    return RedirectResponse('/admin/users',303)


@router.post('/users/{user_id}/reset-2fa')
def user_reset_2fa(user_id:int,request:Request,db:Session=Depends(get_db)):
    """Para quien perdio el celular y los codigos de recuperacion: lo vuelve a configurar al entrar."""
    u=guard(request,db)
    if isinstance(u,RedirectResponse): return u
    target=db.get(User,user_id)
    if target and u.role==Role.SUPERADMIN and target.id != u.id and target.totp_secret_enc:
        totp.disable(target)
        bump_session(target)
        audit.log(db,'user.2fa.reset','user',target.id,user=u,new={'email':target.email},ip=client_ip(request))
        db.commit()
    return RedirectResponse('/admin/users?ok=1',303)



# ---------- repartidores ----------

VEHICLES = [('moto', '🛵 Moto'), ('bici', '🚲 Bici'), ('auto', '🚗 Auto'), ('pie', '🚶 A pie')]


def _courier_scope(u):
    # los conductores de empresas de viajes se manejan en su panel (Viajes), no aca
    if u.role != Role.SUPERADMIN:
        return [Courier.store_id == u.store_id, Courier.ride_company_id.is_(None)]
    cid = city_filter(u)
    return [Courier.ride_company_id.is_(None)] + ([or_(Courier.city_id == cid, Courier.store_id.in_(stores_in_city(cid)))] if cid else [])


def _new_pin() -> str:
    import secrets
    return f'{secrets.randbelow(10000):04d}'


def _courier_week(db: Session, courier_id: int, since) -> dict:
    """Tiempo promedio de cada entrega (de que sale a que entrega) y entregas fallidas de los ultimos 7 dias."""
    rows = db.scalars(select(Order).options(selectinload(Order.events)).where(Order.courier_id == courier_id, Order.created_at >= since,
                                                                             Order.status.in_((OrderStatus.ENTREGADO, OrderStatus.CANCELADO)))).all()
    mins = []
    for o in rows:
        a, b = o.status_time(OrderStatus.EN_CAMINO), o.status_time(OrderStatus.ENTREGADO)
        if a and b and b > a and (b - a) < timedelta(hours=3):
            mins.append((b - a).total_seconds() / 60)
    return {'avg_trip': round(sum(mins) / len(mins)) if mins else None, 'failed': sum(1 for o in rows if o.delivery_failed_at)}


@router.get('/repartidores', response_class=HTMLResponse)
def couriers_page(request: Request, error: str = '', db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    rows = db.scalars(select(Courier).options(joinedload(Courier.store), joinedload(Courier.city)).where(*_courier_scope(u)).order_by(Courier.active.desc(), Courier.name)).all()
    now, fresh = datetime.utcnow(), dispatch.location_fresh(db)
    trips: dict[int, list[int]] = {}
    for o in db.scalars(select(Order).where(Order.courier_id.in_([c.id for c in rows] or [0]), Order.status.in_(dispatch.ACTIVE_TRIP_STATUSES)).order_by(Order.id)):
        trips.setdefault(o.courier_id, []).append(o.id)  # con varios pedidos a la vez, todos los que lleva
    stats = {}
    for c in rows:
        today, n_today = dispatch.earnings(db, c, local_day_start_utc(0))
        week, n_week = dispatch.earnings(db, c, local_day_start_utc(6))
        stats[c.id] = {'today': today, 'trips_today': n_today, 'week': week, 'trips_week': n_week, 'trip': trips.get(c.id),
                       'connected': c.online and c.location_at is not None and now - c.location_at <= fresh,
                       'cash': finance.courier_cash_pending(db, c.id), **_courier_week(db, c.id, local_day_start_utc(6))}
    stores = db.scalars(select(Store).where(*([Store.city_id == city_filter(u)] if city_filter(u) else [])).order_by(Store.name)).all() if u.role == Role.SUPERADMIN else []
    own_store = db.get(Store, u.store_id) if u.role != Role.SUPERADMIN and u.store_id else None
    return templates.TemplateResponse(request, 'admin/couriers.html', {
        'user': u, 'couriers': rows, 'stats': stats, 'stores': stores, 'is_super': u.role == Role.SUPERADMIN, 'own_store': own_store,
        'saved': request.query_params.get('ok') == 'varios',
        'vehicles': VEHICLES, 'vehicle_label': dict(VEHICLES), 'pin_shown': request.session.pop('courier_pin', None), 'error': error})


@router.post('/repartidores')
def courier_create(request: Request, name: str = Form(...), phone: str = Form(...), vehicle: str = Form('moto'), store_id: str | None = Form(None),
                   city_id: str | None = Form(None), db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    digits = ''.join(ch for ch in phone if ch.isdigit())
    if len(digits) < 8 or not name.strip():
        return RedirectResponse('/admin/repartidores?' + urlencode({'error': 'Revisá el nombre y el teléfono (con código de área).'}), 303)
    if db.scalar(select(Courier).where(Courier.phone == digits)):
        return RedirectResponse('/admin/repartidores?' + urlencode({'error': 'Ya hay un repartidor con ese teléfono.'}), 303)
    sid = form_int(store_id) if u.role == Role.SUPERADMIN else u.store_id
    # ciudad: la del local (cadete propio) o la elegida para la flota (o la que se esta mirando)
    store = db.get(Store, sid) if sid else None
    cid = store.city_id if store else (form_int(city_id) or city_filter(u))
    pin = _new_pin()
    db.add(Courier(name=name.strip()[:120], phone=digits, pin_hash=hash_password(pin), vehicle=vehicle if vehicle in dict(VEHICLES) else 'moto', store_id=sid, city_id=cid))
    db.commit()
    request.session['courier_pin'] = [name.strip(), pin]
    return RedirectResponse('/admin/repartidores', 303)


def _managed_courier(u, db, courier_id):
    c = db.get(Courier, courier_id)
    return c if c and (u.role == Role.SUPERADMIN or c.store_id == u.store_id) else None


@router.post('/repartidores/varios')
def couriers_batch(request: Request, own_batch: str = Form(''), own_batch_max: int = Form(2), own_batch_km: float = Form(1.5), db: Session = Depends(get_db)):
    """El local decide si sus repartidores propios pueden llevar varios pedidos a la vez (mismas reglas que la flota)."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    if u.role == Role.SUPERADMIN or not u.store_id:
        return RedirectResponse('/admin/repartidores', 303)
    store = db.get(Store, u.store_id)
    old = {'on': store.own_batch, 'max': store.own_batch_max, 'km': store.own_batch_km}
    store.own_batch = own_batch == '1'
    store.own_batch_max = max(2, min(3, int(own_batch_max)))
    store.own_batch_km = round(max(0.2, min(10.0, float(own_batch_km))), 1)
    audit.log(db, 'store.own_batch', 'store', store.id, user=u, old=old,
              new={'on': store.own_batch, 'max': store.own_batch_max, 'km': store.own_batch_km}, ip=client_ip(request))
    db.commit()
    return RedirectResponse('/admin/repartidores?ok=varios', 303)


@router.get('/repartidores/mapa.json')
def couriers_live(request: Request, db: Session = Depends(get_db)):
    """Mapa en vivo del panel: los repartidores conectados (el local ve solo los suyos) y lo que llevan."""
    u = guard(request, db)
    if isinstance(u, RedirectResponse):
        return JSONResponse({'error': 'Tu sesión expiró.'}, status_code=401)
    now, fresh = datetime.utcnow(), dispatch.location_fresh(db)
    rows = db.scalars(select(Courier).where(*_courier_scope(u), Courier.active.is_(True), Courier.online.is_(True),
                                            Courier.location_at >= now - fresh, Courier.lat.is_not(None))).all()
    out = []
    for c in rows:
        trips = dispatch.active_trips(db, c)
        if u.role != Role.SUPERADMIN:
            trips = [t for t in trips if t.store_id == u.store_id]  # el local ve solo sus pedidos
        out.append({'id': c.id, 'name': c.name, 'vehicle': c.vehicle, 'lat': round(c.lat, 5), 'lng': round(c.lng, 5),
                    'seconds_ago': int((now - c.location_at).total_seconds()), 'own': c.store_id is not None,
                    'trips': [{'order_id': t.id, 'stage': 'entrega' if t.status == OrderStatus.EN_CAMINO else 'retiro', 'address': t.address} for t in trips]})
    store = db.get(Store, u.store_id) if u.role != Role.SUPERADMIN and u.store_id else None
    return {'couriers': out, 'store': {'lat': store.lat, 'lng': store.lng, 'name': store.name} if store and store.lat is not None else None}


@router.post('/repartidores/{courier_id}/pin')
def courier_pin(courier_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    c = _managed_courier(u, db, courier_id)
    if c:
        pin = _new_pin()
        c.pin_hash, c.token_version = hash_password(pin), c.token_version + 1  # cierra la sesion abierta
        db.commit()
        request.session['courier_pin'] = [c.name, pin]
    return RedirectResponse('/admin/repartidores', 303)


@router.post('/repartidores/{courier_id}/toggle')
def courier_toggle(courier_id: int, request: Request, db: Session = Depends(get_db)):
    u = guard(request, db)
    if isinstance(u, RedirectResponse): return u
    c = _managed_courier(u, db, courier_id)
    if c:
        c.active = not c.active
        if not c.active:
            c.online, c.token_version = False, c.token_version + 1
        db.commit()
    return RedirectResponse('/admin/repartidores', 303)


def courier_options(db: Session, order: Order) -> list[dict]:
    """Repartidores que el local puede elegir para un pedido: los suyos y la flota, conectados primero."""
    busy = dispatch.busy_courier_ids(db)
    now, fresh = datetime.utcnow(), dispatch.location_fresh(db)
    rows = db.scalars(select(Courier).where(Courier.active.is_(True), Courier.ride_company_id.is_(None), or_(Courier.store_id.is_(None), Courier.store_id == order.store_id)).order_by(Courier.name)).all()
    out = []
    for c in rows:
        if not dispatch.allowed(order, c):  # la logistica del plan (propia / flota)
            continue
        connected = c.online and c.location_at is not None and now - c.location_at <= fresh
        d = dispatch.courier_distance(c, order) if connected else None
        out.append({'id': c.id, 'name': c.name, 'own': c.store_id == order.store_id, 'connected': connected, 'busy': c.id in busy and c.id != order.courier_id, 'km': d})
    return sorted(out, key=lambda x: (x['busy'], not x['connected'], not x['own'], x['km'] if x['km'] is not None else 999))


@router.post('/orders/{order_id}/courier')
def order_courier(order_id: int, request: Request, courier_id: str = Form(''), back: str = Form('/admin/comandas'), db: Session = Depends(get_db)):
    """Asignar (courier_id) o liberar (vacio) el repartidor de un pedido."""
    u = guard(request, db)
    wants_json = request.headers.get('x-requested-with') == 'fetch'
    if isinstance(u, RedirectResponse):
        return JSONResponse({'ok': False, 'error': 'Tu sesión expiró. Volvé a ingresar.'}, status_code=401) if wants_json else u
    order = db.scalar(select(Order).options(joinedload(Order.store)).where(Order.id == order_id))
    error = None
    if not order or not can_manage_store(u, order.store_id):
        error = 'No encontramos ese pedido.'
    else:
        try:
            cid = form_int(courier_id)
            if cid:
                c = db.get(Courier, cid)
                if not c: raise dispatch.DispatchError('No encontramos ese repartidor.')
                dispatch.assign_manual(db, order, c)
            else:
                dispatch.unassign(db, order)
            db.commit()
            dispatch.tick(db)
        except dispatch.DispatchError as exc:
            db.rollback(); error = str(exc)
    if wants_json:
        return JSONResponse({'ok': not error, 'error': error}, status_code=409 if error else 200)
    back = back if back.startswith('/admin') else '/admin/comandas'
    return RedirectResponse(back + (('&' if '?' in back else '?') + urlencode({'error': error}) if error else ''), 303)


@router.post('/orders/{order_id}/paid')
def order_paid(order_id: int, request: Request, paid: str = Form('1'), back: str = Form('/admin/comandas'), db: Session = Depends(get_db)):
    """El local confirma que el cliente ya pago (transferencia o en el mostrador): el repartidor no le cobra."""
    u = guard(request, db)
    wants_json = request.headers.get('x-requested-with') == 'fetch'
    if isinstance(u, RedirectResponse):
        return JSONResponse({'ok': False, 'error': 'Tu sesión expiró. Volvé a ingresar.'}, status_code=401) if wants_json else u
    order = db.get(Order, order_id)
    error = None
    if not order or not can_manage_store(u, order.store_id):
        error = 'No encontramos ese pedido.'
    elif order.status in (OrderStatus.ENTREGADO, OrderStatus.CANCELADO):
        error = 'Ese pedido ya está cerrado.'
    elif order.payment_method in payments.ONLINE:
        # un pago online no se marca a mano: se le pregunta a Mercado Pago y se libera solo si de verdad está aprobado
        from ..services import mercadopago
        if paid != '1' or payments.is_paid(order):
            error = 'Los pagos online solo los confirma Mercado Pago.'
        elif not mercadopago.check_pending(db, order, force=True):
            db.refresh(order)
            error = ('Mercado Pago todavía no registra el pago de este pedido'
                     + (f' (último estado: {order.payment_status})' if order.payment_status and order.payment_status != 'pending' else '')
                     + '. Si el cliente te muestra el comprobante, esperá un minuto y verificá de nuevo.')
    elif order.pickup_paid is not None:
        error = 'El cadete de Trappi ya te pagó este pedido al retirarlo: él se lo cobra al cliente.'
    else:
        if paid == '1':
            payments.mark_paid(order, 'local')
        else:
            payments.mark_unpaid(order)
        db.commit()
    if wants_json:
        return JSONResponse({'ok': not error, 'error': error}, status_code=409 if error else 200)
    back = back if back.startswith('/admin') else '/admin/comandas'
    return RedirectResponse(back + (('&' if '?' in back else '?') + urlencode({'error': error}) if error else ''), 303)
