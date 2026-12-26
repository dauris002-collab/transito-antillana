"""
sheets_io.py — Capa de acceso a Google Sheets para Antillana Comercial.

Conexión, lectura, escritura, caché de datos, reintentos ante errores de la
API, bitácora y accesores de configuración (Secrets). Sin lógica de negocio:
solo constantes de columnas/pestañas y las funciones que hablan directamente
con el Google Sheet. Es la capa de abajo: los demás módulos la importan y ella
no importa ninguno al cargarse.
"""

from __future__ import annotations

import copy
import hashlib
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache, wraps
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import gspread
import gspread.exceptions
import pandas as pd
import requests.exceptions
import streamlit as st
from google.auth.exceptions import TransportError
from google.oauth2.service_account import Credentials
from gspread.utils import rowcol_to_a1


ZONA_RD = ZoneInfo("America/Santo_Domingo")


COL_BL = "BL"


COL_DESC = "Descripcion"


COL_CANT = "Cantidad"


COL_PAIS = "Pais_Origen"


# El ETA es la fecha que el equipo mantiene actualizada y la que todos conocen.
# Es ESTIMADA mientras nadie confirme la llegada; una vez confirmada (ver
# COL_LLEGO) pasa a valerse como la fecha real de llegada a puerto.
COL_ETA = "Llegada a Puerto (ETA)"


# Confirmación de llegada: "SI" (llegó), "NO" (se verificó que NO llegó) o vacío
# (nadie ha revisado). Sustituye a la vieja columna Estatus_Llegada.
#
# La fecha de llegada NO se teclea aparte: cuando esto dice SI, la fecha de
# llegada es el ETA. Así nadie escribe la misma fecha dos veces. El precio es
# que si el ETA se mueve DESPUÉS de confirmar, la fecha de llegada se mueve con
# él; por eso al archivar se congela en Fecha_Llegada_Puerto (ver
# marcar_como_recibido), que es lo que después se lee como histórico.
COL_LLEGO = "¿Llegó? SI/NO"


LLEGO_SI = "SI"


LLEGO_NO = "NO"


COL_DIAS_PUERTO = "Dias en puerto"     # existe en el Sheet; la app lo calcula en vivo y no lo escribe


COL_ACTUALIZACION = "Fecha_Actualizacion"  # el Sheet lo tiene con tilde; _norm lo resuelve


COL_ACTUALIZADO_POR = "Actualizado_Por"    # la app la crea sola la primera vez que escribe


# Modo de transporte de ESTE embarque en particular. Antes "Aéreos" era una
# categoría/pestaña propia y la app deducía avión-vs-barco mirando a qué
# categoría pertenecía la fila. Ya no: ahora cualquier categoría (Montacargas,
# Generadores, etc.) puede tener embarques por avión o por barco, así que el
# modo de transporte es un dato de la FILA, no de la pestaña. Vacío se trata
# como Marítimo (ver es_aereo() en logica.py) -- así las filas viejas, de
# antes de que existiera esta columna, no quedan mal clasificadas.
COL_VIA = "Via_Transporte"


VIA_AEREA = "Aéreo"


VIA_MARITIMA = "Marítimo"


# --- Columnas opcionales por categoría --------------------------------------
# Ninguna de estas aplica a todas las pestañas, y por eso NO están en
# REQUIRED_COLUMNS: si la pestaña no la trae, la app ni la pide ni la crea.
COL_MODELO = "Modelo_Serie"          # Montacargas, Construcción y Minería, Agrícola, Elevadores, Generadores, Consolidados


COL_FECHA_SALIDA = "Fecha_Salida"    # la trae quien la conoce (booking del forwarder/naviera)


COL_OC = "OC"                        # Carga Suelta y General


COL_EE = "EE"                        # Carga Suelta y General


# Cliente del embarque, en las nueve categorías (v6.5). En el Sheet el encabezado es «Cliente»; «CLIENTE / STOCK» es
# el nombre anterior: queda como nombre interno y se sigue leyendo (ver _norm_encabezado).
COL_CLIENTE_STOCK = "CLIENTE / STOCK"
ENCABEZADO_CLIENTE = "Cliente"


# Cómo escribe la app un encabezado que tiene que crear, cuando no es igual a su nombre interno.
ENCABEZADO_EN_SHEET = {COL_CLIENTE_STOCK: ENCABEZADO_CLIENTE}


# Empresa dueña del embarque en tránsito. Solo se LLENA en las pestañas donde la
# empresa no sale de la categoría (General, Aéreos, Carga Suelta, Consolidados);
# en el resto la app la deduce de la categoría (ver logica.EMPRESA_POR_CATEGORIA).
# Mismo encabezado que COL_EMPRESA de Pagos, pero es otra pestaña y otro dato.
COL_EMPRESA_EMBARQUE = "Empresa"


# Cotejo manual de liquidación (v5.45, DECISIONS #51): con fecha = liquidado. La escribe
# trazabilidad.py; está en OPCIONALES_CATEGORIA para que viaje al archivar y al revertir.
COL_FECHA_LIQUIDADO = "Fecha_Liquidado"


OPCIONALES_CATEGORIA = [COL_MODELO, COL_FECHA_SALIDA, COL_OC, COL_EE, COL_CLIENTE_STOCK,
                        COL_EMPRESA_EMBARQUE, COL_FECHA_LIQUIDADO]


# Congelado de la llegada. Esta columna NO vive en las pestañas de categoría
# (ahí la llegada es COL_LLEGO + el ETA): solo se escribe al archivar, para que
# el histórico conserve la fecha que valía en ese momento aunque el ETA se
# mueva después.
COL_FECHA_LLEGADA_PUERTO = "Fecha_Llegada_Puerto"


COL_FECHA_DECLARACION = "Fecha_Declaracion"          # recepción y declaración ante Aduanas


# Entrada a almacén. Tampoco es una etapa del tablero activo: es el sello del
# momento de archivar, y por eso vive únicamente en "Recibido (Mes)".
COL_FECHA_ALMACEN = "Fecha_Almacen"
COL_TIPO_RECEPCION = "Tipo_Recepcion"      # vacío = recepción normal en almacén propio
ENVIADO_CLIENTE = "Enviado al Cliente"   # fue directo al cliente: tampoco hay entrada a almacén propio
VENTA_CIF = "Venta CIF"                    # se vendió CIF: el comprador se encarga de lo que sigue a la declaración


# Columnas opcionales libres: si existen en el Sheet, la app las usa; si no, ni
# se mencionan. Así se puede agregar Puerto_Destino o Valor_USD desde Google
# Sheets sin tocar una línea de código.
NOMBRES_VALOR = {"valor_usd", "valor", "monto", "valor_cif", "monto_usd", "valor us$", "valor us"}


MAX_FILAS_LECTURA = 20000


# Lo único que TODA pestaña de categoría debe traer.
REQUIRED_COLUMNS = [COL_BL, COL_DESC, COL_CANT, COL_PAIS, COL_ETA]


# Fechas del flujo que sí se escriben en la pestaña de categoría. La llegada no
# está aquí porque no tiene columna de fecha propia: es COL_LLEGO + el ETA.
COLUMNAS_FLUJO = [COL_FECHA_DECLARACION]


ALL_COLUMNS = REQUIRED_COLUMNS + [COL_DIAS_PUERTO, COL_ACTUALIZACION, COL_ACTUALIZADO_POR,
                                  COL_LLEGO, COL_VIA, *COLUMNAS_FLUJO, *OPCIONALES_CATEGORIA]


# Columnas que la app calcula o gestiona internamente y que no se muestran como
# "campos extra" del embarque. Si se agrega un cálculo nuevo en enriquecer(),
# su nombre TIENE que entrar aquí o aparecerá como columna suelta en la ficha.
COLUMNAS_INTERNAS = {
    "Categoria", "FilaSheet", "EstadoTexto", "DiasRel", "ETAFecha", "Prioridad", "OrdenSec",
    "ValorNum", "Buscar", "EtapaActual", "EtapaIdx", "Alerta", "AlertaDias",
    "DiasTransito", "DiasEnPuerto", "DiasEnEtapa",
    "F_Salida", "F_Puerto", "F_Declaracion",
    "BLRepetido", "FlujoRaro", "EmpresaTransito", "MesETA",
    COL_DIAS_PUERTO,
}


CATEGORIAS = ["Montacargas", "Construcción y Minería", "Agrícola", "Elevadores",
              "Generadores", "General", "Aéreos", "Carga Suelta", "Consolidados"]


# 2 contadores operativos:
#   1) Salida -> Llegada confirmada (tránsito; se congela al confirmar)
#   2) Llegada confirmada -> Declaración (y de ahí a hoy, hasta archivar)
# El reloj del dinero (días en puerto) arranca en la LLEGADA CONFIRMADA, nunca
# en el ETA sin confirmar: mientras nadie diga SI, la carga puede seguir en agua.
ETAPAS_PUERTO = [
    "Llegada a puerto",
    "Recepción y declaración",
]


INDICE_ETAPA = {e: i for i, e in enumerate(ETAPAS_PUERTO)}


ETAPA_LLEGADA = ETAPAS_PUERTO[0]


# Días tolerados en cada etapa antes de considerar que hay un cuello de botella.
# Son estimaciones de arranque, NO un estándar medido: ajústalos con los datos
# reales una vez que el histórico tenga unos meses (Herramientas muestra las
# medianas). Se pueden sobrescribir desde Secrets sin tocar código.
SLA_ETAPA_DEFECTO = {
    "Llegada a puerto": 3,
    "Recepción y declaración": 2,
}


SLA_RETRASO_DEFECTO = 7   # días de retraso sin actualizar el ETA antes de avisar


# Qué fecha manda para decidir a qué mes pertenece un embarque recibido:
#   "llegada" -> fecha de llegada confirmada (respaldo: ETA)
#   "almacen" -> fecha de entrada a almacén
# Cambia esta sola línea si el criterio del negocio es el otro.
BASE_FECHA_RECIBIDO = "almacen"


RECIBIDO_SHEET = "Recibido (Mes)"


LOG_SHEET = "Log"


COLUMNAS_RECIBIDO = [
    COL_BL, COL_DESC, COL_CANT, COL_PAIS, COL_ETA,
    "Fecha_Recibido", "Categoria_Origen", "Registrado_Por", COL_ACTUALIZACION,
    COL_ACTUALIZADO_POR, COL_FECHA_LLEGADA_PUERTO, COL_VIA, *COLUMNAS_FLUJO, COL_FECHA_ALMACEN,
    *OPCIONALES_CATEGORIA, COL_TIPO_RECEPCION,
]


COLUMNAS_LOG = ["Fecha_Hora", "Usuario", "Accion", "BL", "Categoria", "Detalle"]


# --- Estatus de Pago ---------------------------------------------------------
# Pestaña aparte, una fila por BL/expediente (no por concepto): un expediente
# no siempre trae los mismos cargos, así que cada fila solo llena las columnas
# de concepto que de verdad aplican; el resto queda vacío, nunca en cero.
PAGOS_SHEET = "Pagos"


# Lista cerrada de conceptos. Moneda FIJA por columna: así el monto se guarda
# como número puro (sin "dolares"/"pesos" pegado al texto) y no hay que parsear
# texto libre para saber en qué moneda está cada celda.
#
# El ORDEN de esta lista es el orden de las columnas del Sheet de Pagos (v5.4,
# pedido expreso del 3 nov 2026): es el que ven las tarjetas, el formulario de
# conceptos y la pestaña si se crea de cero. Los colores de cada concepto NO
# dependen de este orden (ver COLOR_CONCEPTO en pagos.py).
CONCEPTOS_PAGO = ["ADUANAS", "DPH", "DPW", "HIT", "TRANSPORTE", "FLETE", "GESTION ADUANAL",
                  "CARGOS LOCALES", "ALMACENAJE", "SAN SOUCI", "PORTCOLLECT", "VECONINTER", "FDA"]


MONEDA_CONCEPTO = {
    "ADUANAS": "DOP", "DPH": "USD", "DPW": "DOP", "TRANSPORTE": "DOP",
    "HIT": "DOP", "FDA": "DOP", "VECONINTER": "USD", "ALMACENAJE": "DOP",
    "PORTCOLLECT": "USD", "FLETE": "USD", "GESTION ADUANAL": "DOP", "CARGOS LOCALES": "USD",
    "SAN SOUCI": "DOP",
}


# Pendiente/Pagado: campo MANUAL de Logística. No es la única fuente: el expediente
# está pagado si esta celda dice "Pagado" O si hay fecha en Fecha_PagoRealizado
# (ver EstadoEfectivo en logica.enriquecer_pagos).
COL_ESTADO_PAGO = "Estado_Pago"


ESTADO_PAGO_PENDIENTE = "Pendiente"


ESTADO_PAGO_PAGADO = "Pagado"


# Prioridad de pago (1 = pagar primero; número entero libre, sin tope de 4
# desde v5.9). Campo MANUAL de Logística, como Estado_Pago: se escribe a mano
# en el Sheet o desde el formulario de la app. Vacío = sin prioridad — y "sin
# prioridad" no es lo mismo que la prioridad más baja: son los expedientes a
# los que nadie les ha asignado turno todavía, y en la plataforma quedan
# DEBAJO de los que sí tienen, sea cual sea su número.
COL_PRIORIDAD = "Prioridad"


# Color del distintivo de prioridad (pedido expreso, 10 nov 2026): del 1 al 5
# en rojo; del 6 en adelante en un tono ámbar, menos llamativo que el rojo.
# Para cambiar el corte o los colores, solo se tocan estas tres líneas.
PRIORIDAD_ROJA_HASTA = 5
COLOR_PRIORIDAD_ALTA = "#B91C1C"
COLOR_PRIORIDAD_BAJA = "#B45309"


def color_prioridad(n) -> str:
    """Color (hex) del distintivo de la prioridad n."""
    return COLOR_PRIORIDAD_ALTA if int(n) <= PRIORIDAD_ROJA_HASTA else COLOR_PRIORIDAD_BAJA


# Sin tope de negocio (pedido expreso, 10 nov 2026): cualquier entero desde 1.
# Este valor es solo el límite técnico de los campos numéricos de Streamlit
# (enteros seguros de JavaScript, ~9e15); nunca se muestra ni se menciona.
PRIORIDAD_MAX = 2 ** 53 - 1


# Llave de orden para "sin prioridad": siempre por debajo de cualquier número válido.
ORDEN_SIN_PRIORIDAD = float("inf")


def es_prioridad_valida(n) -> bool:
    """True si n es un entero de 1 a PRIORIDAD_MAX (acepta 3.0, no 3.5 ni bool)."""
    if n is None or isinstance(n, bool):
        return False
    try:
        f = float(n)
    except (TypeError, ValueError, OverflowError):
        return False
    if f != f or f in (float("inf"), float("-inf")):     # NaN o infinito ('inf', '1e999')
        return False
    return f == int(f) and 1 <= int(f) <= PRIORIDAD_MAX


# Fecha límite saludable que fija Logística a criterio propio. Ya NO congela
# montos: el total se calcula en vivo desde los conceptos (ver TotalActual en
# logica.py), así que no hace falta guardar una foto de esos números aquí —
# solo la fecha, para poder medir después si el pago llegó a tiempo.
COL_FECHA_SIN_MORA = "Fecha_SinMora"


# "Pago Realizado": la fecha real en que se pagó, y el EXTRA que se pagó de
# más sobre los conceptos originales (por mora, ajustes, etc.) — lo escribe
# Logística a mano, en pesos y/o dólares; 0 si no hubo diferencia. No es un
# total congelado: es la diferencia, y la plataforma se la suma al total de
# los conceptos para mostrar el costo final.
COL_FECHA_PAGO_REAL = "Fecha_PagoRealizado"


COL_PAGOREAL_USD = "PagoRealizado_USD"


COL_PAGOREAL_DOP = "PagoRealizado_DOP"


# Cotejo de pagos PARCIALES (v5.4): los conceptos de este expediente que ya se
# pagaron, separados por coma ("ADUANAS, FLETE"). Lo marca Logística a mano en
# el Sheet (desplegable de selección múltiple con CONCEPTOS_PAGO). Un concepto
# cotejado NO se suma al total pendiente, pero su monto sigue en su columna:
# el costo final de un expediente pagado (TotalActual + extra) no cambia. Vacío
# = nada cotejado, igual que antes de existir la columna.
COL_CONCEPTOS_PAGADOS = "Conceptos_Pagados"


# Descripción y Cantidad reusan las mismas columnas canónicas de tránsito
# (mismo significado, mismo nombre). Llegada es propia de Pagos: guarda la
# fecha ya resuelta (confirmada si existe, ETA si no) para no repetir la
# lógica de COL_LLEGO + ETA en una hoja que no la necesita.
COL_PAGO_LLEGADA = "Llegada"


# Razón social del expediente. Desde la v5.5 la sincronización con tránsito la
# copia de la empresa que tránsito ya calcula para ese embarque (ver
# DECISIONS.md, punto 10); si tránsito no la conoce, queda en blanco y Logística
# la fija a mano. Es editable en Pagos.
COL_EMPRESA = "Empresa"


EMPRESA_ANTILLANA = "Antillana Comercial"


EMPRESA_TECNICARIBE = "Tecnicaribe"


EMPRESA_MOTOR_IBERICO = "Motor Ibérico"


EMPRESAS_PAGO = [EMPRESA_ANTILLANA, EMPRESA_TECNICARIBE, EMPRESA_MOTOR_IBERICO]


COLUMNAS_PAGOS = [
    COL_EMPRESA, COL_BL, COL_DESC, COL_CANT, COL_PAGO_LLEGADA, *CONCEPTOS_PAGO, COL_ESTADO_PAGO,
    COL_FECHA_SIN_MORA, COL_FECHA_PAGO_REAL, COL_PAGOREAL_USD, COL_PAGOREAL_DOP,
    COL_CONCEPTOS_PAGADOS, COL_PRIORIDAD, COL_ACTUALIZACION, COL_ACTUALIZADO_POR,
]


# Expedientes que ya no se trabajan (v7.4, DECISIONS #84): se mueven aquí para que «Pagos» quede corta. La app lee las
# dos pestañas como una sola. Mismas columnas que Pagos, más estas dos.
PAGOS_CERRADOS_SHEET = "Pagos cerrados"
COL_MOTIVO_CIERRE = "Motivo"
COL_FECHA_CIERRE = "Fecha_Cierre"
COL_CERRADO = "Cerrado"          # interna: solo existe en memoria, y solo si hay algo cerrado (logica.CERRADO)


CACHE_TTL = 45              # segundos de caché de lectura
TTL_CALCULO = 3600          # cálculos en memoria: su llave son los propios datos y el día, así que no envejecen


REINTENTOS_API = 5


# v5.63: máximo de segundos para (conectar, responder) en cada llamada a Google. Sin tope, una conexión
# que Google dejaba abierta sin contestar bloqueaba la lectura para todos hasta reiniciar la app.
ESPERA_GOOGLE = (10, 30)


# Fallos de red (no son un APIError: Google ni siquiera contestó).
ERRORES_RED = (requests.exceptions.ConnectionError, requests.exceptions.Timeout, TransportError)


CODIGOS_AMBIGUOS = (500, 502, 503)   # Google pudo haber aplicado la operación aunque conteste error


MESES_ES = {
    1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
    7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre",
}


MESES_ES_CORTO = {
    1: "ene", 2: "feb", 3: "mar", 4: "abr", 5: "may", 6: "jun",
    7: "jul", 8: "ago", 9: "sep", 10: "oct", 11: "nov", 12: "dic",
}


# ---------------------------------------------------------------------------
# UTILIDADES
# ---------------------------------------------------------------------------
def hoy_rd() -> date:
    """Fecha de HOY en hora de Santo Domingo (UTC-4). Streamlit Cloud corre en UTC:
    con date.today() directo, en las últimas horas del día (y sobre todo el último
    día del mes) el servidor ya 'cree' que es el día siguiente aunque en RD no lo sea."""
    return datetime.now(ZONA_RD).date()


def ahora_rd() -> datetime:
    return datetime.now(ZONA_RD)


@lru_cache(maxsize=4096)
def _norm_cache(texto: str) -> str:
    s = " ".join(texto.split()).strip()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.casefold()


def _norm(texto) -> str:
    """Normaliza un nombre de columna/pestaña: sin acentos, sin dobles espacios,
    sin distinguir mayúsculas. Es lo que hace que '¿Llegó? SI/NO' y
    '¿Llego? Si/No' se traten como la misma columna. Con caché porque se llama
    miles de veces por refresco (búsqueda, mapeo de columnas, etapas)."""
    return _norm_cache(str(texto))


