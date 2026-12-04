"""Agente de ventas: un loop acotado de decidir → actuar → observar por cada mensaje del cliente.

Flujo de un turno:
  kill switch → modo humano → tope diario → contexto (skill + negocio + memoria del cliente + historial)
  → hasta MAX_STEPS llamadas al modelo: si pide tools, se validan y ejecutan y el resultado vuelve como observación
  → guardrail de salida (nunca un precio) → respuesta guardada y trazada.
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from .catalog import Catalogo, normalizar
from .config import Settings
from .llm.base import LLMError, Message, Provider
from .memory import Store
from .skills import Skill
from .tools import TOOLS, Ctx

FALLBACK_ERROR = "Tuve un problema para responder. Alguien del equipo de ventas te escribe por acá."
FALLBACK_PASOS = "Prefiero que esto lo vea alguien del equipo de ventas; te escribe por acá."
GUARD_PRECIO = "Los precios no se publican: se cotizan según producto, cantidad y lugar de entrega. ¿Te armo la cotización?"
PRECIO_RE = re.compile(r"\$\s?\d|\d[\d.,]*\s?(pesos|ars|usd|d[oó]lares)\b", re.I)
COTIZAR_RE = re.compile(r"cotiz|pedido|comprar|bultos?|pallets?|cajas?")


@dataclass
class Turno:
    respuesta: str | None
    run_id: str
    estado: str  # ok | humano | apagado | tope | error
    pasos: list[dict[str, Any]] = field(default_factory=list)
    accion_id: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    costo_usd: float = 0.0
    latencia_ms: int = 0


class Agente:
    def __init__(self, settings: Settings, store: Store, llm: Provider, skill: Skill):
        self.s, self.store, self.llm, self.skill = settings, store, llm, skill

    def _system(self, cat: Catalogo, cliente: dict[str, str], cotizando: bool) -> str:
        n = cat.negocio
        categorias = sorted({p.categoria for p in cat.productos if p.categoria})
        memoria = ", ".join(f"{k}: {v}" for k, v in cliente.items()) or "cliente nuevo, sin datos"
        return (
            f"{self.skill.prompt(n.nombre, cotizando)}\n\n"
            f"## Datos del negocio\n- Nombre: {n.nombre}\n- Rubro: {n.rubro}\n- Ubicación: {n.localidad}\n"
            f"- Zona de entrega: {n.zona_entrega}\n- Clientes: {n.clientes}\n- Horario: {n.horario}\n- Precios: {n.precios}\n"
            f"- Catálogo: {len(cat.productos)} productos en {', '.join(categorias)}. Consultalo con buscar_catalogo.\n\n"
            f"## Lo que sabemos de este cliente (de conversaciones anteriores)\n{memoria}"
        )

    def _costo(self, i: int, o: int) -> float:
        return round(i / 1e6 * self.s.price_input_per_m + o / 1e6 * self.s.price_output_per_m, 6)

    def responder(self, slug: str, cat: Catalogo, conv_id: str, cliente_id: str, texto: str) -> Turno:
        run_id = uuid.uuid4().hex[:10]
        t0 = time.perf_counter()
        conv = self.store.conversacion(conv_id, slug, cliente_id)
        self.store.agregar_mensaje(conv_id, "user", texto[:2000])
        log = lambda tipo, **d: self.store.evento(run_id, conv_id, tipo, d)  # noqa: E731
        log("mensaje_cliente", texto=texto[:2000])

        if self.s.ai_disabled(slug):
            log("corte", motivo="kill_switch")
            return Turno(None, run_id, "apagado")
        if conv["modo"] == "humano":
            log("corte", motivo="modo_humano")
            return Turno(None, run_id, "humano")
        if not self.store.reservar_respuesta(slug, self.s.max_replies_per_day):
            log("corte", motivo="tope_diario")
            return Turno(None, run_id, "tope")

        historial = self.store.historial(conv_id)
        textos_cliente = [m["texto"] for m in historial if m["rol"] == "user"]
        cotizando = bool(COTIZAR_RE.search(normalizar(" ".join(textos_cliente[-3:]))))
        system = self._system(cat, self.store.cliente(slug, cliente_id), cotizando)
        messages: list[Message] = [
            {"role": "user" if m["rol"] == "user" else "model", "text": m["texto"]} for m in historial
        ]
        ctx = Ctx(slug, conv_id, cliente_id, cat, self.store, textos_cliente)
        specs = [t.spec() for t in TOOLS.values()]
        turno = Turno(None, run_id, "ok")

        for paso in range(1, self.s.max_steps + 1):
            t_llm = time.perf_counter()
            try:
                r = self.llm.generate(system, messages, specs)
            except LLMError as e:
                log("error_llm", paso=paso, error=str(e))
                turno.estado, turno.respuesta = "error", FALLBACK_ERROR
                break
            ms = int((time.perf_counter() - t_llm) * 1000)
            turno.input_tokens += r.input_tokens
            turno.output_tokens += r.output_tokens
            decision = [c.name for c in r.calls] or ["responder"]
            log("decision", paso=paso, decision=decision, args=[c.args for c in r.calls], texto=r.text[:500],
                input_tokens=r.input_tokens, output_tokens=r.output_tokens, latencia_ms=ms, modelo=self.llm.model)
            turno.pasos.append({"paso": paso, "decision": decision, "latencia_ms": ms})
            if not r.calls:
                turno.respuesta = r.text or FALLBACK_ERROR
                break
            messages.append({"role": "model", "text": r.text, "calls": r.calls, "raw": r.raw})
            resultados = []
            for c in r.calls:
                tool = TOOLS.get(c.name)
                obs = tool.run(ctx, c.args) if tool else {"error": f"tool desconocida: {c.name}"}
                if obs.get("accion_id"):
                    turno.accion_id = obs["accion_id"]
                log("tool", paso=paso, tool=c.name, args=c.args, resultado=obs)
                turno.pasos[-1].setdefault("tools", []).append({"tool": c.name, "ok": "error" not in obs})
                resultados.append({"name": c.name, "response": obs})
            messages.append({"role": "tool", "results": resultados})
        else:
            log("corte", motivo="max_pasos")
            turno.respuesta = FALLBACK_PASOS

        # Guardrail de salida: el agente nunca publica un precio, aunque el modelo lo intente.
        if turno.respuesta and PRECIO_RE.search(turno.respuesta):
            log("guardrail", regla="precio", texto_bloqueado=turno.respuesta[:500])
            turno.respuesta = GUARD_PRECIO
        turno.respuesta = (turno.respuesta or "")[:1500]
        turno.costo_usd = self._costo(turno.input_tokens, turno.output_tokens)
        turno.latencia_ms = int((time.perf_counter() - t0) * 1000)
        self.store.agregar_mensaje(conv_id, "assistant", turno.respuesta, autor="agente")
        log("respuesta", texto=turno.respuesta, estado=turno.estado, input_tokens=turno.input_tokens,
            output_tokens=turno.output_tokens, costo_usd=turno.costo_usd, latencia_ms=turno.latencia_ms)
        return turno
