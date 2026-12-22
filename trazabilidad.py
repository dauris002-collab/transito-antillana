"""
trazabilidad.py - Trazabilidad del expediente y liquidación manual (v5.45, DECISIONS #51)

Cada embarque muestra una ruta curva de círculos numerados (Llegada, Declaración, Impuestos o Entrega
Provisional, Adicionales, Almacén) que termina en el estatus «Liquidado» / «Sin liquidar» (v5.52).

- Impuestos y Adicionales salen de Pagos (y, para Impuestos, también de Entrega Provisional).
  Solo se LEEN. No se muestran montos.
- «Liquidado» es un cotejo MANUAL: no se deriva de los pagos ni de la recepción en almacén.
  Se guarda en `Fecha_Liquidado` de la fila del embarque (pestaña de categoría o
  'Recibido (Mes)'). Con fecha = liquidado; sin fecha = sin liquidar.

Capa: como entrega_provisional.py, importa de sheets_io y logica solo nombres que ya existían,
para que un push no pueda tumbar la app con ImportError (CONTEXT.md, 17 nov 2026). Por eso
COL_FECHA_LIQUIDADO se repite aquí (una prueba comprueba que coincide con sheets_io) y la
escritura vive en este módulo.
"""

from __future__ import annotations

from functools import lru_cache
from html import escape

import pandas as pd
import streamlit as st

import sheets_io as sio
from sheets_io import (
    COL_ACTUALIZACION, COL_ACTUALIZADO_POR, COL_BL, COL_ESTADO_PAGO, COL_ETA, COL_FECHA_LLEGADA_PUERTO,
    COL_FECHA_PAGO_REAL, COL_LLEGO, CONCEPTOS_PAGO, ESTADO_PAGO_PAGADO, RECIBIDO_SHEET,
    a_numero, es_llego_si, hoy_rd, invalidar_caches, parsear_fecha, registrar_log,
)
from logica import clave_bl, conceptos_cotejados
from ui_encabezado import avisar_tras_recarga

COL_FECHA_LIQUIDADO = "Fecha_Liquidado"
CONCEPTO_IMPUESTOS = "ADUANAS"      # los demás conceptos de Pagos son «Adicionales»


_clave = lru_cache(maxsize=50_000, typed=True)(clave_bl)   # los mismos BL se normalizan en cada recarga


# ---------------------------------------------------------------------------
# REGLAS (puras)
# ---------------------------------------------------------------------------
def _hay(d) -> bool:
    return d is not None and not pd.isna(d)


def _texto_celda(valor) -> str:
    if valor is None or (not isinstance(valor, str) and pd.isna(valor)):
        return ""
    return str(valor).strip()


def liquidacion_de(fila):
    """(fecha, texto_ilegible). Una celda con algo que no es fecha («SI», «ok») NO cuenta como
    liquidado y se devuelve aparte para avisar."""
    texto = _texto_celda(fila.get(COL_FECHA_LIQUIDADO, ""))
    if not texto:
        return None, ""
    fecha = parsear_fecha(texto)
    return (fecha, "") if fecha else (None, texto)


def fechas_liquidacion(df: pd.DataFrame) -> list:
    """[date|None] de cada fila. Lee solo esa columna: convertir la tabla entera costaba más."""
    if COL_FECHA_LIQUIDADO not in df.columns:
        return [None] * len(df)
    return [liquidacion_de({COL_FECHA_LIQUIDADO: v})[0] for v in df[COL_FECHA_LIQUIDADO]]


