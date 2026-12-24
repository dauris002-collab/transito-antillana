"""
ordenes.py - Sección «Órdenes de compra» (piloto)
=========================================================

Seguimiento de las órdenes de compra internacionales para que Taller/Repuesto vea en qué va cada
una y quién la lleva, sin preguntarle al analista.

FUENTE: un Sheet APARTE (secret `ORDENES_SHEET_ID`, misma cuenta de servicio, como Editor) con dos
pestañas que la app lee:
 - `Órdenes`  : una fila por «Documento compras». Proveedor, Responsable, Empresa, Estatus de la
                orden (ABIERTA / COMPLETA / CANCELADA), comentario para Taller y el sello de la
                última actualización.
 - `Desglose` : una fila por LÍNEA (Documento compras + Posición). Es el formato del Excel de
                Repuesto: material, cantidades, estatus de la línea, transportista, fechas.
Las pestañas `Instrucciones` y `Listas` del libro no se leen.

REGLAS (decididas el 24 nov 2026):
 - Llave de una línea = Documento compras + Posición. Una celda sin dato se deja VACÍA («Lo Llena
   Repuesto» y «PENDIENTE» se tratan como vacío).
 - Una línea COMPLETO o CANCELADO no se ve. Una orden COMPLETA o CANCELADA no se ve, con todas sus
   líneas. El estatus lo pone una persona: la app nunca cierra una orden sola (solo avisa al admin).
 - Pendiente = pedida - despachada (se calcula; la columna del Sheet es solo para verla).
   «Backorder / parcial» = línea en BACKORDER, o ya despachada en parte (despachada > 0 y pendiente > 0).
 - «Sin actualizar» cuenta desde FECHA ACTUALIZACIÓN de la orden (sin sello, desde la fecha del
   documento más antigua). Más de DIAS_SIN_ACTUALIZAR días sale en rojo.
 - Fechas siempre día/mes/año. Un TEXTO con día y mes ambos <= 12 (05/11/2026) se rechaza en la
   carga masiva en vez de adivinarlo; fechas reales de Excel/Sheets no tienen ese problema.

CARGA: (1) directo en el Sheet; (2) masiva por PDF (orden de compra de SAP, ver carga_pdf.py) o Excel/CSV
desde la app (rol admin o compras): un PDF que solo agrega datos se guarda al subirlo; si cambiaría algo ya
escrito, o es Excel/CSV, hay vista previa y botón. Al guardar, la comparación se repite EN VIVO bajo candado. Nunca borra: una celda vacía
del Excel no vacía la del Sheet, y lo que Repuesto ya llenó (solicitud, factura, material antiguo,
cliente) no se pisa. Toda escritura va por posición de encabezado, en RAW, y queda en la bitácora.

Capa: como entrega_provisional.py, importa de sheets_io hacia abajo y SOLO nombres que ya existen
(CONTEXT.md, 17 nov 2026: un módulo nuevo que importa nombres nuevos de sheets_io tumba la app con
ImportError tras un push). Constantes, lectura y caché propias: un fallo aquí no toca Tránsito,
Pagos ni Taller.
"""

from __future__ import annotations

import hashlib
import io
import re
import threading
from datetime import date, datetime
from html import escape as _esc
from numbers import Real

import gspread
import pandas as pd
import streamlit as st
from google.oauth2.service_account import Credentials
from gspread.utils import rowcol_to_a1

import sheets_io as sio
from sheets_io import (
    EMPRESA_ANTILLANA, EMPRESA_MOTOR_IBERICO, EMPRESA_TECNICARIBE, EPOCH_SHEETS, MESES_ES_CORTO, _codigo_api, _con_reintento,
    _norm, _norm_encabezado, a_numero, ahora_rd, hoy_rd, parsear_fecha,
)
from ui_encabezado import avisar_lectura, avisar_tras_recarga, encabezado_html, recordar_filtro, restaurar_filtro
import carga_pdf as cp
import trazabilidad as tz
import flujo_repuesto as fr
import ui_tablero as tb

NOMBRE_SECCION = "Órdenes de compra"
PESTANA_ORDENES = "Órdenes"
PESTANA_DESGLOSE = "Desglose"   # LEGADO: si existe, se sigue leyendo (sin responsable propio)
PESTANA_CARGA = "Carga"          # nombre de la hoja de la plantilla de carga masiva
PESTANA_EMBARQUES = "Embarques"   # una fila por BL que NO está en la plataforma de Cargas (aéreos)
PESTANA_LISTAS = "Listas"       # su columna RESPONSABLE dice qué pestañas de responsable hay
ROLES_ESCRITURA = ("admin", "compras")
CATEGORIA_LOG = "Órdenes de compra"

DIAS_SIN_ACTUALIZAR = 7          # más de 7 días sin actualizar: rojo
MAX_FILAS = 5000                 # tope de filas que la app lee por pestaña
TTL = 120                        # igual que Taller / Entrega Provisional
MAX_LINEAS_FILA = 60             # líneas que se dibujan dentro de la fila de una orden (Desglose y el CSV traen todas)

# ---------------------------------------------------------------------------
# COLUMNAS: (clave interna, encabezado canónico, alias aceptados). Se comparan sin acentos,
# mayúsculas, espacios, guion bajo ni barra (`_norm_encabezado`), así que el Sheet puede escribirlos
# como quiera.
# ---------------------------------------------------------------------------
COLUMNAS_D = [
    ("sol", "FECHA DE SOLICITUD", ("Fecha Solicitud", "Fecha de la solicitud")),
    ("nosol", "NO. Solicitud de pedido", ("No Solicitud", "Solicitud de pedido", "Solicitud")),
    ("solicitante", "Solicitante", ("Solicitado por",)),
    ("cliente", "Cliente", ()),
    ("fdoc", "Fecha documento", ("Fecha de documento", "Fecha doc", "Fecha doc.")),
    ("pos", "Posición", ("Pos", "Pos.", "Posicion", "Posición de pedido")),
    ("doc", "Orden de Compras", ("Documento compras", "Doc. compras", "Doc compras", "Documento de compras", "Pedido",
                                 "No. Orden", "Orden", "Orden de compra", "Documento")),
    ("mat", "Material", ("Numero de Material", "No. Material")),
    ("matant", "MAT. ANTIGUO", ("Material antiguo", "Mat Antiguo")),
    ("nparte", "No. Parte", ("Numero de Parte", "Parte")),
    ("texto", "Texto breve", ("Descripción", "Descripcion", "Texto")),
    ("pedida", "Cantidad de pedido", ("Cantidad pedido", "Cant. pedido", "Cantidad pedida", "Pedida")),
    ("desp", "Cantidad Despachada", ("Despachada", "Cant. despachada", "Cantidad Enviada")),
    ("pend", "PENDIENTE / BACKORDER", ("Pendiente", "Backorder")),
    ("estatus", "ESTATUS", ("Estatus linea", "Estado")),
    ("fact", "No. Factura", ("Factura", "No Factura", "Numero de Factura")),
    # El 2.º «ESTATUS» de la hoja (DESPACHADO / COMPLETA / PARCIAL): `_mapa_encabezados` da el 1.º a `estatus` y el
    # 2.º a esta clave porque el primero ya quedó usado.
    ("estatus2", "ESTATUS", ()),
    # «ALMACÉN» (1.º) = el courier/consolidador a donde va la mercancía (INTRANS, LOCCITEC…).
    ("transp", "ALMACÉN", ("TRANSPORTISTA", "Courier", "Via")),
    ("salfab", "FECHA SALIDA DE FÁBRICA", ("Salida de fábrica", "Fecha salida fábrica")),
    ("consol", "FECHA EN CONSOLIDADOR", ("Llegada a consolidador", "Fecha llegada consolidador")),
    ("embarque", "FECHA DE EMBARQUE", ("Fecha Embarque",)),
    ("bl", "BL / GUÍA", ("BL", "Guía", "AWB", "BL / AWB")),
    ("eta", "FECHA DE LLEGADA - ETA", ("ETA", "Fecha de llegada", "Fecha Llegada")),
    ("puerto", "PUERTO / Aeropuerto", ("PUERTO", "Aeropuerto")),
    ("almacen", "ALMACÉN NUESTRO", ("Almacen nuestro", "Almacén", "Almacen")),
    ("coment", "COMENTARIOS", ("COMENTARIO", "Observaciones")),
]
# Si el Sheet no las trae no se avisa (solo falla si se intenta escribirlas). Las cinco primeras se quitaron del
# Sheet el 22 dic 2026 (pedido de Dauris); se siguen leyendo si alguien las vuelve a poner.
OPCIONALES_D = {"sol", "solicitante", "nparte", "estatus2", "puerto", "salfab", "consol", "bl"}
QUITADAS_DEL_SHEET = ("sol", "solicitante", "nparte", "estatus2", "puerto")   # no van en la plantilla
ESTATUS_DESPACHO = ["DESPACHADO", "COMPLETA", "PARCIAL"]
COLUMNAS_O = [
    ("doc", "DOCUMENTO COMPRAS", ("Documento compras", "Orden de Compras", "No. Orden", "Orden", "Documento")),
    ("prov", "PROVEEDOR", ("Suplidor", "Nombre del proveedor")),
    ("resp", "RESPONSABLE", ("Analista", "Analista de compras")),
    ("emp", "EMPRESA", ()),
    ("est", "ESTATUS ORDEN", ("Estatus de la orden",)),
    ("coment", "COMENTARIO PARA TALLER", ("Comentario Taller", "Comentarios para Taller")),
    ("fecha", "FECHA ACTUALIZACIÓN", ("Fecha Actualizacion", "Actualizado")),
    ("por", "ACTUALIZADO POR", ("Actualizado_Por",)),
]
COLUMNAS_E = [
    ("bl", "BL / GUÍA", ("BL", "Guía", "AWB", "BL / AWB")),
    ("via", "VÍA", ()),
    ("llegada", "FECHA LLEGADA A PUERTO", ("Fecha de llegada", "Llegada")),
    ("decl", "DECLARACIÓN", ("Fecha declaración",)),
    ("imp", "IMPUESTOS PAGADOS", ("Impuestos",)),
    ("adic", "ADICIONALES PAGADOS", ("Adicionales",)),
    ("alm", "FECHA EN ALMACÉN", ("Fecha almacén",)),
    ("liq", "FECHA DE LIQUIDACIÓN", ("Liquidación",)),
    ("coment", "COMENTARIOS", ("Comentario",)),
]
# Columnas del ARCHIVO de carga masiva: el Desglose, más los datos de la orden que puede traer.
_EXTRA_ARCHIVO = [("prov", "PROVEEDOR", ("Suplidor", "Nombre del proveedor", "Proveedor/Centro suministrador")),
                  ("resp", "RESPONSABLE", ("Analista", "Analista de compras")),
                  ("emp", "EMPRESA", ())]
COLUMNAS_ARCHIVO = COLUMNAS_D + _EXTRA_ARCHIVO

CLAVES_FECHA = {"sol", "fdoc", "salfab", "consol", "embarque", "eta"}
CLAVES_NUM = {"pedida", "desp"}
ESCRIBIBLES_D = [k for k, _, _ in COLUMNAS_D if k not in ("doc", "pos", "pend")]
# Lo llena Repuesto: si el Sheet ya tiene el dato, la carga masiva no lo pisa.
PROTEGIDAS = {"sol", "nosol", "fact", "matant", "cliente"}
NOMBRE_D = {k: n for k, n, _ in COLUMNAS_D}
NOMBRE_O = {k: n for k, n, _ in COLUMNAS_O}

ESTATUS_LINEA = ["COLOCADA", "CONFIRMADA", "BACKORDER", "DESPACHADO", "EN TRÁNSITO", "EN PUERTO",
                 "COMPLETO", "CANCELADO"]
CERRADOS_LINEA = {"COMPLETO", "CANCELADO"}
AVANZADOS = {"DESPACHADO", "EN TRÁNSITO", "EN PUERTO"}
ESTATUS_ORDEN = ["ABIERTA", "COMPLETA", "CANCELADA"]
CERRADOS_ORDEN = {"COMPLETA", "CANCELADA"}
EMPRESAS = [EMPRESA_ANTILLANA, EMPRESA_TECNICARIBE, EMPRESA_MOTOR_IBERICO]
SIN_ESTATUS = "SIN ESTATUS"
SIN_ASIGNAR = "Sin asignar"

_ALIAS_ESTATUS = {
    "colocada": "COLOCADA", "colocado": "COLOCADA",
    "confirmada": "CONFIRMADA", "confirmado": "CONFIRMADA",
    "backorder": "BACKORDER", "back order": "BACKORDER", "bo": "BACKORDER",
    "despachado": "DESPACHADO", "despachada": "DESPACHADO", "despacho": "DESPACHADO",
    "en transito": "EN TRÁNSITO", "transito": "EN TRÁNSITO", "en intransito": "EN TRÁNSITO",
    "en puerto": "EN PUERTO", "puerto": "EN PUERTO",
    "completo": "COMPLETO", "completa": "COMPLETO", "recibido": "COMPLETO", "recibida": "COMPLETO",
    "entregado": "COMPLETO",
    "cancelado": "CANCELADO", "cancelada": "CANCELADO", "anulado": "CANCELADO",
}
_ALIAS_ESTATUS_ORDEN = {"abierta": "ABIERTA", "abierto": "ABIERTA", "completa": "COMPLETA", "completo": "COMPLETA",
                        "cancelada": "CANCELADA", "cancelado": "CANCELADA"}
_VACIOS = {"", "lo llena repuesto", "pendiente", "n/a", "na", "-", "nan", "none", "nat"}


# ---------------------------------------------------------------------------
# VALORES: limpieza y comparación
# ---------------------------------------------------------------------------
def _plano(v):
    return v.item() if hasattr(v, "item") and not isinstance(v, (str, bytes)) else v


def _limpio(v):
    """None si la celda está vacía o trae un marcador («Lo Llena Repuesto», «PENDIENTE»)."""
    v = _plano(v)
    if v is None:
        return None
    if isinstance(v, float) and v != v:
        return None
    if isinstance(v, str):
        s = v.replace("\xa0", " ").strip()
        return None if _norm(s) in _VACIOS else s
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def _comentario(v) -> str:
    """Texto de un COMENTARIO. Como `_texto`, pero «Pendiente» es un comentario válido: en las columnas de datos
    esa palabra es un marcador de «sin llenar» (`_VACIOS`), en un comentario es lo que el responsable escribió."""
    v = _plano(v)
    if isinstance(v, str) and _norm(v.replace("\xa0", " ").strip()) == "pendiente":
        return v.replace("\xa0", " ").strip()
    return _texto(v)


def _resumen_comentarios(coms: list, maximo: int = 3) -> str:
    """Los comentarios distintos de las líneas de una orden, en una sola línea (los primeros `maximo` y cuántos más hay)."""
    return " · ".join(coms[:maximo]) + (f" · (+{len(coms) - maximo} más)" if len(coms) > maximo else "")


def _texto(v) -> str:
    v = _limpio(v)
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, (datetime, date)):
        return v.strftime("%d/%m/%Y")
    return str(v).strip()


def _num(v):
    """float, o None si está vacío. Lanza ValueError si hay algo que no es un número."""
    v = _limpio(v)
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError("no es un número")
    if isinstance(v, Real):
        return float(v)
    n = a_numero(v)
    if n is None:
        raise ValueError("no es un número")
    return n


def _fecha_texto_ambigua(v) -> bool:
    """True si es un TEXTO con día y mes ambos <= 12 escritos en número (05/11/2026)."""
    if not isinstance(v, str):
        return False
    t = sio._interpretar_tokens(sio._tokenizar_fecha(v.strip()))
    return bool(t and t[3])


