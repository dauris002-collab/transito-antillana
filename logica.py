"""
logica.py — Reglas de negocio de Antillana Comercial, sin Streamlit.

Estado del embarque, etapas del flujo, formateo de fechas y textos, y el
enriquecimiento del DataFrame que alimenta las vistas. Puede importar de
sheets_io.py (constantes de columnas, utilidades de fecha/texto y accesores
de Secrets) pero nunca al revés.
"""

from __future__ import annotations

import html
import re
from datetime import date, datetime

import pandas as pd

from sheets_io import (
    COL_BL, COL_CLIENTE_STOCK, COL_CONCEPTOS_PAGADOS, COL_DESC, COL_EE, COL_EMPRESA,
    COL_EMPRESA_EMBARQUE, COL_ETA,
    COL_FECHA_DECLARACION, COL_FECHA_LLEGADA_PUERTO, COL_FECHA_PAGO_REAL,
    COL_FECHA_SALIDA, COL_FECHA_SIN_MORA, COL_LLEGO, COL_MODELO, COL_OC,
    COL_PAGO_LLEGADA, COL_PAGOREAL_DOP, COL_PAGOREAL_USD, COL_PAIS, COL_ESTADO_PAGO,
    COL_PRIORIDAD, COL_VIA,
    ESTADO_PAGO_PAGADO, VIA_AEREA, es_prioridad_valida,
    CONCEPTOS_PAGO, EMPRESA_ANTILLANA, EMPRESA_MOTOR_IBERICO, EMPRESA_TECNICARIBE,
    EMPRESAS_PAGO, ETAPAS_PUERTO,
    INDICE_ETAPA, MESES_ES_CORTO, MONEDA_CONCEPTO,
    _fecha_de_tokens, _interpretar_tokens, _norm, _slug_css, _tokenizar_fecha,
    a_numero, columna_de_valor, es_llego_no, es_llego_si,
    es_numero, hoy_rd, parsear_fecha, sla_etapas,
    _validar_orden_flujo,
)


# OC (orden de compra) y EE: hay áreas que validan la carga por orden de compra
# en vez de por BL, pero solo estas categorías las manejan.
CATEGORIAS_CON_OC_EE = ["Carga Suelta", "General", "Aéreos"]


# Estas categorías son máquinas o lotes con modelo y número de serie propios;
# en Carga Suelta, General y Aéreos ese dato no existe y pedirlo solo genera
# columnas vacías.
CATEGORIAS_CON_MODELO = ["Montacargas", "Construcción y Minería", "Agrícola", "Elevadores",
                         "Generadores", "Consolidados"]


# Dónde se rastrea la carga por cliente y stock disponible.
CATEGORIAS_CON_CLIENTE_STOCK = ["Montacargas", "Construcción y Minería", "Agrícola", "Elevadores",
                                "Generadores", "Aéreos"]


# Empresa de cada embarque en tránsito (v5.0). En estas categorías la empresa es
# fija y sale de la categoría: lo que alguien escriba en la columna Empresa de
# esas pestañas se ignora a propósito, para que una celda mal tecleada no mande
# un montacargas a otra empresa.
EMPRESA_POR_CATEGORIA = {
    "Montacargas": EMPRESA_ANTILLANA,
    "Construcción y Minería": EMPRESA_ANTILLANA,
    "Elevadores": EMPRESA_TECNICARIBE,
    "Generadores": EMPRESA_TECNICARIBE,
    "Agrícola": EMPRESA_MOTOR_IBERICO,
}


# En estas categorías la empresa se escribe fila por fila (columna Empresa del
# Sheet o del Excel de carga masiva), con las opciones que se listan aquí.
# Consolidados solo reparte entre Antillana y Tecnicaribe.
EMPRESAS_POR_CATEGORIA_FILA = {
    "General": EMPRESAS_PAGO,
    "Aéreos": EMPRESAS_PAGO,
    "Carga Suelta": EMPRESAS_PAGO,
    "Consolidados": [EMPRESA_ANTILLANA, EMPRESA_TECNICARIBE],
}


# Etiqueta para el embarque cuya empresa se escribe por fila y quedó vacía.
EMPRESA_SIN_ASIGNAR = "Sin empresa"


def canonizar_empresa(valor):
    """Nombre canónico de una empresa escrito a mano, sin importar mayúsculas ni
    acentos ("antillana" vale como Antillana Comercial). Devuelve "" si viene
    vacío y None si no es ninguna empresa conocida (para que quien carga el
    dato pueda rechazarlo en vez de guardar basura)."""
    v = str(valor if valor is not None else "").strip()
    if not v or v.lower() == "nan":
        return ""
    conocidas = {_norm(e): e for e in EMPRESAS_PAGO}
    conocidas["antillana"] = EMPRESA_ANTILLANA
    return conocidas.get(_norm(v))


def empresa_de_embarque(categoria, valor_fila) -> str:
    """Empresa que se le atribuye a un embarque en tránsito: la fija de su
    categoría si la tiene; si no, la que trae la fila (canonizada si se
    reconoce, tal cual si no); y "Sin empresa" si la fila no trae nada."""
    fija = EMPRESA_POR_CATEGORIA.get(str(categoria or "").strip())
    if fija:
        return fija
    v = str(valor_fila if valor_fila is not None else "").strip()
    if not v or v.lower() == "nan":
        return EMPRESA_SIN_ASIGNAR
    return canonizar_empresa(v) or v


_VIAS_AEREAS = {_norm(VIA_AEREA), "aerea"}


def es_aereo(via) -> bool:
    """True si el modo de transporte de ESTA fila es aéreo. Ya NO depende de la
    categoría del embarque -- antes 'Aéreos' era una categoría/pestaña propia;
    ahora el modo de transporte es un dato de la fila (columna Via_Transporte,
    ver COL_VIA), así que cualquier categoría puede tener embarques por avión
    o por barco. Vacío (filas de antes de que existiera esta columna) se trata
    como marítimo, no como aéreo."""
    # Sin distinguir mayúsculas ni acentos: 'Aereo' o 'AÉREO' tecleado a mano en el
    # Sheet se trataba como marítimo (y el embarque salía 'en puerto').
    return _norm(via) in _VIAS_AEREAS


def lugar_de(via) -> str:
    """"aeropuerto" para carga aérea, "puerto" para todo lo demás. Solo cambia
    textos que ve el usuario: las claves internas (ETAPAS_PUERTO, EST_PUERTO,
    nombres de columnas del Sheet) siguen diciendo "puerto" para no romper los
    datos ya guardados ni los filtros."""
    return "aeropuerto" if es_aereo(via) else "puerto"


def etiqueta_etapa(etapa: str, via="") -> str:
    """Nombre corto de la etapa, con "aeropuerto" cuando el embarque es aéreo."""
    if etapa == ETAPAS_PUERTO[0] and es_aereo(via):
        return "Llegada al aeropuerto"
    return ETIQUETA_CORTA_ETAPA.get(etapa, etapa)


ETIQUETA_CORTA_ETAPA = {
    "Llegada a puerto": "Llegada a puerto",
    "Recepción y declaración": "Declaración",   # solo el texto visible; la clave no cambia
}


