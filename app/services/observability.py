"""Observabilidad sin servicios extra (sirve en una sola instancia de Render):

- Logs estructurados: en producción cada línea es un JSON con nivel, hora, request_id y, si corresponde, order_id.
  Render los muestra tal cual y se pueden filtrar (ej. buscar "order_id": 1234 para ver toda la vida de un pedido).
- request_id: cada pedido HTTP tiene un id (el X-Request-ID que manda Cloudflare/Render, o uno nuevo); va en la
  respuesta, en los logs y en Sentry, así un error reportado se encuentra en los logs.
- order_log(): una línea por cada cosa importante que le pasa a un pedido (estado, cadete, pago), con su nivel.
- Métricas en memoria de los últimos 15 minutos (pedidos por minuto, latencia p50/p95, errores 5xx, rutas lentas)
  para la pantalla "Estado del sistema" del panel. Se pierden al reiniciar: para historia larga, Sentry.

No se registran datos personales: ni nombres, ni teléfonos, ni direcciones, ni el cuerpo de los pedidos.
"""
import contextvars
import json
import logging
import threading
import time
import uuid
from collections import deque

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar('request_id', default=None)
order_id_var: contextvars.ContextVar[int | None] = contextvars.ContextVar('order_id', default=None)

STARTED = time.time()
_RESERVED = set(vars(logging.makeLogRecord({})).keys()) | {'message', 'asctime'}


class ContextFilter(logging.Filter):
    """Agrega request_id y order_id a cada línea de log."""
    def filter(self, record):
        record.request_id = request_id_var.get()
        if getattr(record, 'order_id', None) is None:
            record.order_id = order_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record):
        out = {'ts': time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(record.created)) + f'.{int(record.msecs):03d}Z',
               'level': record.levelname, 'logger': record.name, 'msg': record.getMessage()}
        for k, v in vars(record).items():
            if k not in _RESERVED and not k.startswith('_') and v is not None:
                out[k] = v if isinstance(v, (str, int, float, bool)) else str(v)
        if record.exc_info:
            out['exc'] = self.formatException(record.exc_info)[-4000:]
        return json.dumps(out, ensure_ascii=False)


def setup_logging(json_logs: bool) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if json_logs else logging.Formatter('%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s'))
    handler.addFilter(ContextFilter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)


_orders = logging.getLogger('pidomix.orders')


def order_log(order_id: int | None, event: str, level: int = logging.INFO, **fields) -> None:
    """Una línea por cada cosa importante de un pedido. fields: solo datos no personales (estado, montos, ids)."""
    try:
        _orders.log(level, event, extra={'order_id': order_id, 'event': event, **{k: v for k, v in fields.items() if k not in _RESERVED}})
    except Exception:  # loguear nunca rompe un pedido
        pass


def new_request_id(incoming: str | None) -> str:
    rid = (incoming or '').strip()[:64]
    return rid if rid and all(ch.isalnum() or ch in '-_.' for ch in rid) else uuid.uuid4().hex[:16]


# ---------- métricas en memoria ----------

WINDOW_MINUTES = 15


class Metrics:
    def __init__(self):
        self._lock = threading.Lock()
        self._minutes: deque = deque(maxlen=WINDOW_MINUTES)  # (minuto, pedidos, errores 5xx, 4xx)
        self._lat: deque = deque(maxlen=3000)  # (cuándo, ms, ruta)
        self.in_flight = 0

    def start(self):
        with self._lock:
            self.in_flight += 1

    def record(self, route: str, status: int, ms: float):
        now = time.time()
        minute = int(now // 60)
        with self._lock:
            self.in_flight = max(0, self.in_flight - 1)
            if not self._minutes or self._minutes[-1][0] != minute:
                self._minutes.append([minute, 0, 0, 0])
            m = self._minutes[-1]
            m[1] += 1
            m[2] += status >= 500
            m[3] += 400 <= status < 500
            self._lat.append((now, ms, route))

    def snapshot(self) -> dict:
        now = time.time()
        with self._lock:
            minutes = [list(m) for m in self._minutes if m[0] >= int(now // 60) - WINDOW_MINUTES]
            lat = [(t, ms, r) for t, ms, r in self._lat if now - t <= WINDOW_MINUTES * 60]
            in_flight = self.in_flight
        values = sorted(ms for _, ms, _ in lat)

        def pct(p):
            return round(values[min(len(values) - 1, int(len(values) * p))]) if values else None
        routes: dict[str, list[float]] = {}
        for _, ms, r in lat:
            routes.setdefault(r, []).append(ms)
        slow = sorted(({'route': r, 'count': len(v), 'avg_ms': round(sum(v) / len(v)), 'max_ms': round(max(v))} for r, v in routes.items()),
                      key=lambda x: -x['avg_ms'])[:8]
        total = sum(m[1] for m in minutes)
        return {'requests': total, 'errors_5xx': sum(m[2] for m in minutes), 'errors_4xx': sum(m[3] for m in minutes),
                'per_minute': [{'minute': time.strftime('%H:%M', time.localtime(m[0] * 60)), 'requests': m[1], 'errors': m[2]} for m in minutes],
                'p50_ms': pct(0.5), 'p95_ms': pct(0.95), 'max_ms': round(values[-1]) if values else None,
                'slow_routes': slow, 'in_flight': in_flight, 'uptime_s': int(now - STARTED)}


metrics = Metrics()


def memory_mb() -> float | None:
    try:
        with open('/proc/self/status') as f:
            for line in f:
                if line.startswith('VmRSS:'):
                    return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:
        return None
