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
    a_numero, ahora_rd, es_llego_si, hoy_rd, invalidar_caches, parsear_fecha, registrar_log,
)
from logica import clave_bl, conceptos_cotejados
from ui_encabezado import avisar_tras_recarga
from ui_tablero import ICONOS, mascara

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


def huella_cargos(datos: dict) -> str:
    """Identifica las lecturas de las que sale `leer_cargos`: mientras no cambie, el resultado sería el mismo."""
    token = str(datos.get("token") or datos.get("hora") or "")
    try:
        from entrega_provisional import cargar_ep
        ep = cargar_ep(token)
        return f"{datos.get('hora')}|{token}|{datos.get('error')}|{ep['hora']}|{ep['error']}"
    except Exception:  # noqa: BLE001 - sin huella no hay caché, y leer_cargos avisa del fallo
        return f"{datos.get('hora')}|{token}|{datos.get('error')}|{ahora_rd()}"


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
        if lectura["existe"] and len(lectura["df"]):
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
# Íconos de los seis pasos, en orden (el número de cada <b> queda para lectores de pantalla y para copiar).
_ICONOS_RUTA = ("barco", "documento", "aduana", "dinero", "almacen", "listo")
CSS = """
<style>
.tz-ruta { position:relative; height:166px; margin:16px auto 0; max-width:1180px; }
.tz-cur { position:absolute; left:0; top:0; width:100%; height:166px; overflow:visible; }
.tz-cur path { fill:none; stroke-width:2; stroke:#C7CDD6; stroke-dasharray:7 6; vector-effect:non-scaling-stroke; }
.tz-cur path.h { stroke:#86C9A4; stroke-dasharray:none; }
.tz-nd { position:absolute; width:0; height:0; z-index:2; }
.tz-nd[open] { z-index:40; }
.tz-nd::before { display:none; }
.tz-nx { display:block; list-style:none; cursor:default; }
details.tz-nd > summary.tz-nx { cursor:pointer; user-select:none; }
details.tz-nd > summary.tz-nx::-webkit-details-marker { display:none; }
.tz-nx b { position:absolute; left:-20px; top:-20px; box-sizing:border-box; width:40px; height:40px; border-radius:50%;
    display:flex; align-items:center; justify-content:center; border:1.5px solid #C9D3DE; background:#fff; color:#94A1B0;
    font-size:0 !important; -webkit-print-color-adjust:exact; print-color-adjust:exact; }
.tz-nx b::before { content:""; width:20px; height:20px; background:currentColor; -webkit-mask:var(--ic) center/contain no-repeat;
    mask:var(--ic) center/contain no-repeat; }
__ICONOS__
.tz-nt { position:absolute; left:0; transform:translateX(-50%); text-align:center; white-space:nowrap; font-size:0.94rem;
    font-weight:600; line-height:1.25; color:#5B6675; }
.tz-nd.up .tz-nt { bottom:27px; } .tz-nd.dn .tz-nt { top:27px; }
.tz-nd.up:has(.tz-sg) .tz-nt { bottom:46px; }
.tz-nt i { font-style:normal; display:block; }
.tz-nt small { display:block; font-size:0.875rem; font-weight:400; color:#5B6675; min-height:1em; }
.tz-nt .tz-fl { display:inline-block; font-size:0.8rem; transition:transform .15s; }
.tz-nd[open] .tz-fl { transform:rotate(180deg); }
.tz-nd.ok .tz-nt, .tz-nd.falta .tz-nt, .tz-nd.amb .tz-nt { color:#0F1B2D; }
.tz-nd.ok b { background:#E4F3EA; border-color:#E4F3EA; color:#1F7A4D; }
.tz-nd.falta b { border-color:#C22A40; color:#B4233A; box-shadow:0 0 0 5px #FBE4E7; }
.tz-nd.amb b { border-color:#D9A521; color:#8A5A00; box-shadow:0 0 0 5px #FDF3DC; }
.tz-nd.med b { border-color:#3E9A68; color:#1F7A4D; } .tz-nd.med .tz-nt { color:#0F1B2D; }
.tz-nd.pend b { border-color:#BFD3EA; color:#1F5FA8; }
.tz-ruta.libre .tz-nt { font-weight:400; } .tz-ruta.libre .tz-nt small { font-size:1rem; font-weight:600; color:#0F1B2D; font-variant-numeric:tabular-nums; }
.tz-nd.falta small { color:#B4233A; font-weight:600; } .tz-nd.amb small { color:#8A5A00; font-weight:600; }
.tz-sg { position:absolute; left:-40px; width:80px; box-sizing:border-box; text-align:center; color:#5B6675;
    font-size:0.875rem; text-decoration:none; white-space:nowrap; }
.tz-nd.dn .tz-sg { top:46px; } .tz-nd.up .tz-sg { bottom:27px; }
.tz-pop { position:absolute; z-index:30; top:30px; left:0; transform:translateX(-50%); width:max-content; min-width:250px;
    max-width:86vw; background:#fff; border:1px solid #E2E8F0; border-radius:12px; padding:11px 14px;
    box-shadow:0 10px 28px rgba(15,23,42,0.16); }
.tz-pt { font-size:0.875rem; font-weight:600; color:#5B6675; margin-bottom:6px; }
.tz-pl { display:grid; grid-template-columns:1fr 1fr; gap:5px 20px; font-size:0.94rem; font-weight:600; }
.tz-nd.final b { background:#1F7A4D; border-color:#1F7A4D; color:#fff; }
.tz-ruta.libre .tz-nd.final .tz-nt, .tz-ruta.libre .tz-nd.final .tz-nt small { color:#1F7A4D; font-weight:600; }
.tz-pl span { white-space:nowrap; } .tz-pl .ok { color:#1F7A4D; } .tz-pl .falta { color:#B4233A; }
.tz-mini { width:11rem; height:2.1rem; display:block; margin:0 auto; overflow:visible; }
div[class*="st-key-tzacc_"] [data-testid="stForm"] { padding:0; border:0; }
div[class*="st-key-tzacc_"] [data-testid="stWidgetLabel"] p { font-size:0.875rem; color:#5B6675; font-weight:400; }
div[class*="st-key-tzacc_"] [data-testid="stPopover"] button { min-height:2.75rem; background:transparent; border:0; color:#1C69BE;
    font-weight:600; box-shadow:none; }
div[class*="st-key-tzacc_"] [data-testid="stPopover"] button:hover { background:#F1F6FC; }
@media (max-width:780px) {
    .tz-ruta { height:auto; display:flex; flex-direction:column; margin-top:10px; }
    .tz-cur { display:none; }
    .tz-nd { position:relative; left:auto !important; top:auto !important; width:auto; height:auto; margin-bottom:16px; z-index:auto; }
    .tz-nd[open] { z-index:40; }
    .tz-nd:last-child { margin-bottom:0; }
    .tz-nd + .tz-nd::before { display:block; content:""; position:absolute; left:18px; top:-16px; height:16px;
        border-left:2px dashed #C7CDD6; }
    .tz-nd.h::before { border-color:#86C9A4; border-left-style:solid !important; }
    .tz-nx { display:flex; align-items:center; gap:14px; min-height:38px; }
    .tz-nx b { position:static; flex:none; width:38px; height:38px; }
    .tz-nt { position:static !important; transform:none; text-align:left; display:flex; align-items:baseline; gap:8px; flex:1;
        justify-content:space-between; white-space:normal; font-size:1rem; }
    .tz-nt i, .tz-nt small { display:inline; min-height:0; } .tz-nt small { font-size:0.94rem; }
    .tz-sg { position:static !important; margin-left:auto; width:auto; }
    .tz-pop { left:46px; right:0; top:calc(100% + 2px); transform:none; width:auto; min-width:0; max-width:none; }
}
@media (max-width:640px) {
    /* fecha | destino en un renglón; confirmar y «Más» debajo */
    div[class*="st-key-tzacc_"], div[class*="st-key-tzacc_"] > div, div[class*="st-key-tzacc_"] [data-testid="stForm"] { width:100% !important; }
    div[class*="st-key-tzacc_"] [data-testid="stForm"] [data-testid="stElementContainer"]:has([data-testid="stDateInput"]),
    div[class*="st-key-tzacc_"] [data-testid="stForm"] [data-testid="stElementContainer"]:has([data-testid="stSelectbox"]) {
        flex:1 1 calc(50% - 8px) !important; width:auto !important; min-width:0; }
    div[class*="st-key-tzacc_"] [data-testid="stForm"] [data-testid="stElementContainer"]:has([data-testid="stFormSubmitButton"]) {
        flex:1 1 100% !important; }
    div[class*="st-key-tzacc_"] [data-testid="stFormSubmitButton"], div[class*="st-key-tzacc_"] [data-testid="stFormSubmitButton"] button { width:100%; }
}
/* Dentro de una fila abierta, la ruta va un punto más pequeña y fina que la tabla (v6.4) */
.tb-det .tz-ruta .tz-nt { font-size:.875rem; }
.tb-det .tz-ruta.libre .tz-nt small, .tb-det .tz-ruta.libre .tz-nd.final .tz-nt small { font-size:.94rem; font-weight:500; }
.tb-det .tz-nd:is(.falta,.amb) small { font-weight:500; }
.tb-det .tz-cur path { stroke-width:1.5; } .tb-det .tz-nd:is(.falta,.amb) b { box-shadow:0 0 0 3px #F8EEF0; } .tb-det .tz-nd.amb b { box-shadow:0 0 0 3px #FDF6E6; }
@media (min-width:781px) {
  .tb-det .tz-nx b { left:-17px; top:-17px; width:34px; height:34px; } .tb-det .tz-nx b::before { width:17px; height:17px; }
  .tb-det .tz-ruta.libre .tz-nd.up .tz-nt { bottom:23px; } .tb-det .tz-ruta.libre .tz-nd.dn .tz-nt { top:23px; }
}
</style>
""".replace("__ICONOS__", "\n".join(f".tz-ruta > :nth-child({i}) {{ --ic:{mascara(n)}; }}" for i, n in enumerate(_ICONOS_RUTA, 2)) + "\n" + "\n".join(
    f".tz-ruta .tz-nd.ic-{n} {{ --ic:{mascara(n)}; }}" for n in ICONOS))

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