ICONO_ETAPA = {
    "Llegada a puerto": "🚢",
    "Recepción y declaración": "📄",
}


ICONO_ALMACEN = "🏬"


TEXTO_ALERTA_ETAPA = {
    "Llegada a puerto": "en {lugar} sin declarar",
    "Recepción y declaración": "declarado y sin retirar del {lugar}",
}


UMBRAL_PROXIMO = 3          # días para considerar un embarque "Próximo a llegar"


SEMANAS_HORIZONTE = 8


EST_TRANSITO = "En tránsito"


EST_PROXIMO = "Próximo a llegar"


EST_PUERTO = "En Puerto"


EST_RETRASADO = "Retrasado"


EST_SIN_FECHA = "Sin fecha válida"


STATUS_COLOR = {
    EST_TRANSITO: "#2E86DE",
    EST_PROXIMO: "#5C6BC0",
    EST_PUERTO: "#F0B90B",
    EST_RETRASADO: "#D7263D",
    "Recibido": "#2E7D32",
    EST_SIN_FECHA: "#6B7280",
}


STATUS_ORDER = [EST_RETRASADO, EST_PUERTO, EST_PROXIMO, EST_TRANSITO, EST_SIN_FECHA]


PRIORIDAD_ESTADO = {EST_RETRASADO: 0, EST_PUERTO: 1, EST_PROXIMO: 2, EST_TRANSITO: 3, EST_SIN_FECHA: 4}


PALETA_PAISES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"]


def clave_fila(*partes) -> str:
    """Clave única y estable de widget para una fila. Incluye SIEMPRE el número
    de fila del Sheet: los BLs se repiten en los datos reales (embarques
    parciales del mismo BL) y sin esto dos filas generan la misma clave, lo que
    en Streamlit tumba la página con StreamlitDuplicateElementKey."""
    return "_".join(_slug_css(p) for p in partes if str(p).strip())


def _etiquetas_desambiguadas(df: pd.DataFrame, con_categoria: bool = True, largo_desc: int = 38) -> list:
    """Etiquetas 'BL · descripción [· categoría]' para selectbox. Cuando una
    etiqueta se repite se le agrega el número de fila del Sheet, que sí es único:
    sin esto, elegir la segunda opción de la lista operaba sobre la primera."""
    # v5.56: por columnas en vez de iterrows (dos pasadas, ~70 ms con 300 filas en cada corrida del Dashboard).
    n = len(df)
    bls = df[COL_BL].tolist() if n else []
    descs = df[COL_DESC].tolist() if n else []
    cats = df["Categoria"].tolist() if n and con_categoria else [None] * n
    filas = df["FilaSheet"].tolist() if n and "FilaSheet" in df.columns else ["?"] * n
    base = []
    for bl, d, cat in zip(bls, descs, cats):
        desc = str(d)[:largo_desc] or "sin descripción"
        base.append(f"{bl} · {desc} · {cat}" if con_categoria else f"{bl} · {desc}")
    conteo = pd.Series(base).value_counts() if base else pd.Series(dtype=int)
    return [f"{etq} · fila {fila}" if conteo.get(etq, 0) > 1 else etq for etq, fila in zip(base, filas)]


def esc(valor) -> str:
    """Escapa cualquier valor que venga del Sheet antes de meterlo en HTML."""
    texto = "" if valor is None else str(valor).strip()
    return html.escape(texto) if texto else "—"


def texto_dias(n) -> str:
    d = int(n)
    return f"{d} día" if d == 1 else f"{d} días"


def _lleno(v) -> bool:
    """Una celda vacía llega como None, como NaN o como cadena vacía según de
    dónde venga la columna. NaN es truthy, así que `if fila["F_Declaracion"]` da
    True en una fila SIN declaración y el conteo sale mal sin avisar."""
    if v is None:
        return False
    try:
        if pd.isna(v):
            return False
    except (TypeError, ValueError):
        pass
    return str(v).strip() != ""


def _cumple_filtro_puerto(fila, filtro: str) -> bool:
    """Mismo criterio que arma el detalle de html_atraso_puerto, evaluado fila
    por fila. Se usa para REORDENAR el diagrama de _panel_en_proceso según el
    filtro activo, en vez de tener dos listas —la de arriba y la del diagrama—
    que no se hablan entre sí."""
    if filtro == "todos":
        return True
    if filtro == "sin_declarar":
        dias = fila.get("DiasEnPuerto")
        if not es_numero(dias):
            return False
        return not _lleno(fila.get("F_Declaracion"))
    return True


def resumen_atraso_puerto(df) -> dict:
    """Lo que está en puerto/aeropuerto ahora mismo y cuánto lleva ahí.

    No calcula dinero. El costo de la demora no se estima con una tarifa por día
    —varía por naviera, terminal, volumen y espacio— sino que se observa
    comparando el monto estimado con el realmente pagado; eso vive en el módulo
    de Estatus de Pago. Aquí solo se cuentan días, que es lo que sí se sabe con
    certeza desde tránsito.

    Ya no distingue "atrasados": ese filtro comparaba los días en puerto contra
    un umbral interno fijo, igual para carga marítima y aérea, que no reflejaba
    ningún plazo contractual real. Lo único que este dato certifica es si el
    embarque ya se declaró o no, así que el resumen se queda solo con eso.

    Cada fila del detalle trae "lugar" ("puerto" o "aeropuerto") calculado a
    partir de su propia columna Via_Transporte, para que un embarque aéreo
    nunca aparezca etiquetado como si estuviera en un puerto marítimo."""
    vacio = {"n_puerto": 0, "n_sin_declarar": 0, "dias_promedio": 0.0, "detalle": []}
    if df is None or df.empty or "DiasEnPuerto" not in df.columns:
        return vacio

    n_puerto = n_sin_dec = 0
    suma_dias = 0
    detalle = []
    for _, fila in df.iterrows():
        dias = fila.get("DiasEnPuerto")
        if not es_numero(dias):
            continue
        n_puerto += 1
        suma_dias += int(dias)
        sin_declarar = not _lleno(fila.get("F_Declaracion"))
        if sin_declarar:
            n_sin_dec += 1
        detalle.append({
            "bl": str(fila.get(COL_BL, "") or ""),
            "oc": str(fila.get(COL_OC, "") or "").strip(),
            "cat": fila.get("Categoria", ""),
            "dias": int(dias),
            "sin_declarar": sin_declarar,
            "lugar": lugar_de(fila.get(COL_VIA, "")),
        })

    detalle.sort(key=lambda d: d["dias"], reverse=True)
    return {
        "n_puerto": n_puerto, "n_sin_declarar": n_sin_dec,
        "dias_promedio": (suma_dias / n_puerto) if n_puerto else 0.0,
        "detalle": detalle,
    }


def formato_corto(f) -> str:
    return f"{f.day:02d} {MESES_ES_CORTO[f.month]}" if f else ""


