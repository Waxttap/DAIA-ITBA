"""Tools del agente de ventas. Cada una: nombre, descripción para el modelo, esquema Pydantic de entrada y función.

El modelo propone la llamada; la aplicación valida los argumentos (Pydantic), autoriza y ejecuta. Un error de validación o de
negocio vuelve al modelo como observación ({"error": ...}) para que corrija o pregunte, nunca como excepción al usuario.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from pydantic import BaseModel, Field, ValidationError

from ..catalog import Catalogo, normalizar
from ..llm.base import ToolSpec, inline_refs
from ..memory import Store


@dataclass
class Ctx:
    negocio: str
    conversacion: str
    cliente_id: str
    catalogo: Catalogo
    store: Store
    textos_cliente: list[str]


# --- esquemas de entrada ---------------------------------------------------------------------------------------------
class BuscarCatalogo(BaseModel):
    consulta: str = Field(min_length=1, max_length=200, description="Lo que busca el cliente: código, producto o uso.")


class Item(BaseModel):
    codigo: str = Field(min_length=2, max_length=40, description="Código exacto del catálogo (lo devuelve buscar_catalogo).")
    cantidad: str = Field(min_length=1, max_length=40, description="Cantidad como la dijo el cliente, con su unidad (ej. '30 bultos').")


class ProponerCotizacion(BaseModel):
    items: list[Item] = Field(min_length=1, max_length=10)
    localidad: str = Field(min_length=2, max_length=80, description="Localidad de entrega, como la dijo el cliente.")
    nombre: str = Field(default="", max_length=60, description="Nombre del cliente, solo si lo dijo.")
    empresa: str = Field(default="", max_length=80, description="Empresa o institución, solo si la dijo.")
    nota: str = Field(default="", max_length=300, description="Pedido especial del cliente para el equipo (ej. pide descuento por volumen).")


class DerivarAHumano(BaseModel):
    motivo: str = Field(min_length=2, max_length=200, description="Por qué hace falta una persona, en una frase.")


# --- validación "lo dijo el cliente" (portada de Avan) ----------------------------------------------------------------
def _palabras(s: str) -> set[str]:
    return {w[:-1] if len(w) > 4 and w.endswith("s") else w for w in re.findall(r"[a-z0-9]+", normalizar(s))}


def dicho_por_cliente(valor: str, textos_cliente: list[str]) -> bool:
    """Cada palabra de 3+ letras y cada número del valor tiene que aparecer en lo que escribió el cliente."""
    dicho = _palabras(" ".join(textos_cliente))
    tokens = _palabras(valor)
    return bool(tokens) and all((len(t) < 3 and not t.isdigit()) or t in dicho for t in tokens)


def args_hash(args: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(args, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


# --- implementaciones -------------------------------------------------------------------------------------------------
def buscar_catalogo(ctx: Ctx, a: BuscarCatalogo) -> dict[str, Any]:
    res = ctx.catalogo.buscar(a.consulta)
    faltan = ctx.catalogo.sin_coincidencia(a.consulta)
    nota = "Ningún producto coincide. No digas que no existe: pedí más detalle u ofrecé consultarlo." if not res else ""
    if res and faltan:
        nota = (f"Ningún producto del catálogo menciona: {', '.join(faltan)}. Si eso es el producto que pide el cliente, "
                "no lo tenés: decilo y ofrecé consultarlo, sin ofrecer los resultados como si fueran eso. Si es un uso o "
                "un destino (ej. hospital, oficina), los resultados pueden servir.")
    return {"resultados": [p.model_dump() for p in res], "sin_coincidencia": faltan,
            "total_catalogo": len(ctx.catalogo.productos), "nota": nota}


def proponer_cotizacion(ctx: Ctx, a: ProponerCotizacion) -> dict[str, Any]:
    desconocidos = [i.codigo for i in a.items if not ctx.catalogo.por_codigo(i.codigo)]
    if desconocidos:
        return {"error": f"códigos que no están en el catálogo: {', '.join(desconocidos)}. Buscalos con buscar_catalogo."}
    no_dichos = [
        campo for campo, valor in [
            *[(f"cantidad de {i.codigo}", i.cantidad) for i in a.items],
            ("localidad", a.localidad), ("nombre", a.nombre), ("empresa", a.empresa),
        ] if valor and not dicho_por_cliente(valor, ctx.textos_cliente)
    ]
    if no_dichos:
        return {"error": f"el cliente no dijo: {', '.join(no_dichos)}. Pedíselo, no lo supongas."}
    items = [
        {"codigo": i.codigo.upper(), "nombre": ctx.catalogo.por_codigo(i.codigo).nombre, "cantidad": i.cantidad,
         "precio_unitario": None}
        for i in a.items
    ]
    args = {"conversacion": ctx.conversacion, "cliente_id": ctx.cliente_id, "items": items, "localidad": a.localidad,
            "nombre": a.nombre, "empresa": a.empresa, "nota_cliente": a.nota, "nota_vendedor": ""}
    accion = ctx.store.crear_accion("enviar_cotizacion", ctx.negocio, ctx.conversacion, args, args_hash(args))
    # Write gate de memoria: solo datos validados como dichos por el cliente.
    ctx.store.recordar_cliente(ctx.negocio, ctx.cliente_id,
                               {"nombre": a.nombre, "empresa": a.empresa, "localidad": a.localidad})
    return {"estado": "pendiente_aprobacion", "accion_id": accion["id"],
            "mensaje": "La cotización quedó pendiente de revisión del equipo de ventas. No digas que fue enviada."}


def derivar_a_humano(ctx: Ctx, a: DerivarAHumano) -> dict[str, Any]:
    ctx.store.set_modo(ctx.conversacion, "humano")
    return {"estado": "derivado", "mensaje": "Una persona del equipo sigue la conversación. Avisale al cliente en una frase."}


@dataclass
class Tool:
    name: str
    description: str
    schema: type[BaseModel]
    fn: Callable[[Ctx, Any], dict[str, Any]]

    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, inline_refs(self.schema.model_json_schema()))

    def run(self, ctx: Ctx, args: dict[str, Any]) -> dict[str, Any]:
        try:
            parsed = self.schema.model_validate(args)
        except ValidationError as e:
            return {"error": "argumentos inválidos: " + "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())}
        try:
            return self.fn(ctx, parsed)
        except Exception as e:  # una tool que falla no tira abajo el turno
            return {"error": f"la herramienta falló ({type(e).__name__})"}


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool("buscar_catalogo", "Busca productos del catálogo del negocio por código, nombre o uso. Usala antes de hablar de "
             "cualquier producto.", BuscarCatalogo, buscar_catalogo),
        Tool("proponer_cotizacion", "Deja un pedido de cotización pendiente de aprobación del equipo de ventas. Solo con "
             "producto(s) del catálogo, cantidad y localidad dichos por el cliente.", ProponerCotizacion, proponer_cotizacion),
        Tool("derivar_a_humano", "Pasa la conversación a una persona del equipo (pide hablar con alguien, reclamo, "
             "condiciones especiales que no están en el catálogo).", DerivarAHumano, derivar_a_humano),
    ]
}