def _norm_encabezado(texto) -> str:
    """Como _norm(), pero ADEMÁS ignora espacios, guiones bajos y barras, para
    que 'CLIENTE / STOCK', 'Cliente/Stock' y 'Cliente_Stock' se traten como el
    mismo encabezado de columna.

    Bug real que esto corrige: COL_CLIENTE_STOCK está escrita en el código como
    'CLIENTE / STOCK' (con espacios alrededor de la barra), pero si en el Sheet
    real el encabezado se escribió sin esos espacios (como el resto de las
    columnas: Modelo_Serie, Pais_Origen), _norm() por sí solo NO los trata como
    la misma columna -- solo colapsa espacios dobles y quita acentos/mayúsculas,
    no el espacio pegado a un símbolo. El resultado era que la columna se leía
    (y se escribía) siempre vacía, sin importar lo que hubiera en el Sheet.

    Úsese SOLO para comparar/emparejar NOMBRES DE COLUMNA contra las constantes
    canónicas (COL_*). NUNCA para texto libre (el buscador de la lista) ni para
    valores de datos (BL, país, '¿Llegó?'), donde los espacios sí distinguen
    palabras y usar esto rompería esas comparaciones."""
    clave = re.sub(r"[\s_/]+", "", _norm(texto))
    return "cliente" if clave == "clientestock" else clave   # nombre anterior de la columna Cliente (v6.5)


def _slug_css(texto) -> str:
    """Convierte un nombre visible ('Construcción y Minería', 'Carga Suelta') en
    un identificador ASCII apto para usarse como clave de widget o clase CSS:
    'construccion_y_mineria', 'carga_suelta'."""
    base = _norm(texto)
    limpio = "".join(c if c.isalnum() else "_" for c in base)
    while "__" in limpio:
        limpio = limpio.replace("__", "_")
    return limpio.strip("_") or "x"


def es_llego_si(valor) -> bool:
    """True solo si la casilla dice SI. Tolera 'si', 'Sí', 'SÍ', espacios."""
    return _norm(valor) in {"si", "s", "yes", "y"}


def es_llego_no(valor) -> bool:
    """True solo si se verificó explícitamente que NO llegó. Vacío no es NO:
    vacío significa que nadie ha revisado, y son cosas distintas."""
    return _norm(valor) in {"no", "n"}


@st.cache_resource
def sla_etapas() -> dict:
    """Umbrales de días por etapa. Se pueden ajustar desde Streamlit Secrets sin
    tocar código:  [sla]  llegada_a_puerto = 4  /  recepcion_y_declaracion = 3 ..."""
    valores = dict(SLA_ETAPA_DEFECTO)
    valores["__retraso__"] = SLA_RETRASO_DEFECTO
    try:
        cfg = st.secrets.get("sla", None) or {}
        for etapa in SLA_ETAPA_DEFECTO:
            clave = _slug_css(etapa)
            if clave in cfg:
                valores[etapa] = int(cfg[clave])
        if "retraso" in cfg:
            valores["__retraso__"] = int(cfg["retraso"])
    except Exception:
        pass
    return valores


# --- Fechas -----------------------------------------------------------------
EPOCH_SHEETS = date(1899, 12, 30)


_MESES_EN = ["january", "february", "march", "april", "may", "june",
             "july", "august", "september", "october", "november", "december"]


_MESES_TEXTO = {}
for _n, _nombre_es in MESES_ES.items():
    _MESES_TEXTO[_norm(_nombre_es)] = _n
    _MESES_TEXTO[MESES_ES_CORTO[_n]] = _n
for _i, _nombre_en in enumerate(_MESES_EN, start=1):
    _MESES_TEXTO[_nombre_en] = _i
    _MESES_TEXTO[_nombre_en[:3]] = _i
_MESES_TEXTO.update({"setiembre": 9, "set": 9, "sept": 9, "sep": 9, "ene": 1, "abr": 4, "dic": 12})


_SEPARADORES = re.compile(r"[\s/\\\-\.,;_|]+")


_ORDINALES = re.compile(r"^(\d+)(ro|er|ero|do|to|mo|vo|no|st|nd|rd|th)$")


_RELLENO = {"de", "del", "dia", "el", "la", "los", "las", "ano", "a", "al", "of", "the"}


# Hora pegada a la fecha: '25/8/2026 0:00:00' es como Sheets muestra una celda de fecha y hora. Sin quitarla,
# la fecha entera salía ilegible (solo se toleraba ' 00:00:00' exacto).
_HORA_AL_FINAL = re.compile(r"(?:[\s,]+|(?<=\d)t)\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?\s*([ap]\.?\s?m\.?)?$")


def _tokenizar_fecha(texto: str) -> list:
    """Parte cualquier forma de escribir una fecha en tres piezas. Tolera
    separadores mezclados, palabras de relleno y ordinales:
    '02-05-2026', '6 de julio 2026', 'julio 28 del 2026', '1ro de mayo/2026'."""
    base = _HORA_AL_FINAL.sub("", _norm(texto))
    tokens = []
    for pieza in _SEPARADORES.split(base):
        pieza = pieza.strip("º°ª'\"()[]")
        pieza = _ORDINALES.sub(r"\1", pieza)
        if pieza and pieza not in _RELLENO:
            tokens.append(pieza)
    return tokens


def _normalizar_anio(n: int) -> int:
    """Año de dos dígitos -> siglo razonable. '26' es 2026, no 26 d.C."""
    if n >= 100:
        return n
    return 2000 + n if n < 80 else 1900 + n


def _interpretar_tokens(tokens: list, dia_primero: bool = True):
    """Devuelve (dia, mes, anio, ambigua) o None. 'ambigua' es True solo cuando
    día y mes son ambos <= 12 y están escritos en número, que es el único caso
    donde el orden realmente no se puede deducir."""
    if len(tokens) != 3:
        return None

    for i, t in enumerate(tokens):
        mes = _MESES_TEXTO.get(t) or _MESES_TEXTO.get(t[:3]) if not t.isdigit() else None
        if mes:
            resto = [tokens[j] for j in range(3) if j != i]
            if not all(r.isdigit() for r in resto):
                return None
            a, b = int(resto[0]), int(resto[1])
            if len(resto[0]) == 4 or a > 31:
                anio, dia = a, b
            else:
                dia, anio = a, b
            return dia, mes, _normalizar_anio(anio), False

    if not all(t.isdigit() for t in tokens):
        return None
    a, b, c = (int(t) for t in tokens)

    if len(tokens[0]) == 4:                      # 2026-08-25
        return c, b, a, False

    anio = _normalizar_anio(c)                   # año al final
    if a > 12 and b <= 12:
        return a, b, anio, False
    if b > 12 and a <= 12:
        return b, a, anio, False
    if a <= 12 and b <= 12:
        dia, mes = (a, b) if dia_primero else (b, a)
        return dia, mes, anio, True
    return None


def _fecha_de_tokens(tokens: list, dia_primero: bool = True):
    resultado = _interpretar_tokens(tokens, dia_primero)
    if resultado is None:
        return None
    dia, mes, anio, _ = resultado
    try:
        return date(anio, mes, dia)
    except ValueError:
        return None


@lru_cache(maxsize=8192)
def _parsear_texto(texto: str):
    """Parte de texto del parser, cacheada: enriquecer() y el render recorren
    las mismas cadenas decenas de veces por refresco."""
    try:
        return datetime.strptime(texto[:10], "%Y-%m-%d").date()
    except ValueError:
        pass

    solo_digitos = texto.replace(",", "").replace(" ", "")
    if solo_digitos.replace(".", "", 1).isdigit():
        entero = solo_digitos.split(".")[0]
        if len(entero) == 8:  # 20260825
            try:
                return datetime.strptime(entero, "%Y%m%d").date()
            except ValueError:
                pass
        try:
            numero = int(float(solo_digitos))
        except (ValueError, OverflowError):
            return None
        # Rango de seriales plausibles de Sheets/Excel (aprox. 1954 a 2119).
        if 20000 <= numero <= 80000:
            return EPOCH_SHEETS + timedelta(days=numero)
        return None

    return _fecha_de_tokens(_tokenizar_fecha(texto), dia_primero=True)


def parsear_fecha(valor):
    """Convierte a date lo que sea que venga del Sheet, del Excel o tecleado a mano:
    date/datetime, ISO (2026-08-25), compacto (20260825), dd/mm/aaaa, dd-mm-aa,
    aaaa/mm/dd, mes en texto en español o inglés ('6 de julio 2026', '28-Jul-26')
    y seriales numéricos de Sheets/Excel (46181). Ante un número puro ambiguo
    (02-05-2026) asume día/mes, la convención local."""
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        try:
            return EPOCH_SHEETS + timedelta(days=int(valor))
        except (ValueError, OverflowError):
            return None
    texto = str(valor).strip()
    if not texto:
        return None
    return _parsear_texto(texto)


def formato_eta(valor) -> str:
    """Cómo se muestra una fecha en pantalla: '25 ago 2026'. Si no se pudo
    parsear, devuelve el texto crudo para que se vea que ese dato está sucio."""
    f = parsear_fecha(valor)
    if f is None:
        crudo = str(valor).strip()
        return crudo if crudo else "—"
    return f"{f.day:02d} {MESES_ES_CORTO[f.month]} {f.year}"


def fecha_llegada_fila(fila) -> date | None:
    """Fecha de llegada a puerto de una fila (dict o Series de pandas).

    Es el ETA, pero SOLO si alguien confirmó la llegada con SI. Sin confirmar
    devuelve None, y eso es deliberado: es lo que impide que un embarque que
    todavía está navegando empiece a acumular días en puerto —y, más adelante,
    sobrecosto por demora— solo porque su ETA ya venció."""
    try:
        obtener = fila.get
    except AttributeError:
        return None
    llego = obtener(COL_LLEGO, "")
    if not es_llego_si(llego):
        return None
    return parsear_fecha(obtener(COL_ETA, ""))


# ---------------------------------------------------------------------------
# CAPA GOOGLE SHEETS
# ---------------------------------------------------------------------------
@st.cache_resource
def get_spreadsheet():
    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    creds = Credentials.from_service_account_info(
        st.secrets["gcp_service_account"], scopes=scopes
    )
    client = gspread.authorize(creds)
    client.set_timeout(ESPERA_GOOGLE)
    return client.open_by_key(st.secrets["SHEET_ID"])


def _codigo_api(e) -> int:
    """Código HTTP de un APIError de gspread, sin asumir la forma del objeto."""
    try:
        return int(e.response.status_code)
    except Exception:
        pass
    try:
        return int(e.args[0].get("code", 0))
    except Exception:
        return 0


def _con_reintento(fn, intentos: int = REINTENTOS_API):
    """Reintenta ante 429 (cuota) y 5xx (fallo temporal de Google) con espera
    creciente. Con cuatro personas trabajando a la vez la cuota se toca, y antes
    eso era un error rojo en pantalla en medio de una carga. Un corte de red se
    reintenta una sola vez (v5.63).

    SOLO para operaciones que se pueden repetir sin efecto: lecturas y escrituras de
    celdas fijas. Agregar filas y borrarlas NO lo son: _agregar_filas y _borrar_fila_bl."""
    ultimo = None
    for intento in range(intentos):
        try:
            return fn()
        except gspread.exceptions.APIError as e:
            codigo = _codigo_api(e)
            if codigo in (429, 500, 502, 503) and intento < intentos - 1:
                time.sleep(2 * (2 ** intento))
                ultimo = e
                continue
            raise
        except ERRORES_RED:
            if intento or intento == intentos - 1:
                raise
            time.sleep(2)
    if ultimo:
        raise ultimo


@st.cache_resource
def _indice_hojas() -> dict:
    """Mapa nombre-normalizado -> Worksheet, con UNA sola llamada de metadata.
    Antes, cada get_worksheet() disparaba una llamada a la API."""
    return {_norm(h.title): h for h in _con_reintento(lambda: get_spreadsheet().worksheets())}


_hilo = threading.local()   # estado de la escritura en curso en este hilo (ver _escritura y _sin_repetir)


def get_worksheet(nombre: str):
    ws = _indice_hojas().get(_norm(nombre))
    tocadas = getattr(_hilo, "tocadas", None)
    if ws is not None and tocadas is not None:
        tocadas.add(ws.title)
    return ws


def _refrescar_estructura():
    _indice_hojas.clear()
    _headers.clear()


@st.cache_data(ttl=120, show_spinner=False)
def _headers(titulo_hoja: str) -> list:
    ws = get_worksheet(titulo_hoja)
    if ws is None:
        return []
    return _con_reintento(lambda: ws.row_values(1))


def _foto(ws) -> list:
    """La pestaña completa en UNA lectura. Dentro de una escritura (_escritura) se recuerda, para que los
    encabezados, la búsqueda del BL y la fila salgan de la misma foto: antes eran tres llamadas a Google
    seguidas (~1 s por guardado), y entre una y otra la fila podía moverse."""
    valores = _con_reintento(lambda: ws.get_all_values()) or []
    if getattr(_hilo, "fotos", None) is not None:
        _hilo.fotos[ws.title] = valores
        _hilo.cabeceras[ws.title] = _sin_cola_vacia(valores[0] if valores else [])
    return valores


def _sin_cola_vacia(fila) -> list:
    """La fila sin las celdas vacías del final (lo que devuelve row_values)."""
    fila = list(fila)
    while fila and fila[-1] == "":
        fila.pop()
    return fila


def _encabezados(ws) -> list:
    """Encabezados de la pestaña: los de la foto de esta escritura si la hay; si no, _headers."""
    cabeceras = getattr(_hilo, "cabeceras", None) or {}
    return cabeceras[ws.title] if ws.title in cabeceras else _headers(ws.title)


def _columna_indice(headers: list, nombre: str):
    """Posición 1-indexada de una columna, tolerando acentos, mayúsculas y
    diferencias de espacios/guion bajo/barra en el nombre."""
    return next((i + 1 for i, h in enumerate(headers) if _norm_encabezado(h) == _norm_encabezado(nombre)), None)


def marca_ahora() -> str:
    """Sello que se estampa en Fecha_Actualizacion cada vez que alguien carga o
    modifica información. Lleva hora, no solo fecha: también es el sello con el que
    una escritura detecta que otra persona cambió la fila."""
    return ahora_rd().strftime("%Y-%m-%d %H:%M:%S")


def _fila_desde_dict(headers: list, datos: dict) -> list:
    """Arma la fila respetando el orden REAL de columnas de la pestaña y
    tolerando diferencias de acento/mayúsculas/espacios en los encabezados."""
    normalizado = {_norm_encabezado(k): v for k, v in datos.items()}
    return [normalizado.get(_norm_encabezado(h), "") for h in headers]


def _asegurar_columnas(ws, nombres: list) -> list:
    """Agrega de una sola vez las columnas que falten (una llamada, no una por
    columna). Devuelve la lista final de encabezados.

    OJO al mantener el Sheet a mano: si borras una columna que la app escribe,
    esta función la vuelve a crear (vacía, al final) la próxima vez que alguien
    guarde. Para eliminar una columna de verdad hay que quitarla también de las
    constantes de arriba y desplegar, y solo después borrarla del Sheet.

    Por eso las columnas opcionales por categoría (Modelo_Serie, OC, EE,
    Cliente, Fecha_Salida) nunca se pasan a esta función 'por si
    acaso': solo cuando traen un valor real. Así Carga Suelta no termina con una
    columna Modelo_Serie vacía que nadie pidió."""
    headers = _encabezados(ws)
    existentes = {_norm_encabezado(h) for h in headers}
    faltan = []
    for n in nombres:
        if _norm_encabezado(n) not in existentes and _norm_encabezado(n) not in {_norm_encabezado(f) for f in faltan}:
            faltan.append(ENCABEZADO_EN_SHEET.get(n, n))
    if not faltan:
        return headers
    inicio = len(headers) + 1
    fin = inicio + len(faltan) - 1
    # values.update NO agranda la cuadrícula: si la pestaña tiene menos
    # columnas que `fin`, la API responde 400 ("exceeds grid limits") y no se
    # escribe nada. Las pestañas creadas por la app nacen con la cuadrícula
    # JUSTA (cols=len(esquema) al crearlas), así que cualquier columna que se
    # agregue al esquema después —como Prioridad en v4.1— cae fuera de la
    # cuadrícula y hay que agrandarla antes de escribir el encabezado.
    if ws.col_count < fin:
        _con_reintento(lambda: ws.add_cols(fin - ws.col_count))
    rango = f"{rowcol_to_a1(1, inicio)}:{rowcol_to_a1(1, fin)}"
    _con_reintento(lambda: ws.update(range_name=rango, values=[faltan], value_input_option="RAW"))
    # Solo esta pestaña cambió: limpiar el caché completo de _headers (como se
    # hacía antes) obligaba a releer por API los encabezados de TODAS las
    # demás pestañas la próxima vez que alguien las pidiera dentro del TTL,
    # aunque no se hubieran tocado.
    _headers.clear(ws.title)
    if ws.title in (getattr(_hilo, "cabeceras", None) or {}):
        _hilo.cabeceras[ws.title] = headers + faltan
    return headers + faltan


def _localizar_fila(ws, bl: str, fila_sugerida=None):
    """Ubica la fila de un BL dentro de una pestaña. Devuelve (fila, error).

    Antes se usaba ws.find(BL), que devuelve la PRIMERA coincidencia. Con dos
    embarques parciales del mismo BL, la app editaba, archivaba o borraba la
    fila equivocada en silencio. Ahora la pantalla manda el número de fila que
    está mostrando y aquí se verifica contra el Sheet: si esa fila sigue
    teniendo ese BL, se usa; si el Sheet cambió y solo hay una coincidencia, se
    usa esa; si hay varias y ninguna es la sugerida, NO se escribe nada."""
    if ws is None:
        return None, "No se encontró la pestaña en el Google Sheet."
    try:
        foto = _foto(ws)
    except gspread.exceptions.APIError as e:
        return None, f"Google Sheets no respondió al buscar el BL ({e})."
    columna = _columna_indice(foto[0] if foto else [], COL_BL)
    if columna is None:
        return None, f"La pestaña '{ws.title}' no tiene columna {COL_BL}."
    valores = [f[columna - 1] if len(f) >= columna else "" for f in foto]

    objetivo = _norm(bl)
    coincidencias = [i + 1 for i, v in enumerate(valores) if i >= 1 and _norm(v) == objetivo]
    if not coincidencias:
        return None, (f"El BL '{bl}' ya no está en '{ws.title}'. Puede que otra persona lo haya "
                      "archivado, movido o editado. Actualiza los datos y vuelve a intentarlo.")
    try:
        sugerida = int(fila_sugerida) if fila_sugerida else 0
    except (TypeError, ValueError):
        sugerida = 0
    if sugerida in coincidencias:
        return sugerida, ""
    if len(coincidencias) == 1:
        return coincidencias[0], ""
    return None, (f"Hay {len(coincidencias)} filas con el BL '{bl}' en '{ws.title}' (filas "
                  f"{', '.join(str(c) for c in coincidencias)}) y la pantalla está desactualizada, "
                  "así que la app no puede saber cuál tocar. Pulsa 'Actualizar datos' y repite la acción.")


def _leer_fila(ws, fila: int, headers: list) -> dict:
    """Contenido completo de una fila como {encabezado: valor}. Sale de la foto con la que se acaba de
    ubicar la fila (una sola vez); si no la hay, se lee en vivo."""
    foto = (getattr(_hilo, "fotos", None) or {}).pop(ws.title, None)
    if foto and 1 <= fila <= len(foto):
        valores = list(foto[fila - 1])
    else:
        valores = _con_reintento(lambda: ws.row_values(fila)) or []
    valores += [""] * (len(headers) - len(valores))
    return {h: valores[i] for i, h in enumerate(headers)}


def _peticiones_celdas(fila: int, headers: list, valores: dict) -> list:
    """Peticiones de batch_update para escribir SOLO las celdas de `valores`
    ({columna: valor}) en la fila dada. Una columna que la pestaña no tiene se
    omite. Si dos claves apuntan a la misma columna (nombre canónico y nombre
    real del Sheet), manda la última, igual que en _fila_desde_dict.

    Por qué no reescribir la fila entera: la fila se lee como TEXTO DE PANTALLA
    (row_values) y devolverla completa convertía en texto las celdas que nadie
    tocó —un monto con formato quedaba como '1,235', una fecha del calendario
    como '24/11/2026'— y aplastaba cualquier fórmula que hubiera en la fila."""
    indices = {_norm_encabezado(h): i + 1 for i, h in enumerate(headers)}
    por_columna = {}
    for nombre, valor in valores.items():
        columna = indices.get(_norm_encabezado(nombre))
        if columna:
            por_columna[columna] = valor
    return [{"range": rowcol_to_a1(fila, c), "values": [[v]]} for c, v in sorted(por_columna.items())]


def _conflicto_sello(fila_norm: dict, sello_esperado, que: str = "embarque") -> str:
    """Bloqueo optimista (mismo patrón de actualizar_embarque): si la pantalla
    trae el sello de Fecha_Actualizacion que vio y el de la fila recién leída
    difiere, otra persona la tocó mientras tanto. Devuelve el mensaje de
    conflicto o "" si no hay sello que verificar o coincide."""
    if sello_esperado is None:
        return ""
    sello_actual = str(fila_norm.get(_norm_encabezado(COL_ACTUALIZACION), "")).strip()
    if sello_actual == str(sello_esperado).strip():
        return ""
    autor = str(fila_norm.get(_norm_encabezado(COL_ACTUALIZADO_POR), "")).strip() or "otra persona"
    return (f"{autor} modificó este {que} el {sello_actual}, después de que abriste esta "
            "pantalla. Actualiza los datos y revisa antes de guardar.")


