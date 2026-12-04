"""Configuración centralizada: todo sale de variables de entorno (ver .env.example). Nada de secretos en el código."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    # "gemini" usa el modelo real; "scripted" es un modelo simulado y determinístico (tests y demo sin clave).
    llm_provider: str = os.getenv("LLM_PROVIDER", "scripted")
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    # USD por millón de tokens, para estimar costo (precio de lista de Gemini 3.5 Flash-Lite, nivel pago).
    price_input_per_m: float = float(os.getenv("PRICE_INPUT_PER_M", "0.30"))
    price_output_per_m: float = float(os.getenv("PRICE_OUTPUT_PER_M", "2.50"))
    llm_timeout_s: float = float(os.getenv("LLM_TIMEOUT_S", "20"))
    max_output_tokens: int = int(os.getenv("MAX_OUTPUT_TOKENS", "1024"))
    # El alta de negocio devuelve el catálogo entero en una llamada: necesita más salida y más tiempo.
    alta_max_output_tokens: int = int(os.getenv("ALTA_MAX_OUTPUT_TOKENS", "12000"))
    alta_timeout_s: float = float(os.getenv("ALTA_TIMEOUT_S", "90"))
    alta_max_productos: int = int(os.getenv("ALTA_MAX_PRODUCTOS", "150"))
    # Pasos máximos del agente por mensaje (decidir → actuar → observar).
    max_steps: int = int(os.getenv("MAX_STEPS", "4"))
    # Tope de respuestas del agente por negocio y día (freno de costo).
    max_replies_per_day: int = int(os.getenv("MAX_REPLIES_PER_DAY", "500"))
    # Kill switch sin tocar código: "all" o slugs separados por coma.
    ai_off: str = os.getenv("AI_OFF", "")
    db_path: str = os.getenv("DB_PATH", str(ROOT / "data" / "app.sqlite"))
    data_dir: str = os.getenv("DATA_DIR", str(ROOT / "data" / "negocios"))
    traces_path: str = os.getenv("TRACES_PATH", str(ROOT / "data" / "traces.jsonl"))
    # WhatsApp por Kapso (opcional). Sin clave, los envíos van a una bandeja simulada.
    kapso_api_key: str = os.getenv("KAPSO_API_KEY", "")
    kapso_phone_number_id: str = os.getenv("KAPSO_PHONE_NUMBER_ID", "")
    kapso_base_url: str = os.getenv("KAPSO_BASE_URL", "https://api.kapso.ai/meta/whatsapp/v24.0")

    def ai_disabled(self, slug: str) -> bool:
        off = {s.strip() for s in self.ai_off.split(",") if s.strip()}
        return "all" in off or slug in off


def get_settings() -> Settings:
    return Settings()
