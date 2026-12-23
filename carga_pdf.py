"""
carga_pdf.py - Lee una orden de compra de SAP en PDF y la deja como líneas de carga masiva.

Del PDF salen: orden, fecha del documento, proveedor, empresa («Consigned To»), y por línea posición, material,
material antiguo, texto y cantidad. De «Comments» salen quién la solicitó, para quién (cliente) y el número de
solicitud. Si la suma de los importes de las líneas no cuadra con el total del documento, no se carga nada: es la
señal de que alguna línea se leyó mal o faltó.

Solo lee el archivo: no toca ningún Sheet ni importa de sheets_io. `pdfplumber` se importa al usarlo para que una
instalación incompleta no tumbe la sección.
"""

from __future__ import annotations

import io
import re
import unicodedata
from datetime import date
from difflib import SequenceMatcher

MAX_PAGINAS = 60

# (lo que aparece en el nombre legal, nombre limpio)
_PROVEEDORES = (
    ("internationaltruck", "International"), ("navistar", "International"), ("bomag", "Bomag"), ("hitachi", "Hitachi"),
    ("agco", "Agco"), ("valtra", "Agco"), ("agrator", "Agrator"), ("cummins", "Cummins"), ("yale", "Yale"),
    ("cascade", "Cascade"),
)

# Fronteras de columna de la tabla de SAP, en puntos desde la izquierda.
_X_MATERIAL, _X_ANTIGUO, _X_TEXTO, _X_CANTIDAD = 40, 90, 157, 352
# Final de un renglón de la tabla: cantidad, unidad, precio e importe. Se lee desde la derecha porque una
# descripción larga se mete en la columna de la cantidad.
_COLA = re.compile(r"(?<![^\s])([\d.,]+)\s+[A-Za-z]{1,5}\s+([\d.,]+)\s+([\d.,]+)\s*$")
_FIN_TABLA = ("___", "Total", "Commercial", "Authorized")


def _plano(t: str) -> str:
    """Minúsculas, sin acentos ni signos: para comparar nombres."""
    s = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s.lower())


def proveedor_limpio(nombre: str) -> str:
    """'INTERNATIONAL TRUCK & ENG.CORP.' -> 'International'. Un proveedor que no está en la lista queda como viene."""
    s = str(nombre or "").strip()
    p = _plano(s)
    for clave, limpio in _PROVEEDORES:
        if clave in p:
            return limpio
    return s