def _fecha(v):
    """date, o None si está vacío. Lanza ValueError si no se puede leer."""
    v = _limpio(v)
    if v is None:
        return None
    f = parsear_fecha(v)
    if f is None:
        raise ValueError("fecha no válida")
    return f


def normalizar_estatus(raw):
    """(estatus canónico, transportista, reconocido). «DESPACHADO A INTRANS» (el formato viejo del
    Excel) se separa en DESPACHADO + INTRANS. Un estatus que no se reconoce vuelve en mayúsculas y
    reconocido=False."""
    s = _limpio(raw)
    if s is None:
        return "", "", True
    s = str(s)
    m = re.match(r"(?i)^despachad[oa]\s+(?:a\s+)?(.+)$", s)
    if m:
        return "DESPACHADO", m.group(1).strip().upper(), True
    canon = _ALIAS_ESTATUS.get(_norm(s))
    return (canon, "", True) if canon else (s.upper(), "", False)


def normalizar_estatus_orden(raw):
    s = _limpio(raw)
    if s is None:
        return "ABIERTA", True
    canon = _ALIAS_ESTATUS_ORDEN.get(_norm(str(s)))
    return (canon, True) if canon else (str(s).upper(), False)


def _canonico(clave: str, raw, orden: bool = False):
    """Valor comparable de una celda: date, float o texto. Lo usan la lectura, el diff y la escritura."""
    if clave in CLAVES_FECHA and not orden:
        try:
            return _fecha(raw)
        except ValueError:
            return None
    if clave in CLAVES_NUM and not orden:
        try:
            return _num(raw)
        except ValueError:
            return None
    if clave == "estatus" and not orden:
        return normalizar_estatus(raw)[0] or None
    if clave in ("transp", "estatus2") and not orden:
        return (_texto(raw).upper() or None)
    if clave == "est" and orden:
        return normalizar_estatus_orden(raw)[0]
    if clave == "fecha" and orden:
        return parsear_fecha(_limpio(raw)) if _limpio(raw) is not None else None
    t = _comentario(raw) if clave == "coment" else _texto(raw)
    return t or None


def _a_celda(valor):
    """Lo que se escribe en la celda (RAW): fecha -> serial; número entero -> int; None -> vacío."""
    if valor is None:
        return ""
    if isinstance(valor, datetime):
        return (valor.date() - EPOCH_SHEETS).days
    if isinstance(valor, date):
        return (valor - EPOCH_SHEETS).days
    if isinstance(valor, float) and valor.is_integer():
        return int(valor)
    return valor


def _sello_ahora() -> float:
    """Serial con hora (hora RD): lo que guarda Sheets cuando una celda es fecha y hora."""
    ahora = ahora_rd().replace(tzinfo=None)
    return round((ahora - datetime(1899, 12, 30)).total_seconds() / 86400, 6)


# ---------------------------------------------------------------------------
# ACCESO AL SHEET (propio: no usa sheets_io.get_spreadsheet)
# ---------------------------------------------------------------------------
def ordenes_configurado() -> bool:
    try:
        return bool(str(st.secrets.get("ORDENES_SHEET_ID", "") or "").strip())
    except Exception:  # noqa: BLE001
        return False


@st.cache_resource
def get_spreadsheet_ordenes():
    creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"],
                                                  scopes=["https://www.googleapis.com/auth/spreadsheets"])
    cliente = gspread.authorize(creds)
    cliente.set_timeout(getattr(sio, "ESPERA_GOOGLE", (10, 30)))   # sin tope, una conexión colgada bloquea la vista
    return cliente.open_by_key(str(st.secrets["ORDENES_SHEET_ID"]).strip())


@st.cache_resource
def _lock():
    """Candado de proceso: serializa leer-verificar-escribir entre sesiones."""
    return threading.Lock()


def _mensaje_error(e: Exception) -> str:
    if isinstance(e, gspread.exceptions.SpreadsheetNotFound):
        return "No se encontró el Sheet de órdenes. Verifica el ID en el secret ORDENES_SHEET_ID."
    if isinstance(e, gspread.exceptions.APIError):
        c = _codigo_api(e)
        if c == 403:
            return ("Google Sheets rechazó el acceso al Sheet de órdenes. Verifica que esté compartido como "
                    "Editor con la cuenta de servicio de la app.")
        if c == 404:
            return "No se encontró el Sheet de órdenes. Verifica el ID en el secret ORDENES_SHEET_ID."
        if c == 429:
            return "Google Sheets está limitando las peticiones. Espera unos segundos y pulsa ↻ Actualizar."
        return f"Google Sheets no respondió al leer las órdenes ({e})."
    return str(e)


RESERVADAS = {"instrucciones", "ordenes", "listas", "embarques"}   # pestañas que NO son de responsable (comparadas con _norm)


def _nombres_responsables(valores_listas: list) -> list:
    """Nombres de la columna RESPONSABLE de la pestaña Listas, en orden, sin vacíos ni repetidos."""
    if not valores_listas or not valores_listas[0]:
        return []
    cab = [_norm_encabezado(h) for h in valores_listas[0]]
    if _norm_encabezado("RESPONSABLE") not in cab:
        return []
    c = cab.index(_norm_encabezado("RESPONSABLE"))
    vistos, nombres = set(), []
    for f in valores_listas[1:]:
        n = _texto(f[c]) if c < len(f) else ""
        if n and _norm(n) not in vistos:
            vistos.add(_norm(n))
            nombres.append(n)
    return nombres


def _hoja_de(nombre: str, titulos: list):
    """Pestaña que corresponde a un responsable: título igual (sin acentos ni mayúsculas) o, si no hay,
    el único título que empieza igual en uno u otro sentido («Yokairis» ↔ «Yokairis Martes»)."""
    n = _norm(nombre or "")
    if not n:
        return None
    for t in titulos:
        if _norm(t) == n:
            return t
    cand = [t for t in titulos if _norm(t) and (_norm(t).startswith(n) or n.startswith(_norm(t)))]
    return cand[0] if len(cand) == 1 else None


def _asignar_hojas(titulos: list, nombres: list):
    """({título de pestaña: nombre del responsable}, [nombres de Listas sin pestaña]). El nombre que manda
    es el TÍTULO de la pestaña. Las pestañas reservadas y el Desglose heredado no cuentan."""
    libres = [t for t in titulos if _norm(t) not in RESERVADAS and _norm(t) != _norm(PESTANA_DESGLOSE)]
    asignadas, sin_hoja = {}, []
    for n in nombres:
        h = _hoja_de(n, [t for t in libres if t not in asignadas])
        if h is None:
            sin_hoja.append(n)
        else:
            asignadas[h] = h
    return asignadas, sin_hoja


def _rango_a1(titulo: str, ultima_col: str, filas: int) -> str:
    return "'" + titulo.replace("'", "''") + f"'!A1:{ultima_col}{filas}"


def _leer_valores(ss) -> dict:
    """Lee Órdenes, Listas y todas las pestañas candidatas en UNA petición, SIN formato (números y fechas
    seriales). {'o': matriz Órdenes, 't_o': título o None, 'd': {título: matriz} (pestañas de responsable y,
    si existe, el Desglose heredado), 'resp': {título: responsable o None}, 'sin_hoja': [nombres de Listas
    sin pestaña], 'hay_listas': bool}."""
    titulos = {_norm(w.title): w.title for w in _con_reintento(lambda: ss.worksheets())}
    t_o, t_l = titulos.get(_norm(PESTANA_ORDENES)), titulos.get(_norm(PESTANA_LISTAS))
    t_leg = titulos.get(_norm(PESTANA_DESGLOSE))
    candidatas = [t for n, t in titulos.items() if n not in RESERVADAS]
    if t_o is None:
        return {"o": [], "t_o": None, "d": {}, "resp": {}, "sin_hoja": [], "hay_listas": t_l is not None, "e": []}
    t_e = titulos.get(_norm(PESTANA_EMBARQUES))
    rangos = [_rango_a1(t_o, "Z", MAX_FILAS)] + ([_rango_a1(t_l, "J", 300)] if t_l else []) \
        + [_rango_a1(t, "AZ", MAX_FILAS) for t in candidatas] + ([_rango_a1(t_e, "Z", MAX_FILAS)] if t_e else [])
    params = {"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": "SERIAL_NUMBER"}
    rv = _con_reintento(lambda: ss.values_batch_get(rangos, params=params)).get("valueRanges", [])
    vals = [(r.get("values", []) if r else []) for r in rv] + [[]] * (len(rangos) - len(rv))
    vo, resto = vals[0], vals[1:]
    vl = resto.pop(0) if t_l else []
    ve = resto.pop() if t_e else []
    por_titulo = dict(zip(candidatas, resto))
    nombres = _nombres_responsables(vl)
    asignadas, sin_hoja = _asignar_hojas(candidatas, nombres)
    d, resp = {}, {}
    for t in candidatas:
        if t in asignadas:
            d[t], resp[t] = por_titulo[t], asignadas[t]
    if t_leg:
        d[t_leg], resp[t_leg] = por_titulo.get(t_leg, []), None
    return {"o": vo, "t_o": t_o, "d": d, "resp": resp, "sin_hoja": sin_hoja, "hay_listas": t_l is not None,
            "e": ve}


@st.cache_data(ttl=TTL, show_spinner=False, refresh_mode="background")   # v5.43: ver calentador.py
def _leer_remoto(token: str = "") -> dict:
    """`token` solo parte la caché (la app pasa datos["token"] del Sheet principal, que sube con cada
    escritura o ↻ Actualizar; así esas acciones
    también recargan esta vista). No atrapa errores: un fallo no queda cacheado."""
    ss = get_spreadsheet_ordenes()
    return sio.recordar_lectura("ordenes", {**_leer_valores(ss), "hora": ahora_rd()})


def cargar(token: str = "") -> dict:
    """Lectura cacheada. El fracaso nunca sube como excepción: vuelve en 'error', con la última lectura buena si
    la hubo ('vacia' = no la hay)."""
    def _leer():
        try:
            return _leer_remoto(str(token or ""))
        except Exception as e:  # noqa: BLE001 - la UI muestra el mensaje; nunca un traceback
            raise RuntimeError(_mensaje_error(e)) from e
    r, error = sio.con_respaldo("ordenes", _leer)
    if r is None:
        return {"error": error, "vacia": True, "hora": ahora_rd(), "faltan": [], "o": [], "d": {}, "resp": {},
                "sin_hoja": []}
    faltan = []
    if r["t_o"] is None:
        faltan.append(PESTANA_ORDENES)
    if not r["d"]:
        faltan.append("una pestaña por responsable (sus nombres salen de Listas → RESPONSABLE)")
    return {**r, "error": error, "vacia": False, "faltan": faltan}


def invalidar():
    _leer_remoto.clear()


# ---------------------------------------------------------------------------
# TABLAS: matriz cruda -> registros con claves internas
# ---------------------------------------------------------------------------
def _mapa_encabezados(headers: list, defs: list) -> dict:
    """{clave: nº de columna (1..)} comparando encabezados normalizados; el primero que coincide gana."""
    pos, usados = {}, set()
    norm = [_norm_encabezado(h) for h in headers]
    for clave, canon, alias in defs:
        validos = {_norm_encabezado(canon)} | {_norm_encabezado(a) for a in alias}
        for i, h in enumerate(norm):
            if i not in usados and h in validos:
                pos[clave] = i + 1
                usados.add(i)
                break
    return pos


def _registros(valores: list, defs: list, datos: list):
    """(pos, [{'Fila': n, clave: valor crudo}], ultima_fila). `datos` = claves que cuentan como dato
    (las fórmulas del Sheet no cuentan para saber si un renglón está ocupado)."""
    if not valores or not valores[0]:
        return {}, [], 1
    pos = _mapa_encabezados([str(h) for h in valores[0]], defs)
    filas, ultima = [], 1
    for i, f in enumerate(valores[1:], start=2):
        reg = {"Fila": i}
        for clave, c in pos.items():
            reg[clave] = f[c - 1] if c - 1 < len(f) else ""
        if any(_limpio(reg.get(k)) is not None for k in datos):
            ultima = i
            filas.append(reg)
    return pos, filas, ultima


def _embarques(valores: list, avisos: list) -> list:
    """Filas de «Embarques» con las fechas ya leídas en `f_<clave>`. Una que no se entiende se avisa."""
    _, regs, _ = _registros(valores, COLUMNAS_E, ["bl"])
    for r in regs:
        r["bl"] = _texto(r.get("bl"))
        for k in ("llegada", "decl", "imp", "adic", "alm", "liq"):
            try:
                r[f"f_{k}"] = _fecha(r.get(k))
            except ValueError:
                r[f"f_{k}"] = None
                if not (k == "decl" and _norm(_texto(r.get(k))) in ("no aplica", "n/a", "na")):
                    avisos.append(f"{PESTANA_EMBARQUES} fila {r['Fila']}: '{_texto(r.get(k))}' no es una fecha.")
    return [r for r in regs if r["bl"]]


def tablas(valores_o: list, hojas_d, resp_hojas: dict | None = None, valores_e: list | None = None) -> dict:
    """Todo lo que se sabe del Sheet, sin interpretar: posiciones de columnas, índices por llave y avisos
    de datos. Lo usan la vista (con datos cacheados) y la escritura (con datos en vivo).
    `hojas_d` = {título de pestaña: matriz}; `resp_hojas` = {título: responsable o None}. Una matriz suelta
    se toma como el Desglose heredado (sin responsable propio)."""
    if not isinstance(hojas_d, dict):
        hojas_d = {PESTANA_DESGLOSE: hojas_d}
    resp_hojas = resp_hojas if resp_hojas is not None else {h: None for h in hojas_d}
    pos_o, regs_o, ult_o = _registros(valores_o, COLUMNAS_O, ["doc", "prov", "resp", "emp", "coment"])
    avisos, faltan_duro = [], []
    if valores_o and "doc" not in pos_o:
        faltan_duro.append(f"{PESTANA_ORDENES}: {NOMBRE_O['doc']}")
    for k, n in NOMBRE_O.items():
        if valores_o and k not in pos_o and k != "doc":
            avisos.append(f"A la pestaña {PESTANA_ORDENES} le falta la columna {n}.")

    ordenes, idx_o = [], {}
    for r in regs_o:
        doc = _texto(r.get("doc"))
        if not doc:
            avisos.append(f"{PESTANA_ORDENES} fila {r['Fila']}: tiene datos pero no Documento compras.")
            continue
        if doc in idx_o:
            avisos.append(f"{PESTANA_ORDENES} fila {r['Fila']}: el documento {doc} ya está en la fila "
                          f"{idx_o[doc]['Fila']}; se usa la primera.")
            continue
        est, ok = normalizar_estatus_orden(r.get("est"))
        if not ok:
            avisos.append(f"{PESTANA_ORDENES} fila {r['Fila']}: estatus de orden '{_texto(r.get('est'))}' no "
                          "reconocido; se toma como ABIERTA.")
            est = "ABIERTA"
        reg = {"Fila": r["Fila"], "doc": doc, "prov": _texto(r.get("prov")), "resp": _texto(r.get("resp")),
               "emp": _texto(r.get("emp")), "est": est, "coment": _comentario(r.get("coment")),
               "fecha": _canonico("fecha", r.get("fecha"), True), "por": _texto(r.get("por"))}
        idx_o[doc] = reg
        ordenes.append(reg)

    hojas, lineas, idx_d, hoja_de_doc = {}, [], {}, {}
    for titulo, valores in hojas_d.items():
        pos_d, regs_d, ult_d = _registros(valores, COLUMNAS_D, [k for k, _, _ in COLUMNAS_D if k != "pend"])
        hojas[titulo] = {"pos": pos_d, "ultima": ult_d, "resp": resp_hojas.get(titulo)}
        if valores:
            faltan_duro += [f"{titulo}: {NOMBRE_D[k]}" for k in ("doc", "pos") if k not in pos_d]
            for k, n in NOMBRE_D.items():
                if k not in pos_d and k not in ("doc", "pos", "pend") and k not in OPCIONALES_D:
                    avisos.append(f"A la pestaña {titulo} le falta la columna {n}.")
        for r in regs_d:
            n = r["Fila"]
            doc, pos = _texto(r.get("doc")), _texto(r.get("pos"))
            if not doc or not pos:
                avisos.append(f"{titulo} fila {n}: falta " + ("Orden de Compras" if not doc else "Posición")
                              + "; no se muestra.")
                continue
            if (doc, pos) in idx_d:
                ya = idx_d[(doc, pos)]
                donde = f"la fila {ya['Fila']}" + ("" if ya["hoja"] == titulo else f" de {ya['hoja']}")
                avisos.append(f"{titulo} fila {n}: la línea {doc}/{pos} ya está en {donde}; se usa la primera.")
                continue
            reg = {"Fila": n, "doc": doc, "pos": pos, "hoja": titulo, "resp_hoja": resp_hojas.get(titulo)}
            for k in ESCRIBIBLES_D:
                reg[k] = _canonico(k, r.get(k))
            est_raw = r.get("estatus")
            est, transp, ok = normalizar_estatus(est_raw)
            if not ok:
                avisos.append(f"{titulo} fila {n}: estatus '{_texto(est_raw)}' no reconocido.")
            reg["estatus"] = est or None
            if not reg.get("transp") and transp:
                reg["transp"] = transp
            for k in CLAVES_FECHA | CLAVES_NUM:
                crudo = _limpio(r.get(k))
                if crudo is not None and reg[k] is None:
                    avisos.append(f"{titulo} fila {n}: {NOMBRE_D[k]} '{_texto(crudo)}' no es válido.")
            idx_d[(doc, pos)] = reg
            lineas.append(reg)
            hoja_de_doc.setdefault(doc, titulo)
    return {"pos_o": pos_o, "hojas": hojas, "ordenes": ordenes, "lineas": lineas, "idx_o": idx_o, "idx_d": idx_d,
            "ultima_o": ult_o, "hoja_de_doc": hoja_de_doc, "avisos": avisos, "faltan_duro": faltan_duro,
            "embarques": _embarques(valores_e or [], avisos)}


