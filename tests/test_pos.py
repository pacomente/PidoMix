"""Caja (punto de venta): vincular la compu, cajeros con PIN, ventas (también sin internet), QR de Puntos Trappi,
comisión configurable, cierre de caja y panel del local."""
import os
import re
import sys
import uuid
from decimal import Decimal

import pytest

ADMIN = {"email": "admin@test.local", "password": "TestOnly-123!"}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("pos") / "pos.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["ENVIRONMENT"] = "development"
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    from app import seed
    from app.db import Base, SessionLocal, engine
    from app.models import PosCashier, Store, User
    from app.services.auth import hash_password
    Base.metadata.create_all(engine)
    seed.ADMIN_EMAIL = ADMIN["email"]
    seed.settings.admin_password = ADMIN["password"]
    seed.run_seed()
    with SessionLocal() as db:
        s = db.query(Store).filter_by(slug="burger-mix").one()
        db.add(User(email="caja@burger.test", password_hash=hash_password("Caja-1234"), store_id=s.id))
        db.add_all([PosCashier(store_id=s.id, name="Sofi", pin_hash=hash_password("1111")),
                    PosCashier(store_id=s.id, name="Dueño", pin_hash=hash_password("9999"), is_owner=True)])
        db.commit()
    yield
    engine.dispose()


def client():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def setting(**values):
    from app.db import SessionLocal
    from app.models import Setting
    from app.services import platform
    with SessionLocal() as db:
        for k, v in values.items():
            row = db.query(Setting).filter_by(key=k).first()
            v = "1" if v is True else "0" if v is False else str(v)
            if row: row.value = v
            else: db.add(Setting(key=k, value=v))
        db.commit()
    platform.invalidate()


def linked(c):
    r = c.post("/api/pos/v1/link", json={"email": "caja@burger.test", "password": "Caja-1234"})
    assert r.status_code == 200, r.text
    return r.json()