def pasos_ruta(llegada, declaracion, almacen, cargo, tipo_recepcion: str = "", fecha_liquidado=None) -> list:
    """Los seis pasos de un embarque: [(nombre, estado, valor, título)]. estado: ok, falta, amb, no o fin."""
    cargo = cargo or {"impuestos": None, "adicionales": []}
    if cargo.get("ep"):                 # entrega provisional: verde sin texto de pago (puede no estar pagada)
        impuestos = ("Entrega Provisional", "ok", "", "")
    elif cargo["impuestos"] is None:    # sin ADUANAS en Pagos: gris; el ✓ sale al pagarse
        impuestos = ("Impuestos", "no", "", "")
    elif cargo["impuestos"]:
        impuestos = ("Impuestos", "ok", "Pagado", "")
    else:
        impuestos = ("Impuestos", "falta", "", "")
    est_ad, val_ad, _ = _paso_adicionales(cargo["adicionales"])
    tipo = _texto_celda(tipo_recepcion)
    if _hay(fecha_liquidado):
        final = ("Liquidado", "ok", f"{fecha_liquidado:%d/%m/%Y}", "")
    else:
        final = ("Sin liquidar", "fin", "", "")
    return [("Llegada", *_paso_fecha("Llegada", llegada)), ("Declaración", *_paso_fecha("Declaración", declaracion)),
            impuestos, ("Adicionales", est_ad, val_ad, ""),
            ("Almacén", *_paso_fecha("Almacén", almacen, tipo, "No entró a almacén propio")), final]