def _columna_bl(ws) -> list:
    """Lectura viva de la columna BL (normalizada); la posición 0 es la fila 1."""
    columna = _columna_indice(_encabezados(ws), COL_BL)
    if columna is None:
        return []
    return [_norm(v or "") for v in (_con_reintento(lambda: ws.col_values(columna)) or [])]


def _borrar_fila_bl(ws, fila: int, bl: str) -> bool:
    """Borra `fila` solo si sigue siendo la de ese BL. Devuelve False, sin borrar nada, si ya no lo es;
    lanza el error de Google si no se pudo borrar.

    v5.63: borrar no se puede reintentar a ciegas. Si Google aplicaba el borrado pero contestaba 5xx, el
    reintento borraba la fila que había subido a ese número, es decir OTRO embarque, y además informaba
    que todo salió bien. Ahora, ante una respuesta ambigua, se cuenta cuántas filas quedan con ese BL."""
    objetivo = _norm(bl)
    antes = _columna_bl(ws)
    if not (1 <= fila <= len(antes)) or antes[fila - 1] != objetivo:
        return False
    for intento in range(REINTENTOS_API):
        try:
            ws.delete_rows(fila)
            return True
        except gspread.exceptions.APIError as e:
            codigo = _codigo_api(e)
            if codigo != 429 and codigo not in CODIGOS_AMBIGUOS:
                raise
            error, ambiguo = e, codigo != 429
        except ERRORES_RED as e:
            error, ambiguo = e, True
        time.sleep(2 * (2 ** intento))
        if ambiguo:
            ahora = _columna_bl(ws)
            if ahora.count(objetivo) < antes.count(objetivo):
                return True                       # sí se había borrado
            if fila > len(ahora) or ahora[fila - 1] != objetivo:
                raise error                       # el Sheet cambió: no se toca más
    raise error


def _agregar_filas(ws, headers: list, filas: list):
    """Agrega filas al final y devuelve la respuesta de Google (o una equivalente, con el rango).

    v5.63: igual que borrar, agregar no se puede reintentar a ciegas: un 5xx con la fila ya escrita dejaba
    el embarque dos veces. Ante una respuesta ambigua se busca si las filas ya están (mismo BL y mismo
    sello de actualización)."""
    claves = [c for c in (_columna_indice(headers, COL_BL), _columna_indice(headers, COL_ACTUALIZACION)) if c]

    def _huella(f):
        return tuple(_norm(f[c - 1]) if len(f) >= c else "" for c in claves)

    for intento in range(REINTENTOS_API):
        try:
            if len(filas) == 1:
                return ws.append_row(filas[0], value_input_option="RAW")
            return ws.append_rows(filas, value_input_option="RAW")
        except gspread.exceptions.APIError as e:
            codigo = _codigo_api(e)
            if codigo != 429 and codigo not in CODIGOS_AMBIGUOS:
                raise
            error, ambiguo = e, codigo != 429
        except ERRORES_RED as e:
            error, ambiguo = e, True
        time.sleep(2 * (2 ** intento))
        if ambiguo and claves:
            en_sheet = [_huella(f) for f in (_con_reintento(lambda: ws.get_all_values()) or [])]
            if all(_huella(f) in en_sheet for f in filas):
                n = en_sheet.index(_huella(filas[0])) + 1
                return {"updates": {"updatedRange": f"'{ws.title}'!A{n}", "updatedRows": len(filas)}}
    raise error


def _bls_existentes(ws) -> set:
    """Lectura viva de la columna BL de la pestaña (normalizados)."""
    foto = _foto(ws)
    columna = _columna_indice(foto[0] if foto else [], COL_BL)
    if columna is None:
        return set()
    return {_norm(f[columna - 1]) for f in foto[1:] if len(f) >= columna and str(f[columna - 1]).strip()}


def _df_desde_valores(valores: list, columnas_canonicas: list) -> pd.DataFrame:
    """Convierte la matriz cruda de una pestaña en DataFrame. Las columnas
    conocidas se renombran al nombre canónico (resolviendo acentos y mayúsculas);
    las demás se conservan tal cual, para que agregar una columna nueva en Google
    Sheets baste para que la app la reconozca sin cambiar código."""
    if not valores or not valores[0]:
        return pd.DataFrame(columns=columnas_canonicas)
    headers_reales = [str(h) for h in valores[0]]
    ancho = len(headers_reales)
    filas = [(list(f) + [""] * ancho)[:ancho] for f in valores[1:]]

    vistos, limpios = {}, []
    for i, h in enumerate(headers_reales):
        nombre = h.strip() or f"Columna {i + 1}"
        if _norm(nombre) in vistos:
            vistos[_norm(nombre)] += 1
            nombre = f"{nombre} ({vistos[_norm(nombre)]})"
        else:
            vistos[_norm(nombre)] = 1
        limpios.append(nombre)

    df = pd.DataFrame(filas, columns=limpios)
    mapa = {}
    for canon in columnas_canonicas:
        for real in df.columns:
            if _norm_encabezado(real) == _norm_encabezado(canon) and real not in mapa:
                mapa[real] = canon
                break
    df = df.rename(columns=mapa)
    df = df.loc[:, ~df.columns.duplicated()]
    for c in columnas_canonicas:
        if c not in df.columns:
            df[c] = ""
    return df


NO_ESPECIFICADO = "Sin especificar"


_ALIAS_PAISES_CRUDO = {
    "Estados Unidos": ["usa", "us", "u.s.a", "u.s.a.", "u.s.", "eeuu", "ee.uu", "ee.uu.", "eu",
                       "united states", "united states of america", "estados unidos de america",
                       "usa.", "america"],
    "China": ["china", "prc", "p.r. china", "republica popular china", "cn", "china.", "chna", "chian"],
    "Corea del Sur": ["corea", "korea", "south korea", "corea del sur", "republica de corea", "kr"],
    "India": ["india", "in"],
    "Japón": ["japon", "japan", "jp"],
    "Alemania": ["alemania", "germany", "de"],
    "Brasil": ["brasil", "brazil", "br"],
    "España": ["espana", "spain", "es"],
    "Italia": ["italia", "italy", "it"],
    "Turquía": ["turquia", "turkey", "turkiye", "tr"],
    "México": ["mexico", "mx"],
    "Colombia": ["colombia", "co"],
    "Países Bajos": ["paises bajos", "holanda", "netherlands", "holland", "nl"],
    "Reino Unido": ["reino unido", "united kingdom", "uk", "inglaterra", "england", "gb"],
    "Canadá": ["canada", "ca"],
    "Taiwán": ["taiwan", "taiwan roc", "tw"],
    "Vietnam": ["vietnam", "viet nam", "vn"],
    "Tailandia": ["tailandia", "thailand", "th"],
    "Panamá": ["panama", "pa"],
    "Francia": ["francia", "france", "fr"],
}


ALIAS_PAISES = {}


for _canon, _formas in _ALIAS_PAISES_CRUDO.items():
    ALIAS_PAISES[_norm(_canon)] = _canon
    for _f in _formas:
        ALIAS_PAISES[_norm(_f)] = _canon


_VACIOS_PAIS = {"", "n/a", "na", "n.a.", "-", "--", "s/d", "nd", "no aplica", "pendiente", "?",
                "sin especificar"}


_RX_NO_PAIS = re.compile(r"^[\d\s/:.\-]+$")


def _no_parece_pais(v) -> bool:
    """Filas con las columnas corridas meten fechas y números en País_Origen.
    Sin esto, "2026-08-04 19:58:00" se dibuja como si fuera un país y estira el
    eje del gráfico hasta deformarlo en pantallas de celular."""
    t = str(v or "").strip()
    return bool(t) and bool(_RX_NO_PAIS.match(t))


def unificar_paises(serie: pd.Series) -> pd.Series:
    """'China', 'CHINA' y 'china ' son el mismo país y no deben salir como tres
    barras distintas en el gráfico ni como tres opciones del filtro. Para lo que
    no está en la tabla de equivalencias se usa la grafía más usada del propio
    Sheet, sin inventar equivalencias de negocio."""
    valores = [str(v or "").strip() for v in serie]
    grupos = {}
    for v in valores:
        clave = _norm(v)
        if clave in _VACIOS_PAIS or clave in ALIAS_PAISES:
            continue
        grupos.setdefault(clave, {})
        grupos[clave][v] = grupos[clave].get(v, 0) + 1
    canonico = {c: max(op.items(), key=lambda kv: (kv[1], -len(kv[0])))[0] for c, op in grupos.items()}

    def resolver(v):
        clave = _norm(v)
        if clave in _VACIOS_PAIS or _no_parece_pais(v):
            return NO_ESPECIFICADO
        return ALIAS_PAISES.get(clave) or canonico.get(clave, NO_ESPECIFICADO)

    return pd.Series([resolver(v) for v in valores], index=serie.index)


def columnas_extra(df: pd.DataFrame) -> list:
    """Columnas que el usuario agregó en el Sheet y que la app no gestiona."""
    conocidas = set(ALL_COLUMNS) | COLUMNAS_INTERNAS | {"Fecha_Recibido", "Categoria_Origen",
                                                        "Registrado_Por", "FechaParsed", "Anio", "Mes",
                                                        COL_FECHA_ALMACEN, COL_FECHA_LLEGADA_PUERTO}
    return [c for c in df.columns if c not in conocidas]


def columna_de_valor(df: pd.DataFrame):
    """Detecta si el Sheet trae una columna de valor monetario, sin obligar a que
    se llame de una forma concreta."""
    for c in df.columns:
        if _norm(c) in NOMBRES_VALOR:
            return c
    return None


def _celda_escribible(v):
    """Lo que se puede mandar a Google Sheets: una celda vacía de Excel llega de
    pandas como NaN (float) y la API la rechaza ('Out of range float values are not
    JSON compliant'), tumbando la escritura completa. NaN/None -> ''."""
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    return v


def es_numero(v) -> bool:
    """NaN es truthy en Python, así que 'if valor' NO sirve para descartar celdas
    vacías de una columna numérica de pandas."""
    return v is not None and pd.notna(v)


def a_numero(valor):
    """'US$ 145,300.50' -> 145300.5. Devuelve None si no hay número."""
    texto = str(valor or "").strip()
    if not texto:
        return None
    limpio = re.sub(r"[^0-9,.\-]", "", texto)
    if not limpio:
        return None
    if "," in limpio and "." in limpio:
        if limpio.rfind(",") > limpio.rfind("."):
            limpio = limpio.replace(".", "").replace(",", ".")
        else:
            limpio = limpio.replace(",", "")
    elif "," in limpio:
        entero, _, decimales = limpio.rpartition(",")
        limpio = f"{entero.replace(',', '')}.{decimales}" if len(decimales) in (1, 2) else limpio.replace(",", "")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3}){2,}", limpio):
        # '1.200.000': dos o más grupos de tres con punto y ninguna coma solo pueden
        # ser separadores de miles. Antes devolvía None y ese monto dejaba de sumar
        # sin avisar. ('1.500', con un solo punto, sigue leyéndose 1.5.)
        limpio = limpio.replace(".", "")
    try:
        return float(limpio)
    except ValueError:
        return None


def formato_dinero(monto: float) -> str:
    if monto >= 1_000_000:
        return f"US$ {monto / 1_000_000:,.2f} M"
    if monto >= 10_000:
        return f"US$ {monto / 1_000:,.0f} K"
    return f"US$ {monto:,.0f}"


# --- Lectura parcial tras guardar (v5.63) -----------------------------------
# Guardar un dato obligaba a releer las 11 pestañas del libro (Recibido y Pagos crecen cada mes): era la
# mayor parte de la espera después de cada clic. Ahora cada escritura anota qué pestañas tocó y la lectura
# siguiente pide a Google solo esas; las demás salen de la última lectura completa si es reciente. La
# lectura de fondo, ↻ Actualizar y el arranque siguen leyendo el libro entero.
MAX_EDAD_LECTURA = 90        # s: con una lectura completa más vieja que esto, se lee todo


@st.cache_resource
def _crudo() -> dict:
    """Estado compartido del servidor: "hojas" {título: (inicio de la lectura, valores)}, "sucias"
    {título: hora en que se escribió}, "todo": hora en que alguien pidió releer todo, "completa": inicio de
    la última lectura del libro entero."""
    return {"hojas": {}, "sucias": {}, "todo": 0.0, "completa": 0.0}


def _por_leer(titulos: list) -> list:
    """Pestañas que hay que pedir a Google: todas, solo las escritas después de leerlas, o ninguna."""
    c = _crudo()
    if (c["todo"] >= c["completa"] or time.time() - c["completa"] > MAX_EDAD_LECTURA
            or any(t not in c["hojas"] for t in titulos)):
        return list(titulos)
    return [t for t in titulos if c["sucias"].get(t, 0.0) >= c["hojas"][t][0]]


def _leer_pestanas(ss, titulos: list) -> list:
    """Valores de cada pestaña, en el orden de `titulos`. Si alguien guarda mientras se está leyendo, lo
    guardado se vuelve a pedir: antes esa lectura a medias se quedaba en la caché y quien guardó no veía su
    cambio hasta 45 s después."""
    c = _crudo()
    pedir = _por_leer(titulos) or list(titulos)       # nada escrito = es la renovación normal: todo
    for _ in range(3):
        inicio = time.time()
        rangos = ["'" + t.replace("'", "''") + f"'!A1:AZ{MAX_FILAS_LECTURA}" for t in pedir]
        bloques = _con_reintento(lambda: ss.values_batch_get(rangos)).get("valueRanges", [])
        for t, bloque in zip(pedir, bloques):
            if t not in c["hojas"] or c["hojas"][t][0] <= inicio:
                c["hojas"][t] = (inicio, bloque.get("values", []))
        if len(pedir) == len(titulos):
            c["completa"] = max(c["completa"], inicio)
        pedir = _por_leer(titulos)
        if not pedir:
            break
    return [c["hojas"][t][1] if t in c["hojas"] else [] for t in titulos]


PAUSA_TRAS_FALLO = 180      # s sin volver a hacer esperar a nadie por una fuente que está fallando


@st.cache_resource
def _lecturas() -> dict:
    """{fuente: {"buena": última lectura que salió bien, "hora": cuándo, "fallo": (cuándo, mensaje) o None}},
    compartido por el servidor (ver con_respaldo)."""
    return {}


def recordar_lectura(fuente: str, lectura: dict) -> dict:
    """Lo llama cada lectura de Google al terminar bien, también las del calentador."""
    _lecturas()[fuente] = {"buena": lectura, "hora": time.time(), "fallo": None}
    return lectura


def anotar_fallo(fuente: str, mensaje: str, vigencia: float = 0) -> None:
    """`vigencia`: segundos en que la última lectura buena todavía cuenta como al día (no hay nada que avisar)."""
    previa = _lecturas().get(fuente)
    if previa and time.time() - previa["hora"] >= vigencia:
        previa["fallo"] = (time.time(), mensaje)


# refresh_mode="background" (v5.43): pasado CACHE_TTL se entrega la copia vencida al instante y se relee en
# segundo plano; solo después de 2×CACHE_TTL sin releer alguien espera a Google. calentador.py la mantiene
# siempre dentro de esa ventana, así que entrar tras un rato sin uso ya no espera la lectura completa.
@st.cache_data(ttl=CACHE_TTL, show_spinner=False, refresh_mode="background")
def _cargar_todo_remoto() -> dict:
    """UNA sola llamada a la API trae las pestañas de categoría, el histórico y Pagos (o solo las
    que se acaban de escribir: ver _leer_pestanas).

    A propósito NO atrapa errores de lectura: st.cache_data solo guarda retornos
    exitosos, así que si Google falla la excepción sube y nada queda cacheado —
    el siguiente rerun reintenta al instante. Quien convierte el fallo en un
    dict con "error" (sin cachearlo) es la envoltura cargar_todo().
    """
    try:
        ss = get_spreadsheet()
        indice = _indice_hojas()
    except Exception as e:
        raise RuntimeError(f"No se pudo conectar con el Google Sheet: {e}") from e

    for intento in (1, 2):
        objetivos = []  # (etiqueta, titulo_real)
        for cat in CATEGORIAS:
            ws = indice.get(_norm(cat))
            if ws is not None:
                objetivos.append((cat, ws.title))
        ws_rec = indice.get(_norm(RECIBIDO_SHEET))
        if ws_rec is not None:
            objetivos.append((RECIBIDO_SHEET, ws_rec.title))
        # Pagos es opcional a propósito: si nadie ha registrado un cargo todavía,
        # la pestaña ni existe. Se crea sola con el primer guardar_pago().
        ws_pagos = indice.get(_norm(PAGOS_SHEET))
        if ws_pagos is not None:
            objetivos.append((PAGOS_SHEET, ws_pagos.title))
        ws_cerrados = indice.get(_norm(PAGOS_CERRADOS_SHEET))
        if ws_cerrados is not None:
            objetivos.append((PAGOS_CERRADOS_SHEET, ws_cerrados.title))

        if not objetivos:
            raise RuntimeError("El Google Sheet no tiene ninguna de las pestañas esperadas.")

        try:
            matrices = _leer_pestanas(ss, [titulo for _, titulo in objetivos])
            break
        except gspread.exceptions.APIError as e:
            # 400 = Google no reconoce el título de alguna pestaña: alguien la borró o la renombró
            # después de que la app guardó el índice de pestañas en memoria. Antes eso dejaba TODA
            # lectura fallando hasta reiniciar el servidor (↻ Actualizar no limpia el índice).
            # Se relee el índice (una llamada) y se reintenta una sola vez.
            if _codigo_api(e) == 400 and intento == 1:
                _refrescar_estructura()
                indice = _indice_hojas()
                continue
            raise RuntimeError(f"Google Sheets no respondió (posible límite de cuota): {e}") from e
        except ERRORES_RED as e:
            raise RuntimeError("Google Sheets no contestó a tiempo. La app lo vuelve a intentar sola; si sigue "
                               "igual, pulsa ↻ Actualizar.") from e

    frames, historico, avisos = [], pd.DataFrame(columns=COLUMNAS_RECIBIDO), []
    pagos, cerrados = pd.DataFrame(columns=COLUMNAS_PAGOS), None

    for (etiqueta, _titulo), valores in zip(objetivos, matrices):
        if len(valores) >= MAX_FILAS_LECTURA:
            avisos.append(
                f"La pestaña '{etiqueta}' llegó al tope de {MAX_FILAS_LECTURA:,} filas que la app lee. "
                "Puede haber embarques más abajo que no se están mostrando; hay que archivar lo viejo "
                "o subir el límite en el código."
            )
        if etiqueta == RECIBIDO_SHEET:
            historico = _df_desde_valores(valores, COLUMNAS_RECIBIDO)
            historico["FilaSheet"] = range(2, len(historico) + 2)
            continue
        if etiqueta == PAGOS_SHEET:
            pagos = _df_desde_valores(valores, COLUMNAS_PAGOS)
            pagos["FilaSheet"] = range(2, len(pagos) + 2)
            continue
        if etiqueta == PAGOS_CERRADOS_SHEET:
            cerrados = _df_desde_valores(valores, COLUMNAS_PAGOS)
            cerrados["FilaSheet"] = range(2, len(cerrados) + 2)     # fila de SU pestaña
            continue
        df_cat = _df_desde_valores(valores, ALL_COLUMNS)
        df_cat["Categoria"] = etiqueta
        # Fila real = índice + 2 (encabezado + base 1). Se guarda ANTES de filtrar
        # porque es lo que las escrituras usan para tocar la fila correcta.
        df_cat["FilaSheet"] = range(2, len(df_cat) + 2)
        frames.append(df_cat)

    if frames:
        activos = pd.concat(frames, ignore_index=True)
        for c in (COL_BL, COL_DESC):
            activos[c] = activos[c].astype(str).str.strip()
        activos = activos[(activos[COL_BL] != "") | (activos[COL_DESC] != "")]
        activos = activos.reset_index(drop=True)
        activos[COL_PAIS] = unificar_paises(activos[COL_PAIS])
    else:
        activos = pd.DataFrame(columns=ALL_COLUMNS + ["Categoria", "FilaSheet"])

    if not historico.empty:
        historico = historico[historico[COL_BL].astype(str).str.strip() != ""].reset_index(drop=True)

    if not pagos.empty:
        pagos = pagos[pagos[COL_BL].astype(str).str.strip() != ""].reset_index(drop=True)
    if cerrados is not None:
        cerrados = cerrados[cerrados[COL_BL].astype(str).str.strip() != ""]
        if not cerrados.empty:
            pagos = pd.concat([pagos.assign(**{COL_CERRADO: False}), cerrados.assign(**{COL_CERRADO: True})], ignore_index=True)
            pagos[COL_CERRADO] = pagos[COL_CERRADO].astype(bool)
            pagos = pagos.fillna("")

    return recordar_lectura("principal", {
        "activos": activos, "historico": historico, "pagos": pagos, "hora": ahora_rd(), "avisos": avisos})


