"""
pagos.py — Estatus de Pago de Antillana Comercial.

Módulo nuevo, separado de tránsito a propósito: reusa el mismo Google Sheet,
el mismo login y el mismo Streamlit Cloud, pero su hoja ('Pagos'), sus
columnas y sus escrituras viven aparte porque el dato es distinto (dinero, no
etapas de embarque) y así un error aquí no puede tocar tránsito.

Objetivo del módulo: visibilizar lo que cuesta no pagar a tiempo. No se
tabulan tarifas por día —varían por naviera, terminal, volumen y espacio—;
se compara lo que Logística fija como pago saludable ("SIN MORA") contra lo
que realmente se terminó pagando ("Pago Realizado"), y la diferencia es el
sobrecosto. Ambas ventanas se pueden corregir después si cambia el monto o la
fecha: no son de una sola vez y ya.

Usa Streamlit e importa de sheets_io.py, logica.py y ui_componentes.py.
"""

from __future__ import annotations

import hashlib
import re
import time
from datetime import timedelta

import pandas as pd
import streamlit as st

import sheets_io as _sio
from sheets_io import (
    CATEGORIAS, COL_ACTUALIZACION, COL_BL, COL_CANT,
    COL_DESC, COL_EMPRESA, COL_ESTADO_PAGO, COL_ETA, COL_FECHA_LLEGADA_PUERTO,
    COL_FECHA_PAGO_REAL, COL_FECHA_SIN_MORA, COL_PAGO_LLEGADA, COL_PAGOREAL_DOP,
    COL_PAGOREAL_USD, CONCEPTOS_PAGO, EMPRESA_ANTILLANA, EMPRESAS_PAGO,
    ESTADO_PAGO_PAGADO, ESTADO_PAGO_PENDIENTE, MESES_ES_CORTO, MONEDA_CONCEPTO,
    NOMBRE_TALLER, ORDEN_SIN_PRIORIDAD, PRIORIDAD_MAX, TTL_CALCULO,
    color_prioridad,
    _norm, a_numero, fecha_llegada_fila, fijar_prioridad_pago,
    formato_eta,
    guardar_pago, hoy_rd, invalidar_caches, marcar_estado_pago,
    parsear_fecha, registrar_log,
    igualar_llegadas_pagos, registrar_pago_realizado, registrar_sin_mora, sincronizar_pagos_con_transito,
    token_lectura,
)
from logica import (CERRADO, CIERRE_PAGADO, DIAS_CIERRE_PAGADO, DIAS_CIERRE_SIN_CARGOS,
                    clave_bl, clave_fila, enriquecer_pagos, esc, listos_para_cerrar, llegadas_desfasadas,
                    pagos_abiertos, pagos_sin_empresa, resumen_pagos, texto_dias, totales_conceptos)
from ui_componentes import lectura_vigente, rerun_fragmento
from ui_encabezado import (avisar_tras_recarga, encabezado_html, recordar_filtro, restaurar_filtro,
                           selectbox_sincronizado)
import trazabilidad as tz
import ui_tablero as tb


DIAS_ROJO_PAGOS = 15   # pendiente con 15 días o más sin pagar: el número sale en rojo (v5.6)


@st.cache_data(ttl=TTL_CALCULO, max_entries=4, show_spinner=False)
def _enriquecer_pagos_cacheado(df_pagos: pd.DataFrame, activos: pd.DataFrame,
                               historico: pd.DataFrame, hoy=None) -> pd.DataFrame:
    """enriquecer_pagos() una sola vez por contenido y por día, compartido entre todas las sesiones (logica.py
    no usa Streamlit a propósito). `hoy` solo entra en la llave."""
    return enriquecer_pagos(df_pagos, activos, historico)


PLAN_CSS = """
<style>
.pago-aging-wrap { overflow-x:auto; margin:6px 0 16px; }
.pago-aging { width:100%; border-collapse:separate; border-spacing:0; background:#fff; border-radius:12px; overflow:hidden;
              box-shadow:0 0 0 1px #E3E9F0,0 14px 34px -22px rgba(12,63,114,.38); table-layout:fixed; }
.pago-aging thead tr { background:linear-gradient(90deg,#1C69BE,#0F7F91); }
.pago-aging th { color:#fff; font-size:0.875rem; font-weight:600; padding:10px 6px; text-align:center; line-height:1.2; border:0; }
.pago-aging td { padding:10px 6px; text-align:center; font-size:0.94rem; color:#0F1B2D; border:0; border-top:1px solid #E8EDF3; overflow-wrap:anywhere; }
.pago-aging td.pago-aging-dias { font-weight:600; }
.pago-aging td.pago-monto { white-space:nowrap; text-align:right; padding-right:12px; font-variant-numeric:tabular-nums; font-weight:600; }
.pago-plan-titulo { font-size:1.25rem; font-weight:700; color:#0F1B2D; margin:10px 0 6px; text-align:center; }
.pago-dias-pildora { color:#B4233A; font-weight:700; }
.pago-aging tfoot td { font-weight:700; background:#EDF4FC; color:#0C3F72; }
</style>
"""

# Título centrado y, a su derecha, cuánto es de Aduanas y cuánto de Adicionales (v6.8). La columna del título
# cede si el desglose necesita más sitio: un título largo se parte, nunca se monta sobre las cifras.
DESGLOSE_CSS = """
<style>
.pago-cab { display:grid; grid-template-columns:1fr minmax(0,auto) 1fr; align-items:center; column-gap:1.25rem; }
.pago-cab > :first-child { grid-column:2; }
.pago-cab > .pago-desglose { margin-top:0; grid-column:3; justify-self:end; text-align:left; font-size:1.06rem; font-weight:700; line-height:1.5; color:#0F1B2D; }
.pago-desglose > span { display:block; white-space:nowrap; }
.pago-desglose b { font-weight:800; color:#0A4C9E; font-variant-numeric:tabular-nums; }
/* v6.9: rótulos y montos alineados en columnas; un navegador sin subgrid los deja solo a la izquierda. */
@supports (grid-template-columns:subgrid) {
  .pago-desglose { display:grid; grid-template-columns:repeat(4,max-content); column-gap:.35rem; }
  .pago-desglose > span { display:grid; grid-column:1 / -1; grid-template-columns:subgrid; }
  .pago-desglose b:only-of-type { grid-column:2 / -1; }
}
.pago-cab.plan { margin:12px 0 14px; padding-right:12px; }
.pago-cab.plan .pago-plan-titulo { margin:0; }
@media (max-width:1200px) {
  .pago-cab { display:block; }
  .pago-cab > .pago-desglose { justify-self:stretch; justify-content:center; width:max-content; max-width:100%; margin:.35rem auto 0; }
  .pago-cab.plan { padding-right:0; }
}
@media (max-width:400px) { .pago-cab > .pago-desglose { font-size:.97rem; } }
</style>
"""


def _fmt(monto, moneda: str) -> str:
    # $ normal a propósito: esto se usa solo dentro de las tarjetas HTML
    # (st.markdown con unsafe_allow_html=True), donde el $ nunca tuvo el
    # problema de renderizarse como fórmula — eso solo pasa en st.button.
    simbolo = "US$" if moneda == "USD" else "RD$"
    return f"{simbolo} {monto:,.2f}"


def _desglose_pendiente(filas: list) -> tuple:
    """(aduanas RD$, adicionales RD$, adicionales US$) de lo que falta por pagar en esas filas. Adicionales son
    todos los conceptos menos ADUANAS (misma regla de la trazabilidad, #51). Usa los mismos criterios que «Total
    por pagar» (resumen_pagos): ni expedientes pagados ni conceptos cotejados; aduanas + adicionales = ese total."""
    aduanas = dop = usd = 0.0
    for r in filas:
        if r.get("EstadoEfectivo") == ESTADO_PAGO_PAGADO:
            continue
        cotejados = set(r.get("ConceptosPagados") or [])
        todo = totales_conceptos(r, excluir=cotejados) or {"DOP": 0.0, "USD": 0.0}
        resto = totales_conceptos(r, excluir=cotejados | {tz.CONCEPTO_IMPUESTOS}) or {"DOP": 0.0, "USD": 0.0}
        aduanas += todo["DOP"] - resto["DOP"]
        dop += resto["DOP"]
        usd += resto["USD"]
    return aduanas, dop, usd


def _cabeza_con_desglose(titulo_html: str, desglose: tuple, clase: str = "") -> str:
    """El título y, a su derecha, «Aduanas» y «Adicionales». Una moneda sin montos no se escribe."""
    aduanas, dop, usd = (round(v, 2) for v in desglose)
    adicionales = [f"<b>{_fmt(v, m)}</b>" for v, m in ((dop, "DOP"), (usd, "USD")) if v] or [f"<b>{_fmt(0, 'DOP')}</b>"]
    return (f'<div class="pago-cab{clase}">{titulo_html}<div class="pago-desglose">'
            f'<span>Aduanas: <b>{_fmt(aduanas, "DOP")}</b></span>'
            f'<span>Adicionales: {" y ".join(adicionales)}</span></div></div>')


CATEGORIA_RECIBIDOS = "Recibidos (histórico)"


def _opciones_categoria(activos: pd.DataFrame, historico: pd.DataFrame) -> list:
    """Mismo orden de categorías que usa tránsito (ver CATEGORIAS en sheets_io.py),
    y al final los ya archivados: para cuando el pago se registra después de que
    la carga ya se recibió."""
    disponibles = [c for c in CATEGORIAS
                  if activos is not None and not activos.empty and (activos["Categoria"] == c).any()]
    if historico is not None and not historico.empty:
        disponibles.append(CATEGORIA_RECIBIDOS)
    return disponibles


