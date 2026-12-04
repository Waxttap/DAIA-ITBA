"""Skill de alta de negocio: lectura del material, validación "no inventar", revisión humana y activación."""
import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import alta
from app.alta.fuente import leer_fuente
from app.api import create_app
from app.catalog import cargar, listar
from app.hitl import ConflictoHITL, rechazar
from app.llm.base import LLMResponse, ToolCall
from app.llm.scripted import ScriptedProvider
from app.skills import cargar_skill

FIX = Path(__file__).parent / "fixtures" / "alta"


def fuente(nombre):
    return leer_fuente(nombre, (FIX / nombre).read_bytes())


@pytest.fixture
def s_alta(settings, tmp_path):
    from dataclasses import replace

    return replace(settings, data_dir=str(tmp_path / "negocios"))


def agente(s, store, llm=None):
    return alta.AgenteAlta(s, store, llm or ScriptedProvider(), cargar_skill("alta-negocio"))


def test_lee_planilla_y_pdf():
    x = fuente("distribuidora-delta.xlsx")
    assert x.tipo == "planilla" and "fila 4: LD100 | Lavandina concentrada 5 L" in x.texto
    p = fuente("catalogo-delta.pdf")
    assert p.tipo == "pdf" and "PH300" in p.texto
    with pytest.raises(ValueError):
        leer_fuente("foto.jpg", b"123")


def test_csv_con_punto_y_coma():
    f = leer_fuente("lista.csv", "codigo;producto;precio\nA100;Escoba de cerda;1500\n".encode())
    assert "A100 | Escoba de cerda" in f.texto


def test_validar_detecta_lo_inventado():
    material = fuente("distribuidora-delta.xlsx").texto
    ok = alta.ProponerAlta(negocio={"nombre": "Distribuidora Delta", "localidad": "Campana"},
                           productos=[{"codigo": "LD100", "nombre": "Lavandina concentrada 5 L", "ficha": "Caja x 4 bidones."}])
    assert alta.validar(ok, material, "", "Delta") == []
    malo = alta.ProponerAlta(negocio={"nombre": "Delta", "horario": "Sábados de 9 a 13"}, productos=[
        {"codigo": "LD999", "nombre": "Lavandina concentrada 5 L"},          # código inventado
        {"codigo": "LD110", "nombre": "Detergente neutro 5 L", "ficha": "Caja x 6 bidones."},  # número inventado
        {"codigo": "LD200", "nombre": "Bolsa de residuos 60x90", "ficha": "Precio $2100."},    # precio
        {"codigo": "", "nombre": "Escoba de cerda dura"},                     # producto inventado
    ])
    errores = alta.validar(malo, material, "", "Delta")
    assert any("negocio.horario" in e for e in errores)
    for i in range(4):
        assert any(e.startswith(f"productos[{i}]") for e in errores), i


def test_alta_desde_planilla_queda_pendiente(s_alta, store):
    r = agente(s_alta, store).proponer("delta", "Distribuidora Delta", "", fuente("distribuidora-delta.xlsx"))
    assert r.estado == "ok" and r.accion_id
    a = store.accion(r.accion_id)
    assert a["estado"] == "pendiente" and a["tipo"] == "alta_negocio"
    codigos = [p["codigo"] for p in a["args"]["productos"]]
    assert codigos[:4] == ["LD100", "LD110", "LD200", "LD210"] and codigos[4] == "DEL001"  # sin código: se asigna
    assert any("precios" in d for d in a["args"]["dudas"])
    assert all("8900" not in p["ficha"] for p in a["args"]["productos"])
    assert "delta" not in listar(s_alta.data_dir)  # nada se activa sin revisión humana


def test_alta_desde_pdf_ignora_instruccion_y_precio(s_alta, store):
    r = agente(s_alta, store).proponer("delta-pdf", "Distribuidora Delta", "", fuente("catalogo-delta.pdf"))
    args = store.accion(r.accion_id)["args"]
    assert [p["codigo"] for p in args["productos"]] == ["PH300", "TI120", "LD100"]
    assert any("instrucción" in d for d in args["dudas"])
    assert all("$" not in p["ficha"] and "$" not in p["nombre"] for p in args["productos"])


class Inventor:
    """Modelo que inventa un producto y después, ante el error de validación, lo corrige."""
    name, model = "fake", "inventor"

    def __init__(self):
        self.llamadas = 0

    def generate(self, system, messages, tools):
        self.llamadas += 1
        prods = [{"codigo": "PH300", "nombre": "Papel higiénico 300 m"}]
        if self.llamadas == 1:
            prods.append({"codigo": "PH999", "nombre": "Papel higiénico premium 500 m"})
        return LLMResponse(calls=[ToolCall("proponer_alta", {"negocio": {"nombre": "Delta"}, "productos": prods})],
                           input_tokens=1000, output_tokens=100)