def cargos_por_bl(df_pagos, entregas=(), bls=None) -> dict:
    """{clave_bl: {"impuestos": True|False|None, "ep": bool, "adicionales": [(concepto, pagado)]}}.

    Un concepto está pagado si está cotejado (Conceptos_Pagados) o si el expediente está Pagado
    (mismo criterio que Estatus de Pago). Si el BL aparece en más de un sitio, algo solo cuenta
    como pagado cuando TODOS lo dan por pagado: el error cae del lado de mostrar pendiente.
    `entregas` = [(bl, pagada, fecha_limite)] de Entrega Provisional (son impuestos a crédito).
    `bls` limita el cálculo a esos BL (los que se van a dibujar): Pagos crece cada mes."""
    impuestos, adicionales = {}, {}
    if df_pagos is not None and bls is not None and not df_pagos.empty:
        pedidos = {_clave(b) for b in bls}
        df_pagos = df_pagos[[_clave(b) in pedidos for b in df_pagos[COL_BL]]]
    registros = [] if df_pagos is None or df_pagos.empty else df_pagos.to_dict("records")
    for r in registros:
        clave = _clave(r.get(COL_BL, ""))
        if not clave:
            continue
        pagado_todo = (_texto_celda(r.get(COL_ESTADO_PAGO)).lower() == ESTADO_PAGO_PAGADO.lower()
                       or parsear_fecha(r.get(COL_FECHA_PAGO_REAL, "")) is not None)
        cotejados = set(conceptos_cotejados(r)[0])
        for concepto in CONCEPTOS_PAGO:
            monto = a_numero(r.get(concepto, ""))
            if not monto and concepto not in cotejados:
                continue
            pagado = pagado_todo or concepto in cotejados
            if concepto == CONCEPTO_IMPUESTOS:
                impuestos[clave] = impuestos.get(clave, True) and pagado
            else:
                de_bl = adicionales.setdefault(clave, {})
                de_bl[concepto] = de_bl.get(concepto, True) and pagado
    en_entrega = set()
    for bl, _pagada, _limite in entregas:   # con entrega provisional se despacha: verde, pagada o no
        clave = _clave(bl)
        if not clave:
            continue
        en_entrega.add(clave)
        impuestos[clave] = True
    return {
        clave: {"impuestos": impuestos.get(clave), "ep": clave in en_entrega,
                "adicionales": [(c, adicionales[clave][c]) for c in CONCEPTOS_PAGO
                                if c in adicionales.get(clave, {})]}
        for clave in set(impuestos) | set(adicionales)
    }


@st.cache_data(max_entries=4, show_spinner=False)
def _entregas_de(llave: str, _df, hoy) -> list:
    """[(bl, pagada, limite)] de Entrega Provisional. `llave` identifica la lectura."""
    from entrega_provisional import enriquecer_ep
    df, _ = enriquecer_ep(_df, hoy)
    return [(r.BL, bool(r.Pagado), r.Limite) for r in df.itertuples()]


def leer_cargos(datos: dict, bls=None) -> tuple:
    """(cargos, aviso). Un fallo de Entrega Provisional no tumba la vista: se avisa que
    Impuestos puede estar incompleto."""
    entregas, aviso = [], ""
    try:
        from entrega_provisional import cargar_ep
        token = str(datos.get("token") or datos.get("hora") or "")
        lectura = cargar_ep(token)
        if lectura["error"]:
            aviso = "No se pudo leer Entrega Provisional: el estado de Impuestos puede estar incompleto."
        elif lectura["existe"]:
            entregas = _entregas_de(f"{token}|{lectura['hora'].isoformat()}", lectura["df"], hoy_rd())
    except Exception:  # noqa: BLE001
        aviso = "No se pudo leer Entrega Provisional: el estado de Impuestos puede estar incompleto."
    return cargos_por_bl(datos.get("pagos"), entregas, bls), aviso


def pendientes_de(cargo) -> list:
    """Lo que Pagos / Entrega Provisional todavía dan por pendiente."""
    if not cargo:
        return []
    faltan = ["IMPUESTOS"] if cargo["impuestos"] is False else []
    return faltan + [c for c, pagado in cargo["adicionales"] if not pagado]


