from __future__ import annotations

from ..config import Settings
from .base import LLMError, LLMResponse, Provider, ToolCall, ToolSpec
from .scripted import ScriptedProvider


def crear_provider(s: Settings, para_alta: bool = False) -> Provider:
    if s.llm_provider == "gemini":
        from .gemini import GeminiProvider

        if para_alta:
            return GeminiProvider(s.gemini_api_key, s.gemini_model, s.alta_timeout_s, s.alta_max_output_tokens)
        return GeminiProvider(s.gemini_api_key, s.gemini_model, s.llm_timeout_s, s.max_output_tokens)
    if s.llm_provider == "scripted":
        return ScriptedProvider()
    raise LLMError(f"LLM_PROVIDER desconocido: {s.llm_provider}")


__all__ = ["LLMError", "LLMResponse", "Provider", "ToolCall", "ToolSpec", "crear_provider"]
