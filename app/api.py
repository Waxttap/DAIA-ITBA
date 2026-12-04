"""API REST (FastAPI) + página web con el chat del cliente y el panel del vendedor. Swagger en /docs."""
from __future__ import annotations

from pathlib import Path

import base64
import binascii

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import alta, hitl
from .agent import Agente
from .alta.fuente import leer_fuente
from .catalog import cargar, listar
from .config import Settings, get_settings
from .llm import Provider, crear_provider
from .memory import Store
from .skills import cargar_skill

STATIC = Path(__file__).parent / "static"


class MensajeIn(BaseModel):
    conversacion_id: str = Field(min_length=1, max_length=64, pattern=r"^[\w-]+$")
    cliente_id: str = Field(min_length=1, max_length=64, pattern=r"^[\w+-]+$")
    mensaje: str = Field(min_length=1, max_length=2000)


class AprobarIn(BaseModel):
    version: int
    args_hash: str
    editor: str = Field(default="vendedor", max_length=60)


class EditarIn(BaseModel):
    version: int
    edicion: hitl.Edicion
    editor: str = Field(default="vendedor", max_length=60)


class RechazarIn(BaseModel):
    version: int
    motivo: str = Field(min_length=2, max_length=300)
    editor: str = Field(default="vendedor", max_length=60)


class AltaIn(BaseModel):
    slug: str = Field(pattern=alta.SLUG_RE, description="Identificador del negocio nuevo: minúsculas, números y guiones.")
    nombre: str = Field(min_length=2, max_length=120)
    notas: str = Field(default="", max_length=1000, description="Lo que sabe quien hace el alta (rubro, zona, horario).")
    archivo_nombre: str = Field(min_length=3, max_length=200)
    archivo_b64: str = Field(min_length=4, max_length=7_200_000)


class EditarAltaIn(BaseModel):
    version: int
    edicion: alta.EdicionAlta
    editor: str = Field(default="operador", max_length=60)


class ModoIn(BaseModel):
    modo: str = Field(pattern=r"^(agente|humano)$")


class RespuestaHumanaIn(BaseModel):
    texto: str = Field(min_length=1, max_length=2000)
    editor: str = Field(default="vendedor", max_length=60)