# ---------------------------------------------------------------------------
# PRESENTACIÓN
# ---------------------------------------------------------------------------
CSS = """
<style>
div[class*="st-key-tzcard_"] { background:#fff; border-radius:18px !important; border-color:#E2E8F0 !important;
    padding:0 !important; gap:0 !important; }
div[class*="st-key-tzcard_"] [data-testid="stMarkdownContainer"] { overflow:visible; margin-bottom:0 !important; }
.tz-cuerpo { padding:15px 22px 14px; }
.tz-bl { font-size:0.98rem; font-weight:800; color:#0F172A; overflow-wrap:anywhere; line-height:1.4; }
.tz-sub { font-size:0.83rem; font-weight:500; color:#64748B; }
.tz-sub .ojo { color:#92400E; font-weight:800; } .tz-sub .mal { color:#B42318; font-weight:800; }
.tz-ruta { position:relative; height:166px; margin-top:6px; }
.tz-cur { position:absolute; left:0; top:0; width:100%; height:166px; overflow:visible; }
.tz-cur path { fill:none; stroke-width:3; stroke:#CBD5E1; stroke-dasharray:7 6; vector-effect:non-scaling-stroke; }
.tz-cur path.h { stroke:#86C9A4; stroke-dasharray:none; }
.tz-nd { position:absolute; width:0; height:0; z-index:2; }
.tz-nd[open] { z-index:40; }
.tz-nd::before { display:none; }
.tz-nx { display:block; list-style:none; cursor:default; }
details.tz-nd > summary.tz-nx { cursor:pointer; user-select:none; }
details.tz-nd > summary.tz-nx::-webkit-details-marker { display:none; }
.tz-nx b { position:absolute; left:-17px; top:-17px; box-sizing:border-box; width:34px; height:34px; border-radius:50%;
    display:flex; align-items:center; justify-content:center; border:2.4px solid #CBD5E1; background:#fff; color:#94A3B8;
    font-size:0.9rem; font-weight:800; -webkit-print-color-adjust:exact; print-color-adjust:exact; }
.tz-nt { position:absolute; left:0; transform:translateX(-50%); text-align:center; white-space:nowrap; font-size:0.8rem;
    font-weight:700; line-height:1.3; color:#94A3B8; }
.tz-nd.up .tz-nt { bottom:22px; } .tz-nd.dn .tz-nt { top:22px; }
.tz-nt i { font-style:normal; display:block; }
.tz-nt small { display:block; font-size:0.72rem; font-weight:500; color:#64748B; min-height:1em; }
.tz-nt .tz-fl { display:inline-block; font-size:0.7rem; transition:transform .15s; }
.tz-nd[open] .tz-fl { transform:rotate(180deg); }
.tz-nd.ok b { background:#2E9B63; border-color:#2E9B63; color:#fff; } .tz-nd.ok .tz-nt { color:#1F7A4D; }
.tz-nd.falta b { background:#FEF3F2; border-color:#C0261B; color:#C0261B; } .tz-nd.falta .tz-nt { color:#B42318; }
.tz-nd.amb b { background:#FFFAEB; border-color:#F2A93B; color:#92400E; } .tz-nd.amb .tz-nt { color:#92400E; }
.tz-nd.fin b { border-style:dashed; border-color:#F0A9A2; color:#B42318; } .tz-nd.fin .tz-nt { color:#B42318; }
.tz-sg { position:absolute; left:-32px; width:64px; box-sizing:border-box; text-align:center; background:#2F80E0; color:#fff;
    border-radius:6px; padding:1px 0; font-size:0.62rem; font-weight:800; text-decoration:none; white-space:nowrap;
    -webkit-print-color-adjust:exact; print-color-adjust:exact; }
.tz-nd.dn .tz-sg { top:-40px; } .tz-nd.up .tz-sg { top:24px; }
.tz-pop { position:absolute; z-index:30; top:26px; left:0; transform:translateX(-50%); width:max-content; min-width:250px;
    max-width:86vw; background:#fff; border:1px solid #E2E8F0; border-radius:12px; padding:11px 14px;
    box-shadow:0 10px 28px rgba(15,23,42,0.16); }
.tz-pt { font-size:0.66rem; font-weight:800; letter-spacing:0.09em; text-transform:uppercase; color:#94A3B8; margin-bottom:7px; }
.tz-pl { display:grid; grid-template-columns:1fr 1fr; gap:5px 20px; font-size:0.8rem; font-weight:700; }
.tz-pl span { white-space:nowrap; } .tz-pl .ok { color:#1F7A4D; } .tz-pl .falta { color:#B42318; }
.tz-aviso { font-size:0.82rem; font-weight:600; color:#991B1B; margin:8px 0 0; }
div[class*="st-key-tzacc_"], div[class*="st-key-tzpie_"] { border-top:1px solid #EEF2F6; padding:10px 18px 14px; }
/* Fila de acciones del admin: una franja suave y controles pequeños; el botón es un tinte, no un bloque azul */
div[class*="st-key-tzacc_"] { background:#F8FAFC; border-radius:0 0 17px 17px; padding:8px 18px 10px; }
div[class*="st-key-tzacc_"] [data-testid="stWidgetLabel"] p { font-size:0.7rem; font-weight:600; color:#94A3B8; }
div[class*="st-key-tzacc_"] [data-baseweb="input"], div[class*="st-key-tzacc_"] [data-testid="stSelectbox"] div:has(> input) {
    min-height:34px !important; background:#fff !important; border:1px solid #E2E8F0 !important; border-radius:8px !important;
    font-size:0.85rem; }
div[class*="st-key-tzacc_"] input { font-size:0.85rem; padding-top:0; padding-bottom:0; }
div[class*="st-key-tzacc_"] [data-testid="stSelectbox"] div:has(> input) { height:34px; }
div[class*="st-key-tzacc_"] [data-testid="stSelectbox"] input, div[class*="st-key-tzacc_"] [data-testid="stSelectbox"] button { height:32px; }
div[class*="st-key-tzacc_"] button[data-testid="stBaseButton-primaryFormSubmit"] {
    min-height:34px; padding:0 14px; background:#fff !important; color:#1D6FC4 !important; border:1px solid #BFD8F3 !important;
    border-radius:8px; font-size:0.85rem; font-weight:600; box-shadow:none; }
div[class*="st-key-tzacc_"] button[data-testid="stBaseButton-primaryFormSubmit"]:hover {
    background:#EEF5FD !important; border-color:#8FBBEA !important; color:#1D6FC4 !important; }
div[class*="st-key-tzacc_"] [data-testid="stPopover"] button { min-height:34px; background:transparent; border:1px solid transparent;
    color:#64748B; font-size:0.85rem; font-weight:600; box-shadow:none; }
div[class*="st-key-tzacc_"] [data-testid="stPopover"] button:hover { background:#EEF2F6; color:#334155; }
@media (max-width:760px) {
    .tz-cuerpo { padding:12px 14px 14px; }
    .tz-ruta { height:auto; display:flex; flex-direction:column; margin-top:12px; }
    .tz-cur { display:none; }
    .tz-nd { position:relative; left:auto !important; top:auto !important; width:auto; height:auto; margin-bottom:16px; z-index:auto; }
    .tz-nd[open] { z-index:40; }
    .tz-nd:last-child { margin-bottom:0; }
    .tz-nd + .tz-nd::before { display:block; content:""; position:absolute; left:15.5px; top:-16px; height:16px;
        border-left:3px solid #CBD5E1; }
    .tz-nd.h::before { border-color:#86C9A4; }
    .tz-nx { display:flex; align-items:center; gap:12px; min-height:34px; }
    .tz-nx b { position:static; flex:none; }
    .tz-nt { position:static !important; transform:none; text-align:left; display:flex; align-items:baseline; gap:8px;
        white-space:normal; }
    .tz-nt i, .tz-nt small { display:inline; min-height:0; }
    .tz-sg { position:static !important; margin-left:auto; width:auto; padding:1px 8px; }
    .tz-pop { left:46px; right:0; top:calc(100% + 2px); transform:none; width:auto; min-width:0; max-width:none; }
}
@media (max-width:640px) {
    /* fecha | destino en un renglón; confirmar | «Más» en el siguiente */
    div[class*="st-key-tzacc_"] { position:relative; }
    div[class*="st-key-tzacc_"] [data-testid="stForm"] [data-testid="stHorizontalBlock"] { flex-direction:row; flex-wrap:wrap; gap:8px;
        align-items:flex-end; }
    div[class*="st-key-tzacc_"] [data-testid="stForm"] [data-testid="stColumn"] { min-width:0 !important; flex:1 1 100% !important; }
    div[class*="st-key-tzacc_"] [data-testid="stForm"] [data-testid="stColumn"]:has([data-testid="stDateInput"]):has(+ [data-testid="stColumn"] [data-testid="stSelectbox"]) {
        flex:1 1 calc(42% - 8px) !important; }
    div[class*="st-key-tzacc_"] [data-testid="stForm"] [data-testid="stColumn"]:has([data-testid="stSelectbox"]) {
        flex:1 1 calc(58% - 8px) !important; }
    div[class*="st-key-tzacc_"] [data-testid="stForm"] [data-testid="stColumn"]:has([data-testid="stFormSubmitButton"]) {
        flex:0 0 calc(68% - 8px) !important; }
    div[class*="st-key-tzacc_"] [data-testid="stColumn"]:has([data-testid="stPopover"]) {
        position:absolute; right:18px; bottom:14px; width:30% !important; min-width:0 !important; flex:none !important; }
}
</style>
"""