def _tablero_vacio() -> dict:
    """El dict de datos sin una sola fila: lo que el dashboard muestra como
    'Todavía no hay embarques cargados'. Las claves y columnas son fijas porque
    el resto de la app las espera siempre, haya o no haya datos."""
    return {
        "activos": pd.DataFrame(columns=ALL_COLUMNS + ["Categoria", "FilaSheet"]),
        "historico": pd.DataFrame(columns=COLUMNAS_RECIBIDO),
        "pagos": pd.DataFrame(columns=COLUMNAS_PAGOS + ["FilaSheet"]),
        "hora": ahora_rd(), "avisos": [],
    }


def con_respaldo(fuente: str, leer):
    """(lectura, error). Si Google falla, una copia de la última lectura buena de esa `fuente` con el error al
    lado; None si todavía no hubo ninguna (v7.0). Antes, un fallo de Google dejaba la pantalla vacía, como si no
    hubiera datos, y cada clic esperaba los reintentos (~30 s). Ahora, mientras siga fallando, solo espera el
    primero: el calentador reintenta por detrás y ↻ Actualizar fuerza otro intento. Escribir viendo una lectura
    vieja sigue siendo seguro: toda escritura relee su fila en vivo."""
    previa = _lecturas().get(fuente)
    if previa and previa["fallo"] and time.time() - previa["fallo"][0] < PAUSA_TRAS_FALLO:
        return copy.deepcopy(previa["buena"]), previa["fallo"][1]
    try:
        return leer(), None
    except Exception as e:  # noqa: BLE001 - la UI muestra este mensaje; nunca un traceback
        mensaje = str(e) or type(e).__name__
        anotar_fallo(fuente, mensaje)
        return copy.deepcopy(previa["buena"]) if previa else None, mensaje


def cargar_todo() -> dict:
    """Lectura cacheada del libro completo. El FRACASO no se cachea: la siguiente corrida vuelve a pedirle a
    Google. Mientras tanto se entrega la última lectura buena; "vacia" dice que no hay ninguna."""
    _hilo.guardo = _hilo.repetida = False     # empieza una corrida: no arrastra nada de la anterior
    lectura, error = con_respaldo("principal", _cargar_todo_remoto)
    return {**(lectura or _tablero_vacio()), "error": error, "vacia": lectura is None, "token": token_lectura()}


@st.cache_resource
def _generacion_lectura() -> dict:
    """Contador del servidor que sube con cada invalidar_caches() (una escritura de la app o ↻ Actualizar)."""
    return {"n": 0}


def token_lectura() -> str:
    """Llave de caché de Entrega Provisional y Órdenes de compra (v5.43). Antes era la hora de la lectura
    principal, que ahora se renueva sola en segundo plano cada ~45 s: con esa llave, cada renovación
    obligaba a esas vistas a esperar a Google. Este token cambia solo cuando alguien guarda o pulsa
    ↻ Actualizar, que es cuando de verdad hay que releerlas al momento."""
    return f"g{_generacion_lectura()['n']}"


def invalidar_caches():
    """Que la próxima lectura vaya a Google. Justo después de guardar (_escritura) basta con las pestañas
    escritas y no hace falta releer Taller, Entrega Provisional ni Órdenes, que no cambiaron. Llamada sin
    haber guardado (↻ Actualizar) relee todo."""
    for lectura in list(_lecturas().values()):
        lectura["fallo"] = None          # se vuelve a intentar ahora mismo
    if getattr(_hilo, "guardo", False):
        _hilo.guardo = False
        _cargar_todo_remoto.clear()
        _headers.clear()
        return
    _generacion_lectura()["n"] += 1
    _crudo()["todo"] = time.time()
    _cargar_todo_remoto.clear()
    _headers.clear()
    _cargar_taller_remoto.clear()


# --- Taller (Sheet aparte) --------------------------------------------------
# Sheet independiente del principal, con su propio secret TALLER_SHEET_ID. Se lee
# con su propia llamada y su propia caché a propósito: un fallo de Taller (permisos,
# cuota, pestaña renombrada) no debe tumbar Tránsito ni Pagos, que usan cargar_todo().
# OJO: get_worksheet, _headers, _asegurar_columnas y _localizar_fila buscan hojas por
# título dentro del Sheet PRINCIPAL; no sirven para este.
NOMBRE_TALLER = "Repuesto y Taller"     # nombre visible de la sección y de la pestaña
PESTANAS_TALLER = (NOMBRE_TALLER, "Taller")   # pestaña: nombre nuevo primero; "Taller" por compatibilidad
COL_T_EMPRESA = "EMPRESA"
COL_T_PROVEEDOR = "PROVEEDOR"
COL_T_PRIORIDAD = "PRIORIDAD"           # entero 1..PRIORIDAD_MAX, igual que Pagos
COL_T_CLIENTE = "CLIENTE"
COL_T_SOLICITUD = "FECHA DE LA SOLICITUD"
COL_T_DIAS = "DÍAS SIN PAGAR"           # fórmula del Sheet; la app lo calcula y no lo lee
COL_T_CORTE = "FECHA DE CORTE"          # = fecha en que se pagó (decisión del 12 oct 2026)
COL_T_USD = "USD PENDIENTE"             # solo dólares
COL_T_DOP = "DOP PENDIENTE"             # solo pesos
COLUMNAS_TALLER = [COL_T_EMPRESA, COL_T_PROVEEDOR, COL_T_PRIORIDAD, COL_T_CLIENTE,
                   COL_T_SOLICITUD, COL_T_DIAS, COL_T_CORTE, COL_T_USD, COL_T_DOP]
# Abonos (v5.44): acumulado de pagos parciales por renglón. Son OPCIONALES: sin estas
# columnas la sección funciona como antes. Las columnas RESTANTE del Sheet son fórmulas:
# la app no las lee ni las escribe, calcula el restante ella misma.
COL_T_ABONO_USD = "ABONADO US"
COL_T_ABONO_DOP = "ABONADO RD$"
COLUMNAS_TALLER_ABONO = [COL_T_ABONO_USD, COL_T_ABONO_DOP]
MAX_FILAS_TALLER = 5000


def taller_configurado() -> bool:
    """True si existe el secret TALLER_SHEET_ID. Sin él, la sección Repuesto y Taller no aparece."""
    try:
        return bool(str(st.secrets.get("TALLER_SHEET_ID", "") or "").strip())
    except Exception:
        return False


@st.cache_resource
def get_spreadsheet_taller():
    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    creds = Credentials.from_service_account_info(
        st.secrets["gcp_service_account"], scopes=scopes
    )
    client = gspread.authorize(creds)
    client.set_timeout(ESPERA_GOOGLE)
    return client.open_by_key(str(st.secrets["TALLER_SHEET_ID"]).strip())


def _mensaje_taller(e) -> str:
    codigo = _codigo_api(e)
    if codigo == 403:
        return ("El Sheet de Repuesto y Taller rechazó el acceso. Verifica que siga compartido como "
                "Editor con la cuenta de servicio de la app.")
    if codigo == 404:
        return "No se encontró el Sheet de Repuesto y Taller. Verifica el ID en el secret TALLER_SHEET_ID."
    if codigo == 400:
        return (f"No se pudo leer la pestaña '{NOMBRE_TALLER}' (o 'Taller') del Sheet de {NOMBRE_TALLER}. "
                "Verifica que exista con ese nombre.")
    if codigo == 429:
        return "Google Sheets está limitando las peticiones. Espera unos segundos y pulsa Actualizar."
    return f"Google Sheets no respondió al leer Repuesto y Taller ({e})."


# Más larga que CACHE_TTL a propósito: toda escritura de la app limpia esta caché (así que
# solo se retrasa lo que alguien teclee directo en el Sheet) y "Actualizar" también la limpia.
TTL_TALLER = 120


# Encabezados alternativos aceptados en la pestaña (formato de Repuesto, oct 2026).
# La app trabaja con los nombres canónicos de arriba; el Sheet puede usar cualquiera.
ALIAS_ENCABEZADOS_TALLER = {
    COL_T_PROVEEDOR: ("SUPLIDOR",),
    COL_T_PRIORIDAD: ("PRIORIDAD DE PAGO",),
    COL_T_SOLICITUD: ("FECHA DE SOLICITUD", "FECHA"),
    COL_T_CORTE: ("FECHA DE PAGO",),
    COL_T_USD: ("PENDIENTE US", "PENDIENTE US$", "MONTO $US", "MONTO US$", "MONTO USD"),
    COL_T_DOP: ("PENDIENTE RD$", "PENDIENTE $RD", "PENDIENTE RD", "MONTO $RD", "MONTO RD$", "MONTO DOP"),
}


def _canonizar_encabezados_taller(headers: list) -> list:
    """Devuelve los encabezados con los alias reemplazados por el nombre canónico.
    Si ya existe la columna canónica, el alias no se toca (no se duplica)."""
    headers = [str(h) for h in headers]
    presentes = {_norm_encabezado(h) for h in headers}
    for canon, alias in ALIAS_ENCABEZADOS_TALLER.items():
        if _norm_encabezado(canon) in presentes:
            continue
        for i, h in enumerate(headers):
            if _norm_encabezado(h) in {_norm_encabezado(a) for a in alias}:
                headers[i] = canon
                presentes.add(_norm_encabezado(canon))
                break
    return headers


def _leer_pestana_taller(ss) -> tuple:
    """values_get de la pestaña de Repuesto y Taller. Prueba el nombre nuevo y, si Google
    dice que ese rango no existe (400), el antiguo 'Taller'. Devuelve (respuesta, nombre)."""
    params = {"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": "SERIAL_NUMBER"}
    ultimo = None
    for nombre in PESTANAS_TALLER:
        rango = f"'{nombre}'!A1:Z{MAX_FILAS_TALLER}"
        try:
            return _con_reintento(lambda: ss.values_get(rango, params=params)), nombre
        except gspread.exceptions.APIError as e:
            ultimo = e
            if getattr(getattr(e, "response", None), "status_code", None) != 400:
                raise
    # Ningún nombre conocido existe. Si el Sheet tiene UNA sola pestaña, es esa (el Sheet
    # es exclusivo de Repuesto y Taller). Si tiene varias, se dice cuáles hay.
    try:
        titulos = [w.title for w in _con_reintento(lambda: ss.worksheets())]
    except Exception:  # noqa: BLE001 - se prefiere el error original
        raise ultimo
    if len(titulos) == 1:
        nombre = titulos[0]
        rango = "'" + nombre.replace("'", "''") + f"'!A1:Z{MAX_FILAS_TALLER}"
        return _con_reintento(lambda: ss.values_get(rango, params=params)), nombre
    raise RuntimeError(f"No hay una pestaña llamada '{NOMBRE_TALLER}' en el Sheet. Pestañas encontradas: "
                       + ", ".join(f"'{t}'" for t in titulos) + f". Renombra la correcta a '{NOMBRE_TALLER}'.")


@st.cache_data(ttl=TTL_TALLER, show_spinner=False, refresh_mode="background")   # v5.43, ver _cargar_todo_remoto
def _cargar_taller_remoto() -> dict:
    """UNA llamada a la API. No atrapa errores: st.cache_data solo guarda retornos
    exitosos, así que un fallo no queda cacheado y el siguiente rerun reintenta.
    Lee valores SIN formato (números y fechas seriales): así no depende de la
    configuración regional del Sheet (15/10 vs 10/15, coma vs punto decimal)."""
    try:
        ss = get_spreadsheet_taller()
    except gspread.exceptions.APIError as e:
        raise RuntimeError(_mensaje_taller(e)) from e
    except gspread.exceptions.SpreadsheetNotFound as e:
        raise RuntimeError("No se encontró el Sheet de Repuesto y Taller, o no está compartido con la cuenta de "
                           "servicio de la app. Verifica el ID en TALLER_SHEET_ID y que el Sheet esté "
                           "compartido como Editor con esa cuenta.") from e
    except Exception as e:
        raise RuntimeError(f"No se pudo abrir el Sheet de Repuesto y Taller ({type(e).__name__}): {e}") from e
    try:
        respuesta, _ = _leer_pestana_taller(ss)
    except gspread.exceptions.APIError as e:
        raise RuntimeError(_mensaje_taller(e)) from e
    valores = respuesta.get("values", [])
    if valores and valores[0]:
        valores = [_canonizar_encabezados_taller(valores[0])] + valores[1:]
    # Las de abono solo si el Sheet las tiene: así la vista sabe si puede ofrecerlas.
    abonos = [c for c in COLUMNAS_TALLER_ABONO if valores and _columna_indice(valores[0], c)]
    df = _df_desde_valores(valores, COLUMNAS_TALLER + abonos)
    df["FilaSheet"] = range(2, len(df) + 2)   # fila real = índice + 2 (encabezado + base 1)
    return recordar_lectura("taller", {"df": df, "hora": ahora_rd()})


def cargar_taller() -> dict:
    """Lectura cacheada del Sheet de Repuesto y Taller. El FRACASO no se cachea y nunca sube como excepción:
    vuelve en "error", con la última lectura buena si la hubo, para que solo esa sección lo muestre."""
    r, error = con_respaldo("taller", _cargar_taller_remoto)
    if r is None:
        return {"df": pd.DataFrame(columns=COLUMNAS_TALLER + ["FilaSheet"]),
                "hora": ahora_rd(), "aviso": "", "error": error, "vacia": True}
    aviso = ""
    if len(r["df"]) + 1 >= MAX_FILAS_TALLER:
        aviso = (f"El Sheet de Repuesto y Taller llegó al tope de {MAX_FILAS_TALLER:,} filas que la app lee. "
                 "Puede haber renglones más abajo que no se muestran.")
    return {"df": r["df"], "hora": r["hora"], "aviso": aviso, "error": error, "vacia": False}