def _parecido(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _con_apellido_de_mas(parte: str, nombre: str) -> bool:
    """«Juan de Dios Apellido» es «Juan de Dios»: empieza con el nombre completo de la pestaña (dos palabras o más)."""
    a, b = ([_plano(x) for x in t.split()] for t in (parte, nombre))
    return len(b) >= 2 and a[:len(b)] == b


def responsable_de(solicitante: str, nombres: list):
    """Pestaña que corresponde a lo que dice «Solicitado por», o None. Tolera «Yokaira»/«Yokairis»,
    «Tejada»/«Tejeda» y un apellido de más. Con varios nombres, Yokairis va primero (regla de Dauris); si no, el
    primero que coincida."""
    partes = [p.strip() for p in re.split(r"\s*(?:/|,|&|\bY\b)\s*", str(solicitante or ""), flags=re.I) if p.strip()]
    halladas = []
    for parte in partes:
        p = _plano(parte)
        mejor = max(nombres, key=lambda n: _parecido(p, _plano(n)), default=None)
        if mejor is None or _parecido(p, _plano(mejor)) < 0.84:
            mejor = max((n for n in nombres if _con_apellido_de_mas(parte, n)), key=len, default=None)
        if mejor is not None:
            halladas.append(mejor)
    for n in halladas:
        if _plano(n).startswith("yokair"):
            return n
    return halladas[0] if halladas else None


def _numero(texto: str):
    """'1,972.80' y '2.290,92' -> float. El último punto o coma es el decimal (SAP imprime siempre dos)."""
    s = re.sub(r"[^0-9.,-]", "", str(texto or ""))
    if not s:
        return None
    corte = max(s.rfind("."), s.rfind(","))
    if corte >= 0:
        s = s[:corte].replace(".", "").replace(",", "") + "." + s[corte + 1:]
    try:
        return float(s)
    except ValueError:
        return None


def _fecha(texto: str):
    """Con puntos es día.mes.año; con barras, mes/día/año (así imprime SAP según el proveedor)."""
    m = re.match(r"(\d{1,2})([./])(\d{1,2})\2(\d{4})$", texto.strip())
    if not m:
        return None
    a, sep, b, anio = m.groups()
    dia, mes = (int(a), int(b)) if sep == "." else (int(b), int(a))
    try:
        return date(int(anio), mes, dia)
    except ValueError:
        return None


def _filas(pagina) -> list:
    """Los caracteres de la página agrupados por renglón: [(top, [chars de izquierda a derecha])]."""
    filas: list = []
    for c in sorted(pagina.chars, key=lambda c: (c["top"], c["x0"])):
        if filas and abs(c["top"] - filas[-1][0]) <= 3:
            filas[-1][1].append(c)
        else:
            filas.append((c["top"], [c]))
    return [(t, sorted(cs, key=lambda c: c["x0"])) for t, cs in filas]


def _trozo(chars: list, desde: float = 0, hasta: float = 10_000) -> str:
    """Texto entre dos fronteras, con los espacios que dejan los huecos."""
    s, fin = "", None
    for c in chars:
        if not desde <= c["x0"] < hasta:
            continue
        if fin is not None and c["x0"] - fin > 1.5:
            s += " "
        s += c["text"]
        fin = c["x1"]
    return re.sub(r"\s+", " ", s).strip()


def _con_huecos(chars: list) -> tuple:
    """(texto del renglón, índice del carácter de cada posición del texto), con un espacio donde hay hueco."""
    texto, indice, fin = "", [], None
    for n, c in enumerate(chars):
        if fin is not None and c["x0"] - fin > 1.5:
            texto += " "
            indice.append(n)
        texto += c["text"][:1]
        indice.append(n)
        fin = c["x1"]
    return texto, indice


def _lineas_de_la_tabla(paginas: list) -> list:
    """[{pos, mat, matant, texto, pedida, importe}] de todas las páginas."""
    lineas, actual = [], None
    for filas in paginas:
        dentro, ultimo = False, 0.0
        for top, chars in filas:
            todo = _trozo(chars)
            if re.match(r"Item\s+Material", todo):
                dentro, ultimo = True, top
                continue
            if not dentro:
                continue
            if todo.startswith(_FIN_TABLA):
                dentro, actual = False, None
                continue
            crudo, indice = _con_huecos(chars)
            cola = _COLA.search(crudo)
            pos = _trozo(chars, 0, _X_MATERIAL)
            if cola and pos.isdigit():
                antes = chars[:indice[cola.start(1)]]
                actual = {"pos": pos, "mat": _trozo(antes, _X_MATERIAL, _X_ANTIGUO),
                          "matant": _trozo(antes, _X_ANTIGUO, _X_TEXTO), "texto": _trozo(antes, _X_TEXTO),
                          "pedida": _numero(cola.group(1)), "importe": _numero(cola.group(3))}
                lineas.append(actual)
                ultimo = top
            elif actual is not None and top - ultimo <= 20:   # renglón que continúa la línea anterior
                actual["matant"] += _trozo(chars, _X_ANTIGUO, _X_TEXTO).replace(" ", "")
                resto = _trozo(chars, _X_TEXTO, _X_CANTIDAD)
                actual["texto"] = f"{actual['texto']} {resto}".strip()
                ultimo = top
    return lineas


def _entre(texto: str, inicio: str, fines: str) -> str:
    m = re.search(inicio + r"\s*(.+?)\s*(?=" + fines + r"|$)", texto, flags=re.I)
    return m.group(1).strip(" .,;-") if m else ""


def datos_del_comentario(comentario: str) -> dict:
    """{'solicitante', 'cliente', 'nosol'} de la caja «Comments». Lo que no esté, vacío."""
    c = re.sub(r"\s+", " ", comentario or "").strip()
    fines = r"SOLICITADO PARA|PROVEEDOR\s*:|SUPLIDOR|V[IÍ]A\s*:|PEDIDO\s*:|ORDEN\w*\s*:|\bSOL\."
    solicitante = _entre(c, r"SOLICITADO\s+POR\s*:?\s*(?:SRA?\b\.?)?", fines)
    cliente = _entre(c, r"SOLICITADO\s+PARA\s*:?", fines).rstrip(",")
    m = re.search(r"\b(?:PEDIDO|SOL\b)[^0-9A-Za-z]{0,6}(?:P\b[^0-9A-Za-z]{0,6})?(10\d{6})\b", c, flags=re.I)
    return {"solicitante": solicitante, "cliente": cliente, "nosol": m.group(1) if m else ""}


def _leer_paginas(contenido: bytes) -> list:
    try:
        import pdfplumber
    except ImportError as e:   # pragma: no cover - solo si el despliegue no instaló requirements.txt
        raise ValueError("Falta la librería de PDF en el servidor. Reinicia la app (Reboot) para que la instale.") from e
    try:
        with pdfplumber.open(io.BytesIO(contenido)) as pdf:
            if len(pdf.pages) > MAX_PAGINAS:
                raise ValueError(f"El PDF tiene más de {MAX_PAGINAS} páginas; no parece una sola orden.")
            return [_filas(p) for p in pdf.pages]
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"No se pudo abrir el PDF ({type(e).__name__}).") from e