def analizar_eta(valor) -> dict:
    """Diagnóstico de una fecha para la herramienta de normalización.
    'iso' = ya está en AAAA-MM-DD · 'ambigua' = número puro donde día y mes son
    ambos <= 12 · 'convertible' = se entiende pero no está en ISO · 'ilegible'."""
    crudo = "" if valor is None else str(valor).strip()
    if not crudo:
        return {"tipo": "vacia", "crudo": crudo, "dm": None, "md": None}

    try:
        datetime.strptime(crudo, "%Y-%m-%d")
        return {"tipo": "iso", "crudo": crudo, "dm": parsear_fecha(crudo), "md": None}
    except ValueError:
        pass

    tokens = _tokenizar_fecha(crudo)
    lectura = _interpretar_tokens(tokens, dia_primero=True)
    if lectura is not None and lectura[3]:
        dm = _fecha_de_tokens(tokens, dia_primero=True)
        md = _fecha_de_tokens(tokens, dia_primero=False)
        if dm and md and dm != md:
            return {"tipo": "ambigua", "crudo": crudo, "dm": dm, "md": md}
        if dm or md:
            return {"tipo": "convertible", "crudo": crudo, "dm": dm or md, "md": None}

    f = parsear_fecha(crudo)
    if f:
        return {"tipo": "convertible", "crudo": crudo, "dm": f, "md": None}
    return {"tipo": "ilegible", "crudo": crudo, "dm": None, "md": None}


# ---------------------------------------------------------------------------
# LÓGICA DE ESTADO
# ---------------------------------------------------------------------------
def estado_embarque(eta_valor, llego=None, hoy: date = None):
    """Devuelve (estado, dias_relativos).

    El ETA por sí solo no dice si la carga llegó: solo que la fecha pasó. Quien
    lo decide es la casilla '¿Llegó? SI/NO':
      SI     -> la carga está en puerto; los días se cuentan desde el ETA
      NO     -> se verificó que no llegó: retrasado
      vacío  -> nadie ha revisado: 'En Puerto' es en realidad 'por confirmar'
    """
    eta = parsear_fecha(eta_valor)
    if eta is None:
        return EST_SIN_FECHA, None
    dias = (eta - (hoy or hoy_rd())).days
    if dias < 0:
        if es_llego_no(llego):
            return EST_RETRASADO, abs(dias)
        return EST_PUERTO, abs(dias)
    if es_llego_si(llego):
        # Confirmada con ETA de hoy: ya está en puerto aunque no haya días.
        return EST_PUERTO, 0
    if dias <= UMBRAL_PROXIMO:
        return EST_PROXIMO, dias
    return EST_TRANSITO, None


ETIQUETA_POR_CONFIRMAR = "Por confirmar llegada"


def texto_estado(estado: str, dias, via="", sin_confirmar=False) -> str:
    if estado == EST_RETRASADO and dias is not None:
        return f"Retrasado {texto_dias(dias)}"
    if estado == EST_PUERTO and sin_confirmar:
        # ETA vencido y nadie ha respondido '¿llegó?': decir "En Puerto" daba a
        # entender que la llegada estaba confirmada. Los días viven en la alerta.
        return ETIQUETA_POR_CONFIRMAR
    if estado == EST_PUERTO and dias is not None:
        donde = "Aeropuerto" if es_aereo(via) else "Puerto"
        return f"En {donde} hace {texto_dias(dias)}"
    if estado == EST_PROXIMO and dias is not None:
        d = int(dias)
        if d == 0:
            return "Llega hoy"
        if d == 1:
            return "Llega mañana"
        return f"Llega en {d} días"
    return estado


def _etapa_de_fechas(fechas) -> str:
    """fechas = valores (date o None) en el orden de ETAPAS_PUERTO. Devuelve la
    última etapa con fecha, o "" si ninguna la tiene. Es la ÚNICA fuente de
    verdad de en qué etapa está un embarque: no hay columna de texto que pueda
    desincronizarse de las fechas reales."""
    etapa = ""
    for nombre, fecha in zip(ETAPAS_PUERTO, fechas):
        if fecha:
            etapa = nombre
    return etapa


def _columna_fechas(df: pd.DataFrame, columna: str) -> list:
    if columna not in df.columns:
        return [None] * len(df)
    return [parsear_fecha(v) for v in df[columna]]


def _clave_mes_eta(f) -> str:
    """Clave estable y ordenable para el mes de una ETA: 'AAAA-MM', o 'sin_eta'
    si la fecha no se pudo interpretar. Una sola fuente de verdad tanto para
    agrupar el conteo por mes como para filtrar la lista por ese mismo mes."""
    return f"{f.year:04d}-{f.month:02d}" if f else "sin_eta"


def _etiqueta_mes_eta(clave: str) -> str:
    """'2026-09' -> 'sep 2026'. 'sin_eta' se muestra tal cual la etiqueta fija."""
    if clave == "sin_eta":
        return "Sin ETA"
    anio, mes = clave.split("-")
    return f"{MESES_ES_CORTO[int(mes)]} {anio}"


def contar_activos_por_mes_eta(df: pd.DataFrame) -> dict:
    """Cuenta embarques ACTIVOS por mes de ETA, en vivo -- no se guarda un mes
    fijo en ningún lado: si la ETA de una fila cambia de fecha, el conteo se
    recalcula solo la próxima vez que se llame esta función.

    Cuenta TODO lo activo sin importar la etapa (sin declarar, en trámite,
    etc.) -- lo único que sale del conteo es lo ya archivado, porque eso ya
    salió del tablero. Un embarque atrasado con ETA de un mes anterior sigue
    contando en SU mes, no en un bucket aparte de 'vencidos': así el número
    de un mes pasado que se mantiene alto es la señal de que hay atraso
    acumulado ahí. Lo que no tiene un ETA interpretable va bajo la clave
    'sin_eta', nunca se pierde del total.

    Devuelve {clave_mes: cantidad, ...} ya ordenado cronológicamente, con
    'sin_eta' (si existe) al final. clave_mes es 'AAAA-MM' -- usa
    _etiqueta_mes_eta() para el texto que se le muestra al usuario."""
    if df is None or df.empty or COL_ETA not in df.columns:
        return {}
    conteos = {}
    for valor in df[COL_ETA]:
        clave = _clave_mes_eta(parsear_fecha(valor))
        conteos[clave] = conteos.get(clave, 0) + 1
    meses = sorted(k for k in conteos if k != "sin_eta")
    ordenado = {k: conteos[k] for k in meses}
    if "sin_eta" in conteos:
        ordenado["sin_eta"] = conteos["sin_eta"]
    return ordenado