# --- Escrituras -------------------------------------------------------------
def _con_manejo_apierror(func):
    """Convierte un APIError de gspread (cuota, permisos) en (False, mensaje)
    legible en vez de tumbar la página con un traceback."""
    def envoltura(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except gspread.exceptions.APIError as e:
            codigo = _codigo_api(e)
            if codigo == 429:
                return False, ("Google Sheets está limitando las peticiones (demasiadas a la vez). "
                               "Espera unos segundos y repite la acción.")
            if codigo == 403:
                return False, ("Google Sheets rechazó la operación por permisos. Verifica que el Sheet "
                               "siga compartido como Editor con la cuenta de servicio de la app.")
            return False, f"Google Sheets rechazó la operación ({e}). Espera unos segundos e intenta de nuevo."
        except ERRORES_RED:
            return False, ("Se cortó la conexión con Google y no se sabe si el cambio quedó guardado. Pulsa "
                           "↻ Actualizar y compruébalo antes de repetir la acción.")
        except Exception as e:  # noqa: BLE001 - último cortafuegos antes de la UI
            return False, f"Error inesperado: {e}"
    envoltura.__name__ = func.__name__
    return envoltura


@st.cache_resource
def _candado_escritura():
    """Una escritura a la vez en el Sheet principal. RLock: unas escrituras llaman a otras."""
    return threading.RLock()


def _escritura(func):
    """Para toda función que escribe en el Sheet principal (v5.63).

    1. Candado: Streamlit atiende a cada persona (y a cada clic nuevo) en su propio hilo. Las escrituras
       ubican la fila por número, así que si otra borra una fila entre «buscar» y «escribir», el número ya es
       de otro embarque. Dos a la vez podían borrar o editar la fila equivocada.
    2. Foto única de cada pestaña mientras dura la operación (ver _foto).
    3. Anota las pestañas tocadas para releer solo esas (ver _leer_pestanas)."""
    @wraps(func)
    def envoltura(*args, **kwargs):
        if getattr(_hilo, "tocadas", None) is not None:       # llamada desde otra escritura
            return func(*args, **kwargs)
        with _candado_escritura():
            _hilo.fotos, _hilo.cabeceras, _hilo.tocadas = {}, {}, set()
            try:
                return func(*args, **kwargs)
            finally:
                ahora = time.time()
                for titulo in _hilo.tocadas:
                    _crudo()["sucias"][titulo] = ahora
                _hilo.fotos = _hilo.cabeceras = _hilo.tocadas = None
                _hilo.guardo = True
    return envoltura


MARGEN_REPETIDA = 3.0        # s


@st.cache_resource
def _ultima_por_sesion() -> dict:
    return {}


def _contexto_sesion():
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        return get_script_run_ctx(suppress_warning=True)
    except Exception:  # noqa: BLE001 - sin contexto (pruebas, hilos) todo funciona como antes
        return None


def _firma_llamada(nombre: str, args, kwargs) -> str:
    def _texto(v):
        return v.to_csv() if isinstance(v, pd.DataFrame) else repr(v)
    crudo = "|".join([nombre, *map(_texto, args), *(f"{k}={_texto(v)}" for k, v in sorted(kwargs.items()))])
    return hashlib.md5(crudo.encode("utf-8", "ignore")).hexdigest()


def _sin_repetir(func):
    """Un doble clic no repite la escritura (v5.63).

    Si se pulsa otra vez mientras se guarda, Streamlit arranca una segunda corrida EN PARALELO con la
    primera. La segunda volvía a archivar un embarque ya archivado y dejaba en pantalla «El BL ya no está…»
    como si hubiera fallado, con la tarjeta todavía visible. Ahora la segunda espera a la primera y, si es la
    misma llamada de la misma sesión y la primera salió bien, devuelve ese mismo resultado."""
    @wraps(func)
    def envoltura(*args, **kwargs):
        contexto = _contexto_sesion()
        if contexto is None or getattr(_hilo, "tocadas", None) is not None:
            return func(*args, **kwargs)
        llamada, firma, todas = time.time(), _firma_llamada(func.__name__, args, kwargs), _ultima_por_sesion()
        for vieja in [k for k, v in list(todas.items()) if llamada - v["uso"] > 86400]:
            todas.pop(vieja, None)
        mia = todas.setdefault(contexto.session_id, {"candado": threading.RLock(), "firma": "", "fin": 0.0,
                                                     "resultado": None, "uso": llamada})
        with mia["candado"]:
            mia["uso"] = llamada
            if mia["firma"] == firma and llamada < mia["fin"] + MARGEN_REPETIDA:
                _hilo.repetida = _hilo.guardo = True       # ya está en la bitácora y ya se escribió
                return mia["resultado"]
            _hilo.repetida, mia["firma"] = False, ""
            resultado = func(*args, **kwargs)
            if isinstance(resultado, tuple) and resultado and resultado[0]:
                mia.update(firma=firma, fin=time.time(), resultado=resultado)
            return resultado
    return envoltura


def usuario_actual() -> str:
    """Nombre de quien tiene la sesión. Se lee sin pasar por st.session_state[...] a propósito (v5.63):
    ese acceso es un punto donde Streamlit corta la corrida si llegó otro clic, y cortaba justo entre
    guardar y anotar en la bitácora: el cambio quedaba hecho, sin rastro y con la pantalla vieja."""
    contexto = _contexto_sesion()
    if contexto is not None:
        try:
            return str(contexto.session_state.filtered_state.get("usuario", "desconocido"))
        except Exception:  # noqa: BLE001
            pass
    return st.session_state.get("usuario", "desconocido")


@st.cache_resource
def estado_bitacora() -> dict:
    """Último resultado de registrar_log, compartido por todo el servidor: {"error": texto o "",
    "desde": hora del primer fallo seguido, "fallos": cuántos seguidos}. v5.42: la bitácora estuvo
    4 meses sin escribir (pestaña Log protegida) y nadie lo supo porque el fallo se tragaba en silencio;
    ahora el administrador lo ve en pantalla."""
    return {"error": "", "desde": None, "fallos": 0}


def _anotar_bitacora(error: str = ""):
    estado = estado_bitacora()
    if not error:
        estado.update(error="", desde=None, fallos=0)
        return
    if not estado["error"]:
        estado["desde"] = ahora_rd()
    estado["error"], estado["fallos"] = error, estado["fallos"] + 1


@st.cache_resource
def _cola_bitacora():
    """Un solo hilo: las líneas quedan en el orden en que ocurrieron."""
    return ThreadPoolExecutor(max_workers=1, thread_name_prefix="bitacora")


def _servidor_real() -> bool:
    try:
        from streamlit.runtime import Runtime
        return Runtime.exists() and type(Runtime.instance()) is Runtime   # las pruebas ponen uno simulado
    except Exception:  # noqa: BLE001
        return False


def registrar_log(accion: str, bl: str = "", categoria: str = "", detalle: str = ""):
    """Bitácora de quién hizo qué. Nunca debe romper la operación principal:
    si el log falla, la acción ya se ejecutó y eso es lo que importa. El fallo sí
    queda anotado (estado_bitacora) para que el administrador lo vea.

    v5.63: la hora y el usuario se toman aquí, pero la escritura a Google (~0,3-1 s) va en un hilo aparte:
    quien guardó no la espera. En las pruebas (sin servidor) se escribe en el momento."""
    if getattr(_hilo, "repetida", False):       # doble clic: la primera corrida ya lo anotó
        _hilo.repetida = False
        return
    fila = [ahora_rd().strftime("%Y-%m-%d %H:%M:%S"), usuario_actual(), accion, str(bl), categoria, detalle]
    if _servidor_real():
        try:
            _cola_bitacora().submit(_escribir_log, fila)
            return
        except RuntimeError:                    # el servidor se está apagando: se escribe aquí mismo
            pass
    _escribir_log(fila)


def _escribir_log(fila: list):
    try:
        ws = get_worksheet(LOG_SHEET)
        if ws is None:
            ss = get_spreadsheet()
            ws = ss.add_worksheet(title=LOG_SHEET, rows=5000, cols=len(COLUMNAS_LOG))
            ws.update(range_name="A1", values=[COLUMNAS_LOG], value_input_option="RAW")
            _refrescar_estructura()
            ws = get_worksheet(LOG_SHEET)
        ws.append_row(fila, value_input_option="RAW")
        _anotar_bitacora()
    except Exception as e:  # noqa: BLE001 - la acción principal ya se hizo; el fallo se anota
        if isinstance(e, gspread.exceptions.APIError) and _codigo_api(e) == 403:
            texto = ("Google rechazó escribir en la pestaña 'Log' (403). Lo usual: la pestaña está protegida y "
                     "la cuenta de servicio de la app no está entre sus editores.")
        else:
            texto = f"{type(e).__name__}: {e}"
        try:
            _anotar_bitacora(texto)
        except Exception:  # noqa: BLE001
            pass


# --- Taller: escrituras (rol taller y admin) ---------------------------------
ROLES_ESCRITURA_TALLER = ("admin", "taller")
_DATOS_TALLER = [COL_T_EMPRESA, COL_T_PROVEEDOR, COL_T_PRIORIDAD, COL_T_CLIENTE,
                 COL_T_SOLICITUD, COL_T_CORTE, COL_T_USD, COL_T_DOP]   # todo menos DÍAS (fórmula)
_ETIQUETA_EMPRESA_SHEET = {EMPRESA_ANTILLANA: "ANTILLANA", EMPRESA_TECNICARIBE: "TECNICARIBE",
                           EMPRESA_MOTOR_IBERICO: "MOTOR IBÉRICO"}


@st.cache_resource
def _lock_taller():
    """Candado de proceso: serializa leer-verificar-escribir entre sesiones."""
    return threading.Lock()


def _canon_celda(v) -> str:
    if hasattr(v, "item"):
        v = v.item()
    if v is None or isinstance(v, bool):
        return "" if v is None else str(v)
    if isinstance(v, (int, float)):
        return format(float(v), ".10g")
    return str(v).strip()


def snapshot_taller(fila) -> tuple:
    """Huella de los campos que la app escribe en un renglón (los 8 editables y los
    2 de abono; Series/dict con los nombres del Sheet). La UI la toma al SELECCIONAR el renglón; la escritura la compara con
    lo que hay en vivo y se niega si alguien lo cambió en medio."""
    return tuple(_canon_celda(fila.get(c, "")) for c in _DATOS_TALLER + COLUMNAS_TALLER_ABONO)


def _validar_taller(d: dict, hoy: date):
    """Devuelve (mensaje_de_error, valores_para_escribir). La API de Sheets se salta
    las validaciones del Sheet, así que la app valida por su cuenta."""
    empresa = _ETIQUETA_EMPRESA_SHEET.get(d.get("empresa"))
    if not empresa:
        return "Elige la empresa.", None
    prov = " ".join(str(d.get("proveedor") or "").split())
    if not prov:
        return "El proveedor es obligatorio.", None
    if len(prov) > 120:
        return "El proveedor es demasiado largo (máximo 120 caracteres).", None
    cli = " ".join(str(d.get("cliente") or "").split())
    if len(cli) > 120:
        return "El cliente es demasiado largo (máximo 120 caracteres).", None
    for t in (prov, cli):
        if t and t[0] in "=+-@":
            return "El texto no puede empezar con = + - @.", None
    prio = d.get("prioridad")
    if prio is not None and not es_prioridad_valida(prio):
        return "La prioridad debe ser un número entero desde 1 (o quedar vacía).", None
    sol, corte = d.get("solicitud"), d.get("corte")
    if not isinstance(sol, date):
        return "La fecha de la solicitud es obligatoria.", None
    if sol > hoy:
        return "La fecha de la solicitud no puede ser futura.", None
    if corte is not None:
        if not isinstance(corte, date):
            return "La fecha de pago no es válida.", None
        if corte < sol:
            return "La fecha de pago no puede ser anterior a la solicitud.", None
        if corte > hoy:
            return "La fecha de pago no puede ser futura.", None
    montos = []
    for etq, v in (("USD", d.get("usd")), ("DOP", d.get("dop"))):
        if v is None or v == "":
            montos.append("")
            continue
        try:
            n = float(v)
        except (TypeError, ValueError):
            return f"El monto {etq} no es un número.", None
        if n != n or n in (float("inf"), float("-inf")) or n < 0:
            return f"El monto {etq} debe ser un número mayor o igual a 0.", None
        montos.append(round(n, 2))
    if not any(m not in ("", 0) for m in montos):
        return "Indica al menos un monto mayor que 0 (USD o DOP).", None
    return None, {
        COL_T_EMPRESA: empresa, COL_T_PROVEEDOR: prov,
        COL_T_PRIORIDAD: "" if prio is None else int(prio), COL_T_CLIENTE: cli,
        COL_T_SOLICITUD: (sol - EPOCH_SHEETS).days,
        COL_T_CORTE: "" if corte is None else (corte - EPOCH_SHEETS).days,
        COL_T_USD: montos[0], COL_T_DOP: montos[1],
    }


def _taller_en_vivo():
    """Lee el Sheet de Repuesto y Taller SIN caché. Devuelve (ws, posiciones, filas) con
    filas = {nº de fila: {columna: valor}}; posiciones = {columna: nº de columna}."""
    ss = get_spreadsheet_taller()
    respuesta, nombre_ws = _leer_pestana_taller(ss)
    valores = respuesta.get("values", [])
    headers = _canonizar_encabezados_taller(valores[0]) if valores else []
    pos = {c: _columna_indice(headers, c) for c in COLUMNAS_TALLER}
    faltan = [c for c, p in pos.items() if p is None]
    if faltan:
        raise ValueError("Faltan columnas en el Sheet de Repuesto y Taller: " + ", ".join(faltan))
    pos.update({c: p for c in COLUMNAS_TALLER_ABONO if (p := _columna_indice(headers, c))})
    filas = {}
    for i, f in enumerate(valores[1:], start=2):
        filas[i] = {c: (f[p - 1] if p - 1 < len(f) else "") for c, p in pos.items()}
    return ss.worksheet(nombre_ws), pos, filas


def _taller_operar(accion: str, fila, snapshot, construir):
    """Núcleo común de las escrituras. construir(vivo) -> (error, {columna: valor}, detalle)
    (vivo = renglón actual, o None al agregar). Bajo candado: lee en vivo, verifica
    rol y que el renglón no haya cambiado, escribe por posición de encabezado y
    registra en la bitácora del Sheet principal."""
    if st.session_state.get("rol") not in ROLES_ESCRITURA_TALLER:
        return False, "Tu rol no tiene permiso para modificar Repuesto y Taller."
    if not taller_configurado():
        return False, "El Sheet de Repuesto y Taller no está configurado."
    with _lock_taller():
        ws, pos, filas = _taller_en_vivo()
        vivo = None
        if fila is None:                        # agregar: primer renglón preparado y en blanco
            # Un renglón con abono escrito no está libre: el nuevo lo heredaría.
            n = next((i for i in sorted(filas)
                      if not any(_canon_celda(filas[i].get(c, "")) for c in _DATOS_TALLER + COLUMNAS_TALLER_ABONO)),
                     None)
            if n is None:
                n = (max(filas) + 1) if filas else 2
            if n > MAX_FILAS_TALLER or n > ws.row_count:
                return False, ("No hay renglones preparados libres en el Sheet de Repuesto y Taller. "
                               "Agrega filas al Sheet (copiando las de abajo) y repite.")
        else:
            n = int(fila)
            vivo = filas.get(n)
            if n < 2 or vivo is None or snapshot_taller(vivo) != tuple(snapshot):
                return False, ("Ese renglón cambió en el Sheet mientras lo tenías abierto "
                               "(o ya no existe). Pulsa Actualizar y vuelve a seleccionarlo.")
        error, cambios, detalle = construir(vivo)
        if error:
            return False, error
        peticiones = [{"range": rowcol_to_a1(n, pos[c]), "values": [[v]]} for c, v in cambios.items()]
        _con_reintento(lambda: ws.batch_update(peticiones, value_input_option="RAW"))
    _cargar_taller_remoto.clear()
    registrar_log(accion, bl=f"Repuesto y Taller fila {n}", categoria="Repuesto y Taller", detalle=detalle)
    return True, f"Hecho (fila {n})."


def _resumen_taller(vals: dict) -> str:
    columnas = _DATOS_TALLER + [c for c in COLUMNAS_TALLER_ABONO if c in vals]
    return "; ".join(f"{c}={_canon_celda(vals.get(c, ''))}" for c in columnas)


_MONEDAS_TALLER = (("US$", COL_T_USD, COL_T_ABONO_USD), ("RD$", COL_T_DOP, COL_T_ABONO_DOP))


def _fecha_taller(v):
    """La fecha como la entiende la vista (taller._fecha_celda). Con parsear_fecha a secas, un renglón cuya
    solicitud se veía bien en pantalla («miércoles 14 de octubre de 2026») se rechazaba al pagarlo."""
    from taller import _fecha_celda   # import tardío: taller importa este módulo
    return _fecha_celda(v)


def _numero_celda(v):
    """Monto de una celda: 0.0 si está vacía; None si tiene algo que no es un número."""
    if hasattr(v, "item"):
        v = v.item()
    if v is None or str(v).strip() == "":
        return 0.0
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return a_numero(v)


@_con_manejo_apierror
@_sin_repetir
def taller_agregar(datos: dict):
    def construir(_):
        error, v = _validar_taller(datos, hoy_rd())
        return error, v, ("nuevo: " + _resumen_taller(v)) if v else ""
    return _taller_operar("Repuesto y Taller: agregar", None, None, construir)


@_con_manejo_apierror
@_sin_repetir
def taller_editar(fila: int, snapshot: tuple, datos: dict):
    def construir(vivo):
        error, v = _validar_taller(datos, hoy_rd())
        if error:
            return error, None, ""
        for etq, col, col_ab in _MONEDAS_TALLER:
            abonado = _numero_celda(vivo.get(col_ab, "")) or 0
            if abonado > 0 and round(abonado - (v[col] or 0), 2) > 0:
                return (f"El renglón ya tiene {etq} {abonado:,.2f} abonados: el monto no puede ser menor. "
                        "Si el abono está mal, bórralo primero."), None, ""
        return None, v, "antes: " + _resumen_taller(vivo) + " | después: " + _resumen_taller({**vivo, **v})
    return _taller_operar("Repuesto y Taller: editar", fila, snapshot, construir)


@_con_manejo_apierror
@_sin_repetir
def taller_marcar_pago(fila: int, snapshot: tuple, fecha):
    """fecha = fecha de pago (queda Pagado) o None (vuelve a Pendiente)."""
    def construir(vivo):
        sol = _fecha_taller(vivo.get(COL_T_SOLICITUD))
        hoy = hoy_rd()
        if fecha is not None:
            if sol is None:
                return "El renglón no tiene fecha de solicitud válida.", None, ""
            if fecha < sol:
                return "La fecha de pago no puede ser anterior a la solicitud.", None, ""
            if fecha > hoy:
                return "La fecha de pago no puede ser futura.", None, ""
        nuevo = "" if fecha is None else (fecha - EPOCH_SHEETS).days
        detalle = f"{COL_T_CORTE}: {_canon_celda(vivo.get(COL_T_CORTE))} -> {_canon_celda(nuevo)}"
        abonos = [f"{c}={_canon_celda(vivo.get(c))}" for c in COLUMNAS_TALLER_ABONO if _canon_celda(vivo.get(c, ""))]
        if abonos:
            detalle += "; abonos previos: " + ", ".join(abonos)
        return None, {COL_T_CORTE: nuevo}, detalle
    return _taller_operar("Repuesto y Taller: pago" if fecha else "Repuesto y Taller: quitar pago", fila, snapshot, construir)


@_con_manejo_apierror
@_sin_repetir
def taller_abonar(fila: int, snapshot: tuple, usd, dop, fecha):
    """Suma un pago parcial a lo ya abonado. No admite más que el restante. Si con él
    no queda nada por pagar, escribe la fecha de pago (la de este abono). Cada abono
    queda en la bitácora con su fecha."""
    def construir(vivo):
        if _canon_celda(vivo.get(COL_T_CORTE)):
            return "Ese renglón ya tiene un dato en la fecha de pago: no admite abonos.", None, ""
        sol = _fecha_taller(vivo.get(COL_T_SOLICITUD))
        if sol is None:
            return "El renglón no tiene fecha de solicitud válida.", None, ""
        if not isinstance(fecha, date):
            return "La fecha del abono no es válida.", None, ""
        if fecha < sol:
            return "La fecha del abono no puede ser anterior a la solicitud.", None, ""
        if fecha > hoy_rd():
            return "La fecha del abono no puede ser futura.", None, ""
        cambios, partes, restantes = {}, [], []
        for (etq, col, col_ab), valor in zip(_MONEDAS_TALLER, (usd, dop)):
            pendiente, abonado = _numero_celda(vivo.get(col)), _numero_celda(vivo.get(col_ab, ""))
            if pendiente is None or abonado is None:
                return f"En el Sheet, el monto o el abonado en {etq} no es un número. Corrígelo allí.", None, ""
            try:
                abono = round(float(valor or 0), 2)
            except (TypeError, ValueError):
                return f"El abono en {etq} no es un número.", None, ""
            if not 0 <= abono < float("inf"):
                return f"El abono en {etq} debe ser un número mayor o igual a 0.", None, ""
            restante = round(pendiente - abonado, 2)
            if abono:
                if col_ab not in vivo:
                    return f"El Sheet no tiene la columna {col_ab}.", None, ""
                if abono > restante:
                    return (f"El abono ({etq} {abono:,.2f}) es mayor que el restante "
                            f"({etq} {max(restante, 0):,.2f})."), None, ""
                cambios[col_ab] = round(abonado + abono, 2)
                restante = round(pendiente - cambios[col_ab], 2)
                partes.append(f"{etq} {abono:,.2f} (abonado {etq} {cambios[col_ab]:,.2f}, "
                              f"restante {etq} {restante:,.2f})")
            restantes.append(restante)
        if not cambios:
            return "Indica un abono mayor que 0.", None, ""
        detalle = (f"{_canon_celda(vivo.get(COL_T_PROVEEDOR))}: abono del {fecha.strftime('%d/%m/%Y')}: "
                   + "; ".join(partes))
        if all(r <= 0 for r in restantes):
            cambios[COL_T_CORTE] = (fecha - EPOCH_SHEETS).days
            detalle += " -> queda Pagado"
        return None, cambios, detalle
    return _taller_operar("Repuesto y Taller: abono", fila, snapshot, construir)


@_con_manejo_apierror
@_sin_repetir
def taller_quitar_abonos(fila: int, snapshot: tuple):
    """Para corregir un abono mal registrado: deja el acumulado vacío (queda en la bitácora)."""
    def construir(vivo):
        cambios = {c: "" for c in COLUMNAS_TALLER_ABONO if _canon_celda(vivo.get(c, ""))}
        if not cambios:
            return "Ese renglón no tiene abonos.", None, ""
        return None, cambios, "abonos quitados: " + "; ".join(f"{c}={_canon_celda(vivo.get(c))}" for c in cambios)
    return _taller_operar("Repuesto y Taller: quitar abonos", fila, snapshot, construir)


@_con_manejo_apierror
@_sin_repetir
def taller_limpiar(fila: int, snapshot: tuple):
    """'Eliminar' = vaciar los 8 campos del renglón y sus abonos (no se desplazan filas
    ni se tocan las fórmulas de DÍAS y RESTANTE). Lo anterior queda en la bitácora."""
    def construir(vivo):
        columnas = _DATOS_TALLER + [c for c in COLUMNAS_TALLER_ABONO if c in vivo]
        return None, {c: "" for c in columnas}, "borrado: " + _resumen_taller(vivo)
    return _taller_operar("Repuesto y Taller: eliminar", fila, snapshot, construir)


@_con_manejo_apierror
@_sin_repetir
@_escritura
def append_row(datos: dict, categoria: str):
    ws = get_worksheet(categoria)
    if ws is None:
        return False, f"No existe la pestaña '{categoria}' en el Google Sheet."
    datos = dict(datos)
    datos[COL_ACTUALIZACION] = marca_ahora()
    datos[COL_ACTUALIZADO_POR] = usuario_actual()
    bl = str(datos.get(COL_BL, "")).strip()
    if bl and _norm(bl) in _bls_existentes(ws):
        return False, (f"Ya hay una fila con el BL '{bl}' en '{ws.title}'. Si es un embarque "
                       "parcial del mismo BL, edita la fila existente; si no, actualiza los "
                       "datos y revisa antes de guardar.")
    # Solo se asegura la columna de los campos que traen valor real: así una
    # categoría que no usa OC o Modelo_Serie no termina con esa columna vacía.
    columnas_a_asegurar = [c for c, v in datos.items() if str(v).strip()]
    headers = _asegurar_columnas(ws, columnas_a_asegurar)
    _agregar_filas(ws, headers, [_fila_desde_dict(headers, datos)])
    return True, ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def append_rows_bulk(df: pd.DataFrame, categoria: str):
    ws = get_worksheet(categoria)
    if ws is None:
        return False, f"No existe la pestaña '{categoria}' en el Google Sheet."
    existentes = _bls_existentes(ws)
    repetidos = sorted({str(_celda_escribible(r.get(COL_BL, ""))).strip() for _, r in df.iterrows()
                        if str(_celda_escribible(r.get(COL_BL, ""))).strip()
                        and _norm(_celda_escribible(r.get(COL_BL))) in existentes})
    if repetidos:
        return False, (f"Estos BL ya están en '{ws.title}': {', '.join(repetidos)}. "
                       "Quítalos del archivo o actualiza los datos antes de cargar.")
    opcionales = [c for c in OPCIONALES_CATEGORIA
                  if c in df.columns and df[c].map(_celda_escribible).astype(str).str.strip().ne("").any()]
    # Via_Transporte NO es "opcional por categoría" como Modelo/OC/EE -- toda
    # categoría puede tener embarques aéreos o marítimos -- así que se escribe
    # siempre que la carga masiva la traiga resuelta (ver form_carga_masiva).
    # Antes quedaba fuera de OPCIONALES_CATEGORIA y esta función la descartaba
    # en silencio: cada carga masiva perdía el modo de transporte sin importar
    # lo que trajera el Excel, y el resto de la app caía al valor por defecto
    # (Marítimo) aunque el embarque fuera aéreo.
    if COL_VIA in df.columns and COL_VIA not in opcionales:
        opcionales.append(COL_VIA)
    headers = _asegurar_columnas(ws, [COL_ACTUALIZACION, COL_ACTUALIZADO_POR, *opcionales])
    sello, autor = marca_ahora(), usuario_actual()
    columnas_fila = REQUIRED_COLUMNS + opcionales
    filas = []
    for _, r in df.iterrows():
        datos = {c: _celda_escribible(r.get(c, "")) for c in columnas_fila}
        datos[COL_ACTUALIZACION] = sello
        datos[COL_ACTUALIZADO_POR] = autor
        filas.append(_fila_desde_dict(headers, datos))
    _agregar_filas(ws, headers, filas)
    return True, ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def actualizar_embarque(bl_original: str, categoria: str, datos: dict,
                        fila_sugerida=None, sello_esperado: str = "", forzar: bool = False):
    """Edición de un embarque ya cargado. Lee la fila actual para no pisar
    columnas que la app no gestiona, y reescribe la fila completa de una vez.

    Bloqueo optimista: si el sello de Fecha_Actualizacion de la fila cambió
    respecto al que tenía la pantalla, otra persona la editó mientras tanto y se
    aborta en vez de pisarle el cambio en silencio."""
    ws = get_worksheet(categoria)
    if ws is None:
        return False, f"No existe la pestaña '{categoria}'."
    fila, error = _localizar_fila(ws, bl_original, fila_sugerida)
    if error:
        return False, error

    columnas_a_asegurar = [COL_ACTUALIZACION, COL_ACTUALIZADO_POR,
                           *[c for c, v in datos.items() if str(v).strip()]]
    headers = _asegurar_columnas(ws, columnas_a_asegurar)
    combinado = _leer_fila(ws, fila, headers)
    combinado_norm = {_norm_encabezado(k): v for k, v in combinado.items()}

    sello_actual = str(combinado_norm.get(_norm_encabezado(COL_ACTUALIZACION), "")).strip()
    if not forzar and (sello_esperado or sello_actual) and sello_actual != str(sello_esperado).strip():
        autor = str(combinado_norm.get(_norm_encabezado(COL_ACTUALIZADO_POR), "")).strip() or "otra persona"
        return False, (f"{autor} modificó este embarque el {sello_actual}, después de que abriste esta "
                       "pantalla. Actualiza los datos y revisa antes de guardar, o marca la casilla de "
                       "sobrescritura si estás seguro.")

    combinado.update(datos)
    combinado[COL_ACTUALIZACION] = marca_ahora()
    combinado[COL_ACTUALIZADO_POR] = usuario_actual()

    # Si la fila queda confirmada, el ETA resultante ES la fecha de llegada, así
    # que tiene que aguantar las mismas reglas que al confirmarla. Se valida
    # también cuando solo se edita el ETA de una fila ya confirmada: cambiar esa
    # fecha es cambiar la llegada, aunque la casilla no se toque.
    #
    # Antes esto se resolvía vaciando la confirmación cuando el ETA se iba a
    # futuro. Era peor: el embarque retrocedía de etapa sin que nadie lo supiera.
    combinado_final = {_norm_encabezado(k): v for k, v in combinado.items()}
    if es_llego_si(combinado_final.get(_norm_encabezado(COL_LLEGO), "")):
        problema = validar_eta_confirmado(combinado_final.get(_norm_encabezado(COL_ETA), ""),
                                          combinado_final.get(_norm_encabezado(COL_FECHA_DECLARACION), ""))
        if problema:
            return False, problema

    # Solo las celdas editadas + los dos sellos (ver _peticiones_celdas).
    escribir = {**datos, COL_ACTUALIZACION: combinado[COL_ACTUALIZACION],
                COL_ACTUALIZADO_POR: combinado[COL_ACTUALIZADO_POR]}
    _con_reintento(lambda: ws.batch_update(_peticiones_celdas(fila, headers, escribir),
                                           value_input_option="RAW"))
    return True, ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def marcar_llegada(bl: str, categoria: str, valor: str, fila_sugerida=None, sello_esperado=None):
    """Escribe la respuesta a '¿ya llegó?'.

    valor = "SI"  -> llegó; la fecha de llegada pasa a ser el ETA de la fila
    valor = "NO"  -> se verificó que NO llegó (deja constancia de la revisión)
    valor = ""    -> borra la marca, vuelve a 'sin revisar'

    Vacío y "NO" NO son lo mismo: vacío es 'nadie ha mirado', NO es 'miré y
    sigue sin llegar'. Sin esa distinción no se puede saber si un embarque está
    atrasado o simplemente desatendido.

    Poner "NO" o vaciar la marca borra también la fecha de declaración: no se
    puede haber declarado algo que no ha llegado.

    Confirmar con SI valida antes el ETA de la fila (ver validar_eta_confirmado):
    ese valor pasa a ser la fecha real de llegada, así que no puede ser futuro
    ni ilegible."""
    ws = get_worksheet(categoria)
    if ws is None:
        return False, f"No existe la pestaña '{categoria}'."
    fila, error = _localizar_fila(ws, bl, fila_sugerida)
    if error:
        return False, error

    headers = _asegurar_columnas(ws, [COL_LLEGO, COL_ACTUALIZACION, COL_ACTUALIZADO_POR])
    indices = {_norm_encabezado(h): i + 1 for i, h in enumerate(headers)}

    # El sello se verifica en CUALQUIER sentido (antes solo al confirmar con SI:
    # «Deshacer llegada» o «No, está retrasado» desde una pantalla vieja pisaban
    # lo que otra persona acababa de registrar, declaración incluida).
    if es_llego_si(valor) or sello_esperado is not None:
        actual = _leer_fila(ws, fila, headers)
        actual_norm = {_norm_encabezado(k): v for k, v in actual.items()}
        conflicto = _conflicto_sello(actual_norm, sello_esperado)
        if conflicto:
            return False, conflicto
    if es_llego_si(valor):
        problema = validar_eta_confirmado(actual_norm.get(_norm_encabezado(COL_ETA), ""),
                                          actual_norm.get(_norm_encabezado(COL_FECHA_DECLARACION), ""))
        if problema:
            return False, problema

    peticiones = [
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_LLEGO)]), "values": [[valor]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZACION)]), "values": [[marca_ahora()]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZADO_POR)]), "values": [[usuario_actual()]]},
    ]
    if not es_llego_si(valor):
        columna_dec = indices.get(_norm_encabezado(COL_FECHA_DECLARACION))
        if columna_dec:
            peticiones.append({"range": rowcol_to_a1(fila, columna_dec), "values": [[""]]})
    _con_reintento(lambda: ws.batch_update(peticiones, value_input_option="RAW"))
    return True, ""


