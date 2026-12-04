"""Carga de skills (formato Agent Skills: carpeta con SKILL.md + references/).

Divulgación progresiva: el cuerpo de SKILL.md y las políticas van siempre; los ejemplos solo cuando el cliente quiere cotizar,
para no gastar contexto en cada mensaje.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

SKILLS_DIR = Path(__file__).parent


@dataclass
class Skill:
    name: str
    description: str
    version: str
    body: str
    references: dict[str, str]

    def prompt(self, negocio: str, cotizando: bool) -> str:
        partes = [self.body.replace("{negocio}", negocio), self.references.get("politicas.md", "")]
        if cotizando and "ejemplos.md" in self.references:
            partes.append(self.references["ejemplos.md"])
        return "\n\n".join(p for p in partes if p)


def cargar_skill(name: str) -> Skill:
    base = SKILLS_DIR / name
    raw = (base / "SKILL.md").read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.S)
    if not m:
        raise ValueError(f"{name}: SKILL.md sin frontmatter")
    meta = dict(re.findall(r"^(\w+):\s*(.+)$", m.group(1), re.M))
    refs = {p.name: p.read_text(encoding="utf-8") for p in sorted((base / "references").glob("*.md"))} if (base / "references").exists() else {}
    return Skill(meta["name"], meta.get("description", ""), meta.get("version", "0"), m.group(2).strip(), refs)


def listar_skills() -> list[str]:
    return sorted(p.parent.name for p in SKILLS_DIR.glob("*/SKILL.md"))