# ---------------------------------------------------------------------------
# REGLAS DE NEGOCIO (puras)
# ---------------------------------------------------------------------------
def _etq(est: str) -> str:
    return est.capitalize() if est else "Sin estatus"


def estatus_derivado(ests: list, total_lineas: int, parcial: bool = False) -> str:
    """Estatus de la ORDEN a partir de sus líneas abiertas. `ests`: estatus de las líneas abiertas
    (SIN_ESTATUS para las vacías)."""
    if total_lineas == 0:
        return "Sin líneas"
    if not ests:
        return "Por cerrar"
    s = set(ests)
    if "BACKORDER" in s:
        return "Backorder"
    if len(s) == 1:
        etiqueta = _etq(next(iter(s)))
    elif s & AVANZADOS and s - AVANZADOS:
        return "Despacho parcial"
    else:
        etiqueta = "En camino"
    if parcial and (s & AVANZADOS) and etiqueta != "Sin estatus":
        return etiqueta + " parcial"
    return etiqueta


def derivado_flujo(tramos: list) -> str:
    """Estatus de la ORDEN a partir de sus tramos abiertos: [(rango, estatus de la línea, es_saldo)]."""
    if any(est == "BACKORDER" for _, est, _ in tramos):
        return "Backorder"
    rangos = {r for r, _, _ in tramos}
    if rangos == {0}:
        confirmadas = sum(1 for _, est, _ in tramos if est == "CONFIRMADA")
        return "Confirmada" if confirmadas == len(tramos) else "Confirmada parcial" if confirmadas else "Colocada"
    if 0 in rangos:
        return "Despacho parcial"
    if len(rangos) == 1:
        return fr.ETIQUETAS[next(iter(rangos))]
    return "En almacén" if min(rangos) >= fr.ALMACEN else "En camino"


def construir(t: dict, hoy: date, cargas: dict | None = None) -> dict:
    """`cargas` = índice por BL de la plataforma de Cargas (`flujo_repuesto.indice_cargas`)."""
    # Órdenes y líneas ABIERTAS, listas para mostrar. {'ordenes': DataFrame, 'lineas': DataFrame,
    # 'cerradas': n, 'completas_abiertas': [docs], 'avisos': [...]}.
    avisos = list(t["avisos"])
    cargas = cargas or {}
    embarques = fr.indice_embarques(t.get("embarques", []))
    sin_bl: dict = {}
    por_doc: dict = {}
    for ln in t["lineas"]:
        por_doc.setdefault(ln["doc"], []).append(ln)
    cerradas = {d for d, o in t["idx_o"].items() if o["est"] in CERRADOS_ORDEN}
    docs = [o["doc"] for o in t["ordenes"] if o["doc"] not in cerradas]
    huerfanas = [d for d in por_doc if d not in t["idx_o"]]
    docs += huerfanas
    if huerfanas:
        avisos.append("Documentos con líneas pero sin fila en Órdenes (salen como "
                      f"«{SIN_ASIGNAR}»): " + ", ".join(huerfanas[:10]) + ("…" if len(huerfanas) > 10 else ""))

    filas_o, filas_l, completas_abiertas = [], [], []
    for doc in docs:
        o = t["idx_o"].get(doc) or {"Fila": None, "doc": doc, "prov": "", "resp": "", "emp": "", "est": "ABIERTA",
                                    "coment": "", "fecha": None, "por": ""}
        todas = por_doc.get(doc, [])
        tabs = list(dict.fromkeys(ln["resp_hoja"] for ln in todas if ln.get("resp_hoja")))
        resp = tabs[0] if tabs else o["resp"]
        if len(tabs) > 1:
            avisos.append(f"La orden {doc} tiene líneas en varias pestañas de responsable ({', '.join(tabs)}); "
                          f"sale con {tabs[0]}. Muévelas a una sola pestaña.")
        elif tabs and o["resp"] and _hoja_de(o["resp"], tabs) is None:
            avisos.append(f"La orden {doc}: Órdenes dice responsable «{o['resp']}» pero sus líneas están en la "
                          f"pestaña {tabs[0]}; se usa {tabs[0]}.")
        abiertas = [ln for ln in todas if (ln.get("estatus") or "") not in CERRADOS_LINEA]
        tramos, etas, infos = [], [], {}
        pend_u, parcial, backorder = 0.0, False, False
        for ln in abiertas:
            ped, desp = ln.get("pedida"), ln.get("desp")
            pend = None if ped is None else max(ped - (desp or 0), 0)
            ln["pend"] = pend
            est = ln.get("estatus") or ""
            hay_parcial = est in AVANZADOS and (desp or 0) > 0 and (pend or 0) > 0
            ln["parcial"] = hay_parcial
            parcial = parcial or hay_parcial
            backorder = backorder or est == "BACKORDER" or hay_parcial
            pend_u += pend or 0
            if est in AVANZADOS and not (desp or 0) and ped:
                avisos.append(f"{ln['hoja']} fila {ln['Fila']}: {doc}/{ln['pos']} dice {est} pero no tiene "
                              "cantidad despachada.")
            e2 = ln.get("estatus2") or ""
            if e2 == "COMPLETA" and (pend or 0) > 0:
                avisos.append(f"{ln['hoja']} fila {ln['Fila']}: {doc}/{ln['pos']} dice COMPLETA en el 2.º ESTATUS "
                              f"pero faltan {_cant(pend)} por despachar.")
            elif e2 == "PARCIAL" and ped and not (pend or 0):
                avisos.append(f"{ln['hoja']} fila {ln['Fila']}: {doc}/{ln['pos']} dice PARCIAL en el 2.º ESTATUS "
                              "pero ya se despachó todo.")
        if todas and not abiertas and o["est"] not in CERRADOS_ORDEN:
            completas_abiertas.append(doc)
        for ln in abiertas:
            info, perdidos = fr.info_de(ln.get("bl") or "", cargas, embarques)
            for b in perdidos:
                sin_bl.setdefault(b, doc)
            rango = fr.rango_linea(ln, info)
            est = ln.get("estatus") or ""
            saldo = (ln.get("desp") or 0) > 0 and (ln.get("pend") or 0) > 0
            if saldo:
                tramos += [(rango, "" if est == "BACKORDER" else est, False), (0, est if est == "BACKORDER" else "", True)]
                backorder = parcial = True
            else:
                tramos.append((rango, est, False))
            eta = (info or {}).get("eta") or ln.get("eta")
            if eta:
                etas.append(eta)
            infos[ln["pos"]] = (info, rango, eta)
        refs = [ln.get("fdoc") for ln in todas if ln.get("fdoc")] or [ln.get("sol") for ln in todas if ln.get("sol")]
        ref = o["fecha"] or (min(refs) if refs else None)
        facturas = sorted({ln["fact"] for ln in todas if ln.get("fact")})
        solicitantes = sorted({ln["solicitante"] for ln in todas if ln.get("solicitante")})
        clientes = sorted({ln["cliente"] for ln in todas if ln.get("cliente")})
        # Comentarios de las líneas abiertas (los mismos que ve el Desglose); la Vista general los junta aquí.
        coms = list(dict.fromkeys(ln["coment"] for ln in abiertas if ln.get("coment")))
        coms_txt = _resumen_comentarios(coms)
        derivado = "Sin líneas" if not todas else "Por cerrar" if not abiertas else derivado_flujo(tramos)
        haystack = _norm(" ".join([doc, o["prov"], resp, *facturas, *solicitantes, *clientes]
                                  + [str(ln.get(k) or "") for ln in todas for k in ("mat", "matant", "nparte", "texto", "nosol", "bl")]))
        filas_o.append({
            "Doc": doc, "Proveedor": o["prov"], "Responsable": resp or SIN_ASIGNAR, "Empresa": o["emp"],
            "EstatusOrden": o["est"], "Comentario": o["coment"], "ComentLineas": coms_txt, "Actualizado": o["fecha"], "Por": o["por"],
            "FilaO": o["Fila"], "Lineas": len(todas), "Abiertas": len(abiertas), "PendUnid": pend_u,
            "Derivado": derivado, "ETA": min(etas) if etas else None, "Facturas": ", ".join(facturas),
            "Solicitantes": ", ".join(solicitantes), "Recepcion": min([ln["sol"] for ln in todas if ln.get("sol")],
                                                                      default=None),
            "Colocacion": min([ln["fdoc"] for ln in todas if ln.get("fdoc")], default=None),
            "SinSello": o["fecha"] is None, "Dias": (hoy - ref).days if ref else None,
            "Backorder": backorder, "Camino": any(0 < r < fr.ALMACEN for r, _, _ in tramos),
            "SinDespachar": bool(abiertas) and not any(r for r, _, _ in tramos), "Haystack": haystack,
            "PorPestana": bool(tabs),
        })
        for ln in abiertas:
            info, rango, eta = infos[ln["pos"]]
            filas_l.append({
                "Doc": doc, "Pos": ln["pos"], "Material": ln.get("mat") or "", "MatAnt": ln.get("matant") or "",
                "NParte": ln.get("nparte") or "",
                "Texto": ln.get("texto") or "", "Pedida": ln.get("pedida"), "Desp": ln.get("desp"),
                "Pend": ln.get("pend"), "Parcial": ln.get("parcial", False), "Solicitante": ln.get("solicitante") or "",
                "Cliente": ln.get("cliente") or "", "Estatus": ln.get("estatus") or "", "Transp": ln.get("transp") or "",
                "BL": ln.get("bl") or "", "SalFab": ln.get("salfab"), "Consol": ln.get("consol"),
                "Rango": rango, "Etapa": _etapa(rango, ln.get("estatus") or ""), "Pasos": fr.pasos_linea(ln, info),
                "Pago": fr.pago_pendiente(info),
                "Embarque": ln.get("embarque"), "ETA": eta, "ETASheet": ln.get("eta"), "Puerto": ln.get("puerto") or "",
                "Almacen": ln.get("almacen") or "", "Coment": ln.get("coment") or "", "Factura": ln.get("fact") or "",
                "Fila": ln["Fila"], "Responsable": resp or SIN_ASIGNAR, "Proveedor": o["prov"],
                "Despacho": ln.get("estatus2") or "", "Hoja": ln["hoja"],
            })
    cols_o = ["Doc", "Proveedor", "Responsable", "Empresa", "EstatusOrden", "Comentario", "ComentLineas", "Actualizado", "Por", "FilaO",
              "Lineas", "Abiertas", "PendUnid", "Derivado", "ETA", "Facturas", "Solicitantes", "Recepcion",
              "Colocacion", "SinSello", "Dias", "Backorder", "Camino", "SinDespachar", "Haystack", "PorPestana"]
    if sin_bl:
        avisos.append("BL que no están en Cargas ni en la pestaña Embarques (revisa que estén bien escritos): "
                      + ", ".join(f"{b} (orden {d})" for b, d in list(sin_bl.items())[:10]) + ("…" if len(sin_bl) > 10 else ""))
    cols_l = ["Doc", "Pos", "Material", "MatAnt", "NParte", "Texto", "Pedida", "Desp", "Pend", "Parcial", "Solicitante", "Cliente",
              "Estatus", "Transp", "BL", "SalFab", "Consol", "Rango", "Etapa", "Pasos", "Pago", "Embarque", "ETA", "ETASheet", "Puerto", "Almacen", "Coment", "Factura", "Fila", "Responsable",
              "Proveedor", "Despacho", "Hoja"]
    df_o = pd.DataFrame(filas_o, columns=cols_o)
    df_l = pd.DataFrame(filas_l, columns=cols_l)
    if len(df_o):
        df_o["_v"] = df_o["Dias"].fillna(-1)
        df_o = df_o.sort_values(["_v", "Doc"], ascending=[False, True]).drop(columns="_v").reset_index(drop=True)
    return {"ordenes": df_o, "lineas": df_l, "cerradas": len(cerradas), "completas_abiertas": completas_abiertas,
            "avisos": avisos, "columnas": set().union(*(h["pos"] for h in t["hojas"].values()))}


def es_viejo(dias) -> bool:
    return dias is not None and not pd.isna(dias) and dias > DIAS_SIN_ACTUALIZAR


def kpis(df: pd.DataFrame) -> dict:
    return {"abiertas": len(df), "sin_despachar": int(df["SinDespachar"].sum()) if len(df) else 0,
            "backorder": int(df["Backorder"].sum()) if len(df) else 0,
            "camino": int(df["Camino"].sum()) if len(df) else 0,
            "viejas": int(sum(es_viejo(d) for d in df["Dias"])) if len(df) else 0}


# ---------------------------------------------------------------------------
# CARGA MASIVA: archivo -> líneas validadas -> plan -> escritura
# ---------------------------------------------------------------------------
def _hoja_del_archivo(contenido: bytes, nombre: str) -> pd.DataFrame:
    if nombre.lower().endswith(".csv"):
        try:
            return pd.read_csv(io.BytesIO(contenido), header=None, dtype=object, sep=None, engine="python",
                               encoding="utf-8-sig", keep_default_na=False)
        except UnicodeDecodeError:
            return pd.read_csv(io.BytesIO(contenido), header=None, dtype=object, sep=None, engine="python",
                               encoding="latin-1", keep_default_na=False)
    libro = pd.ExcelFile(io.BytesIO(contenido))
    hoja = next((h for h in libro.sheet_names if _norm(h) in (_norm(PESTANA_CARGA), _norm(PESTANA_DESGLOSE))),
                libro.sheet_names[0])
    return libro.parse(hoja, header=None, dtype=object)


