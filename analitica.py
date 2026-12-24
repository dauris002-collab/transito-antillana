"""
analitica.py — Analítica de importaciones para Antillana Comercial (v6.0).

Panel de negocio, no operativo: cómo se comportan las importaciones (cuánto llega y se recibe cada mes, de
dónde viene, qué se trae y cuánto tarda cada tramo). Se arma sobre lo mismo que ya trae cargar_todo()
(activos + histórico). Sin escrituras: todo aquí es de solo lectura.

Pagos (aduanas, costos) queda AFUERA a propósito (DECISIONS #12).

Los días son PROMEDIO con la mediana y la cantidad de embarques al lado, solo con fecha de almacén real
(_ciclo_real): los archivados sin Fecha_Almacen usan Fecha_Recibido como respaldo para el mes, pero quedan
fuera de los promedios. Ver AlmacenAprox en _ciclo_historico().

Tres filtros (Año, País y Categoría) mandan sobre todo el panel. Tocar una barra de país o de categoría fija el
mismo filtro de arriba; las barras de esa dimensión se dibujan sin él, para que se pueda elegir otra.

Dibujo: HTML y SVG propios (ui_tablero), sin Plotly. Por mar azul y por aire naranja en todas las gráficas.
"""

from __future__ import annotations

import re
from datetime import date
from html import escape

import pandas as pd
import streamlit as st

from sheets_io import (
    COL_BL, COL_DESC, COL_ETA, COL_FECHA_ALMACEN, COL_FECHA_DECLARACION,
    COL_FECHA_LLEGADA_PUERTO, COL_FECHA_SALIDA, COL_PAIS, COL_VIA,
    COL_LLEGO, MESES_ES, MESES_ES_CORTO, NO_ESPECIFICADO, TTL_CALCULO, VIA_AEREA, VIA_MARITIMA,
    es_llego_si, hoy_rd, parsear_fecha, unificar_paises,
)
from logica import ETAPAS_PUERTO, es_aereo
from ui_componentes import _enriquecer_cacheado, lectura_vigente, selector_horizontal
from ui_encabezado import encabezado_html
import ui_tablero as tb


# "Aéreos" sigue siendo una pestaña real del Sheet (y se puede filtrar por
# ella), pero NO es un tipo de producto -- es un modo de transporte, igual que
# Vía. Por eso se excluye de los gráficos que responden "qué se importa" y de
# "categoría con más días en puerto": mezclarla ahí haría ver como si "cargar
# por avión" fuera una categoría de mercancía, que no lo es. Esa dimensión ya
# tiene su propio gráfico (Aéreo vs Marítimo, y las tarjetas de "ahora mismo").
CATEGORIA_NO_PRODUCTO = "Aéreos"


def _mes_de(valor) -> date | None:
    f = parsear_fecha(valor)
    return date(f.year, f.month, 1) if f else None


# ---------------------------------------------------------------------------
# DATOS BASE
# ---------------------------------------------------------------------------
@st.cache_data(ttl=TTL_CALCULO, max_entries=4, show_spinner=False)
def _universo(activos: pd.DataFrame, historico: pd.DataFrame) -> pd.DataFrame:
    """Activos + histórico combinados (BL, Categoria, Pais, Descripcion, Anio)
    para responder 'qué se importa' incluyendo tanto lo ya recibido como lo
    que viene en camino. El país se re-normaliza aquí porque cargar_todo()
    solo lo normaliza para activos; el histórico llega tal cual está en el
    Sheet."""
    columnas = ["BL", "Categoria", "Pais", "Descripcion", "Anio"]
    piezas = []
    if activos is not None and not activos.empty:
        piezas.append(pd.DataFrame({
            "BL": activos[COL_BL], "Categoria": activos.get("Categoria", ""),
            "Pais": activos[COL_PAIS], "Descripcion": activos[COL_DESC],
            "Anio": pd.Series([(f.year if f else None) for f in (parsear_fecha(v) for v in activos[COL_ETA])],
                              index=activos.index, dtype=float),
        }))
    if historico is not None and not historico.empty:
        fechas_ref = historico["Fecha_Recibido"] if "Fecha_Recibido" in historico.columns else [""] * len(historico)
        piezas.append(pd.DataFrame({
            "BL": historico[COL_BL], "Categoria": historico.get("Categoria_Origen", ""),
            "Pais": unificar_paises(historico[COL_PAIS]), "Descripcion": historico[COL_DESC],
            "Anio": pd.Series([(f.year if f else None) for f in (parsear_fecha(v) for v in fechas_ref)],
                              index=historico.index, dtype=float),
        }))
    if not piezas:
        return pd.DataFrame(columns=columnas)
    return pd.concat(piezas, ignore_index=True)[columnas]