def create_app(settings: Settings | None = None, provider: Provider | None = None) -> FastAPI:
    s = settings or get_settings()
    store = Store(s.db_path, s.traces_path)
    agente = Agente(s, store, provider or crear_provider(s), cargar_skill("ventas-fabrica-papel"))
    agente_alta = alta.AgenteAlta(s, store, provider or crear_provider(s, para_alta=True), cargar_skill("alta-negocio"))
    app = FastAPI(title="Agente de ventas para pymes", version="1.0.0",
                  description="TFI AI Agent Developer (ITBA). Chat del cliente, cotizaciones con aprobación humana y trazas.")
    app.state.store, app.state.settings = store, s

    def catalogo(slug: str):
        try:
            return cargar(slug, s.data_dir)
        except KeyError:
            raise HTTPException(404, "negocio inexistente")

    def accion(accion_id: str) -> dict:
        a = store.accion(accion_id)
        if not a:
            raise HTTPException(404, "acción inexistente")
        return a

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/alta", include_in_schema=False)
    def pagina_alta():
        return FileResponse(STATIC / "alta.html")

    @app.get("/api/health")
    def health():
        return {"ok": True, "llm": agente.llm.name, "modelo": agente.llm.model}

    @app.get("/api/negocios")
    def negocios():
        return [{"slug": slug, **catalogo(slug).negocio.model_dump()} for slug in listar(s.data_dir)]

    @app.get("/api/negocios/{slug}/catalogo")
    def ver_catalogo(slug: str):
        return [p.model_dump() for p in catalogo(slug).productos]

    @app.post("/api/negocios/{slug}/chat")
    def chat(slug: str, m: MensajeIn):
        cat = catalogo(slug)
        conv = store.get_conversacion(m.conversacion_id)
        if conv and conv["negocio"] != slug:
            raise HTTPException(409, "la conversación es de otro negocio")
        t = agente.responder(slug, cat, m.conversacion_id, m.cliente_id, m.mensaje)
        return t.__dict__

    @app.get("/api/conversaciones/{conv_id}")
    def conversacion(conv_id: str):
        c = store.get_conversacion(conv_id)
        if not c:
            raise HTTPException(404, "conversación inexistente")
        return {**dict(c), "mensajes": store.historial(conv_id, 200), "cliente": store.cliente(c["negocio"], c["cliente_id"])}

    @app.get("/api/conversaciones/{conv_id}/trazas")
    def trazas(conv_id: str):
        return store.eventos(conv_id)

    @app.post("/api/conversaciones/{conv_id}/modo")
    def modo(conv_id: str, m: ModoIn):
        if not store.get_conversacion(conv_id):
            raise HTTPException(404, "conversación inexistente")
        store.set_modo(conv_id, m.modo)
        return {"ok": True, "modo": m.modo}

    @app.post("/api/conversaciones/{conv_id}/responder")
    def responder_humano(conv_id: str, r: RespuestaHumanaIn):
        if not store.get_conversacion(conv_id):
            raise HTTPException(404, "conversación inexistente")
        store.agregar_mensaje(conv_id, "assistant", r.texto, autor=r.editor)
        return {"ok": True}

    @app.get("/api/negocios/{slug}/cotizaciones")
    def cotizaciones(slug: str, estado: str | None = None):
        return store.acciones(slug, estado, tipo="enviar_cotizacion")

    def decidir(fn, *args):
        try:
            return fn(*args)
        except hitl.ConflictoHITL as e:
            raise HTTPException(409, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.post("/api/cotizaciones/{accion_id}/editar")
    def editar(accion_id: str, e: EditarIn):
        a = accion(accion_id)
        return decidir(hitl.editar, store, catalogo(a["negocio"]), accion_id, e.version, e.edicion, e.editor)

    @app.post("/api/cotizaciones/{accion_id}/aprobar")
    def aprobar(accion_id: str, a_in: AprobarIn):
        a = accion(accion_id)
        nombre = catalogo(a["negocio"]).negocio.nombre
        try:
            return decidir(hitl.aprobar, store, s, nombre, accion_id, a_in.version, a_in.args_hash, a_in.editor)
        except HTTPException:
            raise
        except Exception as e:  # el canal externo falló: queda registrado como error_envio
            raise HTTPException(502, f"no se pudo enviar: {type(e).__name__}")

    @app.post("/api/cotizaciones/{accion_id}/rechazar")
    def rechazar(accion_id: str, r: RechazarIn):
        accion(accion_id)
        return decidir(hitl.rechazar, store, accion_id, r.version, r.motivo, r.editor)

    # --- alta de negocio: material del cliente → borrador → revisión humana → negocio activo ---------------------------
    @app.post("/api/altas")
    def crear_alta(a: AltaIn):
        if a.slug in listar(s.data_dir):
            raise HTTPException(409, f"ya existe un negocio '{a.slug}'")
        try:
            contenido = base64.b64decode(a.archivo_b64, validate=True)
            fuente = leer_fuente(a.archivo_nombre, contenido)
        except (binascii.Error, ValueError) as e:
            raise HTTPException(422, str(e) or "archivo inválido")
        except Exception as e:  # archivo corrupto (xlsx o pdf roto)
            raise HTTPException(422, f"no pude leer el archivo ({type(e).__name__})")
        r = agente_alta.proponer(a.slug, a.nombre, a.notas, fuente)
        if r.estado != "ok":
            raise HTTPException(502, r.mensaje)
        return {**r.__dict__, "accion": store.accion(r.accion_id)}

    @app.get("/api/altas")
    def altas(estado: str | None = None):
        return store.acciones(None, estado, tipo="alta_negocio")

    def alta_de(accion_id: str) -> dict:
        a = accion(accion_id)
        if a["tipo"] != "alta_negocio":
            raise HTTPException(404, "alta inexistente")
        return a

    @app.post("/api/altas/{accion_id}/editar")
    def editar_alta(accion_id: str, e: EditarAltaIn):
        alta_de(accion_id)
        return decidir(alta.editar, store, accion_id, e.version, e.edicion, e.editor)

    @app.post("/api/altas/{accion_id}/aprobar")
    def aprobar_alta(accion_id: str, a_in: AprobarIn):
        alta_de(accion_id)
        return decidir(alta.aprobar, store, s, accion_id, a_in.version, a_in.args_hash, a_in.editor)

    @app.post("/api/altas/{accion_id}/rechazar")
    def rechazar_alta(accion_id: str, r: RechazarIn):
        alta_de(accion_id)
        return decidir(hitl.rechazar, store, accion_id, r.version, r.motivo, r.editor)

    return app