def confirmar_llegada(bl: str, categoria: str, fila_sugerida=None, sello_esperado=None):
    """Un clic: 'esta carga ya llegó a puerto'. A partir de aquí el ETA de la
    fila vale como fecha real de llegada y el reloj de días en puerto arranca."""
    return marcar_llegada(bl, categoria, LLEGO_SI, fila_sugerida=fila_sugerida,
                          sello_esperado=sello_esperado)


def marcar_no_llego(bl: str, categoria: str, fila_sugerida=None, sello_esperado=None):
    """'Revisé y todavía no ha llegado'. Deja constancia de la revisión sin
    arrancar ningún contador."""
    return marcar_llegada(bl, categoria, LLEGO_NO, fila_sugerida=fila_sugerida,
                          sello_esperado=sello_esperado)


def validar_eta_confirmado(eta_crudo, declaracion=None):
    """Reglas que debe cumplir el ETA de una fila con la llegada confirmada en SI.
    Devuelve un mensaje de error o "" si todo está bien.

    Existe porque, con este modelo, el ETA no es solo una estimación: en cuanto
    alguien confirma la llegada, ESE valor pasa a ser la fecha real de llegada a
    puerto y con él arrancan los días en puerto. Por eso hay que validarlo
    cuando se confirma Y cada vez que se edita una fila que ya está confirmada;
    si no, un ETA movido a futuro dejaría un embarque 'llegado' con fecha que
    todavía no ocurrió, y los contadores saldrían en negativo.

    La alternativa —borrar la confirmación en silencio cuando el ETA se mueve—
    es peor: nadie se entera de que el embarque retrocedió de etapa."""
    fecha = parsear_fecha(eta_crudo)
    if fecha is None:
        crudo = str(eta_crudo or "").strip()
        return ("La llegada está confirmada, pero el ETA "
                f"({crudo or 'vacío'}) no es una fecha que se pueda leer. Corrige el ETA, "
                "porque es el que vale como fecha real de llegada.")
    if fecha > hoy_rd():
        return (f"No se puede dar por llegada una carga con ETA {formato_eta(fecha)}, que es una "
                "fecha futura. Si todavía no ha llegado, marca '¿Llegó?' en NO; si ya llegó, "
                "corrige el ETA a la fecha real.")
    dec = parsear_fecha(declaracion)
    if dec and fecha > dec:
        return (f"El ETA {formato_eta(fecha)} quedaría después de la declaración "
                f"({formato_eta(dec)}). Corrige una de las dos fechas.")
    return ""


def _validar_orden_flujo(llegada, declaracion, almacen=None):
    """Las fechas del flujo tienen que ir en orden. Devuelve un mensaje de error
    o "" si todo está bien. Una declaración anterior a la llegada no es un dato
    válido: son contadores que después alguien lee como desempeño."""
    secuencia = [("Llegada a puerto", llegada),
                 ("Declaración", declaracion)]
    if almacen:
        secuencia.append(("Recepción en almacén", almacen))
    previa_nombre, previa_fecha = None, None
    for etapa, f in secuencia:
        if not f:
            continue
        if previa_fecha and f < previa_fecha:
            return (f"La fecha de '{etapa}' ({formato_eta(f)}) es anterior a la de "
                    f"'{previa_nombre}' ({formato_eta(previa_fecha)}). Corrige una de las dos.")
        previa_nombre, previa_fecha = etapa, f
    return ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def fijar_fecha_declaracion(bl: str, categoria: str, fecha=None, fila_sugerida=None,
                            sobrescribir: bool = False, sello_esperado=None):
    """Registra la recepción y declaración. Exige que la llegada esté confirmada:
    no se declara una carga que, según el propio Sheet, todavía no llegó."""
    ws = get_worksheet(categoria)
    if ws is None:
        return False, f"No existe la pestaña '{categoria}'."
    fila, error = _localizar_fila(ws, bl, fila_sugerida)
    if error:
        return False, error

    headers = _asegurar_columnas(
        ws, [COL_LLEGO, COL_FECHA_DECLARACION, COL_ACTUALIZACION, COL_ACTUALIZADO_POR]
    )
    indices = {_norm_encabezado(h): i + 1 for i, h in enumerate(headers)}
    combinado = _leer_fila(ws, fila, headers)
    combinado_norm = {_norm_encabezado(k): v for k, v in combinado.items()}

    conflicto = _conflicto_sello(combinado_norm, sello_esperado)
    if conflicto:
        return False, conflicto

    if not es_llego_si(combinado_norm.get(_norm_encabezado(COL_LLEGO), "")):
        return False, ("Este embarque todavía no tiene la llegada confirmada. Marca primero "
                       "'¿Llegó?' en SI y después registra la declaración.")

    llegada = parsear_fecha(combinado_norm.get(_norm_encabezado(COL_ETA), ""))
    actual = parsear_fecha(combinado_norm.get(_norm_encabezado(COL_FECHA_DECLARACION), ""))
    nueva = fecha or hoy_rd()
    final = nueva if (sobrescribir or not actual) else actual
    if final == actual:
        return True, "Sin cambios: la declaración ya estaba registrada."

    if final > hoy_rd():
        return False, (f"La fecha de declaración ({formato_eta(final)}) es futura. "
                       "Registra la fecha en que de verdad se declaró.")
    problema = _validar_orden_flujo(llegada, final)
    if problema:
        return False, problema

    peticiones = [
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_FECHA_DECLARACION)]),
         "values": [[final.isoformat()]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZACION)]), "values": [[marca_ahora()]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZADO_POR)]), "values": [[usuario_actual()]]},
    ]
    _con_reintento(lambda: ws.batch_update(peticiones, value_input_option="RAW"))
    return True, ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def avanzar_estado_puerto(bl: str, categoria: str, nueva_etapa: str, fila_sugerida=None,
                          fecha=None, sobrescribir: bool = False, sello_esperado=None):
    """Mueve el embarque a la etapa indicada. Elegir una etapa ANTERIOR deshace
    las posteriores, que es la forma de corregir un registro equivocado.

    El candado de bloqueo optimista (sello_esperado) se valida UNA sola vez,
    contra el estado de la fila al momento de llamar esta función — no en cada
    escritura interna del camino a 'Llegada a puerto', que son dos pasos (NO y
    luego SI) y el sello cambia entre uno y otro. Validarlo también en el
    segundo paso haría que ese paso siempre fallara contra el cambio que
    acaba de hacer el primero."""
    if nueva_etapa not in ETAPAS_PUERTO:
        return False, f"Etapa '{nueva_etapa}' no reconocida."
    ws = get_worksheet(categoria)
    if ws is None:
        return False, f"No existe la pestaña '{categoria}'."
    fila_num, error = _localizar_fila(ws, bl, fila_sugerida)
    if error:
        return False, error
    if sello_esperado is not None:
        headers = _encabezados(ws)
        actual_norm = {_norm_encabezado(k): v for k, v in _leer_fila(ws, fila_num, headers).items()}
        conflicto = _conflicto_sello(actual_norm, sello_esperado)
        if conflicto:
            return False, conflicto
    if nueva_etapa == ETAPA_LLEGADA:
        # Retroceder a 'llegada' = borrar la declaración conservando la llegada.
        # UNA sola escritura. Antes eran dos (marcar NO y luego SI): si la
        # segunda fallaba (cuota, permisos, o el ETA ya no pasaba la validación)
        # el embarque quedaba con la llegada DESHECHA sin que nadie lo pidiera.
        headers = _asegurar_columnas(ws, [COL_FECHA_DECLARACION, COL_ACTUALIZACION, COL_ACTUALIZADO_POR])
        actual = {_norm_encabezado(k): v for k, v in _leer_fila(ws, fila_num, headers).items()}
        if not es_llego_si(actual.get(_norm_encabezado(COL_LLEGO), "")):
            return False, ("Este embarque no tiene la llegada confirmada: no hay etapa a la que "
                           "volver. Actualiza los datos.")
        cambios = {COL_FECHA_DECLARACION: "", COL_ACTUALIZACION: marca_ahora(),
                   COL_ACTUALIZADO_POR: usuario_actual()}
        _con_reintento(lambda: ws.batch_update(_peticiones_celdas(fila_num, headers, cambios),
                                               value_input_option="RAW"))
        return True, ""
    return fijar_fecha_declaracion(bl, categoria, fecha=fecha, fila_sugerida=fila_sugerida,
                                   sobrescribir=sobrescribir)


@_con_manejo_apierror
@_sin_repetir
@_escritura
def eliminar_embarque(bl: str, categoria: str, fila_sugerida=None, sello_esperado=None):
    ws = get_worksheet(categoria)
    if ws is None:
        return False, f"No existe la pestaña '{categoria}'."
    fila, error = _localizar_fila(ws, bl, fila_sugerida)
    if error:
        return False, error
    if sello_esperado is not None:
        conflicto = _conflicto_sello({_norm_encabezado(k): v for k, v in
                                      _leer_fila(ws, fila, _encabezados(ws)).items()}, sello_esperado)
        if conflicto:
            return False, conflicto
    if not _borrar_fila_bl(ws, fila, bl):
        return False, "La fila cambió mientras se procesaba; pulsa Actualizar y reintenta."
    return True, ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def marcar_como_recibido(bl: str, categoria: str, fila_sugerida=None,
                         fecha_declaracion=None, fecha_almacen=None, venta_cif=False, enviado_cliente=False,
                         sello_esperado=None):
    """Archiva el embarque en 'Recibido (Mes)' y lo saca del tablero activo.

    Candado: exige llegada confirmada y fecha de declaración. Si falta la
    declaración, la pantalla la pide ahí mismo y llega en 'fecha_declaracion'
    —se registra tal como ocurrió, no se inventa con la fecha de hoy.

    Aquí se CONGELA la llegada: el ETA vigente en este momento se escribe en
    Fecha_Llegada_Puerto del archivo. Es lo que protege el histórico de que
    alguien mueva el ETA meses después y cambie los días en puerto ya medidos.

    `sello_esperado` (v5.63): el de la pantalla, como en el resto de las acciones. Con dos parciales del mismo
    BL, una pantalla vieja podía archivar el que no era."""
    ws_origen = get_worksheet(categoria)
    if ws_origen is None:
        return False, f"No existe la pestaña '{categoria}'."
    fila, error = _localizar_fila(ws_origen, bl, fila_sugerida)
    if error:
        return False, error

    headers_origen = _encabezados(ws_origen)
    datos = _leer_fila(ws_origen, fila, headers_origen)
    datos_norm = {_norm_encabezado(k): v for k, v in datos.items()}
    conflicto = _conflicto_sello(datos_norm, sello_esperado)
    if conflicto:
        return False, conflicto

    if not es_llego_si(datos_norm.get(_norm_encabezado(COL_LLEGO), "")):
        return False, "FALTAN_ETAPAS::" + ETAPA_LLEGADA

    eta_crudo = str(datos_norm.get(_norm_encabezado(COL_ETA), "")).strip()
    llegada = parsear_fecha(eta_crudo)
    declaracion = parsear_fecha(datos_norm.get(_norm_encabezado(COL_FECHA_DECLARACION), "")) or \
        parsear_fecha(fecha_declaracion)
    if not declaracion:
        return False, "FALTAN_ETAPAS::" + "Recepción y declaración"

    # Venta CIF: solo se exige hasta la declaración; no hay entrada a almacén
    # propio (lo demás lo hace el comprador) y el mes del histórico es el de
    # la declaración.
    # Enviado al Cliente se trata igual que la venta CIF (sin almacén; mes = declaración);
    # lo único que cambia es la etiqueta en Tipo_Recepcion, para distinguirlo.
    sin_almacen = bool(venta_cif or enviado_cliente)
    almacen = None if sin_almacen else (parsear_fecha(fecha_almacen) or hoy_rd())
    hoy = hoy_rd()
    for nombre, f in (("Declaración", declaracion), ("Recepción en almacén", almacen)):
        if f and f > hoy:
            return False, (f"La fecha de '{nombre}' ({formato_eta(f)}) es futura: registra la "
                           "fecha en que de verdad ocurrió.")
    problema = _validar_orden_flujo(llegada, declaracion, almacen)
    if problema:
        return False, problema

    base = llegada if BASE_FECHA_RECIBIDO == "llegada" else (declaracion if sin_almacen else almacen)
    fecha_recibido = base or llegada
    if fecha_recibido is None:
        return False, (f"El BL '{bl}' no tiene un ETA interpretable ('{eta_crudo or 'vacío'}'), "
                       "así que no se puede saber a qué mes pertenece.")

    ws_destino = get_worksheet(RECIBIDO_SHEET)
    if ws_destino is None:
        nombres = ", ".join(f"'{h.title}'" for h in get_spreadsheet().worksheets())
        return False, f"No existe la pestaña '{RECIBIDO_SHEET}'. Las pestañas visibles son: {nombres}."
    headers_destino = _asegurar_columnas(ws_destino, COLUMNAS_RECIBIDO)

    registro = {
        COL_BL: datos_norm.get(_norm_encabezado(COL_BL), bl),
        COL_DESC: datos_norm.get(_norm_encabezado(COL_DESC), ""),
        COL_CANT: datos_norm.get(_norm_encabezado(COL_CANT), ""),
        COL_PAIS: datos_norm.get(_norm_encabezado(COL_PAIS), ""),
        COL_VIA: datos_norm.get(_norm_encabezado(COL_VIA), ""),
        COL_ETA: llegada.isoformat() if llegada else eta_crudo,
        "Fecha_Recibido": fecha_recibido.isoformat(),
        "Categoria_Origen": categoria,
        "Registrado_Por": usuario_actual(),
        COL_ACTUALIZACION: marca_ahora(),
        COL_ACTUALIZADO_POR: usuario_actual(),
        COL_FECHA_DECLARACION: declaracion.isoformat(),
        COL_FECHA_ALMACEN: almacen.isoformat() if almacen else "",
        COL_TIPO_RECEPCION: VENTA_CIF if venta_cif else (ENVIADO_CLIENTE if enviado_cliente else ""),
    }
    if llegada:
        registro[COL_FECHA_LLEGADA_PUERTO] = llegada.isoformat()
    # Se conserva TODO el rastro: sin esto, archivar borraba la evidencia de por
    # dónde pasó el embarque y con cuánta demora en cada paso.
    for columna in OPCIONALES_CATEGORIA:
        valor = str(datos_norm.get(_norm_encabezado(columna), "")).strip()
        if valor:
            registro[columna] = valor

    respuesta = _agregar_filas(ws_destino, headers_destino, [_fila_desde_dict(headers_destino, registro)])
    # Archivar son DOS escrituras (copiar al archivo y borrar del origen). Si la
    # segunda no se puede hacer, se intenta DESHACER la primera: así repetir la
    # acción no deja el embarque dos veces en el histórico (antes el mensaje
    # invitaba a reintentar y cada reintento agregaba otra copia).
    motivo, borrado_intentado = "", False
    try:
        if not _borrar_fila_bl(ws_origen, fila, bl):
            motivo = f"la fila {fila} de '{categoria}' cambió mientras se procesaba"
    except Exception as e:  # noqa: BLE001
        borrado_intentado = True
        motivo = f"no se pudo borrar la fila {fila} de '{categoria}' ({e})"
    if not motivo:
        return True, ""
    # Solo se deshace la copia cuando es SEGURO que el origen sigue intacto. Si Google
    # devolvió error al borrar pero la fila ya no está igual, puede que el borrado sí se
    # haya aplicado: deshacer ahí dejaría el embarque fuera de las dos pestañas.
    try:
        origen_intacto = (not borrado_intentado) or _leer_fila(ws_origen, fila, headers_origen) == datos
    except Exception:  # noqa: BLE001
        origen_intacto = False
    if origen_intacto and _deshacer_append(ws_destino, respuesta, bl):
        return False, (f"No se archivó: {motivo}. No cambió nada; actualiza los datos y repite la acción.")
    return False, (f"El embarque quedó copiado en '{RECIBIDO_SHEET}', pero {motivo}. NO repitas la acción "
                   f"(quedaría dos veces en el histórico): abre el Sheet y, si su fila sigue en '{categoria}', "
                   "bórrala a mano; después actualiza los datos.")