def leer_archivo(contenido: bytes, nombre: str) -> dict:
    """Lee un Excel/CSV con el formato del Desglose (encabezados con o sin acentos, mayúsculas, etc.).
    Devuelve {'lineas': [dict con claves internas + 'fila_excel'], 'rechazos': [(fila, doc, pos, motivo)],
    'avisos': [...]}. Lanza ValueError si no encuentra los encabezados."""
    try:
        crudo = _hoja_del_archivo(contenido, nombre)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"No se pudo abrir el archivo ({e}). Usa un .xlsx o .csv.") from e
    pos, cab = None, None
    for i in range(min(15, len(crudo))):
        m = _mapa_encabezados([_texto(x) for x in crudo.iloc[i].tolist()], COLUMNAS_ARCHIVO)
        if "doc" in m and "pos" in m:
            pos, cab = m, i
            break
    if pos is None:
        raise ValueError("No encontré los encabezados «Documento compras» y «Posición» en las primeras 15 filas.")
    lineas, rechazos, avisos, vistas = [], [], [], {}
    for i in range(cab + 1, len(crudo)):
        f = crudo.iloc[i].tolist()
        n = i + 1
        celdas = {k: (f[c - 1] if c - 1 < len(f) else None) for k, c in pos.items()}
        if all(_limpio(celdas.get(k)) is None for k in pos if k != "pend"):
            continue
        doc, p = _texto(celdas.get("doc")), _texto(celdas.get("pos"))
        if not doc or not p:
            rechazos.append((n, doc, p, "falta " + ("Documento compras" if not doc else "Posición")))
            continue
        reg, motivo = {"fila_excel": n, "doc": doc, "pos": p}, None
        for k in ESCRIBIBLES_D + ["prov", "resp", "emp"]:
            if k not in pos:
                continue
            crudo_k = celdas.get(k)
            try:
                if k in CLAVES_NUM:
                    v = _num(crudo_k)
                    if v is not None and v < 0:
                        raise ValueError("no puede ser negativa")
                elif k in CLAVES_FECHA:
                    if _fecha_texto_ambigua(_limpio(crudo_k)):
                        raise ValueError(f"'{_texto(crudo_k)}' es ambigua (día y mes ≤ 12 escritos como texto); "
                                         "escríbela con el mes en letras (05-nov-2026) o como fecha de Excel")
                    v = _fecha(crudo_k)
                elif k == "estatus":
                    est, tr, ok = normalizar_estatus(crudo_k)
                    if not ok:
                        raise ValueError(f"estatus '{_texto(crudo_k)}' no reconocido (válidos: "
                                         + ", ".join(ESTATUS_LINEA) + ")")
                    v = est or None
                    if tr and not _limpio(celdas.get("transp")):
                        reg["transp"] = tr
                elif k in ("transp", "estatus2"):
                    v = _texto(crudo_k).upper() or None
                elif k == "emp":
                    t = _texto(crudo_k)
                    v = next((e for e in EMPRESAS if _norm(e) == _norm(t) or _norm(e).split()[0] == _norm(t)), None) \
                        if t else None
                    if t and v is None:
                        avisos.append(f"Fila {n}: empresa '{t}' no es una de {', '.join(EMPRESAS)}; se ignora.")
                else:
                    v = _texto(crudo_k) or None
            except ValueError as e:
                prefijo = {"pedida": "cantidad de pedido", "desp": "cantidad despachada"}.get(k, NOMBRE_D.get(k, k))
                motivo = f"{prefijo}: {e}"
                break
            if v is not None or k not in reg:
                reg[k] = v
        if motivo:
            rechazos.append((n, doc, p, motivo))
            continue
        if (doc, p) in vistas:
            rechazos.append((n, doc, p, f"repetida en el archivo (ya está en la fila {vistas[(doc, p)]})"))
            continue
        vistas[(doc, p)] = n
        if reg.get("pedida") is not None and (reg.get("desp") or 0) > reg["pedida"]:
            avisos.append(f"Fila {n}: {doc}/{p} despachó {_cant(reg['desp'])} de {_cant(reg['pedida'])} pedidas.")
        lineas.append(reg)
    return {"lineas": lineas, "rechazos": rechazos, "avisos": avisos}


def leer_pdfs(archivos: list, nombres: list) -> dict:
    """`archivos` = [(nombre, bytes)] de órdenes de compra en PDF; `nombres` = pestañas de responsable. Devuelve lo
    mismo que `leer_archivo`, para que `planificar` las trate igual. Un PDF ilegible se rechaza entero."""
    lineas, rechazos, avisos, vistas = [], [], [], {}
    for nombre, contenido in archivos:
        try:
            oc = cp.leer_oc(contenido)
        except ValueError as e:
            rechazos.append((nombre, "", "", str(e)))
            continue
        resp = cp.responsable_de(oc["solicitante"], nombres)
        emp = next((e for e in EMPRESAS if _norm(e).split()[0] in _norm(oc["consignado"])), None)
        if oc["fdoc"] is None:
            avisos.append(f"{nombre}: no pude leer la fecha del documento.")
        if emp is None:
            avisos.append(f"{nombre}: no reconocí la empresa («{oc['consignado']}»).")
        for i, x in enumerate(oc["lineas"], start=1):
            clave = (oc["doc"], x["pos"])
            donde = f"{nombre} · {i}"
            if clave in vistas:
                rechazos.append((donde, *clave, f"ya venía en {vistas[clave]}"))
                continue
            vistas[clave] = nombre
            reg = {"fila_excel": donde, "doc": oc["doc"], "pos": x["pos"], "mat": x["mat"] or None,
                   "matant": x["matant"] or None, "texto": x["texto"] or None, "pedida": x["pedida"],
                   "fdoc": oc["fdoc"], "cliente": oc["cliente"] or None, "nosol": oc["nosol"] or None,
                   "prov": oc["proveedor"] or None, "emp": emp, "resp": resp,
                   "solicitante_pdf": oc["solicitante"]}
            lineas.append(reg)
    return {"lineas": lineas, "rechazos": rechazos, "avisos": avisos}


def solo_agrega(plan: dict) -> bool:
    """True si el plan no cambia nada que ya estuviera escrito: líneas nuevas y celdas vacías que se llenan."""
    return all(antes is None for c in plan["cambios"] for antes, _ in c["cambios"].values())


def _destino(ln: dict, t: dict, usuario: str, rol: str, por_doc: dict):
    """Pestaña donde va una línea NUEVA: 1) donde ya viven otras líneas de esa orden; 2) la pestaña del
    RESPONSABLE que trae el archivo; 3) la de «RESPONSABLE» en la hoja Órdenes; 4) la del usuario de Compras.
    Si el Sheet solo tiene el Desglose heredado, va ahí. None = no hay a dónde mandarla."""
    doc = ln["doc"]
    if doc in t["hoja_de_doc"]:
        return t["hoja_de_doc"][doc]
    if doc in por_doc:
        return por_doc[doc]
    con_resp = [h for h, i in t["hojas"].items() if i["resp"]]
    if not con_resp:
        return next(iter(t["hojas"]), None)
    if "solicitante_pdf" in ln:   # un PDF va a quien lo solicitó o a ninguna parte: nunca a quien lo sube
        return _hoja_de(ln.get("resp"), con_resp) if ln.get("resp") else None
    o = t["idx_o"].get(doc)
    candidatos = [ln.get("resp"), o["resp"] if o else None, usuario if rol == "compras" else None]
    for c in candidatos:
        h = _hoja_de(c, con_resp) if c else None
        if h:
            return h
    return None


def planificar(lineas: list, t: dict, usuario: str, rol: str) -> dict:
    """Qué haría esta carga contra el estado `t` del Sheet. Pura. Nunca borra: un valor vacío del
    archivo no vacía el del Sheet, y lo que ya trae `PROTEGIDAS` no se pisa. Las líneas nuevas van a la
    pestaña del responsable (`_destino`); las que no tienen destino se devuelven en `sin_destino`."""
    nuevas, cambios, sin_cambio, sin_destino = [], [], 0, []
    ord_nuevas, ord_completar, tocadas, por_doc = {}, {}, set(), {}
    for ln in lineas:
        key = (ln["doc"], ln["pos"])
        doc = ln["doc"]
        actual = t["idx_d"].get(key)
        if actual is None:
            hoja = _destino(ln, t, usuario, rol, por_doc)
            if hoja is None:
                tabs = ", ".join(h for h, i in t["hojas"].items() if i["resp"])
                if "solicitante_pdf" in ln:
                    quien = ln["solicitante_pdf"]
                    motivo = ((f"el PDF dice que la solicitó «{quien}», que no tiene pestaña ({tabs}): agrégalo en "
                               f"{PESTANA_LISTAS} y crea su pestaña") if quien else
                              "el PDF no dice quién la solicitó: agrégala a mano en la pestaña que corresponda")
                else:
                    motivo = f"no se sabe de qué responsable es: pon su nombre en la columna RESPONSABLE ({tabs})"
                sin_destino.append((ln["fila_excel"], doc, ln["pos"], motivo))
                continue
            por_doc.setdefault(doc, hoja)
            vals = {k: ln[k] for k in ("doc", "pos", *ESCRIBIBLES_D) if ln.get(k) is not None}
            vals.setdefault("estatus", "COLOCADA")
            nuevas.append({"key": key, "vals": vals, "fila_excel": ln["fila_excel"], "hoja": hoja})
            tocadas.add(doc)
        else:
            hoja = actual["hoja"]
            cam, conservados = {}, []
            for k in ESCRIBIBLES_D:
                nuevo = ln.get(k)
                if nuevo is None:
                    continue
                antes = actual.get(k)
                if antes == nuevo:
                    continue
                if k in PROTEGIDAS and antes is not None:
                    conservados.append(k)
                    continue
                cam[k] = (antes, nuevo)
            if cam:
                cambios.append({"key": key, "fila": actual["Fila"], "cambios": cam, "conservados": conservados,
                                "fila_excel": ln["fila_excel"], "hoja": hoja})
                tocadas.add(doc)
            else:
                sin_cambio += 1
        # Datos de la ORDEN. Con pestaña de responsable, el responsable ES la pestaña.
        extra = {k: ln[k] for k in ("prov", "resp", "emp") if ln.get(k)}
        if "prov" in extra:
            extra["prov"] = cp.proveedor_limpio(extra["prov"])
        resp_hoja = t["hojas"][hoja]["resp"]
        if resp_hoja:
            extra["resp"] = resp_hoja
        if doc not in t["idx_o"]:
            base = ord_nuevas.setdefault(doc, {})
            for k, v in extra.items():
                base.setdefault(k, v)
            if rol == "compras" and usuario and not resp_hoja:
                base.setdefault("resp", usuario)
        else:
            o = t["idx_o"][doc]
            comp = ord_completar.setdefault(doc, {})
            for k, v in extra.items():
                if not o.get(k):
                    comp.setdefault(k, (o.get(k) or None, v))
    for doc in list(ord_completar):
        if not ord_completar[doc]:
            del ord_completar[doc]
    tocadas |= set(ord_nuevas) | set(ord_completar)
    n_celdas = sum(len(c["cambios"]) for c in cambios) + sum(len(n["vals"]) for n in nuevas)
    return {"nuevas": nuevas, "cambios": cambios, "sin_cambio": sin_cambio, "sin_destino": sin_destino,
            "ord_nuevas": ord_nuevas, "ord_completar": ord_completar, "tocadas": sorted(tocadas), "celdas": n_celdas,
            "hay_cambios": bool(nuevas or cambios or ord_nuevas or ord_completar)}


def _cant(x) -> str:
    if x is None or pd.isna(x):
        return "—"
    return f"{x:,.0f}" if float(x).is_integer() else f"{x:,.2f}"


def _en_vivo():
    """Lee el Sheet de órdenes SIN caché. Devuelve (spreadsheet, ws_ordenes, tablas)."""
    ss = get_spreadsheet_ordenes()
    v = _leer_valores(ss)
    if v["t_o"] is None:
        raise ValueError(f"Falta la pestaña {PESTANA_ORDENES} en el Sheet de órdenes.")
    if not v["d"]:
        raise ValueError("El Sheet de órdenes no tiene pestañas de responsable (sus nombres salen de "
                         "Listas → RESPONSABLE).")
    t = tablas(v["o"], v["d"], v["resp"])
    if t["faltan_duro"]:
        raise ValueError("Faltan columnas en el Sheet de órdenes: " + ", ".join(t["faltan_duro"]))
    return ss, ss.worksheet(v["t_o"]), t


def _asegurar_filas(ws, hasta: int):
    if hasta > MAX_FILAS:
        raise ValueError(f"La pestaña {ws.title} llegaría al tope de {MAX_FILAS:,} filas que la app lee.")
    if hasta > ws.row_count:
        _con_reintento(lambda: ws.add_rows(hasta - ws.row_count + 50))


def _peticiones_fila_nueva(fila: int, pos: dict, valores: dict):
    """Una petición por tramo de columnas CONSECUTIVAS con valor. Una columna sin valor (p. ej. la fórmula
    PENDIENTE) nunca se toca: un hueco parte el tramo."""
    por_col = {pos[k]: _a_celda(v) for k, v in valores.items() if k in pos and _a_celda(v) != ""}
    tramos = []
    for c in sorted(por_col):
        if tramos and c == tramos[-1][-1] + 1:
            tramos[-1].append(c)
        else:
            tramos.append([c])
    return [{"range": f"{rowcol_to_a1(fila, t[0])}:{rowcol_to_a1(fila, t[-1])}",
             "values": [[por_col[c] for c in t]]} for t in tramos]


def _peticiones_celdas(fila: int, pos: dict, valores: dict):
    return [{"range": rowcol_to_a1(fila, pos[k]), "values": [[_a_celda(v)]]} for k, v in valores.items() if k in pos]


def _faltantes(pos: dict, claves, nombres: dict, hoja: str):
    falta = [nombres[k] for k in claves if k not in pos]
    if falta:
        raise ValueError(f"A la pestaña {hoja} le faltan las columnas: " + ", ".join(falta))