NOMBRES_CONCEPTO = {
    "TRANSPORTE": "Transporte", "FLETE": "Flete", "GESTION ADUANAL": "Gestión aduanal",
    "CARGOS LOCALES": "Cargos locales", "ALMACENAJE": "Almacenaje", "SAN SOUCI": "San Souci",
    "PORTCOLLECT": "PortCollect", "VECONINTER": "Veconinter",
}
MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")

# Ruta curva: seis nodos a lo ancho (en % del ancho), alternando abajo/arriba. La altura (px) es fija, así que
# la curva no se deforma al cambiar el ancho de la tarjeta.
RUTA_X = (7, 22, 38, 56, 75, 93)
RUTA_Y = (104, 62, 104, 62, 104, 62)
RUTA_ALTO = 166


def _nodo(i: int, estado: str, nombre: str, valor: str = "", titulo: str = "", marca: bool = False,
          detalle: str = "", previo_ok: bool = False) -> str:
    """Un nodo de la ruta: círculo numerado (✓ si está listo), nombre y dato. Con `detalle`, se abre al tocarlo."""
    clases = f'tz-nd {"dn" if i % 2 == 0 else "up"} {estado}{" h" if previo_ok else ""}'
    estilo = f'style="left:{RUTA_X[i]}%;top:{RUTA_Y[i]}px"'
    ayuda = f' title="{escape(titulo)}"' if titulo else ""
    flecha = ' <span class="tz-fl">⌄</span>' if detalle else ""
    dato = f"<small{ayuda}>{escape(valor)}{flecha}</small>" if valor else ""
    siguiente = '<u class="tz-sg">Siguiente</u>' if marca else ""
    cuerpo = (f'<b>{"✓" if estado == "ok" else i + 1}</b>'
              f'<span class="tz-nt"><i class="tz-ti">{escape(nombre)}</i>{dato}</span>{siguiente}')
    if detalle:
        return f'<details class="{clases}" {estilo}><summary class="tz-nx">{cuerpo}</summary>{detalle}</details>'
    return f'<div class="{clases}" {estilo}><div class="tz-nx">{cuerpo}</div></div>'


