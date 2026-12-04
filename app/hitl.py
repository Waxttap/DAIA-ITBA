"""Human-in-the-Loop: el vendedor aprueba, edita o rechaza la cotización que propuso el agente, antes de que salga.

Reglas:
- Aprobar autoriza una propuesta EXACTA: id + versión + hash de argumentos. Si cambió algo, la aprobación se rechaza.
- Editar crea una versión nueva (nuevo hash) que vuelve a validarse y a necesitar aprobación.
- Ejecutar es idempotente: una acción ya enviada no se envía dos veces (doble clic, reintento).
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from . import channels
from .catalog import Catalogo
from .config import Settings
from .memory import Store
from .tools import args_hash


class ConflictoHITL(Exception):
    """La acción no está en el estado o la versión esperada (aprobación vieja, doble decisión)."""


class ItemEditado(BaseModel):
    codigo: str
    cantidad: str = Field(min_length=1, max_length=40)
    precio_unitario: float | None = Field(default=None, ge=0, le=100_000_000)


class Edicion(BaseModel):
    items: list[ItemEditado] = Field(min_length=1, max_length=10)
    localidad: str = Field(min_length=2, max_length=80)
    nota_vendedor: str = Field(default="", max_length=500)


def _pendiente(store: Store, accion_id: str, version: int) -> dict:
    a = store.accion(accion_id)
    if a is None:
        raise KeyError(accion_id)
    if a["estado"] != "pendiente":
        raise ConflictoHITL(f"la acción está {a['estado']}")
    if a["version"] != version:
        raise ConflictoHITL(f"versión vieja: la actual es {a['version']}")
    return a


def editar(store: Store, catalogo: Catalogo, accion_id: str, version: int, edicion: Edicion, editor: str) -> dict:
    a = _pendiente(store, accion_id, version)
    for it in edicion.items:
        if not catalogo.por_codigo(it.codigo):
            raise ValueError(f"código fuera del catálogo: {it.codigo}")
    args = {**a["args"], "localidad": edicion.localidad, "nota_vendedor": edicion.nota_vendedor,
            "items": [{"codigo": i.codigo.upper(), "nombre": catalogo.por_codigo(i.codigo).nombre, "cantidad": i.cantidad,
                       "precio_unitario": i.precio_unitario} for i in edicion.items]}
    if not store.actualizar_accion(accion_id, version, args=args, args_hash=args_hash(args), version=version + 1,
                                   nota=f"editada por {editor}"):
        raise ConflictoHITL("otra persona cambió la propuesta")
    store.evento(f"hitl-{accion_id}", a["conversacion"], "hitl_editar", {"accion": accion_id, "version": version + 1, "editor": editor})
    return store.accion(accion_id)


def rechazar(store: Store, accion_id: str, version: int, motivo: str, editor: str) -> dict:
    a = _pendiente(store, accion_id, version)
    if not store.actualizar_accion(accion_id, version, estado="rechazada", nota=f"{editor}: {motivo}"[:300]):
        raise ConflictoHITL("otra persona cambió la propuesta")
    store.evento(f"hitl-{accion_id}", a["conversacion"], "hitl_rechazar", {"accion": accion_id, "motivo": motivo})
    return store.accion(accion_id)


def texto_cotizacion(negocio: str, args: dict[str, Any]) -> str:
    lineas = []
    for i in args["items"]:
        precio = f"${i['precio_unitario']:,.0f}".replace(",", ".") + " c/u" if i.get("precio_unitario") is not None else "precio a confirmar"
        lineas.append(f"- {i['cantidad']} de {i['nombre']} ({i['codigo']}): {precio}")
    nombre = f" {args['nombre']}" if args.get("nombre") else ""
    nota = f"\n{args['nota_vendedor']}" if args.get("nota_vendedor") else ""
    return f"Hola{nombre}, te pasamos la cotización de {negocio} con entrega en {args['localidad']}:\n" + "\n".join(lineas) + nota


def aprobar(store: Store, settings: Settings, negocio_nombre: str, accion_id: str, version: int, hash_: str,
            editor: str) -> dict:
    a = store.accion(accion_id)
    if a is None:
        raise KeyError(accion_id)
    if a["estado"] == "enviada" and a["version"] == version:
        return a  # idempotente: ya se ejecutó esta misma versión
    a = _pendiente(store, accion_id, version)
    if a["args_hash"] != hash_:
        raise ConflictoHITL("el contenido cambió desde que lo viste")
    # Se marca 'aprobada' ANTES del efecto externo: un segundo clic ya no pasa el compare-and-set.
    if not store.actualizar_accion(accion_id, version, estado="aprobada", nota=f"aprobada por {editor}"):
        raise ConflictoHITL("otra persona decidió primero")
    texto = texto_cotizacion(negocio_nombre, a["args"])
    conv = store.get_conversacion(a["conversacion"]) if a["conversacion"] else None
    destino = conv["cliente_id"] if conv else a["args"].get("cliente_id", "")
    try:
        resultado = channels.enviar(settings, destino, texto, a["idempotency_key"])
    except Exception as e:
        store.actualizar_accion(accion_id, version, estado="error_envio", resultado={"error": str(e)[:200]})
        store.evento(f"hitl-{accion_id}", a["conversacion"], "hitl_error", {"accion": accion_id, "error": str(e)[:200]})
        raise
    store.actualizar_accion(accion_id, version, estado="enviada", resultado=resultado)
    if a["conversacion"]:
        store.agregar_mensaje(a["conversacion"], "assistant", texto, autor=editor)
    store.evento(f"hitl-{accion_id}", a["conversacion"], "hitl_aprobar", {"accion": accion_id, "version": version, **resultado})
    return store.accion(accion_id)
