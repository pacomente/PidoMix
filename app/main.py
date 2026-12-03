import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from .config import settings
from .db import engine
from .routers import accounts_web, ai_api, join, legal, public, admin, api, cities_admin, comandas, commercial, courier_api, logistics_admin, merchant_ai, mobile_api, payments_api, pos_admin, pos_api, rides_admin, rides_api, applications_admin, whatsapp_admin, whatsapp_api, claims_admin, menu3d_admin, menu_import_admin, errands_admin, help_admin, site, partners_admin, live_map, seo_pages, system_admin, mobile_account, mobile_errands, mobile_order_extras, mobile_points
from .services import csrf, owner_alerts, platform
from .services.monitoring import init_sentry
from .services.ratelimit import api_limiter, client_ip, web_limiter

from .services import observability
observability.setup_logging(settings.log_format == 'json' or (settings.is_production and settings.log_format != 'text'))
logger = logging.getLogger('pidomix')
init_sentry()  # antes de crear la app, para que Sentry instrumente FastAPI
BASE = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(_app):
    owner_alerts.start()  # avisos al dueño del local (pedido nuevo, sin aceptar, resumen del dia)
    yield


app = FastAPI(title='Trappi', version='1.2.0', description='Marketplace local multi-tienda', lifespan=lifespan)

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    max_age=60 * 60 * 24 * 7,
    same_site='lax',
    https_only=settings.is_production,
)
if settings.cors_origins:
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True, allow_methods=['GET','POST','PUT','PATCH','DELETE'], allow_headers=['*'])

app.add_middleware(GZipMiddleware, minimum_size=1024)


class CachedStaticFiles(StaticFiles):
    """Los assets se piden con '?v=ASSET_VERSION' (cambia en cada deploy), asi que el
    navegador puede cachearlos un año sin riesgo de quedarse con una version vieja."""
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            versioned = b'v=' in scope.get('query_string', b'')
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable' if versioned else 'public, max-age=3600'
        return response


