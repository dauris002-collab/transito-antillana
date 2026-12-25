"""
analitica.py — Analítica de importaciones para Antillana Comercial (v7.1).

Panel de negocio, no operativo, en una sola pantalla: cuánto tarda la carga desde que llega hasta que entra a almacén y
en qué tramo se va ese tiempo, cuánto llega cada mes, de dónde viene y qué es. Sin escrituras.

Todo habla de los mismos embarques, los RECIBIDOS del período elegido, así que las cifras cuadran entre sí. Las dos
excepciones son «En puerto ahora» (foto de hoy) y «Llegadas por mes» (mes en que llegó, no en que se recibió).

- Los días son PROMEDIO, solo con fecha de almacén real (DECISIONS #12): los archivados sin Fecha_Almacen cuentan como
  recibidos, pero no entran en los promedios.
- De Pagos sale una sola cosa: la FECHA en que se pagó el expediente. Ningún monto (DECISIONS #81).
- Cinco filtros mandan sobre todo el panel. Tocar un mes, un país o una mercancía fija el mismo filtro de arriba; cada
  dibujo se arma sin su propio filtro, para que se pueda elegir otro.

Dibujo: HTML y SVG propios, sin Plotly ni JavaScript. Los toques los recibe un segmented_control transparente puesto
encima, igual que en ui_tablero. Por mar azul y por aire naranja.
"""

from __future__ import annotations

import math
import re
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from sheets_io import (
    COL_BL, COL_DESC, COL_EMPRESA, COL_EMPRESA_EMBARQUE, COL_ETA, COL_FECHA_ALMACEN, COL_FECHA_DECLARACION,
    COL_FECHA_LLEGADA_PUERTO, COL_FECHA_PAGO_REAL, COL_LLEGO, COL_PAIS, COL_VIA,
    MESES_ES, MESES_ES_CORTO, NO_ESPECIFICADO, TTL_CALCULO, VIA_AEREA, VIA_MARITIMA, _norm,
    es_llego_si, hoy_rd, parsear_fecha, unificar_paises,
)
from logica import (
    EMPRESA_SIN_ASIGNAR, ETAPAS_PUERTO, _columna_o_vacia, _en_proceso, canonizar_empresa, clave_bl,
    empresa_de_embarque, es_aereo,
)
from ui_componentes import DIAS_ROJO_PUERTO, _enriquecer_cacheado, lectura_vigente
from ui_encabezado import encabezado_html
import ui_tablero as tb


def _mes_de(valor) -> date | None:
    f = parsear_fecha(valor)
    return date(f.year, f.month, 1) if f else None