@st.cache_data(ttl=TTL_CALCULO, max_entries=4, show_spinner=False)
def _ciclo_historico(historico: pd.DataFrame) -> pd.DataFrame:
    """Un renglón por embarque cerrado con las etapas del ciclo:
      dias_transito: Fecha_Salida -> Fecha_Llegada_Puerto (opcional: falta en
                     bastantes filas porque depende del booking del forwarder)
      dias          : Fecha_Llegada_Puerto -> Fecha_Declaracion
      dias_tramite  : Fecha_Declaracion -> Almacén (ver AlmacenAprox abajo)
      dias_total    : Fecha_Llegada_Puerto -> Almacén, el ciclo COMPLETO de
                     puerto/aeropuerto. Se calcula directo contra Almacén (no
                     como dias + dias_tramite) para no perderlo si algún
                     registro viejo tiene declaración sin fecha de trámite
                     coherente. Es la base de las comparaciones de fondo
                     (categoría más lenta, Aéreo vs Marítimo): compararlas
                     solo por el tramo de declaración deja fuera el trámite
                     final, que es el tramo con dato más completo de los tres.
      Mes           : mes de Almacén, para las tendencias mensuales por vía.
      AlmacenAprox  : True si Fecha_Almacen venía vacía y se usó Fecha_Recibido
                     como respaldo -- en el histórico real, julio y agosto
                     (29 de 47 filas cerradas) no tienen Fecha_Almacen porque
                     esa columna se empezó a llenar más adelante; sin este
                     respaldo, todo lo que mide 'días en puerto' (incluida la
                     comparación Aéreo vs Marítimo) ignoraba julio y agosto por
                     completo y solo reflejaba septiembre. Fecha_Recibido es
                     razonable como respaldo porque, por diseño de la app
                     (BASE_FECHA_RECIBIDO='almacen'), se graba igual a Almacén
                     al archivar -- pero en un puñado de filas muy viejas
                     (de antes de ese criterio) puede reflejar en cambio la
                     llegada; ahí el candado de orden (almacén >= declaración)
                     ya descarta el dato en vez de dar un número incoherente."""
    columnas = ["dias", "dias_transito", "dias_tramite", "dias_total", "Categoria", "Pais", "Anio", "Via", "Mes",
               "AlmacenAprox"]
    if (historico is None or historico.empty or COL_FECHA_LLEGADA_PUERTO not in historico.columns
            or COL_FECHA_DECLARACION not in historico.columns):
        return pd.DataFrame(columns=columnas)
    paises = unificar_paises(historico[COL_PAIS]) if COL_PAIS in historico.columns else pd.Series([""] * len(historico))
    filas = []
    for (_, r), pais in zip(historico.iterrows(), paises):
        llegada = parsear_fecha(r.get(COL_FECHA_LLEGADA_PUERTO, ""))
        declaracion = parsear_fecha(r.get(COL_FECHA_DECLARACION, ""))
        if not llegada or not declaracion or declaracion < llegada:
            continue
        salida = parsear_fecha(r.get(COL_FECHA_SALIDA, ""))
        dias_transito = (llegada - salida).days if salida and salida <= llegada else None
        almacen_real = parsear_fecha(r.get(COL_FECHA_ALMACEN, ""))
        # Venta CIF: no hubo entrada a almacén propio; el respaldo con
        # Fecha_Recibido (= declaración) fabricaría un trámite de 0 días.
        es_cif = str(r.get("Tipo_Recepcion", "") or "").strip() in ("Venta CIF", "Enviado al Cliente")
        almacen_aprox_val = None if (almacen_real or es_cif) else parsear_fecha(r.get("Fecha_Recibido", ""))
        almacen = almacen_real or almacen_aprox_val
        almacen_es_aprox = almacen_real is None and almacen_aprox_val is not None
        dias_tramite = (almacen - declaracion).days if almacen and almacen >= declaracion else None
        dias_total = (almacen - llegada).days if almacen and almacen >= llegada else None
        # Mismo fallback que enriquecer() en logica.py para los activos: Vía
        # vacía + categoría 'Aéreos' se infiere aérea, en vez de caer por
        # default a Marítimo. En el histórico real, 26 de 31 filas archivadas
        # bajo 'Aéreos' no traían Via_Transporte -- sin esto, la comparación
        # Aéreo vs Marítimo cuenta la mayoría de lo aéreo como marítimo.
        via_cruda = str(r.get(COL_VIA, "") or "").strip()
        categoria_origen = r.get("Categoria_Origen", "") or ""
        es_aerea = es_aereo(via_cruda) or (not via_cruda and categoria_origen == "Aéreos")
        filas.append({
            "dias": (declaracion - llegada).days,
            "dias_transito": dias_transito,
            "dias_tramite": dias_tramite,
            "dias_total": dias_total,
            "Categoria": r.get("Categoria_Origen", "") or NO_ESPECIFICADO,
            "Pais": pais or NO_ESPECIFICADO,
            "Anio": llegada.year,
            "Via": VIA_AEREA if es_aerea else VIA_MARITIMA,
            "Mes": date(almacen.year, almacen.month, 1) if almacen else None,
            "AlmacenAprox": almacen_es_aprox if dias_total is not None else None,
        })
    return pd.DataFrame(filas, columns=columnas)


def _promedio_n(serie: pd.Series) -> tuple:
    """(promedio, mediana, n) de una serie de días. El promedio es la cifra que
    pide Logística; la mediana va al lado para que un embarque trancado meses
    no pase desapercibido (DECISIONS #12)."""
    limpio = pd.to_numeric(serie, errors="coerce").dropna()
    if limpio.empty:
        return None, None, 0
    return float(limpio.mean()), float(limpio.median()), int(len(limpio))


def _ciclo_real(dias_df: pd.DataFrame) -> pd.DataFrame:
    """Solo los embarques cuya fecha de almacén es la REAL (columna
    Fecha_Almacen). Los que usan Fecha_Recibido como respaldo se excluyen de
    los promedios: en el histórico esa fecha suele ser igual a la de llegada,
    así que dan 0-7 días y bajan el promedio (9 d contra 25 d con fecha real
    en la data de sep 2026)."""
    if dias_df.empty or "dias_total" not in dias_df.columns or "AlmacenAprox" not in dias_df.columns:
        return dias_df.iloc[0:0] if not dias_df.empty else dias_df
    return dias_df[dias_df["dias_total"].notna() & (dias_df["AlmacenAprox"] == False)]  # noqa: E712