def test_caja_completa(env):
    from app.db import SessionLocal
    from app.models import LedgerEntry, PointsClaim, PosSale, Product, Store
    c = client()
    setting(pos_enabled=False)
    assert c.post("/api/pos/v1/link", json={"email": "caja@burger.test", "password": "Caja-1234"}).status_code == 403
    setting(pos_enabled=True, loyalty_enabled=True, loyalty_pesos_per_point=100, pos_commission_percent=1.5, pos_monthly_fee=5000, pos_daily_points_cap=300)
    assert c.post("/api/pos/v1/link", json={"email": "caja@burger.test", "password": "mal"}).status_code == 401
    me = linked(c)
    dev = {"Authorization": "Bearer " + me["token"]}
    assert {x["name"] for x in me["cashiers"]} == {"Sofi", "Dueño"} and me["points"]["enabled"]
    ids = {x["name"]: x["id"] for x in me["cashiers"]}
    assert c.post("/api/pos/v1/cashiers/login", headers=dev, json={"cashier_id": ids["Sofi"], "pin": "0000"}).status_code == 401
    sofi = c.post("/api/pos/v1/cashiers/login", headers=dev, json={"cashier_id": ids["Sofi"], "pin": "1111"}).json()["token"]
    owner = c.post("/api/pos/v1/cashiers/login", headers=dev, json={"cashier_id": ids["Dueño"], "pin": "9999"}).json()["token"]
    cat = c.get("/api/pos/v1/catalog", headers=dev).json()
    p = cat["products"][0]
    assert c.post("/api/pos/v1/shifts/open", headers={**dev, "X-Cashier": sofi}, json={"amount": 20000}).json()["opening_cash"] == 20000
    # venta: el precio lo pone el menu aunque la caja mande otro; monto libre sí lo escribe el cajero
    u1 = str(uuid.uuid4())
    sale = {"client_uuid": u1, "cashier_id": ids["Sofi"], "payment_method": "efectivo", "paid_with": 100000, "sold_at": "2026-10-14T18:00:00Z",
            "items": [{"product_id": p["id"], "quantity": 2, "unit_price": 1}, {"name": "Salsa extra", "quantity": 1, "unit_price": 500}]}
    r = c.post("/api/pos/v1/sales", headers=dev, json={"sales": [sale]}).json()["results"][0]
    expected = p["price"] * 2 + 500
    assert r["ok"] and r["total"] == expected and r["number"] == 1
    assert r["points"] == min(int(expected // 100), 300) and r["claim"]["url"].endswith("/puntos/q/" + r["claim"]["code"])
    # la misma venta subida dos veces (se cortó internet) no se duplica
    again = c.post("/api/pos/v1/sales", headers=dev, json={"sales": [sale]}).json()["results"][0]
    assert again["id"] == r["id"]
    # otra venta: el tope diario de puntos frena (300 por día)
    r2 = c.post("/api/pos/v1/sales", headers=dev, json={"sales": [{**sale, "client_uuid": str(uuid.uuid4()), "payment_method": "mercadopago", "paid_with": None}]}).json()["results"][0]
    assert r2["ok"] and r["points"] + r2["points"] <= 300
    # una venta inválida no frena a las demás
    bad = c.post("/api/pos/v1/sales", headers=dev, json={"sales": [{**sale, "client_uuid": str(uuid.uuid4()), "items": [{"product_id": 999999, "quantity": 1}]},
                                                                    {**sale, "client_uuid": str(uuid.uuid4()), "payment_method": "transferencia", "paid_with": None}]}).json()["results"]
    assert not bad[0]["ok"] and bad[1]["ok"]
    with SessionLocal() as db:
        sid = db.query(Store).filter_by(slug="burger-mix").one().id
        comm = db.query(LedgerEntry).filter_by(store_id=sid, kind="pos_commission").all()
        assert len(comm) == 3 and float(comm[0].amount) == -round(expected * 0.015, 2)
        assert db.query(LedgerEntry).filter_by(store_id=sid, kind="pos_fee").count() == 1  # una vez por mes
    # el cliente escanea el QR y suma los puntos (una sola vez)
    code = r["claim"]["code"]
    w = client()
    page = w.get(f"/puntos/q/{code}").text
    assert "Ingresá para sumarlos" in page and str(r["points"]) in page
    from app.models import ClientAccount
    from app.services import accounts
    with SessionLocal() as db:
        acct = ClientAccount(email="cliente@pos.test"); db.add(acct); db.commit(); aid = acct.id
    from app.services import pos
    with SessionLocal() as db:
        pos.claim(db, code, db.get(ClientAccount, aid)); db.commit()
        from app.services import loyalty
        assert loyalty.balance(db, aid).points == r["points"]
        with pytest.raises(pos.PosError):
            pos.claim(db, code, db.get(ClientAccount, aid))
    assert "ya se sumaron" in w.get(f"/puntos/q/{code}").text
    # anular: solo el dueño; devuelve la comisión y el QR ya no sirve
    assert c.post(f"/api/pos/v1/sales/{r2['id']}/void", headers={**dev, "X-Cashier": sofi}).status_code == 403
    v = c.post(f"/api/pos/v1/sales/{r2['id']}/void", headers={**dev, "X-Cashier": owner}).json()
    assert v["voided"]
    # cierre de caja: solo el dueño, con el efectivo contado
    assert c.post("/api/pos/v1/shifts/close", headers={**dev, "X-Cashier": sofi}, json={"amount": 0}).status_code == 403
    summary = c.post("/api/pos/v1/shifts/close", headers={**dev, "X-Cashier": owner}, json={"amount": 20000 + expected - 100}).json()
    assert summary["sales"] == 2 and summary["by_method"]["efectivo"]["total"] == expected and summary["difference"] == -100
    # desvincular desde el panel: el token de la caja deja de servir
    a = client()
    assert a.post("/admin/login", data={"email": "caja@burger.test", "password": "Caja-1234"}, follow_redirects=False).status_code == 303
    page = a.get("/admin/caja").text
    assert "Descargar Trappi Caja" in page and "Sofi" in page and "1,5 %" not in page
    tok = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    assert "PIN de 4 a 6" in a.post("/admin/caja/cajeros", data={"name": "Mati", "pin": "12", "csrf_token": tok}).text
    a.post("/admin/caja/desvincular", data={"csrf_token": tok})
    assert c.get("/api/pos/v1/me", headers=dev).status_code == 401
    setting(pos_commission_percent=0, pos_monthly_fee=0, loyalty_enabled=False)


def test_la_caja_suma_al_tablero_financiero(env):
    """Lo que Trappi gana con la caja (comisión por venta y abono, sin las anuladas) entra en el resultado del tablero."""
    from datetime import datetime
    from app.db import SessionLocal
    from app.models import PosSale
    from app.services import profit
    with SessionLocal() as db:
        sales = db.query(PosSale).all()
        assert sales and any(x.voided for x in sales)  # viene de test_caja_completa: hay una anulada
        live = [x for x in sales if not x.voided]
        s = profit.summarize(db, profit.period("hoy"))
        assert s.caja_sales == len(live)
        assert s.caja_commission == sum((Decimal(x.commission) for x in live), Decimal("0"))
        assert s.caja_fees == Decimal("5000")
        assert s.caja == s.caja_commission + s.caja_fees - s.caja_points
        assert s.net == s.total.profit + s.subscriptions + s.caja - s.cancelled_cost
        today = profit.to_local(datetime.utcnow()).date()
        assert s.by_day[today].caja == s.caja
        be = profit.break_even(db, Decimal("1000"))
        assert be["other"] >= s.caja and be["needed"] == 0  # la caja ya cubre un costo fijo chico
    c = client()
    assert c.post("/admin/login", data=ADMIN, follow_redirects=False).status_code == 303
    page = c.get("/admin/finanzas/tablero?periodo=hoy").text
    assert "Trappi Caja" in page and "Comisiones de la caja" in page and "Abono de la caja" in page


def test_condiciones_por_comercio(env):
    from app.db import SessionLocal
    from app.models import Store
    from app.services import pos
    setting(pos_enabled=False)
    a = client()
    assert a.post("/admin/login", data=ADMIN, follow_redirects=False).status_code == 303
    with SessionLocal() as db:
        sid = db.query(Store).filter_by(slug="burger-mix").one().id
    page = a.get(f"/admin/caja?store={sid}").text
    tok = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    a.post(f"/admin/caja/plan?store={sid}", data={"enabled": "on", "percent": "2", "fee": "", "csrf_token": tok})
    with SessionLocal() as db:
        s = db.get(Store, sid)
        assert pos.available(db, s) and pos.commission(db, s) == (Decimal("2.00"), Decimal("0.00"))


def test_pagar_con_puntos_en_el_mostrador(env):
    """QR fijo del local + código de la caja: el cliente confirma, se descuentan sus puntos y la venta sale con el descuento."""
    from app.db import SessionLocal
    from app.models import ClientAccount, LedgerEntry, PointsPayment, Store
    from app.services import accounts, loyalty
    setting(pos_enabled=True, loyalty_enabled=True, loyalty_pesos_per_point=100, loyalty_point_value=1, loyalty_min_redeem=100,
            loyalty_max_percent=50, pos_points_trappi_percent=40, pos_daily_points_cap=0)
    c = client()
    me = linked(c)
    dev = {"Authorization": "Bearer " + me["token"]}
    assert me["points_pay"]["enabled"] and "/puntos/local/" in me["points_pay"]["counter_url"]
    counter = me["points_pay"]["counter_url"].rsplit("/", 1)[1]
    ids = {x["name"]: x["id"] for x in me["cashiers"]}
    sofi = c.post("/api/pos/v1/cashiers/login", headers=dev, json={"cashier_id": ids["Sofi"], "pin": "1111"}).json()["token"]
    owner = c.post("/api/pos/v1/cashiers/login", headers=dev, json={"cashier_id": ids["Dueño"], "pin": "9999"}).json()["token"]
    cash = {**dev, "X-Cashier": sofi}
    p = c.get("/api/pos/v1/catalog", headers=dev).json()["products"][0]
    total = p["price"] * 3
    with SessionLocal() as db:
        acct = ClientAccount(email="puntos@pos.test", first_name="Juana"); db.add(acct); db.commit(); aid = acct.id
        loyalty._add(db, aid, "adjust", 800, note="regalo"); db.commit()
        token = accounts.app_token(db.get(ClientAccount, aid))
    app_h = {"Authorization": "Bearer " + token}
    # la caja pide el pago con el total y recibe un código de 4 números
    req = c.post("/api/pos/v1/points-payments", headers=cash, json={"amount": total}).json()
    assert len(req["code"]) == 4 and req["status"] == "pending"
    # código equivocado: no encuentra nada (y cuenta como intento)
    wrong = "0000" if req["code"] != "0000" else "1111"
    assert c.post(f"/api/v1/points/counter/{counter}/quote", headers=app_h, json={"code": wrong}).status_code == 404
    # el cliente ve cuánto se descuenta antes de confirmar: tope 50 % del ticket y su saldo
    q = c.post(f"/api/v1/points/counter/{counter}/quote", headers=app_h, json={"code": req["code"]}).json()
    expected = min(800, int(total * 0.5))
    assert q["ok"] and q["points"] == expected and q["discount"] == expected and q["rest"] == total - expected
    ok = c.post(f"/api/v1/points/counter/{counter}/confirm", headers=app_h, json={"code": req["code"]}).json()
    assert ok["ok"] and ok["balance"] == 800 - expected
    # el mismo código no se puede usar dos veces
    assert c.post(f"/api/v1/points/counter/{counter}/confirm", headers=app_h, json={"code": req["code"]}).status_code == 404
    st = c.get(f"/api/pos/v1/points-payments/{req['id']}", headers=dev).json()
    assert st["status"] == "confirmed" and st["customer"] == "Juana" and st["discount"] == expected
    # si el ticket cambió, la venta no usa los puntos
    base = {"cashier_id": ids["Sofi"], "payment_method": "efectivo", "items": [{"product_id": p["id"], "quantity": 3}], "points_payment_id": req["id"]}
    bad = c.post("/api/pos/v1/sales", headers=dev, json={"sales": [{**base, "client_uuid": str(uuid.uuid4()), "items": [{"product_id": p["id"], "quantity": 2}]}]}).json()["results"][0]
    assert not bad["ok"] and "cambió" in bad["error"]
    sale = c.post("/api/pos/v1/sales", headers=dev, json={"sales": [{**base, "client_uuid": str(uuid.uuid4()), "paid_with": total}]}).json()["results"][0]
    assert sale["ok"] and sale["total"] == total - expected and sale["points_discount"] == expected
    with SessionLocal() as db:
        sid = db.query(Store).filter_by(slug="burger-mix").one().id
        part = db.query(LedgerEntry).filter_by(store_id=sid, kind="pos_points").one()
        assert float(part.amount) == round(expected * 0.4, 2)  # lo que pone Trappi se le acredita al local
        assert db.get(PointsPayment, req["id"]).status == "used"
    # no se puede usar el mismo pago en otra venta
    again = c.post("/api/pos/v1/sales", headers=dev, json={"sales": [{**base, "client_uuid": str(uuid.uuid4())}]}).json()["results"][0]
    assert not again["ok"]
    # anular la venta: vuelven los puntos y se saca la parte de Trappi
    c.post(f"/api/pos/v1/sales/{sale['id']}/void", headers={**dev, "X-Cashier": owner})
    with SessionLocal() as db:
        assert loyalty.balance(db, aid).points == 800 + sale["points"] * 0  # el QR de la venta anulada no se sumó
        assert sum(float(e.amount) for e in db.query(LedgerEntry).filter_by(store_id=sid, kind="pos_points")) == 0
    # cancelar desde la caja después de confirmar: también vuelven
    req2 = c.post("/api/pos/v1/points-payments", headers=cash, json={"amount": total}).json()
    assert c.post(f"/api/v1/points/counter/{counter}/confirm", headers=app_h, json={"code": req2["code"]}).json()["ok"]
    assert c.post(f"/api/pos/v1/points-payments/{req2['id']}/cancel", headers=dev).json()["status"] == "cancelled"
    with SessionLocal() as db:
        assert loyalty.balance(db, aid).points == 800
    # la web: sin cuenta pide ingresar; con el QR de otro lado, avisa
    w = client()
    assert "Ingresá para usar tus puntos" in w.get(f"/puntos/local/{counter}").text
    assert w.get("/puntos/local/noexiste").status_code == 404
    # el panel muestra el QR para imprimir
    a = client()
    a.post("/admin/login", data={"email": "caja@burger.test", "password": "Caja-1234"})
    assert "Imprimir QR del mostrador" in a.get("/admin/caja").text
    poster = a.get("/admin/caja/qr-mostrador").text
    assert "<svg" in poster and counter in poster and "/admin/caja/qr-mostrador.pdf" in poster
    pdf = a.get("/admin/caja/qr-mostrador.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and counter.encode() in pdf.content
    setting(loyalty_enabled=False, pos_points_trappi_percent=0)


def test_publicidad_de_la_app_en_el_ticket_de_la_caja(env):
    from app.db import SessionLocal
    from app.models import Setting
    from app.services import platform
    data = linked(client())
    promo = data["store"]["app_promo"]
    assert promo["title"] == "¡PEDÍ DESDE TU CASA!" and "Burger Mix" in promo["text"] and "{local}" not in promo["text"]
    assert promo["url"] == platform.PLAY_STORE_URL
    with SessionLocal() as db:  # Trappi la apaga: la caja no la imprime
        db.add(Setting(key="ticket_app_promo", value="0"))
        db.commit()
    platform.invalidate()
    assert linked(client())["store"]["app_promo"] is None
    with SessionLocal() as db:
        db.query(Setting).filter_by(key="ticket_app_promo").delete()
        db.commit()
    platform.invalidate()


def test_formato_supermercado_con_peso_y_ganancia_del_market(env):
    """Trappi elige el formato de la caja (supermercado). Los productos por peso se cobran por los gramos de la balanza,
    cada línea guarda su costo y, si es el Market, el tablero suma lo que dejó la mercadería del mostrador."""
    from app.db import SessionLocal
    from app.models import PosSale, Product, Setting, Store
    from app.services import platform, profit
    setting(pos_enabled=True, pos_commission_percent=0, pos_monthly_fee=0)
    with SessionLocal() as db:
        store = db.query(Store).filter_by(slug="burger-mix").one()
        queso = Product(store_id=store.id, name="Queso de máquina", price=Decimal("12900"), sold_by_weight=True, cost_price=Decimal("8000"))
        leche = Product(store_id=store.id, name="Leche entera 1 L", price=Decimal("1450"), barcode="7790001", stock=10, cost_price=Decimal("1000"))
        db.add_all([queso, leche]); db.commit()
        sid, qid, lid = store.id, queso.id, leche.id
    a = client()
    assert a.post("/admin/login", data=ADMIN, follow_redirects=False).status_code == 303
    page = a.get(f"/admin/caja?store={sid}").text
    assert "Formato de la caja" in page and "Supermercado" in page
    tok = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    a.post(f"/admin/caja/funciones?store={sid}", data={"csrf_token": tok, "format": "super", "f_stock": "1"})
    c = client()
    me = linked(c)
    assert me["format"] == "super" and me["features"]["stock"]
    dev = {"Authorization": "Bearer " + me["token"]}
    cat = {p["id"]: p for p in c.get("/api/pos/v1/catalog", headers=dev).json()["products"]}
    assert cat[qid]["by_weight"] and cat[qid]["price"] == 12900 and "by_weight" not in cat[lid] and cat[lid]["stock"] == 10
    cashier = next(x["id"] for x in me["cashiers"] if x["name"] == "Sofi")
    sale = {"cashier_id": cashier, "payment_method": "efectivo", "sold_at": "2026-10-14T18:00:00Z"}
    # sin el peso no se acepta: el precio por kg no es lo que se cobra
    bad = c.post("/api/pos/v1/sales", headers=dev, json={"sales": [{**sale, "client_uuid": str(uuid.uuid4()), "items": [{"product_id": qid, "quantity": 1}]}]}).json()["results"][0]
    assert not bad["ok"] and "peso" in bad["error"]
    r = c.post("/api/pos/v1/sales", headers=dev, json={"sales": [{**sale, "client_uuid": str(uuid.uuid4()), "items": [
        {"product_id": qid, "quantity": 1, "grams": 350}, {"product_id": lid, "quantity": 2}]}]}).json()["results"][0]
    assert r["ok"] and r["total"] == 4515 + 2900, r
    with SessionLocal() as db:
        s = db.get(PosSale, r["id"])
        import json
        items = json.loads(s.items)
        assert items[0]["grams"] == 350 and items[0]["name"] == "Queso de máquina · 350 g" and items[0]["unit_cost"] == 2800
        assert items[1]["unit_cost"] == 1000 and db.get(Product, lid).stock == 8
        before = profit.summarize(db, profit.period("hoy"))
        assert before.market_caja_sales == 0  # todavía no es el Market
        db.add(Setting(key="market_store_slug", value="burger-mix")); db.commit()
        platform.invalidate()
        s = profit.summarize(db, profit.period("hoy"))
        mine = [x for x in db.query(PosSale).filter_by(store_id=sid, voided=False).all() if x.created_at >= profit.period("hoy").start]
        assert s.market_caja_sales == len(mine) and r["id"] in {x.id for x in mine}
        assert s.net == s.total.profit + s.subscriptions + s.caja + s.market_caja_goods - s.cancelled_cost
        db.query(Setting).filter_by(key="market_store_slug").delete(); db.commit()
        platform.invalidate()
    # esta venta sola: 7.415 cobrados − la comisión de la caja − (2.800 + 2 × 1.000) de costo
    from app.services.profit import _market_caja, Summary
    with SessionLocal() as db:
        db.add(Setting(key="market_store_slug", value="burger-mix")); db.commit(); platform.invalidate()
        one = Summary(period=profit.period("hoy"))
        _market_caja(db, one, [PosSale.id == r["id"]])
        assert one.market_caja_goods == Decimal("2615.00") - Decimal(db.get(PosSale, r["id"]).commission)
        db.query(Setting).filter_by(key="market_store_slug").delete(); db.commit(); platform.invalidate()
    page = a.get("/admin/finanzas/tablero?periodo=hoy").text
    assert "Resultado de Trappi" in page
    a.post(f"/admin/caja/funciones?store={sid}", data={"csrf_token": tok, "format": "kiosco"})
    assert linked(client())["format"] == "kiosco"
    a.post(f"/admin/caja/funciones?store={sid}", data={"csrf_token": tok, "format": "otro"})  # uno que no existe no cambia nada
    assert linked(client())["format"] == "kiosco"
    a.post(f"/admin/caja/funciones?store={sid}", data={"csrf_token": tok, "format": "gastro"})
    assert linked(client())["format"] == "gastro"


def test_tiendas_cambio_resta_y_devuelve_el_stock(env):
    """Formato tiendas: en un cambio, lo que el cliente devuelve resta del ticket y vuelve al stock (y se saca si se anula).
    No se puede devolver más de lo que lleva: para devolver plata se anula la venta original."""
    from app.db import SessionLocal
    from app.models import Product, Store
    setting(pos_enabled=True, pos_commission_percent=0, pos_monthly_fee=0)
    with SessionLocal() as db:
        store = db.query(Store).filter_by(slug="burger-mix").one()
        remera = Product(store_id=store.id, name="Remera básica", price=Decimal("14900"), stock=5)
        buzo = Product(store_id=store.id, name="Buzo canguro", price=Decimal("29900"), stock=2)
        db.add_all([remera, buzo]); db.commit()
        sid, rid, bid = store.id, remera.id, buzo.id
    a = client()
    assert a.post("/admin/login", data=ADMIN, follow_redirects=False).status_code == 303
    tok = re.search(r'name="csrf_token" value="([^"]+)"', a.get(f"/admin/caja?store={sid}").text).group(1)
    a.post(f"/admin/caja/funciones?store={sid}", data={"csrf_token": tok, "format": "tiendas"})
    c = client()
    me = linked(c)
    assert me["format"] == "tiendas"
    dev = {"Authorization": "Bearer " + me["token"]}
    cashier = next(x["id"] for x in me["cashiers"] if x["name"] == "Sofi")
    owner = c.post("/api/pos/v1/cashiers/login", headers=dev, json={"cashier_id": next(x["id"] for x in me["cashiers"] if x["is_owner"]), "pin": "9999"}).json()["token"]
    base = {"cashier_id": cashier, "payment_method": "efectivo", "sold_at": "2026-10-14T18:00:00Z"}
    # devuelve un buzo ($29.900) y lleva dos remeras ($29.800): no alcanza, se anula la venta original
    bad = c.post("/api/pos/v1/sales", headers=dev, json={"sales": [{**base, "client_uuid": str(uuid.uuid4()), "items": [
        {"product_id": rid, "quantity": 2}, {"product_id": bid, "quantity": 1, "return": True}]}]}).json()["results"][0]
    assert not bad["ok"] and "anulá la venta original" in bad["error"]
    r = c.post("/api/pos/v1/sales", headers=dev, json={"sales": [{**base, "client_uuid": str(uuid.uuid4()), "items": [
        {"product_id": rid, "quantity": 3}, {"product_id": bid, "quantity": 1, "return": True}]}]}).json()["results"][0]
    assert r["ok"] and r["total"] == 14900 * 3 - 29900
    back = [i for i in r["items"] if i.get("return")][0]
    assert back["total"] == -29900 and back["quantity"] == 1
    with SessionLocal() as db:
        assert db.get(Product, rid).stock == 2 and db.get(Product, bid).stock == 3
    # anular el cambio: las remeras vuelven y el buzo devuelto se vuelve a sacar
    assert c.post(f"/api/pos/v1/sales/{r['id']}/void", headers={**dev, "X-Cashier": owner}).json()["voided"]
    with SessionLocal() as db:
        assert db.get(Product, rid).stock == 5 and db.get(Product, bid).stock == 2
    a.post(f"/admin/caja/funciones?store={sid}", data={"csrf_token": tok, "format": "gastro"})