def _embarques_de_categoria(categoria: str, activos: pd.DataFrame, historico: pd.DataFrame) -> list:
    """BL, Descripción, Cantidad y Llegada de tránsito para elegir de una lista
    — nada de esto se vuelve a teclear. 'llegada_iso' viaja aparte (AAAA-MM-DD)
    para poder guardarla si hay que crear la fila de Pagos desde aquí, antes de
    que la sincronización automática la alcance. Ordenado por BL para que la
    lista sea estable entre refrescos."""
    filas = []
    if categoria == CATEGORIA_RECIBIDOS:
        for _, r in historico.iterrows():
            llegada = (parsear_fecha(r.get(COL_FECHA_LLEGADA_PUERTO, ""))
                      or parsear_fecha(r.get(COL_ETA, "")))
            filas.append({
                "bl": str(r.get(COL_BL, "")).strip(),
                "desc": str(r.get(COL_DESC, "")),
                "cant": str(r.get(COL_CANT, "")),
                "llegada_txt": formato_eta(llegada) if llegada else "—",
                "llegada_iso": llegada.isoformat() if llegada else "",
            })
    else:
        sub = activos[activos["Categoria"] == categoria]
        for _, r in sub.iterrows():
            llegada = fecha_llegada_fila(r)
            if llegada:
                llegada_txt = formato_eta(llegada)
            else:
                # Todavía sin confirmar: se muestra el ETA igual, marcado como
                # estimado, para no dejar la lista en blanco.
                llegada = parsear_fecha(r.get(COL_ETA, ""))
                llegada_txt = f"{formato_eta(llegada)} (ETA, sin confirmar)" if llegada else "sin ETA"
            filas.append({
                "bl": str(r.get(COL_BL, "")).strip(),
                "desc": str(r.get(COL_DESC, "")),
                "cant": str(r.get(COL_CANT, "")),
                "llegada_txt": llegada_txt,
                "llegada_iso": llegada.isoformat() if llegada else "",
            })
    filas = [f for f in filas if f["bl"]]
    filas.sort(key=lambda f: f["bl"])
    return filas


def _bls_sin_sincronizar(activos: pd.DataFrame, historico: pd.DataFrame, pagos_actual: pd.DataFrame) -> tuple:
    """BL (normalizados, ordenados) de tránsito que Pagos todavía no tiene.
    Comparación en memoria contra lo que ya cargó cargar_todo() — cero llamadas
    extra a la API. Solo cuando hay alguno vale la pena pagar el costo de
    sincronizar_pagos_con_transito() (que sí lee y escribe de verdad)."""
    existentes = ({_norm(b) for b in pagos_actual[COL_BL] if str(b).strip()}
                 if pagos_actual is not None and not pagos_actual.empty else set())
    faltan = set()
    for fuente in (activos, historico):
        if fuente is None or fuente.empty:
            continue
        for b in fuente[COL_BL]:
            b = str(b).strip()
            if b and _norm(b) not in existentes:
                faltan.add(_norm(b))
    return tuple(sorted(faltan))


REINTENTO_SYNC_SEG = 60   # el mismo conjunto de BL faltantes no se reintenta antes de esto


def _firma(*valores) -> str:
    """Huella corta de los valores que un formulario muestra como punto de partida.
    Va en la CLAVE de sus widgets: Streamlit conserva lo que el usuario dejó en un
    widget mientras su clave no cambie, aunque el dato del Sheet ya sea otro; con la
    huella en la clave, si el dato cambia nace un widget nuevo con el valor vigente."""
    return hashlib.md5("|".join(str(v) for v in valores).encode("utf-8")).hexdigest()[:8]


# ---------------------------------------------------------------------------
# DASHBOARD (viewer + admin)
# ---------------------------------------------------------------------------
ESTADO_DISPLAY = {"abiertos": "Pendiente", "cerrados": "Pagado", "todos": "Todos"}   # orden del selector Estatus
ESTADO_INICIAL = "abiertos"   # v6.0: la sección abre en lo que se debe; antes abría en Todos


def _aplicar_filtro_kpi(df: pd.DataFrame, filtro: str) -> pd.DataFrame:
    """Los expedientes del Estatus elegido, con el mismo criterio que arma resumen_pagos."""
    if df.empty or filtro == "todos":
        return df
    pagado = df["EstadoEfectivo"] == ESTADO_PAGO_PAGADO
    return df[pagado] if filtro == "cerrados" else df[~pagado]


def _contenedores_pagos(resumen: dict, filtro_activo: str) -> None:
    """Los cuatro contenedores. Pendientes y Pagados fijan el Estatus (el mismo dato que el selector); tocar el que
    ya está activo vuelve al inicial. «Todos» solo se elige en el filtro Estatus."""
    # \\$: dentro de un botón, dos «$» en el mismo texto se dibujarían como fórmula.
    dinero = lambda m, moneda: _fmt(m, moneda).replace("$", "\\$")   # noqa: E731
    total, prom = resumen["total_por_pagar"], resumen["dias_pago_promedio"]
    uno = lambda n: "expediente" if n == 1 else "expedientes"   # noqa: E731
    tb.contenedores("pagos", [
        dict(id="abiertos", titulo="Pendientes", valor=resumen["n_abiertos"], pie=uno(resumen["n_abiertos"]), color="azul",
             activo=filtro_activo == ESTADO_INICIAL, base=True),
        dict(id="promedio", titulo="Promedio de pago", valor=f"{prom:.0f}" if prom is not None else "—", pie="días",
             color="indigo", fijo=True),
        dict(id="cerrados", titulo="Pagados", valor=resumen["n_pagados"], pie=uno(resumen["n_pagados"]), color="verde",
             activo=filtro_activo == "cerrados"),
        dict(id="total", titulo="Total por pagar", valor=dinero(total.get("DOP", 0.0), "DOP"),
             pie=dinero(total.get("USD", 0.0), "USD"), color="marino", doble=True, fijo=True),
    ], tb.alternar("pago_filtro_estado", ESTADO_INICIAL))


# Ícono de cada concepto en la ruta de la fila abierta. Un concepto nuevo sale con el de documento.
ICONO_CONCEPTO = {"ADUANAS": "aduana", "DPH": "grua", "DPW": "grua", "HIT": "grua", "SAN SOUCI": "grua",
                  "TRANSPORTE": "camion", "FLETE": "barco", "ALMACENAJE": "almacen", "VECONINTER": "almacen",
                  "PORTCOLLECT": "dinero", "CARGOS LOCALES": "dinero"}
PASOS_POR_RENGLON = 9   # con más, la ruta se parte en renglones parejos