def _conteo_por(universo: pd.DataFrame, columna: str) -> pd.Series:
    """Embarques por país/categoría, de mayor a menor."""
    return universo[columna].replace("", NO_ESPECIFICADO).value_counts()


@st.cache_data(ttl=TTL_CALCULO, max_entries=4, show_spinner=False)
def _mensual_historico(historico: pd.DataFrame) -> pd.DataFrame:
    columnas = ["Mes", "Anio", "Categoria", "Pais"]
    if historico is None or historico.empty or "Fecha_Recibido" not in historico.columns:
        return pd.DataFrame(columns=columnas)
    paises = unificar_paises(historico[COL_PAIS]) if COL_PAIS in historico.columns else pd.Series([""] * len(historico))
    filas = []
    for (_, r), pais in zip(historico.iterrows(), paises):
        mes = _mes_de(r.get("Fecha_Recibido", ""))
        if not mes:
            continue
        filas.append({"Mes": mes, "Anio": mes.year, "Categoria": r.get("Categoria_Origen", "") or NO_ESPECIFICADO,
                      "Pais": pais or NO_ESPECIFICADO})
    return pd.DataFrame(filas, columns=columnas)


LLEGADA_CONFIRMADA = "Confirmada"
LLEGADA_PROGRAMADA = "Por llegar"


@st.cache_data(ttl=TTL_CALCULO, max_entries=4, show_spinner=False)
def _llegadas_mensuales(activos: pd.DataFrame, historico: pd.DataFrame, hoy=None) -> pd.DataFrame:
    """Un renglón por embarque con el MES en que llegó (o llegará) a puerto/aeropuerto.
    Es la base del comportamiento de las importaciones: cuánto entra cada mes.

    - Histórico: siempre llegada confirmada; mes de Fecha_Llegada_Puerto (o el ETA
      si esa columna está vacía en filas viejas).
    - Activos con '¿Llegó?' = SI: confirmada, en el mes del ETA (que ya es la llegada
      real, decisión #4).
    - Activos sin confirmar: «Por llegar», en el mes del ETA. Si el ETA ya pasó sin
      confirmación, se cuenta en el mes en curso: sigue esperándose ahora, no en un
      mes que ya cerró.
    Sin fecha legible, el embarque no entra (no se inventa un mes). `hoy` solo entra en la llave de la caché."""
    columnas = ["Mes", "Anio", "Estado", "Via", "Categoria", "Pais"]
    mes_actual = date(hoy_rd().year, hoy_rd().month, 1)
    filas = []

    def _via(via_cruda, categoria):
        via_cruda = str(via_cruda or "").strip()
        return VIA_AEREA if (es_aereo(via_cruda) or (not via_cruda and categoria == CATEGORIA_NO_PRODUCTO)) \
            else VIA_MARITIMA

    if historico is not None and not historico.empty:
        paises = unificar_paises(historico[COL_PAIS]) if COL_PAIS in historico.columns \
            else pd.Series([""] * len(historico))
        for (_, r), pais in zip(historico.iterrows(), paises):
            mes = _mes_de(r.get(COL_FECHA_LLEGADA_PUERTO, "")) or _mes_de(r.get(COL_ETA, ""))
            if not mes:
                continue
            cat = r.get("Categoria_Origen", "") or NO_ESPECIFICADO
            filas.append({"Mes": mes, "Estado": LLEGADA_CONFIRMADA, "Via": _via(r.get(COL_VIA, ""), cat),
                          "Categoria": cat, "Pais": pais or NO_ESPECIFICADO})
    if activos is not None and not activos.empty and COL_ETA in activos.columns:
        llego = activos[COL_LLEGO] if COL_LLEGO in activos.columns else pd.Series([""] * len(activos),
                                                                                 index=activos.index)
        for (_, r), ll in zip(activos.iterrows(), llego):
            mes = _mes_de(r.get(COL_ETA, ""))
            if not mes:
                continue
            confirmada = es_llego_si(ll)
            cat = r.get("Categoria", "") or NO_ESPECIFICADO
            filas.append({"Mes": mes if confirmada else max(mes, mes_actual),
                          "Estado": LLEGADA_CONFIRMADA if confirmada else LLEGADA_PROGRAMADA,
                          "Via": _via(r.get(COL_VIA, ""), cat), "Categoria": cat,
                          "Pais": (r.get(COL_PAIS, "") or NO_ESPECIFICADO)})
    if not filas:
        return pd.DataFrame(columns=columnas)
    df = pd.DataFrame(filas)
    df["Anio"] = [m.year for m in df["Mes"]]
    return df[columnas]


def _rango_meses(desde: date, hasta: date) -> list:
    """Todos los meses entre dos fechas (inclusive): un mes sin llegadas es un 0,
    no un hueco que la línea salte."""
    meses, m = [], date(desde.year, desde.month, 1)
    while m <= hasta:
        meses.append(m)
        m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    return meses


def _aplicar_filtros(df: pd.DataFrame, anios_sel: list, paises_sel: list, cats_sel: list) -> pd.DataFrame:
    """Vacío en cualquier filtro significa 'todos'."""
    if df.empty:
        return df
    m = pd.Series(True, index=df.index)
    if anios_sel and "Anio" in df.columns:
        m &= df["Anio"].isin(anios_sel)
    if paises_sel and "Pais" in df.columns:
        m &= df["Pais"].replace("", NO_ESPECIFICADO).isin(paises_sel)
    if cats_sel and "Categoria" in df.columns:
        m &= df["Categoria"].replace("", NO_ESPECIFICADO).isin(cats_sel)
    return df[m]


