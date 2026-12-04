"""Negocio y catálogo de cada cliente (data/negocios/<slug>/). Búsqueda léxica con puntaje, sin vectores.

Por qué no RAG vectorial: los catálogos de una pyme tienen decenas de productos y los clientes preguntan por código o por nombre
("la bobina de 20", "BI40020"). Palabras clave normalizadas + código exacto resuelve eso sin una base vectorial que mantener.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field, field_validator


class Producto(BaseModel):
    codigo: str = Field(min_length=1, max_length=40)
    categoria: str = Field(default="", max_length=120)
    nombre: str = Field(min_length=1, max_length=160)
    ficha: str = Field(default="", max_length=1200)
    precio: str = Field(default="a cotizar", max_length=60)

    @field_validator("codigo")
    @classmethod
    def codigo_mayus(cls, v: str) -> str:
        return v.strip().upper()


class Negocio(BaseModel):
    nombre: str = Field(min_length=1, max_length=120)
    rubro: str = Field(default="", max_length=200)
    localidad: str = Field(default="", max_length=200)
    zona_entrega: str = Field(default="", max_length=200)
    clientes: str = Field(default="", max_length=400)
    horario: str = Field(default="", max_length=200)
    precios: str = Field(default="No se publican: todo se cotiza.", max_length=300)
    fuente: str = Field(default="", max_length=300)


STOP = set(
    """hola buenas buenos dias tardes noches gracias favor quiero quisiera queria necesito busco tienen tenes tiene hay venden vende
    precio precios cuanto cuesta sale valor stock consulta para por con sin del las los una uno unos unas este esta estos estas ese
    esa eso que como cual cuales donde cuando mas muy todo algo hacen pueden puede podes son ser the and""".split()
)


def normalizar(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def terminos(texto: str) -> list[str]:
    out: list[str] = []
    for w in re.findall(r"[a-z0-9]+", normalizar(texto)):
        if len(w) < 3 or w in STOP or w.isdigit():
            continue
        w = w[:-1] if len(w) > 4 and w.endswith("s") and not w[-2].isdigit() else w
        if w not in out:
            out.append(w)
    return out[:12]


@dataclass
class Catalogo:
    negocio: Negocio
    productos: list[Producto]

    def por_codigo(self, codigo: str) -> Producto | None:
        c = codigo.strip().upper()
        return next((p for p in self.productos if p.codigo == c), None)

    def sin_coincidencia(self, consulta: str) -> list[str]:
        """Palabras de la consulta que no aparecen en ningún producto (ej. "servilleta"): el modelo no debe forzar un parecido."""
        texto = " ".join(normalizar(f"{p.codigo} {p.nombre} {p.categoria} {p.ficha}") for p in self.productos)
        return [t for t in terminos(consulta) if t not in texto]

    def buscar(self, consulta: str, limite: int = 5) -> list[Producto]:
        """Puntaje: código exacto 10, palabra en el nombre 3, en la categoría 2, en la ficha 1."""
        exacto = [p for p in self.productos if p.codigo.lower() in normalizar(consulta).split()]
        terms = terminos(consulta)
        puntajes: list[tuple[int, int, Producto]] = []
        for i, p in enumerate(self.productos):
            nombre, cat, ficha = normalizar(p.nombre), normalizar(p.categoria), normalizar(p.ficha)
            score = 10 if p in exacto else 0
            for t in terms:
                score += 3 * (t in nombre) + 2 * (t in cat) + 1 * (t in ficha) + 10 * (t == p.codigo.lower())
            if score:
                puntajes.append((score, -i, p))
        puntajes.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [p for _, _, p in puntajes[:limite]]


def cargar(slug: str, data_dir: str) -> Catalogo:
    base = Path(data_dir) / slug
    if not base.is_dir():
        raise KeyError(f"negocio inexistente: {slug}")
    negocio = Negocio(**json.loads((base / "negocio.json").read_text(encoding="utf-8")))
    productos = [Producto(**p) for p in json.loads((base / "catalogo.json").read_text(encoding="utf-8"))]
    return Catalogo(negocio, productos)


def guardar(slug: str, data_dir: str, negocio: Negocio, productos: list[Producto]) -> None:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", slug):
        raise ValueError("slug inválido: minúsculas, números y guiones")
    base = Path(data_dir) / slug
    base.mkdir(parents=True, exist_ok=True)
    (base / "negocio.json").write_text(negocio.model_dump_json(indent=2), encoding="utf-8")
    (base / "catalogo.json").write_text(
        json.dumps([p.model_dump() for p in productos], ensure_ascii=False, indent=2), encoding="utf-8"
    )


def listar(data_dir: str) -> list[str]:
    d = Path(data_dir)
    return sorted(p.name for p in d.iterdir() if (p / "negocio.json").exists()) if d.exists() else []
