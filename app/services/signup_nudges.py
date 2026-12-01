"""Recordatorios "terminá tu local" a los comercios que se dieron de alta solos (/sumate) y todavía no avisaron que están listos.

- A los 1, 3 y 7 días de darse de alta, como mucho 3 en total, entre las 10 y las 20 (hora de Argentina).
- Por mail a quien se anotó y, si activó los avisos en su panel, también como notificación web.
- Cada recordatorio dice qué le falta (menú, horarios, ubicación, logo) con el link para hacerlo.
- Se cortan solos cuando avisa "Ya está listo", cuando Trappi lo publica o lo rechaza, o si se apaga en Configuración comercial.
- Cada envío se "reserva" con un UPDATE condicional sobre nudges_sent: aunque haya varios procesos, sale una sola vez.

Por WhatsApp no sale solo: un mensaje que inicia Trappi necesita una plantilla aprobada por Meta y saldo en Bird.
Para eso, en Solicitudes está el botón "Recordarle por WhatsApp" con el mensaje ya armado.
"""
import logging
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..config import settings
from ..models import MerchantApplication, Store
from . import email, platform, self_signup
from .store_hours import to_local

log = logging.getLogger(__name__)
AFTER_DAYS = (1, 3, 7)  # el recordatorio n sale cuando pasaron AFTER_DAYS[n] días desde el alta
HOURS = range(10, 20)  # horario en que se mandan (hora local)


def _base() -> str:
    return (settings.public_base_url or 'https://trappi.com.ar').rstrip('/')


def missing(db: Session, store: Store) -> list[dict]:
    return [c for c in self_signup.checklist(db, store) if not c['ok']]


def message(db: Session, app: MerchantApplication, store: Store, n: int) -> tuple[str, str]:
    """(asunto, texto) del recordatorio número n (0, 1 o 2)."""
    first = (app.owner_name or '').split()[0] if app.owner_name else ''
    todo = missing(db, store)
    lines = [f'• {c["text"]}: {_base()}{c["href"]}' for c in todo]
    subject = [f'{store.name}: te falta poco para estar en Trappi', f'{store.name} todavía no está publicado',
               f'¿Te ayudamos a terminar {store.name}?'][min(n, 2)]
    intro = [f'¡Hola{" " + first if first else ""}! Ya armaste {store.name} en Trappi. Para que los clientes te empiecen a pedir te falta:',
             f'Hola{" " + first if first else ""}, {store.name} todavía no está publicado. Esto es lo que falta:',
             f'Hola{" " + first if first else ""}, vemos que {store.name} quedó a medio armar. Si te trabaste en algo, respondé este mail o escribinos y te damos una mano. Lo que falta:'][min(n, 2)]
    body = '\n'.join([intro, '', *lines] if lines else [intro.split(':')[0] + '.', '', '¡Ya tenés todo cargado!'])
    body += (f'\n\nCuando esté todo, entrá a tu panel y tocá "Ya está listo, revísenlo": lo revisamos y lo publicamos.\n'
             f'Tu panel: {_base()}/admin\n\nEl tutorial del panel te muestra dónde está cada cosa: {_base()}/admin/ayuda')
    return subject, body


def due(app: MerchantApplication, now: datetime) -> bool:
    n = app.nudges_sent or 0
    return n < len(AFTER_DAYS) and now - app.created_at >= timedelta(days=AFTER_DAYS[n])


def run(db: Session, now: datetime | None = None) -> int:
    """Manda los recordatorios que correspondan. Devuelve cuántos salieron."""
    now = now or datetime.utcnow()
    if not platform.get(db, 'signup_nudges') or to_local(now).hour not in HOURS:
        return 0
    rows = db.scalars(select(MerchantApplication).where(
        MerchantApplication.store_id.is_not(None), MerchantApplication.status.in_(('nueva', 'contactada')),
        MerchantApplication.nudges_sent < len(AFTER_DAYS), MerchantApplication.created_at <= now - timedelta(days=AFTER_DAYS[0]))).all()
    sent = 0
    for app in rows:
        if not due(app, now):
            continue
        store = db.get(Store, app.store_id)
        if store is None or store.account_status != 'pendiente':
            continue
        n = app.nudges_sent or 0
        claimed = db.execute(update(MerchantApplication).where(MerchantApplication.id == app.id, MerchantApplication.nudges_sent == n)
                             .values(nudges_sent=n + 1, nudged_at=now)).rowcount
        db.commit()
        if claimed != 1:
            continue  # otro proceso ya lo mandó
        subject, body = message(db, app, store, n)
        if email.configured() and app.email and not app.email.endswith('.local'):
            try:
                email.send(app.email, subject, body)
            except Exception:  # el aviso es opcional: se reintenta con el próximo recordatorio
                log.warning('No se pudo mandar el recordatorio a %s', app.code, exc_info=True)
        try:
            from .owner_alerts import push_store
            todo = missing(db, store)
            push_store(db, store.id, {'title': f'🛠 {store.name} todavía no está publicado', 'tag': 'signup-nudge', 'url': '/admin',
                                      'body': ('Te falta: ' + ', '.join(c['text'][0].lower() + c['text'][1:] for c in todo[:3])) if todo
                                      else 'Ya tenés todo: tocá "Ya está listo, revísenlo".'})
        except Exception:
            pass
        sent += 1
    return sent


def whatsapp_text(db: Session, app: MerchantApplication) -> str | None:
    """El mensaje del botón "Recordarle por WhatsApp" de Solicitudes (lo manda el superadmin desde su WhatsApp)."""
    store = db.get(Store, app.store_id) if app.store_id else None
    if store is None:
        return None
    first = (app.owner_name or '').split()[0] if app.owner_name else ''
    todo = missing(db, store)
    falta = '\n'.join(f'• {c["text"]}' for c in todo) or '• ¡Nada! Solo tocar "Ya está listo, revísenlo" en el inicio del panel'
    return (f'Hola {first}, te escribo de Trappi 👋 Vimos que empezaste a armar {store.name}. Para publicarlo te falta:\n{falta}\n\n'
            f'Entrás desde {_base()}/admin. ¿Te doy una mano con algo?')
