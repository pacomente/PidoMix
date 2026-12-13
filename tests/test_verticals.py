"""Trappi Market (el local de Trappi, arriba de todo en el inicio) y Tiendas (los rubros que no son comida)."""
import os
import sys
from datetime import datetime
from types import SimpleNamespace

import pytest

ADMIN = {"email": "admin@test.local", "password": "TestOnly-123!"}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("verticals") / "verticals.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["ENVIRONMENT"] = "development"
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    from app import seed
    from app.db import Base, SessionLocal, engine
    from app.models import Store, StoreCategory
    Base.metadata.create_all(engine)
    seed.ADMIN_EMAIL = ADMIN["email"]
    seed.settings.admin_password = ADMIN["password"]
    seed.run_seed()
    with SessionLocal() as db:
        ferre = StoreCategory(name="Ferretería", slug="ferreteria")
        libre = StoreCategory(name="Librería", slug="libreria")
        db.add_all([ferre, libre]); db.flush()
        db.add_all([Store(name="Ferretería El Tornillo", slug="el-tornillo", store_category_id=ferre.id),
                    Store(name="Librería La Hoja", slug="la-hoja", store_category_id=libre.id),
                    Store(name="Trappi Market", slug="trappi-market")])
        db.commit()
    from fastapi.testclient import TestClient
    from app.main import app
    yield TestClient(app)
    engine.dispose()


def setting(**values):
    from app.db import SessionLocal
    from app.models import Setting
    from app.services import platform
    with SessionLocal() as db:
        for k, v in values.items():
            row = db.query(Setting).filter_by(key=k).first()
            if row: row.value = str(v)
            else: db.add(Setting(key=k, value=str(v)))
        db.commit()
    platform.invalidate()


def test_sin_market_configurado_no_aparece(env):
    setting(market_store_slug="")
    home = env.get("/api/v1/home").json()
    assert home["market"] is None
    assert env.get("/api/v1/stores/trappi-market").json()["store"].get("market") is None


def test_el_market_sale_arriba_con_su_diseno(env):
    setting(market_store_slug="trappi-market")
    home = env.get("/api/v1/home").json()
    m = home["market"]
    assert m["slug"] == "trappi-market" and m["market"] and m["rubro"] == "market" and m["catalog_style"] == "grid"
    detail = env.get("/api/v1/stores/trappi-market").json()["store"]
    assert detail["market"] and detail["rubro"] == "market"
    # los demás locales no cambian
    assert env.get("/api/v1/stores/burger-mix").json()["store"].get("market") is None


def test_tiendas_junta_los_rubros_que_no_son_comida(env):
    home = env.get("/api/v1/home").json()
    assert home["tiendas"] == {"count": 2}
    assert not {"Ferretería", "Librería"} & {c["name"] for c in home["store_categories"]}  # no se repiten en la grilla de rubros
    t = env.get("/api/v1/tiendas").json()
    names = {s["name"] for s in t["stores"]}
    assert names == {"Ferretería El Tornillo", "Librería La Hoja"}  # la hamburguesería y el Market no son Tiendas
    keys = {r["key"]: r for r in t["rubros"]}
    assert set(keys) == {"ferreteria", "libreria"} and keys["ferreteria"]["label"] == "Ferretería" and keys["ferreteria"]["count"] == 1
    only = env.get(f"/api/v1/tiendas?category_id={keys['libreria']['id']}").json()
    assert [s["name"] for s in only["stores"]] == ["Librería La Hoja"] and len(only["rubros"]) == 2  # filtrar no esconde los otros rubros
    assert all(s["rubro"] in ("ferreteria", "libreria") for s in t["stores"])


def test_tiendas_se_puede_apagar(env):
    setting(tiendas_enabled="0")
    assert env.get("/api/v1/home").json()["tiendas"] is None and env.get("/api/v1/tiendas").json()["stores"] == []
    setting(tiendas_enabled="1")


def test_abierto_hasta(monkeypatch):
    from app.models import StoreStatus
    from app.services import store_hours
    h = lambda wd, a, b: SimpleNamespace(weekday=wd, open_time=a, close_time=b, closed=False)
    store = SimpleNamespace(status=StoreStatus.ACTIVA, is_paused=False, closed_dates=None, hours=[h(4, "18:00", "02:00")])
    monkeypatch.setattr(store_hours, "local_now", lambda: datetime(2026, 12, 11, 23, 40))  # viernes 23:40
    assert store_hours.closes_text(store) == "Abierto hasta las 02:00"
    monkeypatch.setattr(store_hours, "local_now", lambda: datetime(2026, 12, 12, 1, 15))  # sábado 01:15: sigue el turno del viernes
    assert store_hours.closes_text(store) == "Abierto hasta las 02:00"
    monkeypatch.setattr(store_hours, "local_now", lambda: datetime(2026, 12, 11, 15, 0))  # cerrado
    assert store_hours.closes_text(store) is None


def test_el_market_se_apaga_sin_borrar_el_slug(env):
    setting(market_store_slug="trappi-market", market_enabled=False)
    assert env.get("/api/v1/home").json()["market"] is None
    setting(market_enabled=True)
    assert env.get("/api/v1/home").json()["market"]["slug"] == "trappi-market"
