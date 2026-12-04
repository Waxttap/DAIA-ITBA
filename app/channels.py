"""Salida al cliente después de una aprobación: WhatsApp por Kapso (si hay clave) o bandeja simulada."""
from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

from .config import Settings


def enviar(settings: Settings, destino: str, texto: str, idempotency_key: str) -> dict:
    """destino: número de WhatsApp en formato internacional sin '+' (ej. 5491100000000), o un id de la web."""
    if settings.kapso_api_key and settings.kapso_phone_number_id and destino.isdigit():
        r = httpx.post(
            f"{settings.kapso_base_url}/{settings.kapso_phone_number_id}/messages",
            headers={"x-api-key": settings.kapso_api_key, "content-type": "application/json"},
            json={"messaging_product": "whatsapp", "recipient_type": "individual", "to": destino, "type": "text",
                  "text": {"body": texto}},
            timeout=15,
        )
        r.raise_for_status()
        mid = (r.json().get("messages") or [{}])[0].get("id", "")
        return {"canal": "whatsapp", "message_id": mid}
    bandeja = Path(settings.db_path).parent / "bandeja_salida.jsonl"
    bandeja.parent.mkdir(parents=True, exist_ok=True)
    with open(bandeja, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), "destino": destino, "texto": texto, "key": idempotency_key}, ensure_ascii=False) + "\n")
    return {"canal": "simulado", "message_id": f"sim-{idempotency_key}"}