def _mas_meses(m: date, n: int) -> date:
    total = m.year * 12 + m.month - 1 + n
    return date(total // 12, total % 12 + 1, 1)


def _rango_meses(desde: date, hasta: date) -> list:
    """Todos los meses entre dos fechas (inclusive): un mes sin llegadas es un 0, no un hueco que la línea salte."""
    meses, m = [], date(desde.year, desde.month, 1)
    while m <= hasta:
        meses.append(m)
        m = _mas_meses(m, 1)
    return meses


def _nombre_mes(m: date) -> str:
    return f"{MESES_ES[m.month]} {m.year}"


# ---------------------------------------------------------------------------
# MERCANCÍA
# ---------------------------------------------------------------------------
# «Aéreos», «Carga Suelta», «General» y «Consolidados» dicen CÓMO viaja la carga, no QUÉ es. Para responder qué se
# trae, esas cuatro se resuelven por la descripción; las demás categorías ya son un tipo de equipo. Gana la primera
# regla que aparece. Lo que no se reconoce va a «Otros», nunca a la familia que más se parezca.
OTROS = "Otros"
_REPUESTO = re.compile(r"\b(rep[a-z]*stos?|partes?|piezas?)\b")
_FAMILIAS = tuple((familia, re.compile(patron)) for familia, patron in (
    ("Lubricantes", r"aceite|lubricante"),
    ("Camiones", r"camion|\bhv607\b"),
    ("Agrícola", r"tractor|agricola|\bbaldan\b"),
    ("Montacargas", r"^montacarga"),
    ("Generadores", r"generador|^planta"),
    ("Elevadores", r"ascensor|elevador"),
    ("Construcción y Minería", r"excavadora|rodillo|niveladora|cargadora|\bgrua"),
    ("Repuestos", r"filtro|rodamiento|silenciador|bomba|bateria|celda|cubo|reflector"
                  r"|^(agco|cnh|bomag|hitachi|cummins|international)$"),
    ("Consolidados", r"consolidado"),
))
_CATEGORIAS_DE_EQUIPO = ("Montacargas", "Construcción y Minería", "Agrícola", "Elevadores", "Generadores")


def _mercancia(categoria, descripcion) -> str:
    texto = _norm(descripcion)
    if _REPUESTO.search(texto):
        return "Repuestos"
    categoria = str(categoria or "").strip()
    if categoria in _CATEGORIAS_DE_EQUIPO:
        return categoria
    return next((familia for familia, patron in _FAMILIAS if patron.search(texto)), OTROS)


# ---------------------------------------------------------------------------
# DATOS BASE
# ---------------------------------------------------------------------------
def _via(via_cruda, categoria) -> str:
    """Vía vacía en la pestaña Aéreos = aérea: 35 de las 47 filas archivadas ahí no la traen y, sin esto, contaban
    como marítimas."""
    via_cruda = str(via_cruda or "").strip()
    return VIA_AEREA if es_aereo(via_cruda) or (not via_cruda and categoria == "Aéreos") else VIA_MARITIMA


def _de_pagos(pagos: pd.DataFrame) -> dict:
    """{BL: (empresa, fecha de pago)}. Con el BL repetido y dos fechas distintas no se sabe cuál es: queda sin fecha."""
    mapa = {}
    if pagos is None or pagos.empty:
        return mapa
    for bl, empresa, pago in zip(*(_columna_o_vacia(pagos, c) for c in (COL_BL, COL_EMPRESA, COL_FECHA_PAGO_REAL))):
        clave = clave_bl(bl)
        if not clave:
            continue
        nuevo = (canonizar_empresa(empresa) or "", parsear_fecha(pago))
        antes = mapa.get(clave)
        mapa[clave] = nuevo if antes is None else (antes[0] or nuevo[0], antes[1] if antes[1] == nuevo[1] else None)
    return mapa


def _empresa(categoria, valor_fila, de_pagos) -> str:
    """La de Tránsito; si la fila no la dice (lo archivado antes de septiembre no la trae), la de su expediente en Pagos."""
    empresa = empresa_de_embarque(categoria, valor_fila)
    return empresa if empresa != EMPRESA_SIN_ASIGNAR else ((de_pagos or ("",))[0] or EMPRESA_SIN_ASIGNAR)


@st.cache_data(ttl=TTL_CALCULO, max_entries=4, show_spinner=False)
def _recibidos(historico: pd.DataFrame, pagos: pd.DataFrame | None = None) -> pd.DataFrame:
    """Un renglón por embarque del histórico con mes de recibido legible.
      total      llegada -> almacén, solo con fecha de almacén REAL (sin ella queda vacío: Fecha_Recibido suele ser
                 igual a la llegada y daba 9 días donde eran 25)
      declarar   llegada -> declaración, solo si hay `total`
      resto      declaración -> almacén, solo si hay `total`
      pago       declaración -> pago del expediente  }  los dos o ninguno: solo si el pago cae entre la declaración y
      retiro     pago -> almacén                     }  la entrada a almacén
      antes_de_pagar  True si salió del puerto sin haberse pagado (Entrega Provisional o crédito)"""
    columnas = ["BL", "Mes", "Empresa", "Pais", "Mercancia", "Via", "total", "declarar", "resto", "pago", "retiro",
                "antes_de_pagar"]
    if historico is None or historico.empty:
        return pd.DataFrame(columns=columnas)
    expedientes = _de_pagos(pagos)
    col = lambda c: _columna_o_vacia(historico, c)   # noqa: E731
    paises = unificar_paises(historico[COL_PAIS]) if COL_PAIS in historico.columns else [NO_ESPECIFICADO] * len(historico)
    filas = []
    for bl, desc, pais, cat, emp, via, rec, *fechas in zip(
            col(COL_BL), col(COL_DESC), paises, col("Categoria_Origen"), col(COL_EMPRESA_EMBARQUE), col(COL_VIA),
            col("Fecha_Recibido"), col(COL_FECHA_LLEGADA_PUERTO), col(COL_FECHA_DECLARACION), col(COL_FECHA_ALMACEN)):
        mes = _mes_de(rec)
        if not mes:
            continue
        llegada, declaracion, almacen = (parsear_fecha(f) for f in fechas)
        expediente = expedientes.get(clave_bl(bl))
        fila = dict.fromkeys(columnas)
        fila.update(BL=str(bl or "").strip(), Mes=mes, Pais=pais or NO_ESPECIFICADO, Empresa=_empresa(cat, emp, expediente),
                    Mercancia=_mercancia(cat, desc), Via=_via(via, cat), antes_de_pagar=False)
        if llegada and declaracion and almacen and llegada <= declaracion <= almacen:
            fila.update(total=(almacen - llegada).days, declarar=(declaracion - llegada).days, resto=(almacen - declaracion).days)
            pago = expediente[1] if expediente else None
            if pago and declaracion <= pago <= almacen:
                fila.update(pago=(pago - declaracion).days, retiro=(almacen - pago).days)
            fila["antes_de_pagar"] = bool(pago and pago > almacen)
        filas.append(fila)
    df = pd.DataFrame(filas, columns=columnas)
    for c in ("total", "declarar", "resto", "pago", "retiro"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df


LLEGADA_CONFIRMADA = "Confirmada"
LLEGADA_PROGRAMADA = "Por llegar"


@st.cache_data(ttl=TTL_CALCULO, max_entries=4, show_spinner=False)
def _llegadas_mensuales(activos: pd.DataFrame, historico: pd.DataFrame, hoy=None, pagos: pd.DataFrame | None = None) -> pd.DataFrame:
    """Un renglón por embarque con el MES en que llegó (o llegará) a puerto/aeropuerto.

    - Histórico: siempre llegada confirmada; mes de Fecha_Llegada_Puerto (o el ETA si esa columna está vacía).
    - Activos con '¿Llegó?' = SI: confirmada, en el mes del ETA (que ya es la llegada real, decisión #4).
    - Activos sin confirmar: «Por llegar», en el mes del ETA. Si el ETA ya pasó sin confirmación, se cuenta en el mes
      en curso: sigue esperándose ahora, no en un mes que ya cerró.
    Sin fecha legible, el embarque no entra (no se inventa un mes). `hoy` solo entra en la llave de la caché."""
    columnas = ["Mes", "Estado", "Via", "Mercancia", "Empresa", "Pais"]
    mes_actual = date(hoy_rd().year, hoy_rd().month, 1)
    expedientes = _de_pagos(pagos)
    filas = []
    for df, col_cat, col_fecha, cerrado in ((historico, "Categoria_Origen", COL_FECHA_LLEGADA_PUERTO, True),
                                            (activos, "Categoria", COL_ETA, False)):
        if df is None or df.empty:
            continue
        col = lambda c, _df=df: _columna_o_vacia(_df, c)   # noqa: E731
        paises = unificar_paises(df[COL_PAIS]) if COL_PAIS in df.columns else [NO_ESPECIFICADO] * len(df)
        for bl, desc, pais, cat, emp, via, fecha, eta, llego in zip(
                col(COL_BL), col(COL_DESC), paises, col(col_cat), col(COL_EMPRESA_EMBARQUE), col(COL_VIA), col(col_fecha),
                col(COL_ETA), col(COL_LLEGO)):
            mes = _mes_de(fecha) or _mes_de(eta)
            if not mes:
                continue
            confirmada = cerrado or es_llego_si(llego)
            filas.append((mes if confirmada else max(mes, mes_actual), LLEGADA_CONFIRMADA if confirmada else LLEGADA_PROGRAMADA,
                          _via(via, cat), _mercancia(cat, desc), _empresa(cat, emp, expedientes.get(clave_bl(bl))),
                          pais or NO_ESPECIFICADO))
    return pd.DataFrame(filas, columns=columnas)


def _en_puerto_ahora(activos: pd.DataFrame, pagos: pd.DataFrame | None) -> pd.DataFrame:
    """Lo que llegó y no ha entrado a almacén, HOY: los mismos embarques de la vista Puerto/Aeropuerto."""
    df = _en_proceso(activos)
    expedientes = _de_pagos(pagos)
    paises = unificar_paises(df[COL_PAIS]) if COL_PAIS in df.columns else [NO_ESPECIFICADO] * len(df)
    return pd.DataFrame([
        (_empresa(cat, emp, expedientes.get(clave_bl(bl))), pais, _mercancia(cat, desc), _via(via, cat), etapa == ETAPAS_PUERTO[0])
        for bl, desc, pais, cat, emp, via, etapa in zip(
            *(_columna_o_vacia(df, c) for c in (COL_BL, COL_DESC)), paises,
            *(_columna_o_vacia(df, c) for c in ("Categoria", COL_EMPRESA_EMBARQUE, COL_VIA, "EtapaActual")))],
        columns=["Empresa", "Pais", "Mercancia", "Via", "sin_declarar"])


# ---------------------------------------------------------------------------
# FILTROS
# ---------------------------------------------------------------------------
TODOS, TODAS = "Todos", "Todas"
DOCE, TRES, TODO = "Últimos 12 meses", "Últimos 3 meses", "Todo"
FILTROS = {"an_f_emp": TODAS, "an_f_per": DOCE, "an_f_pais": TODOS, "an_f_merc": TODAS, "an_f_via": TODAS}
COLUMNA = {"an_f_emp": "Empresa", "an_f_pais": "Pais", "an_f_merc": "Mercancia", "an_f_via": "Via"}
VIAS = {VIA_MARITIMA: "Marítimo", VIA_AEREA: "Aéreo"}


def _periodos(meses, hoy: date) -> dict:
    """{opción: (desde, hasta, cuántos meses tiene el período anterior con el que se compara)}. Abre en los últimos 12
    meses y no en el año, para que el 1 de enero la pantalla no amanezca vacía."""
    actual = date(hoy.year, hoy.month, 1)
    meses = [m for m in meses if m]
    primero = min(meses, default=actual)
    opciones = {DOCE: (_mas_meses(actual, -11), actual, 0), TRES: (_mas_meses(actual, -2), actual, 3)}
    if primero < opciones[DOCE][0] or max(meses, default=actual) > actual:   # un mes futuro (dedazo) solo se ve en «Todo»
        opciones[TODO] = (min(primero, actual), max(meses + [actual]), 0)
    anios = sorted({m.year for m in meses if m <= actual}, reverse=True)
    if len(anios) > 1:
        opciones.update({str(a): (date(a, 1, 1), date(a, 12, 1), 12) for a in anios})
    opciones.update({_nombre_mes(m): (m, m, 1) for m in reversed(_rango_meses(max(primero, _mas_meses(actual, -23)), actual))})
    return opciones


def _filtrar(df: pd.DataFrame, elegidos: dict, sin: tuple = (), entre: tuple | None = None) -> pd.DataFrame:
    """`elegidos`: {clave del filtro: valor, o None}. `sin`: filtros que no se aplican. `entre`: (primer mes, último)."""
    m = pd.Series(True, index=df.index)
    for clave, columna in COLUMNA.items():
        if elegidos.get(clave) is not None and clave not in sin:
            m &= df[columna] == elegidos[clave]
    if entre is not None:
        m &= pd.Series([entre[0] <= mes <= entre[1] for mes in df["Mes"]], index=df.index, dtype=bool)
    return df[m]


def _limpiar_filtros():
    for clave, valor in FILTROS.items():
        st.session_state[clave] = valor


def _fijar_opcion(clave_filtro: str, clave_toque: str):
    """Tocar un país o una mercancía la elige en el filtro de arriba; tocar la elegida la quita."""
    st.session_state[clave_filtro] = st.session_state.get(f"tbtoque_{clave_toque}") or FILTROS[clave_filtro]


def _fijar_mes(meses: list):
    """Lo mismo con un mes de la gráfica."""
    i = st.session_state.get("tbtoque_an_llegadas")
    st.session_state["an_f_per"] = FILTROS["an_f_per"] if i is None or i >= len(meses) else _nombre_mes(meses[i])


# ---------------------------------------------------------------------------
# CÁLCULOS
# ---------------------------------------------------------------------------
def _promedio_n(serie: pd.Series) -> tuple:
    """(promedio, n) de una serie de días."""
    limpio = serie.dropna()
    return (float(limpio.mean()), len(limpio)) if len(limpio) else (None, 0)


MINIMO = 2                 # con un solo embarque no hay promedio que partir
MINIMO_CON_PAGO = 3        # y para partirlo por el pago hacen falta algunos más


def _tramos(df: pd.DataFrame):
    """(tramos, embarques, por_el_pago) o None. tramos: [(hasta dónde, días promedio)]. Se parte por el pago cuando hay
    suficientes con esa fecha; si no, quedan dos tramos con todos los que entraron a almacén."""
    con_pago, cerrados = df[df["pago"].notna()], df[df["total"].notna()]
    for base, columnas, minimo in ((con_pago, (("la declaración", "declarar"), ("el pago", "pago"), ("el almacén", "retiro")), MINIMO_CON_PAGO),
                                   (cerrados, (("la declaración", "declarar"), ("el almacén", "resto")), MINIMO)):
        if len(base) >= minimo and base["total"].sum() > 0:
            return [(hasta, float(base[c].mean())) for hasta, c in columnas], len(base), len(columnas) == 3
    return None


SIN_NOMBRE = (OTROS, NO_ESPECIFICADO, EMPRESA_SIN_ASIGNAR, "VARIOS")


def _reparto(df: pd.DataFrame, columna: str, cuantos: int, elegido=None) -> tuple:
    """([(nombre, embarques)], los demás): los `cuantos` más grandes con nombre propio. El elegido en el filtro sale
    siempre, aunque sea pequeño. Lo que no dice nada (Otros, Sin especificar) va con los demás."""
    serie = df[columna].value_counts()
    nombres = [n for n in serie.index if n not in SIN_NOMBRE][:cuantos]
    if elegido in serie.index and elegido not in nombres:
        nombres = nombres[:cuantos - 1] + [elegido]
    return [(n, int(serie[n])) for n in nombres], int(serie.sum() - sum(serie[n] for n in nombres))


def _colores(nombres: list, base: pd.DataFrame, columna: str, paleta: tuple) -> dict:
    """El color sigue al nombre y no a su puesto: filtrar no repinta lo que queda. Los más grandes de todo el histórico
    tienen el suyo fijo; otro que aparezca toma uno de los que estén libres."""
    fijos = dict(zip([n for n in base[columna].value_counts().index if n not in SIN_NOMBRE], paleta))
    libres = [c for c in paleta if c not in [fijos.get(n) for n in nombres]]
    return {n: fijos.get(n) or libres.pop(0) for n in nombres}


# ---------------------------------------------------------------------------
# DIBUJO
# ---------------------------------------------------------------------------
COLOR_MAR, COLOR_AIRE, TURQUESA_CLARO, DEMAS = tb.AZUL, tb.NARANJA, "#5BB5C0", "#CBD6E2"
PALETA_PAIS = (tb.MARINO, tb.AZUL, TURQUESA_CLARO, tb.TURQUESA, tb.INDIGO)
PALETA_MERCANCIA = (tb.AZUL, TURQUESA_CLARO, tb.TURQUESA, tb.INDIGO)
MESES_ATRAS = 12           # meses cerrados que muestra la gráfica

CSS = f"""<style>
.st-key-an_tablero [data-testid="stMarkdownContainer"] {{ margin-bottom:0 !important; }}
.st-key-an_tablero [data-testid="stHorizontalBlock"] {{ gap:2.4rem; }}
.st-key-an_tablero [data-testid="stColumn"]:nth-child(3) [data-testid="stVerticalBlock"] {{ gap:0; }}
@media (min-width:1241px) {{ .st-key-an_tablero [data-testid="stHorizontalBlock"] {{ flex-wrap:nowrap; }} .st-key-an_tablero [data-testid="stColumn"] {{ min-width:0 !important; }} }}
.an-t {{ text-align:center; font-weight:700; font-size:1.2rem; line-height:1.4; color:{tb.TINTA}; }}
/* Contenedor de puerto a almacén */
.an-co {{ height:40.5rem; box-sizing:border-box; padding:1.3rem 1.1rem 1.4rem; border-radius:8px; color:#fff; display:flex; flex-direction:column; text-align:center;
    background:linear-gradient(180deg,rgba(255,255,255,.12),transparent 40%,rgba(0,0,0,.18)),
    repeating-linear-gradient(90deg,rgba(255,255,255,.10) 0,rgba(255,255,255,.10) 1px,rgba(255,255,255,.03) 1px,rgba(255,255,255,.03) 7px,rgba(0,0,0,.12) 7px,rgba(0,0,0,.12) 8px,transparent 8px,transparent 15px),
    linear-gradient(180deg,#0E4A86,#0A2F57); -webkit-print-color-adjust:exact; print-color-adjust:exact; }}
.an-co > b {{ font-weight:600; font-size:1.06rem; }} .an-co > small {{ font-size:.98rem; line-height:1.45; color:rgba(255,255,255,.84); }}
.an-co .g {{ font-size:5.2rem; font-weight:700; line-height:1.04; letter-spacing:-.03em; }} .an-co .g span {{ font-size:1.3rem; font-weight:400; letter-spacing:0; margin-left:.4rem; }}
.an-ru {{ flex:1; min-height:0; display:flex; flex-direction:column; width:14.4rem; margin:1.2rem auto 0; text-align:left; }}
.an-ru .n {{ flex:none; display:flex; align-items:center; gap:1rem; font-size:1.06rem; height:2.6rem; }}
.an-ru .n i {{ flex:none; width:2.6rem; height:2.6rem; box-sizing:border-box; border-radius:50%; border:1.3px solid rgba(255,255,255,.55); background:rgba(255,255,255,.10); display:flex; align-items:center; justify-content:center; }}
.an-ru .n i::before {{ content:""; width:1.3rem; height:1.3rem; background:#fff; -webkit-mask:var(--ic) center/contain no-repeat; mask:var(--ic) center/contain no-repeat; }}
.an-ru .t {{ flex:var(--d) 1 0; min-height:1.9rem; display:flex; align-items:center; gap:1rem; }}
.an-ru .t u {{ flex:none; align-self:stretch; width:.28rem; margin:.3rem 1.16rem; border-radius:1rem; background:#7FD4DE; }}
.an-ru .t.mayor {{ min-height:7rem; }} .an-ru .t.mayor u {{ width:.6rem; margin:.2rem 1rem; background:#F2C230; }}
.an-ru .t b {{ display:block; font-size:2.6rem; font-weight:700; line-height:1.05; color:#F2C230; }} .an-ru .t small {{ display:block; font-size:.97rem; line-height:1.3; color:rgba(255,255,255,.86); }}
/* Llegadas por mes */
.an-le {{ display:flex; justify-content:center; gap:1.8rem; min-height:1.6rem; margin:.2rem 0 0; font-size:.98rem; color:{tb.GRIS}; }}
.an-le i {{ display:inline-block; width:1.15rem; border-top:3px solid var(--c); vertical-align:middle; margin-right:.5rem; }}
.st-key-tbcv_an_llegadas {{ --h:25rem; padding:0 !important; }}
.an-z {{ position:absolute; left:0; right:0; top:0; height:22rem; }}
.st-key-tbcv_an_llegadas .tb-cv {{ margin-top:0; }} .st-key-tbcv_an_llegadas .tb-cv svg {{ height:22rem; filter:none; }}
.st-key-tbcv_an_llegadas .tb-cv .e {{ top:22.4rem; font-size:1rem; font-weight:400; color:{tb.GRIS}; }} .st-key-tbcv_an_llegadas .tb-cv .on .e {{ font-weight:700; color:{tb.TINTA}; }}
.st-key-tbcv_an_llegadas .tb-cv > span.on {{ background:rgba(28,105,190,.07); border-radius:10px; }}
.st-key-tbcv_an_llegadas .tb-cv .v {{ font-size:1.05rem; }} .st-key-tbcv_an_llegadas .tb-cv .v i {{ background:none !important; color:{tb.TINTA} !important; padding:0 !important; }}
/* De dónde viene */
.st-key-anrep_pais, .st-key-anrep_merc {{ position:relative; gap:0 !important; }}
.st-key-anrep_pais > .st-key-tbtoque_an_pais, .st-key-anrep_merc > .st-key-tbtoque_an_merc {{ position:absolute; left:0; top:0; bottom:0; z-index:3; }}
.an-seg {{ display:flex; gap:4px; height:1.5rem; margin:.8rem 0 .7rem; }} .an-seg i {{ border-radius:5px; min-width:4px; }}
.an-pl {{ display:grid; grid-template-columns:repeat(var(--n),minmax(0,1fr)); text-align:center; color:{tb.TINTA}; }}
.an-pl b {{ display:block; font-size:1.55rem; font-weight:700; line-height:1.2; font-variant-numeric:tabular-nums; }}
.an-pl span {{ font-size:.95rem; line-height:1.3; color:{tb.GRIS}; }} .an-pl i, .an-ll i {{ display:inline-block; width:.68rem; height:.68rem; border-radius:3px; background:var(--c); }} .an-pl i {{ margin-right:.35rem; }}
.an-seg .no, .an-pl .no, .an-ll .no {{ opacity:.35; }} .an-pl .on span, .an-ll .on span {{ font-weight:600; color:{tb.TINTA}; }}
/* Qué traemos */
.an-do {{ position:relative; width:16.4rem; margin:1rem auto 1rem; }} .an-do svg {{ display:block; width:100%; }}
.an-do div {{ position:absolute; inset:0; display:flex; flex-direction:column; align-items:center; justify-content:center; text-align:center; font-size:.97rem; line-height:1.25; color:{tb.GRIS}; }}
.an-do b {{ font-size:2.9rem; font-weight:700; line-height:1.05; letter-spacing:-.02em; color:{tb.TINTA}; }}
.an-ll {{ color:{tb.TINTA}; }} .an-ll > div {{ display:flex; align-items:center; gap:.65rem; height:2.5rem; font-size:1rem; }} .an-ll span {{ flex:1; }} .an-ll b {{ font-weight:600; font-variant-numeric:tabular-nums; }}
.an-pi {{ display:flex; margin-top:1.2rem; padding-top:1.4rem; border-top:1px solid #E2E8F0; text-align:center; font-size:.95rem; line-height:1.3; color:{tb.GRIS}; }} .an-pi div {{ flex:1; }}
.an-pi b {{ display:block; font-size:2.3rem; font-weight:700; line-height:1.15; color:{tb.TINTA}; }} .an-pi .rojo {{ color:{tb.ROJO}; }}
/* Tableta: el contenedor y la mercancía arriba, lado a lado; la gráfica debajo a todo el ancho */
@media (max-width:1240px) and (min-width:641px) {{
  .st-key-an_tablero [data-testid="stHorizontalBlock"] {{ flex-wrap:wrap; }}
  .st-key-an_tablero [data-testid="stColumn"] {{ flex:1 1 calc(50% - 1.2rem) !important; min-width:0 !important; width:auto !important; }}
  .st-key-an_tablero [data-testid="stColumn"]:nth-child(2) {{ order:3; flex:1 1 100% !important; }}
}}
@media (max-width:640px) {{
  .an-co {{ height:36rem; }}
  .st-key-tbcv_an_llegadas {{ --h:18rem; }} .an-z, .st-key-tbcv_an_llegadas .tb-cv svg {{ height:15rem; }} .st-key-tbcv_an_llegadas .tb-cv .e {{ top:15.4rem; }}
  .an-pl {{ grid-template-columns:1fr; text-align:left; }} .an-pl > div {{ display:flex; flex-direction:row-reverse; align-items:center; height:2.75rem; }}
  .an-pl span {{ flex:1; font-size:1rem; color:{tb.TINTA}; }} .an-pl b {{ font-size:1rem; font-weight:600; }} .an-pl i {{ margin-right:.65rem; }}
  .an-ll > div {{ height:2.75rem; }}
}}
</style>"""


def _ventana(meses_con_dato) -> list:
    """Los meses de la gráfica: hasta el mes en curso, máximo `MESES_ATRAS` cerrados. Vacía con menos de dos."""
    actual = date(hoy_rd().year, hoy_rd().month, 1)
    pasados = [m for m in meses_con_dato if m <= actual]
    meses = _rango_meses(max(min(pasados), _mas_meses(actual, -MESES_ATRAS)), actual) if pasados else []
    return meses if len(meses) >= 2 else []


def _figura_llegadas_via_mes(llegadas: pd.DataFrame):
    """(meses, {(vía, estado): [embarques por mes]}) de lo que muestra la gráfica, o None con menos de dos meses."""
    meses = _ventana(llegadas["Mes"]) if not llegadas.empty else []
    if not meses:
        return None
    conteo = llegadas.groupby(["Via", "Estado", "Mes"]).size().to_dict()
    return meses, {(via, estado): [int(conteo.get((via, estado, m), 0)) for m in meses]
                   for via in (VIA_MARITIMA, VIA_AEREA) for estado in (LLEGADA_CONFIRMADA, LLEGADA_PROGRAMADA)}


_ALTO, _BASE, _TOPE = 100, 97, 11        # % del alto del dibujo: el eje abajo, y aire arriba para el número más alto


def _figura_llegadas_mes(llegadas: pd.DataFrame, elegido=None):
    """(leyenda, dibujo, rótulos, meses): lo que llegó cada mes, por mar y por aire, con su número en cada punto. Los
    meses que siguen no se dibujan: solo está registrado lo ya embarcado y la línea parecía decir que las importaciones
    se caían. Lo que falta por llegar en el mes en curso va en el rótulo."""
    base = _figura_llegadas_via_mes(llegadas)
    if base is None:
        return None
    meses, n = base
    mar, aire = n[(VIA_MARITIMA, LLEGADA_CONFIRMADA)], n[(VIA_AEREA, LLEGADA_CONFIRMADA)]
    falta = n[(VIA_MARITIMA, LLEGADA_PROGRAMADA)][-1] + n[(VIA_AEREA, LLEGADA_PROGRAMADA)][-1]
    series = [(v, c, t) for v, c, t in ((mar, COLOR_MAR, "Por mar"), (aire, COLOR_AIRE, "Por aire")) if any(v)] or [(mar, COLOR_MAR, "Por mar")]
    tope, total = max([1] + [x for v, _, _ in series for x in v]), len(meses)
    x = lambda i: (i + .5) / total * 1000                              # noqa: E731
    y = lambda v: _BASE - v / tope * (_BASE - _TOPE)                   # noqa: E731
    trazos, columnas = "", [""] * total
    for k, (valores, color, _) in enumerate(series):
        linea = tb._suave([(x(i), y(v)) for i, v in enumerate(valores)])
        if k == 0:
            trazos += (f'<defs><linearGradient id="anl" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{color}" stop-opacity=".30"/>'
                       f'<stop offset="1" stop-color="{color}" stop-opacity="0"/></linearGradient></defs><path d="{linea}V{_BASE}H{x(0):.1f}Z" fill="url(#anl)"/>')
        trazos += f'<path d="{linea}" fill="none" stroke="{color}" stroke-width="3" stroke-linecap="round" vector-effect="non-scaling-stroke"/>'
        for i, v in enumerate(valores):
            otro = series[1 - k][0][i] if len(series) == 2 else None
            # El número va encima de su punto; si la otra línea pasa justo por ahí, el de abajo va debajo. Iguales: uno solo.
            debajo = otro is not None and v < otro and (otro - v) / tope < .14
            numero = "" if otro == v and k else f'<span class="v" style="top:calc({y(v):.1f}% {"+ .75rem" if debajo else "- 1.75rem"})"><i>{v}</i></span>'
            columnas[i] += f'{numero}<span class="p" style="top:{y(v):.1f}%;--c:{color}"></span>'
    cada = 1 if total <= 7 else 2
    html = "".join(f'<span class="{"on" if i == elegido else ""}" style="left:{i * 100 / total:.3f}%;width:{100 / total:.3f}%">'
                   f'<span class="an-z">{columnas[i]}</span><span class="e{" im" if (total - 1 - i) % cada else ""}">{MESES_ES_CORTO[m.month]}'
                   f'<small>{m.year if i == 0 and m.year != meses[-1].year or (m.month == 1 and i) else ""}</small></span></span>' for i, m in enumerate(meses))
    leyenda = "".join(f'<span><i style="--c:{c}"></i>{t}</span>' for _, c, t in series)
    rotulos = [f"{_nombre_mes(m)}: {mar[i]} por mar y {aire[i]} por aire"
               + (f"; faltan {falta} por llegar" if falta and i == total - 1 else "") for i, m in enumerate(meses)]
    dibujo = (f'<div class="tb-cv"><svg aria-hidden="true" viewBox="0 0 1000 {_ALTO}" preserveAspectRatio="none">{trazos}</svg>{html}</div>')
    return f'<div class="an-le">{leyenda}</div>', dibujo, rotulos, meses


def _html_contenedor(promedio, pie: list, tramos) -> str:
    """El contenedor con los días de puerto a almacén y la ruta: cada tramo es tan largo como su parte del tiempo."""
    ruta = ""
    if tramos:
        paradas = [("Llegada", "barco"), ("Declaración", "aduana"), ("Pago", "dinero"), ("Almacén", "almacen")]
        if len(tramos) == 2:
            del paradas[2]
        total = sum(d for _, d in tramos)
        mayor = max(range(len(tramos)), key=lambda i: tramos[i][1])
        for i, (nombre, icono) in enumerate(paradas):
            ruta += f"<div class=\"n\"><i style='--ic:{tb.mascara(icono)}'></i>{nombre}</div>"
            if i < len(tramos):
                hasta, dias = tramos[i]
                texto = f"<div><b>{dias / total:.0%}</b><small>del tiempo, hasta {hasta}</small></div>" if i == mayor else ""
                ruta += (f'<div class="t{" mayor" if texto else ""}" style="--d:{max(dias / total, .01):.3f}" '
                         f'title="{dias / total:.0%} del tiempo, hasta {hasta}"><u></u>{texto}</div>')
        ruta = f'<div class="an-ru">{ruta}</div>'
    grande = f"{promedio:.0f}<span>{'día' if round(promedio) == 1 else 'días'}</span>" if promedio is not None else "—"
    return f'<div class="an-co"><b>Puerto a almacén</b><div class="g">{grande}</div>' + "".join(f"<small>{escape(t)}</small>" for t in pie) + ruta + "</div>"


def _html_dona(partes: list, centro, rotulo: str) -> str:
    """partes: [(embarques, color, apagada)]. Dibujada con trazos de un círculo de 100 de contorno."""
    total, radio = sum(p[0] for p in partes), 100 / (2 * math.pi)
    hueco, arcos, antes = (.9 if len([p for p in partes if p[0]]) > 1 else 0), "", 0.0
    for n, color, apagada in partes:
        parte = n / total * 100 if total else 0
        if parte:
            arcos += (f'<circle cx="21" cy="21" r="{radio:.4f}" fill="none" stroke="{color}" stroke-width="4.6" stroke-opacity="{.35 if apagada else 1}" '
                      f'stroke-dasharray="{max(parte - hueco, .4):.2f} {100 - max(parte - hueco, .4):.2f}" stroke-dashoffset="{25 - antes - hueco / 2:.2f}"/>')
        antes += parte
    fondo = "" if total else f'<circle cx="21" cy="21" r="{radio:.4f}" fill="none" stroke="#EEF3F9" stroke-width="4.6"/>'
    return (f'<div class="an-do"><svg viewBox="2.4 2.4 37.2 37.2" aria-hidden="true">{fondo}{arcos}</svg><div><b>{centro}</b>{escape(rotulo)}</div></div>')


def _toque(clave: str, filtro: str, partes: list, elegido, total: int):
    """El control transparente que recibe los toques sobre los renglones o columnas de un reparto."""
    nombres = [n for n, _ in partes]
    st.session_state[f"tbtoque_{clave}"] = elegido if elegido in nombres else None   # sigue al filtro de arriba
    st.segmented_control(clave, nombres, key=f"tbtoque_{clave}", label_visibility="collapsed", width="stretch",
                         format_func=lambda n: f"{n}: {dict(partes)[n]} de {total}", on_change=_fijar_opcion, args=(filtro, clave))


def _estado(nombre, elegido) -> str:
    return "" if elegido is None else "on" if nombre == elegido else "no"


# ---------------------------------------------------------------------------
# PANEL
# ---------------------------------------------------------------------------
def _filtros(base: pd.DataFrame, hoy: date) -> tuple:
    """Dibuja la barra y devuelve (elegidos, período, comparación). Cada filtro ofrece solo lo que existe con los
    anteriores ya puestos; si al cambiar uno el siguiente deja de existir, ese vuelve a «Todos» (DECISIONS #76)."""
    estado = st.session_state
    elegidos, opciones, resto = {}, {}, base
    periodos = _periodos(base["Mes"], hoy)
    for clave in FILTROS:
        if clave == "an_f_per":
            opciones[clave] = list(periodos)
        else:
            valores = resto[COLUMNA[clave]].unique()
            opciones[clave] = [FILTROS[clave]] + ([v for v in VIAS if v in valores] if clave == "an_f_via" else sorted(valores))
        if estado.get(clave) not in opciones[clave]:
            estado[clave] = FILTROS[clave]
        if clave == "an_f_per":
            resto = _filtrar(resto, {}, entre=periodos[estado[clave]][:2])
        elif estado[clave] != FILTROS[clave]:
            elegidos[clave] = estado[clave]
            resto = _filtrar(resto, elegidos)
    with st.container(key="tbflt_an", horizontal=True):
        st.selectbox("Empresa", opciones["an_f_emp"], key="an_f_emp")
        st.selectbox("Recibidos en", opciones["an_f_per"], key="an_f_per")
        st.selectbox("País de origen", opciones["an_f_pais"], key="an_f_pais")
        st.selectbox("Mercancía", opciones["an_f_merc"], key="an_f_merc")
        st.selectbox("Vía", opciones["an_f_via"], key="an_f_via", format_func=lambda v: VIAS.get(v, v))
        st.button("Limpiar", key="an_limpiar_todo", on_click=_limpiar_filtros)
        tb.pie_filtros(FILTROS)
    desde, hasta, atras = periodos[estado["an_f_per"]]
    anterior = (_mas_meses(desde, -atras), _mas_meses(desde, -1)) if atras else None
    return elegidos, (desde, hasta), anterior


def _emb(n: int) -> str:
    return f"{n} embarque{'' if n == 1 else 's'}"


@st.fragment
def panel_analitica(datos: dict):
    hoy = hoy_rd()
    st.markdown(encabezado_html("Analítica de Importaciones", "transito", hoy.year), unsafe_allow_html=True)
    st.markdown(CSS, unsafe_allow_html=True)

    datos = lectura_vigente(datos)
    activos, historico, pagos = datos.get("activos"), datos.get("historico"), datos.get("pagos")
    base = _recibidos(historico, pagos)
    if base.empty:
        st.info("Todavía no hay embarques recibidos para armar la analítica.")
        return

    elegidos, periodo, anterior = _filtros(base, hoy)
    recibidos = _filtrar(base, elegidos, entre=periodo)
    en_puerto = len(_filtrar(_en_puerto_ahora(_enriquecer_cacheado(activos, hoy), pagos), elegidos))
    with st.container(key="an_tablero"):
        izquierda, centro, derecha = st.columns([30, 84, 30])
        with izquierda:
            cerrados = _puerto_a_almacen(base, recibidos, elegidos, anterior)
        with centro:
            _llegadas_y_origen(base, _filtrar(_llegadas_mensuales(activos, historico, hoy, pagos), elegidos), elegidos, periodo)
        with derecha:
            _que_traemos(base, elegidos, periodo, en_puerto, recibidos)

    corte, sin_almacen = _tramos(recibidos), len(recibidos) - cerrados
    notas = [f"Días en puerto: promedio de {_emb(cerrados)} con las fechas completas"
             + (f"; {sin_almacen} sin ellas no entra{'' if sin_almacen == 1 else 'n'}." if sin_almacen else ".")] if cerrados else []
    if corte and corte[2]:
        notas.append(f"El reparto del tiempo sale de {corte[1]} con fecha de pago.")
    with st.container(key="tbpie_an"):
        st.caption(" ".join(notas) or "Sin embarques con las fechas completas en este período.")


def _puerto_a_almacen(base, recibidos, elegidos, anterior) -> int:
    """Columna izquierda. Devuelve de cuántos embarques sale el promedio."""
    promedio, n = _promedio_n(recibidos["total"])
    por_via = [(_promedio_n(recibidos.loc[recibidos["Via"] == v, "total"])[0], t) for v, t in ((VIA_MARITIMA, "por mar"), (VIA_AEREA, "por aire"))]
    pie = [", ".join(f"{d:.0f} {t}" for d, t in por_via if d is not None) or "sin entradas a almacén"]
    antes = _promedio_n(_filtrar(base, elegidos, entre=anterior)["total"])[0] if anterior else None
    if antes is not None and promedio is not None:
        cuando = (f"en {MESES_ES[anterior[0].month].lower()}" if anterior[0] == anterior[1] else f"en {anterior[0].year}"
                  if anterior[0].month == 1 and anterior[1].month == 12 else "en los tres meses anteriores")
        pie.append(f"{antes:.0f} {cuando}")
    corte = _tramos(recibidos)
    st.markdown(_html_contenedor(promedio, pie, corte[0] if corte else None), unsafe_allow_html=True)
    return n


def _llegadas_y_origen(base, llegadas, elegidos, periodo):
    """Columna del centro."""
    dibujo = _figura_llegadas_mes(llegadas)
    if dibujo is None:
        st.markdown('<div class="an-t">Llegadas por mes</div><div class="tb-vacio">Hacen falta al menos dos meses con llegadas para dibujar la gráfica.</div>',
                    unsafe_allow_html=True)
    else:
        elegido = dibujo[3].index(periodo[0]) if periodo[0] == periodo[1] and periodo[0] in dibujo[3] else None
        leyenda, html, rotulos, meses = _figura_llegadas_mes(llegadas, elegido) if elegido is not None else dibujo
        st.markdown(f'<div class="an-t">Llegadas por mes</div>{leyenda}', unsafe_allow_html=True)
        st.session_state["tbtoque_an_llegadas"] = elegido   # la gráfica sigue al filtro de arriba
        tb.curva("an_llegadas", "", html, list(range(len(rotulos))), rotulos.__getitem__, _fijar_mes, (meses,))

    df, pais = _filtrar(base, elegidos, sin=("an_f_pais",), entre=periodo), elegidos.get("an_f_pais")
    partes, demas = _reparto(df, "Pais", len(PALETA_PAIS), pais)
    if not partes and not demas:
        st.markdown('<div class="an-t">De dónde viene</div><div class="tb-vacio">Sin embarques con estos filtros</div>', unsafe_allow_html=True)
        return
    colores = _colores([n for n, _ in partes], base, "Pais", PALETA_PAIS)
    todas = partes + ([("Otros", demas)] if demas else [])
    color = lambda n: colores.get(n, DEMAS)   # noqa: E731
    st.markdown('<div class="an-t">De dónde viene</div><div class="an-seg">' + "".join(
        f'<i class="{_estado(n, pais)}" style="flex:{v} 1 0;background:{color(n)}"></i>' for n, v in todas) + "</div>", unsafe_allow_html=True)
    with st.container(key="anrep_pais"):
        st.markdown(f'<div class="an-pl" style="--n:{len(todas)}">' + "".join(
            f'<div class="{_estado(n, pais)}"><b>{v / len(df):.0%}</b><span><i style="--c:{color(n)}"></i>{escape(n)}</span></div>' for n, v in todas)
            + f"</div><style>.st-key-anrep_pais > .st-key-tbtoque_an_pais{{width:{100 * len(partes) / len(todas):.2f}% !important}}"
            f"@media (max-width:640px){{.st-key-anrep_pais > .st-key-tbtoque_an_pais{{width:100% !important;bottom:auto;height:{2.75 * len(partes):.2f}rem}}"
            ".st-key-anrep_pais > .st-key-tbtoque_an_pais .stButtonGroup > div{flex-direction:column}}</style>", unsafe_allow_html=True)
        if partes:
            _toque("an_pais", "an_f_pais", partes, pais, len(df))


def _que_traemos(base, elegidos, periodo, en_puerto: int, recibidos):
    """Columna derecha."""
    df, merc = _filtrar(base, elegidos, sin=("an_f_merc",), entre=periodo), elegidos.get("an_f_merc")
    partes, demas = _reparto(df, "Mercancia", len(PALETA_MERCANCIA), merc)
    colores = _colores([n for n, _ in partes], base, "Mercancia", PALETA_MERCANCIA)
    dona = [(v, colores[n], _estado(n, merc) == "no") for n, v in partes] + [(demas, DEMAS, merc is not None)]
    st.markdown('<div class="an-t">Qué traemos</div>' + _html_dona(dona, len(recibidos), "recibido" if len(recibidos) == 1 else "recibidos"),
                unsafe_allow_html=True)
    renglon = lambda n, v, c, e: (f'<div class="{e}"><i style="--c:{c}"></i><span>{escape(n)}</span><b>{v / len(df):.0%}</b></div>')   # noqa: E731
    if partes:
        with st.container(key="anrep_merc"):
            st.markdown('<div class="an-ll">' + "".join(renglon(n, v, colores[n], _estado(n, merc)) for n, v in partes)
                        + "</div><style>.st-key-anrep_merc > .st-key-tbtoque_an_merc{width:100% !important}"
                        ".st-key-anrep_merc > .st-key-tbtoque_an_merc .stButtonGroup > div{flex-direction:column}</style>", unsafe_allow_html=True)
            _toque("an_merc", "an_f_merc", partes, merc, len(df))
    cerrados = int(recibidos["total"].notna().sum())
    largos = f"{int((recibidos['total'] >= DIAS_ROJO_PUERTO).sum()) / cerrados:.0%}" if cerrados else "—"
    st.markdown((f'<div class="an-ll">{renglon("Todo lo demás", demas, DEMAS, _estado("", merc))}</div>' if demas else "")
                + f'<div class="an-pi"><div><b>{en_puerto}</b>en puerto ahora</div><div><b class="rojo">{largos}</b>{DIAS_ROJO_PUERTO} días o más</div></div>',
                unsafe_allow_html=True)