def enriquecer(df: pd.DataFrame) -> pd.DataFrame:
    """Agrega estado, fechas parseadas, contadores, alertas de cuello de botella
    y clave de orden operativo. Se llama UNA vez por refresco sobre la tabla
    completa; las vistas por categoría son rebanadas de este resultado."""
    df = df.copy()
    calculadas = ["EstadoTexto", "DiasRel", "ETAFecha", "MesETA", "Prioridad", "OrdenSec", "ValorNum",
                  "DiasTransito", "DiasEnPuerto", "DiasEnEtapa", "EtapaActual", "EtapaIdx",
                  "Alerta", "AlertaDias", "Buscar", "F_Salida", "F_Puerto", "F_Declaracion",
                  "BLRepetido", "FlujoRaro", "EmpresaTransito"]
    if df.empty:
        for c in calculadas:
            df[c] = []
        return df

    hoy = hoy_rd()
    sla = sla_etapas()

    # Vía vacía + categoría 'Aéreos' se infiere aérea, ANTES de cualquier
    # cálculo. La categoría ya es una señal fuerte y gratis (alguien archivó
    # la fila en esa pestaña a propósito) que hasta ahora se ignoraba: el dato
    # vacío se contaba como marítimo por el default general de es_aereo(),
    # aunque en el histórico real la mayoría de lo archivado bajo 'Aéreos' no
    # trae Via_Transporte relleno. Solo se completa lo vacío -- un valor
    # explícito, aunque contradiga la categoría, nunca se sobreescribe.
    # Corregir aquí (en vez de en es_aereo() o en cada sitio que la llama)
    # arregla el dashboard, la analítica y cualquier lectura futura de COL_VIA
    # sin tocar esos archivos ni cambiar el contrato de es_aereo().
    if COL_VIA not in df.columns:
        df[COL_VIA] = ""
    if "Categoria" in df.columns:
        via_vacia = df[COL_VIA].astype(str).str.strip() == ""
        es_categoria_aerea = df["Categoria"] == "Aéreos"
        df.loc[via_vacia & es_categoria_aerea, COL_VIA] = VIA_AEREA

    llegos = list(df[COL_LLEGO]) if COL_LLEGO in df.columns else [""] * len(df)
    etas = [parsear_fecha(v) for v in df[COL_ETA]]
    calculado = [estado_embarque(f, l, hoy) for f, l in zip(etas, llegos)]
    df["ETAFecha"] = etas
    df["EstadoTexto"] = [c[0] for c in calculado]
    df["DiasRel"] = [c[1] for c in calculado]
    # Mes de la ETA, en vivo -- alimenta tanto las pastillas de "en tránsito
    # por mes" en el Dashboard como el filtro "Mes ETA" de la lista. No se
    # guarda en el Sheet: se recalcula cada vez que se enriquece, así que si
    # alguien mueve la ETA de una fila, el mes al que pertenece se mueve solo.
    df["MesETA"] = [_clave_mes_eta(f) for f in etas]
    # Empresa del embarque: fija por categoría, o la de la fila donde no lo es.
    # Se calcula en vivo; no se guarda en el Sheet (ver empresa_de_embarque).
    _cats = df["Categoria"] if "Categoria" in df.columns else [""] * len(df)
    _emps = df[COL_EMPRESA_EMBARQUE] if COL_EMPRESA_EMBARQUE in df.columns else [""] * len(df)
    df["EmpresaTransito"] = [empresa_de_embarque(c, e) for c, e in zip(_cats, _emps)]
    df["Prioridad"] = df["EstadoTexto"].map(PRIORIDAD_ESTADO).fillna(9).astype(int)

    salidas = _columna_fechas(df, COL_FECHA_SALIDA)
    # La llegada NO es una columna de fecha propia: es el ETA, y solo cuenta si
    # alguien confirmó con SI. Mientras nadie confirme, no hay llegada y ningún
    # contador de puerto arranca — que es justo lo que evita medir días de
    # almacenaje sobre carga que todavía está navegando.
    puertos = [eta if es_llego_si(l) else None for eta, l in zip(etas, llegos)]
    declaraciones = _columna_fechas(df, COL_FECHA_DECLARACION)
    df["F_Salida"], df["F_Puerto"], df["F_Declaracion"] = salidas, puertos, declaraciones

    fechas_por_fila = list(zip(puertos, declaraciones))
    df["EtapaActual"] = [_etapa_de_fechas(f) for f in fechas_por_fila]
    df["EtapaIdx"] = [INDICE_ETAPA.get(e, -1) for e in df["EtapaActual"]]

    # Dos avisos que cuestan tiempo real: editar el embarque equivocado porque
    # dos filas comparten BL, y confiar en contadores calculados sobre fechas
    # que van al revés.
    bls_norm = df[COL_BL].astype(str).str.strip().str.upper()
    veces = bls_norm.value_counts().to_dict()
    df["BLRepetido"] = [bool(b) and veces.get(b, 0) > 1 for b in bls_norm]
    df["FlujoRaro"] = [_validar_orden_flujo(p, d) for p, d in fechas_por_fila]

    # Contador 1: salida -> llegada confirmada. Congelado en cuanto llegó, para
    # que el número diga "cuánto tardó" y no "cuánto lleva sin llegar".
    df["DiasTransito"] = [
        (ll - sal).days if (sal and ll) else ((hoy - sal).days if sal else None)
        for sal, ll in zip(salidas, puertos)
    ]
    # Contador 2: días en puerto desde la llegada confirmada. Corre contra hoy
    # porque al archivar el embarque sale del tablero activo; el ciclo cerrado
    # queda en el histórico.
    df["DiasEnPuerto"] = [(hoy - p).days if p else None for p in puertos]

    dias_etapa, alertas, alerta_dias = [], [], []
    vias = df[COL_VIA] if COL_VIA in df.columns else [""] * len(df)
    for etapa, fechas, estado, dias_rel, via in zip(df["EtapaActual"], fechas_por_fila,
                                                    df["EstadoTexto"], df["DiasRel"], vias):
        d_etapa = None
        if etapa:
            fecha_etapa = fechas[INDICE_ETAPA[etapa]]
            d_etapa = (hoy - fecha_etapa).days if fecha_etapa else None
        dias_etapa.append(d_etapa)

        texto, dias_alerta = "", None
        limite = sla.get(etapa)
        if etapa and d_etapa is not None and limite is not None and d_etapa > limite:
            base = TEXTO_ALERTA_ETAPA.get(etapa, "detenido").format(lugar=lugar_de(via))
            texto = f"{base[0].upper()}{base[1:]} hace {texto_dias(d_etapa)}"
            dias_alerta = d_etapa
        elif not etapa and estado == EST_RETRASADO and dias_rel is not None \
                and dias_rel > sla["__retraso__"]:
            texto = f"Retrasado {texto_dias(dias_rel)} y sin ETA nuevo"
            dias_alerta = int(dias_rel)
        elif not etapa and estado == EST_PUERTO and dias_rel is not None:
            # Sin umbral a propósito: en cuanto el ETA vence y nadie ha
            # respondido '¿llegó?', ya hay algo que hacer. Poner un plazo de
            # gracia aquí hacía que este aviso contara menos embarques que el
            # KPI "Por confirmar llegada" —que nunca tuvo umbral—, y dos
            # números con la misma etiqueta y distinto valor en la misma
            # pantalla solo generan desconfianza en el tablero.
            cuando = "hoy" if dias_rel == 0 else f"hace {texto_dias(dias_rel)}"
            texto = f"ETA vencido {cuando} y nadie ha confirmado si llegó"
            dias_alerta = int(dias_rel)
        alertas.append(texto)
        alerta_dias.append(dias_alerta)
    df["DiasEnEtapa"] = dias_etapa
    df["Alerta"] = alertas
    df["AlertaDias"] = alerta_dias

    # Dentro de "En Puerto", primero el más atrasado; en el resto, el ETA más cercano.
    df["OrdenSec"] = [
        -(dias or 0) if estado == EST_PUERTO else (fecha.toordinal() if fecha else 10**9)
        for estado, dias, fecha in zip(df["EstadoTexto"], df["DiasRel"], df["ETAFecha"])
    ]
    col_valor = columna_de_valor(df)
    df["ValorNum"] = [a_numero(v) for v in df[col_valor]] if col_valor else [None] * len(df)

    # Columna de búsqueda precalculada: antes cada tecla disparaba un .apply que
    # normalizaba tres campos por fila; ahora es un contains sobre texto ya listo.
    def _col(nombre):
        return df[nombre] if nombre in df.columns else [""] * len(df)
    modelo, oc, ee, cliente = _col(COL_MODELO), _col(COL_OC), _col(COL_EE), _col(COL_CLIENTE_STOCK)
    df["Buscar"] = [
        _norm(f"{bl} {desc} {m} {pais} {o} {e} {c}")
        for bl, desc, m, pais, o, e, c in zip(df[COL_BL], df[COL_DESC], modelo,
                                              df[COL_PAIS], oc, ee, cliente)
    ]
    return df.sort_values(["Prioridad", "OrdenSec"], kind="stable").reset_index(drop=True)


