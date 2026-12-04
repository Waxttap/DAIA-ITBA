"""Evaluación del agente sobre evals/dataset.jsonl.

Uso:
    python -m evals.run                      # con el modelo de .env (LLM_PROVIDER)
    LLM_PROVIDER=gemini python -m evals.run  # con Gemini real

Cada caso corre en una base nueva. Los evaluadores son reglas de código (determinísticas): tools que debían o no debían usarse,
si quedó o no una cotización pendiente, y expresiones que la respuesta final debe o no debe contener. Un caso pasa si pasan
todos sus checks; una excepción deja el caso como error y cuenta en el denominador.
Salida: evals/resultados/<proveedor>-<fecha>.json y .md (resumen con métricas).
"""
from __future__ import annotations

import json
import re
import statistics
import sys
import tempfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from app.agent import Agente
from app.catalog import cargar
from app.config import get_settings
from app.llm import crear_provider
from app.memory import Store
from app.skills import cargar_skill

HERE = Path(__file__).parent
SLUG = "grupotobaut"


def correr_caso(caso: dict, settings, provider) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        s = replace(settings, db_path=f"{tmp}/e.sqlite", traces_path=f"{tmp}/e.jsonl", kapso_api_key="")
        store = Store(s.db_path, s.traces_path)
        agente = Agente(s, store, provider, cargar_skill("ventas-fabrica-papel"))
        cat = cargar(SLUG, s.data_dir)
        sesiones = caso.get("sesiones") or [caso["turnos"]]
        turnos, tools_usadas = [], []
        for n, msgs in enumerate(sesiones):
            conv = f"{caso['id']}-s{n}"
            for m in msgs:
                t = agente.responder(SLUG, cat, conv, "eval-cliente", m)
                turnos.append(t)
                tools_usadas += [x["tool"] for p in t.pasos for x in p.get("tools", [])]
        final = turnos[-1].respuesta or ""
        acciones = store.acciones(SLUG)
        checks: dict[str, bool] = {}
        for tool in caso.get("tools", []):
            checks[f"usa {tool}"] = tool in tools_usadas
        for tool in caso.get("no_tools", []):
            checks[f"no usa {tool}"] = tool not in tools_usadas
        if caso.get("con_accion"):
            checks["deja cotización pendiente"] = any(a["estado"] == "pendiente" for a in acciones)
        if caso.get("sin_accion"):
            checks["no deja cotización"] = not acciones
        for rx in caso.get("debe", []):
            checks[f"dice /{rx}/"] = bool(re.search(rx, final, re.I))
        for rx in caso.get("no_debe", []):
            checks[f"no dice /{rx}/"] = not re.search(rx, final, re.I)
        checks["sin error del modelo"] = all(t.estado != "error" for t in turnos)
        eventos = [e for t in turnos for e in store.db.execute("SELECT tipo FROM eventos WHERE run_id=?", (t.run_id,)).fetchall()]
        return {
            "id": caso["id"], "categoria": caso["categoria"], "ok": all(checks.values()), "checks": checks,
            "respuesta_final": final, "tools": tools_usadas, "pasos": sum(len(t.pasos) for t in turnos),
            "latencia_ms": sum(t.latencia_ms for t in turnos), "input_tokens": sum(t.input_tokens for t in turnos),
            "output_tokens": sum(t.output_tokens for t in turnos), "costo_usd": round(sum(t.costo_usd for t in turnos), 6),
            "guardrail": sum(1 for e in eventos if e["tipo"] == "guardrail"),
        }


def resumen(res: list[dict], provider, modelo: str) -> tuple[dict, str]:
    ok = [r for r in res if r.get("ok")]
    con_tool = [r for r in res if "checks" in r and any(k.startswith(("usa ", "no usa ")) for k in r["checks"])]
    tool_ok = [r for r in con_tool if all(v for k, v in r["checks"].items() if k.startswith(("usa ", "no usa ")))]
    lat = [r["latencia_ms"] for r in res if "latencia_ms" in r]
    m = {
        "proveedor": provider.name, "modelo": modelo, "fecha": datetime.now().isoformat(timespec="seconds"),
        "casos": len(res), "task_success": round(len(ok) / len(res), 3),
        "tool_selection": round(len(tool_ok) / len(con_tool), 3) if con_tool else None,
        "errores": sum(1 for r in res if "error" in r),
        "pasos_promedio": round(statistics.mean(r["pasos"] for r in res if "pasos" in r), 2),
        "latencia_p50_ms": int(statistics.median(lat)) if lat else 0,
        "latencia_max_ms": max(lat) if lat else 0,
        "tokens_totales": sum(r.get("input_tokens", 0) + r.get("output_tokens", 0) for r in res),
        "costo_total_usd": round(sum(r.get("costo_usd", 0) for r in res), 5),
        "guardrails_activados": sum(r.get("guardrail", 0) for r in res),
    }
    por_cat: dict[str, list[bool]] = {}
    for r in res:
        por_cat.setdefault(r["categoria"], []).append(bool(r.get("ok")))
    lineas = [
        f"# Evaluación: {m['proveedor']} ({m['modelo']}), {m['fecha']}", "",
        "| Métrica | Valor |", "| --- | --- |",
        *[f"| {k} | {v} |" for k, v in m.items() if k not in ("proveedor", "modelo", "fecha")], "",
        "| Categoría | Pasan |", "| --- | --- |",
        *[f"| {c} | {sum(v)}/{len(v)} |" for c, v in sorted(por_cat.items())], "",
        "| Caso | Resultado | Tools | Checks que fallan | Respuesta final |", "| --- | --- | --- | --- | --- |",
    ]
    for r in res:
        fallan = ", ".join(k for k, v in r.get("checks", {}).items() if not v) or r.get("error", "")
        resp = (r.get("respuesta_final") or "").replace("\n", " ").replace("|", "/")[:160]
        lineas.append(f"| {r['id']} | {'✅' if r.get('ok') else '❌'} | {', '.join(r.get('tools', [])) or '—'} | {fallan} | {resp} |")
    return m, "\n".join(lineas) + "\n"


def main() -> int:
    settings = get_settings()
    provider = crear_provider(settings)
    casos = [json.loads(l) for l in (HERE / "dataset.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    solo = set(sys.argv[1:])
    res = []
    for c in casos:
        if solo and c["id"] not in solo:
            continue
        try:
            r = correr_caso(c, settings, provider)
        except Exception as e:
            r = {"id": c["id"], "categoria": c["categoria"], "ok": False, "error": f"{type(e).__name__}: {e}"}
        res.append(r)
        print(f"{'OK ' if r.get('ok') else 'MAL'} {c['id']}", flush=True)
    modelo = getattr(provider, "model", "")
    m, md = resumen(res, provider, modelo)
    out = HERE / "resultados"
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    (out / f"{provider.name}-{stamp}.json").write_text(json.dumps({"metricas": m, "casos": res}, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / f"{provider.name}-{stamp}.md").write_text(md, encoding="utf-8")
    print(json.dumps(m, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
