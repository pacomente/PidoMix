"""Mails con diseño (descuento para clientes) y el chequeo de notificaciones de la app de clientes en el panel."""
import os
import re
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("mails") / "mails.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["ENVIRONMENT"] = "development"
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    from app import seed
    from app.db import Base, engine
    Base.metadata.create_all(engine)
    seed.ADMIN_EMAIL = "admin@test.local"
    seed.settings.admin_password = "TestOnly-123!"
    seed.run_seed()
    yield
    engine.dispose()


def test_mail_de_descuento_con_diseno_y_datos_escapados(env):
    from app.services import retention
    r = {"store_name": "La <b>Esquina</b>", "text": "Hace 3 semanas pediste en La Esquina. ¿Querés pedir de nuevo?"}
    v = NS(amount=Decimal("2500"), min_order=Decimal("12000"), expires_at=datetime.utcnow() + timedelta(days=7))
    h = retention.reminder_html(NS(first_name="Lucía"), r, v, "https://trappi.com.ar/tienda/x", "https://trappi.com.ar/novedades/baja?t=abc")
    assert "Te guardamos un descuento, Lucía" in h and "$2.500" in h and "pedidos desde $12.000" in h and "Vence el" in h
    assert "https://trappi.com.ar/novedades/baja?t=abc" in h and "No recibir más" in h
    assert "<b>Esquina</b>" not in h and "La &lt;b&gt;Esquina&lt;/b&gt;" in h  # lo que viene de datos no rompe el HTML
    sin = retention.reminder_html(NS(first_name=None), r, None, "https://x", "https://y")
    assert "¿Pedimos de nuevo?" in sin and "Tu descuento" not in sin


def test_chequeo_de_notificaciones_sin_firebase(env):
    from app.db import SessionLocal
    from app.services import push
    with SessionLocal() as db:
        d = push.diagnose(db)
    assert not d["ok"] and "FIREBASE_SERVICE_ACCOUNT" in d["detail"] and d["hint"]
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/admin/login", data={"email": "admin@test.local", "password": "TestOnly-123!"}, follow_redirects=False).status_code == 303
    page = c.get("/admin/settings").text
    assert "Probar notificaciones de la app de clientes" in page
    tok = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    r = c.post("/admin/settings/push-test", data={"csrf_token": tok, "order": "#12"}).text
    assert "No anda" in r and "FIREBASE_SERVICE_ACCOUNT" in r


def test_chequeo_de_notificaciones_valida_sin_molestar(env, monkeypatch):
    """Con Firebase: valida los teléfonos con validate_only (no suena nada) y separa los que ya no existen."""
    from app.db import SessionLocal
    from app.models import Order, PushToken
    from app.services import push
    sent = []
    monkeypatch.setattr(push, "_service_account", lambda: {"project_id": "trappi-test", "client_email": "x", "private_key": "y"})
    monkeypatch.setattr(push, "_access_token", lambda info: "tok")
    def fake_probe(info, token, payload, dry):
        sent.append((token, dry))
        return "dead" if token == "viejo" else "ok"
    monkeypatch.setattr(push, "_probe", fake_probe)
    with SessionLocal() as db:
        from app.models import OrderStatus, Store
        s = db.query(Store).first()
        o = Order(store_id=s.id, origin="app", delivery_method="retiro", subtotal=Decimal("10000"), shipping=0, total=Decimal("10000"),
                  status=OrderStatus.CONFIRMADO, created_at=datetime.utcnow())
        db.add(o); db.flush()
        db.add_all([PushToken(order_id=o.id, token="nuevo"), PushToken(order_id=o.id, token="viejo")])
        db.commit()
        d = push.diagnose(db, o.id)
    assert d["ok"] and d["valid"] == 1 and d["dead"] == 1 and "trappi-test" in d["detail"]
    assert all(dry for t, dry in sent[:2])  # el chequeo general no hace sonar nada
    assert d["test"]["ok"] and any(not dry for t, dry in sent)  # la prueba al pedido sí es de verdad
