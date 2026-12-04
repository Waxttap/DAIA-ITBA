"""Contrato común de proveedores de modelo: el agente no sabe si habla con Gemini o con el modelo simulado."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]


@dataclass
class LLMResponse:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    # Respuesta original del proveedor (Gemini la necesita de vuelta para encadenar llamadas a tools).
    raw: Any = None


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


# Mensaje neutro del historial de un turno:
#   {"role": "user", "text": ...}
#   {"role": "model", "text": ..., "calls": [ToolCall], "raw": ...}
#   {"role": "tool", "results": [{"name": ..., "response": {...}}]}
Message = dict[str, Any]


class LLMError(Exception):
    """Error del proveedor (timeout, cuota, respuesta inválida). El agente no reintenta: responde con un texto seguro."""


class Provider(Protocol):
    name: str
    model: str

    def generate(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> LLMResponse: ...
