"""
trazabilidad.py - Trazabilidad del expediente y liquidación manual (v5.45, DECISIONS #51)

Cada embarque muestra la pista de la carga (Llegada -> Declaración -> Almacén), sus pagos
(Impuestos o Entrega Provisional, y los adicionales) y el estatus «Liquidado» / «Sin liquidar».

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
div[class*="st-key-tzcard_"] { background:#fff; border-radius:18px !important; border-color:#E2E8F0 !important; }
.tz-cab { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; }
.tz-cab > div:first-child { min-width:0; }
.tz-bl { font-size:1.08rem; font-weight:800; color:#0F172A; overflow-wrap:anywhere; }
.tz-sub { font-size:0.82rem; color:#64748B; margin-top:2px; }
.tz-estatus { display:inline-flex; align-items:center; gap:7px; font-size:0.78rem; font-weight:800;
    white-space:nowrap; border-radius:999px; padding:5px 12px; }
.tz-estatus::before { content:""; width:7px; height:7px; border-radius:50%; background:currentColor; }
.tz-estatus small { font-size:0.74rem; font-weight:600; }
.tz-estatus.si { color:#1F7A4D; background:#F0FAF4; } .tz-estatus.no { color:#B42318; background:#FEF3F2; }
.tz-riel { display:flex; margin:16px 0; color:#0F172A; }
.tz-hito { flex:1 1 0; min-width:0; position:relative; display:flex; flex-direction:column; align-items:center;
    text-align:center; font-size:0.82rem; line-height:1.3; }
.tz-hito::before { content:""; position:absolute; top:15px; left:-50%; width:100%; height:3px; background:#E2E8F0; }
.tz-hito:first-child::before { display:none; }
.tz-hito.h::before { background:#1F7A4D; }
.tz-hito.aqui::before { background:linear-gradient(90deg,#1F7A4D 60%,#E2E8F0 60%); }
.tz-nodo { position:relative; z-index:1; width:32px; height:32px; margin-bottom:6px; border-radius:50%; display:flex;
    align-items:center; justify-content:center; background:#fff; border:2px solid #CBD5E1; box-sizing:border-box;
    font-size:0.9rem; -webkit-print-color-adjust:exact; print-color-adjust:exact; }
.tz-hito.h .tz-nodo { background:#1F7A4D; border-color:#1F7A4D; color:#fff; }
.tz-hito.no b { color:#64748B; }
.tz-hito small { font-size:0.76rem; color:#64748B; }
.tz-hito small i { font-style:normal; }
.tz-hito small .ojo { color:#92400E; font-weight:800; } .tz-hito small .mal { color:#B42318; font-weight:800; }
.tz-hito .tz-corto { display:none; }
.tz-rot { font-size:0.66rem; font-weight:800; letter-spacing:0.09em; text-transform:uppercase; color:#94A3B8; }
.tz-pagos { display:flex; flex-wrap:wrap; align-items:center; gap:6px 8px; margin:4px 0 8px; }
.tz-pagos > .tz-rot { margin-right:4px; white-space:nowrap; }
.tz-ficha { display:flex; align-items:center; gap:9px; min-width:0; border-radius:10px; padding:9px 11px;
    font-size:0.8rem; font-weight:700; line-height:1.25; background:#F8FAFC; color:#334155; padding-block:6px;
    -webkit-print-color-adjust:exact; print-color-adjust:exact; }
.tz-ficha em { font-style:normal; font-weight:500; color:#1F7A4D; margin-left:4px; }
.tz-ficha.ep { background:#E8F6EE; color:#14532D; }
.tz-ficha.falta { background:#FEF3F2; color:#B42318; }
.tz-ficha.no { color:#64748B; }
.tz-ic { width:17px; height:17px; flex:0 0 17px; border-radius:50%; display:inline-flex; align-items:center;
    justify-content:center; font-size:0.62rem; font-weight:800; box-sizing:border-box; background:#1F7A4D;
    color:#fff; }
.tz-ficha.falta .tz-ic { background:#fff; border:2px solid #D92D20; }
.tz-ficha.no .tz-ic { background:#fff; border:2px solid #CBD5E1; }
.tz-aviso { font-size:0.82rem; font-weight:600; color:#991B1B; margin:6px 0 2px; }
div[class*="st-key-tzacc_"] { border-top:1px solid #EEF2F6; padding-top:10px; }
@media (max-width:720px) {
    .tz-hito { font-size:0.74rem; }
    .tz-hito .tz-largo { display:none; } .tz-hito .tz-corto { display:inline; }
    .tz-hito small { font-size:0.7rem; }
    .tz-hito small span { display:block; white-space:nowrap; } .tz-hito small i { display:none; }
    .tz-pagos { display:grid; grid-template-columns:1fr 1fr; }
    .tz-pagos > .tz-rot { grid-column:1 / -1; }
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
        position:absolute; right:0; bottom:0; width:32% !important; min-width:0 !important; flex:none !important; }
}
</style>
"""