def ordenar_vista(df: pd.DataFrame, criterio: str) -> pd.DataFrame:
    """Ordena la lista según lo que el usuario elija. El orden por defecto es
    operativo (lo atrasado primero), no alfabético."""
    if df.empty:
        return df
    if criterio == "Urgencia":
        return df.sort_values(["Prioridad", "OrdenSec"], kind="stable")
    if criterio == "Más días detenido":
        return df.sort_values("AlertaDias", ascending=False, na_position="last", kind="stable")
    if criterio == "ETA más próximo":
        return df.sort_values("OrdenSec", key=lambda s: s.where(s > 0, 10**9), kind="stable")
    if criterio == "ETA más lejano":
        return df.sort_values("OrdenSec", ascending=False, kind="stable")
    if criterio == "BL":
        return df.sort_values(COL_BL, kind="stable")
    if criterio == "País":
        return df.sort_values([COL_PAIS, "Prioridad"], kind="stable")
    if criterio == "Descripción":
        return df.sort_values(COL_DESC, kind="stable")
    if criterio == "Valor" and "ValorNum" in df.columns:
        return df.sort_values("ValorNum", ascending=False, na_position="last", kind="stable")
    return df


def fechas_flujo_de_fila(fila) -> dict:
    """{etapa: date|None} de una fila ya enriquecida."""
    return {
        "Llegada a puerto": fila.get("F_Puerto"),
        "Recepción y declaración": fila.get("F_Declaracion"),
    }


def _en_proceso(df: pd.DataFrame) -> pd.DataFrame:
    """Todo lo que ya confirmó llegada a puerto/aeropuerto y sigue activo."""
    if df.empty or "EtapaActual" not in df.columns:
        return df.iloc[0:0]
    return df[df["EtapaActual"].astype(str).str.strip() != ""]


def contar_recibidas_mes(historico: pd.DataFrame) -> int:
    if historico.empty:
        return 0
    hoy = hoy_rd()
    total = 0
    for valor in historico.get("Fecha_Recibido", []):
        f = parsear_fecha(valor)
        if f and f.year == hoy.year and f.month == hoy.month:
            total += 1
    return total


# ---------------------------------------------------------------------------
# ESTATUS DE PAGO
# ---------------------------------------------------------------------------
def totales_conceptos(fila, excluir=()) -> dict | None:
    """Suma los conceptos llenos de una fila de Pagos, separados por moneda.
    Vacío no es cero: un concepto que no aplica a este expediente no debe
    inflar ni desinflar el total de la moneda contraria. Devuelve None si la
    fila no tiene ningún concepto con monto todavía.

    `excluir` (v5.4): conceptos que NO se suman porque ya se pagaron (ver
    conceptos_cotejados). Cuentan como 'con monto', así que si se excluyen
    todos el resultado es {USD: 0, DOP: 0} y no None. Con el valor por defecto
    el comportamiento es idéntico al de antes."""
    totales = {"USD": 0.0, "DOP": 0.0}
    hay_datos = False
    for concepto in CONCEPTOS_PAGO:
        monto = a_numero(fila.get(concepto, ""))
        if monto is None:
            continue
        hay_datos = True
        if concepto in excluir:
            continue
        totales[MONEDA_CONCEPTO[concepto]] += monto
    return totales if hay_datos else None


_SEPARADORES_CONCEPTOS = re.compile(r"[,;/|\n]+")


def conceptos_cotejados(fila) -> tuple:
    """(pagados, desconocidos) de la celda Conceptos_Pagados de una fila de Pagos.
    `pagados` = nombres canónicos de CONCEPTOS_PAGO, en el orden de esa lista y
    sin repetir; se aceptan coma, punto y coma, barra o salto de línea como
    separador y no importan mayúsculas, acentos ni espacios de más
    ('Gestión aduanal' = 'GESTION ADUANAL'). `desconocidos` = textos que no
    corresponden a ningún concepto: NO se ignoran en silencio, se devuelven
    para avisar al administrador. Un concepto no reconocido sigue contando como
    pendiente: el error cae del lado de mostrar de MÁS por pagar, no de menos."""
    crudo = fila.get(COL_CONCEPTOS_PAGADOS, "")
    if crudo is None or (not isinstance(crudo, str) and pd.isna(crudo)):
        return [], []
    canon = {_norm(c): c for c in CONCEPTOS_PAGO}
    marcados, desconocidos = set(), []
    for trozo in _SEPARADORES_CONCEPTOS.split(str(crudo)):
        texto = trozo.strip()
        if not texto:
            continue
        concepto = canon.get(_norm(texto))
        if concepto is None:
            desconocidos.append(texto)
        else:
            marcados.add(concepto)
    return [c for c in CONCEPTOS_PAGO if c in marcados], desconocidos


def monto_extra(fila) -> dict:
    """El EXTRA pagado de más sobre los conceptos originales — lo escribe
    Logística a mano en PagoRealizado_USD/DOP (0 si no hubo diferencia). Ya no
    es una resta entre dos totales congelados: es el número que Logística
    puso, leído tal cual."""
    return {
        "USD": a_numero(fila.get(COL_PAGOREAL_USD)),
        "DOP": a_numero(fila.get(COL_PAGOREAL_DOP)),
    }


def clave_bl(bl) -> str:
    """Llave con la que se cruza un BL entre Pagos y Tránsito: sin distinguir
    mayúsculas, acentos ni espacios de más. Es el mismo criterio con el que
    sheets_io decide si un BL 'ya existe' en Pagos (sincronizar y guardar_pago
    usan _norm): si aquí se comparara el texto exacto, un BL tecleado como
    'abc123' en una hoja y 'ABC123' en la otra quedaba sin llegada, sin días
    sin pagar y marcado como 'sin tránsito', aunque la app lo tratara como el
    mismo expediente al escribir."""
    return _norm(str(bl if bl is not None else "").strip())


