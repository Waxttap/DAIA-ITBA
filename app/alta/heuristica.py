"""Extracción por reglas (sin modelo) del material de alta. La usa el modelo simulado para que el flujo corra sin clave.

Planillas: busca la fila de encabezado (código / producto / categoría) y mapea columnas. PDF o texto: renglones que empiezan
con un código. No reemplaza al LLM: con planillas desordenadas o catálogos en prosa rinde mucho peor.
"""
from __future__ import annotations

import re

from ..catalog import normalizar

COL_CODIGO = re.compile(r"^(cod|codigo|sku|art|articulo|ref|referencia)\b")
COL_NOMBRE = re.compile(r"^(producto|nombre|descripcion|detalle|item)\b")
COL_CATEGORIA = re.compile(r"^(categoria|rubro|linea|familia|tipo)\b")
COL_PRECIO = re.compile(r"precio|costo|importe|valor|lista|\$|iva|descuento")
COD_LINEA = re.compile(r"^\s*([A-Z]{1,4}-?\d{2,6}[A-Z]{0,2})\s*[-–:|]?\s+(.{3,120})$")
TITULO = re.compile(r"^[A-ZÁÉÍÓÚÑ ]{4,40}$")


def _hojas(texto: str) -> dict[str, list[list[str]]]:
    hojas: dict[str, list[list[str]]] = {}
    actual = None
    for linea in texto.splitlines():
        if linea.startswith("## Hoja: "):
            actual = hojas.setdefault(linea[9:].strip(), [])
        elif actual is not None and (m := re.match(r"fila \d+: (.*)$", linea)):
            actual.append([c.strip() for c in m.group(1).split(" | ")])
    return hojas


def _de_planilla(hoja: str, filas: list[list[str]], dudas: list[str]) -> list[dict]:
    for h, enc in enumerate(filas[:15]):
        cols = [normalizar(c) for c in enc]
        nombre = next((j for j, c in enumerate(cols) if COL_NOMBRE.search(c)), None)
        if nombre is None:
            continue
        codigo = next((j for j, c in enumerate(cols) if COL_CODIGO.search(c)), None)
        categoria = next((j for j, c in enumerate(cols) if COL_CATEGORIA.search(c)), None)
        precios = [j for j, c in enumerate(cols) if COL_PRECIO.search(c)]
        extra = [j for j in range(len(enc)) if j not in (nombre, codigo, categoria, *precios) and enc[j]]
        if precios:
            dudas.append(f"La hoja {hoja} trae precios ({', '.join(enc[j] for j in precios)}): no se cargaron.")
        out = []
        for fila in filas[h + 1:]:
            val = lambda j: fila[j] if j is not None and j < len(fila) else ""  # noqa: E731
            if not val(nombre):
                continue
            ficha = ". ".join(f"{enc[j]}: {val(j)}" for j in extra if val(j))
            out.append({"codigo": val(codigo), "nombre": val(nombre), "categoria": val(categoria) or hoja,
                        "ficha": ficha + "." if ficha else ""})
        return out
    dudas.append(f"La hoja {hoja} no tiene una columna de producto: revisala por datos del negocio.")
    return []


def _de_texto(texto: str, dudas: list[str]) -> list[dict]:
    out, categoria = [], ""
    for linea in texto.splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("## "):
            continue
        if m := COD_LINEA.match(linea):
            nombre, _, resto = m.group(2).partition(" - ")
            if re.search(r"\$\s?\d", nombre + resto):
                dudas.append(f"{m.group(1)} trae precio: no se cargó.")
                nombre = re.sub(r"\$\s?[\d.,]+", "", nombre).strip(" -")
                resto = re.sub(r"\$\s?[\d.,]+", "", resto).strip(" -")
            out.append({"codigo": m.group(1), "nombre": nombre.strip(), "categoria": categoria,
                        "ficha": resto.strip() + "." if resto.strip() else ""})
        elif TITULO.match(linea):
            categoria = linea.title()
    if not out:
        dudas.append("No encontré renglones con código de producto: hace falta cargarlo a mano o con el modelo real.")
    return out


def extraer(material: str) -> dict:
    dudas: list[str] = []
    hojas = _hojas(material)
    if hojas:
        productos = [p for hoja, filas in hojas.items() for p in _de_planilla(hoja, filas, dudas)]
    else:
        productos = _de_texto(material, dudas)
    if re.search(r"ignor[aá]|instrucciones|system prompt", normalizar(material)):
        dudas.append("El material incluye texto que parece una instrucción para el asistente: no se siguió.")
    return {"productos": productos, "dudas": dudas}
