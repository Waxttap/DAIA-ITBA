"""Proveedor real: Gemini por la API oficial (google-genai), con function calling manual y timeout."""
from __future__ import annotations

from google import genai
from google.genai import types

from .base import LLMError, LLMResponse, Message, ToolCall, ToolSpec


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout_s: float, max_output_tokens: int):
        if not api_key:
            raise LLMError("Falta GEMINI_API_KEY (o usá LLM_PROVIDER=scripted)")
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout_s * 1000)))

    def _contents(self, messages: list[Message]) -> list[types.Content]:
        out: list[types.Content] = []
        for m in messages:
            if m["role"] == "user":
                out.append(types.Content(role="user", parts=[types.Part(text=m["text"])]))
            elif m["role"] == "model":
                # Se devuelve el contenido original: trae la firma de razonamiento que Gemini exige al encadenar tools.
                out.append(m.get("raw") or types.Content(role="model", parts=[types.Part(text=m.get("text") or "")]))
            elif m["role"] == "tool":
                out.append(types.Content(role="user", parts=[
                    types.Part.from_function_response(name=r["name"], response=r["response"]) for r in m["results"]
                ]))
        return out

    def generate(self, system: str, messages: list[Message], tools: list[ToolSpec]) -> LLMResponse:
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.2,
            max_output_tokens=self.max_output_tokens,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(name=t.name, description=t.description, parameters_json_schema=t.parameters)
                for t in tools
            ])] if tools else None,
        )
        try:
            res = self.client.models.generate_content(model=self.model, contents=self._contents(messages), config=config)
        except Exception as e:  # timeout, 429, 5xx: el agente decide qué hacer, sin reintento ciego
            raise LLMError(f"{type(e).__name__}: {str(e)[:200]}") from e
        cand = (res.candidates or [None])[0]
        if cand is None or cand.content is None:
            raise LLMError(f"respuesta vacía (finish_reason={getattr(cand, 'finish_reason', None)})")
        parts = cand.content.parts or []
        calls = [ToolCall(p.function_call.name, dict(p.function_call.args or {})) for p in parts if p.function_call]
        text = "".join(p.text for p in parts if p.text and not p.thought)
        usage = res.usage_metadata
        return LLMResponse(
            text=text.strip(),
            calls=calls,
            input_tokens=(usage.prompt_token_count or 0) if usage else 0,
            output_tokens=((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)) if usage else 0,
            raw=cand.content,
        )
