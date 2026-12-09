"""
trazabilidad.py - Trazabilidad del expediente y liquidación manual (v5.45, DECISIONS #51)

Cinco pasos por embarque: Llegada -> Declaración -> Impuestos -> Adicionales -> Almacén, y al
final el estatus «Liquidado» / «Sin liquidar».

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
    """{clave_bl: {"impuestos": True|False|None, "nota": str, "adicionales": [(concepto, pagado)]}}.

    Un concepto está pagado si está cotejado (Conceptos_Pagados) o si el expediente está Pagado
    (mismo criterio que Estatus de Pago). Si el BL aparece en más de un sitio, algo solo cuenta
    como pagado cuando TODOS lo dan por pagado: el error cae del lado de mostrar pendiente.
    `entregas` = [(bl, pagada, fecha_limite)] de Entrega Provisional (son impuestos a crédito).
    `bls` limita el cálculo a esos BL (los que se van a dibujar): Pagos crece cada mes."""
    impuestos, notas, adicionales = {}, {}, {}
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
    for bl, pagada, limite in entregas:
        clave = _clave(bl)
        if not clave:
            continue
        en_entrega.add(clave)
        impuestos[clave] = impuestos.get(clave, True) and bool(pagada)
        if not pagada:
            notas[clave] = f"vence {limite:%d/%m}" if _hay(limite) else "Pendiente"
    return {
        clave: {"impuestos": impuestos.get(clave), "nota": notas.get(clave, ""), "ep": clave in en_entrega,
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
    faltan = []
    if cargo["impuestos"] is False:
        faltan = ["ENTREGA PROVISIONAL" if cargo.get("ep") else "IMPUESTOS"]
    return faltan + [c for c, pagado in cargo["adicionales"] if not pagado]


# ---------------------------------------------------------------------------
# PRESENTACIÓN
# ---------------------------------------------------------------------------
CSS = """
<style>
.tz-cab { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; flex-wrap:wrap; }
.tz-lado { text-align:right; }
.tz-estatus { font-size:1.2rem; font-weight:800; white-space:nowrap; }
.tz-estatus small { font-size:0.82rem; font-weight:600; color:#475569; margin-left:10px; }
.tz-estatus::before { content:""; display:inline-block; width:10px; height:10px; border-radius:50%;
    margin-right:8px; background:currentColor; vertical-align:1px; }
.tz-estatus.si { color:#2E7D32; } .tz-estatus.no { color:#B91C1C; }
.tz-riel { display:flex; gap:5px; background:#F1F5F9; border-radius:999px; padding:5px; margin:12px 0 8px; }
.tz-paso { flex:1 1 0; min-width:0; display:flex; align-items:center; justify-content:center; gap:8px;
    flex-wrap:wrap; border-radius:999px; padding:9px 8px; background:#fff; font-size:0.86rem;
    border:1.5px solid transparent; }
.tz-paso b { color:#14532D; } .tz-paso .v { color:#475569; font-size:0.82rem; white-space:nowrap; }
.tz-ic { width:20px; height:20px; flex:0 0 20px; border-radius:50%; display:inline-flex; align-items:center;
    justify-content:center; font-size:0.68rem; font-weight:800; box-sizing:border-box;
    -webkit-print-color-adjust:exact; print-color-adjust:exact; }
.tz-paso.ok .tz-ic { background:#2E7D32; color:#fff; }
.tz-paso.parcial { border-color:#F59E0B; } .tz-paso.parcial b, .tz-paso.parcial .v { color:#92400E; }
.tz-paso.parcial .tz-ic { border:2px solid #F59E0B; color:#92400E; }
.tz-paso.falta { border-color:#FCA5A5; } .tz-paso.falta b, .tz-paso.falta .v { color:#B91C1C; }
.tz-paso.falta .tz-ic { border:2px solid #DC2626; }
.tz-paso.no { background:transparent; } .tz-paso.no b, .tz-paso.no .v { color:#64748B; }
.tz-paso.no .tz-ic { border:2px solid #CBD5E1; background:#fff; }
.tz-chips { display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin:0 0 8px; }
.tz-chips > b { font-size:0.8rem; color:#111827; margin-right:4px; }
.tz-chip { display:inline-block; border-radius:999px; padding:3px 11px; font-size:0.72rem; font-weight:800;
    white-space:nowrap; -webkit-print-color-adjust:exact; print-color-adjust:exact; }
.tz-chip.si { background:#2E7D32; color:#fff; }
.tz-chip.no { background:#FEF2F2; color:#B91C1C; box-shadow:inset 0 0 0 1px #FCA5A5; }
.tz-paso .tz-chips { display:none; }
@media (max-width:720px) {
    .tz-riel { flex-direction:column; background:transparent; border-radius:0; padding:0; gap:2px; }
    .tz-paso { flex:none; justify-content:flex-start; border:none; padding:5px 0; background:transparent; }
    .tz-paso .v { margin-left:auto; }
    .tz-paso .tz-chips { display:flex; flex-basis:100%; margin:4px 0 0 28px; }
    .tz-riel + .tz-chips { display:none; }
    .tz-lado { text-align:left; }
}
</style>
"""


def html_estatus(fecha) -> str:
    if _hay(fecha):
        return f'<div class="tz-estatus si">Liquidado<small>{fecha:%d/%m/%Y}</small></div>'
    return '<div class="tz-estatus no">Sin liquidar</div>'


def _paso(clase: str, nombre: str, valor: str, titulo: str = "", extra: str = "") -> str:
    marca = {"ok": "✓", "parcial": "½"}.get(clase, "")
    ayuda = f' title="{escape(titulo)}"' if titulo else ""
    texto = f'<span class="v">{escape(valor)}</span>' if valor else ""
    return f'<div class="tz-paso {clase}"{ayuda}><span class="tz-ic">{marca}</span><b>{nombre}</b>{texto}{extra}</div>'


def _paso_fecha(nombre: str, fecha, pendiente: str = "Pendiente") -> str:
    if _hay(fecha):
        return _paso("ok", nombre, f"{fecha:%d/%m}", f"{fecha:%d/%m/%Y}")
    return _paso("no", nombre, pendiente)


def html_riel(llegada, declaracion, almacen, cargo, tipo_recepcion: str = "") -> str:
    """El riel de cinco pasos y, debajo, los adicionales (verde = pagado, rojo = pendiente).
    En celular el riel pasa a lista vertical y los adicionales quedan dentro de su paso."""
    cargo = cargo or {"impuestos": None, "nota": "", "adicionales": []}
    rotulo = "Entrega Provisional" if cargo.get("ep") else "Impuestos"
    if cargo["impuestos"] is None:   # sin ADUANAS en Pagos: solo en gris; el ✓ sale al pagarse
        impuestos = _paso("no", rotulo, "")
    elif cargo["impuestos"]:
        impuestos = _paso("ok", rotulo, "Pagado")
    else:
        impuestos = _paso("falta", rotulo, cargo["nota"] or "Pendiente")

    conceptos = cargo["adicionales"]
    chips = "".join(
        f'<span class="tz-chip {"si" if pagado else "no"}">{"✓" if pagado else "●"} {escape(c)}</span>'
        for c, pagado in conceptos)
    dentro = f'<div class="tz-chips">{chips}</div>' if chips else ""
    n, hechos = len(conceptos), sum(1 for _, pagado in conceptos if pagado)
    if not n:   # sin adicionales en Pagos: paso listo, sin texto (pedido de Dauris, v5.46)
        adicionales = _paso("ok", "Adicionales", "")
    else:
        clase = "ok" if hechos == n else "parcial" if hechos else "falta"
        adicionales = _paso(clase, "Adicionales", f"{hechos} de {n}", extra=dentro)

    tipo = _texto_celda(tipo_recepcion)
    ultimo = _paso("ok", "Almacén", tipo, "No entró a almacén propio") if tipo else _paso_fecha("Almacén", almacen, pendiente="")

    html = ('<div class="tz-riel">' + _paso_fecha("Llegada", llegada) + _paso_fecha("Declaración", declaracion)
            + impuestos + adicionales + ultimo + "</div>")
    if chips:
        html += f'<div class="tz-chips"><b>Adicionales</b>{chips}</div>'
    return html


# ---------------------------------------------------------------------------
# ESCRITURA
# ---------------------------------------------------------------------------
@sio._con_manejo_apierror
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
    headers = sio._headers(ws.title)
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
