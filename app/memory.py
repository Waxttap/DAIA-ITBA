"""Estado y memoria persistentes en SQLite.

- conversaciones: estado de cada charla (modo agente | humano) y el cliente al que pertenece.
- mensajes: historial (memoria de corto plazo, lo que ve el modelo en cada turno).
- clientes: memoria entre sesiones (nombre, empresa, localidad), escrita solo desde una tool validada (write gate).
- acciones: propuestas que esperan aprobación humana (HITL), con versión, hash de argumentos y clave de idempotencia.
- eventos: traza de cada paso del agente (decisión, tool, observación, tokens, latencia, costo).
- uso_diario: contador del tope de respuestas por negocio y día.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import date
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversaciones (
  id TEXT PRIMARY KEY, negocio TEXT NOT NULL, cliente_id TEXT NOT NULL, modo TEXT NOT NULL DEFAULT 'agente',
  creada REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mensajes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conversacion TEXT NOT NULL, rol TEXT NOT NULL, texto TEXT NOT NULL,
  autor TEXT NOT NULL DEFAULT '', ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS clientes (
  negocio TEXT NOT NULL, cliente_id TEXT NOT NULL, datos TEXT NOT NULL, actualizado REAL NOT NULL,
  PRIMARY KEY (negocio, cliente_id)
);
CREATE TABLE IF NOT EXISTS acciones (
  id TEXT PRIMARY KEY, tipo TEXT NOT NULL, negocio TEXT NOT NULL, conversacion TEXT, estado TEXT NOT NULL,
  version INTEGER NOT NULL, args TEXT NOT NULL, args_hash TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE,
  resultado TEXT, nota TEXT, creada REAL NOT NULL, actualizada REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS eventos (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, conversacion TEXT, tipo TEXT NOT NULL, datos TEXT NOT NULL,
  ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS uso_diario (negocio TEXT NOT NULL, dia TEXT NOT NULL, respuestas INTEGER NOT NULL,
  PRIMARY KEY (negocio, dia));
"""


