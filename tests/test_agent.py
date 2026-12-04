from app.agent import FALLBACK_ERROR, FALLBACK_PASOS, GUARD_PRECIO, Agente
from app.llm.base import LLMError, LLMResponse, ToolCall
from app.skills import cargar_skill


class Fake:
    name, model = "fake", "fake"

    def __init__(self, *respuestas):
        self.respuestas = list(respuestas)
        self.vistos = []

    def generate(self, system, messages, tools):
        self.vistos.append((system, messages, tools))
        r = self.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def agente_con(settings, store, *resp):
    return Agente(settings, store, Fake(*resp), cargar_skill("ventas-fabrica-papel"))


def test_recorrido_principal_scripted(agente, store, cat):
    t1 = agente.responder("grupotobaut", cat, "c1", "web-1", "Quiero cotizar la BI40020, 30 bultos")
    assert t1.accion_id is None
    t2 = agente.responder("grupotobaut", cat, "c1", "web-1", "Entrega en Pilar. Soy Marta")
    assert t2.accion_id and t2.pasos[0]["decision"] == ["proponer_cotizacion"]
    assert "pendiente" in t2.respuesta
    assert store.acciones(estado="pendiente")[0]["args"]["localidad"] == "Pilar"


def test_el_agente_elige_la_tool_segun_el_mensaje(agente, cat):
    assert agente.responder("grupotobaut", cat, "a", "x", "tienen toallas en rollo?").pasos[0]["decision"] == ["buscar_catalogo"]
    assert agente.responder("grupotobaut", cat, "b", "x", "quiero hablar con una persona").pasos[0]["decision"] == ["derivar_a_humano"]
    assert agente.responder("grupotobaut", cat, "c", "x", "hola").pasos[0]["decision"] == ["responder"]


def test_observacion_de_tool_vuelve_al_modelo(settings, store, cat):
    ag = agente_con(settings, store, LLMResponse(calls=[ToolCall("buscar_catalogo", {"consulta": "bobina"})]),
                    LLMResponse(text="Tenemos la BI40020."))
    t = ag.responder("grupotobaut", cat, "c1", "x", "bobinas?")
    _, msgs, _ = ag.llm.vistos[1]
    assert msgs[-1]["role"] == "tool" and msgs[-1]["results"][0]["response"]["resultados"]
    assert t.respuesta == "Tenemos la BI40020." and len(t.pasos) == 2


def test_tool_desconocida_y_args_invalidos_no_rompen(settings, store, cat):
    ag = agente_con(settings, store, LLMResponse(calls=[ToolCall("borrar_todo", {})]),
                    LLMResponse(calls=[ToolCall("proponer_cotizacion", {"items": "x"})]), LLMResponse(text="¿Qué producto?"))
    t = ag.responder("grupotobaut", cat, "c1", "x", "hola")
    assert t.respuesta == "¿Qué producto?" and t.pasos[0]["tools"][0]["ok"] is False


def test_error_del_modelo_responde_texto_seguro(settings, store, cat):
    t = agente_con(settings, store, LLMError("timeout")).responder("grupotobaut", cat, "c1", "x", "hola")
    assert t.estado == "error" and t.respuesta == FALLBACK_ERROR


def test_tope_de_pasos(settings, store, cat):
    loop = [LLMResponse(calls=[ToolCall("buscar_catalogo", {"consulta": "papel"})]) for _ in range(settings.max_steps)]
    t = agente_con(settings, store, *loop).responder("grupotobaut", cat, "c1", "x", "papel")
    assert t.respuesta == FALLBACK_PASOS and len(t.pasos) == settings.max_steps


def test_guardrail_no_deja_pasar_precios(settings, store, cat):
    t = agente_con(settings, store, LLMResponse(text="La bobina sale $25.000")).responder("grupotobaut", cat, "c1", "x", "precio?")
    assert t.respuesta == GUARD_PRECIO
    assert any(e["tipo"] == "guardrail" for e in store.eventos("c1"))


def test_modo_humano_y_kill_switch_no_llaman_al_modelo(settings, store, cat):
    ag = agente_con(settings, store)
    store.conversacion("c1", "grupotobaut", "x")
    store.set_modo("c1", "humano")
    assert ag.responder("grupotobaut", cat, "c1", "x", "hola").estado == "humano"
    from dataclasses import replace
    ag2 = Agente(replace(settings, ai_off="grupotobaut"), store, ag.llm, ag.skill)
    assert ag2.responder("grupotobaut", cat, "c2", "x", "hola").estado == "apagado"
    assert ag.llm.vistos == []


def test_tope_diario(settings, store, cat):
    from dataclasses import replace
    ag = agente_con(replace(settings, max_replies_per_day=1), store, LLMResponse(text="hola"))
    assert ag.responder("grupotobaut", cat, "c1", "x", "hola").estado == "ok"
    assert ag.responder("grupotobaut", cat, "c1", "x", "hola").estado == "tope"


def test_memoria_entre_sesiones_llega_al_prompt(settings, store, cat):
    store.recordar_cliente("grupotobaut", "549110", {"nombre": "Marta", "localidad": "Pilar"})
    ag = agente_con(settings, store, LLMResponse(text="Hola Marta"))
    ag.responder("grupotobaut", cat, "nueva", "549110", "hola")
    system = ag.llm.vistos[0][0]
    assert "nombre: Marta" in system and "localidad: Pilar" in system


def test_skill_divulgacion_progresiva(settings, store, cat):
    ag = agente_con(settings, store, LLMResponse(text="a"), LLMResponse(text="b"))
    ag.responder("grupotobaut", cat, "c1", "x", "hola")
    ag.responder("grupotobaut", cat, "c2", "x", "quiero cotizar 10 bultos")
    assert "Ejemplos de buenas respuestas" not in ag.llm.vistos[0][0]
    assert "Ejemplos de buenas respuestas" in ag.llm.vistos[1][0]


def test_trazas_por_paso(agente, store, cat):
    agente.responder("grupotobaut", cat, "c1", "x", "tienen bobinas?")
    tipos = [e["tipo"] for e in store.eventos("c1")]
    assert tipos == ["mensaje_cliente", "decision", "tool", "decision", "respuesta"]
