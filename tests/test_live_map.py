"""Mapa en vivo del panel (/admin/mapa): colores por atraso, cadetes con su recorrido, asignar desde el mapa y permisos."""
import os
import sys
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

ADMIN = {"email": "admin@test.local", "password": "TestOnly-123!"}
OWNER = {"email": "dueno-mapa@test.local", "password": "Dueno-Mapa-123!"}
STORE = (-38.7183, -62.2663)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("livemap") / "livemap.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["ENVIRONMENT"] = "development"
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    from app import seed
    from app.db import Base, SessionLocal, engine
    from app.models import Courier, Order, OrderStatus, Role, Store, User
    from app.services import platform
    from app.services.auth import hash_password
    Base.metadata.create_all(engine)
    seed.ADMIN_EMAIL = ADMIN["email"]
    seed.settings.admin_password = ADMIN["password"]
    seed.run_seed()
    platform.invalidate()
    now = datetime.utcnow()
    ids = {}
    with SessionLocal() as db:
        a = Store(name="Burger Mapa", slug="burger-mapa", lat=STORE[0], lng=STORE[1], account_status="activo")
        b = Store(name="Otro Local", slug="otro-local", lat=-38.71, lng=-62.27, account_status="activo")
        db.add_all([a, b]); db.flush()
        db.add(User(email=OWNER["email"], password_hash=hash_password(OWNER["password"]), role=Role.STORE_ADMIN, store_id=a.id))
        busy = Courier(name="Lucas Pérez", phone="2915000001", pin_hash="x", vehicle="moto", online=True, lat=-38.715, lng=-62.26, location_at=now)
        free = Courier(name="Ana Gómez", phone="2915000002", pin_hash="x", vehicle="bici", online=True, lat=-38.719, lng=-62.267, location_at=now)
        db.add_all([busy, free]); db.flush()

        def order(store, minutes_ago, ready, status, courier=None, lat=-38.72, lng=-62.27):
            o = Order(store_id=store.id, delivery_method="delivery", payment_method="efectivo", subtotal=Decimal(10000), shipping=Decimal(1000),
                      total=Decimal(11000), status=status, address="Alsina 200", lat=lat, lng=lng, created_at=now - timedelta(minutes=minutes_ago),
                      confirmed_at=now - timedelta(minutes=minutes_ago), ready_minutes=ready, courier_id=courier.id if courier else None,
                      courier_assigned_at=now if courier else None)
            db.add(o); db.flush()
            return o.id
        ids["late"] = order(a, 60, 20, OrderStatus.EN_CAMINO, busy)          # prometido hace 20 min
        ids["wait"] = order(a, 25, 20, OrderStatus.LISTO)                    # listo, sin cadete, todavía en hora
        ids["slow"] = order(a, 30, 20, OrderStatus.PREPARANDO, busy)          # faltan 10' ... -> se fuerza abajo
        ids["ok"] = order(a, 2, 25, OrderStatus.CONFIRMADO, busy)
        ids["other"] = order(b, 5, 25, OrderStatus.LISTO)
        db.get(Order, ids["slow"]).ready_minutes = 15  # listo a los 15 + 20 de margen = 35; pasaron 30 -> faltan 5: demorado
        db.commit()
        ids.update(busy=busy.id, free=free.id, store=a.id)
    yield ids
    engine.dispose()


def login(creds):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/admin/login", data=creds, follow_redirects=False).status_code == 303
    return c


def test_superadmin_ve_todo_con_colores(env):
    c = login(ADMIN)
    page = c.get("/admin/mapa")
    assert page.status_code == 200 and "lm-map" in page.text and "Mapa en vivo" in page.text
    d = c.get("/admin/mapa.json").json()
    states = {o["id"]: o["state"] for o in d["orders"]}
    assert states[env["late"]] == "late" and states[env["wait"]] == "wait" and states[env["slow"]] == "slow" and states[env["ok"]] == "ok"
    assert env["other"] in states
    assert [o["state"] for o in d["orders"]][0] == "late"  # los atrasados primero
    assert d["kpis"]["late"] == 1 and d["kpis"]["on_the_way"] == 1 and d["kpis"]["free"] == 1
    lucas = next(x for x in d["couriers"] if x["id"] == env["busy"])
    assert not lucas["free"] and len(lucas["path"]) >= 2 and lucas["name"] == "Lucas"
    late = next(o for o in d["orders"] if o["id"] == env["late"])
    assert late["note"].startswith("+") and late["courier"]["name"] == "Lucas" and not late["can_assign"]
    assert next(o for o in d["orders"] if o["id"] == env["wait"])["can_assign"]


def test_comercio_ve_solo_lo_suyo_y_asigna(env):
    c = login(OWNER)
    d = c.get("/admin/mapa.json").json()
    ids = {o["id"] for o in d["orders"]}
    assert env["other"] not in ids and env["wait"] in ids
    assert all(s["name"] == "Burger Mapa" for s in d["stores"])
    assert c.get(f"/admin/mapa/candidatos/{env['other']}").status_code == 404  # pedido de otro local
    cands = c.get(f"/admin/mapa/candidatos/{env['wait']}").json()["couriers"]
    assert [x["id"] for x in cands] == [env["free"]]  # solo los libres y conectados
    csrf = c.get("/admin/mapa").text.split('name="csrf-token" content="')[1].split('"')[0]
    r = c.post(f"/admin/orders/{env['wait']}/courier", data={"courier_id": env["free"]}, headers={"x-requested-with": "fetch", "X-CSRF-Token": csrf})
    assert r.json()["ok"], r.text
    d = c.get("/admin/mapa.json").json()
    assert next(o for o in d["orders"] if o["id"] == env["wait"])["courier"]["name"] == "Ana"


def test_sin_sesion_no_ve_nada(env):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.get("/admin/mapa.json").status_code == 401
    assert c.get("/admin/mapa", follow_redirects=False).headers["location"].startswith("/admin/login")