_COLOR_MINI = {"ok": ("#3E9A68", "#3E9A68"), "falta": ("#fff", "#C22A40"), "amb": ("#fff", "#D9A521")}


def html_mini(pasos: list) -> str:
    """La misma ruta en pequeño para la columna «Ruta» de la tabla: un punto por paso, con el mismo color."""
    x, y = [14 + 33 * i for i in range(6)], [24, 10] * 3
    lineas = "".join(f'<path d="M{x[i - 1]},{y[i - 1]} C{x[i - 1] + 16},{y[i - 1]} {x[i] - 16},{y[i]} {x[i]},{y[i]}" fill="none" '
                     f'stroke="{"#A9D6BC" if pasos[i - 1][1] == "ok" else "#DCE3EB"}" stroke-width="1.6"/>' for i in range(1, 6))
    puntos = "".join('<circle cx="{}" cy="{}" r="{}" fill="{}" stroke="{}" stroke-width="{}"/>'.format(
        x[i], y[i], 4.2 if p[1] in ("falta", "amb") else 5, *_COLOR_MINI.get(p[1], ("#D3DBE5", "#D3DBE5")),
        2 if p[1] in ("falta", "amb") else 0) for i, p in enumerate(pasos))
    dicho = ", ".join(f'{escape(n)}{f" <b>{escape(v)}</b>" if v else ""}' for n, _, v, _ in pasos)
    return (f'<svg class="tz-mini" viewBox="0 0 193 34" aria-hidden="true">{lineas}{puntos}</svg>'
            f'<span class="tb-sr">{dicho}</span>')


