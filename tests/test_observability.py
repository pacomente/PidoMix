"""Observabilidad y resiliencia: request_id, logs por pedido, Estado del sistema, webhook de MP frenado
solo por firmas inválidas y cortacorriente del asistente de IA."""
import json
import logging
import os
import sys

import pytest

ADMIN = {"email": "admin@test.local", "password": "TestOnly-123!"}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("obs") / "obs.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["ENVIRONMENT"] = "development"
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]
    from app import seed
    from app.db import Base, engine
    Base.metadata.create_all(engine)
    seed.ADMIN_EMAIL = ADMIN["email"]
    seed.settings.admin_password = ADMIN["password"]
    seed.run_seed()
    yield
    engine.dispose()


def client():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def test_request_id_y_estado_del_sistema(env):
    c = client()
    r = c.get("/health", headers={"X-Request-ID": "abc-123"})
    assert r.headers["X-Request-ID"] == "abc-123"
    assert len(c.get("/health", headers={"X-Request-ID": "<script>"}).headers["X-Request-ID"]) == 16  # uno nuevo si viene raro
    assert c.get("/admin/sistema", follow_redirects=False).headers["location"].startswith("/admin/login")
    assert c.post("/admin/login", data=ADMIN, follow_redirects=False).status_code == 303
    c.get("/"); c.get("/tiendas")
    page = c.get("/admin/sistema").text
    assert "Estado del sistema" in page and "Visitas por minuto" in page
    data = c.get("/admin/sistema.json").json()
    assert data["requests"] >= 2 and data["db"]["ok"] and data["p95_ms"] is not None


def test_logs_json_con_pedido(env):
    from app.services import observability
    rec = logging.makeLogRecord({"name": "pidomix.orders", "levelno": logging.WARNING, "levelname": "WARNING", "msg": "estado",
                                 "order_id": 42, "status": "CANCELADO"})
    observability.ContextFilter().filter(rec)
    out = json.loads(observability.JsonFormatter().format(rec))
    assert out["order_id"] == 42 and out["status"] == "CANCELADO" and out["level"] == "WARNING" and out["msg"] == "estado"


def test_webhook_mp_frena_solo_firmas_invalidas(env):
    from app.routers import payments_api
    from app.services import mercadopago
    payments_api.bad_signature_limiter._hits.clear()
    c = client()
    orig = mercadopago.verify_signature
    mercadopago.verify_signature = lambda h, q: False
    try:
        codes = [c.post("/api/payments/mercadopago/webhook?type=payment&data.id=1", json={}).status_code for _ in range(22)]
    finally:
        mercadopago.verify_signature = orig
    assert codes[:20] == [401] * 20 and codes[-1] == 429
    payments_api.bad_signature_limiter._hits.clear()


def test_cortacorriente_ia(env):
    import httpx
    from app.ai import providers
    calls = []

    def down(request):
        calls.append(1)
        raise httpx.ConnectError("caído")
    p = providers.OpenAICompatibleProvider(base_url="http://modelo.invalid/v1", model="x", transport=httpx.MockTransport(down))
    providers.breaker.reset()
    for _ in range(4):
        with pytest.raises(providers.AIUnavailable):
            p.chat([{"role": "user", "content": "hola"}], [])
    assert len(calls) == 2  # después de 2 fallas ni lo llama: responde al instante el plan B
    p.probe = True
    with pytest.raises(providers.AIUnavailable):
        p.chat([{"role": "user", "content": "hola"}], [])
    assert len(calls) == 3  # la prueba del panel siempre intenta
    providers.breaker.reset()
