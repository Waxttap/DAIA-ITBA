"""Lectura del material que manda el cliente: planilla (xlsx/csv), PDF o texto, convertido a texto con filas numeradas.

El texto resultante es lo único que ve el modelo y también la "fuente de verdad" contra la que se valida que no inventó nada.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

MAX_BYTES = 5 * 1024 * 1024
MAX_FILAS = 400
MAX_CHARS = 40_000


@dataclass
class Fuente:
    archivo: str
    tipo: str  # planilla | pdf | texto
    texto: str
    hojas: dict[str, list[list[str]]] = field(default_factory=dict)  # solo planillas: filas por hoja
    recortada: bool = False


def _celda(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split())


def _render(hojas: dict[str, list[list[str]]]) -> tuple[str, bool]:
    lineas, n, recortada = [], 0, False
    for hoja, filas in hojas.items():
        lineas.append(f"## Hoja: {hoja}")
        for i, fila in enumerate(filas, 1):
            if not any(fila):
                continue
            n += 1
            if n > MAX_FILAS:
                recortada = True
                break
            while fila and not fila[-1]:
                fila = fila[:-1]
            lineas.append(f"fila {i}: " + " | ".join(fila))
    return "\n".join(lineas), recortada


def _xlsx(contenido: bytes) -> dict[str, list[list[str]]]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    hojas = {}
    for ws in wb.worksheets:
        filas = [[_celda(v) for v in fila] for fila in ws.iter_rows(max_row=MAX_FILAS + 20, values_only=True)]
        ancho = max((max((j + 1 for j, v in enumerate(f) if v), default=0) for f in filas), default=0)
        filas = [f[:ancho] for f in filas]
        if any(any(f) for f in filas):
            hojas[ws.title] = filas
    wb.close()
    return hojas


def _csv(contenido: bytes) -> dict[str, list[list[str]]]:
    texto = contenido.decode("utf-8-sig", errors="replace")
    try:
        dialecto = csv.Sniffer().sniff(texto[:4000], delimiters=",;\t|")
    except csv.Error:
        dialecto = csv.excel
    return {"csv": [[_celda(v) for v in fila] for fila in csv.reader(io.StringIO(texto), dialecto)][: MAX_FILAS + 20]}


def _pdf(contenido: bytes) -> str:
    from pypdf import PdfReader

    lector = PdfReader(io.BytesIO(contenido))
    paginas = [(p.extract_text() or "").strip() for p in lector.pages[:40]]
    return "\n\n".join(f"## Página {i}\n{t}" for i, t in enumerate(paginas, 1) if t)


def leer_fuente(archivo: str, contenido: bytes) -> Fuente:
    if len(contenido) > MAX_BYTES:
        raise ValueError("el archivo supera 5 MB")
    ext = archivo.lower().rsplit(".", 1)[-1] if "." in archivo else ""
    if ext in ("xlsx", "xlsm"):
        hojas = _xlsx(contenido)
        texto, recortada = _render(hojas)
        tipo = "planilla"
    elif ext in ("csv", "tsv"):
        hojas = _csv(contenido)
        texto, recortada = _render(hojas)
        tipo = "planilla"
    elif ext == "pdf":
        hojas, texto, recortada, tipo = {}, _pdf(contenido), False, "pdf"
        if not texto.strip():
            raise ValueError("el PDF no tiene texto (¿es una imagen escaneada?)")
    elif ext in ("txt", "md"):
        hojas, texto, recortada, tipo = {}, contenido.decode("utf-8", errors="replace"), False, "texto"
    else:
        raise ValueError("formato no soportado: usá xlsx, csv, pdf o txt")
    if len(texto) > MAX_CHARS:
        texto, recortada = texto[:MAX_CHARS], True
    return Fuente(archivo, tipo, texto, hojas, recortada)
