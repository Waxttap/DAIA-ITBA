import pytest

from app import hitl
from app.tools import TOOLS, Ctx


@pytest.fixture
def pendiente(store, cat):
    store.conversacion("c1", "grupotobaut", "web-1")
    c = Ctx("grupotobaut", "c1", "web-1", cat, store, ["30 bultos de BI40020 a Pilar"])
    r = TOOLS["proponer_cotizacion"].run(c, {"items": [{"codigo": "BI40020", "cantidad": "30 bultos"}], "localidad": "Pilar"})
    return store.accion(r["accion_id"])


def test_no_se_ejecuta_sin_aprobacion(store, pendiente):
    assert pendiente["estado"] == "pendiente"
    assert store.historial("c1") == []


def test_aprobar_envia_una_sola_vez(store, settings, pendiente):
    a = hitl.aprobar(store, settings, "Grupo Tobaut", pendiente["id"], 1, pendiente["args_hash"], "ana")
    assert a["estado"] == "enviada" and a["resultado"]["canal"] == "simulado"
    again = hitl.aprobar(store, settings, "Grupo Tobaut", pendiente["id"], 1, pendiente["args_hash"], "ana")
    assert again["resultado"] == a["resultado"]
    assert [m["autor"] for m in store.historial("c1")] == ["ana"]


def test_editar_crea_version_nueva_y_vence_la_vieja(store, settings, cat, pendiente):
    e = hitl.Edicion(items=[hitl.ItemEditado(codigo="BI40020", cantidad="40 bultos", precio_unitario=25000)], localidad="Pilar")
    v2 = hitl.editar(store, cat, pendiente["id"], 1, e, "ana")
    assert v2["version"] == 2 and v2["args_hash"] != pendiente["args_hash"] and v2["estado"] == "pendiente"
    with pytest.raises(hitl.ConflictoHITL):
        hitl.aprobar(store, settings, "Grupo Tobaut", pendiente["id"], 1, pendiente["args_hash"], "ana")
    with pytest.raises(hitl.ConflictoHITL):
        hitl.aprobar(store, settings, "Grupo Tobaut", pendiente["id"], 2, pendiente["args_hash"], "ana")
    ok = hitl.aprobar(store, settings, "Grupo Tobaut", pendiente["id"], 2, v2["args_hash"], "ana")
    assert "40 bultos" in store.historial("c1")[-1]["texto"] and "$25.000" in store.historial("c1")[-1]["texto"]
    assert ok["estado"] == "enviada"


def test_editar_no_acepta_codigos_fuera_del_catalogo(store, cat, pendiente):
    e = hitl.Edicion(items=[hitl.ItemEditado(codigo="ZZ1", cantidad="1")], localidad="Pilar")
    with pytest.raises(ValueError):
        hitl.editar(store, cat, pendiente["id"], 1, e, "ana")


def test_rechazar_termina_sin_enviar(store, settings, pendiente):
    r = hitl.rechazar(store, pendiente["id"], 1, "sin stock", "ana")
    assert r["estado"] == "rechazada" and store.historial("c1") == []
    with pytest.raises(hitl.ConflictoHITL):
        hitl.aprobar(store, settings, "Grupo Tobaut", pendiente["id"], 1, pendiente["args_hash"], "ana")