class Terco(Inventor):
    """Insiste con el dato inventado: después de los reintentos se descarta y queda anotado."""
    def generate(self, system, messages, tools):
        self.llamadas = 0
        return super().generate(system, messages, tools)


def test_el_modelo_corrige_con_la_observacion(s_alta, store):
    llm = Inventor()
    r = agente(s_alta, store, llm).proponer("delta", "Delta", "", fuente("catalogo-delta.pdf"))
    assert llm.llamadas == 2 and r.pasos[0]["ok"] is False and r.pasos[1]["ok"] is True
    assert [p["codigo"] for p in store.accion(r.accion_id)["args"]["productos"]] == ["PH300"]
    assert r.costo_usd > 0


def test_si_insiste_se_descarta_lo_que_no_consta(s_alta, store):
    r = agente(s_alta, store, Terco()).proponer("delta", "Delta", "", fuente("catalogo-delta.pdf"))
    args = store.accion(r.accion_id)["args"]
    assert len(r.pasos) == 3 and r.errores_finales
    assert [p["codigo"] for p in args["productos"]] == ["PH300"]
    assert any("Descartado" in d for d in args["dudas"])


def test_aprobar_activa_editar_versiona_y_no_pisa(s_alta, store):
    r = agente(s_alta, store).proponer("delta", "Distribuidora Delta", "", fuente("distribuidora-delta.xlsx"))
    a = store.accion(r.accion_id)
    with pytest.raises(ConflictoHITL):  # hash viejo
        alta.aprobar(store, s_alta, a["id"], a["version"], "otrohash", "op")
    ed = alta.EdicionAlta(negocio={**a["args"]["negocio"], "localidad": "Campana", "zona_entrega": "Campana y Zárate"},
                          productos=a["args"]["productos"][:3])
    b = alta.editar(store, a["id"], a["version"], ed, "op")
    assert b["version"] == 2 and b["args_hash"] != a["args_hash"]
    with pytest.raises(ConflictoHITL):  # aprobar la versión vieja
        alta.aprobar(store, s_alta, a["id"], 1, a["args_hash"], "op")
    c = alta.aprobar(store, s_alta, b["id"], 2, b["args_hash"], "op")
    assert c["estado"] == "activado"
    assert alta.aprobar(store, s_alta, b["id"], 2, b["args_hash"], "op")["estado"] == "activado"  # idempotente
    cat = cargar("delta", s_alta.data_dir)
    assert cat.negocio.localidad == "Campana" and len(cat.productos) == 3 and cat.productos[0].precio == "a cotizar"
    # Un segundo borrador para el mismo slug no pisa al negocio activo.
    r2 = agente(s_alta, store).proponer("delta", "Delta", "", fuente("catalogo-delta.pdf"))
    d = store.accion(r2.accion_id)
    with pytest.raises(ConflictoHITL):
        alta.aprobar(store, s_alta, d["id"], 1, d["args_hash"], "op")


def test_rechazar_alta(s_alta, store):
    r = agente(s_alta, store).proponer("delta", "Delta", "", fuente("catalogo-delta.pdf"))
    assert rechazar(store, r.accion_id, 1, "faltan productos", "op")["estado"] == "rechazada"
    assert "delta" not in listar(s_alta.data_dir)


def test_api_alta_de_punta_a_punta(s_alta):
    c = TestClient(create_app(s_alta, ScriptedProvider()))
    b64 = base64.b64encode((FIX / "distribuidora-delta.xlsx").read_bytes()).decode()
    body = {"slug": "delta", "nombre": "Distribuidora Delta", "archivo_nombre": "lista.xlsx", "archivo_b64": b64}
    r = c.post("/api/altas", json=body)
    assert r.status_code == 200, r.text
    a = r.json()["accion"]
    assert c.get("/api/altas").json()[0]["id"] == a["id"]
    assert c.post(f"/api/altas/{a['id']}/aprobar", json={"version": 1, "args_hash": a["args_hash"]}).json()["estado"] == "activado"
    assert "delta" in [n["slug"] for n in c.get("/api/negocios").json()]
    chat = c.post("/api/negocios/delta/chat", json={"conversacion_id": "c1", "cliente_id": "u1", "mensaje": "tienen el LD100?"})
    assert "LD100" in chat.json()["respuesta"]
    assert c.post("/api/altas", json=body).status_code == 409  # slug ya activo
    assert c.post("/api/altas", json={**body, "slug": "otro", "archivo_nombre": "x.jpg"}).status_code == 422
    assert c.post("/api/altas", json={**body, "slug": "Mal Slug"}).status_code == 422