def _en_puerto_ahora(activos_enriq: pd.DataFrame, paises_sel: list, cats_sel: list) -> tuple:
    """Cuánta mercancía llegó y sigue sin declarar, AHORA MISMO. El filtro de
    Año no aplica aquí a propósito: es una foto del presente, no un corte
    histórico -- filtrarla por 2025 la vaciaría sin que eso signifique nada."""
    if activos_enriq is None or activos_enriq.empty or "EtapaActual" not in activos_enriq.columns:
        return 0, 0
    df = activos_enriq[activos_enriq["EtapaActual"] == ETAPAS_PUERTO[0]]
    if paises_sel and COL_PAIS in df.columns:
        df = df[df[COL_PAIS].isin(paises_sel)]
    if cats_sel and "Categoria" in df.columns:
        df = df[df["Categoria"].replace("", NO_ESPECIFICADO).isin(cats_sel)]
    if df.empty:
        return 0, 0
    aereo = df[COL_VIA].apply(es_aereo) if COL_VIA in df.columns else pd.Series([False] * len(df), index=df.index)
    return int((~aereo).sum()), int(aereo.sum())


_TOKEN_CON_DIGITO = re.compile(r"\d")

# Palabras de relleno que pueden quedar colgando entre el nombre del producto
# y su capacidad ('GENERADOR DE 600KW', 'GENERADOR 400KW / 500KW'): sin esto,
# el recorte se detenía en 'DE' o en '/' antes de llegar al nombre real.
_CONECTORES_RELLENO = {"DE", "PARA"}

# Variantes conocidas que sobreviven al recorte de sufijos porque la
# diferencia está en la palabra base, no en lo que le sigue (aquí: singular
# vs. plural). Se revisa contra el resultado YA recortado completo, nunca
# palabra por palabra, para no tocar frases donde 'GENERADORES' es parte
# legítima de algo más largo ('REPUESTOS PARA GENERADORES ELECTRICOS').
# Es una tabla chica a mano, no un normalizador lingüístico: crece según lo
# que se vaya viendo en el Sheet real, no intenta adivinar plurales en general.
_ALIAS_FAMILIA = {
    "GENERADORES": "GENERADOR",
}


def _familia_producto(desc: str) -> str:
    """Recorta del final de la descripción los tokens que traen un dígito
    pegado -- capacidad ('350KW'), serie o modelo ('6013918') -- y los
    conectores de relleno que puedan quedar colgando después de recortar
    ('DE', 'PARA', '/', '-'), para que 'GENERADOR', 'GENERADOR 350KW' y
    'GENERADOR DE 600KW' cuenten como el mismo producto en este ranking. Se
    detiene en el primer token que no sea ninguna de las dos cosas, así que
    una marca en medio ('EXCAVADORA CAT 320') queda como 'EXCAVADORA CAT', no
    se pierde. Nunca recorta hasta dejar la descripción vacía.

    Límite conocido: solo agrupa cuando el número y la unidad van pegados en
    un mismo token ('350KW'). Si en el Sheet real aparece con espacio
    ('350 KW'), esta regla no lo detecta -- no hay forma de saberlo sin ver
    el texto real, así que no se intentó adivinar un patrón más agresivo."""
    tokens = desc.split()
    while len(tokens) > 1:
        ultimo = tokens[-1].strip("/-,")
        if _TOKEN_CON_DIGITO.search(tokens[-1]) or ultimo in _CONECTORES_RELLENO or ultimo == "":
            tokens.pop()
            continue
        break
    resultado = " ".join(tokens) if tokens else desc
    return _ALIAS_FAMILIA.get(resultado, resultado)


def _ventana_meses(llegadas: pd.DataFrame, atras: int = 18, adelante: int = 3) -> list:
    """Meses a mostrar: hasta `atras` meses cerrados con datos + el actual + los
    próximos con llegadas programadas (máx. `adelante`)."""
    if llegadas.empty:
        return []
    actual = date(hoy_rd().year, hoy_rd().month, 1)
    primero = max(min(llegadas["Mes"]), _rango_meses(date(actual.year - 2, actual.month, 1), actual)[-atras - 1])
    tope = _rango_meses(actual, date(actual.year + 1, actual.month, 1))[adelante]
    ultimo = min(max(max(llegadas["Mes"]), actual), tope)
    return _rango_meses(primero, ultimo)


def _promedio_mensual(mensual: pd.DataFrame):
    """Promedio de embarques recibidos por mes. Solo meses COMPLETOS (el mes en
    curso se excluye: un mes a medias bajaría el promedio); si no queda
    ninguno, usa todos los que haya. None sin datos."""
    if mensual is None or mensual.empty or "Mes" not in mensual.columns:
        return None
    conteo = mensual["Mes"].value_counts()
    en_curso = date(hoy_rd().year, hoy_rd().month, 1)
    completos = conteo[[m < en_curso for m in conteo.index]]
    base = completos if len(completos) else conteo
    return float(base.mean()) if len(base) else None