def _columna_o_vacia(df: pd.DataFrame, nombre: str):
    """La columna, o "" por fila si el cuadro no la trae (lo mismo que fila.get(nombre, "")).
    Recorrer columnas con zip en vez de iterrows: iterrows arma una Serie por fila y en Pagos,
    que nunca se vacía, era la mayor parte del tiempo de cada pasada (v5.41)."""
    return df[nombre] if nombre in df.columns else [""] * len(df)


def _llegadas_confirmadas(activos: pd.DataFrame, historico: pd.DataFrame) -> dict:
    """BL -> fecha de llegada CONFIRMADA, leída en vivo de tránsito (no del
    valor guardado en Pagos, que se sincroniza una sola vez y puede quedar
    desactualizado si la llegada se confirma después). Un archivo en
    'Recibido (Mes)' siempre cuenta como confirmado — no se archiva sin haber
    pasado por la confirmación de llegada."""
    mapa = {}
    if activos is not None and not activos.empty:
        for b, llego, eta in zip(_columna_o_vacia(activos, COL_BL), _columna_o_vacia(activos, COL_LLEGO),
                                 _columna_o_vacia(activos, COL_ETA)):
            bl = clave_bl(b)
            if not bl:
                continue
            # = fecha_llegada_fila(fila): el ETA, solo si '¿Llegó?' dice SI.
            llegada = parsear_fecha(eta) if es_llego_si(llego) else None
            if llegada:
                mapa[bl] = llegada
    if historico is not None and not historico.empty:
        for b, f in zip(_columna_o_vacia(historico, COL_BL), _columna_o_vacia(historico, COL_FECHA_LLEGADA_PUERTO)):
            bl = clave_bl(b)
            if not bl or bl in mapa:
                continue
            llegada = parsear_fecha(f)
            if llegada:
                mapa[bl] = llegada
    return mapa


def _etas_activos(activos: pd.DataFrame) -> dict:
    """BL -> ETA vigente en tránsito, de los embarques ACTIVOS cuya llegada aún
    no se confirma. Solo sirve para MOSTRAR la Llegada de un expediente de
    Pagos con la misma fecha que Tránsito mientras no haya llegada confirmada.
    No arranca ningún contador: los días sin pagar siguen corriendo solo desde
    la llegada confirmada (ver fecha_llegada_fila)."""
    mapa = {}
    if activos is None or activos.empty:
        return mapa
    for b, e in zip(_columna_o_vacia(activos, COL_BL), _columna_o_vacia(activos, COL_ETA)):
        bl = clave_bl(b)
        if not bl or bl in mapa:
            continue
        eta = parsear_fecha(e)
        if eta:
            mapa[bl] = eta
    return mapa


def llegadas_desfasadas(df_pagos: pd.DataFrame, activos: pd.DataFrame,
                        historico: pd.DataFrame) -> list:
    """[(bl, fecha)] de los expedientes de Pagos cuya celda Llegada no coincide
    con Tránsito. La fecha de Tránsito es la misma que muestra LlegadaEfectiva:
    llegada confirmada > ETA vigente del embarque activo > llegada del archivo
    (o su ETA si esa falta). Comparación en memoria: no toca la API. Un BL que
    aparece en más de una fila de Pagos se omite (no hay forma segura de elegir)."""
    if df_pagos is None or df_pagos.empty or COL_BL not in df_pagos.columns:
        return []
    confirmadas = _llegadas_confirmadas(activos, historico)
    etas = _etas_activos(activos)
    etas_hist = {}
    if historico is not None and not historico.empty:
        for b, e in zip(_columna_o_vacia(historico, COL_BL), _columna_o_vacia(historico, COL_ETA)):
            bl = clave_bl(b)
            if bl and bl not in etas_hist:
                f = parsear_fecha(e)
                if f:
                    etas_hist[bl] = f
    bls = df_pagos[COL_BL].astype(str).str.strip()
    claves = bls.map(clave_bl)
    repetidos = set(claves[claves.duplicated(keep=False)])
    celdas = df_pagos[COL_PAGO_LLEGADA] if COL_PAGO_LLEGADA in df_pagos.columns else [""] * len(df_pagos)
    cambios = []
    for bl, clave, cruda in zip(bls, claves, celdas):
        if not clave or clave in repetidos:
            continue
        destino = confirmadas.get(clave) or etas.get(clave) or etas_hist.get(clave)
        if destino and parsear_fecha(cruda) != destino:
            cambios.append((bl, destino))
    return cambios


def pagos_sin_empresa(df_pagos: pd.DataFrame, activos: pd.DataFrame,
                      historico: pd.DataFrame) -> pd.DataFrame:
    """Filas de Pagos con la celda Empresa en blanco (hoy cuentan como Antillana
    Comercial) junto con la empresa que Tránsito les asignaría. Solo lectura.

    Columnas: BL, Descripción, 'Hoy cuenta como', 'Tránsito asigna', 'Acción':
      'Cambiar'  -> Tránsito asigna una empresa distinta a la de hoy;
      'Confirmar' -> Tránsito asigna la misma (basta escribirla en la celda);
      'Revisar'  -> el BL no está en Tránsito o Tránsito no conoce la empresa."""
    cols = [COL_BL, COL_DESC, "Hoy cuenta como", "Tránsito asigna", "Acción"]
    if df_pagos is None or df_pagos.empty or COL_EMPRESA not in df_pagos.columns:
        return pd.DataFrame(columns=cols)

    def _indice(fuente, col_cat):
        out = {}
        if fuente is None or fuente.empty:
            return out
        for b, cat, emp in zip(_columna_o_vacia(fuente, COL_BL), _columna_o_vacia(fuente, col_cat),
                               _columna_o_vacia(fuente, COL_EMPRESA_EMBARQUE)):
            clave = _norm(b)
            if clave and clave not in out:
                out[clave] = empresa_de_embarque(cat, emp)
        return out

    en_transito = _indice(historico, "Categoria_Origen")
    en_transito.update(_indice(activos, "Categoria"))      # el activo manda sobre el archivo

    filas = []
    for crudo, b, desc in zip(_columna_o_vacia(df_pagos, COL_EMPRESA), _columna_o_vacia(df_pagos, COL_BL),
                              _columna_o_vacia(df_pagos, COL_DESC)):
        if str(crudo if crudo is not None else "").strip().lower() not in ("", "nan"):
            continue
        bl = str(b or "").strip()
        if not bl:
            continue
        asigna = en_transito.get(_norm(bl))
        if asigna is None:
            accion, asigna_txt = "Revisar", "(BL no está en Tránsito)"
        elif asigna not in EMPRESAS_PAGO:
            accion, asigna_txt = "Revisar", "(Tránsito no la conoce)"
        else:
            accion = "Confirmar" if asigna == EMPRESA_ANTILLANA else "Cambiar"
            asigna_txt = asigna
        filas.append({COL_BL: bl, COL_DESC: str(desc or "").strip(),
                      "Hoy cuenta como": EMPRESA_ANTILLANA, "Tránsito asigna": asigna_txt, "Acción": accion})
    orden = {"Cambiar": 0, "Revisar": 1, "Confirmar": 2}
    filas.sort(key=lambda f: orden[f["Acción"]])
    return pd.DataFrame(filas, columns=cols)