def _escribir_planes(ss, ws_o, t, plan: dict, usuario: str):
    """Escribe líneas (cada una en SU pestaña) y luego órdenes. Primero las pestañas de líneas: si una
    escritura posterior falla, repetir la carga completa lo que falte (no duplica). Las columnas de TODAS
    las pestañas implicadas se comprueban antes de escribir nada."""
    sello = _sello_ahora()
    por_hoja: dict = {}
    for c in plan["cambios"]:
        por_hoja.setdefault(c["hoja"], {"cambios": [], "nuevas": []})["cambios"].append(c)
    for n in plan["nuevas"]:
        por_hoja.setdefault(n["hoja"], {"cambios": [], "nuevas": []})["nuevas"].append(n)
    claves_o = {"fecha", "por"} | {k for v in plan["ord_nuevas"].values() for k in v} \
        | {k for v in plan["ord_completar"].values() for k in v}
    if plan["ord_nuevas"]:
        claves_o |= {"doc", "est"}
    for hoja, g in por_hoja.items():
        claves = {k for n in g["nuevas"] for k in n["vals"]} | {k for c in g["cambios"] for k in c["cambios"]}
        _faltantes(t["hojas"][hoja]["pos"], claves, NOMBRE_D, hoja)
    _faltantes(t["pos_o"], claves_o, NOMBRE_O, PESTANA_ORDENES)

    hechas = []
    for hoja, g in por_hoja.items():
        info, pet = t["hojas"][hoja], []
        for c in g["cambios"]:
            pet += _peticiones_celdas(c["fila"], info["pos"], {k: nv for k, (_, nv) in c["cambios"].items()})
        ws = ss.worksheet(hoja)
        if g["nuevas"]:
            _asegurar_filas(ws, info["ultima"] + len(g["nuevas"]))
        for i, n in enumerate(g["nuevas"], start=1):
            pet += _peticiones_fila_nueva(info["ultima"] + i, info["pos"], n["vals"])
        if pet:
            try:
                _con_reintento(lambda: ws.batch_update(pet, value_input_option="RAW"))
            except Exception as e:  # noqa: BLE001
                if not hechas:
                    raise
                raise RuntimeError(f"Se guardaron las líneas de {', '.join(hechas)} pero falló {hoja} ({e}). "
                                   "Repite la carga: no duplica nada y completa lo que falta.") from e
            hechas.append(hoja)

    pet_o, ult_o = [], t["ultima_o"]
    nuevas_o = sorted(plan["ord_nuevas"])
    if nuevas_o:
        _asegurar_filas(ws_o, ult_o + len(nuevas_o))
    for i, doc in enumerate(nuevas_o, start=1):
        vals = {"doc": doc, "est": "ABIERTA", "fecha": sello, "por": usuario, **plan["ord_nuevas"][doc]}
        pet_o += _peticiones_fila_nueva(ult_o + i, t["pos_o"], vals)
    for doc in plan["tocadas"]:
        if doc in plan["ord_nuevas"]:
            continue
        o = t["idx_o"].get(doc)
        if o is None:
            continue
        vals = {"fecha": sello, "por": usuario}
        vals.update({k: nv for k, (_, nv) in plan["ord_completar"].get(doc, {}).items()})
        pet_o += _peticiones_celdas(o["Fila"], t["pos_o"], vals)
    if pet_o:
        try:
            _con_reintento(lambda: ws_o.batch_update(pet_o, value_input_option="RAW"))
        except Exception as e:  # noqa: BLE001
            raise RuntimeError("Las líneas SÍ se guardaron, pero no se pudo actualizar la pestaña Órdenes "
                               f"({e}). Repite la carga: no duplica nada y completa lo que falta.") from e


def _verificar_rol():
    if st.session_state.get("rol") not in ROLES_ESCRITURA:
        return "Tu rol no tiene permiso para modificar las órdenes de compra."
    if not ordenes_configurado():
        return "El Sheet de órdenes de compra no está configurado."
    return None


def _resultado(f):
    def envoltura(*a, **kw):
        try:
            return f(*a, **kw)
        except ValueError as e:
            return False, str(e)
        except RuntimeError as e:
            invalidar()
            return False, str(e)
        except gspread.exceptions.APIError as e:
            c = _codigo_api(e)
            if c == 429:
                return False, "Google Sheets está limitando las peticiones. Espera unos segundos y repite."
            if c == 403:
                return False, "Google Sheets rechazó la operación por permisos (la cuenta de servicio debe ser Editor)."
            return False, f"Google Sheets rechazó la operación ({e}). Espera unos segundos e intenta de nuevo."
        except Exception as e:  # noqa: BLE001
            return False, f"Error inesperado: {e}"
    envoltura.__name__ = f.__name__
    return envoltura


@getattr(sio, "_sin_repetir", lambda f: f)
@_resultado
def aplicar_carga(lineas: list, nombre_archivo: str = "", solo_agregar: bool = False):
    """Aplica una carga masiva. La comparación se repite EN VIVO bajo candado (no se confía en la vista
    previa). `solo_agregar` (guardado automático de un PDF): si en vivo resulta que cambiaría algo ya escrito, no
    escribe nada. Devuelve (ok, mensaje)."""
    error = _verificar_rol()
    if error:
        return False, error
    usuario, rol = sio.usuario_actual(), st.session_state.get("rol")
    with _lock():
        ss, ws_o, t = _en_vivo()
        plan = planificar(lineas, t, usuario, rol)
        if not plan["hay_cambios"]:
            extra = (f" {len(plan['sin_destino'])} línea(s) quedaron sin cargar por no tener responsable."
                     if plan["sin_destino"] else "")
            return True, "El archivo no trae nada nuevo: el Sheet ya tiene esos datos." + extra
        if solo_agregar and not solo_agrega(plan):
            invalidar()
            return False, "El Sheet cambió mientras subías el archivo: revisa los cambios antes de guardar."
        _escribir_planes(ss, ws_o, t, plan, usuario)
    invalidar()
    resumen = (f"{len(plan['nuevas'])} líneas nuevas, {len(plan['cambios'])} actualizadas, "
               f"{len(plan['ord_nuevas'])} órdenes nuevas"
               + (f", {len(plan['sin_destino'])} sin cargar (sin responsable)" if plan["sin_destino"] else ""))
    sio.registrar_log("Órdenes: carga masiva", bl=f"{len(plan['tocadas'])} órdenes", categoria=CATEGORIA_LOG,
                      detalle=f"{nombre_archivo}: {resumen}; {plan['celdas']} celdas. Órdenes: "
                              + ", ".join(plan["tocadas"][:12]) + ("…" if len(plan["tocadas"]) > 12 else ""))
    return True, f"Carga aplicada: {resumen}."


def _comparable(clave: str, valor, orden: bool = False):
    """Normaliza un valor de la pantalla para compararlo con el del Sheet."""
    if valor is None or (isinstance(valor, float) and valor != valor):
        return None
    if clave in CLAVES_FECHA and not orden:
        if isinstance(valor, pd.Timestamp):
            return valor.date()
        return valor
    if clave in CLAVES_NUM and not orden:
        return float(valor)
    if isinstance(valor, str):
        valor = valor.strip()
        return valor or None
    return valor


@getattr(sio, "_sin_repetir", lambda f: f)
@_resultado
def guardar_edicion(doc: str, cambios_orden: dict, cambios_lineas: dict):
    """Cambios hechos en pantalla sobre UNA orden. `cambios_orden` = {clave: (antes, nuevo)};
    `cambios_lineas` = {pos: {clave: (antes, nuevo)}}. Bajo candado se vuelve a leer el Sheet: si alguna
    celda ya no vale lo que la pantalla creía (otra persona la cambió), no se escribe NADA."""
    error = _verificar_rol()
    if error:
        return False, error
    usuario = sio.usuario_actual()
    if not cambios_orden and not any(cambios_lineas.values()):
        return True, "No hay cambios que guardar."
    with _lock():
        ss, ws_o, t = _en_vivo()
        o = t["idx_o"].get(doc)
        conflictos, pet_por_hoja, pet_o, claves_hoja = [], {}, [], {}
        sello = _sello_ahora()
        if "resp" in cambios_orden and any(ln["doc"] == doc and ln.get("resp_hoja") for ln in t["lineas"]):
            return False, ("El responsable lo define la pestaña donde están las líneas: para cambiarlo, mueve las "
                           "filas de la orden a la pestaña de la otra persona en el Sheet.")
        for pos, cam in cambios_lineas.items():
            vivo = t["idx_d"].get((doc, pos))
            if vivo is None:
                conflictos.append(f"la línea {doc}/{pos} ya no existe")
                continue
            for k, (antes, nuevo) in cam.items():
                if _comparable(k, vivo.get(k)) != _comparable(k, antes):
                    conflictos.append(f"{doc}/{pos} · {NOMBRE_D[k]}")
            pet_por_hoja.setdefault(vivo["hoja"], []).extend(
                _peticiones_celdas(vivo["Fila"], t["hojas"][vivo["hoja"]]["pos"], {k: nv for k, (_, nv) in cam.items()}))
            claves_hoja.setdefault(vivo["hoja"], set()).update(cam)
        if cambios_orden:
            if o is None:
                conflictos += [f"la orden {doc} no tiene fila en la pestaña Órdenes"] if any(
                    antes for antes, _ in cambios_orden.values()) else []
            else:
                for k, (antes, nuevo) in cambios_orden.items():
                    if _comparable(k, o.get(k), True) != _comparable(k, antes, True):
                        conflictos.append(f"{NOMBRE_O[k]} de la orden {doc}")
        if conflictos:
            return False, ("Alguien cambió el Sheet mientras editabas (" + "; ".join(conflictos[:5])
                           + "). No se guardó nada: pulsa ↻ Actualizar y repite.")
        for hoja, claves in claves_hoja.items():
            _faltantes(t["hojas"][hoja]["pos"], claves, NOMBRE_D, hoja)
        _faltantes(t["pos_o"], set(cambios_orden) | {"fecha", "por"}, NOMBRE_O, PESTANA_ORDENES)
        for hoja, pet in pet_por_hoja.items():
            ws = ss.worksheet(hoja)
            _con_reintento(lambda: ws.batch_update(pet, value_input_option="RAW"))
        if o is None:
            _asegurar_filas(ws_o, t["ultima_o"] + 1)
            vals = {"doc": doc, "est": "ABIERTA", "fecha": sello, "por": usuario,
                    **{k: nv for k, (_, nv) in cambios_orden.items()}}
            pet_o = _peticiones_fila_nueva(t["ultima_o"] + 1, t["pos_o"], vals)
        else:
            vals = {"fecha": sello, "por": usuario, **{k: nv for k, (_, nv) in cambios_orden.items()}}
            pet_o = _peticiones_celdas(o["Fila"], t["pos_o"], vals)
        _con_reintento(lambda: ws_o.batch_update(pet_o, value_input_option="RAW"))
    invalidar()

    def _r(cam):
        return ", ".join(f"{k}={_texto(nv)}" for k, (_, nv) in cam.items())
    detalle = "; ".join([f"orden: {_r(cambios_orden)}"] * bool(cambios_orden)
                        + [f"{p}: {_r(c)}" for p, c in cambios_lineas.items() if c])
    sio.registrar_log("Órdenes: editar", bl=doc, categoria=CATEGORIA_LOG, detalle=detalle[:480])
    return True, f"Orden {doc} actualizada."


