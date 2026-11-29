"""Web institucional (/nosotros): aparte de la tienda, con zonas, locales y postulaciones de repartidores y empresas."""
import os
import sys

import pytest


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("site") / "site.db"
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


def client():
    from fastapi.testclient import TestClient
    from app.main import app
    from app.routers import site
    site.apply_limiter.clear() if hasattr(site.apply_limiter, "clear") else None
    return TestClient(app)


def token(c, path):
    import re
    return re.search(r'name="csrf_token" value="([^"]+)"', c.get(path).text).group(1)


def test_la_portada_esta_aparte_de_la_tienda(env):
    c = client()
    r = c.get("/nosotros")
    assert r.status_code == 200 and "Un lugar para" in r.text and "/nosotros/repartidores" in r.text and "/sumate" in r.text
    assert "Un lugar para" in r.text and "Preguntas frecuentes" in r.text
    assert "data-count=\"" not in r.text  # los números arrancan apagados
    home = c.get("/").text  # la tienda sigue igual, con el aviso para conocer Trappi
    assert "¿Querés saber más de Trappi?" in home and 'href="/nosotros"' in home


def test_postularse_como_repartidor(env):
    from app.db import SessionLocal
    from app.models import City, PartnerApplication
    c = client()
    with SessionLocal() as db:
        city = db.query(City).first()
    t = token(c, "/nosotros/repartidores")
    bad = c.post("/nosotros/repartidores", data={"csrf_token": t, "name": "Fe", "phone": "12", "city": "", "vehicle": "moto"})
    assert "Revisá" in bad.text and "WhatsApp" in bad.text
    data = {"csrf_token": t, "name": "Federico Gómez", "phone": "291 400-1122", "city": str(city.id) if city else "", "city_other": "" if city else "Bahía Blanca",
            "vehicle": "moto", "accept": "1"}
    ok = c.post("/nosotros/repartidores", data=data)
    assert "Recibimos tu postulación" in ok.text
    again = c.post("/nosotros/repartidores", data=data)  # no se duplica: devuelve el mismo trámite
    with SessionLocal() as db:
        rows = db.query(PartnerApplication).filter_by(kind="repartidor").all()
        assert len(rows) == 1 and rows[0].phone == "2914001122" and rows[0].code in again.text
    robot = c.post("/nosotros/repartidores", data={**data, "phone": "2915550000", "website": "spam"})
    assert "Recibimos" in robot.text
    with SessionLocal() as db:
        assert db.query(PartnerApplication).count() == 1  # el campo oculto frena a los robots


def test_empresa_de_transporte_y_panel(env):
    from app.db import SessionLocal
    from app.models import PartnerApplication
    c = client()
    t = token(c, "/nosotros/empresas")
    r = c.post("/nosotros/empresas", data={"csrf_token": t, "company": "Motos del Sur", "name": "Laura Paz", "phone": "2914556677", "city": "",
                                            "city_other": "Punta Alta", "fleet_kind": "motos", "vehicles": "12", "accept": "1"})
    assert "Recibimos tu postulación" in r.text
    adm = client()
    assert adm.post("/admin/login", data={"email": "admin@test.local", "password": "TestOnly-123!"}, follow_redirects=False).status_code == 303
    page = adm.get("/admin/postulaciones")
    assert page.status_code == 200 and "Motos del Sur" in page.text and "Federico Gómez" in page.text and "wa.me" in page.text
    with SessionLocal() as db:
        a = db.query(PartnerApplication).filter_by(kind="empresa").one()
    tk = __import__("re").search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    assert adm.post(f"/admin/postulaciones/{a.id}", data={"csrf_token": tk, "action": "aprobar", "note": "Arrancan el lunes"}, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        a = db.get(PartnerApplication, a.id)
        assert a.status == "aprobada" and a.notes == "Arrancan el lunes"


def test_dominio_propio(env, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "site_host", "somos.trappi.test")
    c = client()
    r = c.get("/", headers={"host": "somos.trappi.test"})
    assert r.status_code == 200 and "Un lugar para" in r.text and 'href="/repartidores"' in r.text
    assert c.get("/repartidores", headers={"host": "somos.trappi.test"}).status_code == 200
    assert "¿Querés saber más" in c.get("/").text  # en el dominio de la tienda, "/" sigue siendo la tienda


def test_los_numeros_salen_de_la_base(env):
    from app.db import SessionLocal
    from app.models import Setting
    from app.routers import site
    from app.services import platform
    with SessionLocal() as db:
        db.add(Setting(key="site_show_stats", value="1")); db.commit()
    platform.invalidate() if hasattr(platform, "invalidate") else None
    site._STATS.clear()
    r = client().get("/nosotros")
    assert 'data-count="' in r.text and "pedidos entregados" in r.text and "repartidores" in r.text