def enriquecer_pagos(df_pagos: pd.DataFrame, activos: pd.DataFrame,
                     historico: pd.DataFrame) -> pd.DataFrame:
    """Agrega al DataFrame de Pagos lo que no vive directamente en sus celdas:
    si el BL sigue existiendo en tránsito, el total ACTUAL de lo que está
    lleno en los conceptos (en vivo), el contador de días sin pagar (desde la
    llegada CONFIRMADA hasta hoy o hasta que se pague), si el expediente ya
    está Pagado o sigue Pendiente, y — para los ya pagados — el costo final
    (conceptos + el extra que Logística escribió a mano).

    Descripción, Cantidad y Llegada NO se cruzan aquí: viven en la propia hoja
    Pagos, sincronizadas por sincronizar_pagos_con_transito() — se leen tal
    cual de sus columnas. La ÚNICA excepción es la Llegada: la confirmada (que
    usa el contador de días sin pagar) y, mientras no haya confirmación, el ETA
    vigente en tránsito se leen en vivo, porque el valor sincronizado una vez
    nunca se actualiza cuando el ETA cambia o la llegada se confirma después."""
    df = df_pagos.copy()
    calculadas = ["BLSinTransito", "TieneMontos", "TotalActual", "DiasSinPagar", "LlegadaEfectiva",
                  "EmpresaEfectiva", "EstadoEfectivo", "MontoExtra",
                  "TotalPagado", "DiasMora", "DiasHastaPago", "FechaSinMoraParsed", "FechaPagoRealParsed",
                  "PrioridadPago", "ConceptosPagados", "ConceptosNoReconocidos", "TotalPendiente",
                  "TodoCotejado"]
    if df.empty:
        for c in calculadas:
            df[c] = []
        return df

    # Filas sincronizadas ANTES de que existiera la columna Empresa quedan en
    # blanco; como tránsito solo trackea Antillana, blanco vale como Antillana
    # sin necesidad de corregir nada a mano en el Sheet.
    #
    # Se canoniza contra EMPRESAS_PAGO sin importar mayúsculas/acentos: quien
    # escriba "TECNICARIBE" o "Tecnicaribe" a mano en el Sheet (antes de que
    # el selector de lista estuviera activo) tiene que calzar igual contra el
    # filtro de la app, que compara con el nombre canónico exacto.
    _empresas_norm = {_norm(e): e for e in EMPRESAS_PAGO}

    def _canonizar_empresa(v):
        v = str(v or "").strip()
        if not v:
            return EMPRESA_ANTILLANA
        return _empresas_norm.get(_norm(v), v)

    empresas_crudas = (df[COL_EMPRESA].fillna("").astype(str) if COL_EMPRESA in df.columns
                       else pd.Series([""] * len(df), index=df.index))
    empresas_efectivas = empresas_crudas.apply(_canonizar_empresa)
    df["EmpresaEfectiva"] = empresas_efectivas.tolist()

    # Prioridad de pago: la escribe Logística a mano en el Sheet. Cuenta
    # cualquier entero de 1 a PRIORIDAD_MAX; cualquier otra cosa (vacío, texto,
    # 0, negativos, "1.5") vale como "sin prioridad" en vez de romper el orden de la lista —
    # un dedazo en el Sheet no puede tumbar la vista, solo deja ese expediente
    # sin turno hasta que se corrija.
    crudas_prio = (df[COL_PRIORIDAD] if COL_PRIORIDAD in df.columns
                   else pd.Series([""] * len(df), index=df.index))

    def _prioridad_valida(v):
        n = a_numero(v)
        return int(n) if es_prioridad_valida(n) else None

    df["PrioridadPago"] = [_prioridad_valida(v) for v in crudas_prio]

    bls_transito = set()
    for fuente in (activos, historico):
        if fuente is not None and not fuente.empty:
            bls_transito |= {clave_bl(b) for b in fuente[COL_BL] if str(b).strip()}
    # Tecnicaribe y Motor Ibérico nunca van a estar en tránsito (esta app solo
    # trackea embarques de Antillana): avisar "sin tránsito" para ellos sería
    # una alarma falsa, no un dato útil.
    claves_bl = [clave_bl(b) for b in df[COL_BL]]
    df["BLSinTransito"] = [
        bool(bl) and emp == EMPRESA_ANTILLANA and bl not in bls_transito
        for bl, emp in zip(claves_bl, empresas_efectivas)
    ]

    # Las filas como dict, una sola vez (v5.41): antes cada uno de los cuatro cálculos de abajo volvía
    # a recorrer la tabla con iterrows, que arma una Serie por fila. Solo leen columnas del Sheet
    # (conceptos, Conceptos_Pagados, PagoRealizado_*), que df_pagos ya trae.
    registros = df_pagos.to_dict("records")
    totales_actuales = [totales_conceptos(r) for r in registros]
    df["TotalActual"] = totales_actuales
    df["TieneMontos"] = [t is not None for t in totales_actuales]

    # Cotejo de pagos parciales (v5.4). TotalActual NO cambia —es el total de
    # TODOS los conceptos y de él sale el costo final de lo ya pagado—; lo que
    # se debe todavía es TotalPendiente = TotalActual sin los conceptos
    # cotejados. Con la columna vacía o ausente, TotalPendiente == TotalActual.
    cotejos = [conceptos_cotejados(r) for r in registros]
    df["ConceptosPagados"] = [c[0] for c in cotejos]
    df["ConceptosNoReconocidos"] = [c[1] for c in cotejos]
    pendientes_por_concepto = [totales_conceptos(r, excluir=set(c[0]))
                               for r, c in zip(registros, cotejos)]
    df["TotalPendiente"] = pendientes_por_concepto
    # Todo cotejado: hay al menos un concepto marcado y no queda nada por pagar.
    # El expediente sigue Pendiente hasta que tenga Fecha_PagoRealizado (el
    # cierre lo decide la fecha, no el cotejo), pero ya no debe aparecer como
    # deuda: sale de la tabla de antigüedad, del total por pagar y del plan.
    df["TodoCotejado"] = [
        bool(c[0]) and t is not None and not (t["USD"] or t["DOP"])
        for c, t in zip(cotejos, pendientes_por_concepto)
    ]

    df["FechaSinMoraParsed"] = [parsear_fecha(v) for v in df.get(COL_FECHA_SIN_MORA, [])]
    df["FechaPagoRealParsed"] = [parsear_fecha(v) for v in df.get(COL_FECHA_PAGO_REAL, [])]

    # Pagado si Logística lo marcó así O si ya tiene fecha de pago real puesta
    # (que es como de verdad se trabaja: se teclea la fecha directo en el
    # Sheet, sin pasar por un botón aparte para "marcar como pagado").
    estados_crudos = (df[COL_ESTADO_PAGO].astype(str).str.strip() if COL_ESTADO_PAGO in df.columns
                      else pd.Series([""] * len(df), index=df.index))
    df["EstadoEfectivo"] = [
        ESTADO_PAGO_PAGADO if (_norm(estado) == _norm(ESTADO_PAGO_PAGADO) or fecha_pago is not None) else "Pendiente"
        for estado, fecha_pago in zip(estados_crudos, df["FechaPagoRealParsed"])
    ]

    llegadas_confirmadas = _llegadas_confirmadas(activos, historico)
    hoy = hoy_rd()
    dias_sin_pagar = []
    for bl, fecha_pago in zip(claves_bl, df["FechaPagoRealParsed"]):
        llegada = llegadas_confirmadas.get(bl)
        if not llegada:
            dias_sin_pagar.append(None)  # todavía sin confirmar: el contador no arranca
            continue
        referencia = fecha_pago or hoy   # ya pagado -> se congela ahí; si no, corre hasta hoy
        dias_sin_pagar.append((referencia - llegada).days)
    df["DiasSinPagar"] = dias_sin_pagar

    # Lo que se MUESTRA como Llegada: en vivo desde tránsito si el BL tiene
    # match ahí (activo o archivado); si no hay match, la celda guardada en
    # Pagos. El criterio es solo el BL — no importa qué Empresa tenga la fila.
    # Orden: llegada confirmada (activo o archivado) > ETA vigente en tránsito
    # (aún sin confirmar) > la celda guardada en Pagos. Así un cambio de ETA en
    # tránsito se ve en Pagos sin tocar nada a mano.
    etas_activos = _etas_activos(activos)
    df["LlegadaEfectiva"] = [
        llegadas_confirmadas.get(bl) or etas_activos.get(bl) or parsear_fecha(cruda)
        for bl, cruda in zip(claves_bl, df.get(COL_PAGO_LLEGADA, []))
    ]

    df["MontoExtra"] = [monto_extra(r) for r in registros]
    # Costo final = conceptos + el extra que Logística escribió a mano. Solo
    # tiene sentido una vez pagado; para lo pendiente queda en None, porque
    # todavía no hay un extra que sumar.
    total_pagado = []
    for pagado, total, extra in zip(df["EstadoEfectivo"] == ESTADO_PAGO_PAGADO,
                                    df["TotalActual"], df["MontoExtra"]):
        if not pagado:
            total_pagado.append(None)
            continue
        base = total or {"USD": 0.0, "DOP": 0.0}
        total_pagado.append({
            "USD": (base.get("USD") or 0.0) + (extra.get("USD") or 0.0),
            "DOP": (base.get("DOP") or 0.0) + (extra.get("DOP") or 0.0),
        })
    df["TotalPagado"] = total_pagado

    # Positivo = mora (se pagó después del límite saludable). Negativo o cero =
    # a tiempo o antes. Solo se calcula cuando AMBAS fechas existen: mientras
    # falte una, "días transcurridos" todavía no significa nada.
    df["DiasMora"] = [
        (pr - sm).days if (sm and pr) else None
        for sm, pr in zip(df["FechaSinMoraParsed"], df["FechaPagoRealParsed"])
    ]
    # Tiempo REAL de pago: días entre la llegada y el pago realizado. Es lo que
    # mide cuánto tarda la empresa en pagar; DiasMora solo dice si se pagó antes
    # o después de la fecha que Logística fijó (con pagos puntuales sale negativo).
    df["DiasHastaPago"] = [
        (pr - ll).days if (pr and ll) else None
        for pr, ll in zip(df["FechaPagoRealParsed"], df["LlegadaEfectiva"])
    ]
    return df


