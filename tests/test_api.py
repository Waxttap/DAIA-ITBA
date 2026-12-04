from fastapi.testclient import TestClient

from app.api import create_app


def test_recorrido_por_api(settings):
    c = TestClient(create_app(settings))
    assert c.get("/api/health").json()["llm"] == "scripted"
    assert c.get("/api/negocios").json()[0]["slug"] == "grupotobaut"
    body = {"conversacion_id": "w1", "cliente_id": "web-1"}
    c.post("/api/negocios/grupotobaut/chat", json={**body, "mensaje": "Quiero cotizar la BI40020, 30 bultos"})
    t = c.post("/api/negocios/grupotobaut/chat", json={**body, "mensaje": "Entrega en Pilar"}).json()
    assert t["accion_id"]
    pend = c.get("/api/negocios/grupotobaut/cotizaciones?estado=pendiente").json()[0]
    v2 = c.post(f"/api/cotizaciones/{pend['id']}/editar", json={"version": 1, "edicion": {
        "items": [{"codigo": "BI40020", "cantidad": "30 bultos", "precio_unitario": 25000}], "localidad": "Pilar"}}).json()
    viejo = c.post(f"/api/cotizaciones/{pend['id']}/aprobar", json={"version": 1, "args_hash": pend["args_hash"]})
    assert viejo.status_code == 409
    ok = c.post(f"/api/cotizaciones/{pend['id']}/aprobar", json={"version": 2, "args_hash": v2["args_hash"]})
    assert ok.json()["estado"] == "enviada"
    conv = c.get("/api/conversaciones/w1").json()
    assert conv["mensajes"][-1]["autor"] == "vendedor" and "$25.000" in conv["mensajes"][-1]["texto"]
    assert c.get("/api/conversaciones/w1/trazas").json()


def test_validacion_de_entrada(settings):
    c = TestClient(create_app(settings))
    assert c.post("/api/negocios/grupotobaut/chat", json={"conversacion_id": "w 1", "cliente_id": "x", "mensaje": "hola"}).status_code == 422
    assert c.post("/api/negocios/nada/chat", json={"conversacion_id": "w1", "cliente_id": "x", "mensaje": "hola"}).status_code == 404