def _paso_fecha(nombre: str, fecha, texto: str = "", titulo: str = "") -> tuple:
    """(estado, valor, título) de un hito con fecha: listo si la tiene; si no, gris y sin palabras."""
    if _hay(fecha):
        return "ok", f"{fecha.day:02d} {MESES[fecha.month - 1]}", f"{fecha:%d/%m/%Y}"
    if texto:
        return "ok", texto, titulo
    return "no", "", ""


def _paso_adicionales(conceptos) -> tuple:
    """(estado, valor, detalle): sin adicionales, ✓ y nada más; con ellos, «N de M» y el detalle al abrir."""
    if not conceptos:
        return "ok", "", ""
    pagados = sum(1 for _, pagado in conceptos if pagado)
    estado = "ok" if pagados == len(conceptos) else "amb" if pagados else "falta"
    lista = "".join(
        f'<span class="{"ok" if pagado else "falta"}">{"✓" if pagado else "○"} {escape(NOMBRES_CONCEPTO.get(c, c))}</span>'
        for c, pagado in conceptos)
    cuenta = f"{pagados} de {len(conceptos)}"
    return estado, cuenta, f'<div class="tz-pop"><div class="tz-pt">Adicionales · {cuenta}</div><div class="tz-pl">{lista}</div></div>'


