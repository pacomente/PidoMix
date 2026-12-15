"""Trappi Market: tablero de armado y armado producto por producto desde el celular."""
import os
import sys

import pytest


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("picking") / "picking.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["ENVIRONMENT"] = "development"
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    from fastapi.testclient import TestClient
    from app import seed
    from app.db import Base, SessionLocal, engine
    from app.main import app
    from app.models import Product, Role, Store, StoreSection, User
    from app.services.auth import hash_password
    Base.metadata.create_all(engine)
    seed.ADMIN_EMAIL = "admin@test.local"
    seed.settings.admin_password = "TestOnly-123!"
    seed.run_seed()
    with SessionLocal() as db:
        store = db.query(Store).filter_by(slug="burger-mix").one()
        other = Store(name="Otro local", slug="otro-local"); db.add(other); db.flush()
        db.add(User(email="market@test.local", password_hash=hash_password("Market-1234"), role=Role.STORE_ADMIN, store_id=store.id, active=True))
        db.add(User(email="otro@test.local", password_hash=hash_password("Otro-12345"), role=Role.STORE_ADMIN, store_id=other.id, active=True))
        hielo = StoreSection(store_id=store.id, name="Hielo", display_order=0)
        db.add(hielo); db.flush()
        db.add(Product(store_id=store.id, section_id=hielo.id, name="Hielo 2 kg", price=1500, barcode="779000000001"))
        gaseosas = StoreSection(store_id=store.id, name="Gaseosas", display_order=1)
        db.add(gaseosas); db.flush()
        db.add_all([Product(store_id=store.id, section_id=gaseosas.id, name="Gaseosa cola 2,25 L", price=3500),
                    Product(store_id=store.id, section_id=gaseosas.id, name="Gaseosa lima 2,25 L", price=3300),
                    Product(store_id=store.id, section_id=gaseosas.id, name="Gaseosa premium 2 L", price=5000)])
        db.commit()
    yield TestClient(app)
    engine.dispose()


def login(email, password):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/admin/login", data={"email": email, "password": password}, follow_redirects=False).status_code == 303
    return c


def market(slug):
    from app.db import SessionLocal
    from app.models import Setting
    from app.services import platform
    with SessionLocal() as db:
        row = db.query(Setting).filter_by(key="market_store_slug").first()
        if row: row.value = slug
        else: db.add(Setting(key="market_store_slug", value=slug))
        db.commit()
    platform.invalidate()