def html_cinta(llegada, declaracion, almacen, cargo, tipo_recepcion: str = "", fecha_liquidado=None,
               siguiente: str = "") -> str:
    """La ruta del embarque: Llegada → Declaración → Impuestos (o Entrega Provisional) → Adicionales → Almacén →
    Liquidado / Sin liquidar. `siguiente` ("Declaración" o "Almacén") marca el paso que el administrador puede dar."""
    pasos = pasos_ruta(llegada, declaracion, almacen, cargo, tipo_recepcion, fecha_liquidado)
    detalle = _paso_adicionales((cargo or {"adicionales": []})["adicionales"])[2]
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


def html_ruta_libre(pasos: list) -> str:
    """La misma ruta para una lista cualquiera de pasos: [(nombre, valor, estado, ícono de ui_tablero)].
    estado: ok, «ok final» (verde lleno), med (aro verde: solo una parte), pend (azul, por hacer), falta, amb o no. La usa Pagos con los conceptos de cada expediente."""
    n = len(pasos)
    x = [50.0] if n == 1 else [9 + i * 82 / (n - 1) for i in range(n)]
    curvas, nodos = "", ""
    for i, (nombre, valor, estado, icono) in enumerate(pasos):
        previo_ok = i > 0 and pasos[i - 1][2] == "ok"
        if i:
            x0, x1, y0, y1 = x[i - 1] * 10, x[i] * 10, RUTA_Y[(i - 1) % 2], RUTA_Y[i % 2]
            clase, xm = ' class="h"' if previo_ok else "", (x0 + x1) / 2
            curvas += f'<path{clase} d="M{x0:g},{y0} C{xm:g},{y0} {xm:g},{y1} {x1:g},{y1}"/>'
        nodos += (f'<div class="tz-nd {"dn" if i % 2 == 0 else "up"} {estado}{" h" if previo_ok else ""} ic-{icono}" '
                  f'style="left:{x[i]:g}%;top:{RUTA_Y[i % 2]}px"><div class="tz-nx"><b>{i + 1}</b><span class="tz-nt">'
                  f'<i class="tz-ti">{escape(nombre)}</i>{f"<small>{escape(valor)}</small>" if valor else ""}</span></div></div>')
    return (f'<div class="tz-ruta libre"><svg class="tz-cur" viewBox="0 0 1000 {RUTA_ALTO}" preserveAspectRatio="none" '
            f'aria-hidden="true">{curvas}</svg>{nodos}</div>')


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

    with st.expander("Quitar liquidado" if fecha else "Marcar como liquidado"):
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