def resumen_pagos(df: pd.DataFrame) -> dict:
    """Estadística objetivo del módulo: de los expedientes con montos, cuántos
    ya están Pagados y cuántos siguen Pendientes, cuánto suma lo que TODAVÍA
    se debe (los pendientes), cuántos de los pagados se pagaron dentro de la
    ventana saludable, el promedio de días de mora, y el sobrecosto acumulado
    por moneda (el extra que Logística escribió a mano; solo se suma cuando es
    positivo — un pago más barato que lo estimado no "resta" sobrecosto,
    simplemente no genera ninguno)."""
    vacio = {"n_pagados": 0, "n_abiertos": 0, "n_a_tiempo": 0, "dias_mora_promedio": None,
             "dias_pago_promedio": None, "n_dias_pago": 0, "n_pagos_anticipados": 0,
             "sobrecosto": {"USD": 0.0, "DOP": 0.0}, "total_por_pagar": {"USD": 0.0, "DOP": 0.0}}
    if df is None or df.empty or "EstadoEfectivo" not in df.columns:
        return vacio

    cerrado_mask = df["EstadoEfectivo"] == ESTADO_PAGO_PAGADO
    cerrados = df[cerrado_mask]
    abiertos = df[~cerrado_mask]
    vacio["n_abiertos"] = int((~cerrado_mask).sum())

    # "Total por pagar" solo suma lo ABIERTO (Pendiente): un expediente ya
    # pagado no es algo que "todavía se deba". Usa TotalPendiente (sin los
    # conceptos ya cotejados); si el DataFrame viene de antes de v5.4 y no la
    # trae, cae a TotalActual como siempre.
    total_por_pagar = {"USD": 0.0, "DOP": 0.0}
    for total in abiertos.get("TotalPendiente", abiertos.get("TotalActual", [])):
        total = total or {}
        for moneda in ("USD", "DOP"):
            v = total.get(moneda)
            if v is not None:
                total_por_pagar[moneda] += v
    vacio["total_por_pagar"] = total_por_pagar

    if cerrados.empty:
        return vacio

    dias = [d for d in cerrados["DiasMora"] if d is not None and pd.notna(d)]
    a_tiempo = sum(1 for d in dias if d <= 0)
    dias_pago = [d for d in (cerrados["DiasHastaPago"] if "DiasHastaPago" in cerrados.columns else [])
                 if d is not None and pd.notna(d)]
    # Un pago ANTES de la llegada (anticipo) cuenta como 0 días: si no, resta a los
    # que sí se pagaron tarde y el promedio sale negativo sin significar nada (DECISIONS #32).
    n_anticipados = sum(1 for d in dias_pago if d < 0)
    dias_pago = [max(d, 0) for d in dias_pago]
    sobrecosto = {"USD": 0.0, "DOP": 0.0}
    for extra in cerrados["MontoExtra"]:
        for moneda in ("USD", "DOP"):
            v = extra.get(moneda)
            if v is not None and v > 0:
                sobrecosto[moneda] += v

    return {
        "n_pagados": len(cerrados),
        "n_abiertos": vacio["n_abiertos"],
        "n_a_tiempo": a_tiempo,
        "dias_mora_promedio": (sum(dias) / len(dias)) if dias else None,
        "dias_pago_promedio": (sum(dias_pago) / len(dias_pago)) if dias_pago else None,
        "n_dias_pago": len(dias_pago),
        "n_pagos_anticipados": n_anticipados,
        "sobrecosto": sobrecosto,
        "total_por_pagar": total_por_pagar,
    }
