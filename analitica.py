"""
analitica.py — Analítica de importaciones para Antillana Comercial (v7.2).

Panel de negocio, no operativo: cuánto tarda una carga desde que sale del origen hasta que entra a almacén, por país, y
cómo va cada empresa del Grupo. Sin escrituras: todo aquí es de solo lectura.

Todo habla de los RECIBIDOS del período elegido. Excepciones: «en puerto ahora» (foto de hoy) y la curva de cada empresa,
que siempre muestra los últimos meses. La gráfica por país es solo marítima.

- Los días son PROMEDIO, solo con fecha de almacén real (DECISIONS #12). El viaje sale de los que traen fecha de salida,
  que son menos: por eso cada país dice de cuántos embarques sale su cifra.
- De Pagos sale una sola cosa: la FECHA en que se pagó el expediente. Ningún monto (DECISIONS #81).
- Cinco filtros mandan sobre todo el panel. Tocar un país o una empresa fija el mismo filtro de arriba; cada dibujo se
  arma sin su propio filtro, para que se pueda elegir otro.

Dibujo: HTML y SVG propios, sin Plotly ni JavaScript. Los toques los recibe un segmented_control transparente puesto
encima, igual que en ui_tablero.
"""

from __future__ import annotations

import re
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from sheets_io import (
    COL_BL, COL_DESC, COL_EMPRESA, COL_EMPRESA_EMBARQUE, COL_FECHA_ALMACEN, COL_FECHA_DECLARACION,
    COL_FECHA_LLEGADA_PUERTO, COL_FECHA_PAGO_REAL, COL_FECHA_SALIDA, COL_PAIS, COL_VIA,
    EMPRESA_ANTILLANA, EMPRESA_MOTOR_IBERICO, EMPRESA_TECNICARIBE, MESES_ES, MESES_ES_CORTO, NO_ESPECIFICADO, TTL_CALCULO, VIA_AEREA, VIA_MARITIMA, _norm,
    hoy_rd, parsear_fecha, unificar_paises,
)
from logica import (
    EMPRESA_SIN_ASIGNAR, ETAPAS_PUERTO, _columna_o_vacia, _en_proceso, canonizar_empresa, clave_bl,
    empresa_de_embarque, es_aereo,
)
from ui_componentes import DIAS_ROJO_PUERTO, _enriquecer_cacheado, lectura_vigente
from ui_encabezado import _uri, encabezado_html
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
      viaje      salida -> llegada (muchas filas no traen la salida)
      total      llegada -> almacén, solo con fecha de almacén REAL (sin ella queda vacío: Fecha_Recibido suele ser
                 igual a la llegada y daba 9 días donde eran 25)
      declarar   llegada -> declaración, solo si hay `total`
      resto      declaración -> almacén, solo si hay `total`
      pago       declaración -> pago del expediente  }  los dos o ninguno: solo si el pago cae entre la declaración y
      retiro     pago -> almacén                     }  la entrada a almacén
      antes_de_pagar  True si salió del puerto sin haberse pagado (Entrega Provisional o crédito)"""
    columnas = ["BL", "Mes", "Empresa", "Pais", "Mercancia", "Via", "viaje", "total", "declarar", "resto", "pago", "retiro",
                "antes_de_pagar"]
    if historico is None or historico.empty:
        return pd.DataFrame(columns=columnas)
    expedientes = _de_pagos(pagos)
    col = lambda c: _columna_o_vacia(historico, c)   # noqa: E731
    paises = unificar_paises(historico[COL_PAIS]) if COL_PAIS in historico.columns else [NO_ESPECIFICADO] * len(historico)
    filas = []
    for bl, desc, pais, cat, emp, via, rec, *fechas in zip(
            col(COL_BL), col(COL_DESC), paises, col("Categoria_Origen"), col(COL_EMPRESA_EMBARQUE), col(COL_VIA),
            col("Fecha_Recibido"), col(COL_FECHA_SALIDA), col(COL_FECHA_LLEGADA_PUERTO), col(COL_FECHA_DECLARACION), col(COL_FECHA_ALMACEN)):
        mes = _mes_de(rec)
        if not mes:
            continue
        salida, llegada, declaracion, almacen = (parsear_fecha(f) for f in fechas)
        expediente = expedientes.get(clave_bl(bl))
        fila = dict.fromkeys(columnas)
        fila.update(BL=str(bl or "").strip(), Mes=mes, Pais=pais or NO_ESPECIFICADO, Empresa=_empresa(cat, emp, expediente),
                    Mercancia=_mercancia(cat, desc), Via=_via(via, cat), antes_de_pagar=False)
        if salida and llegada and salida <= llegada:
            fila["viaje"] = (llegada - salida).days
        if llegada and declaracion and almacen and llegada <= declaracion <= almacen:
            fila.update(total=(almacen - llegada).days, declarar=(declaracion - llegada).days, resto=(almacen - declaracion).days)
            pago = expediente[1] if expediente else None
            if pago and declaracion <= pago <= almacen:
                fila.update(pago=(pago - declaracion).days, retiro=(almacen - pago).days)
            fila["antes_de_pagar"] = bool(pago and pago > almacen)
        filas.append(fila)
    df = pd.DataFrame(filas, columns=columnas)
    for c in ("viaje", "total", "declarar", "resto", "pago", "retiro"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df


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
    """Tocar un país o una empresa la elige en el filtro de arriba; tocar la elegida la quita."""
    st.session_state[clave_filtro] = st.session_state.get(f"tbtoque_{clave_toque}") or FILTROS[clave_filtro]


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


SIN_NOMBRE = (OTROS, NO_ESPECIFICADO, "VARIOS")
MAX_PAISES = 8


def _viajes(df: pd.DataFrame) -> list:
    """[(país, días de viaje, días en puerto, embarques con salida, embarques con almacén)], solo marítimos, del más
    largo al más corto. Hacen falta al menos `MINIMO` embarques en cada tramo: uno solo no es un promedio."""
    mar = df[(df["Via"] == VIA_MARITIMA) & ~df["Pais"].isin(SIN_NOMBRE)]
    filas = []
    for pais, g in mar.groupby("Pais"):
        (viaje, nv), (puerto, np) = _promedio_n(g["viaje"]), _promedio_n(g["total"])
        if min(nv, np) >= MINIMO:
            filas.append((pais, viaje, puerto, nv, np))
    return sorted(filas, key=lambda f: (-(f[1] + f[2]), f[0]))[:MAX_PAISES]


# ---------------------------------------------------------------------------
# DIBUJO
# ---------------------------------------------------------------------------
AMARILLO, TURQUESA_CLARO = "#F2C230", "#5BB5C0"
MESES_ATRAS = 12           # meses cerrados que muestra la curva de cada empresa
ALTO_FILA, ALTO_ABIERTA = 4.75, 10.25     # rem; el control de los toques usa las mismas medidas
EMPRESAS = ((EMPRESA_ANTILLANA, "#D5202E", "emblema_antillana.png"), (EMPRESA_TECNICARIBE, "#E8781E", "login_tecnicaribe.png"),
            (EMPRESA_MOTOR_IBERICO, "#2B2F6B", "motor_iberico.png"))

CSS = f"""<style>
.an-nu {{ display:flex; max-width:74rem; margin:.7rem auto 0; text-align:center; color:{tb.GRIS}; line-height:1.35; }}
.an-nu div {{ flex:1 1 0; }} .an-nu b {{ display:block; font-size:2.7rem; font-weight:700; line-height:1.15; letter-spacing:-.02em; color:{tb.TINTA}; }}
.an-nu small {{ display:block; font-size:.9rem; color:{tb.AZUL_TEXTO}; }}
.an-t {{ text-align:center; font-weight:700; font-size:1.25rem; line-height:1.4; color:{tb.TINTA}; margin-top:1.1rem; }}
.an-le {{ display:flex; flex-wrap:wrap; justify-content:center; gap:.1rem 1.8rem; color:{tb.GRIS}; }}
.an-le i {{ display:inline-block; width:1.5rem; height:.6rem; border-radius:1rem; background:var(--c); margin-right:.5rem; }}
.st-key-an_paises {{ margin-top:.4rem; }}
.st-key-an_paises, .st-key-an_empresas {{ position:relative; gap:0 !important; }}
.st-key-an_paises [data-testid="stMarkdownContainer"], .st-key-an_empresas [data-testid="stMarkdownContainer"] {{ margin-bottom:0 !important; }}
.st-key-an_paises > .st-key-tbtoque_an_pais, .st-key-an_empresas > .st-key-tbtoque_an_emp {{ position:absolute; left:0; right:0; top:0; bottom:0; width:100% !important; z-index:3; }}
.st-key-an_paises > .st-key-tbtoque_an_pais .stButtonGroup > div {{ flex-direction:column; }}
.st-key-an_empresas > .st-key-tbtoque_an_emp .stButtonGroup > div {{ gap:1.5rem !important; }}
/* Viaje por país */
.an-f {{ height:{ALTO_FILA}rem; box-sizing:border-box; padding:0 1rem; border-radius:14px; color:{tb.TINTA}; }}
.an-f.on {{ height:{ALTO_ABIERTA}rem; background:#F3F8FE; }} .an-f.no {{ opacity:.35; }}
.an-f .l {{ display:grid; grid-template-columns:11rem minmax(0,1fr); gap:1.6rem; align-items:center; height:{ALTO_FILA}rem; }}
.an-f .n {{ text-align:right; font-size:1.2rem; font-weight:600; line-height:1.25; }} .an-f .n small {{ display:block; font-size:.875rem; font-weight:400; color:{tb.GRIS}; }}
.an-v {{ display:flex; align-items:center; --a:calc(100% - 11.2rem); }}
.an-v u {{ position:relative; flex:none; height:.62rem; border-radius:1rem; text-decoration:none; }} .an-v u b {{ position:absolute; left:0; right:0; bottom:.75rem; text-align:center; font-size:1.1rem; line-height:1; }}
.an-v u.v {{ background:linear-gradient(90deg,#9CC8EE,{tb.AZUL}); }} .an-v u.p {{ background:{AMARILLO}; }} .an-v u.p b {{ color:#7A5A00; }}
.an-v i {{ flex:none; width:2.3rem; height:2.3rem; margin:0 .2rem; box-sizing:border-box; border-radius:50%; border:2px solid {tb.AZUL}; background:#fff; display:flex; align-items:center; justify-content:center; }}
.an-v i::before {{ content:""; width:1.2rem; height:1.2rem; background:{tb.AZUL}; -webkit-mask:var(--ic) center/contain no-repeat; mask:var(--ic) center/contain no-repeat; }}
.an-v i.fin {{ background:{tb.MARINO}; border-color:{tb.MARINO}; }} .an-v i.fin::before {{ background:#fff; }}
.an-v > span {{ flex:none; margin-left:.4rem; font-size:1.3rem; font-weight:700; white-space:nowrap; }}
.an-d {{ margin:.2rem auto 0; max-width:70rem; padding:0 1rem; }} .an-d > div {{ display:flex; gap:3px; }}
.an-d i {{ height:1.5rem; border-radius:5px; background:var(--c); min-width:4px; }}
.an-d p {{ display:flex; flex-wrap:wrap; justify-content:center; gap:0 1.6rem; margin:.5rem 0 0 !important; font-size:1rem !important; color:{tb.GRIS}; }}
.an-d p i {{ display:inline-block; width:.75rem; height:.75rem; border-radius:3px; margin-right:.4rem; }} .an-d p b {{ color:{tb.TINTA}; }}
/* Empresas */
.an-es {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:1.5rem; margin-top:1rem; }}
.an-e {{ height:21rem; box-sizing:border-box; border-top:5px solid var(--c); border-radius:16px; box-shadow:0 0 0 1px #E6ECF2,0 18px 40px -26px rgba(12,63,114,.45); padding:1rem 1.3rem 0; color:{tb.TINTA}; }}
.an-e.no {{ opacity:.45; }} .an-e.on {{ box-shadow:0 0 0 2px #fff,0 0 0 4px {tb.BORDE_PUESTO}; }}
.an-e .m {{ height:3.2rem; display:flex; align-items:center; justify-content:center; gap:.7rem; font-weight:700; letter-spacing:.1em; font-size:.95rem; text-transform:uppercase; }}
.an-e .m img {{ max-height:2.2rem; max-width:12.5rem; }} .an-e .m img.em {{ max-height:2.9rem; }}
.an-e .c {{ display:flex; margin-top:.7rem; text-align:center; font-size:.92rem; line-height:1.3; color:{tb.GRIS}; }} .an-e .c div {{ flex:1; }}
.an-e .c b {{ display:block; font-size:1.8rem; line-height:1.2; color:{tb.TINTA}; }}
.an-e .tb-cv {{ margin-top:1.1rem; height:9rem; }} .an-e .tb-cv svg {{ height:7rem; filter:none; }}
.an-e .z {{ position:absolute; left:0; right:0; top:0; height:7rem; }}
.an-e .tb-cv .v {{ font-size:.98rem; }} .an-e .tb-cv .v i {{ background:none; padding:0; }} .an-e .tb-cv .on .v i {{ color:{tb.TINTA}; }}
.an-e .tb-cv .e {{ top:7.4rem; font-weight:400; color:{tb.GRIS}; }} .an-e .tb-cv .on .e {{ font-weight:700; color:{tb.TINTA}; }}
.an-e .tb-cv > span.on {{ background:rgba(28,105,190,.08); border-radius:8px; }}
.an-e .sin {{ text-align:center; color:{tb.GRIS}; padding-top:3rem; }}
@media (max-width:1100px) {{ .an-e .im {{ visibility:hidden; }} }}
@media (max-width:780px) {{
  .an-nu {{ flex-wrap:wrap; gap:.8rem 0; }} .an-nu div {{ flex:1 1 50%; }} .an-nu b {{ font-size:2.2rem; }}
  .an-f {{ height:6.5rem; padding:0 .3rem; }} .an-f.on {{ height:13.5rem; }}
  .an-f .l {{ grid-template-columns:minmax(0,1fr); gap:0; align-content:center; height:6.5rem; }}
  .an-f .n {{ text-align:left; font-size:1.06rem; margin-bottom:1.35rem; }} .an-f .n small {{ display:inline; margin-left:.5rem; }}
  .an-v {{ --a:calc(100% - 8.8rem); }} .an-v i {{ width:1.7rem; height:1.7rem; margin:0 .12rem; }} .an-v i::before {{ width:.95rem; height:.95rem; }}
  .an-v u b {{ font-size:1rem; }} .an-v > span {{ font-size:1.06rem; margin-left:.25rem; }} .an-d {{ padding:0 .3rem; }}
  .an-es {{ grid-template-columns:minmax(0,1fr); gap:1.2rem; }}
  .st-key-an_empresas > .st-key-tbtoque_an_emp .stButtonGroup > div {{ flex-direction:column; gap:1.2rem !important; }}
}}
</style>"""


def _ventana(meses_con_dato) -> list:
    """Los meses de la gráfica: hasta el mes en curso, máximo `MESES_ATRAS` cerrados. Vacía con menos de dos."""
    actual = date(hoy_rd().year, hoy_rd().month, 1)
    pasados = [m for m in meses_con_dato if m <= actual]
    meses = _rango_meses(max(min(pasados), _mas_meses(actual, -MESES_ATRAS)), actual) if pasados else []
    return meses if len(meses) >= 2 else []


def _html_viajes(filas: list, elegido, tramos) -> str:
    """Un renglón por país. Con uno elegido, debajo del suyo se abre en qué se va el tiempo en puerto."""
    tope = max(f[1] + f[2] for f in filas)
    html = ""
    for pais, viaje, puerto, nv, np in filas:
        # el total es la suma de lo que se lee, no un tercer redondeo
        v, d = round(viaje), round(puerto)
        n = f"{nv} emb." if nv == np else f"{min(nv, np)} a {max(nv, np)} emb."
        abierto = ""
        if pais == elegido and tramos:
            colores = {"la declaración": ("Declarar", TURQUESA_CLARO), "el pago": ("Hasta el pago", AMARILLO),
                       "el almacén": ("Retirar" if len(tramos) == 3 else "Hasta el almacén", tb.MARINO)}
            total = sum(x for _, x in tramos)
            partes = [(*colores[hasta], x / total) for hasta, x in tramos]
            abierto = ('<div class="an-d"><div>' + "".join(f'<i style="--c:{c};flex:{x:.4f} 1 0"></i>' for _, c, x in partes) + "</div><p>"
                       + "".join(f'<span><i style="--c:{c}"></i>{t} <b>{x:.0%}</b></span>' for t, c, x in partes) + "</p></div>")
        html += (f'<div class="an-f {_estado(pais, elegido)}"><div class="l"><div class="n">{escape(pais)}<small>{n}</small></div><div class="an-v">'
                 f'<u class="v" style="width:calc(var(--a) * {viaje / (tope or 1):.4f})"><b>{v}</b></u><i style=\'--ic:{tb.mascara("barco")}\'></i>'
                 f'<u class="p" style="width:calc(var(--a) * {puerto / (tope or 1):.4f})"><b>{d}</b></u><i class="fin" style=\'--ic:{tb.mascara("almacen")}\'></i>'
                 f"<span>{v + d} días</span></div></div>{abierto}</div>")
    return html


def _html_curva_empresa(meses: list, valores: list, color: str, ident: str, elegido) -> str:
    n, tope = len(meses), max(valores + [1])
    x = lambda i: (i + .5) / n * 1000                 # noqa: E731
    y = lambda v: 97 - v / tope * 72                  # noqa: E731  (% del alto; arriba queda aire para el número)
    linea = tb._suave([(x(i), y(v)) for i, v in enumerate(valores)])
    svg = (f'<defs><linearGradient id="{ident}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{color}" stop-opacity=".30"/><stop offset="1" '
           f'stop-color="{color}" stop-opacity="0"/></linearGradient></defs><path d="{linea}V97H{x(0):.1f}Z" fill="url(#{ident})"/><path d="{linea}" '
           f'fill="none" stroke="{color}" stroke-width="2.6" stroke-linecap="round" vector-effect="non-scaling-stroke"/>')
    puntos = "".join(
        f'<span class="{"on" if m == elegido else ""}" style="left:{i * 100 / n:.3f}%;width:{100 / n:.3f}%"><span class="z">'
        f'<span class="v" style="top:calc({y(v):.1f}% - 1.65rem)"><i>{v}</i></span><span class="p" style="top:{y(v):.1f}%;--c:{color}"></span></span>'
        f'<span class="e{" im" if n > 7 and (n - 1 - i) % 2 else ""}">{MESES_ES_CORTO[m.month]}</span></span>' for i, (m, v) in enumerate(zip(meses, valores)))
    return f'<div class="tb-cv"><svg aria-hidden="true" viewBox="0 0 1000 100" preserveAspectRatio="none">{svg}</svg>{puntos}</div>'


def _html_empresas(df: pd.DataFrame, todos: pd.DataFrame, elegida, del_mes) -> str:
    """Una ficha por empresa. `df`: recibidos del período; `todos`: los mismos filtros sin el período, para la curva."""
    meses, html = _ventana(todos["Mes"]) if not todos.empty else [], ""
    for k, (nombre, color, logo) in enumerate(EMPRESAS):
        suyos, uri = df[df["Empresa"] == nombre], _uri(logo)
        marca = f'<img src="{uri}" alt="{nombre}" class="{"em" if k == 0 else ""}">' if uri else ""
        marca += nombre if k == 0 or not uri else ""     # el emblema de Antillana no trae el nombre
        promedio, n = _promedio_n(suyos["total"])
        cifras = ((len(suyos), "recibido" if len(suyos) == 1 else "recibidos"), (f"{promedio:.0f}" if n else "—", "días en puerto"),
                  (_largos(suyos), f"{DIAS_ROJO_PUERTO} días o más"))
        conteo = todos.loc[todos["Empresa"] == nombre, "Mes"].value_counts()
        valores = [int(conteo.get(m, 0)) for m in meses]
        curva = (_html_curva_empresa(meses, valores, color, f"ane{k}", del_mes) if any(valores)
                 else '<div class="sin">Sin embarques con estos filtros</div>')
        html += (f'<div class="an-e {_estado(nombre, elegida)}" style="--c:{color}"><div class="m">{marca}</div><div class="c">'
                 + "".join(f"<div><b>{a}</b>{b}</div>" for a, b in cifras) + f"</div>{curva}</div>")
    return f'<div class="an-es">{html}</div>'


def _toque(clave: str, filtro: str, nombres: list, elegido, rotulo):
    """El control transparente que recibe los toques sobre los renglones o las fichas."""
    st.session_state[f"tbtoque_{clave}"] = elegido if elegido in nombres else None   # sigue al filtro de arriba
    st.segmented_control(clave, nombres, key=f"tbtoque_{clave}", label_visibility="collapsed", width="stretch",
                         format_func=rotulo, on_change=_fijar_opcion, args=(filtro, clave))


def _estado(nombre, elegido) -> str:
    return "" if elegido is None else "on" if nombre == elegido else "no"


def _largos(df: pd.DataFrame) -> str:
    dias = df["total"].dropna()
    return f"{(dias >= DIAS_ROJO_PUERTO).mean():.0%}" if len(dias) else "—"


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

    # ---------------- CIFRAS ----------------
    promedio, cerrados = _promedio_n(recibidos["total"])
    antes = _promedio_n(_filtrar(base, elegidos, entre=anterior)["total"])[0] if anterior else None
    compara = ""
    if antes is not None and promedio is not None:
        cuando = (f"en {MESES_ES[anterior[0].month].lower()}" if anterior[0] == anterior[1] else f"en {anterior[0].year}"
                  if anterior[0].month == 1 and anterior[1].month == 12 else "en los tres meses anteriores")
        compara = f"<small>{antes:.0f} {cuando}</small>"
    dias = f"{promedio:.0f} {'día' if round(promedio) == 1 else 'días'}" if promedio is not None else "—"
    st.markdown(f'<div class="an-nu"><div><b>{len(recibidos)}</b>recibido{"" if len(recibidos) == 1 else "s"}</div>'
                f"<div><b>{dias}</b>de puerto a almacén{compara}</div><div><b>{_largos(recibidos)}</b>{DIAS_ROJO_PUERTO} días o más en puerto</div>"
                f"<div><b>{en_puerto}</b>en puerto ahora</div></div>", unsafe_allow_html=True)

    # ---------------- VIAJE POR PAÍS ----------------
    por_pais, pais = _filtrar(base, elegidos, sin=("an_f_pais",), entre=periodo), elegidos.get("an_f_pais")
    filas = _viajes(por_pais)
    elegido = pais if pais in [f[0] for f in filas] else None
    corte = _tramos(por_pais[(por_pais["Pais"] == elegido) & (por_pais["Via"] == VIA_MARITIMA)]) if elegido else None
    st.markdown('<div class="an-t">Cuánto tarda una carga, del origen a nuestro almacén</div><div class="an-le"><span>Por mar, promedio en días</span>'
                f'<span><i style="--c:{tb.AZUL}"></i>Viaje</span><span><i style="--c:{AMARILLO}"></i>En puerto</span></div>', unsafe_allow_html=True)
    if filas:
        nombres = [f[0] for f in filas]
        abierta = nombres.index(elegido) + 1 if corte else 0
        alto = lambda fila, abre: (f".st-key-tbtoque_an_pais div[data-testid=stButtonGroup] button[aria-checked]{{flex:0 0 {fila}rem !important;height:{fila}rem !important}}"   # noqa: E731
                                   + (f".st-key-tbtoque_an_pais div[data-testid=stButtonGroup] button[aria-checked]:nth-of-type({abierta})"
                                      f"{{flex-basis:{abre}rem !important;height:{abre}rem !important}}" if abierta else ".an-f.on{height:auto}"))
        with st.container(key="an_paises"):
            st.markdown(_html_viajes(filas, elegido, corte[0] if corte else None)
                        + f"<style>{alto(ALTO_FILA, ALTO_ABIERTA)}@media (max-width:780px){{{alto(6.5, 13.5)}}}</style>", unsafe_allow_html=True)
            _toque("an_pais", "an_f_pais", nombres, elegido, lambda n: next(f"{n}: {round(f[1]) + round(f[2])} días" for f in filas if f[0] == n))
    else:
        st.markdown('<div class="tb-vacio">Hacen falta al menos dos embarques marítimos de un país con fecha de salida y de almacén.</div>',
                    unsafe_allow_html=True)

    # ---------------- EMPRESAS ----------------
    por_empresa, empresa = _filtrar(base, elegidos, sin=("an_f_emp",), entre=periodo), elegidos.get("an_f_emp")
    del_mes = periodo[0] if periodo[0] == periodo[1] else None
    with st.container(key="an_empresas"):
        st.markdown(_html_empresas(por_empresa, _filtrar(base, elegidos, sin=("an_f_emp",)), empresa, del_mes), unsafe_allow_html=True)
        _toque("an_emp", "an_f_emp", [e[0] for e in EMPRESAS], empresa, lambda n: f"{n}: {int((por_empresa['Empresa'] == n).sum())} recibidos")

    # ---------------- NOTA ----------------
    fuera, sin_empresa = len(recibidos) - cerrados, int((~por_empresa["Empresa"].isin([e[0] for e in EMPRESAS])).sum())
    notas = [f"Días en puerto: promedio de {_emb(cerrados)} con las fechas completas"
             + (f"; {fuera} sin ellas no entra{'' if fuera == 1 else 'n'}." if fuera else ".")] if cerrados else []
    if filas:
        notas.append("Por país, el viaje sale solo de los que traen fecha de salida: el total es una estimación.")
    if corte and corte[2]:
        notas.append(f"El reparto de {elegido} sale de {corte[1]} con fecha de pago.")
    if sin_empresa and not empresa:
        notas.append(f"{_emb(sin_empresa)} sin empresa.".capitalize())
    with st.container(key="tbpie_an"):
        st.caption(" ".join(notas) or "Sin embarques con las fechas completas en este período.")
