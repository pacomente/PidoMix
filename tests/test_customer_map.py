"""Mapa de clientes: solo superadmin, pedidos agrupados en cuadraditos y nunca una ubicación exacta suelta."""
import os
import sys
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

ADMIN = {"email": "admin@test.local", "password": "TestOnly-123!"}
OWNER = {"email": "dueno-mapa@test.local", "password": "Dueno-1234"}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("mapa") / "mapa.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["ENVIRONMENT"] = "development"
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    from app import seed
    from app.db import Base, SessionLocal, engine
    from app.models import Customer, Order, OrderStatus, Role, Store, User
    from app.services.auth import hash_password
    Base.metadata.create_all(engine)
    seed.ADMIN_EMAIL = ADMIN["email"]
    seed.settings.admin_password = ADMIN["password"]
    seed.run_seed()
    now = datetime.utcnow()
    with SessionLocal() as db:
        s = db.query(Store).first()
        s.lat, s.lng = -38.7190, -62.2650
        db.add(User(email=OWNER["email"], password_hash=hash_password(OWNER["password"]), role=Role.STORE_ADMIN, store_id=s.id, active=True))

        def order(lat, lng, phone, zone, status=OrderStatus.ENTREGADO, days=3):
            db.add(Order(store_id=s.id, customer=Customer(first_name="C", last_name="X", phone=phone), delivery_method="delivery",
                         subtotal=Decimal("10000"), shipping=0, total=Decimal("10000"), status=status, lat=lat, lng=lng, zone_name=zone,
                         distance_km=2.0, created_at=now - timedelta(days=days)))
        # centro: 8 pedidos en la misma cuadra (6 clientes, 2 vuelven); norte lejos del local: 5 pedidos; una casa sola: 1 pedido
        for i in range(8):
            order(-38.71901 + i * 0.00001, -62.26501, f"29140000{i % 6:02d}", "Centro")
        for i in range(5):
            order(-38.6900 + i * 0.00001, -62.2400, f"29150000{i:02d}", "Norte")
        order(-38.7500, -62.3000, "2916000000", "Oeste")  # una sola casa: no puede aparecer
        for i in range(10):  # la misma persona pide 10 veces desde su casa (el teléfono escrito de distintas formas): es un cliente
            order(-38.7600, -62.2200, ["+54 9 291 470-0000", "0291 15 470-0000", "2914700000"][i % 3], "Sur")
        order(-38.7190, -62.2650, "2917000000", "Centro", status=OrderStatus.CANCELADO)
        order(-38.7190, -62.2650, "2918000000", "Centro", days=40)  # período anterior
        db.commit()
    yield
    engine.dispose()


def login(who):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/admin/login", data=who, follow_redirects=False).status_code == 303
    return c


def test_agrupa_sin_ubicaciones_sueltas(env):
    from app.db import SessionLocal
    from app.services import customer_map
    with SessionLocal() as db:
        r = customer_map.build(db, "30d")
    assert r.orders == 24 and r.prev_orders == 1 and r.customers == 13  # los 10 pedidos de la misma persona son 1 cliente
    assert sorted(c["n"] for c in r.cells) == [5, 6] and r.hidden == 11  # se cuentan personas: ni la casa sola ni el que pide 10 veces salen
    assert {c["orders"] for c in r.cells} == {5, 8}
    assert max(r.cells, key=lambda c: c["level"])["orders"] == 8  # el color sale de los pedidos
    assert all(c["n"] >= customer_map.MIN_CELL for c in r.cells)
    zones = {z["name"]: z for z in r.zones}
    assert zones["Centro"]["orders"] == 8 and zones["Centro"]["customers"] == 6 and zones["Centro"]["cancel_pct"] == 11
    assert zones["Sur"]["orders"] == 10 and zones["Sur"]["customers"] == 1 and zones["Sur"]["repeat_pct"] == 100
    assert r.top_zone == "Sur" and r.top_zone_pct == 42
    assert r.far and r.far["n"] == 5 and r.far["km"] >= customer_map.FAR_KM  # norte: mucha demanda y el local lejos
    assert any(o["kind"] == "locales" for o in r.opportunities)


def test_solo_superadmin_y_sin_puntos_exactos(env):
    page = login(ADMIN).get("/admin/mapa-clientes").text
    assert "Mapa de clientes" in page and "Por zona de envío" in page and "Centro" in page and "Oportunidades" in page
    assert "-38.75" not in page and "-62.3" not in page and "-38.76" not in page and "-62.22" not in page  # ninguna casa aparece
    assert "2916000000" not in page and "2914000000" not in page  # ni teléfonos
    assert "Mapa de clientes" in login(ADMIN).get("/admin/mapa-clientes?periodo=7d&horario=noche&finde=1").text
    owner = login(OWNER).get("/admin/mapa-clientes", follow_redirects=False)
    assert owner.status_code in (302, 303) or "Mapa de clientes" not in owner.text


def test_el_mismo_cliente_aunque_cambie_como_escribe_el_telefono(env):
    from types import SimpleNamespace as NS
    from app.services.analytics import customer_aliases, customer_key, phone_key
    same = ["+54 9 291 412-3456", "0291 15 412-3456", "291 4123456", "(0291) 4123456", "5492914123456", "2914123456"]
    assert {phone_key(x) for x in same} == {"2914123456"}
    assert phone_key("011 15 5555-1234") == "1155551234" and phone_key("+54 9 11 5555-1234") == "1155551234"
    assert phone_key("") is None and phone_key("123") is None
    con = NS(account_id=7, customer=NS(phone="291 4123456"))
    sin = NS(account_id=None, customer=NS(phone="0291 15 412-3456"))
    assert customer_key(sin) == "p2914123456"
    assert customer_key(sin, customer_aliases([con, sin])) == customer_key(con) == "a7"  # pidió una vez con cuenta: es esa cuenta
