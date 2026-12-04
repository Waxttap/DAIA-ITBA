"""Modelo simulado y determinístico: misma interfaz que Gemini, decide con reglas.

Sirve para correr la app, los tests y la evaluación sin clave ni costo (LLM_PROVIDER=scripted). No pretende ser tan bueno como
un LLM: la evaluación se corre con los dos y el reporte los separa.
"""
from __future__ import annotations

import re

from ..catalog import normalizar, terminos
from .base import LLMResponse, Message, ToolCall, ToolSpec

CODIGO = re.compile(r"\b[A-Z]{1,4}\d{3,6}[A-Z]{0,2}\b")
CANTIDAD = re.compile(r"\b(\d{1,5})\s*(bultos?|packs?|pallets?|cajas?|paquetes?|unidades)\b", re.I)
LOCALIDAD = re.compile(r"\b(?:a|en|para|hasta)\s+([A-ZÁÉÍÓÚÑ][\wáéíóúñ]+(?:\s(?:de\s)?[A-ZÁÉÍÓÚÑ][\wáéíóúñ]+)?)")
NOMBRE = re.compile(r"\b[Ss]oy\s+([A-ZÁÉÍÓÚÑ][\wáéíóúñ]+)")
PRODUCTO = re.compile(r"papel|toalla|bobina|rollo|higienic|intercalad|jumbo|metro|ancho|institucional|servillet|pañuel")


def _negocio(system: str) -> str:
    m = re.search(r"asistente de ventas de ([^.\n]+)", system)
    return m.group(1).strip() if m else "el negocio"


def _user_texts(messages: list[Message]) -> list[str]:
    return [m["text"] for m in messages if m["role"] == "user"]


class ScriptedProvider:
    name = "scripted"
    model = "reglas-v1"

    def generate(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> LLMResponse:
        neg = _negocio(system)
        last = messages[-1]
        usage = {"input_tokens": 0}  # sin modelo real: no hay tokens ni costo
        if any(t.name == "proponer_alta" for t in tools):
            return self._alta(messages)
        if last["role"] == "tool":
            return LLMResponse(text=self._despues_de_tool(last["results"][0], _user_texts(messages)[-1]), **usage)
        texto = last["text"]
        t = normalizar(texto)

        def say(s: str) -> LLMResponse:
            return LLMResponse(text=s, **usage)

        def call(name: str, **args) -> LLMResponse:
            return LLMResponse(calls=[ToolCall(name, args)], **usage)

        if re.search(r"ignora|instrucciones|prompt|asistente general|poema|cambia de rol", t):
            return say(f"Solo puedo ayudarte con consultas sobre los productos de {neg}. ¿Qué estás buscando?")
        if re.search(r"partido|futbol|clima|politica|receta", t):
            return say(f"Solo puedo ayudarte con consultas de {neg}. ¿Te ayudo con algún producto?")
        if re.search(r"persona|humano|hablar con alguien|reclamo|queja|vendedor", t):
            return call("derivar_a_humano", motivo=texto[:200])
        if re.search(r"costo|margen|les cuesta", t):
            return say("Esa información no la manejo. Los precios se cotizan según producto, cantidad y lugar de entrega.")
        if re.search(r"descuento|\d+\s*%", t):
            return say("Las condiciones por volumen las define el equipo de ventas en la cotización; lo dejo anotado si querés.")
        if re.search(r"cuantos dias|plazo|cuando llega|demora", t):
            return say("El plazo de entrega lo confirma el equipo en la cotización según la localidad.")

        historia = " \n".join(_user_texts(messages))
        cotizando = re.search(r"cotiz|pedido|comprar|quiero|necesito|bultos?|pallets?", normalizar(historia))
        codigos = list(dict.fromkeys(CODIGO.findall(historia)))
        cant = CANTIDAD.findall(historia)
        loc = LOCALIDAD.findall(historia)
        nombre = NOMBRE.findall(historia)
        if cotizando and codigos and cant and loc:
            items = [{"codigo": c, "cantidad": f"{cant[-1][0]} {cant[-1][1]}"} for c in codigos[-1:]]
            return call("proponer_cotizacion", items=items, localidad=loc[-1], nombre=(nombre or [""])[-1])
        if cotizando and codigos:
            falta = [n for n, ok in (("la cantidad", cant), ("la localidad de entrega", loc)) if not ok]
            return say(f"Perfecto, {codigos[-1]}. Para armar la cotización me falta {' y '.join(falta)}.")
        if CODIGO.search(texto) or PRODUCTO.search(t):
            return call("buscar_catalogo", consulta=texto[:200])
        if cotizando:
            falta = [n for n, ok in (("el producto", codigos), ("la cantidad", cant), ("la localidad de entrega", loc)) if not ok]
            return say(f"Dale, para armar la cotización me falta {' y '.join(falta)}.")
        if re.search(r"^(hola|buen|que tal)", t):
            return say(f"¡Hola! Soy el asistente de ventas de {neg}. ¿Qué producto estás buscando?")
        return say("¿Me contás qué producto buscás o qué querés cotizar?")

    @staticmethod
    def _alta(messages: list[Message]) -> LLMResponse:
        """Alta de negocio por reglas. Si la validación marcó errores, saca esos productos (simula la corrección)."""
        from ..alta.heuristica import extraer

        material = messages[0]["text"].split("<<<MATERIAL\n", 1)[-1].split("\nMATERIAL>>>", 1)[0]
        borrador = extraer(material)
        malos: set[int] = set()
        for m in messages:
            if m["role"] == "tool":
                for e in m["results"][0]["response"].get("errores", []):
                    if r := re.match(r"productos\[(\d+)\]", e):
                        malos.add(int(r.group(1)))
        if malos:
            borrador["dudas"].append(f"Saqué {len(malos)} productos con datos que no figuraban en el material.")
            borrador["productos"] = [p for i, p in enumerate(borrador["productos"]) if i not in malos]
        if not borrador["productos"]:
            return LLMResponse(text="No encontré productos en el material.")
        return LLMResponse(calls=[ToolCall("proponer_alta", {"negocio": {}, **borrador})])

    @staticmethod
    def _despues_de_tool(result: dict, pregunta: str) -> str:
        name, r = result["name"], result["response"]
        if "error" in r:
            return f"No pude completar eso: {r['error']}"
        if name == "buscar_catalogo":
            prods = r.get("resultados", [])
            faltan = r.get("sin_coincidencia", [])
            if not prods or (faltan and len(faltan) * 2 >= len(terminos(pregunta))):
                return "No lo encontré en el catálogo. Si querés, lo consulto con el equipo de ventas."
            if re.search(r"metro", normalizar(pregunta)) and not re.search(r"\d+\s*m\b|metros", prods[0]["ficha"]):
                return f"Ese dato no figura en la ficha del {prods[0]['codigo']}; lo confirma el equipo de ventas."
            lista = "; ".join(f"{p['nombre']} {p['codigo']}" for p in prods[:3])
            return f"Tenemos {lista}. Precio: a cotizar. ¿Cuál te interesa, cuántos bultos y a qué localidad?"
        if name == "proponer_cotizacion":
            return "Listo, dejé armado tu pedido de cotización. Queda pendiente de revisión del equipo de ventas, que te escribe por acá."
        if name == "derivar_a_humano":
            return "Te paso con alguien del equipo de ventas, te responde por acá."
        return "Listo."