app.mount('/static', CachedStaticFiles(directory=BASE / 'static'), name='static')
app.include_router(public.router)
app.include_router(accounts_web.router)
app.include_router(legal.router)
app.include_router(join.router)
app.include_router(site.router)
app.include_router(seo_pages.router)
# panel: todo envio de formulario necesita el token CSRF de la sesion (ver services/csrf.py)
PANEL = [Depends(csrf.protect)]
app.include_router(comandas.router, prefix='/admin/comandas', dependencies=PANEL)
app.include_router(commercial.router, prefix='/admin', dependencies=PANEL)
app.include_router(logistics_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(cities_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(merchant_ai.router, prefix='/admin', dependencies=PANEL)
app.include_router(pos_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(rides_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(applications_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(whatsapp_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(claims_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(menu3d_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(menu_import_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(errands_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(help_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(partners_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(live_map.router, prefix='/admin', dependencies=PANEL)
app.include_router(system_admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(admin.router, prefix='/admin', dependencies=PANEL)
app.include_router(rides_api.router, prefix='/api/v1', tags=['viajes'], dependencies=[Depends(mobile_api.require_app_enabled)])
app.include_router(mobile_api.router, prefix='/api/v1', tags=['app movil'], dependencies=[Depends(mobile_api.require_app_enabled)])
for _mod in (mobile_account, mobile_errands, mobile_order_extras, mobile_points):  # partes de la API de la app (mismo prefijo)
    app.include_router(_mod.router, prefix='/api/v1', tags=['app movil'], dependencies=[Depends(mobile_api.require_app_enabled)])
app.include_router(courier_api.router, prefix='/api/courier/v1', tags=['app repartidor'])
app.include_router(pos_api.router, prefix='/api/pos/v1', tags=['caja'])
app.include_router(payments_api.router, prefix='/api/payments', tags=['pagos'])
app.include_router(whatsapp_api.router, prefix='/api/whatsapp', tags=['whatsapp'])
app.include_router(ai_api.router, prefix='/api', tags=['trappi ai'])
app.include_router(api.router, prefix='/api')


@app.exception_handler(404)
async def not_found_handler(request, exc):
    if request.url.path.startswith(('/api', '/static')):
        return JSONResponse({'error': 'not_found'}, status_code=404)
    # las plantillas consultan la base: se arman fuera del hilo principal para no trabarlo bajo carga
    return await run_in_threadpool(public.templates.TemplateResponse, request, 'public/404.html', {'message': 'No encontramos la página que buscás.'}, status_code=404)


FIELD_LABELS = {'price': 'Precio', 'previous_price': 'Precio anterior', 'stock': 'Stock', 'store_id': 'Tienda', 'discount_value': 'Valor del descuento',
                'percent': 'Porcentaje', 'name': 'Nombre', 'email': 'Email', 'password': 'Contraseña', 'code': 'Código', 'slug': 'Identificador'}


@app.exception_handler(mobile_api.AppDisabled)
@app.exception_handler(courier_api.AppDisabled)
async def app_disabled(request: Request, exc):
    return JSONResponse({'ok': False, 'maintenance': True, 'error': exc.message}, status_code=503, headers={'Retry-After': '120'})


@app.exception_handler(courier_api.AuthError)
async def courier_auth_error(request: Request, exc: courier_api.AuthError):
    return JSONResponse({'ok': False, 'error': 'Tu sesión expiró. Volvé a entrar.'}, status_code=401)


@app.exception_handler(csrf.CSRFError)
async def csrf_error(request: Request, exc):
    logger.warning('CSRF: envio rechazado en %s (origen %s)', request.url.path, request.headers.get('origin') or '-')
    message = 'La página venció o el envío no vino de Trappi. Volvé a cargarla y probá de nuevo.'
    if request.headers.get('x-requested-with') == 'fetch' or 'application/json' in (request.headers.get('accept') or ''):
        return JSONResponse({'ok': False, 'error': message}, status_code=403)
    return HTMLResponse('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                        '<div style="font-family:system-ui,sans-serif;max-width:520px;margin:15vh auto;padding:24px">'
                        f'<h2>No se pudo guardar</h2><p>{message}</p><p><a href="javascript:history.back()">← Volver</a></p></div>', status_code=403)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """La API sigue respondiendo JSON (la app lo usa); en el panel y la web un formulario mal cargado
    muestra un mensaje entendible en vez del JSON crudo de FastAPI."""
    if request.url.path.startswith('/api'):
        return await request_validation_exception_handler(request, exc)
    fields = sorted({FIELD_LABELS.get(str(e['loc'][-1]), str(e['loc'][-1])) for e in exc.errors() if e.get('loc') and e['loc'][0] == 'body'})
    detail = f" Revisá: {', '.join(fields)}." if fields else ''
    message = f'Algún dato del formulario no es válido.{detail} Volvé atrás, corregilo y guardá de nuevo.'
    if not request.url.path.startswith('/admin'):
        try:
            return await run_in_threadpool(public.templates.TemplateResponse, request, 'public/404.html', {'message': message}, status_code=400)
        except Exception:
            pass
    return HTMLResponse('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                        '<div style="font-family:system-ui,sans-serif;max-width:520px;margin:15vh auto;padding:24px">'
                        f'<h2>No se pudo guardar</h2><p>{message}</p><p><a href="javascript:history.back()">← Volver al formulario</a></p></div>', status_code=400)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    """Red de contencion: ningun error de una ruta deja ver la pantalla en blanco de
    'Internal Server Error'. Si es un problema de base de datos (la causa mas comun,
    normalmente una migracion que falta aplicar), lo dice explicitamente."""
    logger.exception('Error no manejado en %s', request.url.path)
    is_db_error = isinstance(exc, SQLAlchemyError)
    db_hint = ' Puede ser que falte aplicar una migración reciente en el servidor.' if is_db_error else ''
    if request.url.path.startswith('/api'):
        return JSONResponse({'ok': False, 'error': f'Ocurrió un error inesperado ({type(exc).__name__}).{db_hint}'}, status_code=500)
    if request.url.path.startswith('/admin'):
        try:
            return await run_in_threadpool(admin.templates.TemplateResponse, request, 'admin/login.html', {'error': f'Ocurrió un error inesperado.{db_hint} ({type(exc).__name__})'}, status_code=500)
        except Exception:
            pass
    message = f'Algo salió mal de nuestro lado.{db_hint} Probá de nuevo en un momento, o volvé al inicio.'
    try:
        return await run_in_threadpool(public.templates.TemplateResponse, request, 'public/404.html', {'message': message}, status_code=500)
    except Exception:
        return HTMLResponse(f'<h1>Error</h1><p>{message}</p><p><a href="/">Volver al inicio</a></p>', status_code=500)


# ---------- encabezados de seguridad ----------
# El navegador no deja: meter el sitio dentro de una pagina ajena (clickjacking), cargar scripts de
# otros dominios, adivinar tipos de archivo, ni usar camara o microfono. En produccion, ademas, solo HTTPS.
from .csp import CSP  # noqa: E402
SECURITY_HEADERS = {
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'SAMEORIGIN',
    'Referrer-Policy': 'strict-origin-when-cross-origin',
    'Permissions-Policy': 'camera=(), microphone=(), payment=(), usb=(), geolocation=(self)',
    'Cross-Origin-Opener-Policy': 'same-origin-allow-popups',
}
NO_CSP = ('/docs', '/redoc')  # la documentacion de la API usa scripts de un CDN


@app.middleware('http')
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if not request.url.path.startswith(NO_CSP):
        response.headers.setdefault('Content-Security-Policy', CSP + ('; upgrade-insecure-requests' if settings.is_production else ''))
    if settings.is_production:
        response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
    if request.url.path.startswith('/admin') and 'Cache-Control' not in response.headers:
        response.headers['Cache-Control'] = 'no-store'  # el panel no queda guardado en el navegador ni en proxies
    return response


# Web institucional en su propio dominio (SITE_HOST, ej. somos.trappi.com.ar): ahí "/" es la portada de /nosotros.
SITE_PATHS = {'/': '/nosotros', '/repartidores': '/nosotros/repartidores', '/empresas': '/nosotros/empresas'}


@app.middleware('http')
async def site_host(request: Request, call_next):
    if settings.site_host and request.headers.get('host', '').split(':')[0] == settings.site_host and request.url.path in SITE_PATHS:
        request.scope['path'] = SITE_PATHS[request.url.path]
    return await call_next(request)


# La tienda web apagada desde el panel: el resto (panel, comandas, APIs de las apps) sigue andando
WEB_ALWAYS_ON = ('/admin', '/static', '/api', '/health', '/favicon', '/tareas', '/.well-known')


@app.middleware('http')
async def web_maintenance(request: Request, call_next):
    path = request.url.path
    if not path.startswith(WEB_ALWAYS_ON):
        cfg = platform.current()
        if not cfg['web_enabled']:
            from html import escape
            return HTMLResponse('<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Trappi — En mantenimiento</title>'
                                '<body style="margin:0;font-family:system-ui,sans-serif;background:#F7F5FB;color:#1B1230;display:grid;place-items:center;min-height:100vh;text-align:center;padding:24px">'
                                '<div><div style="font-size:56px">🛠️</div><h1 style="margin:.2em 0">Trapp<span style="color:#6C2BD9">i</span></h1>'
                                f'<p style="font-size:18px;max-width:420px;margin:0 auto">{escape(cfg["web_message"])}</p></div></body></html>', status_code=503, headers={'Retry-After': '120'})
    return await call_next(request)


# Paginas que no cuentan para el limite general: archivos estaticos, salud y el panel (ya pide login)
# el webhook de Mercado Pago tiene su propio límite (por firma inválida): el general podría frenar avisos de pagos reales
RATE_LIMIT_EXEMPT = ('/static', '/health', '/admin', '/favicon', '/api/payments/mercadopago/webhook')


@app.middleware('http')
async def rate_limit(request: Request, call_next):
    path = request.url.path
    if path.startswith(RATE_LIMIT_EXEMPT) and not (path == '/admin/login' and request.method == 'POST'):
        return await call_next(request)
    ip = client_ip(request)
    limiter = api_limiter if path.startswith('/api') else web_limiter
    if not limiter.check(ip):
        headers = {'Retry-After': str(limiter.retry_after(ip))}
        logger.warning('Rate limit: %s superó el límite en %s', ip, path)
        if path.startswith('/api'):
            return JSONResponse({'ok': False, 'error': 'Demasiadas consultas seguidas. Esperá un momento y probá de nuevo.'}, status_code=429, headers=headers)
        return HTMLResponse('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                            '<div style="font-family:system-ui,sans-serif;max-width:520px;margin:15vh auto;padding:24px">'
                            '<h2>Demasiadas visitas seguidas</h2><p>Esperá un minuto y volvé a cargar la página.</p></div>', status_code=429, headers=headers)
    return await call_next(request)


_DIGITS = __import__('re').compile(r'/\d+')


@app.middleware('http')
async def observe(request: Request, call_next):
    """El más externo: request_id, tiempo de cada pedido HTTP y métricas para "Estado del sistema"."""
    rid = observability.new_request_id(request.headers.get('x-request-id') or request.headers.get('cf-ray'))
    token = observability.request_id_var.set(rid)
    start = time.perf_counter()
    observability.metrics.start()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers['X-Request-ID'] = rid
        return response
    finally:
        ms = (time.perf_counter() - start) * 1000
        route = getattr(request.scope.get('route'), 'path', None) or _DIGITS.sub('/{id}', request.url.path)
        if not route.startswith('/static'):
            observability.metrics.record(route, status, ms)
            if status >= 500 or ms > 3000:  # lo raro, con su request_id (lo normal ya lo registra uvicorn)
                logger.warning('Pedido HTTP lento o con error', extra={'route': route, 'method': request.method, 'status': status, 'ms': round(ms)})
        observability.request_id_var.reset(token)


@app.get('/health/ip')
def health_ip(request: Request):
    """Diagnostico: que IP usa el servidor para los limites (solo muestra los datos de quien consulta)."""
    return {'ip': client_ip(request), 'via_cloudflare': bool(request.headers.get('cf-connecting-ip')),
            'proxy': request.client.host if request.client else None}


@app.get('/health')
def health():
    try:
        with engine.connect() as connection:
            connection.execute(text('SELECT 1'))
        return {'status': 'ok', 'database': 'ok'}
    except Exception:
        logger.exception('Health check database failed')
        return JSONResponse({'status': 'degraded', 'database': 'error'}, status_code=503)