def _espera_actual(activos_enriq: pd.DataFrame, paises_sel: list, cats_sel: list) -> tuple:
    """(promedio, máximo, n) de días que llevan en puerto/aeropuerto los
    embarques que llegaron y siguen sin declarar. Foto del presente."""
    if activos_enriq is None or activos_enriq.empty or "EtapaActual" not in activos_enriq.columns \
            or "DiasEnPuerto" not in activos_enriq.columns:
        return None, None, 0
    df = activos_enriq[activos_enriq["EtapaActual"] == ETAPAS_PUERTO[0]]
    if paises_sel and COL_PAIS in df.columns:
        df = df[df[COL_PAIS].isin(paises_sel)]
    if cats_sel and "Categoria" in df.columns:
        df = df[df["Categoria"].replace("", NO_ESPECIFICADO).isin(cats_sel)]
    dias = pd.to_numeric(df["DiasEnPuerto"], errors="coerce").dropna()
    if dias.empty:
        return None, None, 0
    return float(dias.mean()), float(dias.max()), int(len(dias))


# ---------------------------------------------------------------------------
# GRÁFICAS
# ---------------------------------------------------------------------------
COLOR_MAR, COLOR_AIRE = tb.AZUL, tb.NARANJA   # el color sigue a la vía en todas las gráficas
MESES_ATRAS = 12                               # meses cerrados que muestra la curva


def _ejes(meses: list) -> list:
    """Rótulos del eje: el mes, y el año debajo del primero y de cada enero."""
    return [(MESES_ES_CORTO[m.month], m.year if i == 0 or m.month == 1 else "") for i, m in enumerate(meses)]


def _leyenda(series: list) -> list:
    """Solo las vías que se dibujaron."""
    presentes = {s["color"] for s in series}
    return [(t, c, False) for t, c in (("Por mar", COLOR_MAR), ("Por aire", COLOR_AIRE)) if c in presentes]


def _figura_llegadas_via_mes(llegadas: pd.DataFrame):
    """(meses, {(vía, estado): [embarques por mes]}) de lo que muestra la curva, o None con menos de dos meses."""
    meses = _ventana_meses(llegadas, atras=MESES_ATRAS)
    if len(meses) < 2:
        return None
    conteo = llegadas.groupby(["Via", "Estado", "Mes"]).size().to_dict()
    return meses, {(via, estado): [int(conteo.get((via, estado, m), 0)) for m in meses]
                   for via in (VIA_MARITIMA, VIA_AEREA) for estado in (LLEGADA_CONFIRMADA, LLEGADA_PROGRAMADA)}


def _figura_llegadas_mes(llegadas: pd.DataFrame, elegido=None):
    """(html, detalle, rótulos) de la curva «Llegadas»: lo confirmado en línea continua y, punteado, lo
    mismo sumando lo que viene en camino según su ETA. None con menos de dos meses."""
    base = _figura_llegadas_via_mes(llegadas)
    if base is None:
        return None
    meses, n = base
    actual = date(hoy_rd().year, hoy_rd().month, 1)
    hoy_i = meses.index(actual) if actual in meses else len(meses) - 1
    series, hay_camino = [], False
    for via, color in ((VIA_MARITIMA, COLOR_MAR), (VIA_AEREA, COLOR_AIRE)):
        conf, prog = n[(via, LLEGADA_CONFIRMADA)], n[(via, LLEGADA_PROGRAMADA)]
        if not any(conf) and not any(prog):
            continue
        series.append(dict(valores=[v if i <= hoy_i else None for i, v in enumerate(conf)], color=color, relleno=via == VIA_MARITIMA))
        if any(prog):
            hay_camino = True
            desde = max(hoy_i - 1, 0)   # sale del último mes cerrado, para que se vea de dónde parte
            series.append(dict(valores=[conf[i] + prog[i] if i >= desde else None for i in range(len(meses))], color=color,
                               punteada=True, puntos_desde=hoy_i))
    leyenda = _leyenda(series)
    if hay_camino:
        leyenda.append(("Con lo que viene en camino", tb.GRIS, True))

    def rotulo(i):
        partes = [f"{n[(VIA_MARITIMA, LLEGADA_CONFIRMADA)][i]} por mar", f"{n[(VIA_AEREA, LLEGADA_CONFIRMADA)][i]} por aire"]
        camino = n[(VIA_MARITIMA, LLEGADA_PROGRAMADA)][i] + n[(VIA_AEREA, LLEGADA_PROGRAMADA)][i]
        if i > hoy_i:
            return f"{_nombre_mes(meses[i])}: {camino} en camino"
        return f"{_nombre_mes(meses[i])}: {', '.join(partes)}" + (f" y {camino} en camino" if camino else "")

    confirmadas = int((llegadas["Estado"] == LLEGADA_CONFIRMADA).sum())
    camino = len(llegadas) - confirmadas
    detalle = rotulo(elegido) if elegido is not None and elegido < len(meses) else (
        f"{confirmadas} llegadas confirmadas" + (f" y {camino} en camino" if camino else "") + ". Toca un mes para ver el detalle")
    return tb.html_lineas(_ejes(meses), series, elegido, leyenda), detalle, [rotulo(i) for i in range(len(meses))]


def _figura_recibidos_mes(mensual: pd.DataFrame, elegido=None):
    """Lo mismo para «Recibidos»: embarques que entraron a almacén cada mes, con el promedio de los cerrados."""
    if mensual.empty:
        return None
    conteo = mensual["Mes"].value_counts()
    meses = _rango_meses(min(conteo.index), max(max(conteo.index), date(hoy_rd().year, hoy_rd().month, 1)))[-MESES_ATRAS - 1:]
    if len(meses) < 2:
        return None
    n = [int(conteo.get(m, 0)) for m in meses]
    promedio = _promedio_mensual(mensual)
    rotulo = lambda i: f"{_nombre_mes(meses[i])}: {n[i]} recibido{'' if n[i] == 1 else 's'}"   # noqa: E731
    detalle = rotulo(elegido) if elegido is not None and elegido < len(meses) else (
        f"Entrada a almacén. Promedio de los meses cerrados: {promedio:.1f}" if promedio is not None else "Entrada a almacén")
    puntos = [{"n": v, "eje": a, "sub": b} for v, (a, b) in zip(n, _ejes(meses))]
    return (tb.html_curva("an", puntos, [(0, len(meses), tb.AZUL, tb.TURQUESA)], elegido, promedio=promedio), detalle,
            [rotulo(i) for i in range(len(meses))])


