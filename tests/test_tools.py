from app.tools import TOOLS, Ctx, dicho_por_cliente


def ctx(store, cat, textos):
    store.conversacion("c1", "grupotobaut", "549110")
    return Ctx("grupotobaut", "c1", "549110", cat, store, textos)


def test_buscar_por_codigo_va_primero(store, cat):
    r = TOOLS["buscar_catalogo"].run(ctx(store, cat, []), {"consulta": "tienen la BI40025?"})
    assert r["resultados"][0]["codigo"] == "BI40025"
    assert all(p["precio"] == "a cotizar" for p in r["resultados"])


def test_buscar_por_palabras(store, cat):
    r = TOOLS["buscar_catalogo"].run(ctx(store, cat, []), {"consulta": "toallas intercaladas"})
    assert {p["codigo"] for p in r["resultados"]} >= {"TI2000", "TI2500", "S301000"}


def test_buscar_sin_resultados_no_inventa(store, cat):
    r = TOOLS["buscar_catalogo"].run(ctx(store, cat, []), {"consulta": "servilletas"})
    assert r["resultados"] == [] and "No digas que no existe" in r["nota"]


def test_args_invalidos_vuelven_como_error(store, cat):
    r = TOOLS["proponer_cotizacion"].run(ctx(store, cat, []), {"items": [], "localidad": "Pilar"})
    assert "error" in r and "items" in r["error"]


def test_cotizacion_rechaza_codigo_inexistente(store, cat):
    c = ctx(store, cat, ["quiero 10 bultos de XX999 a Pilar"])
    r = TOOLS["proponer_cotizacion"].run(c, {"items": [{"codigo": "XX999", "cantidad": "10 bultos"}], "localidad": "Pilar"})
    assert "no están en el catálogo" in r["error"]
    assert store.acciones() == []


def test_cotizacion_rechaza_datos_que_el_cliente_no_dijo(store, cat):
    c = ctx(store, cat, ["quiero la BI40020 a Pilar"])
    r = TOOLS["proponer_cotizacion"].run(c, {"items": [{"codigo": "BI40020", "cantidad": "50 bultos"}], "localidad": "Pilar"})
    assert "cantidad de BI40020" in r["error"]


def test_cotizacion_valida_queda_pendiente_y_recuerda_cliente(store, cat):
    c = ctx(store, cat, ["Quiero 30 bultos de BI40020", "a Pilar, soy Marta del Hotel Sol"])
    r = TOOLS["proponer_cotizacion"].run(c, {"items": [{"codigo": "bi40020", "cantidad": "30 bultos"}], "localidad": "Pilar",
                                            "nombre": "Marta", "empresa": "Hotel Sol"})
    assert r["estado"] == "pendiente_aprobacion"
    a = store.accion(r["accion_id"])
    assert a["estado"] == "pendiente" and a["version"] == 1 and a["args"]["items"][0]["codigo"] == "BI40020"
    assert store.cliente("grupotobaut", "549110") == {"nombre": "Marta", "empresa": "Hotel Sol", "localidad": "Pilar"}


def test_derivar_pasa_a_modo_humano(store, cat):
    TOOLS["derivar_a_humano"].run(ctx(store, cat, []), {"motivo": "pide hablar con una persona"})
    assert store.get_conversacion("c1")["modo"] == "humano"


def test_dicho_por_cliente():
    assert dicho_por_cliente("30 bultos", ["quiero 30 bultos"])
    assert dicho_por_cliente("Pilar", ["entregan en pilar?"])
    assert not dicho_por_cliente("300 bultos", ["quiero 30 bultos"])


def test_buscar_avisa_palabras_sin_coincidencia(store, cat):
    r = TOOLS["buscar_catalogo"].run(ctx(store, cat, []), {"consulta": "servilletas de papel"})
    assert r["sin_coincidencia"] == ["servilleta"] and "no lo tenés" in r["nota"]
