"""
trazabilidad.py - Trazabilidad del expediente y liquidación manual (v5.45, DECISIONS #51)

Cada embarque muestra en una línea la cinta de la carga (Llegada, Declaración, Impuestos o Entrega
Provisional, Adicionales, Almacén) y el estatus «Liquidado» / «Sin liquidar».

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
.tz-fila { display:flex; align-items:stretch; }
.tz-cuerpo { flex:1 1 auto; min-width:0; padding:15px 18px 16px; }
.tz-bl { font-size:0.98rem; font-weight:800; color:#0F172A; overflow-wrap:anywhere; line-height:1.4; }
.tz-sub { font-size:0.83rem; font-weight:500; color:#64748B; }
.tz-sub .ojo { color:#92400E; font-weight:800; } .tz-sub .mal { color:#B42318; font-weight:800; }
.tz-cinta { display:flex; align-items:center; flex-wrap:wrap; gap:8px 0; margin-top:11px; }
.tz-pi { display:inline-flex; align-items:center; gap:6px; box-sizing:border-box; border-radius:999px; padding:5px 12px;
    font-size:0.78rem; line-height:1.2; white-space:nowrap; border:1px solid #E2E8F0; background:#F8FAFC; color:#64748B;
    -webkit-print-color-adjust:exact; print-color-adjust:exact; }
.tz-pi b { font-weight:800; } .tz-pi small { font-size:0.72rem; font-weight:500; opacity:0.85; }
.tz-pi.ok { background:#E8F6EE; border-color:#BFE3CE; color:#14532D; }
.tz-pi.falta { background:#FEF3F2; border-color:#FDCDC8; color:#B42318; }
.tz-pi.amb { background:#FFFAEB; border-color:#F5C26B; color:#92400E; }
.tz-pi.no b { font-weight:700; }
.tz-cn { flex:0 0 14px; height:2px; background:#E2E8F0; border-radius:2px; }
.tz-cn.h { background:#86C9A4; }
.tz-det { position:relative; display:inline-block; }
.tz-det > summary { list-style:none; cursor:pointer; user-select:none; }
.tz-det > summary::-webkit-details-marker { display:none; }
.tz-det > summary .tz-fl { font-size:0.7rem; transition:transform .15s; }
.tz-det[open] > summary .tz-fl { transform:rotate(180deg); }
.tz-pop { position:absolute; z-index:30; top:calc(100% + 6px); left:0; width:max-content; min-width:250px; max-width:86vw;
    background:#fff; border:1px solid #E2E8F0; border-radius:12px; padding:11px 14px; box-shadow:0 10px 28px rgba(15,23,42,0.16); }
.tz-pt { font-size:0.66rem; font-weight:800; letter-spacing:0.09em; text-transform:uppercase; color:#94A3B8; margin-bottom:7px; }
.tz-pl { display:grid; grid-template-columns:1fr 1fr; gap:5px 20px; font-size:0.8rem; font-weight:700; }
.tz-pl span { white-space:nowrap; } .tz-pl .ok { color:#1F7A4D; } .tz-pl .falta { color:#B42318; }
.tz-panel { flex:0 0 138px; box-sizing:border-box; display:flex; flex-direction:column; align-items:center;
    justify-content:center; gap:5px; padding:10px 8px; border-radius:0 17px 17px 0; text-align:center;
    -webkit-print-color-adjust:exact; print-color-adjust:exact; }
.tz-panel.no { background:#FEF3F2; color:#B42318; } .tz-panel.si { background:#F0FAF4; color:#1F7A4D; }
.tz-k { font-size:0.6rem; font-weight:800; letter-spacing:0.12em; text-transform:uppercase; opacity:0.7; }
.tz-ico { width:30px; height:30px; border-radius:50%; display:flex; align-items:center; justify-content:center;
    color:#fff; font-size:0.95rem; font-weight:800; }
.tz-panel.no .tz-ico { background:#C0261B; } .tz-panel.si .tz-ico { background:#2E7D32; }
.tz-t { font-size:1rem; font-weight:800; line-height:1.15; } .tz-f { font-size:0.74rem; font-weight:600; opacity:0.85; }
.tz-aviso { font-size:0.82rem; font-weight:600; color:#991B1B; margin:8px 0 0; }
div[class*="st-key-tzacc_"], div[class*="st-key-tzpie_"] { border-top:1px solid #EEF2F6; padding:10px 18px 14px; }
@media (max-width:720px) {
    .tz-fila { flex-direction:column; }
    .tz-cuerpo { padding:12px 14px 14px; }
    .tz-panel { order:-1; flex:none; flex-direction:row; justify-content:flex-start; gap:9px; padding:9px 14px;
        border-radius:17px 17px 0 0; text-align:left; }
    .tz-k { display:none; } .tz-ico { width:22px; height:22px; font-size:0.78rem; } .tz-t { font-size:0.92rem; }
    .tz-f { margin-left:auto; }
    .tz-cn { display:none; } .tz-cinta { gap:8px; }
    .tz-det { flex:1 1 100%; } .tz-det > summary { display:flex; } .tz-det > summary small { margin-left:auto; }
    .tz-det > summary .tz-fl { margin-left:2px; }
    .tz-pop { left:0; right:0; width:auto; min-width:0; max-width:none; }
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


def html_estatus(fecha) -> str:
    """Panel de la derecha: «Sin liquidar» (rojo) o «Liquidado» con su fecha (verde)."""
    if _hay(fecha):
        return (f'<div class="tz-panel si"><span class="tz-k">Estatus</span><span class="tz-ico">✓</span>'
                f'<span class="tz-t">Liquidado</span><span class="tz-f">{fecha:%d/%m/%Y}</span></div>')
    return ('<div class="tz-panel no"><span class="tz-k">Estatus</span><span class="tz-ico">!</span>'
            '<span class="tz-t">Sin liquidar</span></div>')


def _pi(clase: str, nombre: str, texto: str = "", titulo: str = "") -> str:
    """Una píldora de la cinta. Las verdes llevan ✓; el rojo ya dice que está pendiente."""
    marca = "✓ " if clase == "ok" else ""
    ayuda = f' title="{escape(titulo)}"' if titulo else ""
    valor = f"<small>{escape(texto)}</small>" if texto else ""
    return f'<span class="tz-pi {clase}"{ayuda}><b>{marca}{escape(nombre)}</b>{valor}</span>'


def _pi_fecha(nombre: str, fecha, texto: str = "", titulo: str = "") -> tuple:
    """(clase, html) de un hito con fecha: verde si la tiene; si no, gris y sin palabras."""
    if _hay(fecha):
        return "ok", _pi("ok", nombre, f"{fecha.day:02d} {MESES[fecha.month - 1]}", f"{fecha:%d/%m/%Y}")
    if texto:
        return "ok", _pi("ok", nombre, texto, titulo)
    return "no", _pi("no", nombre)


def _pi_adicionales(conceptos) -> tuple:
    """(clase, html): sin adicionales, ✓ y nada más; con ellos, «N de M» y el detalle al abrir."""
    if not conceptos:
        return "ok", _pi("ok", "Adicionales")
    pagados = sum(1 for _, pagado in conceptos if pagado)
    clase = "ok" if pagados == len(conceptos) else "amb" if pagados else "falta"
    detalle = "".join(
        f'<span class="{"ok" if pagado else "falta"}">{"✓" if pagado else "○"} {escape(NOMBRES_CONCEPTO.get(c, c))}</span>'
        for c, pagado in conceptos)
    cuenta = f"{pagados} de {len(conceptos)}"
    marca = "✓ " if clase == "ok" else ""
    return clase, (f'<details class="tz-det"><summary class="tz-pi {clase}"><b>{marca}Adicionales</b><small>{cuenta}</small>'
                   f'<span class="tz-fl">⌄</span></summary>'
                   f'<div class="tz-pop"><div class="tz-pt">Adicionales · {cuenta}</div><div class="tz-pl">{detalle}</div></div>'
                   f'</details>')


def html_cinta(llegada, declaracion, almacen, cargo, tipo_recepcion: str = "") -> str:
    """Llegada → Declaración → Impuestos (o Entrega Provisional) → Adicionales → Almacén, en una línea."""
    cargo = cargo or {"impuestos": None, "adicionales": []}
    if cargo.get("ep"):                 # entrega provisional: verde sin texto de pago (puede no estar pagada)
        impuestos = ("ok", _pi("ok", "Entrega Provisional"))
    elif cargo["impuestos"] is None:    # sin ADUANAS en Pagos: gris; el ✓ sale al pagarse
        impuestos = ("no", _pi("no", "Impuestos"))
    elif cargo["impuestos"]:
        impuestos = ("ok", _pi("ok", "Impuestos", "Pagado"))
    else:
        impuestos = ("falta", _pi("falta", "Impuestos"))
    tipo = _texto_celda(tipo_recepcion)
    pasos = [_pi_fecha("Llegada", llegada), _pi_fecha("Declaración", declaracion), impuestos,
             _pi_adicionales(cargo["adicionales"]),
             _pi_fecha("Almacén", almacen, tipo, "No entró a almacén propio")]
    salida = []
    for i, (clase, html) in enumerate(pasos):
        if i:
            salida.append(f'<i class="tz-cn{" h" if pasos[i - 1][0] == "ok" else ""}"></i>')
        salida.append(html)
    return f'<div class="tz-cinta">{"".join(salida)}</div>'


def html_tarjeta(bl: str, detalles, fecha_liquidado, llegada, declaracion, almacen, cargo,
                 tipo_recepcion: str = "", estancia: dict = None, insignia: str = "", avisos=()) -> str:
    """La tarjeta de un embarque: BL y detalles, la cinta de pasos y, a la derecha, el estatus.
    `estancia` (carga todavía en puerto o aeropuerto) = {"notas": [(texto, "" | "ojo" | "mal")]}.
    `avisos` ya vienen escapados."""
    partes = [escape(t) for t in (_texto_celda(d) for d in detalles) if t]
    for texto, nivel in (estancia or {}).get("notas", ()):
        partes.append(f'<span class="{nivel}">{escape(texto)}</span>')
    sub = "".join(f" · {p}" for p in partes)
    return (f'<div class="tz-fila"><div class="tz-cuerpo">'
            f'<div class="tz-bl">{escape(bl) if bl else "(sin BL)"} {insignia}<span class="tz-sub">{sub}</span></div>'
            f'{html_cinta(llegada, declaracion, almacen, cargo, tipo_recepcion)}'
            + "".join(f'<div class="tz-aviso">⚠ {a}</div>' for a in avisos)
            + f'</div>{html_estatus(fecha_liquidado)}</div>')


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