def _figura_tiempo_mensual(dias_real: pd.DataFrame, elegido=None):
    """Lo mismo para «Días en puerto»: promedio de la llegada al almacén por mes de entrada, una línea por vía
    (solo fecha de almacén real)."""
    if dias_real.empty or "Mes" not in dias_real.columns:
        return None
    base = dias_real.dropna(subset=["Mes", "dias_total"])
    con_dato = sorted(base["Mes"].unique())
    if len(con_dato) < 2:
        return None
    meses = _rango_meses(con_dato[0], con_dato[-1])[-MESES_ATRAS - 1:]
    agg = base.groupby(["Via", "Mes"])["dias_total"].agg(["mean", "median", "count"]).to_dict("index")
    series = []
    for via, color in ((VIA_MARITIMA, COLOR_MAR), (VIA_AEREA, COLOR_AIRE)):
        valores = [float(agg[(via, m)]["mean"]) if (via, m) in agg else None for m in meses]
        if any(v is not None for v in valores):
            series.append(dict(valores=valores, color=color, relleno=via == VIA_MARITIMA))

    def rotulo(i):
        partes = [f"{agg[(via, meses[i])]['mean']:.0f} días por {nombre} (mediana {agg[(via, meses[i])]['median']:.0f}, "
                  f"{int(agg[(via, meses[i])]['count'])} emb.)"
                  for via, nombre in ((VIA_MARITIMA, "mar"), (VIA_AEREA, "aire")) if (via, meses[i]) in agg]
        return f"{_nombre_mes(meses[i])}: " + (" y ".join(partes) or "sin entradas a almacén")

    detalle = rotulo(elegido) if elegido is not None and elegido < len(meses) else (
        "Promedio de la llegada al almacén, por mes de entrada. Toca un mes para ver el detalle")
    return (tb.html_lineas(_ejes(meses), series, elegido, _leyenda(series)), detalle,
            [rotulo(i) for i in range(len(meses))])


def _nombre_mes(m: date) -> str:
    return f"{MESES_ES[m.month]} {m.year}"


def _dias_por(dias_real: pd.DataFrame, columna: str, minimo: int) -> list:
    """[(nombre, promedio, texto, cantidad)] de días llegada → almacén, de más a menos. Con menos de `minimo`
    embarques no se muestra: un solo embarque no es un promedio."""
    if dias_real.empty or "dias_total" not in dias_real.columns:
        return []
    base = dias_real.assign(**{columna: dias_real[columna].replace("", NO_ESPECIFICADO)})
    agg = base.groupby(columna)["dias_total"].agg(["mean", "count"])
    agg = agg[agg["count"] >= minimo].sort_values("mean", ascending=False).head(10)
    return [(k, float(r["mean"]), f"{r['mean']:.0f}", f"días, {int(r['count'])} emb.") for k, r in agg.iterrows()]


def _embarques_por(universo: pd.DataFrame, columna: str) -> list:
    """[(nombre, n, texto, porcentaje)] de más a menos; el porcentaje es sobre todos, no solo los que se ven."""
    if universo.empty:
        return []
    serie = _conteo_por(universo, columna)
    total = int(serie.sum())
    return [(k, int(v), str(int(v)), f"{v / total:.0%}") for k, v in serie.head(10).items()]


# ---------------------------------------------------------------------------
# PANEL
# ---------------------------------------------------------------------------
TODOS, TODAS = "Todos", "Todas"
FILTROS = {"an_f_anio": TODOS, "an_f_pais": TODOS, "an_f_cat": TODAS}
CURVAS = {"llegadas": "Llegadas", "recibidos": "Recibidos", "dias": "Días en puerto"}


def _limpiar_filtros():
    for clave, valor in FILTROS.items():
        st.session_state[clave] = valor


def _fijar_desde_barra(clave_filtro: str, clave_barra: str):
    """Tocar una barra elige ese valor en el filtro de arriba; tocar la elegida lo quita."""
    st.session_state[clave_filtro] = st.session_state.get(f"tbtoque_{clave_barra}") or FILTROS[clave_filtro]