def plantilla_excel() -> bytes:
    """Excel vacío con los encabezados del Desglose y una pestaña de instrucciones."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = PESTANA_CARGA
    cols = [n for k, n, _ in COLUMNAS_D if k != "pend" and k not in QUITADAS_DEL_SHEET] \
        + ["PROVEEDOR", "RESPONSABLE", "EMPRESA"]
    for j, n in enumerate(cols, start=1):
        c = ws.cell(1, j, n)
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="0C447C")
        ws.column_dimensions[c.column_letter].width = max(14, len(n) + 2)
    ws.freeze_panes = "A2"
    ins = wb.create_sheet("Instrucciones")
    for i, t in enumerate([
        "Una fila por línea de la orden. Obligatorias: Orden de Compras y Posición (juntas son la llave).",
        "Del reporte de SAP (ME2N) basta con Orden de Compras, Posición, Material, Texto breve, Cantidad de pedido "
        "y Fecha documento. Con el PDF de la orden no hace falta esta plantilla: súbelo directamente.",
        "RESPONSABLE (columna del final): la línea nueva se guarda en la pestaña de esa persona. Sin responsable no "
        "se carga, salvo que la orden ya exista (entonces va a la pestaña donde ya está).",
        "Celda sin dato = vacía. «Lo Llena Repuesto» y «PENDIENTE» se leen como vacío.",
        "ESTATUS: " + ", ".join(ESTATUS_LINEA) + ". «DESPACHADO A INTRANS» se separa en estatus y transportista.",
        "Las líneas nuevas entran como COLOCADA si no traen estatus.",
        "Fechas como fecha de Excel, o con el mes en letras (05-nov-2026). 05/11/2026 como TEXTO se rechaza.",
        "La carga nunca borra: una celda vacía no vacía la del Sheet, y lo que Repuesto ya llenó no se pisa.",
        "PROVEEDOR y EMPRESA son opcionales y solo se usan para órdenes nuevas o con esos datos vacíos.",
        "ALMACÉN = consolidador o courier; ALMACÉN NUESTRO = almacén de Antillana.",
    ], start=1):
        ins.cell(i, 1, t)
    ins.column_dimensions["A"].width = 120
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# PRESENTACIÓN
# ---------------------------------------------------------------------------
def _hay(d) -> bool:
    return d is not None and not pd.isna(d)


def _fd(d) -> str:
    return f"{d.day:02d} {MESES_ES_CORTO[d.month]} {d.year}" if _hay(d) else ""


def _ordenes_txt(n: int) -> str:
    return f"{n} orden" if n == 1 else f"{n} órdenes"


def _lineas_txt(n: int) -> str:
    return f"{n} línea" if n == 1 else f"{n} líneas"


def _encabezado(*_) -> None:
    st.markdown(encabezado_html(NOMBRE_SECCION, "transito", hoy_rd().year), unsafe_allow_html=True)


def _csv(df: pd.DataFrame) -> bytes:
    df = df.drop(columns=[c for c in ("NParte", "Solicitante", "Solicitantes", "Recepcion", "Puerto", "Despacho")
                          if c in df.columns and not any(_hay(x) and x != "" for x in df[c])])
    return df.to_csv(index=False).encode("utf-8-sig")


def _filtro(etiqueta: str, opciones: list, clave: str, defecto=None):
    restaurar_filtro(clave, opciones, defecto if defecto in opciones else opciones[0])
    v = st.selectbox(etiqueta, opciones, key=clave)
    recordar_filtro(clave)
    return v


def _limpiar(prefijo: str, valores: dict):
    """on_click de «Limpiar»: `valores` = {clave: valor inicial}. Se asigna, no se borra: así el navegador
    también vacía lo escrito."""
    for clave, valor in valores.items():
        st.session_state[clave] = valor
        if clave.endswith("_q"):
            continue
        st.session_state[clave + "_ult"] = valor
    st.session_state[f"{prefijo}_cont"] = ""


def _cierre_filtros(prefijo: str, valores: dict):
    st.button("Limpiar", key=f"{prefijo}_limpiar", on_click=_limpiar, args=(prefijo, valores))
    tb.pie_filtros(valores)


def _etapa(rango: int, est: str) -> str:
    """Cómo se llama la etapa de una línea. Sin avance, se dice si el proveedor la confirmó o la tiene en espera."""
    if est == "BACKORDER" and rango == 0:
        return "Backorder"
    if est == "CONFIRMADA" and rango == 0:
        return "Confirmada"
    return fr.ETIQUETAS[rango]


def _color(texto: str) -> str:
    """Color de un estatus de línea o de orden."""
    if texto in ("Backorder", "Saldo pendiente") or "parcial" in texto:
        return "tb-ambar"
    if texto in ("En almacén", "Liquidada"):
        return "tb-verde"
    if texto in ("Colocada", "Confirmada", "Sin líneas", "Por cerrar"):
        return "tb-gris"
    return "tb-azul"


def _estatus_orden(o) -> str:
    return _color(o.Derivado)


def _tramos(r) -> list:
    """Una línea despachada en parte se dibuja en dos: lo enviado, con su recorrido, y el saldo, que sigue
    colocado. [(es_saldo, pasos, etapa)]"""
    if not ((r.Desp or 0) > 0 and (r.Pend or 0) > 0):
        return [(False, r.Pasos, r.Etapa)]
    saldo = fr.pasos_linea({"fdoc": r.Pasos[0][1]}, None)
    saldo[0] = r.Pasos[0]
    return [(False, r.Pasos, _etapa(r.Rango, "")), (True, saldo, "Backorder" if r.Estatus == "BACKORDER" else "Saldo pendiente")]


def _pasos_orden(o, lineas: pd.DataFrame) -> list:
    """Recorrido de la orden, igual en grande y en pequeño (v6.7). Verde lleno (ok): todas las líneas pasaron por
    ahí. Aro verde (med): solo una parte. Ámbar: hay líneas en espera del proveedor o pagos incompletos."""
    tramos = [(pasos, 0 if saldo else r.Rango) for r in lineas.itertuples() for saldo, pasos, _ in _tramos(r)]
    cerradas = max(int(o.Lineas) - int(o.Abiertas), 0)
    espera = int((lineas["Estatus"] == "BACKORDER").sum()) if len(lineas) else 0
    pasos = []
    for i, nombre in enumerate(fr.NOMBRES):
        todas = bool(tramos) and all(p[i][2] == "ok" for p, _ in tramos)
        if i == 0:                                          # cuándo se colocó, no cuántas líneas trae
            estado, texto = "ok" if tramos or cerradas else "no", _fd(o.Colocacion)
        elif i in (6, 7):                                   # pagos: se cuenta lo que falta, no dónde está
            faltan = sum(1 for p, r in tramos if r >= fr.PUERTO and p[i][2] in ("falta", "amb"))
            estado = "amb" if faltan else "ok" if todas else "no"
            texto = f"{_lineas_txt(faltan)} por pagar" if faltan else ""
        else:
            aqui = sum(1 for _, r in tramos if r == i) + (cerradas if nombre == "Almacén" else 0)
            estado = "ok" if todas else "med" if aqui or any(p[i][2] == "ok" for p, _ in tramos) else "no"
            fechas = {p[i][1] for p, _ in tramos}
            texto = (fechas.pop() if len(fechas) == 1 else "") if todas and aqui in (0, len(tramos)) else _lineas_txt(aqui) if aqui else ""
            if i == fr.FABRICA and espera:                  # lo que el proveedor debe todavía no salió de fábrica
                estado, texto = "amb", (f"{_lineas_txt(aqui)}, " if aqui else "") + f"{espera} en backorder"
        pasos.append((nombre, texto, estado, fr.ICONOS_PASO[i]))
    return pasos


def _actualizado(dias, sin_sello: bool) -> str:
    """Hace cuánto se actualizó la orden. Sin sello se cuenta desde la fecha del documento, y se dice."""
    if not _hay(dias):
        return '<span class="tb-gris">sin registro</span>'
    d = int(dias)
    texto = "hoy" if d <= 0 else "ayer" if d == 1 else f"hace {d} días"
    return (f'<span class="{"tb-rojo" if es_viejo(d) else "tb-gris"}">{texto}</span>'
            + ("<small>sin registro</small>" if sin_sello else ""))


def _falta(r) -> str:
    """Color de «Pendiente»: rojo solo si la línea ya se despachó en parte o espera al proveedor."""
    return "tb-rojo" if _hay(r.Pend) and r.Pend > 0 and (r.Estatus in AVANZADOS or r.Estatus == "BACKORDER") else ""


def _lista_lineas(lineas: pd.DataFrame) -> str:
    """Las líneas abiertas de una orden, dentro de su fila. Lo demás de cada línea (y su recorrido completo) está en
    Desglose. Solo salen las columnas que dicen algo que la fila de la orden no dice ya: la etapa, si no es la misma en
    todas o falta un pago; despachada y pendiente, si algo se despachó o espera al proveedor; consolidador, BL y ETA,
    si alguna línea los trae."""
    if not len(lineas):
        return ""
    tramos = [(r, _tramos(r)) for r in lineas.itertuples()]
    con_etapa = len({etapa for _, ts in tramos for _, _, etapa in ts}) > 1 or any(lineas["Pago"])
    con_avance = bool((lineas["Desp"].fillna(0) > 0).any() or (lineas["Estatus"] == "BACKORDER").any())
    con_bl, con_eta = any(lineas["Transp"]) or any(lineas["BL"]), any(_hay(x) for x in lineas["ETA"])
    columnas = [("Material", "minmax(0,1.8fr)", True), ("Pedida", "minmax(4rem,.6fr)", True), ("Despachada", "minmax(5.4rem,.7fr)", con_avance),
                ("Pendiente", "minmax(5rem,.7fr)", con_avance), ("Etapa", "minmax(0,1.1fr)", con_etapa),
                ("Consolidador y BL", "minmax(0,1.1fr)", con_bl), ("ETA", "minmax(0,.9fr)", con_eta)]
    visibles = [(n, ancho) for n, ancho, si in columnas if si]
    filas = []
    for r, ts in tramos[:MAX_LINEAS_FILA]:
        partida = len(ts) > 1
        for saldo, _, etapa in ts:
            pedida, desp = ("", "") if saldo else (_cant(r.Pedida), _cant(r.Desp))
            pend = "—" if partida and not saldo else _cant(r.Pend)
            donde = "" if saldo else _esc(r.Transp) + (f"<small>{_esc(r.BL)}</small>" if r.BL else "")
            pago = f'<small class="tb-ambar">{r.Pago}</small>' if r.Pago and not saldo else ""
            eta = "" if saldo or not _hay(r.ETA) else "<span class=tx>ETA </span>" + _fd(r.ETA)
            celda = {
                "Material": f'<span><b>{_esc(r.Texto or r.Material)}</b><small>{_esc("saldo por despachar" if saldo else r.Material)}</small></span>',
                "Pedida": f'<span class="{"solo-pc" if con_avance else "der"} tb-n">{pedida}<span class="tx"> pedidas</span></span>',
                "Despachada": f'<span class="solo-pc tb-n">{desp}</span>',
                "Pendiente": f'<span class="der tb-n {"" if partida and not saldo else _falta(r)}">{pend}'
                             f'<span class="tx">{"" if pend == "—" else f" de {_cant(r.Pedida)} pendientes"}</span></span>',
                "Etapa": f'<span class="{_color(etapa)}">{_esc(etapa)}{pago}</span>',
                "Consolidador y BL": f'<span class="solo-pc">{donde}</span>',
                "ETA": f'<span class="{"der" if con_etapa else ""} tb-n{"" if eta else " solo-pc"}">{eta}</span>'}
            filas.append('<div class="r">' + "".join(celda[n] for n, _ in visibles) + "</div>")
    resto = len(lineas) - MAX_LINEAS_FILA
    return (f'<div class="tb-li L{" corta" if len(visibles) < 4 else ""}" style="--c:{" ".join(a for _, a in visibles)}"><div class="r cab">'
            + "".join(f"<span>{n}</span>" for n, _ in visibles) + "</div>" + "".join(filas) + "</div>"
            + (f'<div class="tb-nota">Hay {resto} más: están en Desglose.</div>' if resto > 0 else ""))


def _texto_eta(lineas: pd.DataFrame) -> str:
    """ETA de la orden. Sus líneas pueden traer fechas distintas (o ninguna): se dice la primera, la última y
    cuántas líneas tienen fecha, para que una sola no parezca valer para toda la orden."""
    n = len(lineas)
    etas = [x for x in lineas["ETA"] if _hay(x)] if n else []
    if not etas:
        salio = lineas["Estatus"].isin(sorted(AVANZADOS)) | (lineas.get("Rango", pd.Series(0, index=lineas.index)) > 0)
        return "sin fecha" if n and salio.any() else ""
    menor, mayor = min(etas), max(etas)
    return (_fd(menor) if menor == mayor else f"{_fd(menor)} a {_fd(mayor)}") + (f" ({len(etas)} de {n})" if len(etas) < n else "")


def _comentarios(o) -> str:
    return "".join(f'<div class="tb-nota">{k}: <b>{_esc(v)}</b></div>' for k, v in
                   (("Comentario para Taller", o.Comentario), ("Comentarios de las líneas", o.ComentLineas)) if v)


def _detalle_orden(o, lineas: pd.DataFrame) -> str:
    """La orden abierta: recorrido (con la fecha de colocación), sus líneas, quién, y los comentarios."""
    ped, desp = (float(lineas[c].fillna(0).sum()) if len(lineas) else 0.0 for c in ("Pedida", "Desp"))
    despachado = f"{_cant(desp)} de {_cant(ped)} ({min(100, round(100 * desp / ped))}%)" if ped else ""
    cerradas = int(o.Lineas) - int(o.Abiertas)
    datos = tb.datos_fila([
        ("Empresa", o.Empresa, True), ("Responsable", o.Responsable, True), ("Recepción", _fd(o.Recepcion)),
        ("ETA", _texto_eta(lineas)), ("Unidades despachadas", despachado)], amplia=True)
    nota = _comentarios(o)
    if cerradas > 0:
        nota += f'<div class="tb-nota">{_lineas_txt(cerradas)} {"completa o cancelada no se muestra" if cerradas == 1 else "completas o canceladas no se muestran"}.</div>'
    return f'<div class="tb-det">{tz.html_ruta_libre(_pasos_orden(o, lineas))}{_lista_lineas(lineas)}{datos}{nota}</div>'


def _html_orden(o, lineas: pd.DataFrame, abierta: bool = False) -> str:
    """Una orden como fila de la Vista general."""
    estatus = f'<span class="{_estatus_orden(o)}">{_esc(o.Derivado)}</span>'
    doc, prov, emp = _esc(o.Doc), _esc(o.Proveedor or "sin proveedor"), _esc(o.Empresa)
    return tb.html_fila(
        "tb-gO",
        [f'<b class="tb-n">{doc}</b><small>{_esc(o.Facturas)}</small>', f'<b>{prov}</b><small class="tb-cq">{emp}</small>',
         (emp, "tb-dq"), _esc(o.Responsable), fr.mini(_pasos_orden(o, lineas)), estatus, (_fd(o.ETA), "tb-n")],
        [(f'<b class="tb-n">{doc}</b>', estatus),
         (f"<b>{prov}</b>", f'<span class="tb-gris">ETA {_fd(o.ETA)}</span>' if _hay(o.ETA) else ""),
         (f'<span class="tb-gris">{_esc(o.Responsable)}</span>', "")],
        _detalle_orden(o, lineas), abierta)


def _guardado(d: dict, llave: tuple, hacer) -> str:
    """El HTML de una orden, armado una vez por lectura del Sheet (ver _armado) y no en cada clic."""
    if llave not in d["html"]:
        d["html"][llave] = hacer()
    return d["html"][llave]


def _por_doc(lineas: pd.DataFrame) -> dict:
    return {doc: g for doc, g in lineas.groupby("Doc", sort=False)} if len(lineas) else {}


# ------------------------------- pestañas -------------------------------------
def _contenedores(prefijo: str, v: pd.DataFrame) -> pd.DataFrame:
    """Los cinco contenedores sobre `v`, y `v` recortada por el que esté activo. Tocar el activo lo quita."""
    k = kpis(v)
    activo = st.session_state.get(f"{prefijo}_cont", "")
    pieza = lambda i, t, n, p, c: dict(id=i, titulo=t, valor=n, pie=p, color=c, activo=i == activo)   # noqa: E731
    tocado = tb.contenedores(prefijo, [
        dict(id="todas", titulo="Abiertas", valor=k["abiertas"], pie="orden" if k["abiertas"] == 1 else "órdenes", color="marino",
             activo=not activo, base=True),
        pieza("SinDespachar", "Sin despachar", k["sin_despachar"], "orden" if k["sin_despachar"] == 1 else "órdenes", "azul"),
        pieza("Backorder", "Backorder o parcial", k["backorder"], "con línea en espera", "ambar"),
        pieza("Camino", "En camino", k["camino"], "despachadas", "teal"),
        pieza("viejas", "Sin actualizar", k["viejas"], f"más de {DIAS_SIN_ACTUALIZAR} días", "rojo")])
    if tocado:
        st.session_state[f"{prefijo}_cont"] = "" if tocado in ("todas", activo) else tocado
        tb.recargar()
    if activo == "viejas":
        return v[[es_viejo(d) for d in v["Dias"]]]
    return v[v[activo].astype(bool)] if activo else v


def _vista_general(estado: dict, usuario: str, rol: str) -> None:
    d = estado["d"]
    o, l = d["ordenes"], d["lineas"]
    if o.empty:
        st.info("No hay órdenes abiertas. Se cargan en el Sheet de órdenes o con la carga masiva.")
        return
    resps = ["Todos"] + sorted(o["Responsable"].unique())
    mio = usuario if rol == "compras" and usuario in resps else "Todos"
    with st.container(key="tbflt_oc_g", horizontal=True):
        q = st.text_input("Buscar", key="oc_g_q", placeholder="Orden, factura, material o descripción")
        r = _filtro("Responsable", resps, "oc_g_resp", mio)
        p = _filtro("Proveedor", ["Todos"] + sorted({p for p in o["Proveedor"] if p}), "oc_g_prov")
        e = _filtro("Estatus", ["Todos"] + sorted(o["Derivado"].unique()), "oc_g_est")
        em = _filtro("Empresa", ["Todas"] + sorted({e for e in o["Empresa"] if e}), "oc_g_emp", "Todas")
        _cierre_filtros("oc_g", {"oc_g_q": "", "oc_g_resp": "Todos", "oc_g_prov": "Todos", "oc_g_est": "Todos", "oc_g_emp": "Todas"})
    v = o
    for columna, valor in (("Responsable", r), ("Proveedor", p), ("Derivado", e), ("Empresa", em)):
        if valor not in ("Todos", "Todas"):
            v = v[v[columna] == valor]
    if q.strip():
        v = v[v["Haystack"].str.contains(_norm(q), regex=False)]
    v = _contenedores("oc_g", v)
    n = tb.filas_a_la_vista("oc_g", (q, r, p, e, em, st.session_state.get("oc_g_cont", "")))
    vacia = l.iloc[0:0]
    html = lambda x: _guardado(d, ("orden", x.Doc), lambda: _html_orden(x, d["por_doc"].get(x.Doc, vacia)))   # noqa: E731
    puede = rol in ROLES_ESCRITURA
    with st.container(key="tbl_oc_g", gap=None):
        cabeza = tb.encabezado_tabla("tb-gO", ["Orden", "Proveedor", ("Empresa", "tb-dq"), "Responsable", "Ruta", "Estatus", "ETA"])
        if v.empty:
            st.markdown(cabeza + '<div class="tb-vacio">Ninguna orden coincide con este filtro.</div>', unsafe_allow_html=True)
        elif not puede:
            st.markdown(cabeza + "".join(html(x) for x in v.head(n).itertuples()), unsafe_allow_html=True)
        else:
            st.markdown(cabeza, unsafe_allow_html=True)
            for x in v.head(n).itertuples():
                with tb.fila_con_acciones(f"oc_{_slug(x.Doc)}", html(x), horizontal=False):
                    _acciones_orden(d, x.Doc)
    tb.pie_de_tabla("oc_g", len(v), n, descarga=dict(
        label="Descargar CSV", data=lambda: _csv(v.drop(columns=["Haystack"])), file_name="ordenes_de_compra.csv",
        mime="text/csv", key="oc_g_csv"))
    if d["cerradas"]:
        with st.container(key="tbpie_oc_g"):
            st.caption(f"{d['cerradas']} orden completa o cancelada no se muestra." if d["cerradas"] == 1
                       else f"{d['cerradas']} órdenes completas o canceladas no se muestran.")


def _alternar_edicion(doc: str):
    st.session_state["oc_editar"] = None if st.session_state.get("oc_editar") == doc else doc


def _acciones_orden(d: dict, doc: str) -> None:
    """Actualizar la orden sin salir de su fila: el mismo formulario de «Cargar y actualizar»."""
    abierta = st.session_state.get("oc_editar") == doc
    with st.container(horizontal=True, horizontal_alignment="center"):
        st.button("Cerrar" if abierta else "Actualizar orden", key=f"oc_act_{_slug(doc)}", type="tertiary" if abierta else "secondary",
                  on_click=_alternar_edicion, args=(doc,))
    if abierta:
        with st.container(key=f"tbform_ancho_oc_{_slug(doc)}", border=True):
            _form_editar(d, doc, "fila")


def _slug(t: str) -> str:
    return re.sub(r"\W+", "_", str(t))


def _html_orden_de_lista(x, lineas: pd.DataFrame) -> str:
    return (f'<details class="tb-so"><summary class="r"><span><b class="tb-n">{_esc(x.Doc)}</b></span>'
            f'<span class="der">{_esc(x.Proveedor or "sin proveedor")}</span>'
            f'<span class="{_estatus_orden(x)}">{_esc(x.Derivado)}</span><span class="der">{_actualizado(x.Dias, x.SinSello)}</span>'
            f'<span class="tb-ch"></span></summary>{_lista_lineas(lineas)}{_comentarios(x)}</details>')


def _html_responsable(nombre: str, sub: pd.DataFrame, d: dict, vacia: pd.DataFrame) -> str:
    """Un responsable como fila. Al abrirla, sus órdenes; cada una se abre a su vez con sus líneas."""
    k = kpis(sub)
    num = lambda n, clase="": f'<b class="tb-n {clase if n else "tb-gris"}">{n}</b>'   # noqa: E731
    ini = "".join(p[0] for p in nombre.split()[:2]).upper() or "?"
    quien = f'<span class="tb-av">{_esc(ini)}</span><b>{_esc(nombre)}</b>'
    filas = [_guardado(d, ("lista", x.Doc), lambda x=x: _html_orden_de_lista(x, d["por_doc"].get(x.Doc, vacia)))
             for x in sub.itertuples()]
    lista = '<div class="tb-nota">Sin órdenes abiertas.</div>' if not filas else ('<div class="tb-li R"><div class="r cab"><span>Orden</span><span>Proveedor</span><span>Estatus</span>'
             '<span>Actualizado</span><span></span></div>' + "".join(filas) + "</div>")
    abiertas = _ordenes_txt(k["abiertas"])
    return tb.html_fila(
        "tb-gA", [quien, num(k["abiertas"]), num(k["sin_despachar"]), num(k["backorder"], "tb-ambar"), num(k["viejas"], "tb-rojo")],
        [(quien, abiertas), (f'<span class="tb-gris">{k["backorder"]} en backorder o parcial</span>',
                             f'<span class="{"tb-rojo" if k["viejas"] else "tb-gris"}">{k["viejas"]} sin actualizar</span>')],
        f'<div class="tb-det">{lista}</div>')


def _vista_responsable(estado: dict, usuario: str, rol: str) -> None:
    d = estado["d"]
    o, l = d["ordenes"], d["lineas"]
    equipo = d["equipo"]
    if o.empty and not equipo:
        st.info("No hay órdenes abiertas.")
        return
    with st.container(key="tbflt_oc_r", horizontal=True):
        q = st.text_input("Buscar", key="oc_r_q", placeholder="Responsable, orden, material o descripción")
        em = _filtro("Empresa", ["Todas"] + sorted({e for e in o["Empresa"] if e}), "oc_r_emp", "Todas")
        _cierre_filtros("oc_r", {"oc_r_q": "", "oc_r_emp": "Todas"})
    v = o if em == "Todas" else o[o["Empresa"] == em]
    if q.strip():
        v = v[v["Haystack"].str.contains(_norm(q), regex=False)]
    filtrado = em != "Todas" or q.strip()
    resps = sorted(set(v["Responsable"]) | (set() if filtrado else set(equipo)), key=lambda x: (x == SIN_ASIGNAR, x))
    if rol == "compras" and usuario in resps:
        resps = [usuario] + [x for x in resps if x != usuario]
    vacia = l.iloc[0:0]
    with st.container(key="tbl_oc_r", gap=None):
        st.markdown(tb.encabezado_tabla("tb-gA", ["Responsable", "Órdenes abiertas", "Sin despachar", "Backorder o parcial", "Sin actualizar"])
                    + ("" if resps else '<div class="tb-vacio">Ninguna orden coincide con este filtro.</div>'), unsafe_allow_html=True)
        for nombre in resps:
            sub = v[v["Responsable"] == nombre]
            with tb.fila_con_acciones(f"ocr_{_slug(nombre)}", _html_responsable(nombre, sub, d, vacia)):
                if sub.empty:
                    continue
                st.download_button("Descargar sus líneas", lambda sub=sub: _csv(l[l["Doc"].isin(sub["Doc"])].drop(columns=["Responsable", "Pasos", "Rango", "ETASheet"])),
                                   f"pendientes_{_slug(nombre)}.csv", "text/csv", key=f"oc_r_csv_{_slug(nombre)}", type="tertiary", on_click="ignore")


def _columnas_desglose(v: pd.DataFrame, una_orden: bool) -> list:
    """[(nombre, ancho, ancho en tableta o None)] de Desglose. Despachada y Pendiente salen cuando algo se despachó o
    espera al proveedor (si no, repiten lo pedido), y la ETA cuando alguna línea la trae."""
    avance = bool((v["Desp"].fillna(0) > 0).any() or (v["Estatus"] == "BACKORDER").any())
    todas = [("Posición" if una_orden else "Orden", "minmax(7rem,.95fr)", "6.2rem", True), ("Material", "minmax(0,.9fr)", None, True),
             ("Descripción", "minmax(0,1.6fr)", "minmax(0,1.8fr)", True), ("Pedida", "minmax(4.6rem,.5fr)", "minmax(3.4rem,.5fr)", True),
             ("Despachada", "6rem", "5.2rem", avance), ("Pendiente", "5.4rem", "4.6rem", avance),
             ("Etapa", "minmax(0,1fr)", "minmax(5.6rem,1fr)", True), ("ETA", "minmax(0,.9fr)", "5.6rem", any(_hay(x) for x in v["ETA"]))]
    return [(n, a, m) for n, a, m, si in todas if si]


def _html_linea(r, una_orden: bool = False, columnas: tuple = ("Despachada", "Pendiente", "ETA")) -> str:
    """Una línea de orden como fila de Desglose; al abrirla, su recorrido y todo lo que trae el Sheet. `una_orden`: el
    filtro ya dice de cuál es, así que manda la posición."""
    tramos = _tramos(r)
    texto = tramos[0][2] if len(tramos) == 1 else "Despacho parcial"
    estatus = f'<span class="{_color(texto)}">{_esc(texto)}</span>'
    datos = tb.datos_fila([
        ("Material", r.Material, True), ("Material antiguo", r.MatAnt), ("Proveedor", r.Proveedor),
        ("Responsable", r.Responsable), ("Cliente", r.Cliente), ("Factura", r.Factura),
        ("Consolidador", r.Transp), ("BL / guía", r.BL), ("Salida de fábrica", _fd(r.SalFab)),
        ("En consolidador", _fd(r.Consol)), ("Embarque", _fd(r.Embarque)), ("Puerto", r.Puerto), ("Almacén", r.Almacen),
        ("Despacho", _etq(r.Despacho) if r.Despacho else "")], amplia=True)
    nota = f'<div class="tb-nota">Comentario: <b>{_esc(r.Coment)}</b></div>' if r.Coment else ""
    pendientes = f"{_cant(r.Pend)} de {_cant(r.Pedida)} pendientes" if "Pendiente" in columnas else f"{_cant(r.Pedida)} pedidas"
    return tb.html_fila(
        "tb-gD",
        [f'<b class="tb-n">{_esc(r.Pos)}</b>' if una_orden else f'<b class="tb-n">{_esc(r.Doc)}</b><small>Posición {_esc(r.Pos)}</small>', (_esc(r.Material), "tb-n tb-dq"),
         f'<b>{_esc(r.Texto)}</b><small class="tb-cq">{_esc(r.Material)}</small>', (_cant(r.Pedida), "tb-n")]
        + ([(_cant(r.Desp), "tb-n")] if "Despachada" in columnas else [])
        + ([f'<span class="tb-n {_falta(r)}">{_cant(r.Pend)}</span>'] if "Pendiente" in columnas else [])
        + [estatus] + ([(_fd(r.ETA), "tb-n")] if "ETA" in columnas else []),
        [(f"<b>{_esc(r.Texto or r.Material)}</b>", estatus),
         (f'<span class="tb-gris tb-n">{"Posición" if una_orden else _esc(r.Doc) + ", posición"} {_esc(r.Pos)}</span>',
          f'<span class="{_falta(r) or "tb-gris"}">{pendientes}</span>'),
         (f'<span class="tb-gris">ETA {_fd(r.ETA)}</span>' if _hay(r.ETA) else "", "")],
        f'<div class="tb-det">{tz.html_ruta_libre(r.Pasos)}{datos}{nota}<div style="height:.8rem"></div></div>')


def _vista_desglose(estado: dict, usuario: str, rol: str) -> None:
    d = estado["d"]
    l = d["lineas"]
    if l.empty:
        st.info("No hay líneas abiertas en la pestaña Desglose.")
        return
    with st.container(key="tbflt_oc_d", horizontal=True):
        q = st.text_input("Buscar", key="oc_d_q", placeholder="Material, descripción o cliente")
        r = _filtro("Responsable", ["Todos"] + sorted(l["Responsable"].unique()), "oc_d_resp", usuario if rol == "compras" else "Todos")
        docs_r = sorted(l["Doc"].unique() if r == "Todos" else l.loc[l["Responsable"] == r, "Doc"].unique())
        dc = _filtro("Orden", ["Todas"] + docs_r, "oc_d_doc", "Todas")
        es = _filtro("Etapa", ["Todos"] + list(dict.fromkeys(l.sort_values("Rango")["Etapa"])), "oc_d_est")
        tr = _filtro("Consolidador", ["Todos"] + sorted({x for x in l["Transp"] if x}), "oc_d_tr")
        _cierre_filtros("oc_d", {"oc_d_q": "", "oc_d_resp": "Todos", "oc_d_doc": "Todas", "oc_d_est": "Todos", "oc_d_tr": "Todos"})
    v = l
    if r != "Todos":
        v = v[v["Responsable"] == r]
    if dc != "Todas":
        v = v[v["Doc"] == dc]
    if es != "Todos":
        v = v[v["Etapa"] == es]
    if tr != "Todos":
        v = v[v["Transp"] == tr]
    if q.strip():
        v = v[d["texto_lineas"].loc[v.index].str.contains(_norm(q), regex=False)]
    pend, docs = v["Pend"].fillna(0), v["Doc"].nunique()
    solo_pend = st.session_state.get("oc_d_cont", "") == "pendientes"
    tocado = tb.contenedores("oc_d", [
        dict(id="lineas", titulo="Líneas", valor=len(v), pie=f"en {_ordenes_txt(docs)}", color="marino", fijo=True),
        dict(id="pedidas", titulo="Pedidas", valor=_cant(v["Pedida"].fillna(0).sum()), pie="unidades", color="azul", fijo=True),
        dict(id="despachadas", titulo="Despachadas", valor=_cant(v["Desp"].fillna(0).sum()), pie="unidades", color="teal", fijo=True),
        dict(id="pendientes", titulo="Pendientes", valor=_cant(pend.sum()), pie="unidades", color="rojo", activo=solo_pend)])
    if tocado == "pendientes":
        st.session_state["oc_d_cont"] = "" if solo_pend else "pendientes"
        tb.recargar()
    if solo_pend:
        v = v[pend > 0]
    n = tb.filas_a_la_vista("oc_d", (q, r, dc, es, tr, solo_pend))
    with st.container(key="tbl_oc_d", gap=None):
        una, cols = dc != "Todas", _columnas_desglose(v, dc != "Todas")
        nombres = tuple(c for c, *_ in cols)
        st.markdown(f'<style>.st-key-tbl_oc_d{{--d:{" ".join(a for _, a, _ in cols)} 1rem;'
                    f'--dm:{" ".join(m for *_, m in cols if m)} .9rem}}</style>', unsafe_allow_html=True)
        st.markdown(tb.encabezado_tabla("tb-gD", [(c, "tb-dq") if c == "Material" else c for c in nombres])
                    + ("".join(_html_linea(x, una, nombres) for x in v.head(n).itertuples()) if len(v)
                       else '<div class="tb-vacio">Ninguna línea coincide con este filtro.</div>'), unsafe_allow_html=True)
    tb.pie_de_tabla("oc_d", len(v), n, descarga=dict(
        label="Descargar CSV", data=lambda: _csv(v.drop(columns=["Responsable", "Proveedor", "Pasos", "Rango", "ETASheet"])),
        file_name="desglose_ordenes.csv", mime="text/csv", key="oc_d_csv"))


# ------------------------------- carga y edición ------------------------------
@st.cache_data(max_entries=4, show_spinner="Leyendo el PDF…")
def _leer_pdfs_cache(archivos: tuple, nombres: tuple) -> dict:
    return leer_pdfs(list(archivos), list(nombres))


def _resumen_pdfs(lineas: list, nuevas: list) -> pd.DataFrame:
    """Lo que se leyó de cada orden: para ver de un vistazo a quién va."""
    destino = {n["key"][0]: n["hoja"] for n in nuevas}
    filas: dict = {}
    for ln in lineas:
        f = filas.setdefault(ln["doc"], {"Orden": ln["doc"], "Proveedor": ln.get("prov") or "",
                                         "Solicitó": ln.get("solicitante_pdf") or "no dice",
                                         "Pestaña": destino.get(ln["doc"]) or ln.get("resp") or "",
                                         "Cliente": ln.get("cliente") or "", "Líneas": 0})
        f["Líneas"] += 1
    return pd.DataFrame(list(filas.values()))


def _ui_carga_masiva(t: dict, usuario: str, rol: str) -> None:
    st.markdown(tb.titulo("Cargar órdenes de compra"), unsafe_allow_html=True)
    st.caption("Sube el PDF de la orden (uno o varios): la app llena el Sheet y la orden queda en la pestaña de quien "
               "la solicitó. Si solo agrega datos, se guarda al subirlo; si cambiaría algo ya escrito, primero te lo "
               "muestra. También acepta Excel o CSV.")
    archivos = st.file_uploader("Archivos", type=["pdf", "xlsx", "csv"], accept_multiple_files=True, key="oc_archivo",
                                label_visibility="collapsed")
    st.download_button("Descargar plantilla", plantilla_excel, "plantilla_ordenes_compra.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="oc_plantilla", on_click="ignore")
    if not archivos:
        return
    pdfs = [a for a in archivos if a.name.lower().endswith(".pdf")]
    if pdfs and len(pdfs) != len(archivos) or not pdfs and len(archivos) > 1:
        st.warning("Sube los PDF juntos, o un solo Excel/CSV.")
        return
    nombre = ", ".join(a.name for a in archivos)
    if pdfs:
        tabs = tuple(h for h, i in t["hojas"].items() if i["resp"])
        leido = _leer_pdfs_cache(tuple((a.name, a.getvalue()) for a in pdfs), tabs)
    else:
        try:
            leido = leer_archivo(archivos[0].getvalue(), nombre)
        except ValueError as e:
            st.error(str(e))
            return
    plan = planificar(leido["lineas"], t, usuario, rol)
    rechazos = list(leido["rechazos"]) + list(plan["sin_destino"])
    firma = hashlib.md5(b"".join(a.getvalue() for a in archivos)).hexdigest()
    if pdfs and plan["hay_cambios"] and not rechazos and solo_agrega(plan) and st.session_state.get("oc_auto") != firma:
        st.session_state["oc_auto"] = firma   # un solo intento automático por archivo
        ok, msg = aplicar_carga(leido["lineas"], nombre, solo_agregar=True)
        if ok:
            st.session_state["oc_hecho"] = (firma, msg)
            avisar_tras_recarga(msg)
            st.rerun()
        st.error(msg)
    hecho = st.session_state.get("oc_hecho")
    if pdfs and hecho and hecho[0] == firma and not plan["hay_cambios"] and not rechazos:
        st.success(hecho[1])
        st.dataframe(_resumen_pdfs(leido["lineas"], []), hide_index=True, width="stretch")
        return
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Líneas nuevas", len(plan["nuevas"]))
    c2.metric("Líneas con cambios", len(plan["cambios"]))
    c3.metric("Sin cambio", plan["sin_cambio"])
    c4.metric("Rechazadas", len(rechazos))
    if pdfs and leido["lineas"]:
        st.dataframe(_resumen_pdfs(leido["lineas"], plan["nuevas"]), hide_index=True, width="stretch")
    elif plan["ord_nuevas"]:
        st.caption("Órdenes nuevas que se crean en la pestaña Órdenes: " + ", ".join(sorted(plan["ord_nuevas"])[:15]))
    destinos = {}
    for n in plan["nuevas"]:
        destinos[n["hoja"]] = destinos.get(n["hoja"], 0) + 1
    if destinos:
        st.caption("Líneas nuevas por pestaña: " + " · ".join(f"{h} {c}" for h, c in sorted(destinos.items())))
    if rechazos:
        with st.expander(f"Rechazadas ({len(rechazos)}): no se cargan", expanded=True):
            st.dataframe(pd.DataFrame([tuple(str(x) for x in r) for r in rechazos],
                                      columns=["Archivo o fila", "Documento", "Posición", "Motivo"]),
                         hide_index=True, width="stretch")
    if leido["avisos"]:
        with st.expander(f"Avisos ({len(leido['avisos'])})"):
            for a in leido["avisos"][:40]:
                st.write(a)
    if plan["cambios"]:
        with st.expander(f"Cambios en líneas existentes ({len(plan['cambios'])})"):
            filas = [{"Pestaña": c["hoja"], "Línea": f"{c['key'][0]}/{c['key'][1]}", "Campo": NOMBRE_D[k], "Antes": _texto(a), "Ahora": _texto(n)}
                     for c in plan["cambios"] for k, (a, n) in c["cambios"].items()][:300]
            st.dataframe(pd.DataFrame(filas), hide_index=True, width="stretch")
    if not plan["hay_cambios"]:
        st.info("No hay nada nuevo: el Sheet ya tiene esos datos." if not rechazos else "No hay nada que guardar.")
        return
    st.caption("Al guardar, la comparación se repite con el Sheet en ese momento.")
    if st.button(f"Aplicar carga ({len(plan['nuevas'])} nuevas, {len(plan['cambios'])} actualizadas)", type="primary",
                 key="oc_aplicar"):
        ok, msg = aplicar_carga(leido["lineas"], nombre)
        if ok:
            avisar_tras_recarga(msg)
            st.rerun()
        else:
            st.error(msg)


def _ui_editar(d: dict) -> None:
    st.markdown(tb.titulo("Actualizar una orden"), unsafe_allow_html=True)
    o = d["ordenes"]
    if o.empty:
        st.info("No hay órdenes abiertas para actualizar.")
        return
    docs = list(o["Doc"])
    etiqueta = {x.Doc: f"{x.Doc} · {x.Proveedor or 'sin proveedor'} · {x.Responsable}" for x in o.itertuples()}
    _form_editar(d, st.selectbox("Orden", docs, format_func=lambda x: etiqueta[x], key="oc_e_doc"))


def _form_editar(d: dict, doc: str, pre: str = "") -> None:
    """Formulario de una orden y sus líneas. `pre` distingue el de la fila del de «Cargar y actualizar»."""
    o, l = d["ordenes"], d["lineas"]
    ord_ = o[o["Doc"] == doc].iloc[0]
    lin = l[l["Doc"] == doc].reset_index(drop=True)
    firma = hashlib.md5(repr((ord_.Proveedor, ord_.Responsable, ord_.Empresa, ord_.EstatusOrden, ord_.Comentario,
                              lin[["Pos", "Desp", "Estatus", "Despacho", "Transp", "SalFab", "Consol", "Embarque", "BL",
                                   "ETASheet", "Puerto", "Almacen", "Coment"]].astype(str).values.tolist())).encode()).hexdigest()[:8]
    resp_actual = "" if ord_.Responsable == SIN_ASIGNAR else ord_.Responsable
    with st.form(f"oc_form{pre}_{_slug(doc)}_{firma}", border=not pre):
        c1, c2, c3, c4 = st.columns(4)
        prov = c1.text_input("Proveedor", ord_.Proveedor)
        con_pestana = bool(ord_.PorPestana)
        resp = c2.text_input("Responsable", resp_actual, disabled=con_pestana,
                             help="Lo define la pestaña donde están las líneas. Para cambiarlo, mueve las filas de la "
                                  "orden a la pestaña de la otra persona en el Sheet." if con_pestana else None)
        emp = c3.selectbox("Empresa", [""] + EMPRESAS, index=([""] + EMPRESAS).index(ord_.Empresa)
                           if ord_.Empresa in EMPRESAS else 0, format_func=lambda e: e or "— Sin asignar —")
        est = c4.selectbox("Estatus de la orden", ESTATUS_ORDEN, index=ESTATUS_ORDEN.index(ord_.EstatusOrden)
                           if ord_.EstatusOrden in ESTATUS_ORDEN else 0,
                           help="COMPLETA o CANCELADA: la orden y sus líneas dejan de verse en la plataforma.")
        coment = st.text_area("Comentario para Taller", ord_.Comentario, height=80)
        st.caption("Líneas (la cantidad pedida no se edita aquí). Un estatus COMPLETO o CANCELADO oculta esa línea.")
        st.caption("Para un mismo embarque: marca las líneas en «Sel.» (o «Todas»), llena aquí abajo lo que aplique y "
                   "guarda. Lo que dejes vacío no cambia.")
        m1, m2, m3, m4, m5 = st.columns(5)
        lote = {"transp": m1.text_input("Consolidador", key=f"oc_lc{pre}_{_slug(doc)}_{firma}").strip().upper() or None,
                "salfab": m2.date_input("Salió de fábrica", None, format="DD/MM/YYYY", key=f"oc_lf{pre}_{_slug(doc)}_{firma}"),
                "consol": m3.date_input("Llegó al consolidador", None, format="DD/MM/YYYY", key=f"oc_ln{pre}_{_slug(doc)}_{firma}"),
                "embarque": m4.date_input("Embarque", None, format="DD/MM/YYYY", key=f"oc_le{pre}_{_slug(doc)}_{firma}"),
                "bl": m5.text_input("BL / guía", key=f"oc_lb{pre}_{_slug(doc)}_{firma}").strip() or None}
        todas = st.checkbox("Todas las líneas", key=f"oc_lt{pre}_{_slug(doc)}_{firma}")
        base = pd.DataFrame({
            "Sel.": False, "Pos": lin["Pos"], "Descripción": lin["Texto"], "Pedida": lin["Pedida"], "Despachada": lin["Desp"],
            "Estatus": lin["Estatus"].replace("", None), "Despacho": lin["Despacho"].replace("", None),
            "Transportista": lin["Transp"].replace("", None),
            "Salió de fábrica": lin["SalFab"], "En consolidador": lin["Consol"], "Embarque": lin["Embarque"],
            "BL / guía": lin["BL"].replace("", None), "ETA": lin["ETASheet"], "Puerto": lin["Puerto"].replace("", None),
            "Almacén": lin["Almacen"].replace("", None), "Comentario": lin["Coment"].replace("", None)})
        base = base.drop(columns=[c for c, k in (("Despacho", "estatus2"), ("Puerto", "puerto")) if k not in d["columnas"]])
        editado = st.data_editor(
            base, hide_index=True, width="stretch", key=f"oc_ed{pre}_{_slug(doc)}_{firma}",
            disabled=["Pos", "Descripción", "Pedida"],
            column_config={
                "Despachada": st.column_config.NumberColumn(min_value=0, format="%g"),
                "Estatus": st.column_config.SelectboxColumn(options=ESTATUS_LINEA),
                "Despacho": st.column_config.SelectboxColumn(options=ESTATUS_DESPACHO,
                                                             help="2.º ESTATUS del Sheet: informativo."),
                "Transportista": st.column_config.TextColumn("Consolidador"),
                "Salió de fábrica": st.column_config.DateColumn(format="DD/MM/YYYY"),
                "En consolidador": st.column_config.DateColumn(format="DD/MM/YYYY"),
                "Embarque": st.column_config.DateColumn(format="DD/MM/YYYY"),
                "ETA": st.column_config.DateColumn(format="DD/MM/YYYY")})
        guardar = st.form_submit_button("Guardar cambios", type="primary")
    if not guardar:
        return
    nuevos_o = {"prov": prov.strip() or None, "resp": resp.strip() or None, "emp": emp or None, "est": est,
                "coment": coment.strip() or None}
    antes_o = {"prov": ord_.Proveedor or None, "resp": resp_actual or None, "emp": ord_.Empresa or None,
               "est": ord_.EstatusOrden, "coment": ord_.Comentario or None}
    cam_o = {k: (antes_o[k], nuevos_o[k]) for k in nuevos_o if _comparable(k, nuevos_o[k], True) != _comparable(k, antes_o[k], True)}
    mapa = {"Despachada": "desp", "Estatus": "estatus", "Despacho": "estatus2", "Transportista": "transp", "Embarque": "embarque", "ETA": "eta",
            "Salió de fábrica": "salfab", "En consolidador": "consol", "BL / guía": "bl",
            "Puerto": "puerto", "Almacén": "almacen", "Comentario": "coment"}
    cam_l = {}
    lote = {k: v for k, v in lote.items() if v is not None}
    if lote and not todas and not editado["Sel."].any():
        st.error("Llenaste datos del embarque pero no marcaste líneas. Marca «Sel.» o «Todas las líneas».")
        return
    for i in range(len(base)):
        pos = base.loc[i, "Pos"]
        cam = {}
        for col, k in mapa.items():
            if col not in base.columns:
                continue
            a, n = base.loc[i, col], editado.loc[i, col]
            a, n = _comparable(k, a if not pd.isna(a) else None), _comparable(k, n if not pd.isna(n) else None)
            if k == "transp" and isinstance(n, str):
                n = n.upper()
            if (todas or bool(editado.loc[i, "Sel."])) and k in lote:
                n = lote[k]
            if a != n:
                cam[k] = (a, n)
        if cam:
            cam_l[pos] = cam
    if "emp" in cam_o and cam_o["emp"][1] is None and cam_o["emp"][0] is None:
        del cam_o["emp"]
    ok, msg = guardar_edicion(doc, cam_o, cam_l)
    if ok:
        st.session_state["oc_editar"] = None
        avisar_tras_recarga(msg)
        st.rerun()
    else:
        st.error(msg)


def _vista_cargar(estado: dict, usuario: str, rol: str) -> None:
    with st.container(key="tbcargar"):   # títulos, textos y botones centrados (v6.6)
        _ui_carga_masiva(estado["t"], usuario, rol)
        st.divider()
        _ui_editar(estado["d"])


def _cargas(t: dict, principal: dict) -> tuple:
    """({clave_bl: info} de la plataforma de Cargas, aviso). Solo se cruza si alguna línea trae BL."""
    bls = [b for ln in t["lineas"] if ln.get("bl") for b in [ln["bl"], *fr.partir_bl(ln["bl"])]]
    if not bls:
        return {}, ""
    try:
        if principal["vacia"]:
            return {}, "No se pudo leer el flujo de Cargas: puerto, declaración y pagos pueden verse incompletos."
        cargos, aviso = tz.leer_cargos(principal, bls)
        return fr.indice_cargas(principal, cargos), aviso
    except Exception:  # noqa: BLE001 - la sección sigue con lo que hay en el Sheet de órdenes
        return {}, "No se pudo leer el flujo de Cargas: puerto, declaración y pagos pueden verse incompletos."


@st.cache_resource(max_entries=3, show_spinner=False)
def _armado(llave: str, _datos: dict, _principal: dict, hoy) -> dict:
    """Tablas y vistas de una lectura (`llave` la identifica), hechas una vez y compartidas por todas las sesiones
    (v7.0): antes se rehacían en cada clic. Nadie las modifica después; "html" guarda cada orden ya dibujada."""
    t = tablas(_datos["o"], _datos["d"], _datos["resp"], _datos.get("e"))
    if t["faltan_duro"]:
        return {"t": t, "d": None, "aviso": ""}
    cargas, aviso = _cargas(t, _principal)
    d = construir(t, hoy, cargas)
    l = d["lineas"]
    campos = ("Doc", "Material", "MatAnt", "NParte", "Texto", "Cliente", "Solicitante", "Factura", "BL")
    d |= {"html": {}, "por_doc": _por_doc(l),
          "equipo": [n for n in _datos["resp"].values() if n],   # todos los de Listas con pestaña, tengan o no órdenes
          "texto_lineas": pd.Series([_norm(" ".join(str(x) for x in f)) for f in zip(*(l[c] for c in campos))],
                                    index=l.index, dtype=object)}
    return {"t": t, "d": d, "aviso": aviso}


def _estado(token: str) -> dict:
    """La lectura vigente y, si se puede trabajar con ella, todo lo que dibujan las pestañas ("d", "t" y "aviso")."""
    datos = cargar(token)
    if datos["vacia"] or datos["faltan"]:
        return {"datos": datos, "t": None, "d": None, "aviso": ""}
    principal = sio.cargar_todo()
    return {"datos": datos, **_armado(f"{datos['hora']}|{tz.huella_cargos(principal)}", datos, principal, hoy_rd())}


@st.fragment
def _pestana(vista, estado: dict, rol: str) -> None:
    """Una pestaña. Como fragmento, filtrar o abrir algo en ella no recalcula las otras tres (v7.0). Un fallo se
    muestra dentro y no tumba las demás."""
    try:
        frescas = st.session_state.setdefault("_oc_frescas", set())
        if vista.__name__ in frescas:
            frescas.discard(vista.__name__)      # corrida completa: `estado` es de ahora mismo
        else:
            nuevo = _estado(sio.token_lectura())
            estado = nuevo if nuevo["d"] else estado
        vista(estado, sio.usuario_actual(), rol)
    except Exception as e:  # noqa: BLE001
        st.error(f"Error en esta vista de órdenes de compra: {e}")


def panel_ordenes(rol: str, token: str = "") -> None:
    """Contenido de la sección «Órdenes de compra». `token`: ver _leer_remoto."""
    st.markdown(tz.CSS, unsafe_allow_html=True)   # la ruta de etapas
    _encabezado()
    estado = _estado(token)
    datos, t, d = estado["datos"], estado["t"], estado["d"]
    if datos["error"]:
        avisar_lectura(datos["error"], None if datos["vacia"] else datos["hora"])
    if datos["vacia"]:
        return
    if datos["faltan"]:
        st.warning("Al Sheet de órdenes le falta: " + ", ".join(datos["faltan"])
                   + f". La pestaña de órdenes debe llamarse «{PESTANA_ORDENES}»; cada responsable de la columna "
                     f"RESPONSABLE de «{PESTANA_LISTAS}» debe tener una pestaña con su nombre.")
        return
    if t["faltan_duro"]:
        st.error("Faltan columnas en el Sheet de órdenes: " + ", ".join(t["faltan_duro"]))
        return
    if estado["aviso"]:
        st.warning(estado["aviso"])
    vistas = {"Vista general": _vista_general, "Por responsable": _vista_responsable, "Desglose": _vista_desglose}
    if rol in ROLES_ESCRITURA:
        vistas["Cargar y actualizar"] = _vista_cargar
    st.session_state["_oc_frescas"] = {v.__name__ for v in vistas.values()}
    with st.container(key="tbtabs_ordenes"):
        tabs = st.tabs(list(vistas))
    for tab, vista in zip(tabs, vistas.values()):
        with tab:
            _pestana(vista, estado, rol)
    if rol == "admin":
        avisos = list(d["avisos"])
        if datos.get("sin_hoja"):
            avisos.append("Responsables de Listas que no tienen pestaña (créala con su nombre): "
                          + ", ".join(datos["sin_hoja"]))
        if d["completas_abiertas"]:
            avisos.append("Órdenes con TODAS sus líneas completas que siguen ABIERTA (ciérralas con COMPLETA): "
                          + ", ".join(d["completas_abiertas"][:15]))
        tb.datos_por_revisar("oc", avisos, 60)