def leer_oc(contenido: bytes) -> dict:
    """{'doc', 'fdoc', 'proveedor', 'consignado', 'solicitante', 'cliente', 'nosol', 'total', 'lineas': [...]}.
    Lanza ValueError si no es una orden de compra legible o si las líneas no suman el total."""
    paginas = _leer_paginas(contenido)
    renglones = [_trozo(cs) for filas in paginas for _, cs in filas]
    texto = "\n".join(renglones)
    if not texto.strip():
        raise ValueError("El PDF no trae texto (parece escaneado). Descarga la orden en PDF desde SAP.")
    doc = re.search(r"\bnumber\s*:\s*(\d{6,12})", texto)
    if "Purchase order" not in texto or not doc:
        raise ValueError("No parece una orden de compra de SAP (no encontré «Purchase order» y su número).")
    fecha = re.search(r"Document date\s*:\s*([\d./]+)", texto)
    consignado = re.search(r"Consigned To\s*:\s*(.+)", texto)

    proveedor, comentario, en_comentario = "", [], False
    primera = paginas[0]
    for i, (_, chars) in enumerate(primera):
        t = _trozo(chars)
        if not proveedor and t.startswith("Empresa") and i + 1 < len(primera):
            proveedor = _trozo(primera[i + 1][1], 0, 300)
        if en_comentario:
            if re.match(r"(The supplier|El proveedor|Item\s+Material)", t):
                en_comentario = False
            else:
                comentario.append(t)
        elif t == "Comments":
            en_comentario = True

    lineas = _lineas_de_la_tabla(paginas)
    if not lineas:
        raise ValueError("No encontré líneas en la tabla de la orden.")
    if len({ln["pos"] for ln in lineas}) != len(lineas):
        raise ValueError("Se leyó una posición repetida; la orden no se carga.")
    total = re.search(r"Total net value excl\.\s*tax\s*([\d.,]+)", texto)
    total = _numero(total.group(1)) if total else None
    if total is None:   # el importe puede quedar en el renglón siguiente al rótulo
        for i, r in enumerate(renglones):
            if r.startswith("Total net value"):
                total = next((_numero(x) for x in renglones[i + 1:i + 3] if _numero(x) is not None), None)
                break
    suma = round(sum(ln["importe"] or 0 for ln in lineas), 2)
    if total is None or abs(suma - total) > 0.05:
        raise ValueError(f"Las {len(lineas)} líneas leídas suman {suma:,.2f} y el total de la orden es "
                         + (f"{total:,.2f}" if total is not None else "desconocido") + ": no se carga para no "
                         "guardar datos incompletos.")
    return {"doc": doc.group(1), "fdoc": _fecha(fecha.group(1)) if fecha else None,
            "proveedor": proveedor_limpio(proveedor), "consignado": consignado.group(1).strip() if consignado else "",
            "total": total, "lineas": lineas, **datos_del_comentario(" ".join(comentario))}