class Store:
    def __init__(self, path: str, traces_path: str | None = None):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()
        self.traces_path = traces_path

    # --- conversaciones y mensajes -------------------------------------------------------------------------------------
    def conversacion(self, conv_id: str, negocio: str, cliente_id: str) -> sqlite3.Row:
        with self.lock:
            row = self.db.execute("SELECT * FROM conversaciones WHERE id=?", (conv_id,)).fetchone()
            if row is None:
                self.db.execute(
                    "INSERT INTO conversaciones (id, negocio, cliente_id, creada) VALUES (?,?,?,?)",
                    (conv_id, negocio, cliente_id, time.time()),
                )
                self.db.commit()
                row = self.db.execute("SELECT * FROM conversaciones WHERE id=?", (conv_id,)).fetchone()
            return row

    def get_conversacion(self, conv_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM conversaciones WHERE id=?", (conv_id,)).fetchone()

    def set_modo(self, conv_id: str, modo: str) -> None:
        with self.lock:
            self.db.execute("UPDATE conversaciones SET modo=? WHERE id=?", (modo, conv_id))
            self.db.commit()

    def agregar_mensaje(self, conv_id: str, rol: str, texto: str, autor: str = "") -> None:
        with self.lock:
            self.db.execute(
                "INSERT INTO mensajes (conversacion, rol, texto, autor, ts) VALUES (?,?,?,?,?)",
                (conv_id, rol, texto, autor, time.time()),
            )
            self.db.commit()

    def historial(self, conv_id: str, limite: int = 30) -> list[dict[str, str]]:
        rows = self.db.execute(
            "SELECT rol, texto, autor FROM mensajes WHERE conversacion=? ORDER BY id DESC LIMIT ?", (conv_id, limite)
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # --- memoria del cliente (entre sesiones) ---------------------------------------------------------------------------
    def recordar_cliente(self, negocio: str, cliente_id: str, datos: dict[str, str]) -> None:
        previo = self.cliente(negocio, cliente_id)
        nuevo = {**previo, **{k: v for k, v in datos.items() if v}}
        with self.lock:
            self.db.execute(
                "INSERT INTO clientes (negocio, cliente_id, datos, actualizado) VALUES (?,?,?,?) "
                "ON CONFLICT(negocio, cliente_id) DO UPDATE SET datos=excluded.datos, actualizado=excluded.actualizado",
                (negocio, cliente_id, json.dumps(nuevo, ensure_ascii=False), time.time()),
            )
            self.db.commit()

    def cliente(self, negocio: str, cliente_id: str) -> dict[str, str]:
        row = self.db.execute(
            "SELECT datos FROM clientes WHERE negocio=? AND cliente_id=?", (negocio, cliente_id)
        ).fetchone()
        return json.loads(row["datos"]) if row else {}

    # --- acciones con aprobación humana ---------------------------------------------------------------------------------
    def crear_accion(self, tipo: str, negocio: str, conv: str | None, args: dict[str, Any], args_hash: str) -> dict:
        now = time.time()
        accion_id = uuid.uuid4().hex[:12]
        with self.lock:
            self.db.execute(
                "INSERT INTO acciones (id, tipo, negocio, conversacion, estado, version, args, args_hash, idempotency_key,"
                " creada, actualizada) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (accion_id, tipo, negocio, conv, "pendiente", 1, json.dumps(args, ensure_ascii=False), args_hash,
                 f"{tipo}:{accion_id}", now, now),
            )
            self.db.commit()
        return self.accion(accion_id)

    def accion(self, accion_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM acciones WHERE id=?", (accion_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["args"] = json.loads(d["args"])
        d["resultado"] = json.loads(d["resultado"]) if d["resultado"] else None
        return d

    def acciones(self, negocio: str | None = None, estado: str | None = None, tipo: str | None = None) -> list[dict]:
        q, params = "SELECT id FROM acciones WHERE 1=1", []
        if tipo:
            q, params = q + " AND tipo=?", [*params, tipo]
        if negocio:
            q, params = q + " AND negocio=?", [*params, negocio]
        if estado:
            q, params = q + " AND estado=?", [*params, estado]
        return [self.accion(r["id"]) for r in self.db.execute(q + " ORDER BY creada DESC", params).fetchall()]

    def actualizar_accion(self, accion_id: str, esperado_version: int, **campos: Any) -> bool:
        """Compare-and-set por versión: si otra persona ya cambió la propuesta, no se pisa."""
        sets, vals = [], []
        for k, v in campos.items():
            sets.append(f"{k}=?")
            vals.append(json.dumps(v, ensure_ascii=False) if k in ("args", "resultado") else v)
        sets.append("actualizada=?")
        vals.append(time.time())
        with self.lock:
            cur = self.db.execute(
                f"UPDATE acciones SET {', '.join(sets)} WHERE id=? AND version=?", (*vals, accion_id, esperado_version)
            )
            self.db.commit()
            return cur.rowcount == 1

    # --- trazas y topes -------------------------------------------------------------------------------------------------
    def evento(self, run_id: str, conv: str | None, tipo: str, datos: dict[str, Any]) -> None:
        now = time.time()
        with self.lock:
            self.db.execute(
                "INSERT INTO eventos (run_id, conversacion, tipo, datos, ts) VALUES (?,?,?,?,?)",
                (run_id, conv, tipo, json.dumps(datos, ensure_ascii=False, default=str), now),
            )
            self.db.commit()
        if self.traces_path:
            Path(self.traces_path).parent.mkdir(parents=True, exist_ok=True)
            with open(self.traces_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": now, "run_id": run_id, "conversacion": conv, "tipo": tipo, **datos},
                                   ensure_ascii=False, default=str) + "\n")

    def eventos(self, conv: str) -> list[dict]:
        rows = self.db.execute("SELECT * FROM eventos WHERE conversacion=? ORDER BY id", (conv,)).fetchall()
        return [{**dict(r), "datos": json.loads(r["datos"])} for r in rows]

    def reservar_respuesta(self, negocio: str, tope: int) -> bool:
        """Reserva una respuesta del día antes de llamar al modelo. False = se llegó al tope."""
        dia = date.today().isoformat()
        with self.lock:
            row = self.db.execute("SELECT respuestas FROM uso_diario WHERE negocio=? AND dia=?", (negocio, dia)).fetchone()
            usadas = row["respuestas"] if row else 0
            if usadas >= tope:
                return False
            self.db.execute(
                "INSERT INTO uso_diario (negocio, dia, respuestas) VALUES (?,?,1) "
                "ON CONFLICT(negocio, dia) DO UPDATE SET respuestas=respuestas+1",
                (negocio, dia),
            )
            self.db.commit()
            return True