def _deshacer_append(ws, respuesta, bl: str) -> bool:
    """Borra la fila que un append_row acaba de agregar (la ubica por el rango que
    devolvió la API y confirma el BL antes de borrar). True solo si la borró."""
    try:
        rango = str(respuesta["updates"]["updatedRange"]).split("!")[-1]
        fila = int(re.search(r"(\d+)", rango.split(":")[0]).group(1))
        return fila >= 2 and _borrar_fila_bl(ws, fila, bl)
    except Exception:  # noqa: BLE001 - si no se puede deshacer, se avisa arriba
        return False


@_con_manejo_apierror
@_sin_repetir
@_escritura
def quitar_de_recibido(bl: str, categoria_manual: str = None, fila_sugerida=None, sello_esperado=None):
    """Reversa de 'Marcar como Recibido': devuelve el embarque a su categoría con
    lo que traía (llegada confirmada, declaración, y las opcionales que tuviera).

    La fecha de almacén no vuelve: justo eso es lo que se está deshaciendo, y
    esa columna solo existe en la pestaña de archivo."""
    ws_recibido = get_worksheet(RECIBIDO_SHEET)
    if ws_recibido is None:
        return False, f"No existe la pestaña '{RECIBIDO_SHEET}'."
    fila, error = _localizar_fila(ws_recibido, bl, fila_sugerida)
    if error:
        return False, error

    headers = _encabezados(ws_recibido)
    datos_norm = {_norm_encabezado(k): v for k, v in _leer_fila(ws_recibido, fila, headers).items()}
    conflicto = _conflicto_sello(datos_norm, sello_esperado, "registro")
    if conflicto:
        return False, conflicto

    categoria = (categoria_manual or datos_norm.get(_norm_encabezado("Categoria_Origen"), "")).strip()
    if categoria not in CATEGORIAS:
        return False, f"'{categoria or 'vacía'}' no es una categoría válida. Elige una del menú antes de confirmar."

    # El ETA que vuelve es el congelado al archivar, no el que pudiera haberse
    # movido: es la fecha con la que se midió este embarque.
    eta_vuelta = (str(datos_norm.get(_norm_encabezado(COL_FECHA_LLEGADA_PUERTO), "")).strip()
                  or str(datos_norm.get(_norm_encabezado(COL_ETA), "")).strip())

    devuelto = {
        COL_BL: datos_norm.get(_norm_encabezado(COL_BL), bl),
        COL_DESC: datos_norm.get(_norm_encabezado(COL_DESC), ""),
        COL_CANT: datos_norm.get(_norm_encabezado(COL_CANT), ""),
        COL_PAIS: datos_norm.get(_norm_encabezado(COL_PAIS), ""),
        COL_VIA: datos_norm.get(_norm_encabezado(COL_VIA), ""),
        COL_ETA: eta_vuelta,
        COL_LLEGO: LLEGO_SI,
    }
    for columna in (*OPCIONALES_CATEGORIA, COL_FECHA_DECLARACION):
        valor = str(datos_norm.get(_norm_encabezado(columna), "")).strip()
        if valor:
            devuelto[columna] = valor

    ok, mensaje = append_row(devuelto, categoria)
    if not ok:
        return False, mensaje or f"No se pudo escribir de vuelta en '{categoria}'."
    try:
        if not _borrar_fila_bl(ws_recibido, fila, bl):
            return False, (f"El embarque volvió a '{categoria}', pero la fila {fila} de "
                           f"'{RECIBIDO_SHEET}' cambió mientras se procesaba y NO se borró. "
                           "Bórralo a mano para que no quede duplicado.")
    except Exception as e:  # noqa: BLE001
        return False, (f"El embarque volvió a '{categoria}', pero no se pudo borrar de "
                       f"'{RECIBIDO_SHEET}' (fila {fila}): {e}. Bórralo a mano para que no quede duplicado.")
    return True, ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def corregir_fechas_recibido(bl: str, fila_sugerida=None, llegada=None, declaracion=None,
                             almacen=None, sello_esperado=None):
    """Corrige, en 'Recibido (Mes)', las fechas de un embarque ya archivado:
    llegada a puerto, recepción y declaración y entrada a almacén. Una fecha en
    None se deja como está (esta función corrige, nunca borra).

    Mismas reglas que al archivar: orden llegada <= declaración <= almacén y
    ninguna en el futuro (son hechos ya ocurridos). La llegada se escribe en
    Fecha_Llegada_Puerto y en ETA (al archivar valen lo mismo), así Pagos la
    sigue por la sincronización de Llegada que ya existe. Fecha_Recibido (la
    que decide el mes del histórico) se recalcula con la misma base que usa
    marcar_como_recibido."""
    ws = get_worksheet(RECIBIDO_SHEET)
    if ws is None:
        return False, f"No existe la pestaña '{RECIBIDO_SHEET}'."
    fila, error = _localizar_fila(ws, bl, fila_sugerida)
    if error:
        return False, error

    headers = _asegurar_columnas(ws, [COL_ETA, "Fecha_Recibido", COL_FECHA_LLEGADA_PUERTO,
                                      COL_FECHA_DECLARACION, COL_FECHA_ALMACEN,
                                      COL_ACTUALIZACION, COL_ACTUALIZADO_POR])
    indices = {_norm_encabezado(h): i + 1 for i, h in enumerate(headers)}
    actual = {_norm_encabezado(k): v for k, v in _leer_fila(ws, fila, headers).items()}

    conflicto = _conflicto_sello(actual, sello_esperado, "registro")
    if conflicto:
        return False, conflicto

    def _vigente(columna):
        return parsear_fecha(actual.get(_norm_encabezado(columna), ""))

    f_llegada = llegada or _vigente(COL_FECHA_LLEGADA_PUERTO) or _vigente(COL_ETA)
    f_decl = declaracion or _vigente(COL_FECHA_DECLARACION)
    es_cif = str(actual.get(_norm_encabezado(COL_TIPO_RECEPCION), "")).strip() in (VENTA_CIF, ENVIADO_CLIENTE)
    if es_cif:
        almacen = None   # una venta CIF no tiene almacén propio
    f_alm = almacen or _vigente(COL_FECHA_ALMACEN)

    hoy = hoy_rd()
    for nombre, f in (("Llegada a puerto", f_llegada), ("Declaración", f_decl),
                      ("Recepción en almacén", f_alm)):
        if f and f > hoy:
            return False, f"La fecha de '{nombre}' ({formato_eta(f)}) es futura: un embarque recibido ya ocurrió."
    problema = _validar_orden_flujo(f_llegada, f_decl, f_alm)
    if problema:
        return False, problema

    cambios = {}
    if llegada:
        cambios[COL_FECHA_LLEGADA_PUERTO] = llegada.isoformat()
        cambios[COL_ETA] = llegada.isoformat()
    if declaracion:
        cambios[COL_FECHA_DECLARACION] = declaracion.isoformat()
    if almacen:
        cambios[COL_FECHA_ALMACEN] = almacen.isoformat()
    if not cambios:
        return True, "Sin cambios."
    if es_cif:
        base, cambio_base = f_decl, declaracion
    elif BASE_FECHA_RECIBIDO == "llegada":
        base, cambio_base = f_llegada, llegada
    else:
        base, cambio_base = f_alm, almacen
    if base and cambio_base:
        cambios["Fecha_Recibido"] = base.isoformat()

    cambios[COL_ACTUALIZACION] = marca_ahora()
    cambios[COL_ACTUALIZADO_POR] = usuario_actual()
    peticiones = [{"range": rowcol_to_a1(fila, indices[_norm_encabezado(c)]), "values": [[v]]}
                  for c, v in cambios.items()]
    _con_reintento(lambda: ws.batch_update(peticiones, value_input_option="RAW"))
    return True, ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def normalizar_etas(cambios: list):
    """cambios = [(categoria, fila_sheet, valor_esperado, iso)]. Reescribe los ETA
    en ISO agrupando por pestaña: una llamada por pestaña, no una por celda.
    Antes de escribir compara con el valor que la pantalla vio: si alguien movió
    filas mientras tanto, esa celda se salta en vez de escribir sobre otra cosa."""
    if not cambios:
        return True, "Sin cambios."
    por_categoria = {}
    for categoria, fila, esperado, iso in cambios:
        por_categoria.setdefault(categoria, []).append((fila, esperado, iso))

    total, saltadas = 0, 0
    for categoria, lista in por_categoria.items():
        ws = get_worksheet(categoria)
        if ws is None:
            continue
        headers = _headers(ws.title)
        columna = _columna_indice(headers, COL_ETA)
        if columna is None:
            continue
        actuales = _con_reintento(lambda: ws.col_values(columna)) or []
        cuerpo = []
        for fila, esperado, iso in lista:
            visto = actuales[fila - 1] if len(actuales) >= fila else ""
            if str(visto).strip() != str(esperado).strip():
                saltadas += 1
                continue
            cuerpo.append({"range": rowcol_to_a1(fila, columna), "values": [[iso]]})
        if cuerpo:
            _con_reintento(lambda c=cuerpo: ws.batch_update(c, value_input_option="RAW"))
            total += len(cuerpo)
    extra = f" {saltadas} se saltaron porque el Sheet cambió; actualiza y repite." if saltadas else ""
    return True, f"{total} fecha(s) normalizada(s) a formato AAAA-MM-DD.{extra}"


# --- Escrituras: Estatus de Pago --------------------------------------------
def _buscar_fila_pago(ws, bl: str):
    """Ubica la fila de un BL en la pestaña Pagos. Devuelve (fila, ambiguo).

    A propósito NO reusa _localizar_fila(): esa función trata 'no encontrado'
    como un error, porque en tránsito toda fila ya existe de antemano. Aquí
    'no encontrado' es el caso normal la primera vez que se registra un
    expediente, así que se resuelve aparte en vez de forzar ese significado."""
    foto = _foto(ws)
    columna = _columna_indice(foto[0] if foto else [], COL_BL)
    if columna is None:
        return None, False
    valores = [f[columna - 1] if len(f) >= columna else "" for f in foto]
    objetivo = _norm(bl)
    coincidencias = [i + 1 for i, v in enumerate(valores) if i >= 1 and _norm(v) == objetivo]
    if not coincidencias:
        return None, False
    if len(coincidencias) == 1:
        return coincidencias[0], False
    return None, True


def _aplicar_validaciones_pagos(ws):
    """Mejor esfuerzo: agrega los selectores nativos de Google Sheets —
    calendario en Fecha_SinMora / Fecha_PagoRealizado, lista desplegable en
    Empresa, y en Prioridad una regla de número ≥ 1 (ya no
    lista 1-4) — para que esas columnas se elijan con clic en vez de tecleo libre.

    'strict': False en ambos casos a propósito: si algo no calza exactamente,
    Sheets lo marca con una advertencia visual en vez de RECHAZAR la
    escritura — un candado duro aquí podría bloquear una escritura real de la
    app o de Logística. Devuelve (ok, mensaje): quien llame desde la creación
    automática de la pestaña puede ignorar el resultado (es cosmético, no
    debe tumbar una escritura real de datos), pero un disparo manual sí
    necesita saber si de verdad funcionó."""
    try:
        headers = ws.row_values(1)
        requests = []
        for col_nombre in (COL_FECHA_SIN_MORA, COL_FECHA_PAGO_REAL):
            idx = _columna_indice(headers, col_nombre)
            if not idx:
                continue
            requests.append({
                "setDataValidation": {
                    "range": {
                        "sheetId": ws.id,
                        "startRowIndex": 1,
                        "endRowIndex": 2000,
                        "startColumnIndex": idx - 1,
                        "endColumnIndex": idx,
                    },
                    "rule": {
                        "condition": {"type": "DATE_IS_VALID"},
                        "showCustomUi": True,
                        "strict": False,
                    },
                },
            })
        idx_empresa = _columna_indice(headers, COL_EMPRESA)
        if idx_empresa:
            requests.append({
                "setDataValidation": {
                    "range": {
                        "sheetId": ws.id,
                        "startRowIndex": 1,
                        "endRowIndex": 2000,
                        "startColumnIndex": idx_empresa - 1,
                        "endColumnIndex": idx_empresa,
                    },
                    "rule": {
                        "condition": {"type": "ONE_OF_LIST",
                                      "values": [{"userEnteredValue": e} for e in EMPRESAS_PAGO]},
                        "showCustomUi": True,
                        "strict": False,
                    },
                },
            })
        idx_prioridad = _columna_indice(headers, COL_PRIORIDAD)
        if idx_prioridad:
            requests.append({
                "setDataValidation": {
                    "range": {
                        "sheetId": ws.id,
                        "startRowIndex": 1,
                        "endRowIndex": 2000,
                        "startColumnIndex": idx_prioridad - 1,
                        "endColumnIndex": idx_prioridad,
                    },
                    "rule": {
                        "condition": {"type": "NUMBER_GREATER_THAN_EQ",
                                      "values": [{"userEnteredValue": "1"}]},
                        "strict": False,
                    },
                },
            })
        if not requests:
            return False, "No se encontraron las columnas esperadas (fechas / Empresa / Prioridad) en la pestaña."
        get_spreadsheet().batch_update({"requests": requests})
        return True, "Selectores aplicados: calendario en las fechas, lista desplegable en Empresa y número desde 1 en Prioridad."
    except Exception as e:  # noqa: BLE001
        return False, f"No se pudo aplicar los selectores: {e}"


def _obtener_o_crear_ws_pagos():
    ws = get_worksheet(PAGOS_SHEET)
    if ws is not None:
        return ws
    ss = get_spreadsheet()
    ws = ss.add_worksheet(title=PAGOS_SHEET, rows=2000, cols=len(COLUMNAS_PAGOS))
    _con_reintento(lambda: ws.update(range_name="A1", values=[COLUMNAS_PAGOS], value_input_option="RAW"))
    _refrescar_estructura()
    ws = get_worksheet(PAGOS_SHEET)
    _aplicar_validaciones_pagos(ws)  # mejor esfuerzo, no bloquea si falla
    return ws


@_con_manejo_apierror
@_sin_repetir
@_escritura
def guardar_pago(bl: str, conceptos: dict, estado: str = None, empresa: str = None, referencia: dict = None,
                 sello_esperado=None, llegada: str = None):
    """Crea o actualiza la fila de Pagos de un BL. `conceptos` trae únicamente
    los que aplican a este expediente (los que no, se guardan vacíos: 'no
    aplica' no es lo mismo que 'cero'). `empresa`, si viene, se aplica SIEMPRE
    (crear o editar) — a diferencia de Descripción/Cantidad/Llegada, Empresa
    no tiene otra fuente de verdad que pisar: es Logística quien la fija, así
    que corregirla aquí es exactamente lo que se espera. `referencia`
    (Descripción/Cantidad/Llegada) solo se usa AL CREAR la fila — si ya
    existe, no se toca, porque esos vienen de sincronizar_pagos_con_transito().
    `llegada` (AAAA-MM-DD), si viene, SÍ se aplica siempre (crear o editar):
    es la única vía para corregir la Llegada guardada en Pagos después de que
    la sincronización o el alta manual la fijaron la primera vez — pensado
    para BL sin match en tránsito, donde no hay otra fuente de la que jalarla
    en vivo (ver LlegadaEfectiva en logica.enriquecer_pagos). No toca las
    ventanas SIN MORA ni Pago Realizado — esas se fijan aparte, con
    registrar_sin_mora() y registrar_pago_realizado()."""
    bl = str(bl or "").strip()
    if not bl:
        return False, "Falta el BL."

    ws = _obtener_o_crear_ws_pagos()
    fila, ambiguo = _buscar_fila_pago(ws, bl)
    if ambiguo:
        return False, (f"Hay más de un registro de pago para el BL '{bl}'. Corrígelo a mano en el "
                       f"Sheet '{PAGOS_SHEET}' antes de continuar.")

    if fila is None and _norm(bl) in _bls_cerrados():
        return False, f"El BL '{bl}' está en '{PAGOS_CERRADOS_SHEET}'. Reábrelo antes de cambiarlo."

    headers = _asegurar_columnas(ws, COLUMNAS_PAGOS)
    datos = {c: v for c, v in conceptos.items() if c in CONCEPTOS_PAGO}
    if estado:
        datos[COL_ESTADO_PAGO] = estado
    if empresa:
        datos[COL_EMPRESA] = empresa
    if llegada:
        datos[COL_PAGO_LLEGADA] = llegada
    datos[COL_ACTUALIZACION] = marca_ahora()
    datos[COL_ACTUALIZADO_POR] = usuario_actual()

    if fila is None:
        nuevo = {COL_BL: bl, **(referencia or {}), **datos}
        _agregar_filas(ws, headers, [_fila_desde_dict(headers, nuevo)])
        return True, ""

    combinado = _leer_fila(ws, fila, headers)
    combinado_norm = {_norm_encabezado(k): v for k, v in combinado.items()}
    conflicto = _conflicto_sello(combinado_norm, sello_esperado, que="expediente")
    if conflicto:
        return False, conflicto
    # Solo conceptos/estado/empresa/llegada que vienen en esta llamada + sellos
    # (ver _peticiones_celdas): lo demás de la fila no se toca.
    _con_reintento(lambda: ws.batch_update(_peticiones_celdas(fila, headers, datos),
                                           value_input_option="RAW"))
    return True, ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def renombrar_bl_pagos(viejo: str, nuevo: str):
    """Cambia el BL de un expediente de Pagos cuando se corrige en Tránsito (v7.3). Solo escribe el BL y los dos sellos,
    y solo si el BL viejo está en UNA fila y el nuevo en ninguna. (True, "") = Pagos no tenía ese BL."""
    ws = get_worksheet(PAGOS_SHEET)
    if ws is None:
        return True, ""
    ocupada, varias = _buscar_fila_pago(ws, nuevo)
    varias = varias or _norm(nuevo) in _bls_cerrados()
    fila, ambiguo = _buscar_fila_pago(ws, viejo)
    if fila is None and not ambiguo and _norm(viejo) in _bls_cerrados():     # está cerrado: se corrige allí
        ws = get_worksheet(PAGOS_CERRADOS_SHEET)
        fila, ambiguo = _buscar_fila_pago(ws, viejo)
    if ambiguo:
        return False, f"hay más de una fila con el BL '{viejo}' en '{PAGOS_SHEET}'. Corrígelo a mano en el Sheet."
    if fila is None:
        return True, ""
    if ocupada or varias:
        return False, (f"'{PAGOS_SHEET}' ya tiene un expediente con el BL '{nuevo}'. Revisa las dos filas en el Sheet "
                       "y deja una sola.")
    headers = _asegurar_columnas(ws, [COL_ACTUALIZACION, COL_ACTUALIZADO_POR])
    cambios = {COL_BL: str(nuevo).strip(), COL_ACTUALIZACION: marca_ahora(), COL_ACTUALIZADO_POR: usuario_actual()}
    _con_reintento(lambda: ws.batch_update(_peticiones_celdas(fila, headers, cambios), value_input_option="RAW"))
    return True, f"{str(viejo).strip()} → {str(nuevo).strip()}"


@_con_manejo_apierror
@_escritura
def igualar_llegadas_pagos(cambios: list):
    """Escribe en la columna Llegada de Pagos las fechas de Tránsito que
    difieren (cambios = [(bl, fecha)], ver logica.llegadas_desfasadas). Solo
    toca esa columna. Una sola lectura de la hoja y un solo batch_update: las
    filas se ubican por BL en la MISMA lectura y se verifica el BL de cada una
    antes de escribir; un BL repetido o que ya no está se omite. Texto ISO sin
    interpretar (RAW), igual que el resto de escrituras de la app."""
    if not cambios:
        return True, "Pagos ya coincide con Tránsito."
    ws = get_worksheet(PAGOS_SHEET)
    if ws is None:
        return False, f"No existe la pestaña '{PAGOS_SHEET}'."
    valores = _con_reintento(lambda: ws.get_all_values()) or []
    if not valores:
        return False, "Pagos está vacía."
    encabezados = [_norm_encabezado(h) for h in valores[0]]
    try:
        c_bl, c_ll = encabezados.index(_norm_encabezado(COL_BL)), encabezados.index(_norm_encabezado(COL_PAGO_LLEGADA))
    except ValueError:
        return False, "Pagos no tiene las columnas BL y Llegada."
    filas = {}
    for i, fila in enumerate(valores[1:], start=2):
        clave = _norm(fila[c_bl]) if len(fila) > c_bl else ""
        if clave:
            filas.setdefault(clave, []).append(i)
    peticiones, omitidos = [], 0
    for bl, fecha in cambios:
        donde = filas.get(_norm(bl), [])
        if len(donde) != 1:
            omitidos += 1
            continue
        peticiones.append({"range": rowcol_to_a1(donde[0], c_ll + 1), "values": [[fecha.isoformat()]]})
    if not peticiones:
        return True, "Nada que actualizar (BLs repetidos o no encontrados)."
    _con_reintento(lambda: ws.batch_update(peticiones, value_input_option="RAW"))
    registrar_log("Igualar Llegada de Pagos con Tránsito", detalle=f"{len(peticiones)} fecha(s) actualizada(s)")
    return True, f"{len(peticiones)} fecha(s) de Llegada igualadas con Tránsito." + (f" {omitidos} omitida(s)." if omitidos else "")