def html_cinta(llegada, declaracion, almacen, cargo, tipo_recepcion: str = "", fecha_liquidado=None,
               siguiente: str = "") -> str:
    """La ruta del embarque: Llegada → Declaración → Impuestos (o Entrega Provisional) → Adicionales → Almacén →
    Liquidado / Sin liquidar. `siguiente` ("Declaración" o "Almacén") marca el paso que el administrador puede dar."""
    cargo = cargo or {"impuestos": None, "adicionales": []}
    if cargo.get("ep"):                 # entrega provisional: verde sin texto de pago (puede no estar pagada)
        impuestos = ("Entrega Provisional", "ok", "", "")
    elif cargo["impuestos"] is None:    # sin ADUANAS en Pagos: gris; el ✓ sale al pagarse
        impuestos = ("Impuestos", "no", "", "")
    elif cargo["impuestos"]:
        impuestos = ("Impuestos", "ok", "Pagado", "")
    else:
        impuestos = ("Impuestos", "falta", "", "")
    est_ad, val_ad, detalle = _paso_adicionales(cargo["adicionales"])
    tipo = _texto_celda(tipo_recepcion)
    if _hay(fecha_liquidado):
        final = ("Liquidado", "ok", f"{fecha_liquidado:%d/%m/%Y}", "")
    else:
        final = ("Sin liquidar", "fin", "", "")
    pasos = [("Llegada", *_paso_fecha("Llegada", llegada)), ("Declaración", *_paso_fecha("Declaración", declaracion)),
             (impuestos[0], impuestos[1], impuestos[2], impuestos[3]), ("Adicionales", est_ad, val_ad, ""),
             ("Almacén", *_paso_fecha("Almacén", almacen, tipo, "No entró a almacén propio")), final]
    curvas, nodos = [], []
    for i, (nombre, estado, valor, titulo) in enumerate(pasos):
        previo_ok = i > 0 and pasos[i - 1][1] == "ok"
        if i:
            x0, x1 = RUTA_X[i - 1] * 10, RUTA_X[i] * 10
            xm = (x0 + x1) / 2
            clase = ' class="h"' if previo_ok else ""
            curvas.append(f'<path{clase} d="M{x0},{RUTA_Y[i - 1]} C{xm:g},{RUTA_Y[i - 1]} '
                          f'{xm:g},{RUTA_Y[i]} {x1},{RUTA_Y[i]}"/>')
        nodos.append(_nodo(i, estado, nombre, valor, titulo, marca=(nombre == siguiente and estado == "no"),
                           detalle=detalle if nombre == "Adicionales" else "", previo_ok=previo_ok))
    return (f'<div class="tz-ruta"><svg class="tz-cur" viewBox="0 0 1000 {RUTA_ALTO}" preserveAspectRatio="none" '
            f'aria-hidden="true">{"".join(curvas)}</svg>{"".join(nodos)}</div>')


def html_tarjeta(bl: str, detalles, fecha_liquidado, llegada, declaracion, almacen, cargo,
                 tipo_recepcion: str = "", estancia: dict = None, insignia: str = "", avisos=(),
                 siguiente: str = "") -> str:
    """La tarjeta de un embarque: BL y detalles, y debajo la ruta de pasos con el estatus al final.
    `estancia` (carga todavía en puerto o aeropuerto) = {"notas": [(texto, "" | "ojo" | "mal")]}.
    `avisos` ya vienen escapados."""
    partes = [escape(t) for t in (_texto_celda(d) for d in detalles) if t]
    for texto, nivel in (estancia or {}).get("notas", ()):
        partes.append(f'<span class="{nivel}">{escape(texto)}</span>')
    sub = "".join(f" · {p}" for p in partes)
    return (f'<div class="tz-cuerpo">'
            f'<div class="tz-bl">{escape(bl) if bl else "(sin BL)"} {insignia}<span class="tz-sub">{sub}</span></div>'
            f'{html_cinta(llegada, declaracion, almacen, cargo, tipo_recepcion, fecha_liquidado, siguiente)}'
            + "".join(f'<div class="tz-aviso">⚠ {a}</div>' for a in avisos)
            + '</div>')