NOMBRES_CONCEPTO = {
    "TRANSPORTE": "Transporte", "FLETE": "Flete", "GESTION ADUANAL": "Gestión aduanal",
    "CARGOS LOCALES": "Cargos locales", "ALMACENAJE": "Almacenaje", "SAN SOUCI": "San Souci",
    "PORTCOLLECT": "PortCollect", "VECONINTER": "Veconinter",
}


def html_estatus(fecha) -> str:
    if _hay(fecha):
        return f'<div class="tz-estatus si">Liquidado<small>{fecha:%d/%m/%Y}</small></div>'
    return '<div class="tz-estatus no">Sin liquidar</div>'


def html_cabeza(bl: str, detalles, fecha_liquidado, insignia: str = "") -> str:
    """BL, una línea de detalles (los vacíos se omiten) y el estatus de liquidación."""
    sub = " · ".join(escape(t) for t in (_texto_celda(d) for d in detalles) if t)
    return (f'<div class="tz-cab"><div><div class="tz-bl">{escape(bl) if bl else "(sin BL)"} {insignia}</div>'
            f'<div class="tz-sub">{sub}</div></div>{html_estatus(fecha_liquidado)}</div>')


def _hito(nombre: str, fecha=None, texto: str = "", titulo: str = "") -> str:
    """Un nodo de la pista: en verde si tiene fecha o texto; si no, vacío y sin palabras."""
    if _hay(fecha):
        texto, titulo = f"{fecha:%d/%m}", f"{fecha:%d/%m/%Y}"
    clase, marca = ("h", "✓") if texto else ("no", "")
    ayuda = f' title="{escape(titulo)}"' if titulo else ""
    return (f'<div class="tz-hito {clase}"{ayuda}><span class="tz-nodo">{marca}</span><b>{nombre}</b>'
            f'<small>{escape(texto)}</small></div>')


def _hito_aqui(estancia: dict) -> str:
    """Dónde está la carga ahora. `notas` = [(texto, "" | "ojo" | "mal")]."""
    aerea = estancia["aerea"]
    lugar = "aeropuerto" if aerea else "puerto"
    notas = "<i> · </i>".join(f'<span class="{nivel}">{escape(texto)}</span>' for texto, nivel in estancia["notas"])
    return (f'<div class="tz-hito aqui"><span class="tz-nodo">{"✈" if aerea else "⚓"}&#xFE0E;</span>'
            f'<b class="tz-largo">En {lugar}</b><b class="tz-corto">{lugar.capitalize()}</b>'
            f'<small>{notas}</small></div>')


def _ficha(clase: str, nombre: str, valor: str = "") -> str:
    marca = "✓" if clase in ("ok", "ep") else ""
    texto = f"<em>{valor}</em>" if valor else ""
    return f'<div class="tz-ficha {clase}"><span class="tz-ic">{marca}</span><span>{escape(nombre)}{texto}</span></div>'


def html_pagos(cargo) -> str:
    """Impuestos (o Entrega Provisional) y, después, una ficha por adicional."""
    cargo = cargo or {"impuestos": None, "adicionales": []}
    if cargo.get("ep"):              # entrega provisional: ✓ sin texto (puede no estar pagada)
        fichas = [_ficha("ep", "Entrega Provisional")]
    elif cargo["impuestos"] is None:   # sin ADUANAS en Pagos: solo en gris; el ✓ sale al pagarse
        fichas = [_ficha("no", "Impuestos")]
    elif cargo["impuestos"]:
        fichas = [_ficha("ok", "Impuestos", "Pagado")]
    else:
        fichas = [_ficha("falta", "Impuestos")]   # el rojo ya dice que está pendiente

    conceptos = cargo["adicionales"]
    if not conceptos:   # sin adicionales en Pagos: listo, sin mensaje de pago
        fichas.append(_ficha("ok", "Adicionales"))
    fichas += [_ficha("ok" if pagado else "falta", NOMBRES_CONCEPTO.get(c, c)) for c, pagado in conceptos]

    estados = [] if cargo["impuestos"] is None else [bool(cargo["impuestos"])]
    estados += [pagado for _, pagado in conceptos]
    cuenta = f" · {sum(estados)} de {len(estados)}" if estados else ""
    return f'<div class="tz-pagos"><div class="tz-rot">Pagos{cuenta}</div>{"".join(fichas)}</div>'


def html_riel(llegada, declaracion, almacen, cargo, tipo_recepcion: str = "", estancia: dict = None) -> str:
    """La pista de la carga y sus pagos. Con `estancia` (carga todavía en puerto o aeropuerto)
    sale el nodo «aquí está»: antes de Declaración si falta declarar, después si ya se declaró."""
    tipo = _texto_celda(tipo_recepcion)
    ultimo = (_hito("Almacén", texto=tipo, titulo="No entró a almacén propio") if tipo
              else _hito("Almacén", almacen))
    hitos = [_hito("Llegada", llegada), _hito("Declaración", declaracion)]
    if estancia:
        hitos.insert(2 if _hay(declaracion) else 1, _hito_aqui(estancia))
    return f'<div class="tz-riel">{"".join(hitos)}{ultimo}</div>' + html_pagos(cargo)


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