@_con_manejo_apierror
@_sin_repetir
@_escritura
def registrar_sin_mora(bl: str, fecha, sobrescribir: bool = False):
    """Fija la fecha límite saludable de pago, a criterio de Logística. Ya NO
    guarda montos: el total sale en vivo de los conceptos, así que aquí solo
    hace falta la fecha — sirve para medir después si el pago llegó a tiempo.
    Con sobrescribir=True se corrige una fecha ya puesta."""
    ws = get_worksheet(PAGOS_SHEET)
    if ws is None:
        return False, f"No existe la pestaña '{PAGOS_SHEET}'. Registra primero los conceptos del expediente."
    fila, ambiguo = _buscar_fila_pago(ws, bl)
    if ambiguo:
        return False, f"Hay más de un registro de pago para el BL '{bl}'."
    if fila is None:
        return False, f"El BL '{bl}' no tiene conceptos registrados todavía en '{PAGOS_SHEET}'."

    headers = _asegurar_columnas(ws, [COL_FECHA_SIN_MORA, COL_ACTUALIZACION, COL_ACTUALIZADO_POR])
    actual = {_norm_encabezado(k): v for k, v in _leer_fila(ws, fila, headers).items()}
    ya_registrado = str(actual.get(_norm_encabezado(COL_FECHA_SIN_MORA), "")).strip()
    if ya_registrado and not sobrescribir:
        return False, (f"Este expediente ya tiene una fecha saludable registrada ({ya_registrado}). "
                       "Marca la casilla de corrección para cambiarla.")

    indices = {_norm_encabezado(h): i + 1 for i, h in enumerate(headers)}
    peticiones = [
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_FECHA_SIN_MORA)]), "values": [[fecha.isoformat()]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZACION)]), "values": [[marca_ahora()]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZADO_POR)]), "values": [[usuario_actual()]]},
    ]
    _con_reintento(lambda: ws.batch_update(peticiones, value_input_option="RAW"))
    return True, ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def registrar_pago_realizado(bl: str, fecha, extra: dict, sobrescribir: bool = False):
    """Registra que el expediente ya se pagó: la fecha real y el EXTRA pagado
    de más sobre los conceptos originales (por mora, ajuste, etc.) — lo
    escribe Logística a mano, en USD y/o DOP; 0 si no hubo diferencia. No es
    un total: es la diferencia, y se le suma al total de los conceptos para
    mostrar el costo final. Marca el expediente como Pagado automáticamente.
    Con sobrescribir=True se corrige un pago ya registrado."""
    ws = get_worksheet(PAGOS_SHEET)
    if ws is None:
        return False, f"No existe la pestaña '{PAGOS_SHEET}'."
    fila, ambiguo = _buscar_fila_pago(ws, bl)
    if ambiguo:
        return False, f"Hay más de un registro de pago para el BL '{bl}'."
    if fila is None:
        return False, f"El BL '{bl}' no tiene conceptos registrados todavía en '{PAGOS_SHEET}'."

    headers = _asegurar_columnas(ws, [COL_FECHA_PAGO_REAL, COL_PAGOREAL_USD, COL_PAGOREAL_DOP,
                                       COL_ESTADO_PAGO, COL_ACTUALIZACION, COL_ACTUALIZADO_POR])
    actual = {_norm_encabezado(k): v for k, v in _leer_fila(ws, fila, headers).items()}
    ya_registrado = str(actual.get(_norm_encabezado(COL_FECHA_PAGO_REAL), "")).strip()
    if ya_registrado and not sobrescribir:
        return False, (f"Este expediente ya tiene un pago registrado ({ya_registrado}). "
                       "Marca la casilla de corrección para cambiarlo.")

    indices = {_norm_encabezado(h): i + 1 for i, h in enumerate(headers)}
    peticiones = [
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_FECHA_PAGO_REAL)]), "values": [[fecha.isoformat()]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_PAGOREAL_USD)]), "values": [[extra.get("USD", 0.0)]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_PAGOREAL_DOP)]), "values": [[extra.get("DOP", 0.0)]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ESTADO_PAGO)]), "values": [[ESTADO_PAGO_PAGADO]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZACION)]), "values": [[marca_ahora()]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZADO_POR)]), "values": [[usuario_actual()]]},
    ]
    _con_reintento(lambda: ws.batch_update(peticiones, value_input_option="RAW"))
    return True, ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def marcar_estado_pago(bl: str, estado: str):
    """Pendiente/Pagado: campo manual, lo marca Logística a criterio propio."""
    if estado not in (ESTADO_PAGO_PENDIENTE, ESTADO_PAGO_PAGADO):
        return False, f"Estado '{estado}' no reconocido."
    ws = get_worksheet(PAGOS_SHEET)
    if ws is None:
        return False, f"No existe la pestaña '{PAGOS_SHEET}'."
    fila, ambiguo = _buscar_fila_pago(ws, bl)
    if ambiguo:
        return False, f"Hay más de un registro de pago para el BL '{bl}'."
    if fila is None:
        return False, f"El BL '{bl}' no tiene conceptos registrados todavía."
    headers = _asegurar_columnas(ws, [COL_ESTADO_PAGO, COL_ACTUALIZACION, COL_ACTUALIZADO_POR])
    indices = {_norm_encabezado(h): i + 1 for i, h in enumerate(headers)}
    peticiones = [
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ESTADO_PAGO)]), "values": [[estado]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZACION)]), "values": [[marca_ahora()]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZADO_POR)]), "values": [[usuario_actual()]]},
    ]
    _con_reintento(lambda: ws.batch_update(peticiones, value_input_option="RAW"))
    return True, ""


@_con_manejo_apierror
@_sin_repetir
@_escritura
def fijar_prioridad_pago(bl: str, prioridad):
    """Fija la prioridad de pago de un expediente (entero desde 1,
    donde 1 = pagar primero), o la quita con None (celda vacía). Mismo patrón que
    marcar_estado_pago(): campo manual de Logística, una sola celda más los
    sellos de auditoría, sin tocar nada más de la fila."""
    if prioridad is not None and not es_prioridad_valida(prioridad):
        return False, f"Prioridad '{prioridad}' no reconocida: usa un número entero desde 1."
    if prioridad is not None:
        prioridad = int(prioridad)
    ws = get_worksheet(PAGOS_SHEET)
    if ws is None:
        return False, f"No existe la pestaña '{PAGOS_SHEET}'."
    fila, ambiguo = _buscar_fila_pago(ws, bl)
    if ambiguo:
        return False, f"Hay más de un registro de pago para el BL '{bl}'."
    if fila is None:
        return False, f"El BL '{bl}' no tiene conceptos registrados todavía."
    headers = _asegurar_columnas(ws, [COL_PRIORIDAD, COL_ACTUALIZACION, COL_ACTUALIZADO_POR])
    indices = {_norm_encabezado(h): i + 1 for i, h in enumerate(headers)}
    peticiones = [
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_PRIORIDAD)]),
         "values": [[prioridad if prioridad is not None else ""]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZACION)]), "values": [[marca_ahora()]]},
        {"range": rowcol_to_a1(fila, indices[_norm_encabezado(COL_ACTUALIZADO_POR)]), "values": [[usuario_actual()]]},
    ]
    _con_reintento(lambda: ws.batch_update(peticiones, value_input_option="RAW"))
    return True, ""


# --- Pagos cerrados (v7.4) ----------------------------------------------------
def _bls_cerrados() -> set:
    """BL (normalizados) de 'Pagos cerrados', leídos en vivo. Vacío si la pestaña no existe."""
    ws = get_worksheet(PAGOS_CERRADOS_SHEET)
    return set() if ws is None else _bls_existentes(ws)


def _celda_para_copiar(celda: dict) -> dict:
    """El valor con su tipo (número, fecha, texto) y su formato de número. El color no viaja: era la marca de un estado
    que ya cambió. De una fórmula se copia el resultado, porque sus referencias apuntarían a otra fila."""
    valor = celda.get("userEnteredValue") or {}
    if "formulaValue" in valor:
        valor = celda.get("effectiveValue") or {}
        if "errorValue" in valor:
            valor = {"stringValue": str(celda.get("formattedValue", ""))}
    copia = {"userEnteredValue": valor} if valor else {}
    formato = (celda.get("userEnteredFormat") or {}).get("numberFormat")
    if formato:
        copia["userEnteredFormat"] = {"numberFormat": formato}
    return copia


def _hoja_cruda(ws) -> tuple:
    """(encabezados, filas) de una pestaña, en vivo: cada fila es {encabezado normalizado: celda de la API}."""
    params = {"includeGridData": "true", "ranges": "'" + ws.title.replace("'", "''") + "'",
              "fields": "sheets(data(rowData(values(userEnteredValue,effectiveValue,formattedValue,"
                        "userEnteredFormat(numberFormat)))))"}
    hoja = _con_reintento(lambda: get_spreadsheet().fetch_sheet_metadata(params))["sheets"][0]
    datos = (hoja.get("data") or [{}])[0].get("rowData", [])
    filas = [f.get("values", []) for f in datos]
    headers = _sin_cola_vacia([str(c.get("formattedValue", "")) for c in filas[0]]) if filas else []
    claves = [_norm_encabezado(h) for h in headers]
    return headers, [dict(zip(claves, f)) for f in filas]


def huella_pago(fila) -> tuple:
    """Lo que dice un expediente, celda por celda. Mover una fila exige que siga diciendo lo mismo que se vio en pantalla:
    quien escribe directo en el Sheet no cambia el sello de actualización."""
    return tuple(str(fila.get(c, "") or "").strip() for c in COLUMNAS_PAGOS)


def _huella_cruda(cruda: dict) -> tuple:
    return tuple(str(cruda.get(_norm_encabezado(c), {}).get("formattedValue", "") or "").strip() for c in COLUMNAS_PAGOS)


def _mover_filas(origen, destino, filas: list, copias: list):
    """Agrega `copias` (filas de celdas) al final de `destino` y borra `filas` de `origen` en UN solo batchUpdate: Google
    lo aplica completo o no aplica nada, así que nunca queda un expediente en las dos pestañas ni en ninguna.
    No se repite a ciegas: tras un error ambiguo se mira si las filas ya salieron."""
    antes = len(_columna_bl(origen))
    pedidos = [{"appendCells": {"sheetId": destino.id, "rows": [{"values": c} for c in copias],
                                "fields": "userEnteredValue,userEnteredFormat.numberFormat"}}]
    pedidos += [{"deleteDimension": {"range": {"sheetId": origen.id, "dimension": "ROWS", "startIndex": f - 1, "endIndex": f}}}
                for f in sorted(filas, reverse=True)]              # de abajo hacia arriba: los números no se corren
    for intento in range(REINTENTOS_API):
        try:
            get_spreadsheet().batch_update({"requests": pedidos})
            return
        except gspread.exceptions.APIError as e:
            codigo = _codigo_api(e)
            if codigo != 429 and codigo not in CODIGOS_AMBIGUOS:
                raise
            error, ambiguo = e, codigo != 429
        except ERRORES_RED as e:
            error, ambiguo = e, True
        time.sleep(2 * (2 ** intento))
        if ambiguo:
            if len(_columna_bl(origen)) < antes:
                return                                             # sí se había aplicado
            raise error
    raise error


def _pestana_cerrados(headers_pagos: list):
    """La pestaña 'Pagos cerrados', creada al lado de Pagos si no existe, con todas las columnas de Pagos."""
    ws = get_worksheet(PAGOS_CERRADOS_SHEET)
    extra = [COL_MOTIVO_CIERRE, COL_FECHA_CIERRE]
    if ws is None:
        posicion = getattr(get_worksheet(PAGOS_SHEET), "index", None)
        columnas = [h for h in headers_pagos if h.strip()] + extra
        nueva = get_spreadsheet().add_worksheet(title=PAGOS_CERRADOS_SHEET, rows=1000, cols=len(columnas),
                                                **({} if posicion is None else {"index": posicion + 1}))
        _con_reintento(lambda: nueva.update(range_name="A1", values=[columnas], value_input_option="RAW"))
        _refrescar_estructura()
        ws = get_worksheet(PAGOS_CERRADOS_SHEET)
        try:
            ws.freeze(rows=1)
        except Exception:  # noqa: BLE001 - cosmético
            pass
        return ws, columnas
    return ws, _asegurar_columnas(ws, [h for h in headers_pagos if h.strip()] + extra)


@_con_manejo_apierror
@_sin_repetir
@_escritura
def cerrar_pagos(elegidos: list):
    """Mueve expedientes de Pagos a 'Pagos cerrados'. elegidos = [(fila, huella_pago, motivo)], tal como se vieron en
    pantalla: la fila que ya no dice exactamente lo mismo se queda en Pagos."""
    if st.session_state.get("rol") != "admin":
        return False, "Solo un administrador puede cerrar expedientes."
    ws = get_worksheet(PAGOS_SHEET)
    if ws is None:
        return False, f"No existe la pestaña '{PAGOS_SHEET}'."
    headers, crudas = _hoja_cruda(ws)
    vigentes = [(f, crudas[f - 1], motivo) for f, huella, motivo in elegidos
                if 2 <= f <= len(crudas) and _huella_cruda(crudas[f - 1]) == tuple(huella)]
    if not vigentes:
        return False, "Pagos cambió desde que abriste la pantalla. Pulsa ↻ Actualizar y repite."
    destino, columnas = _pestana_cerrados(headers)
    hoy, copias = {"userEnteredValue": {"stringValue": hoy_rd().isoformat()}}, []
    for _, cruda, motivo in vigentes:
        nuevas = {**{k: _celda_para_copiar(c) for k, c in cruda.items()},
                  _norm_encabezado(COL_MOTIVO_CIERRE): {"userEnteredValue": {"stringValue": motivo}},
                  _norm_encabezado(COL_FECHA_CIERRE): hoy}
        copias.append([nuevas.get(_norm_encabezado(h), {}) for h in columnas])
    _mover_filas(ws, destino, [f for f, _, _ in vigentes], copias)
    quedaron = len(elegidos) - len(vigentes)
    return True, (f"{len(vigentes)} expediente(s) pasaron a '{PAGOS_CERRADOS_SHEET}'."
                  + (f" {quedaron} se quedaron en Pagos porque cambiaron mientras tanto." if quedaron else ""))


@_con_manejo_apierror
@_sin_repetir
@_escritura
def reabrir_pago(bl: str, fila_sugerida=None, quitar_pago: bool = False):
    """Devuelve un expediente de 'Pagos cerrados' a Pagos, con sus montos, fechas y cotejos. Con `quitar_pago` vuelve a
    Pendiente (sin fecha de pago ni estado); si no, sigue Pagado."""
    if st.session_state.get("rol") != "admin":
        return False, "Solo un administrador puede reabrir expedientes."
    ws, destino = get_worksheet(PAGOS_CERRADOS_SHEET), get_worksheet(PAGOS_SHEET)
    if ws is None or destino is None:
        return False, f"No existe la pestaña '{PAGOS_CERRADOS_SHEET if ws is None else PAGOS_SHEET}'."
    if _norm(bl) in _bls_existentes(destino):
        return False, f"'{PAGOS_SHEET}' ya tiene una fila con el BL '{bl}'. Deja una sola antes de reabrir."
    fila, error = _localizar_fila(ws, bl, fila_sugerida)
    if error:
        return False, error
    headers, crudas = _hoja_cruda(ws)
    columnas = _asegurar_columnas(destino, [h for h in headers if h.strip() and _norm_encabezado(h) not in
                                            (_norm_encabezado(COL_MOTIVO_CIERRE), _norm_encabezado(COL_FECHA_CIERRE))])
    if fila > len(crudas) or _norm(crudas[fila - 1].get(_norm_encabezado(COL_BL), {}).get("formattedValue", "")) != _norm(bl):
        return False, "La fila cambió mientras se procesaba; pulsa ↻ Actualizar y reintenta."
    nuevas = {k: _celda_para_copiar(c) for k, c in crudas[fila - 1].items()}
    nuevas[_norm_encabezado(COL_ACTUALIZACION)] = {"userEnteredValue": {"stringValue": marca_ahora()}}
    nuevas[_norm_encabezado(COL_ACTUALIZADO_POR)] = {"userEnteredValue": {"stringValue": usuario_actual()}}
    if quitar_pago:
        for c in (COL_FECHA_PAGO_REAL, COL_ESTADO_PAGO):
            nuevas.pop(_norm_encabezado(c), None)
    _mover_filas(ws, destino, [fila], [[nuevas.get(_norm_encabezado(h), {}) for h in columnas]])
    return True, ""


@st.cache_resource
def _lock_sync_pagos():
    """Candado de proceso para sincronizar_pagos_con_transito: serializa la
    carrera dentro de este proceso (Community Cloud corre un solo proceso)."""
    return threading.Lock()


def _empresa_para_pagos(r, es_hist: bool) -> str:
    """Empresa canónica que tránsito atribuye a esta fila (fija por categoría, o la
    escrita en su columna Empresa), para llenar Pagos al sincronizar. '' si tránsito
    no la conoce ('Sin empresa') o no es una de EMPRESAS_PAGO: mejor en blanco que un
    texto que Pagos no reconozca."""
    from logica import empresa_de_embarque   # import tardío: logica importa este módulo
    categoria = r.get("Categoria_Origen" if es_hist else "Categoria", "")
    emp = empresa_de_embarque(categoria, r.get(COL_EMPRESA_EMBARQUE, ""))
    return emp if emp in EMPRESAS_PAGO else ""


@_con_manejo_apierror
@_escritura
def sincronizar_pagos_con_transito(activos: pd.DataFrame, historico: pd.DataFrame):
    """Agrega a Pagos, con BL/Descripción/Cantidad/Llegada ya llenos, los
    expedientes de tránsito (activos + histórico) que todavía no tienen fila
    ahí. Pensado para que Logística pueda abrir el Google Sheet directamente y
    encontrar la fila ya lista para escribir los montos, sin tener que crearla
    a mano ni pasar por la app.

    La Empresa de la fila nueva se copia de tránsito (ver _empresa_para_pagos).

    No pisa ni borra nada de lo que ya exista en Pagos: un BL que ya tiene
    fila se deja tal cual, aunque su descripción o llegada haya cambiado en
    tránsito después de sincronizado. Sincronizar solo AGREGA lo que falta."""
    with _lock_sync_pagos():
        ws = _obtener_o_crear_ws_pagos()
        headers = _asegurar_columnas(ws, COLUMNAS_PAGOS)
        columna_bl = _columna_indice(headers, COL_BL)
        existentes = set()
        if columna_bl:
            valores = _con_reintento(lambda: ws.col_values(columna_bl)) or []
            existentes = {_norm(v) for v in valores[1:] if str(v).strip()}
        existentes |= _bls_cerrados()      # un expediente cerrado no se vuelve a crear en Pagos

        sello, autor = marca_ahora(), usuario_actual()
        nuevas, vistos = [], set()
        for fuente, es_hist in ((activos, False), (historico, True)):
            if fuente is None or fuente.empty:
                continue
            for _, r in fuente.iterrows():
                bl = str(_celda_escribible(r.get(COL_BL, ""))).strip()
                clave = _norm(bl)
                if not bl or clave in existentes or clave in vistos:
                    continue
                if es_hist:
                    llegada = (parsear_fecha(r.get(COL_FECHA_LLEGADA_PUERTO, ""))
                              or parsear_fecha(r.get(COL_ETA, "")))
                else:
                    llegada = fecha_llegada_fila(r) or parsear_fecha(r.get(COL_ETA, ""))
                nuevas.append({
                    COL_BL: bl,
                    COL_EMPRESA: _empresa_para_pagos(r, es_hist),
                    COL_DESC: str(_celda_escribible(r.get(COL_DESC, ""))),
                    COL_CANT: str(_celda_escribible(r.get(COL_CANT, ""))),
                    COL_PAGO_LLEGADA: llegada.isoformat() if llegada else "",
                    COL_ACTUALIZACION: sello,
                    COL_ACTUALIZADO_POR: autor,
                })
                # Empresa: la de tránsito si la conoce; si no, en blanco (Logística la fija).
                vistos.add(clave)

        if not nuevas:
            return True, "0 expedientes nuevos: Pagos ya tenía todos los BL de tránsito."

        filas = [_fila_desde_dict(headers, n) for n in nuevas]
        _agregar_filas(ws, headers, filas)
        return True, f"{len(nuevas)} expediente(s) agregado(s) a Pagos desde tránsito."