@st.fragment
def panel_analitica(datos: dict):
    hoy = hoy_rd()
    st.markdown(encabezado_html("Analítica de Importaciones", "transito", hoy.year), unsafe_allow_html=True)

    datos = lectura_vigente(datos)
    activos_crudo, historico = datos.get("activos"), datos.get("historico")
    activos = _enriquecer_cacheado(activos_crudo, hoy)
    universo = _universo(activos_crudo, historico)
    dias_df = _ciclo_historico(historico)
    mensual = _mensual_historico(historico)
    llegadas = _llegadas_mensuales(activos_crudo, historico, hoy)

    if universo.empty and (historico is None or historico.empty):
        st.info("Todavía no hay suficientes embarques (activos o recibidos) para armar analítica.")
        return

    # ---------------- FILTROS ----------------
    opciones = {
        "an_f_anio": [TODOS] + sorted({int(a) for a in universo["Anio"].dropna()}, reverse=True),
        "an_f_pais": [TODOS] + sorted({p for p in universo["Pais"].replace("", NO_ESPECIFICADO).unique() if p}),
        "an_f_cat": [TODAS] + sorted({c for c in universo["Categoria"].replace("", NO_ESPECIFICADO).unique() if c}),
    }
    for clave, lista in opciones.items():   # un valor que ya no existe en la data no debe seguir filtrando en silencio
        if st.session_state.get(clave) not in lista:
            st.session_state[clave] = lista[0]
    with st.container(key="tbflt_an", horizontal=True):
        st.selectbox("Año", opciones["an_f_anio"], key="an_f_anio")
        st.selectbox("País de origen", opciones["an_f_pais"], key="an_f_pais")
        st.selectbox("Categoría", opciones["an_f_cat"], key="an_f_cat")
        st.button("Limpiar", key="an_limpiar_todo", on_click=_limpiar_filtros)
        tb.pie_filtros(FILTROS)
    anio, pais, cat = (None if st.session_state[c] == v else st.session_state[c] for c, v in FILTROS.items())
    anios_sel, paises_sel, cats_sel = ([v] if v is not None else [] for v in (anio, pais, cat))

    universo_f = _aplicar_filtros(universo, anios_sel, paises_sel, cats_sel)
    dias_f = _aplicar_filtros(dias_df, anios_sel, paises_sel, cats_sel)
    mensual_f = _aplicar_filtros(mensual, anios_sel, paises_sel, cats_sel)
    llegadas_f = _aplicar_filtros(llegadas, anios_sel, paises_sel, cats_sel)
    dias_real = _ciclo_real(dias_f)
    en_puerto, en_aeropuerto = _en_puerto_ahora(activos, paises_sel, cats_sel)
    espera, mas_antigua, _ = _espera_actual(activos, paises_sel, cats_sel)

    # ---------------- CONTENEDORES ----------------
    vacia = pd.Series(dtype=float)
    ciclo_prom, ciclo_med, ciclo_n = _promedio_n(dias_real["dias_total"] if not dias_real.empty else vacia)
    por_mar, por_aire = (_promedio_n(dias_real.loc[dias_real["Via"] == v, "dias_total"] if not dias_real.empty else vacia)
                         for v in (VIA_MARITIMA, VIA_AEREA))
    prom_mes = _promedio_mensual(mensual_f)
    mes_actual = date(hoy.year, hoy.month, 1)
    cerrados = len([m for m in mensual_f["Mes"].unique() if m < mes_actual]) if not mensual_f.empty else 0
    entero = lambda v: f"{v:.0f}" if v is not None else "—"   # noqa: E731
    emb = lambda n: f"{n} embarque{'' if n == 1 else 's'}"     # noqa: E731
    sin_declarar = en_puerto + en_aeropuerto
    tb.contenedores("an", [
        dict(id="rec", titulo="Recibidos", valor=len(mensual_f), pie="embarque" if len(mensual_f) == 1 else "embarques", color="teal", fijo=True),
        dict(id="mes", titulo="Promedio mensual", valor=f"{prom_mes:.1f}" if prom_mes is not None else "—",
             pie=f"{cerrados} mes{'' if cerrados == 1 else 'es'} cerrado{'' if cerrados == 1 else 's'}" if cerrados else "mes en curso",
             color="azul", fijo=True),
        dict(id="alm", titulo="Puerto a almacén", valor=entero(ciclo_prom),
             pie=f"días, mediana {ciclo_med:.0f}" if ciclo_n else "sin datos", color="indigo", fijo=True),
        dict(id="mar", titulo="Por mar", valor=entero(por_mar[0]), pie=f"días, {emb(por_mar[2])}" if por_mar[2] else "sin embarques", color="marino", fijo=True),
        dict(id="aire", titulo="Por aire", valor=entero(por_aire[0]), pie=f"días, {emb(por_aire[2])}" if por_aire[2] else "sin embarques", color="naranja", fijo=True),
        dict(id="dec", titulo="Sin declarar", valor=sin_declarar,
             pie=f"esperan {espera:.0f} días" if espera is not None else "al día", color="ambar", fijo=True),
    ])

    # ---------------- MES A MES ----------------
    with st.container(key="tbseg_corta_an"):
        curva = selector_horizontal("Gráfica", list(CURVAS), key="an_curva", formato=CURVAS.get, ancho="content")
    clave = f"an_{curva}"
    elegido = st.session_state.get(f"tbtoque_{clave}")
    figura, titulo = {
        "llegadas": (lambda: _figura_llegadas_mes(llegadas_f, elegido), "Llegadas a puerto y aeropuerto por mes"),
        "recibidos": (lambda: _figura_recibidos_mes(mensual_f, elegido), "Recibidos por mes"),
        "dias": (lambda: _figura_tiempo_mensual(dias_real, elegido), "Días de puerto a almacén, por mes"),
    }[curva]
    dibujo = figura()
    if dibujo is None:
        st.info("Todavía no hay al menos dos meses con datos para ver una tendencia con estos filtros.")
    else:
        html, detalle, rotulos = dibujo
        if elegido is not None and elegido >= len(rotulos):   # con el filtro nuevo hay menos meses
            st.session_state[f"tbtoque_{clave}"] = None
        tb.curva(clave, tb.titulo(titulo, detalle), html, list(range(len(rotulos))), rotulos.__getitem__)

    # ---------------- ORIGEN Y MEZCLA ----------------
    por_dias = st.session_state.get("an_medida") == "dias"
    st.markdown(tb.titulo("De dónde viene y qué traemos",
                          "Promedio de días de la llegada al almacén" if por_dias
                          else "Recibidos y en camino. Toca un país o una categoría para filtrar todo"), unsafe_allow_html=True)
    with st.container(key="tbseg_corta_an2"):
        selector_horizontal("Medida", ["embarques", "dias"], key="an_medida", ancho="content",
                            formato={"embarques": "Embarques", "dias": "Días de puerto a almacén"}.get)
    # Cada grupo de barras se dibuja SIN su propio filtro, para que se pueda tocar otra.
    sin_pais, sin_cat = (anios_sel, [], cats_sel), (anios_sel, paises_sel, [])
    if por_dias:
        filas_pais = _dias_por(_ciclo_real(_aplicar_filtros(dias_df, *sin_pais)), "Pais", 2)
        base_cat = _ciclo_real(_aplicar_filtros(dias_df, *sin_cat))
        filas_cat = _dias_por(base_cat[base_cat["Categoria"] != CATEGORIA_NO_PRODUCTO] if not base_cat.empty else base_cat, "Categoria", 1)
    else:
        filas_pais = _embarques_por(_aplicar_filtros(universo, *sin_pais), "Pais")
        base_cat = _aplicar_filtros(universo, *sin_cat)
        filas_cat = _embarques_por(base_cat[base_cat["Categoria"] != CATEGORIA_NO_PRODUCTO] if not base_cat.empty else base_cat, "Categoria")
    c1, c2 = st.columns(2, gap="large")
    for columna, clave_b, rotulo, filas, valor, filtro in ((c1, "an_pais", "País de origen", filas_pais, pais, "an_f_pais"),
                                                          (c2, "an_cat", "Categoría", filas_cat, cat, "an_f_cat")):
        with columna:
            if filas:
                tb.barras(clave_b, rotulo, filas, valor if valor in [f[0] for f in filas] else None,
                          _fijar_desde_barra, (filtro, clave_b))
            else:
                st.caption(f"{rotulo}: sin datos con estos filtros.")

    # ---------------- TIEMPOS ----------------
    pasos, dias_tramo = [], []
    transito, declarar = _promedio_n(dias_f["dias_transito"] if not dias_f.empty else vacia)[0], \
        _promedio_n(dias_real["dias"] if not dias_real.empty else vacia)[0]
    tramite = _promedio_n(dias_real["dias_tramite"] if not dias_real.empty else vacia)[0]
    if transito is not None:
        pasos.append(("Salida", "documento"))
        dias_tramo.append(entero(transito))
    pasos.append(("Llegada", "barco"))
    if declarar is not None and tramite is not None:
        pasos += [("Declaración", "aduana"), ("Almacén", "almacen")]
        dias_tramo += [entero(declarar), entero(tramite)]
    if dias_tramo:
        st.markdown(tb.titulo("Cuánto tarda cada tramo",
                              f"{ciclo_prom:.0f} días de la llegada al almacén, promedio de {emb(ciclo_n)}" if ciclo_n else "")
                    + tb.html_tramos(pasos, dias_tramo), unsafe_allow_html=True)

    # ---------------- DETALLE ----------------
    with st.container(key="tbmas_an"), st.expander("Ver país por categoría y productos"):
        base = universo_f[universo_f["Categoria"] != CATEGORIA_NO_PRODUCTO] if not universo_f.empty else universo_f
        if base.empty:
            st.caption("Sin suficiente cruce de país y categoría con estos filtros.")
        else:
            p_, c_ = base["Pais"].replace("", NO_ESPECIFICADO), base["Categoria"].replace("", NO_ESPECIFICADO)
            paises, cats = list(p_.value_counts().head(8).index), list(c_.value_counts().head(8).index)
            cruce = pd.crosstab(c_, p_).reindex(index=cats, columns=paises, fill_value=0)
            st.markdown(tb.titulo("Qué categoría viene de qué país")
                        + tb.html_cruce(cats, paises, [[int(v) for v in f] for f in cruce.values]), unsafe_allow_html=True)
        productos = universo_f["Descripcion"].astype(str).str.strip() if not universo_f.empty else pd.Series(dtype=str)
        productos = productos[productos != ""].str.upper().map(_familia_producto).value_counts().head(10)
        if len(productos):
            tope = int(productos.max())
            st.markdown(tb.titulo("Los 10 productos más importados") + '<div style="max-width:46rem;margin:.6rem auto 0">' + "".join(
                f'<div class="tb-ba"><span>{escape(str(k).capitalize())}</span><span class="r"><i style="width:{max(2.5, v / tope * 100):.1f}%">'
                f"</i></span><span><b>{int(v)}</b></span></div>" for k, v in productos.items()) + "</div>", unsafe_allow_html=True)

    n_aprox = (int((dias_f["dias_total"].notna() & (dias_f["AlmacenAprox"] == True)).sum())  # noqa: E712
               if not dias_f.empty and "AlmacenAprox" in dias_f.columns else 0)
    notas = ["Puerto a almacén: de la llegada confirmada a la entrada a almacén, solo con fecha de almacén real"
             + (f" ({emb(n_aprox)} sin ella quedan fuera)." if n_aprox else "."),
             "Lo que ya pasó su ETA sin confirmar se cuenta en el mes en curso.",
             "Aéreos no sale como categoría: es un modo de transporte."]
    if sin_declarar:
        notas.append(f"Sin declarar: {en_puerto} en puerto y {en_aeropuerto} en aeropuerto; el más antiguo lleva {mas_antigua:.0f} días."
                     if mas_antigua is not None else f"Sin declarar: {en_puerto} en puerto y {en_aeropuerto} en aeropuerto.")
    with st.container(key="tbpie_an"):
        st.caption(" ".join(notas))