def new_order(env):
    from app.db import SessionLocal
    from app.models import Product, Store
    with SessionLocal() as db:
        sid = db.query(Store).filter_by(slug="burger-mix").one().id
        prods = db.query(Product).filter_by(store_id=sid, deleted=False).order_by(Product.id).all()
        hielo = next(p.id for p in prods if p.name == "Hielo 2 kg")
        other = next(p.id for p in prods if p.name != "Hielo 2 kg")
    r = env.post("/api/v1/orders", json={"items": [{"product_id": hielo, "quantity": 1}, {"product_id": other, "quantity": 2}],
                                         "delivery_method": "retiro", "first_name": "Lucía", "phone": "2914000000"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def items(oid):
    from app.db import SessionLocal
    from app.models import Order
    with SessionLocal() as db:
        o = db.get(Order, oid)
        return o.status.value, [(it.id, it.product_name, it.picked, it.missing) for it in o.items]


def test_local_comun_sigue_con_su_comandera(env):
    market("")
    c = login("market@test.local", "Market-1234")
    html = c.get("/admin/comandas").text
    assert 'data-vista="cocina"' in html and "Market · Armado" not in html
    oid = new_order(env)
    assert c.post(f"/admin/comandas/armar/{oid}/empezar").status_code == 404
    assert c.get(f"/admin/comandas/armar/{oid}", follow_redirects=False).status_code == 303


def test_armado_del_market_de_punta_a_punta(env):
    market("burger-mix")
    c = login("market@test.local", "Market-1234")
    oid = new_order(env)
    page = c.get("/admin/comandas").text
    assert "Market · Armado" in page and 'data-vista="cocina"' not in page
    assert "Empezar a armar" in page and f"#{oid}" in page and "Lleva frío" in page

    # empezar: se acepta y pasa a armando en un solo toque
    r = c.post(f"/admin/comandas/armar/{oid}/empezar").json()
    assert r["ok"] and r["url"] == f"/admin/comandas/armar/{oid}"
    status, rows = items(oid)
    assert status == "PREPARANDO"

    # la lista del celular: por pasillo y lo frío al final
    html = c.get(f"/admin/comandas/armar/{oid}").text
    assert "Hielo 2 kg" in html and "Heladera" in html
    assert html.index("Heladera") > html.index("Pasillo 1")
    assert 'data-code="779000000001"' in html

    hielo = next(i for i in rows if i[1] == "Hielo 2 kg")[0]
    other = next(i for i in rows if i[1] != "Hielo 2 kg")[0]
    d = c.post(f"/admin/comandas/armar/{oid}/item/{other}", data={"action": "pick"}).json()
    assert d == {"ok": True, "done": 1, "total": 2, "missing": 0}
    d = c.post(f"/admin/comandas/armar/{oid}/item/{hielo}", data={"action": "missing"}).json()
    assert d["done"] == 2 and d["missing"] == 1
    board = c.get("/admin/comandas/board").text
    assert "No hay" in board and "Hielo 2 kg" in board and "1 de 2" in board
    assert c.post(f"/admin/comandas/armar/{oid}/item/{hielo}", data={"action": "borrar"}).status_code == 409

    # volver atrás un tilde
    assert c.post(f"/admin/comandas/armar/{oid}/item/{hielo}", data={"action": "reset"}).json()["missing"] == 0

    # bolsa lista: pasa a Listos y ya no se puede tildar
    r = c.post(f"/admin/orders/{oid}/status", data={"status": "LISTO", "back": "/admin/comandas"}, headers={"X-Requested-With": "fetch"})
    assert r.json()["ok"]
    assert c.post(f"/admin/comandas/armar/{oid}/item/{other}", data={"action": "reset"}).status_code == 409
    assert "ya no se está armando" in c.get(f"/admin/comandas/armar/{oid}").text
    assert "Faltantes hoy" in c.get("/admin/comandas/board").text


def test_otro_local_no_toca_pedidos_del_market(env):
    market("burger-mix")
    oid = new_order(env)
    c = login("otro@test.local", "Otro-12345")
    assert c.post(f"/admin/comandas/armar/{oid}/empezar").status_code == 404
    _, rows = items(oid)
    assert c.post(f"/admin/comandas/armar/{oid}/item/{rows[0][0]}", data={"action": "pick"}).status_code == 409
    assert items(oid)[0] == "PENDIENTE"


def test_frio_por_seccion_o_por_nombre():
    from app.services.picking import is_cold
    assert is_cold("Hielo") and is_cold("Bebidas", "Helado de dulce de leche") and is_cold("Lácteos")
    assert not is_cold("Snacks", "Papas fritas 150 g")


# ---------------- reemplazos de faltantes ----------------
def pid(name):
    from app.db import SessionLocal
    from app.models import Product
    with SessionLocal() as db:
        return db.query(Product).filter_by(name=name).one().id


def gaseosa_order(env, online=False):
    """Pedido con 1 gaseosa cola y 1 hielo, ya armándose. online=True: pagado con Mercado Pago."""
    r = env.post("/api/v1/orders", json={"items": [{"product_id": pid("Gaseosa cola 2,25 L"), "quantity": 1}, {"product_id": pid("Hielo 2 kg"), "quantity": 1}],
                                         "delivery_method": "retiro", "first_name": "Lucía", "phone": "2914000000"}).json()
    if online:
        from datetime import datetime
        from app.db import SessionLocal
        from app.models import Order
        with SessionLocal() as db:
            o = db.get(Order, r["id"]); o.payment_method = "mercadopago"; o.paid_at = datetime.utcnow(); db.commit()
    c = login("market@test.local", "Market-1234")
    assert c.post(f"/admin/comandas/armar/{r['id']}/empezar").json()["ok"]
    cola = next(i for i in items(r["id"])[1] if i[1].startswith("Gaseosa cola"))[0]
    return c, r["id"], r["token"], cola


def total(oid):
    from app.db import SessionLocal
    from app.models import Order
    with SessionLocal() as db:
        o = db.get(Order, oid)
        return float(o.total), float(o.refund_due or 0)


def test_reemplazo_aceptado_cambia_el_producto_y_el_total(env):
    market("burger-mix")
    c, oid, token, cola = gaseosa_order(env)
    before = total(oid)[0]
    opts = c.get(f"/admin/comandas/armar/{oid}/item/{cola}/opciones").json()
    names = [o["name"] for o in opts["options"]]
    assert names[0] == "Gaseosa lima 2,25 L" and "Gaseosa premium 2 L" in names and "Hielo 2 kg" not in names  # misma sección, el más parecido primero
    assert c.post(f"/admin/comandas/armar/{oid}/item/{cola}/reemplazo", data={"product_id": str(pid("Gaseosa lima 2,25 L"))}).json()["ok"]
    assert "Le preguntamos a Lucía" in c.get(f"/admin/comandas/armar/{oid}").text
    assert "Esperando a Lucía" in c.get("/admin/comandas/board").text

    o = env.get(f"/api/v1/orders/{oid}?t={token}").json()
    sub = o["substitutions"][0]
    assert sub["status"] == "asked" and sub["sub_name"] == "Gaseosa lima 2,25 L" and sub["diff"] == -200 and sub["expires_at"]
    assert env.post(f"/api/v1/orders/{oid}/substitution", json={"t": "malo", "item_id": cola, "accept": True}).status_code == 404
    r = env.post(f"/api/v1/orders/{oid}/substitution", json={"t": token, "item_id": cola, "accept": True}).json()
    assert r["ok"] and r["order"]["total"] == before - 200
    line = next(i for i in r["order"]["items"] if i["name"] == "Gaseosa lima 2,25 L")
    assert line["replaced_name"] == "Gaseosa cola 2,25 L" and not line["removed"]
    assert env.post(f"/api/v1/orders/{oid}/substitution", json={"t": token, "item_id": cola, "accept": True}).status_code == 400  # no se contesta dos veces
    # ahora hay que meter la lima en la bolsa
    assert c.post(f"/admin/comandas/armar/{oid}/item/{cola}", data={"action": "pick"}).json()["ok"]
    assert "En vez de Gaseosa cola" in c.get(f"/admin/comandas/armar/{oid}").text


def test_sacarlo_descuenta_y_no_se_puede_volver_a_tildar(env):
    market("burger-mix")
    c, oid, token, cola = gaseosa_order(env)
    before = total(oid)[0]
    assert c.post(f"/admin/comandas/armar/{oid}/item/{cola}/reemplazo", data={"product_id": ""}).json()["ok"]
    assert total(oid)[0] == before - 3500
    assert c.post(f"/admin/comandas/armar/{oid}/item/{cola}", data={"action": "pick"}).status_code == 409
    o = env.get(f"/api/v1/orders/{oid}?t={token}").json()
    assert o["substitutions"][0]["status"] == "removed"
    assert next(i for i in o["items"] if i["name"].startswith("Gaseosa cola"))["line_total"] == 0
    assert "no había" in c.get(f"/admin/comandas/ticket/{oid}").text


def test_si_no_contesta_se_saca_solo(env):
    from datetime import datetime, timedelta
    from app.db import SessionLocal
    from app.models import OrderItem
    market("burger-mix")
    c, oid, token, cola = gaseosa_order(env)
    before = total(oid)[0]
    c.post(f"/admin/comandas/armar/{oid}/item/{cola}/reemplazo", data={"product_id": str(pid("Gaseosa premium 2 L"))})
    with SessionLocal() as db:
        db.get(OrderItem, cola).sub_asked_at = datetime.utcnow() - timedelta(minutes=4); db.commit()
    o = env.get(f"/api/v1/orders/{oid}?t={token}").json()
    assert o["substitutions"][0]["status"] == "removed" and o["total"] == before - 3500
    assert env.post(f"/api/v1/orders/{oid}/substitution", json={"t": token, "item_id": cola, "accept": True}).status_code == 400


def test_pago_online_nunca_cobra_de_mas_y_anota_lo_que_se_devuelve(env):
    market("burger-mix")
    c, oid, token, cola = gaseosa_order(env, online=True)
    before = total(oid)[0]
    names = [o["name"] for o in c.get(f"/admin/comandas/armar/{oid}/item/{cola}/opciones").json()["options"]]
    assert "Gaseosa premium 2 L" not in names and "Gaseosa lima 2,25 L" in names
    assert c.post(f"/admin/comandas/armar/{oid}/item/{cola}/reemplazo", data={"product_id": str(pid("Gaseosa premium 2 L"))}).status_code == 409
    c.post(f"/admin/comandas/armar/{oid}/item/{cola}/reemplazo", data={"product_id": str(pid("Gaseosa lima 2,25 L"))})
    r = env.post(f"/api/v1/orders/{oid}/substitution", json={"t": token, "item_id": cola, "accept": True}).json()
    assert r["order"]["total"] == before and r["order"]["refund_due"] == 200  # lo cobrado no cambia; se devuelven $200
    assert total(oid) == (before, 200)
    assert "hay que devolverle" in c.get("/admin/comandas/board").text



def test_superadmin_ve_el_armado_del_market(env):
    """El superadmin ve "Todas las tiendas" y un botón para el armado del Market; avisa si el slug no existe."""
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/admin/login", data={"email": "admin@test.local", "password": "TestOnly-123!"}, follow_redirects=False).status_code == 303
    market("no-existe")
    assert "No hay ningún local con el slug «no-existe»" in c.get("/admin/comandas").text
    market("burger-mix")
    page = c.get("/admin/comandas").text
    assert "Armado del Market" in page and "Market · Armado" not in page
    oid = new_order(env)
    page = c.get("/admin/comandas?market=1").text
    assert "Market · Armado" in page and f"#{oid}" in page and "Todas las tiendas" in page
    assert "Empezar a armar" in c.get("/admin/comandas/board").text  # se queda en el armado al refrescar
    assert c.post(f"/admin/comandas/armar/{oid}/empezar").json()["ok"]
    assert "Market · Armado" not in c.get("/admin/comandas?market=0").text
    assert c.post(f"/admin/comandas/armar/{oid}/item/1", data={"action": "pick"}).status_code in (404, 409)  # fuera del modo Market


def test_precio_de_costo_y_ganancia_real_del_market(env):
    """El costo se carga en el producto, queda guardado en el pedido y el tablero calcula lo que deja la mercadería."""
    from decimal import Decimal
    from app.db import SessionLocal
    from app.models import Order, Product
    from app.services import profit
    market("burger-mix")
    admin = login("market@test.local", "Market-1234")
    cola, hielo = pid("Gaseosa cola 2,25 L"), pid("Hielo 2 kg")
    with SessionLocal() as db:
        db.get(Product, cola).cost_price = Decimal("2000"); db.commit()  # el hielo queda sin costo
    r = env.post("/api/v1/orders", json={"items": [{"product_id": cola, "quantity": 2}, {"product_id": hielo, "quantity": 1}],
                                         "delivery_method": "retiro", "first_name": "Lucía", "phone": "2914000000"}).json()
    oid = r["id"]
    with SessionLocal() as db:
        o = db.get(Order, oid)
        assert {it.product_name: it.unit_cost for it in o.items} == {"Gaseosa cola 2,25 L": Decimal("2000.00"), "Hielo 2 kg": None}
        db.get(Product, cola).cost_price = Decimal("9999"); db.commit()  # cambia después: el pedido guarda el de ese momento
    with SessionLocal() as db:
        before = profit.summarize(db, profit.period("hoy"))
    assert admin.post(f"/admin/comandas/armar/{oid}/empezar").json()["ok"]
    for st in ("LISTO", "ENTREGADO"):
        assert admin.post(f"/admin/orders/{oid}/status", data={"status": st, "back": "/admin/comandas"}, headers={"X-Requested-With": "fetch"}).json()["ok"]
    with SessionLocal() as db:
        s = profit.summarize(db, profit.period("hoy"))
        o = db.get(Order, oid)
        b = profit.order_profit(o)["breakdown"]
    assert s.market_orders == before.market_orders + 1
    assert s.market_cogs - before.market_cogs == Decimal("4000.00")  # 2 × $2.000, no los $9.999 nuevos
    assert s.market_missing_cost - before.market_missing_cost == 1  # el hielo sin costo
    assert s.market_store_net - before.market_store_net == b["store_net"]
    assert s.market_own == s.market_store_net - s.market_cogs
    assert s.net == s.total.profit + s.subscriptions + s.caja - s.cancelled_cost  # la mercadería va dentro de la ganancia de cada pedido
    assert s.total.goods - before.total.goods == s.market_own - before.market_own
    with SessionLocal() as db:
        line = next(pr for x, pr in profit.summarize(db, profit.period("hoy"), keep_lines=True).lines if x.id == oid)
    assert line["goods"] == b["store_net"] - Decimal("4000.00") and line["profit"] == b["trappi_income"] + line["goods"]
    assert line["status"] == "gain"  # sin comisión igual gana: la mercadería es de Trappi
    page = admin_page()
    assert "Trappi Market" in page and "Costo de la mercadería" in page and "sin precio de costo" in page


def admin_page():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/admin/login", data={"email": "admin@test.local", "password": "TestOnly-123!"}, follow_redirects=False).status_code == 303
    return c.get("/admin/finanzas/tablero?periodo=hoy").text


def test_formulario_de_producto_guarda_el_costo(env):
    from decimal import Decimal
    from fastapi.testclient import TestClient
    from app.db import SessionLocal
    from app.main import app
    from app.models import Product
    c = TestClient(app)
    assert c.post("/admin/login", data={"email": "admin@test.local", "password": "TestOnly-123!"}, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        p = db.get(Product, pid("Gaseosa lima 2,25 L"))
        form = {"name": p.name, "price": "3300", "store_id": str(p.store_id), "section_id": str(p.section_id or ""), "cost_price": "2.150"}
    assert c.post(f"/admin/products/{p.id}/edit", data=form, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        assert db.get(Product, p.id).cost_price == Decimal("2150.00")
    form.pop("cost_price")
    c.post(f"/admin/products/{p.id}/edit", data=form, follow_redirects=False)  # sin el campo: no lo borra
    with SessionLocal() as db:
        assert db.get(Product, p.id).cost_price == Decimal("2150.00")
    page = c.get("/admin/products").text
    assert "costo $2.150" in page and "ganás 35 %" in page  # (3.300 − 2.150) / 3.300


def test_lo_mas_pedido_sale_de_las_ventas(env):
    """«Lo más pedido» (inicio y Buscar): primero lo que más se vendió en pedidos entregados, después los destacados."""
    from app.db import SessionLocal
    from app.models import Order, OrderItem, OrderStatus
    from sqlalchemy import func, select
    with SessionLocal() as db:
        top = db.execute(select(OrderItem.product_name, func.sum(OrderItem.quantity)).join(Order, Order.id == OrderItem.order_id)
                         .where(Order.status == OrderStatus.ENTREGADO).group_by(OrderItem.product_id, OrderItem.product_name)
                         .order_by(func.sum(OrderItem.quantity).desc())).first()
    assert top is not None  # viene de la prueba del precio de costo
    popular = env.get("/api/v1/home").json()["popular"]
    assert popular and popular[0]["name"] == top[0]


def test_si_no_queda_ningun_producto_se_cancela_solo(env):
    """Se sacaron todos los productos (o vencieron los reemplazos): el pedido se cancela solo y no queda «Entregado» por $0."""
    from datetime import datetime
    from app.db import SessionLocal
    from app.models import Order
    market("burger-mix")
    c, oid, token, cola = gaseosa_order(env)
    hielo = next(i for i in items(oid)[1] if i[1] == "Hielo 2 kg")[0]
    assert c.post(f"/admin/comandas/armar/{oid}/item/{cola}/reemplazo", data={"product_id": ""}).json()["ok"]
    assert items(oid)[0] == "PREPARANDO"  # todavía queda el hielo
    assert c.post(f"/admin/comandas/armar/{oid}/item/{hielo}/reemplazo", data={"product_id": ""}).json()["ok"]
    assert items(oid)[0] == "CANCELADO"
    o = env.get(f"/api/v1/orders/{oid}?t={token}").json()
    assert o["status"] == "CANCELADO" and all(i["removed"] for i in o["items"]) and not o["refund_due"]
    assert "ya no se está armando" in c.get(f"/admin/comandas/armar/{oid}").text
    # pagado online: se anota todo lo que pagó para devolverle
    c, oid, token, cola = gaseosa_order(env, online=True)
    paid = total(oid)[0]
    hielo = next(i for i in items(oid)[1] if i[1] == "Hielo 2 kg")[0]
    c.post(f"/admin/comandas/armar/{oid}/item/{cola}/reemplazo", data={"product_id": ""})
    c.post(f"/admin/comandas/armar/{oid}/item/{hielo}/reemplazo", data={"product_id": ""})
    assert items(oid)[0] == "CANCELADO" and total(oid) == (paid, paid)


def test_lo_mas_pedido_de_la_web_no_repite_las_ofertas(env):
    """Web: «Lo más pedido» sale de las ventas y no repite lo que ya está en «Ofertas de hoy»."""
    import re
    from decimal import Decimal
    from app.db import SessionLocal
    from app.models import Product
    with SessionLocal() as db:
        p = db.get(Product, pid("Gaseosa premium 2 L")); p.previous_price = Decimal("6000"); db.commit()  # queda en ofertas
    html = env.get("/").text
    assert "Ofertas de hoy" in html and "Lo más pedido" in html
    ofertas = html[html.index("Ofertas de hoy"):]
    ofertas = ofertas[:ofertas.index("</section>")]
    mas = html[html.index("Lo más pedido"):]
    mas = mas[:mas.index("</section>")]
    assert "Gaseosa premium 2 L" in ofertas and "Gaseosa premium 2 L" not in mas
    with SessionLocal() as db:
        db.get(Product, pid("Gaseosa premium 2 L")).previous_price = None; db.commit()