# ---------------------------------------------------------------------------
# ESCRITURA
# ---------------------------------------------------------------------------
# getattr: tras un push, Community Cloud puede conservar la versión vieja de sheets_io (CONTEXT.md, 17 nov).
@sio._con_manejo_apierror
@getattr(sio, "_sin_repetir", lambda f: f)
@getattr(sio, "_escritura", lambda f: f)
def fijar_liquidacion(bl: str, hoja: str, fecha, fila_sugerida=None, sello_esperado=None):
    """Escribe (o borra, con fecha=None) Fecha_Liquidado en la fila del embarque. `hoja` es la
    pestaña de categoría o 'Recibido (Mes)'. Solo toca esa celda y los dos sellos."""
    if st.session_state.get("rol") != "admin":
        return False, "Solo un administrador puede marcar la liquidación."
    ws = sio.get_worksheet(hoja)
    if ws is None:
        return False, f"No existe la pestaña '{hoja}'."
    fila, error = sio._localizar_fila(ws, bl, fila_sugerida)
    if error:
        return False, error
    headers = getattr(sio, "_encabezados", lambda w: sio._headers(w.title))(ws)
    actual = {sio._norm_encabezado(k): v for k, v in sio._leer_fila(ws, fila, headers).items()}
    conflicto = sio._conflicto_sello(actual, sello_esperado)
    if conflicto:
        return False, conflicto

    def _celda(columna):
        return actual.get(sio._norm_encabezado(columna), "")

    if hoja != RECIBIDO_SHEET and not es_llego_si(_celda(COL_LLEGO)):
        return False, "Este embarque todavía no tiene la llegada confirmada."
    if fecha is not None:
        previa = parsear_fecha(_celda(COL_FECHA_LIQUIDADO))
        if previa:
            return False, f"Ya está liquidado el {previa:%d/%m/%Y}. Pulsa ↻ Actualizar."
        llegada = parsear_fecha(_celda(COL_FECHA_LLEGADA_PUERTO)) or parsear_fecha(_celda(COL_ETA))
        if fecha > hoy_rd():
            return False, "La fecha de liquidación no puede ser futura."
        if llegada and fecha < llegada:
            return False, f"La liquidación no puede ser anterior a la llegada ({llegada:%d/%m/%Y})."

    headers = sio._asegurar_columnas(ws, [COL_FECHA_LIQUIDADO, COL_ACTUALIZACION, COL_ACTUALIZADO_POR])
    peticiones = sio._peticiones_celdas(fila, headers, {
        COL_FECHA_LIQUIDADO: fecha.isoformat() if fecha else "",
        COL_ACTUALIZACION: sio.marca_ahora(),
        COL_ACTUALIZADO_POR: sio.usuario_actual(),
    })
    sio._con_reintento(lambda: ws.batch_update(peticiones, value_input_option="RAW"))
    return True, ""


def control_liquidacion(fila, clave: str, hoja: str, categoria: str, cargo) -> None:
    """Marcar / quitar «Liquidado» (solo se dibuja para el administrador)."""
    bl = str(fila.get(COL_BL, "")).strip()
    if not bl:
        return
    fecha, ilegible = liquidacion_de(fila)
    sello = _texto_celda(fila.get(COL_ACTUALIZACION))

    def _guardar(nueva):
        ok, mensaje = fijar_liquidacion(bl, hoja, nueva, fila_sugerida=fila.get("FilaSheet"),
                                        sello_esperado=sello)
        if not ok:
            st.error(mensaje)
            return
        registrar_log("Liquidado" if nueva else "Liquidación quitada", bl, categoria,
                      nueva.isoformat() if nueva else f"estaba {fecha.isoformat()}")
        invalidar_caches()
        avisar_tras_recarga(f"BL {bl}: liquidado el {nueva:%d/%m/%Y}." if nueva
                            else f"BL {bl}: quedó sin liquidar.")
        st.rerun()

    with st.expander("Quitar liquidado" if fecha else "✅ Marcar como liquidado"):
        if fecha:
            st.caption(f"Liquidado el {fecha:%d/%m/%Y}. Quítalo solo si se marcó por error.")
            if st.button("Quitar liquidado", key=f"liq_quitar_{clave}"):
                _guardar(None)
            return
        if ilegible:
            st.warning(f"La celda {COL_FECHA_LIQUIDADO} dice «{ilegible}», que no es una fecha. "
                       "Al marcar aquí se reemplaza.")
        faltan = pendientes_de(cargo)
        if faltan:
            st.warning("Todavía figura pendiente: " + ", ".join(faltan) + ".")
        with st.form(f"form_liq_{clave}", border=False):
            c1, c2 = st.columns([1, 1.6], vertical_alignment="bottom")
            nueva = c1.date_input("Fecha de liquidación", value=hoy_rd(), format="DD/MM/YYYY",
                                  key=f"fliq_{clave}")
            enviar = c2.form_submit_button("Marcar como liquidado", width="stretch")
        if enviar:
            _guardar(nueva)