def _html_ruta_conceptos(r: dict, pagado: bool) -> str:
    """Los conceptos con monto del expediente como pasos de una ruta: verde el ya cotejado
    (Conceptos_Pagados) y azul el que falta; al final, «Pagado», en verde lleno solo si el expediente se pagó. Un concepto vacío no sale."""
    cotejados = set(r.get("ConceptosPagados") or [])
    pasos = []
    for concepto in CONCEPTOS_PAGO:
        valor = a_numero(r.get(concepto, ""))
        if valor is None:
            continue
        listo = pagado or concepto in cotejados
        pasos.append((tz.NOMBRES_CONCEPTO.get(concepto, concepto if len(concepto) <= 4 else concepto.capitalize()),
                      _fmt(valor, MONEDA_CONCEPTO[concepto]), "ok" if listo else "pend",
                      ICONO_CONCEPTO.get(concepto, "documento")))
    fecha = r.get("FechaPagoRealParsed")
    pasos.append(("Pagado", formato_eta(fecha) if pagado and fecha else "", "ok final" if pagado else "no", "dinero"))
    renglones = -(-len(pasos) // PASOS_POR_RENGLON)
    cada = -(-len(pasos) // renglones)     # parejos: «Pagado» no se queda solo en el último
    return "".join(tz.html_ruta_libre(pasos[i:i + cada]) for i in range(0, len(pasos), cada))


def _html_expediente(r: dict, filtro: str) -> str:
    """Un expediente como fila de la tabla. Al abrirla: la ruta de conceptos con sus montos y los demás datos."""
    texto = lambda c: str(r.get(c, "") or "").strip()   # noqa: E731
    bl, desc, cant = texto(COL_BL) or "(sin BL)", texto(COL_DESC), texto(COL_CANT)
    empresa = r.get("EmpresaEfectiva", "") or EMPRESA_ANTILLANA
    llegada = r.get("LlegadaEfectiva")
    # El estado que se muestra es el EFECTIVO: Pagado en cuanto hay fecha de pago real, así se haya
    # tecleado directo en el Sheet.
    pagado = r.get("EstadoEfectivo") == ESTADO_PAGO_PAGADO
    total = r.get("TotalActual") or {}
    # Pagado: el costo FINAL (conceptos + el extra que Logística escribió). Pendiente: lo que falta.
    montos = (r.get("TotalPagado") or total) if pagado else (r.get("TotalPendiente") or total)
    usd, dop = montos.get("USD") or 0.0, montos.get("DOP") or 0.0

    dias = r.get("DiasSinPagar")
    dias = None if dias is None or pd.isna(dias) else int(dias)
    if dias is None:
        cuanto = "" if pagado or not llegada else "Aún no llega" if llegada >= hoy_rd() else "Sin confirmar"
        color = "tb-gris"
    elif pagado:   # días finales, no una alerta
        cuanto, color = ("antes de llegar" if dias < 0 else texto_dias(dias)), ""
    else:
        cuanto, color = texto_dias(dias), ("tb-rojo" if dias >= DIAS_ROJO_PAGOS else "")

    prio = r.get("PrioridadPago")
    if prio is None or pd.isna(prio):
        prioridad = ""
    else:
        clase = " uno" if int(prio) == 1 else "" if color_prioridad(prio) == color_prioridad(1) else " media"
        prioridad = f'<span class="tb-prio{clase}">{int(prio)}</span>'
    fecha_pago = r.get("FechaPagoRealParsed")
    pagado_el = formato_eta(fecha_pago) if fecha_pago else "Pagado"
    if filtro == "cerrados":
        tercera = f'<span class="tb-n">{esc(pagado_el)}</span>'
    elif pagado:
        tercera = '<span class="tb-verde">Pagado</span>'
    else:
        tercera = prioridad

    # pie: la diferencia contra lo saludable, solo si la hubo (es el sobrecosto de ESTE expediente)
    diferencia = ""
    extra = {m: v for m, v in (r.get("MontoExtra") or {}).items() if v is not None and abs(v) > 0.005} if pagado else {}
    if extra:
        rotulo = "Pagado de menos" if sum(extra.values()) < 0 else "Extra pagado de más"
        diferencia = f"{rotulo}: " + " y ".join(_fmt(v, m) for m, v in extra.items())
    n_conceptos = sum(1 for c in CONCEPTOS_PAGO if a_numero(r.get(c, "")) is not None)
    n_cotejados = n_conceptos if pagado else len([c for c in (r.get("ConceptosPagados") or [])
                                                  if a_numero(r.get(c, "")) is not None])
    detalle = ('<div class="tb-det">' + _html_ruta_conceptos(r, pagado)
               + tb.datos_fila([
                   ("Empresa", empresa, True), ("Cantidad", cant),
                   ("Conceptos pagados", f"{n_cotejados} de {n_conceptos}"),
                   ("Fecha saludable", formato_eta(texto(COL_FECHA_SIN_MORA)) if texto(COL_FECHA_SIN_MORA) else "sin fijar"),
                   ("Pagado el", pagado_el if pagado and filtro != "cerrados" else ""),
                   ("Prioridad", int(prio) if prioridad and pagado else ""),
               ], amplia=True) + (f'<div class="tb-aviso">{esc(diferencia)}</div>' if diferencia else "") + "</div>")
    llego = esc(formato_eta(llegada)) if llegada else ""
    monto = lambda v: f"{v:,.2f}" if v else ""   # noqa: E731
    celdas = [
        f'<b class="tb-n">{esc(bl)}</b>', (esc(empresa), "tb-dq"), tercera,
        f'<b>{esc(desc) if desc else ""}</b><small class="tb-cq">{esc(empresa)}</small>',
        (llego, "tb-n"), f'<span class="tb-n {color}">{esc(cuanto) if cuanto else ""}</span>',
        (f"<b>{monto(usd)}</b>", "tb-d tb-n"), (f"<b>{monto(dop)}</b>", "tb-d tb-n"),
    ]
    movil = [
        (f'<b class="tb-n">{esc(bl)}</b>', prioridad if not pagado else f'<span class="tb-verde">{esc(pagado_el)}</span>'),
        (f"<b>{esc(desc) if desc else ''}</b>", ""),
        (f'<span class="tb-gris">{esc(empresa)}</span>', f'<span class="tb-n {color}">{esc(cuanto) if cuanto else ""}</span>'),
        (f'<span class="tb-gris">{f"Llegada {llego}" if llego else ""}</span>',
         " ".join(f'<b class="tb-n">{_fmt(v, m)}</b>' for v, m in ((dop, "DOP"),) if v) or f'<b class="tb-n">{_fmt(usd, "USD")}</b>'),
    ]
    if usd and dop:
        movil.append(("", f'<span class="tb-gris tb-n">{_fmt(usd, "USD")}</span>'))
    return f'<div class="pago-tarjeta">{tb.html_fila("tb-gG", celdas, movil, detalle)}</div>'


def _clave_antiguedad(prio, dias, llegada):
    """Llave de orden para la lista de pagos (menor = más arriba):
    1) con prioridad primero, de menor a mayor número; sin prioridad al final;
    2) dentro de cada nivel, más días sin pagar primero;
    3) sin contador de días (llegada sin confirmar) después de los que sí lo
       tienen, por llegada más antigua. Una carga con 17 días sin prioridad
       queda DEBAJO de una con prioridad 1 aunque lleve menos días."""
    p = int(prio) if prio is not None and not pd.isna(prio) else ORDEN_SIN_PRIORIDAD
    if dias is not None and not pd.isna(dias):
        return (p, 0, -int(dias), 0)
    return (p, 1, 0, llegada.toordinal() if llegada else 10 ** 9)


def _orden_expedientes(filas: list) -> list:
    """Pendientes por antigüedad (_clave_antiguedad) y, después, los pagados del más reciente al más viejo.
    Un pendiente con TODOS sus conceptos cotejados ya no es deuda: va después de los demás pendientes."""
    def llave(r):
        if r.get("EstadoEfectivo") == ESTADO_PAGO_PAGADO:
            f = r.get("FechaPagoRealParsed")
            return (2, -(f.toordinal() if f else 0), 0, 0, 0)
        return (1 if r.get("TodoCotejado") else 0,
                *_clave_antiguedad(r.get("PrioridadPago"), r.get("DiasSinPagar"), r.get("LlegadaEfectiva")))
    llaves = [llave(r) for r in filas]
    return [filas[i] for i in sorted(range(len(filas)), key=llaves.__getitem__)]


def _tabla_antiguedad_pendientes(con_montos: pd.DataFrame, enriquecido: pd.DataFrame, filtro: str, firma: tuple,
                                 es_admin: bool):
    """La tabla de expedientes: qué se debe y cuál lleva más tiempo esperando, por orden de urgencia y no de
    hoja. Con el Estatus en Pagado o Todos, la misma tabla muestra lo ya pagado con su costo final.

    'Días sin pagar' es DiasSinPagar tal cual lo calcula enriquecer_pagos(): corre desde la llegada
    CONFIRMADA en tránsito. Para expedientes cuyo BL no está en tránsito (o sin llegada confirmada) no hay
    contador, así que caen al final de su nivel — nunca un número construido sobre una fecha que nadie verificó.

    Paginada (v5.42): Pagos no se vacía nunca (~40 expedientes al mes) y dibujar todo en cada clic era lo que
    más pesaba de la sección, sobre todo en el celular. Cambiar un filtro vuelve a la primera página."""
    filas = _orden_expedientes(_aplicar_filtro_kpi(con_montos, filtro).to_dict("records"))
    n = tb.filas_a_la_vista("pagos", firma)

    titulo = {"abiertos": "Pendientes por antigüedad", "cerrados": "Pagados", "todos": "Todos los expedientes"}[filtro]
    pendiente = "pagado" if filtro == "cerrados" else "pendiente" if filtro == "abiertos" else ""
    columnas = ["BL", ("Empresa", "tb-dq"), "Pagado el" if filtro == "cerrados" else "Prioridad", "Descripción", "Llegada",
                "Tardó" if filtro == "cerrados" else "Días sin pagar",
                (f"US$ {pendiente}", "tb-d"), (f"RD$ {pendiente}", "tb-d")]
    with st.container(key="tbl_pagos", gap=None):
        # Con «Pagado» no sale: es lo que falta por pagar. Suma TODAS las filas del filtro, no solo las dibujadas.
        arriba = tb.titulo(titulo)
        if filas and filtro != "cerrados":
            arriba = _cabeza_con_desglose(arriba, _desglose_pendiente(filas))
        cabeza = tb.encabezado_tabla("tb-gG", columnas, arriba)
        if not filas:
            st.markdown(cabeza + '<div class="tb-vacio">Ningún expediente coincide con este filtro.</div>', unsafe_allow_html=True)
            return
        st.markdown(cabeza, unsafe_allow_html=True)
        if not es_admin:
            st.markdown("".join(_html_expediente(r, filtro) for r in filas[:n]), unsafe_allow_html=True)
        else:
            for i, r in enumerate(filas[:n]):
                bl = str(r.get(COL_BL, "") or "").strip()
                cerrado = bool(r.get(CERRADO))      # su número de fila es de otra pestaña: la clave lo dice
                clave = clave_fila("cerrado" if cerrado else "pago", bl or "sin_bl", r.get("FilaSheet", i))
                with tb.fila_con_acciones(clave, _html_expediente(r, filtro), horizontal=False):
                    if bl and cerrado:
                        _accion_reabrir(r, clave)
                    elif bl:
                        _acciones_expediente(pagos_abiertos(enriquecido), bl, clave)
                    else:
                        st.caption("Sin BL: no se puede gestionar desde aquí.")

    tb.pie_de_tabla("pagos", len(filas), n)


def _acciones_expediente(enriquecido: pd.DataFrame, bl: str, clave: str):
    """Los tres registros más usados, sin salir de la fila. El formulario es el mismo de abajo, ya con el BL
    elegido; solo se dibuja el que esté abierto."""
    abierta = st.session_state.get("pago_accion")
    actual = abierta[1] if abierta and abierta[0] == clave else None
    formularios = {"pago": ("Registrar pago", form_pago_realizado), "prio": ("Cambiar prioridad", form_prioridad_pago),
                   "salud": ("Fijar fecha saludable", form_sin_mora)}
    with st.container(horizontal=True, horizontal_alignment="center", vertical_alignment="center"):
        for tipo, (rotulo, _) in formularios.items():
            st.button(rotulo, key=f"pago_ab_{tipo}_{clave}", type="secondary" if tipo == "pago" else "tertiary",
                      on_click=_alternar_accion, args=(clave, tipo))
    if actual:
        with st.container(key=f"tbform_{clave}", border=True):
            formularios[actual][1](enriquecido, bl)


def _accion_reabrir(r: dict, clave: str):
    """Lo único que se puede hacer con un expediente cerrado: devolverlo a Pagos (v7.4)."""
    with st.container(horizontal=True, horizontal_alignment="center"):
        st.button("Reabrir expediente", key=f"pago_ab_reab_{clave}", on_click=_alternar_accion, args=(clave, "reab"))
    if st.session_state.get("pago_accion") == (clave, "reab"):
        with st.container(key=f"tbform_{clave}", border=True):
            _form_reabrir(r, clave)


def _form_reabrir(r: dict, clave: str):
    bl, pago = str(r.get(COL_BL, "")).strip(), str(r.get(COL_FECHA_PAGO_REAL, "") or "").strip()
    st.markdown(tb.titulo(f"Reabrir {esc(bl)}"), unsafe_allow_html=True)
    quitar = False
    if r.get("EstadoEfectivo") == ESTADO_PAGO_PAGADO:
        quitar = st.checkbox(f"Quitar la fecha de pago ({formato_eta(pago)}) para que vuelva a Pendiente" if pago else
                             "Quitar «Pagado» para que vuelva a Pendiente", value=True, key=f"reab_quitar_{clave}")
        if not quitar:
            st.caption("Vuelve a Pagos como Pagado y saldrá otra vez entre los listos para cerrar.")
    else:
        st.caption("Vuelve a Pagos con lo que tenía. Escríbele sus montos: sin ellos saldrá otra vez entre los listos para cerrar.")
    if st.button("Devolver a Pagos", type="primary", key=f"reab_ok_{clave}"):
        ok, mensaje = _sio.reabrir_pago(bl, fila_sugerida=r.get("FilaSheet"), quitar_pago=quitar)
        if ok:
            registrar_log("Expediente reabierto", bl, "", f"se quitó la fecha de pago {pago}" if quitar and pago else "")
            st.session_state["pago_accion"] = None
            invalidar_caches()
            avisar_tras_recarga(f"El BL {bl} volvió a Pagos" + (" como Pendiente." if quitar else "."))
            st.rerun()
        else:
            st.error(mensaje)


@st.cache_data(max_entries=4, show_spinner=False)
def _listos_leido(llave: str, hoy, _enriquecido: pd.DataFrame, _activos: pd.DataFrame, _historico: pd.DataFrame) -> list:
    """listos_para_cerrar una vez por lectura (`llave` la identifica) y no en cada clic."""
    return listos_para_cerrar(_enriquecido, _activos, _historico, hoy)


def _cerrar_expedientes(llave: str, enriquecido: pd.DataFrame, activos: pd.DataFrame, historico: pd.DataFrame):
    """Franja «N expedientes listos para cerrar» (v7.4). Mueve filas solo cuando el administrador lo confirma."""
    if not hasattr(_sio, "cerrar_pagos"):      # tras un push, Cloud puede tener la versión anterior de sheets_io
        return
    listos = _listos_leido(llave, hoy_rd(), enriquecido, activos, historico)
    if not listos:
        return
    pagados = sum(m == CIERRE_PAGADO for _, m in listos)
    partes = [t for n, t in ((pagados, f"{pagados} pagados hace {DIAS_CIERRE_PAGADO} días o más"),
                             (len(listos) - pagados, f"{len(listos) - pagados} recibidos hace {DIAS_CIERRE_SIN_CARGOS} días o más, sin cargos")) if n]
    with st.container(key="cierre_pagos", border=True):
        with st.container(horizontal=True, horizontal_alignment="center", vertical_alignment="center"):
            st.markdown(f"**{len(listos)} {'expediente listo' if len(listos) == 1 else 'expedientes listos'} para cerrar:** "
                        + " y ".join(partes) + ".", width="content")
            abierto = st.toggle("Revisar", key="cierre_abierto")
        if not abierto:
            return
        filas = enriquecido.iloc[[i for i, _ in listos]]
        st.dataframe(pd.DataFrame({
            "BL": filas[COL_BL].tolist(), "Empresa": filas["EmpresaEfectiva"].tolist(), "Descripción": filas[COL_DESC].tolist(),
            "Pagado el": [formato_eta(f) if f is not None and not pd.isna(f) else "" for f in filas["FechaPagoRealParsed"]],
            "Motivo": [m for _, m in listos]}), hide_index=True, width="stretch", height=280)
        with st.container(horizontal_alignment="center"):
            st.caption("Pasan a la pestaña «Pagos cerrados» del Sheet. La app los sigue leyendo y se pueden reabrir.", width="content")
            confirmar = st.button(f"Pasar {len(listos)} a «Pagos cerrados»", type="primary", key="btn_cerrar_pagos")
    if confirmar:
        elegidos = [(int(r["FilaSheet"]), _sio.huella_pago(r), m) for r, (_, m) in zip(filas.to_dict("records"), listos)]
        ok, mensaje = _sio.cerrar_pagos(elegidos)
        if ok:
            bls = ", ".join(str(b).strip() for b in filas[COL_BL])
            registrar_log("Expedientes cerrados", "", "", f"{mensaje} Elegidos: {bls}")
            invalidar_caches()
            avisar_tras_recarga(mensaje)
            st.rerun()
        else:
            st.error(mensaje)


def _alternar_accion(clave: str, tipo: str):
    st.session_state["pago_accion"] = None if st.session_state.get("pago_accion") == (clave, tipo) else (clave, tipo)


# ---------------------------------------------------------------------------
# PLAN PARA CAPTURA (solo admin; orden visual, NO se guarda en el Sheet)
# ---------------------------------------------------------------------------
def _titulo_plan_semana() -> str:
    """'Plan de pagos · semana del 5 al 9 de oct' (lunes a viernes de la semana
    en curso; sábado y domingo apuntan ya a la que viene)."""
    hoy = hoy_rd()
    lunes = hoy + timedelta(days=7 - hoy.weekday()) if hoy.weekday() >= 5 else hoy - timedelta(days=hoy.weekday())
    viernes = lunes + timedelta(days=4)
    if lunes.month == viernes.month:
        rango = f"{lunes.day} al {viernes.day} de {MESES_ES_CORTO[viernes.month]}"
    else:
        rango = f"{lunes.day} {MESES_ES_CORTO[lunes.month]} al {viernes.day} {MESES_ES_CORTO[viernes.month]}"
    return f"Plan de pagos · semana del {rango}"


def _por_llegada(bls, llegadas: dict) -> list:
    """Más antigua primero (la que lleva más tiempo esperando). Sin fecha de
    llegada al final. Estable: a igual fecha se respeta el orden recibido."""
    return sorted(bls, key=lambda b: (llegadas.get(b) is None, llegadas.get(b) or 0))


def _plan_agregar(llegadas: dict):
    """Lo que se agrega entra ordenado por llegada (la más antigua arriba) y
    va DESPUÉS de lo que ya estaba: el orden manual que ya armó el admin no
    se toca."""
    plan = st.session_state.setdefault("plan_captura", [])
    nuevos = [b for b in st.session_state.get("plan_agregar_sel", []) if b not in plan]
    plan.extend(_por_llegada(nuevos, llegadas))
    st.session_state["plan_agregar_sel"] = []


def _plan_ordenar(llegadas: dict):
    st.session_state["plan_captura"] = _por_llegada(st.session_state.get("plan_captura", []), llegadas)


def _plan_mover(bl: str, delta: int):
    plan = st.session_state.get("plan_captura", [])
    if bl in plan:
        i = plan.index(bl)
        j = i + delta
        if 0 <= j < len(plan):
            plan[i], plan[j] = plan[j], plan[i]


def _plan_quitar(bl: str):
    plan = st.session_state.get("plan_captura", [])
    if bl in plan:
        plan.remove(bl)


def _plan_vaciar():
    st.session_state["plan_captura"] = []


def _pildora_dias(dias: str) -> str:
    """Los días sin pagar son lo que Finanzas debe ver primero en la captura:
    número en negrita y en rojo, sin fondo, para que destaque sin romper la
    estética de la tabla. Un solo tono para todos: no hay umbral definido de
    qué cuenta como grave."""
    return f'<span class="pago-dias-pildora">{esc(dias)}</span>' if dias != "—" else "—"


def _fecha_corta(d) -> str:
    """'24 sep' (sin año): la tabla de captura tiene que caber entera en pantalla."""
    return f"{d.day:02d} {MESES_ES_CORTO[d.month]}" if d else "—"


def _html_plan(filas: list, titulo: str) -> str:
    total_usd = sum(f["usd_n"] for f in filas)
    total_dop = sum(f["dop_n"] for f in filas)
    cuerpo = "".join(
        "<tr>"
        f"<td class=\"pago-aging-dias\">{i}</td>"
        f"<td>{esc(f['bl'])}</td><td>{esc(f['empresa'])}</td><td>{esc(f['desc'])}</td>"
        f"<td>{esc(f['llegada'])}</td><td>{esc(f['sin_mora'])}</td><td>{_pildora_dias(f['dias'])}</td>"
        f'<td class="pago-monto">{esc(f["usd"])}</td><td class="pago-monto">{esc(f["dop"])}</td></tr>'
        for i, f in enumerate(filas, start=1)
    )
    return (
        _cabeza_con_desglose(f'<div class="pago-plan-titulo">{esc(titulo)}</div>',
                             tuple(sum(f["desglose"][i] for f in filas) for i in range(3)), " plan")
        + '<div class="pago-aging-wrap"><table class="pago-aging pago-plan">'
        "<colgroup><col style=\"width:4%\"><col style=\"width:13%\"><col style=\"width:12%\"><col style=\"width:18%\">"
        "<col style=\"width:8%\"><col style=\"width:8%\"><col style=\"width:8%\"><col style=\"width:14%\"><col style=\"width:15%\"></colgroup>"
        "<thead><tr><th>#</th><th>BL</th><th>Empresa</th><th>Descripción</th><th>Llegada</th>"
        "<th>Sin mora</th><th>Días sin pagar</th><th>Monto total en Dólares</th><th>Monto total en Pesos</th></tr></thead>"
        f"<tbody>{cuerpo}</tbody>"
        f'<tfoot><tr><td colspan="7">Total · {len(filas)} expediente(s)</td>'
        f'<td class="pago-monto">{total_usd:,.2f}</td><td class="pago-monto">{total_dop:,.2f}</td></tr></tfoot>'
        "</table></div>"
    )


def _plan_captura(enriquecido: pd.DataFrame):
    """Lista ordenada a mano de los pendientes que se van a pagar, pensada para
    sacarle una captura y mandarla a Finanzas. Vive SOLO en la sesión del
    navegador (st.session_state): no escribe en el Sheet, no toca fechas ni
    prioridades, y desaparece al recargar o cerrar la página. Toma los datos de
    'enriquecido' completo (no de la vista filtrada) para que cambiar el
    filtro de Empresa o Mes no vacíe el plan. Quien se pague o salga de los
    pendientes mientras tanto sale del plan solo."""
    if enriquecido is None or enriquecido.empty:
        return
    pend = enriquecido[enriquecido["TieneMontos"] & (enriquecido["EstadoEfectivo"] != ESTADO_PAGO_PAGADO)]
    if "TodoCotejado" in pend.columns:   # con todo cotejado ya no hay nada que pagar en el plan
        pend = pend[~pend["TodoCotejado"].astype(bool)]
    pend = pend[pend[COL_BL].astype(str).str.strip() != ""]
    if pend.empty and not st.session_state.get("plan_captura"):
        return
    # Filas como dict y llave de orden por columnas (v5.41): .iloc[i] dentro de la llave armaba tres
    # Series por fila en cada pasada de Pagos. Mismo orden que antes.
    filas_pend = pend.to_dict("records")
    orden = sorted(range(len(filas_pend)), key=[_clave_antiguedad(
        r.get("PrioridadPago"), r.get("DiasSinPagar"), r.get("LlegadaEfectiva")) for r in filas_pend].__getitem__)
    datos = {}
    for i in orden:
        r = filas_pend[i]
        bl = str(r[COL_BL]).strip()
        if bl in datos:
            continue
        total = r.get("TotalPendiente") or r.get("TotalActual") or {}
        usd, dop = total.get("USD") or 0.0, total.get("DOP") or 0.0
        llegada, sin_mora = r.get("LlegadaEfectiva"), r.get("FechaSinMoraParsed")
        dias = r.get("DiasSinPagar")
        datos[bl] = {
            "bl": bl, "empresa": r.get("EmpresaEfectiva", "") or EMPRESA_ANTILLANA,
            "desc": str(r.get(COL_DESC, "") or "").strip(),
            "llegada": _fecha_corta(llegada), "sin_mora": _fecha_corta(sin_mora),
            "dias": "—" if dias is None or pd.isna(dias) else str(int(dias)),
            "llegada_d": llegada, "usd_n": usd, "dop_n": dop, "desglose": _desglose_pendiente([r]),
            "usd": f"{usd:,.2f}" if usd else "—", "dop": f"{dop:,.2f}" if dop else "—",
        }

    plan = [b for b in st.session_state.get("plan_captura", []) if b in datos]
    salieron = len(st.session_state.get("plan_captura", [])) - len(plan)
    st.session_state["plan_captura"] = plan

    # Interruptor y no st.expander: con expanded=bool(plan) el desplegable se
    # cerraba solo al primer cambio de un widget (el plan seguía vacío) y no
    # dejaba agregar nada. El estado de un toggle sí se conserva entre reruns.
    etiqueta = "Plan para captura (orden manual · no se guarda)"
    if plan:
        etiqueta += f" · {len(plan)} en la lista"
    with st.container(key="tbpie_plan"):
        abierto = st.toggle(etiqueta, key="plan_abierto")
    if not abierto:
        return
    with st.container(border=True):
        st.caption("Arma el orden a mano y sácale una captura para Finanzas. Es solo visual: no cambia el "
                   "Sheet, ni fechas, ni prioridades, y se borra al recargar la página.")
        if salieron:
            st.caption(f"{salieron} expediente(s) salieron del plan porque ya no están pendientes.")
        titulo = st.text_input("Título", value=_titulo_plan_semana(), key="plan_titulo")
        captura = st.toggle("Vista de captura (oculta los controles)", key="plan_modo_captura")

        if not captura:
            disponibles = [b for b in datos if b not in plan]
            st.multiselect("Agregar pendientes al plan", disponibles, key="plan_agregar_sel",
                           format_func=lambda b: f"{b} · {datos[b]['desc'][:40] or 'sin descripción'} · {datos[b]['empresa']}",
                           placeholder="Elige uno o varios…")
            llegadas = {b: d["llegada_d"] for b, d in datos.items()}
            c_add, c_ord, c_clear, _ = st.columns([1, 1.4, 1, 1])
            c_add.button("Agregar al plan", on_click=_plan_agregar, args=(llegadas,), type="primary",
                         key="plan_btn_agregar")
            c_ord.button("Ordenar por llegada", on_click=_plan_ordenar, args=(llegadas,), key="plan_btn_ordenar",
                         disabled=len(plan) < 2, help="Pone arriba la que lleva más tiempo desde su llegada.")
            c_clear.button("Vaciar plan", on_click=_plan_vaciar, key="plan_btn_vaciar", disabled=not plan)
            for i, bl in enumerate(plan):
                a, b_, c, d, e = st.columns([0.5, 6, 0.8, 0.8, 0.8], vertical_alignment="center")
                a.markdown(f"**{i + 1}**")
                b_.markdown(f"{esc(bl)} · {esc(datos[bl]['desc'][:50])}")
                c.button("▲", key=f"plan_up_{bl}", on_click=_plan_mover, args=(bl, -1), disabled=i == 0)
                d.button("▼", key=f"plan_dn_{bl}", on_click=_plan_mover, args=(bl, 1), disabled=i == len(plan) - 1)
                e.button("✕", key=f"plan_rm_{bl}", on_click=_plan_quitar, args=(bl,))

        if plan:
            st.markdown(PLAN_CSS + _html_plan([datos[b] for b in plan], titulo), unsafe_allow_html=True)
        elif captura:
            st.info("El plan está vacío: apaga la vista de captura y agrega expedientes.")


# Mismo valor que entrega_provisional.NOMBRE_EP (una prueba lo comprueba). Se repite aquí a
# propósito: pagos.py no debe importar ese módulo al cargarse, para que un fallo de la vista
# nueva nunca tumbe Pagos de embarques (igual que Repuesto y Taller, que se importa al usarse).
_NOMBRE_EP = "Entrega Provisional"


@st.fragment
def _vista_taller(escribe: bool) -> None:
    """Contenido de la pestaña Repuesto y Taller. Un fallo aquí se muestra dentro de su pestaña y
    nunca tumba Pagos de embarques."""
    try:
        from taller import panel_taller
    except Exception as e:  # noqa: BLE001
        st.error(f"La vista de Repuesto y Taller no pudo cargarse: {e}")
        return
    try:
        panel_taller(escribe)
    except Exception as e:  # noqa: BLE001
        st.error(f"Error en la vista de Repuesto y Taller: {e}")


@st.fragment
def _vista_entrega_provisional(es_admin: bool) -> None:
    """Contenido de la pestaña Entrega Provisional, con el mismo aislamiento de fallos."""
    try:
        from entrega_provisional import panel_entrega_provisional
    except Exception as e:  # noqa: BLE001
        st.error(f"La vista de Entrega Provisional no pudo cargarse: {e}")
        return
    try:
        panel_entrega_provisional(es_admin, token_lectura())
    except Exception as e:  # noqa: BLE001
        st.error(f"Error en la vista de Entrega Provisional: {e}")


def _limpiar_filtros_pagos():
    for clave, valor in (("pago_filtro_empresa", "Todas"), ("pago_filtro_mes", "Todos")):
        st.session_state[clave] = st.session_state[clave + "_ult"] = valor
    st.session_state["pago_filtro_estado"] = ESTADO_INICIAL


def mostrar_dashboard_pagos(enriquecido: pd.DataFrame, es_admin: bool = False):
    # Los tres valores se leen ANTES de dibujar los filtros: el número de cada Estatus depende de los otros dos.
    # Filtro de Mes: agrupa por Llegada (LlegadaEfectiva) -- la fecha real de llegada, en vivo desde tránsito
    # cuando el BL tiene match ahí. Las opciones salen de lo que hay con la Empresa elegida. Blindaje contra el
    # atasco: si el mes que había quedado elegido ya no existe en la lista nueva, st.selectbox revienta, así que
    # se resetea a "Todos" ANTES de crear el widget.
    restaurar_filtro("pago_filtro_empresa", ["Todas"] + EMPRESAS_PAGO, "Todas")
    empresa_sel = st.session_state["pago_filtro_empresa"]
    vista = enriquecido if empresa_sel == "Todas" or enriquecido.empty \
        else enriquecido[enriquecido["EmpresaEfectiva"] == empresa_sel]
    llegadas = list(vista["LlegadaEfectiva"]) if "LlegadaEfectiva" in vista.columns else []
    con_llegada = [d is not None and not pd.isna(d) for d in llegadas]
    meses = sorted({(d.year, d.month) for d, hay in zip(llegadas, con_llegada) if hay})
    opciones_mes = ["Todos"] + [f"{MESES_ES_CORTO[m]} {a}" for a, m in meses]
    restaurar_filtro("pago_filtro_mes", opciones_mes, "Todos")
    mes_sel = st.session_state["pago_filtro_mes"]
    if mes_sel != "Todos":
        elegido = meses[opciones_mes.index(mes_sel) - 1]
        vista = vista[[hay and (d.year, d.month) == elegido for d, hay in zip(llegadas, con_llegada)]]
    con_montos = vista[vista["TieneMontos"].astype(bool)] if not vista.empty else vista
    resumen = resumen_pagos(con_montos)
    filtro = st.session_state.get("pago_filtro_estado", ESTADO_INICIAL)
    if filtro not in ESTADO_DISPLAY:
        filtro = ESTADO_INICIAL

    with st.container(key="tbflt_pagos", horizontal=True):
        st.selectbox("Empresa", ["Todas"] + EMPRESAS_PAGO, key="pago_filtro_empresa")
        recordar_filtro("pago_filtro_empresa")
        estatus = selectbox_sincronizado("Estatus", list(ESTADO_DISPLAY), f"pago_filtro_estatus_{filtro}",
                                         ESTADO_DISPLAY.get, filtro)
        if estatus != filtro:
            st.session_state["pago_filtro_estado"] = estatus
            rerun_fragmento()
        st.selectbox("Mes de llegada", opciones_mes, key="pago_filtro_mes")
        recordar_filtro("pago_filtro_mes")
        st.button("Limpiar", key="limpiar_pagos", on_click=_limpiar_filtros_pagos)
        tb.pie_filtros({"pago_filtro_empresa": "Todas", st.session_state[f"pago_filtro_estatus_{filtro}_wk"]: ESTADO_INICIAL,
                        "pago_filtro_mes": "Todos"})

    if mes_sel != "Todos" and not all(con_llegada):
        st.caption(f"{con_llegada.count(False)} expediente(s) de esta selección no tienen Llegada confirmada "
                   "todavía, así que no aparecen bajo ningún mes.")
    if vista.empty:
        st.info("No hay expedientes de Pagos para esta selección.")
        return

    _contenedores_pagos(resumen, filtro)
    if con_montos.empty:
        st.info(f"Hay {len(vista)} expediente(s) en esta selección, pero ninguno tiene montos "
                "cargados todavía. Se muestran aquí solo cuando tengan al menos un concepto lleno.")
        return
    _tabla_antiguedad_pendientes(con_montos, enriquecido, filtro, (empresa_sel, mes_sel, filtro), es_admin)
    if es_admin:
        _plan_captura(pagos_abiertos(enriquecido))


def _celdas_por_revisar(r: dict) -> list:
    """Montos y fechas de un expediente que la app no puede leer, o lee distinto de lo que parece (v7.3). Entrega
    Provisional y Taller ya lo avisaban; aquí un monto escrito como texto dejaba de sumar en silencio."""
    bl, avisos = str(r.get(COL_BL, "")).strip(), []
    for concepto in CONCEPTOS_PAGO:
        texto = str(r.get(concepto, "") or "").strip()
        valor = a_numero(texto)
        if texto and valor is None:
            avisos.append(f"{bl}: «{texto}» en {concepto} no es un número y no se suma.")
        elif re.fullmatch(r"\d+,\d{1,2}", texto):
            avisos.append(f"{bl}: «{texto}» en {concepto} se está leyendo como {valor:,.2f}. Si son miles, corrígelo.")
    for columna, efecto in ((COL_FECHA_PAGO_REAL, " y el expediente sigue Pendiente"), (COL_FECHA_SIN_MORA, "")):
        texto = str(r.get(columna, "") or "").strip()
        fecha = parsear_fecha(texto)
        if texto and fecha is None:
            avisos.append(f"{bl}: «{texto}» en {columna} no es una fecha{efecto}.")
        elif re.match(r"\d{4}-\d{2}-\d{3}", texto):
            avisos.append(f"{bl}: «{texto}» en {columna} se está leyendo como {formato_eta(fecha)}. Corrige la celda.")
        elif fecha and columna == COL_FECHA_PAGO_REAL and fecha > hoy_rd():
            avisos.append(f"{bl}: la fecha de pago ({formato_eta(fecha)}) es futura.")
    return avisos


def _por_revisar(enriquecido: pd.DataFrame, bls_transito: set = frozenset()) -> list:
    """Lo que hay que corregir en la pestaña Pagos. Solo para el administrador: el viewer no puede actuar sobre ello.
    `bls_transito`: llaves de todo lo activo y lo archivado; vacío = no se busca lo que quedó suelto."""
    avisos, filas_de, sueltas = [], {}, []
    for r in enriquecido.to_dict("records"):
        cerrado = bool(r.get(CERRADO))
        avisos += [f"{a} (en «Pagos cerrados»)" if cerrado else a for a in _celdas_por_revisar(r)]
        clave, bl = clave_bl(r.get(COL_BL, "")), str(r.get(COL_BL, "")).strip()
        filas_de.setdefault(clave, (bl, []))[1].append((cerrado, r.get("FilaSheet", "?")))
        if cerrado:
            continue
        if bls_transito and clave not in bls_transito and r["EstadoEfectivo"] != ESTADO_PAGO_PAGADO:
            if r["TieneMontos"]:
                avisos.append(f"{bl}: tiene montos pendientes, pero ese BL ya no está en Tránsito ni en el Histórico. "
                              "Si el BL se corrigió allá, corrígelo también aquí.")
            else:
                sueltas.append(f"{bl} (fila {r.get('FilaSheet', '?')})")
    for bl, filas in filas_de.values():
        vivas = [str(n) for cerrado, n in filas if not cerrado]
        if len(vivas) > 1:
            avisos.append(f"{bl}: está en las filas {', '.join(vivas)}. La app no puede registrar nada en ese BL hasta "
                          "que quede en una sola.")
        elif vivas and len(filas) > 1:
            avisos.append(f"{bl}: está en Pagos (fila {vivas[0]}) y también en «Pagos cerrados». Deja uno solo.")
    if sueltas:
        avisos.append(f"{len(sueltas)} fila(s) sin montos cuyo BL ya no está en Tránsito ni en el Histórico: "
                      + ", ".join(sueltas) + ".")
    cerrables = enriquecido[enriquecido["TodoCotejado"].astype(bool) & (enriquecido["EstadoEfectivo"] != ESTADO_PAGO_PAGADO)]
    for bl in cerrables[COL_BL]:
        avisos.append(f"{bl}: todos sus conceptos están cotejados pero no tiene fecha de pago. Sigue Pendiente y ya no "
                      "suma al total; pon su Fecha_PagoRealizado para cerrarlo.")
    for bl, nombres in zip(enriquecido[COL_BL], enriquecido["ConceptosNoReconocidos"]):
        avisos += [f"{bl}: «{t}» en Conceptos_Pagados no se reconoce y se sigue contando como pendiente; revisa la "
                   "ortografía." for t in (nombres or [])]
    for bl, empresa in zip(enriquecido[COL_BL], enriquecido["EmpresaEfectiva"]):
        if empresa not in EMPRESAS_PAGO:
            avisos.append(f"{bl}: la empresa «{empresa}» no se reconoce; solo se ve con «Todas».")
    return avisos


@st.cache_data(max_entries=4, show_spinner=False)
def _por_revisar_leido(llave: str, hoy, _enriquecido: pd.DataFrame, _activos: pd.DataFrame, _historico: pd.DataFrame) -> list:
    """_por_revisar una vez por lectura (`llave` la identifica) y no en cada clic: recorre celda por celda todo Pagos."""
    bls = {clave_bl(b) for d in (_activos, _historico) if not d.empty for b in d[COL_BL]} - {""}
    return _por_revisar(_enriquecido, bls)


# ---------------------------------------------------------------------------
# FORMULARIOS (solo admin)
# ---------------------------------------------------------------------------
def form_registrar_conceptos(enriquecido: pd.DataFrame, activos: pd.DataFrame, historico: pd.DataFrame):
    st.markdown(tb.titulo("Registrar / editar conceptos de un expediente"), unsafe_allow_html=True)
    st.caption("Esta lista sale de tránsito, que solo trackea Antillana Comercial. Para Tecnicaribe o "
              "Motor Ibérico, agrega la fila directo en la pestaña Pagos del Sheet (BL, Empresa, "
              "Descripción, Cantidad y Llegada a mano) y luego edítala aquí si quieres usar el resto "
              "de estos formularios sobre ella.")

    categorias_disp = _opciones_categoria(activos, historico)
    if not categorias_disp:
        st.info("Todavía no hay embarques en tránsito ni en el histórico para elegir.")
        return

    categoria = st.selectbox("Categoría", categorias_disp, key="pago_categoria_sel")
    embarques = _embarques_de_categoria(categoria, activos, historico)
    if not embarques:
        st.info(f"No hay embarques con BL en '{categoria}'.")
        return

    etiquetas = [f"{e['bl']} · {e['desc'][:40] or 'sin descripción'} · {e['cant']} · Llegada: {e['llegada_txt']}"
                for e in embarques]
    idx = st.selectbox("Expediente", range(len(embarques)), format_func=lambda i: etiquetas[i],
                       key="pago_expediente_sel")
    elegido = embarques[idx]
    bl = elegido["bl"]

    # El cruce con la fila de Pagos usa la misma llave normalizada con la que
    # guardar_pago ubica la fila al escribir: si aquí se comparara el texto exacto,
    # un BL con otra mayúscula se mostraba como «expediente nuevo» (formulario en
    # blanco) y al guardar se escribía ENCIMA de la fila existente.
    fila_existente = None
    if not enriquecido.empty:
        coincidencias = enriquecido[enriquecido[COL_BL].map(clave_bl) == clave_bl(bl)]
        if not coincidencias.empty:
            fila_existente = coincidencias.iloc[0]
            if fila_existente.get(CERRADO):
                st.info("Este expediente está en «Pagos cerrados». Reábrelo para registrarle cargos.")
                _form_reabrir(fila_existente.to_dict(), clave_fila("reab_lista", bl, fila_existente.get("FilaSheet")))
                return
    if fila_existente is None:
        st.caption("Expediente nuevo en Pagos — todavía sin conceptos registrados.")
    else:
        st.caption("Este expediente ya tiene conceptos registrados; los valores de abajo son los actuales.")
        tiene_match_transito = clave_bl(bl) in ({clave_bl(b) for b in activos[COL_BL]}
                                                | {clave_bl(b) for b in historico[COL_BL]})
        llegada_mostrada = fila_existente.get("LlegadaEfectiva")
        with st.expander(f"Llegada: {formato_eta(llegada_mostrada) if llegada_mostrada else '—'} · corregir"):
            if tiene_match_transito:
                st.caption("Este BL tiene un embarque coincidente en tránsito: la fecha se toma en "
                          "vivo de ahí. Corregirla aquí no tiene efecto — corrige el ETA o la "
                          "confirmación de llegada directamente en Tránsito.")
            else:
                st.caption("Este BL no tiene ningún embarque coincidente en tránsito: esta es la "
                          "única forma de fijar o corregir su fecha de llegada.")
            nueva_llegada = st.date_input("Fecha de llegada", value=llegada_mostrada or hoy_rd(),
                                          format="DD/MM/YYYY", key=f"corr_llegada_{bl}",
                                          disabled=tiene_match_transito)
            if st.button("Corregir fecha de llegada", key=f"btn_corr_llegada_{bl}",
                        disabled=tiene_match_transito):
                ok, mensaje = guardar_pago(bl, {}, llegada=nueva_llegada.isoformat(),
                                           sello_esperado=fila_existente.get(COL_ACTUALIZACION))
                if ok:
                    registrar_log("Corrección de llegada en Pagos", bl, "", nueva_llegada.isoformat())
                    invalidar_caches()
                    avisar_tras_recarga(f"Fecha de llegada corregida para el BL {bl}.")
                    st.rerun()
                else:
                    st.error(mensaje)

    valores_previos = {c: fila_existente.get(c, "") for c in CONCEPTOS_PAGO} if fila_existente is not None else {}
    seleccionados_previos = [c for c in CONCEPTOS_PAGO if str(valores_previos.get(c, "")).strip()]

    # Empresa no sale de tránsito (ese concepto no existe ahí) — la fija
    # Logística a mano, cada vez. Sin default automático: "Elige..." obliga a
    # una decisión consciente en vez de asumir Antillana solo porque el
    # expediente vino del selector de tránsito.
    empresa_previa = str(fila_existente.get(COL_EMPRESA, "")).strip() if fila_existente is not None else ""
    opciones_empresa = ["— Elige —"] + EMPRESAS_PAGO
    idx_empresa = opciones_empresa.index(empresa_previa) if empresa_previa in opciones_empresa else 0
    # La huella de lo que hay HOY en el Sheet va en la clave de los campos: si
    # alguien cambia un monto o agrega un concepto directo en el Sheet, el
    # formulario se rearma con esos valores. Antes se quedaba con los que tenía al
    # abrirse y «Guardar conceptos» devolvía el Sheet a los valores viejos (y
    # vaciaba el concepto agregado por fuera) sin avisar.
    huella = _firma(empresa_previa, *(valores_previos.get(c, "") for c in CONCEPTOS_PAGO))
    empresa_elegida = st.selectbox("Empresa (a quién se le debe este expediente)", opciones_empresa,
                                   index=idx_empresa, key=f"pago_empresa_sel_{bl}__{huella}")

    conceptos_aplican = st.multiselect(
        "Conceptos que aplican a este expediente (deja fuera los que no apliquen — vacío no es cero)",
        CONCEPTOS_PAGO, default=seleccionados_previos, key=f"pago_conceptos_sel_{bl}__{huella}",
        placeholder="Elige uno o varios…",
    )

    montos = {}
    if conceptos_aplican:
        cols = st.columns(2)
        for i, concepto in enumerate(conceptos_aplican):
            moneda = MONEDA_CONCEPTO[concepto]
            valor_previo = a_numero(valores_previos.get(concepto, "")) or 0.0
            with cols[i % 2]:
                # Un monto negativo solo puede venir tecleado en el Sheet (un ajuste o
                # un dedazo). Con mínimo 0 fijo, abrir ese expediente aquí lanzaba una
                # excepción y tumbaba todo lo que va debajo del tablero de Pagos.
                montos[concepto] = st.number_input(
                    f"{concepto} ({moneda})", min_value=0.0 if valor_previo >= 0 else None,
                    value=float(valor_previo),
                    step=100.0, key=f"pago_monto_{concepto}_{bl}__{huella}",
                )

    if st.button("Guardar conceptos", type="primary", key="btn_guardar_conceptos"):
        if not bl:
            st.error("Falta el BL.")
            return
        if empresa_elegida == "— Elige —":
            st.error("Selecciona a qué empresa se le debe este expediente antes de guardar.")
            return
        # Los conceptos NO seleccionados se guardan vacíos a propósito: "no
        # aplica" no es lo mismo que "cero", y así solo se suma lo que de
        # verdad tiene el expediente.
        datos = {c: (montos[c] if c in conceptos_aplican else "") for c in CONCEPTOS_PAGO}
        referencia = {COL_DESC: elegido["desc"], COL_CANT: elegido["cant"],
                     COL_PAGO_LLEGADA: elegido["llegada_iso"]}
        ok, mensaje = guardar_pago(bl, datos, empresa=empresa_elegida, referencia=referencia,
                                   sello_esperado=(fila_existente.get(COL_ACTUALIZACION)
                                                   if fila_existente is not None else None))
        if ok:
            registrar_log("Conceptos de pago guardados", bl, "", ", ".join(conceptos_aplican) or "(ninguno)")
            invalidar_caches()
            avisar_tras_recarga(f"Conceptos guardados para el BL {bl}.")
            st.rerun()
        else:
            st.error(mensaje)


def _elegir_expediente(enriquecido: pd.DataFrame, clave: str, bl: str = None) -> str:
    """El BL de la fila abierta (`bl`) o, en los formularios del pie, el que se elija de la lista."""
    if bl is not None:
        return bl
    return st.selectbox("Expediente (BL)", sorted(enriquecido[COL_BL].astype(str).str.strip().unique()), key=clave)


def form_sin_mora(enriquecido: pd.DataFrame, bl_fila: str = None):
    """Fecha límite saludable de pago, a criterio de Logística. Ya no calcula
    ni guarda montos — el total sale en vivo de los conceptos."""
    st.markdown(tb.titulo("Registrar fecha saludable (SIN MORA)"), unsafe_allow_html=True)
    en_fila = "_fila" if bl_fila else ""   # la misma pantalla puede tener este formulario dos veces

    if enriquecido.empty:
        st.info("Todavía no hay expedientes con conceptos registrados.")
        return

    bl = _elegir_expediente(enriquecido, "sel_bl_sin_mora", bl_fila)
    fila = enriquecido[enriquecido[COL_BL].astype(str).str.strip() == bl].iloc[0]

    ya_registrado = str(fila.get(COL_FECHA_SIN_MORA, "")).strip()
    corregir = False
    if ya_registrado:
        st.info(f"Ya registrado: {formato_eta(ya_registrado)}.")
        corregir = st.checkbox("Corregir fecha", key=f"corregir_sin_mora_{bl}{en_fila}")
        if not corregir:
            return

    # Clave por expediente y por lo que hoy dice el Sheet: con una clave fija, la fecha
    # elegida para un BL seguía puesta al pasar al siguiente. Al corregir se parte de la registrada.
    fecha = st.date_input("Fecha límite saludable de pago", value=parsear_fecha(ya_registrado) or hoy_rd(),
                          format="DD/MM/YYYY",
                          key=f"fecha_sin_mora_{bl}{'__' + _firma(ya_registrado) if ya_registrado else ''}{en_fila}")

    if st.button("Confirmar", type="primary", key=f"btn_sin_mora{en_fila}"):
        ok, mensaje = registrar_sin_mora(bl, fecha, sobrescribir=corregir)
        if ok:
            registrar_log("Fecha saludable registrada", bl, "", fecha.isoformat())
            invalidar_caches()
            avisar_tras_recarga(f"Fecha saludable guardada para el BL {bl}: {formato_eta(fecha)}.")
            st.rerun()
        else:
            st.error(mensaje)


def form_pago_realizado(enriquecido: pd.DataFrame, bl_fila: str = None):
    """Fecha real de pago + el EXTRA pagado de más sobre los conceptos
    originales (0 si no hubo diferencia) — lo escribe Logística a mano, no se
    calcula solo. Marca el expediente como Pagado."""
    st.markdown(tb.titulo("Registrar Pago Realizado"), unsafe_allow_html=True)
    en_fila = "_fila" if bl_fila else ""

    if enriquecido.empty:
        st.info("Todavía no hay expedientes con conceptos registrados.")
        return

    bl = _elegir_expediente(enriquecido, "sel_bl_pago_real", bl_fila)
    fila = enriquecido[enriquecido[COL_BL].astype(str).str.strip() == bl].iloc[0]

    total = totales_conceptos(fila)
    if total is None:
        st.warning("Este expediente no tiene ningún concepto con monto todavía.")
        return
    st.caption(f"Total de los conceptos: {_fmt(total['USD'], 'USD')} · {_fmt(total['DOP'], 'DOP')}. "
              "El extra que pongas abajo se le suma a esto para mostrar el costo final.")

    ya_registrado = str(fila.get(COL_FECHA_PAGO_REAL, "")).strip()
    corregir = False
    if ya_registrado:
        st.info(f"Ya registrado: {formato_eta(ya_registrado)}.")
        corregir = st.checkbox("Corregir fecha y/o extra", key=f"corregir_pago_real_{bl}{en_fila}")
        if not corregir:
            return

    extra_previo_usd = a_numero(fila.get(COL_PAGOREAL_USD, "")) or 0.0
    extra_previo_dop = a_numero(fila.get(COL_PAGOREAL_DOP, "")) or 0.0
    # Clave por expediente (y por lo que hoy dice el Sheet): con claves fijas, la
    # fecha y el extra tecleados para un BL seguían puestos al elegir el siguiente,
    # y un «Confirmar» le grababa a ese otro expediente un sobrecosto que no era suyo.
    sufijo = f"{bl}__{_firma(ya_registrado, extra_previo_usd, extra_previo_dop)}{en_fila}"
    # Al corregir se parte de la fecha registrada: con la de hoy, cambiar solo el extra le movía la fecha al pago.
    fecha = st.date_input("Fecha en que se pagó", value=parsear_fecha(ya_registrado) or hoy_rd(), format="DD/MM/YYYY",
                          key=f"fecha_pago_real_{sufijo}")
    c1, c2 = st.columns(2)
    # Un extra negativo ('pagado de menos') solo se escribe a mano en el Sheet. Si ya
    # lo hay, el campo lo muestra y lo deja conservar: con mínimo 0 fijo, abrir la
    # corrección de ese expediente lanzaba una excepción (valor por debajo del mínimo).
    extra_usd = c1.number_input("Extra pagado de más (USD) — 0 si no hubo diferencia",
                                min_value=0.0 if extra_previo_usd >= 0 else None,
                                value=float(extra_previo_usd), step=100.0,
                                key=f"extra_usd_pago_real_{sufijo}")
    extra_dop = c2.number_input("Extra pagado de más (DOP) — 0 si no hubo diferencia",
                                min_value=0.0 if extra_previo_dop >= 0 else None,
                                value=float(extra_previo_dop), step=100.0,
                                key=f"extra_dop_pago_real_{sufijo}")

    if st.button("Confirmar", type="primary", key=f"btn_pago_real{en_fila}"):
        extra = {"USD": extra_usd, "DOP": extra_dop}
        ok, mensaje = registrar_pago_realizado(bl, fecha, extra, sobrescribir=corregir)
        if ok:
            registrar_log("Pago Realizado registrado", bl, "",
                         f"{fecha.isoformat()} · extra {_fmt(extra_usd, 'USD')} · {_fmt(extra_dop, 'DOP')}")
            invalidar_caches()
            avisar_tras_recarga(f"Pago registrado: el BL {bl} quedó como Pagado.")
            st.rerun()
        else:
            st.error(mensaje)


def form_estado_pago(enriquecido: pd.DataFrame):
    st.markdown(tb.titulo("Marcar estado (Pendiente / Pagado)"), unsafe_allow_html=True)
    if enriquecido.empty:
        st.info("No hay expedientes registrados.")
        return
    opciones = sorted(enriquecido[COL_BL].astype(str).str.strip().unique())
    bl = st.selectbox("Expediente (BL)", opciones, key="sel_bl_estado")
    fila = enriquecido[enriquecido[COL_BL].astype(str).str.strip() == bl].iloc[0]
    actual = str(fila.get(COL_ESTADO_PAGO, "")).strip() or ESTADO_PAGO_PENDIENTE
    if str(fila.get(COL_FECHA_PAGO_REAL, "")).strip():
        st.caption("Este expediente tiene fecha de pago real; seguirá como Pagado hasta borrar "
                   "esa fecha en el Sheet.")
    estado = st.radio("Estado", [ESTADO_PAGO_PENDIENTE, ESTADO_PAGO_PAGADO],
                      # Solo 'Pagado' (sin importar mayúsculas) preselecciona Pagado; antes un
                      # 'pendiente' en minúsculas en el Sheet dejaba marcado Pagado por defecto.
                      index=1 if _norm(actual) == _norm(ESTADO_PAGO_PAGADO) else 0,
                      key=f"radio_estado_pago_{bl}__{_firma(actual)}")
    if st.button("Guardar estado", type="primary", key="btn_estado_pago"):
        ok, mensaje = marcar_estado_pago(bl, estado)
        if ok:
            registrar_log("Estado de pago actualizado", bl, "", estado)
            invalidar_caches()
            avisar_tras_recarga(f"Estado del BL {bl}: {estado}.")
            st.rerun()
        else:
            st.error(mensaje)


def form_prioridad_pago(enriquecido: pd.DataFrame, bl_fila: str = None):
    """Prioridad de pago (1 = pagar primero; entero libre hasta PRIORIDAD_MAX). Es exactamente
    la misma columna 'Prioridad' de la pestaña Pagos del Sheet: lo que se guarde
    aquí se ve allá y viceversa — esto solo evita abrir el Sheet para cambiarla."""
    st.markdown(tb.titulo("Fijar prioridad de pago"), unsafe_allow_html=True)
    en_fila = "_fila" if bl_fila else ""
    if enriquecido.empty:
        st.info("No hay expedientes registrados.")
        return
    bl = _elegir_expediente(enriquecido, "sel_bl_prioridad", bl_fila)
    fila = enriquecido[enriquecido[COL_BL].astype(str).str.strip() == bl].iloc[0]
    actual = fila.get("PrioridadPago")
    tiene_actual = actual is not None and not pd.isna(actual)
    st.caption(f"Prioridad actual: {int(actual)}." if tiene_actual
               else "Sin prioridad asignada todavía.")
    sufijo = f"{bl}__{_firma(actual if tiene_actual else '')}{en_fila}"
    numero = st.number_input("Prioridad (1 = pagar primero)",
                             min_value=1, max_value=PRIORIDAD_MAX, step=1,
                             value=int(actual) if tiene_actual else 1, key=f"num_prio_{sufijo}")
    quitar = st.checkbox("Quitar prioridad", key=f"quitar_prio_{sufijo}")
    if st.button("Guardar prioridad", type="primary", key=f"btn_prioridad{en_fila}"):
        nueva = None if quitar else int(numero)
        ok, mensaje = fijar_prioridad_pago(bl, nueva)
        if ok:
            registrar_log("Prioridad de pago actualizada", bl, "",
                          f"Prioridad {nueva}" if nueva else "Prioridad quitada")
            invalidar_caches()
            avisar_tras_recarga(f"Prioridad del BL {bl}: {nueva}." if nueva else f"Prioridad quitada al BL {bl}.")
            st.rerun()
        else:
            st.error(mensaje)


# ---------------------------------------------------------------------------
# PANEL PRINCIPAL — lo único que app.py necesita llamar
# ---------------------------------------------------------------------------
@st.fragment   # v5.47: filtrar aquí no recalcula las otras pestañas
def _panel_embarques(datos: dict, es_admin: bool):
    """Pestaña «Embarques» de Estatus de Pagos (la vista de siempre)."""
    datos = lectura_vigente(datos)
    if datos.get("vacia"):   # Google no respondió y no hay lectura anterior: el aviso ya está arriba
        return
    activos = datos.get("activos", pd.DataFrame())
    historico = datos.get("historico", pd.DataFrame())
    df_pagos = datos.get("pagos", pd.DataFrame())

    # Sincronización automática: solo admin (los viewers nunca deben disparar
    # escrituras), y solo cuando la comparación en memoria encuentra un BL de
    # tránsito que Pagos todavía no tiene — así la mayoría de las veces esto no
    # cuesta ninguna llamada extra a la API.
    #
    # Freno: el mismo conjunto de BL faltantes se intenta una vez y no se repite
    # antes de REINTENTO_SYNC_SEG. Sin él, si la escritura fallaba (cuota de Google)
    # o la lectura siguiente no reflejaba las filas nuevas, CADA corrida volvía a
    # escribir y a recargar: la página quedaba dando vueltas y gastando cuota.
    escribe = es_admin and not datos.get("error")   # con una lectura vieja no se escribe nada por cuenta propia
    faltan = _bls_sin_sincronizar(activos, historico, df_pagos) if escribe else ()
    if faltan:
        previo = st.session_state.get("pagos_sync_intento")
        reciente = bool(previo) and previo[0] == faltan and (time.time() - previo[1]) < REINTENTO_SYNC_SEG
        if reciente:
            st.warning(f"{len(faltan)} BL de tránsito todavía no aparecen en Pagos. "
                       f"Se reintentará solo en menos de un minuto; si sigue igual, revisa la pestaña "
                       f"'Pagos' del Sheet. ({previo[2]})")
        else:
            ok, mensaje = sincronizar_pagos_con_transito(activos, historico)
            st.session_state["pagos_sync_intento"] = (faltan, time.time(), mensaje)
            if ok:
                invalidar_caches()
                st.rerun()
            else:
                st.warning(f"No se pudo sincronizar Pagos con tránsito automáticamente: {mensaje}")

    # Igualar la celda Llegada con el ETA de Tránsito: mismo criterio (solo
    # admin, solo si la comparación en memoria encuentra diferencias). Cada
    # conjunto de diferencias se intenta UNA vez por sesión: si la lectura
    # posterior no las refleja (formato de celda raro), no entra en bucle.
    if escribe:
        cambios = llegadas_desfasadas(pagos_abiertos(df_pagos), activos, historico)
        firma = tuple(sorted((bl, f.isoformat()) for bl, f in cambios))
        if cambios and st.session_state.get("pagos_llegada_intentada") != firma:
            st.session_state["pagos_llegada_intentada"] = firma
            ok, mensaje = igualar_llegadas_pagos(cambios)
            if ok:
                invalidar_caches()
                st.rerun()
            else:
                st.warning(f"No se pudo igualar la Llegada de Pagos con Tránsito: {mensaje}")

    enriquecido = _enriquecer_pagos_cacheado(df_pagos, activos, historico, hoy_rd())

    mostrar_dashboard_pagos(enriquecido, es_admin)

    if not es_admin:
        return

    if escribe:
        _cerrar_expedientes(datos["hora"].isoformat(), enriquecido, activos, historico)

    # Los registros por lista, al pie: los tres más usados también están dentro de cada fila. Un expediente cerrado se
    # reabre antes de cambiarlo, así que no sale en esas listas.
    abiertos = pagos_abiertos(enriquecido)
    with st.container(key="tbmas_pagos"):
        with st.expander("Registrar y corregir expedientes"):
            with st.expander("Registrar / editar conceptos de un expediente"):
                form_registrar_conceptos(enriquecido, activos, historico)
            with st.expander("Registrar fecha saludable (SIN MORA)"):
                form_sin_mora(abiertos)
            with st.expander("Registrar Pago Realizado"):
                form_pago_realizado(abiertos)
            with st.expander("Marcar estado (Pendiente/Pagado)"):
                form_estado_pago(abiertos)
            with st.expander("Fijar prioridad de pago"):
                form_prioridad_pago(abiertos)
            sin_emp = pagos_sin_empresa(pagos_abiertos(df_pagos), activos, historico)
            with st.expander(f"Revisión: expedientes sin Empresa ({len(sin_emp)})"):
                if sin_emp.empty:
                    st.caption("Todos los expedientes de Pagos tienen Empresa.")
                else:
                    st.caption("Solo lectura, no escribe nada. Una Empresa en blanco cuenta como Antillana Comercial. "
                               "'Cambiar': Tránsito asigna otra empresa. 'Confirmar': es Antillana, solo falta "
                               "escribirla. 'Revisar': Tránsito no la conoce o el BL ya no está allí. "
                               "Corrígelo en el Sheet, en la columna Empresa.")
                    st.dataframe(sin_emp, hide_index=True, width="stretch")
                    st.download_button("Descargar CSV", lambda: sin_emp.to_csv(index=False).encode("utf-8-sig"), on_click="ignore",
                                       file_name="pagos_sin_empresa.csv", mime="text/csv", key="dl_pagos_sin_empresa")
    if not enriquecido.empty:
        tb.datos_por_revisar("pagos_datos", _por_revisar_leido(datos["hora"].isoformat(), hoy_rd(), enriquecido, activos, historico))


@st.fragment
def panel_pagos(datos: dict, es_admin: bool, taller_escribe=None):
    """Estatus de Pagos con una pestaña por origen: Embarques, Entrega Provisional y, si Taller
    está configurado, Repuesto y Taller. Las pestañas cambian en el navegador, sin ida y vuelta al
    servidor (con el desplegable «Origen» cada cambio esperaba una pasada completa y la pantalla
    vieja quedaba atenuada ~0.5-1 s). Costo: las tres vistas se calculan en cada interacción
    (datos en caché). taller_escribe: None = Taller no disponible; True/False = disponible, y si el
    rol puede escribir en él."""
    st.markdown(encabezado_html("Estatus de Pagos", "pagos", hoy_rd().year), unsafe_allow_html=True)
    st.markdown(tz.CSS + DESGLOSE_CSS, unsafe_allow_html=True)   # la ruta de conceptos de cada fila
    nombres = ["Embarques", _NOMBRE_EP] + ([NOMBRE_TALLER] if taller_escribe is not None else [])
    with st.container(key="tbtabs_pagos"):   # el CSS oculta ahí los logos y el título repetidos de cada pestaña
        pestanas = st.tabs(nombres)
    with pestanas[0]:
        _panel_embarques(datos, es_admin)
    with pestanas[1]:
        _vista_entrega_provisional(es_admin)
    if taller_escribe is not None:
        with pestanas[2]:
            _vista_taller(bool(taller_escribe))
