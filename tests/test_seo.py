"""SEO: títulos y descripciones por página, canonical, noindex en lo privado, datos estructurados,
páginas "Delivery en {ciudad}" / "{rubro} en {ciudad}", sitemap y robots."""
import json
import os
import re
import sys

import pytest


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("seo") / "seo.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["ENVIRONMENT"] = "development"
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    from app import seed
    from app.db import Base, SessionLocal, engine
    from app.models import City, Store
    Base.metadata.create_all(engine)
    seed.ADMIN_EMAIL = "admin@test.local"
    seed.settings.admin_password = "TestOnly-123!"
    seed.run_seed()
    with SessionLocal() as db:
        s = db.query(Store).first()
        city = db.query(City).first()
        info = {"store": s.slug, "city": city.slug if city else None, "rubro": s.store_category.slug if s.store_category else None,
                "rubro_name": s.store_category.name if s.store_category else None, "city_name": city.name if city else None}
    yield info
    engine.dispose()


def client():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def lds(html):
    return [json.loads(x) for x in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]


def test_paginas_de_delivery_por_ciudad_y_rubro(env):
    assert env["city"], "el seed tiene que crear una ciudad"
    c = client()
    assert c.get("/delivery", follow_redirects=False).headers["location"] == f"/delivery/{env['city']}"
    page = c.get(f"/delivery/{env['city']}").text
    assert f"<h1>Delivery en {env['city_name']}" in page and f"/tienda/{env['store']}" in page and "Preguntas frecuentes" in page
    assert {"BreadcrumbList", "FAQPage", "ItemList"} <= {d["@type"] for d in lds(page)}
    assert 'rel="canonical"' in page and "noindex" not in page
    if env["rubro"]:
        r = c.get(f"/delivery/{env['city']}/{env['rubro']}").text
        assert f"{env['rubro_name']} con delivery en {env['city_name']}" in r and f"/tienda/{env['store']}" in r
        assert c.get(f"/delivery/{env['city']}/no-existe", follow_redirects=False).status_code == 301
    assert c.get("/delivery/ciudad-inventada").status_code == 404


def test_local_con_titulo_descripcion_y_datos_estructurados(env):
    page = client().get(f"/tienda/{env['store']}").text
    assert page.count('<meta name="description"') == 1  # una sola descripción
    title = re.search(r"<title>(.*?)</title>", page).group(1)
    assert env["city_name"] in title and "delivery" in title.lower()
    data = lds(page)
    biz = next(d for d in data if d["@type"] in ("Restaurant", "Store"))
    assert biz["url"].endswith(f"/tienda/{env['store']}") and biz["address"]["addressCountry"] == "AR"
    assert any(d["@type"] == "BreadcrumbList" for d in data)


def test_inicio_privadas_sitemap_y_robots(env):
    c = client()
    home = c.get("/").text
    assert {"Organization", "WebSite"} <= {d["@type"] for d in lds(home)} and "Delivery en" in home
    assert f'href="/delivery/{env["city"]}"' in home  # el pie enlaza las páginas por ciudad
    assert '<meta name="robots" content="noindex' in c.get("/checkout").text
    assert 'rel="canonical" href="http://testserver/tiendas"' in c.get("/tiendas?q=pizza&sort=rapidos").text  # sin filtros
    sm = c.get("/sitemap.xml").text
    assert f"/delivery/{env['city']}</loc>" in sm and f"/tienda/{env['store']}</loc>" in sm and "/sumate</loc>" in sm and "<lastmod>" in sm
    robots = c.get("/robots.txt").text
    assert "Disallow: /admin" in robots and "Disallow: /checkout" in robots and "Sitemap: http://testserver/sitemap.xml" in robots


def test_google_tag_manager_solo_en_la_web_publica(env):
    """El contenedor de Tag Manager va en las páginas públicas (y la CSP lo deja cargar), nunca en el panel.
    Un ID con otro formato no se imprime en el <script>."""
    from app.db import SessionLocal
    from app.models import Setting
    from app.services import platform
    c = client()
    home = c.get("/")
    assert 'googletagmanager.com/gtm.js?id=GTM-WFM2D3XP' in home.text
    assert "https://www.googletagmanager.com" in home.headers["content-security-policy"]
    assert "googletagmanager" in c.get("/sumate").text
    assert "googletagmanager" not in c.get("/admin/login").text
    with SessionLocal() as db:
        db.add(Setting(key="gtm_id", value='GTM-1"><script>alert(1)</script>'))
        db.commit()
    platform.invalidate()
    assert "googletagmanager" not in c.get("/").text
    with SessionLocal() as db:
        db.query(Setting).filter_by(key="gtm_id").delete()
        db.commit()
    platform.invalidate()
