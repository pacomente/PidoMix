from datetime import datetime, timedelta, timezone

from ..models import StoreStatus

try:
    from zoneinfo import ZoneInfo
    LOCAL_TZ = ZoneInfo("America/Argentina/Buenos_Aires")
except Exception:  # sin base tzdata en el sistema
    LOCAL_TZ = timezone(timedelta(hours=-3))


def local_now() -> datetime:
    return datetime.now(LOCAL_TZ)


def local_day_start_utc(days_back: int = 0) -> datetime:
    """Medianoche local (Argentina) de hace N dias, como datetime UTC naive (como se guarda created_at)."""
    start = local_now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_back)
    return start.astimezone(timezone.utc).replace(tzinfo=None)


def to_local(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ)


def is_open(store) -> bool:
    if store.status != StoreStatus.ACTIVA or getattr(store, "is_paused", False):
        return False
    return open_at(store, local_now())


def open_at(store, now: datetime) -> bool:
    """Si el horario del local cubre ese momento (hora local). No mira la pausa ni el estado."""
    if hasattr(store, "closed_on") and store.closed_dates and store.closed_on(now.date()):  # feriado o vacaciones
        return False
    current = now.strftime("%H:%M")
    todays = [h for h in store.hours if h.weekday == now.weekday()]
    if not todays:
        return True
    for h in todays:
        if h.closed:
            continue
        if h.open_time <= h.close_time:
            if h.open_time <= current <= h.close_time:
                return True
        elif current >= h.open_time or current <= h.close_time:  # horario que cruza medianoche
            return True
    return False


_DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def open_text(store) -> str:
    """Texto para el cliente cuando el local esta cerrado: 'Abre hoy a las 18:00'."""
    if store.status == StoreStatus.CERRADA:
        return "Cerrado temporalmente"
    if getattr(store, "closed_dates", None) and store.closed_on(local_now().date()):
        return f"Hoy cerrado: {store.closed_on(local_now().date())}"
    if getattr(store, "is_paused", False) and store.status == StoreStatus.ACTIVA and open_at(store, to_local(store.paused_until)):
        return f"Vuelve a tomar pedidos a las {to_local(store.paused_until).strftime('%H:%M')}"
    now = local_now()
    current = now.strftime("%H:%M")
    for offset in range(8):
        weekday = (now.weekday() + offset) % 7
        if getattr(store, "closed_dates", None) and store.closed_on((now + timedelta(days=offset)).date()):
            continue
        slots = sorted((h.open_time for h in store.hours if h.weekday == weekday and not h.closed))
        if offset == 0:
            slots = [s for s in slots if s > current]
        if slots:
            when = "hoy" if offset == 0 else ("mañana" if offset == 1 else f"el {_DAYS[weekday]}")
            return f"Abre {when} a las {slots[0]}"
    return "Cerrado por ahora"


def closes_text(store) -> str | None:
    """Abierto ahora: hasta qué hora ("Abierto hasta las 02:00"). None si está cerrado o no tiene horario cargado."""
    if not is_open(store):
        return None
    now = local_now()
    current = now.strftime("%H:%M")
    for day in (now.weekday(), (now.weekday() - 1) % 7):  # el turno de anoche que cruza la medianoche
        for h in store.hours:
            if h.weekday != day or h.closed:
                continue
            crosses = h.open_time > h.close_time
            if day == now.weekday() and ((not crosses and h.open_time <= current <= h.close_time) or (crosses and current >= h.open_time)):
                return f"Abierto hasta las {h.close_time}"
            if day != now.weekday() and crosses and current <= h.close_time:
                return f"Abierto hasta las {h.close_time}"
    return None


def product_closed_text(product, at: datetime | None = None) -> str | None:
    """Si el producto esta en una seccion con franja horaria y ahora (o a la hora programada) no se pide: el motivo."""
    sec = getattr(product, "section", None)
    if not sec or not sec.available_from:
        return None
    return sec.closed_text(at or local_now())
