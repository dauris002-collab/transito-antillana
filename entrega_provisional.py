"""
entrega_provisional.py - Origen «Entrega Provisional» dentro de Estatus de Pagos (v5.17)
=========================================================================================

Pagos de entregas provisionales: una pestaña `Entrega Provisional` del MISMO Sheet
principal (antes de `Pagos`), con una fila por declaración. Los datos se cargan a mano
en el Sheet; la app solo los LEE (no hay formulario ni escritura de datos), salvo la
creación de la pestaña vacía, la primera vez que un administrador abre esta vista.

Reglas (decididas el 19 nov 2026):
 - `Fecha_Limite_Pago` (en pantalla «Fecha de Vencimiento») es la fecha LÍMITE de pago de lo que
   se cargue aquí; no viene de Tránsito. Los días de retraso empiezan a contar cuando
   esa fecha vence: hoy - fecha límite (0 el mismo día del vencimiento; antes de vencer
   no hay contador). Se marcan en rojo cuando pasan de DIAS_ROJO_EP (más de 2).
 - Pagado = hay fecha en `Fecha_PagoRealizado` (misma idea que Pagos, decisión #9, pero
   sin columna `Estado_Pago`: una sola fuente). Un pagado sale de Pendientes y se
   consulta con el filtro Estatus. Sus días de retraso quedan fijos: fecha pagada -
   fecha límite, mínimo 0.
 - Solo pesos (`Monto_DOP`). Total por pagar = suma de los pendientes.
 - La empresa es siempre Antillana Comercial: la columna `Empresa` del Sheet se ignora
   (mismo criterio que las categorías de empresa fija, decisión #18) y no hay filtro.
 - «Pendiente por mes» agrupa por el mes de la fecha de pago (límite) y cuenta las entregas
   PENDIENTES de cada mes.

Capa: como taller.py, importa de sheets_io hacia abajo y NO importa pagos.py. Todas las
constantes viven AQUÍ y no en sheets_io a propósito: un push que a la vez agregue nombres
a sheets_io y los importe desde otro módulo tumba la app con ImportError hasta reiniciarla
(CONTEXT.md, 17 nov 2026). Un módulo nuevo que solo importa nombres que ya existen no
puede caer así. Lectura propia y caché propia: un fallo de esta vista no toca Tránsito ni
Pagos.
"""

from __future__ import annotations

from html import escape as _esc
from datetime import date
from numbers import Real

import gspread
import pandas as pd
import streamlit as st

import sheets_io as sio
from sheets_io import (
    EMPRESA_ANTILLANA, MESES_ES_CORTO, _codigo_api, _con_reintento, _df_desde_valores, _norm_encabezado,
    a_numero, ahora_rd, hoy_rd, parsear_fecha,
)
from ui_encabezado import limpiar_filtro, recordar_filtro, restaurar_filtro, selectbox_sincronizado, valor_previo
import trazabilidad as tz
import ui_tablero as tb

NOMBRE_EP = "Entrega Provisional"          # nombre visible del Origen y de la pestaña
PESTANA_SIGUIENTE = "Pagos"                # la pestaña nueva se inserta justo antes de esta

COL_EMPRESA = "Empresa"
COL_DECLARACION = "Numero_Declaracion"
COL_BL = "BL"
COL_DESC = "Descripcion"
COL_CANT = "Cantidad"
COL_LLEGADA = "Llegada"
COL_LIMITE = "Fecha_Limite_Pago"
COL_MONTO = "Monto_DOP"
COL_PAGADO = "Fecha_PagoRealizado"
COLUMNAS_EP = [COL_EMPRESA, COL_DECLARACION, COL_BL, COL_DESC, COL_CANT, COL_LLEGADA,
               COL_LIMITE, COL_MONTO, COL_PAGADO]

# Encabezados alternativos aceptados en el Sheet (la app trabaja con los canónicos).
ALIAS_ENCABEZADOS_EP = {
    COL_DECLARACION: ("Numero de Declaracion", "No. Declaracion", "N Declaracion", "Declaracion"),
    COL_LIMITE: ("Fecha de Vencimiento", "Fecha Vencimiento", "Fecha de Pago", "Fecha Limite", "Fecha Limite de Pago", "Fecha Pago"),
    COL_MONTO: ("DOP Pendiente", "Monto RD$", "Monto RD", "Monto DOP", "Pendiente RD$"),
    COL_PAGADO: ("Fecha de Pagado", "Fecha Pagado", "Fecha Pago Realizado", "Pagado el"),
}

DIAS_ROJO_EP = 2          # más de 2 días de retraso: el contador sale en rojo
MAX_FILAS_EP = 5000
TTL_EP = 120              # igual que Taller: toda escritura de la app limpia la caché
_ESTATUS = ["Pendiente", "Pagado", "Todos"]
_ESTATUS_INICIAL = "Pendiente"   # v6.2: abre en lo que se debe, como Embarques
_COLUMNAS = ["Fila", "Empresa", "Declaracion", "BL", "Descripcion", "Cantidad", "Llegada",
             "Limite", "Pago", "Pagado", "Dias", "DOP"]


# ---------------------------------------------------------------------------
# LECTURA
# ---------------------------------------------------------------------------
def _canonizar_encabezados(headers: list) -> list:
    """Reemplaza los alias por el nombre canónico. Si ya existe la columna canónica, el
    alias no se toca (no se duplica)."""
    headers = [str(h) for h in headers]
    presentes = {_norm_encabezado(h) for h in headers}
    for canon, alias in ALIAS_ENCABEZADOS_EP.items():
        if _norm_encabezado(canon) in presentes:
            continue
        validos = {_norm_encabezado(a) for a in alias}
        for i, h in enumerate(headers):
            if _norm_encabezado(h) in validos:
                headers[i] = canon
                presentes.add(_norm_encabezado(canon))
                break
    return headers


def _vacio() -> pd.DataFrame:
    return pd.DataFrame(columns=COLUMNAS_EP + ["FilaSheet"])


@st.cache_data(ttl=TTL_EP, show_spinner=False, refresh_mode="background")   # v5.43: ver calentador.py
def _cargar_ep_remoto(token: str = "") -> dict:
    """`token` no se usa dentro: solo parte la caché. pagos.py pasa datos["token"] del Sheet principal
    (sube con cada escritura de la app o ↻ Actualizar), así esas acciones también recargan esta
    vista sin tocar sheets_io.invalidar_caches. UNA llamada a la API (más abrir el libro). No atrapa errores de lectura:
    st.cache_data solo guarda retornos exitosos, así que un fallo no queda cacheado.
    Lee valores SIN formato (números y fechas seriales): no depende de la configuración
    regional del Sheet. Si la pestaña no existe, Google contesta 400 y se devuelve
    existe=False (se cachea poco: crear_pestana la limpia)."""
    try:
        ss = sio.get_spreadsheet()
        rango = f"'{NOMBRE_EP}'!A1:Z{MAX_FILAS_EP}"
        params = {"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": "SERIAL_NUMBER"}
        respuesta = _con_reintento(lambda: ss.values_get(rango, params=params))
    except gspread.exceptions.APIError as e:
        if _codigo_api(e) == 400:
            return {"existe": False, "df": _vacio(), "hora": ahora_rd()}
        if _codigo_api(e) == 403:
            raise RuntimeError("Google Sheets rechazó el acceso. Verifica que el Sheet siga compartido "
                               "como Editor con la cuenta de servicio de la app.") from e
        raise RuntimeError(f"Google Sheets no respondió al leer '{NOMBRE_EP}' ({e}).") from e
    valores = respuesta.get("values", [])
    if valores and valores[0]:
        valores = [_canonizar_encabezados(valores[0])] + valores[1:]
    df = _df_desde_valores(valores, COLUMNAS_EP)
    df["FilaSheet"] = range(2, len(df) + 2)   # fila real = índice + 2 (encabezado + base 1)
    return {"existe": True, "df": df, "hora": ahora_rd()}


def cargar_ep(token: str = "") -> dict:
    """Lectura cacheada. El FRACASO nunca sube como excepción: vuelve en 'error' para que
    solo esta vista lo muestre."""
    try:
        r = _cargar_ep_remoto(str(token or ""))
    except Exception as e:  # noqa: BLE001 - la UI muestra el mensaje; nunca un traceback
        return {"existe": True, "df": _vacio(), "hora": ahora_rd(), "aviso": "", "error": str(e)}
    aviso = ""
    if len(r["df"]) + 1 >= MAX_FILAS_EP:
        aviso = (f"La pestaña '{NOMBRE_EP}' llegó al tope de {MAX_FILAS_EP:,} filas que la app lee. "
                 "Puede haber renglones más abajo que no se muestran.")
    return {**r, "aviso": aviso, "error": None}


def invalidar_ep():
    """La siguiente vista de Entrega Provisional va a Google sin esperar la caché."""
    _cargar_ep_remoto.clear()


# ---------------------------------------------------------------------------
# CREACIÓN DE LA PESTAÑA (solo admin, solo si no existe)
# ---------------------------------------------------------------------------
def _formato_pestana(ws) -> None:
    """Mejor esfuerzo, igual que Pagos: encabezado en negrita y fijo, fechas y monto con
    formato, BL y declaración como TEXTO (un número de 16 dígitos pegado como número pierde
    el último dígito en Sheets), y listas/calendario nativos con 'strict': False (advierte,
    no rechaza). Si algo falla la pestaña ya existe y funciona: no se propaga."""
    def rango(idx, fila_ini=1):
        return {"sheetId": ws.id, "startRowIndex": fila_ini, "endRowIndex": 1000,
                "startColumnIndex": idx, "endColumnIndex": idx + 1}

    def formato(idx, tipo, patron=None):
        nf = {"type": tipo}
        if patron:
            nf["pattern"] = patron
        return {"repeatCell": {"range": rango(idx), "cell": {"userEnteredFormat": {"numberFormat": nf}},
                               "fields": "userEnteredFormat.numberFormat"}}

    i = {c: n for n, c in enumerate(COLUMNAS_EP)}
    peticiones = [
        {"updateSheetProperties": {"properties": {"sheetId": ws.id, "gridProperties": {"frozenRowCount": 1}},
                                   "fields": "gridProperties.frozenRowCount"}},
        {"repeatCell": {"range": {"sheetId": ws.id, "startRowIndex": 0, "endRowIndex": 1},
                        "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                        "fields": "userEnteredFormat.textFormat.bold"}},
        formato(i[COL_DECLARACION], "TEXT"), formato(i[COL_BL], "TEXT"),
        formato(i[COL_MONTO], "NUMBER", "#,##0.00"),
    ]
    for col in (COL_LLEGADA, COL_LIMITE, COL_PAGADO):
        # Sin validación de fecha: la app lee cualquier forma (17/10/2026, 17-oct-26, 2026-10-17, fecha
        # real de Sheets...) y DATE_IS_VALID marcaba con triángulo rojo las escritas como texto.
        peticiones.append(formato(i[col], "DATE", "dd/mm/yyyy"))
    peticiones.append({"setDataValidation": {"range": rango(i[COL_EMPRESA]), "rule": {
        "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": EMPRESA_ANTILLANA}]},
        "showCustomUi": True, "strict": False}}})
    ws.spreadsheet.batch_update({"requests": peticiones})


def quitar_validacion_fechas(ws=None) -> None:
    """Pestañas ya creadas con la validación de fecha vieja: la quita de las 3 columnas de fecha
    (los triángulos rojos). Mejor esfuerzo, idempotente, sin efecto en los datos."""
    if ws is None:
        ws = sio.get_spreadsheet().worksheet(NOMBRE_EP)
    peticiones = []
    for col in (COL_LLEGADA, COL_LIMITE, COL_PAGADO):
        n = COLUMNAS_EP.index(col)
        peticiones.append({"setDataValidation": {"range": {
            "sheetId": ws.id, "startRowIndex": 1, "endRowIndex": 1000,
            "startColumnIndex": n, "endColumnIndex": n + 1}}})   # sin "rule" = quita la validación
    _con_reintento(lambda: ws.spreadsheet.batch_update({"requests": peticiones}))


@st.cache_resource
def _validacion_revisada() -> dict:
    """v5.63: la limpieza de quitar_validacion_fechas se hace una vez por arranque del servidor. Antes, una por
    sesión: cada vez que un administrador entraba, esta vista esperaba dos llamadas a Google."""
    return {"hecho": False}


def crear_pestana() -> tuple:
    """Crea la pestaña con sus encabezados justo ANTES de 'Pagos' (o al final si Pagos no
    existe). No pisa nada: si ya existe, no hace nada. Devuelve (ok, mensaje). Solo admin."""
    if st.session_state.get("rol") != "admin":
        return False, "Solo un administrador puede crear la pestaña."
    try:
        ss = sio.get_spreadsheet()
        titulos = [w.title for w in _con_reintento(lambda: ss.worksheets())]
        if any(t.strip().lower() == NOMBRE_EP.lower() for t in titulos):
            return True, "La pestaña ya existe."
        pos = next((n for n, t in enumerate(titulos) if t.strip().lower() == PESTANA_SIGUIENTE.lower()), None)
        extra = {} if pos is None else {"index": pos}
        ws = _con_reintento(lambda: ss.add_worksheet(title=NOMBRE_EP, rows=1000, cols=len(COLUMNAS_EP), **extra))
        _con_reintento(lambda: ws.update(range_name="A1", values=[COLUMNAS_EP], value_input_option="RAW"))
    except gspread.exceptions.APIError as e:
        if _codigo_api(e) == 429:
            return False, "Google Sheets está limitando las peticiones. Espera unos segundos y vuelve a abrir esta vista."
        if _codigo_api(e) == 403:
            return False, "Google Sheets rechazó crear la pestaña por permisos: la cuenta de servicio debe ser Editor."
        return False, f"Google Sheets rechazó crear la pestaña ({e})."
    except Exception as e:  # noqa: BLE001
        return False, f"No se pudo crear la pestaña '{NOMBRE_EP}': {e}"
    try:
        _formato_pestana(ws)
    except Exception:  # noqa: BLE001 - cosmético
        pass
    sio.registrar_log("Pestaña creada", bl="", categoria=NOMBRE_EP, detalle="Creada automáticamente antes de 'Pagos'")
    sio._refrescar_estructura()
    invalidar_ep()
    return True, f"Pestaña '{NOMBRE_EP}' creada."


# ---------------------------------------------------------------------------
# REGLAS DE NEGOCIO (puras)
# ---------------------------------------------------------------------------
def _plano(v):
    return v.item() if hasattr(v, "item") else v


def _texto(v) -> str:
    v = _plano(v)
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _monto(v):
    v = _plano(v)
    if isinstance(v, Real) and not isinstance(v, bool):
        return float(v)
    return a_numero(v)


def dias_de_retraso(limite, pago, hoy):
    """Pendiente: hoy - límite, solo si ya venció (hoy >= límite); antes, None.
    Pagado: pago - límite, mínimo 0. Sin fecha límite: None."""
    if limite is None:
        return None
    if pago is not None:
        return max(0, (pago - limite).days)
    if hoy < limite:
        return None
    return (hoy - limite).days


def _fecha_ep(valor):
    """Como `parsear_fecha`, pero un TEXTO ambiguo (día y mes ambos <= 12, p. ej. «12/02/2026») se lee
    mes/día, igual que lo muestra el Sheet (configuración regional US): «12/02/2026» = 2 dic. Con un
    número > 12 no hay duda y no cambia nada: «26/11/2026» = 26 nov. Seriales, fechas reales, ISO y
    mes en letras no cambian."""
    f = parsear_fecha(valor)
    if f is not None and isinstance(valor, str):
        t = sio._interpretar_tokens(sio._tokenizar_fecha(valor.strip()))
        if t and t[3]:                       # ambigua: parsear_fecha asumió día/mes
            dia, mes, anio, _ = t
            try:
                return date(anio, dia, mes)  # intercambiados: el primer número es el MES
            except ValueError:
                return f
    return f


def enriquecer_ep(df: pd.DataFrame, hoy):
    """Devuelve (DataFrame limpio, avisos sobre los datos del Sheet)."""
    filas, avisos, vistas = [], [], {}
    for _, r in df.iterrows():
        decl, bl, desc = (_texto(r.get(COL_DECLARACION)), _texto(r.get(COL_BL)), _texto(r.get(COL_DESC)))
        dop = _monto(r.get(COL_MONTO))
        if not decl and not bl and not desc and dop is None:
            continue  # fila preparada y todavía en blanco
        n = int(r["FilaSheet"])
        lim_crudo, pag_crudo = _plano(r.get(COL_LIMITE)), _plano(r.get(COL_PAGADO))
        limite, pago = _fecha_ep(lim_crudo), _fecha_ep(pag_crudo)
        if limite is None:
            avisos.append(f"Fila {n}: " + (f"fecha de vencimiento '{_texto(lim_crudo)}' no válida; no se cuentan días."
                                           if _texto(lim_crudo) else "sin fecha de vencimiento; no se cuentan días."))
        if pago is None and _texto(pag_crudo):
            avisos.append(f"Fila {n}: fecha de pago realizado '{_texto(pag_crudo)}' no válida; se toma como pendiente.")
        if dop is None:
            avisos.append(f"Fila {n}: sin monto.")
        if not decl:
            avisos.append(f"Fila {n}: sin número de declaración.")
        elif decl in vistas:
            avisos.append(f"Fila {n}: el número de declaración {decl} ya está en la fila {vistas[decl]}.")
        else:
            vistas[decl] = n
        llegada_crudo = _plano(r.get(COL_LLEGADA))
        llegada = _fecha_ep(llegada_crudo)
        if llegada is None and _texto(llegada_crudo):
            avisos.append(f"Fila {n}: llegada '{_texto(llegada_crudo)}' no válida.")
        filas.append({"Fila": n, "Empresa": EMPRESA_ANTILLANA, "Declaracion": decl, "BL": bl,
                      "Descripcion": desc, "Cantidad": _texto(r.get(COL_CANT)), "Llegada": llegada,
                      "Limite": limite, "Pago": pago, "Pagado": pago is not None,
                      "Dias": dias_de_retraso(limite, pago, hoy), "DOP": dop})
    out = pd.DataFrame(filas, columns=_COLUMNAS)
    for c in ("Dias", "DOP"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    return out, avisos


@st.cache_data(max_entries=4, show_spinner=False)
def _enriquecer_leido(llave: str, _df, hoy):
    """enriquecer_ep una vez por lectura (`llave` la identifica) y no en cada clic de Estatus de Pago."""
    return enriquecer_ep(_df, hoy)


def ordenar_pendientes(df: pd.DataFrame) -> pd.DataFrame:
    """Más días de retraso primero; después los que aún no vencen, del vencimiento más cercano al más lejano,
    y al final los que no tienen fecha."""
    vence = [d.toordinal() if _hay(d) else float("inf") for d in df["Limite"]]
    clave = pd.DataFrame({"s": df["Dias"].isna(), "d": -df["Dias"].fillna(0), "v": vence, "f": df["Fila"]}, index=df.index)
    return df.loc[clave.sort_values(["s", "d", "v", "f"]).index]


def tiempo_promedio_pago(pagados: pd.DataFrame):
    """(días promedio, n) entre la llegada y el pago realizado, igual que en Pagos de embarques
    (DECISIONS #19 y #32: un pago anterior a la llegada cuenta como 0). Sin ambas fechas, no cuenta."""
    dias = [max(0, (r.Pago - r.Llegada).days) for r in pagados.itertuples() if _hay(r.Pago) and _hay(r.Llegada)]
    return (sum(dias) / len(dias), len(dias)) if dias else (None, 0)


def total_por_pagar(pend: pd.DataFrame) -> float:
    return float(pend["DOP"].fillna(0).sum()) if len(pend) else 0.0


# ---------------------------------------------------------------------------
# PRESENTACIÓN
# ---------------------------------------------------------------------------
def _fd(d) -> str:
    return "—" if d is None or pd.isna(d) else f"{d.day:02d} {MESES_ES_CORTO[d.month]} {d.year}"


def _dop(x) -> str:
    return "—" if x is None or pd.isna(x) else f"RD$ {x:,.2f}"


def _hay(d) -> bool:
    return d is not None and not pd.isna(d)


def _rojo(dias) -> bool:
    return not pd.isna(dias) and dias > DIAS_ROJO_EP


def _vencida(dias) -> bool:
    """Ya pasó su fecha de vencimiento (el mismo día todavía no)."""
    return not pd.isna(dias) and dias >= 1


def _cuando(r) -> tuple:
    """(texto, clase) de la columna «Retraso»: cuánto se pasó o cuánto falta para el vencimiento."""
    if r.Pagado:
        return f"Pagada {_fd(r.Pago)}", "tb-verde"
    if not _hay(r.Limite):
        return "Sin fecha", "tb-gris"
    faltan = (r.Limite - hoy_rd()).days
    if faltan < 0:
        return (f"{-faltan} día tarde" if faltan == -1 else f"{-faltan} días tarde"), ("tb-rojo" if _rojo(-faltan) else "tb-ambar")
    if faltan <= 1:
        return ("vence hoy" if faltan == 0 else "vence mañana"), "tb-ambar"
    return f"vence en {faltan} días", ("tb-ambar" if faltan <= DIAS_ROJO_EP else "tb-gris")


def _html_entrega(r) -> str:
    """Una entrega como fila. Al abrirla: Llegada → Entrega Provisional → Vencimiento → Pago y lo que no cabe."""
    texto, clase = _cuando(r)
    monto = "" if pd.isna(r.DOP) else f"{r.DOP:,.2f}"
    bl = _esc(r.BL) or "(sin BL)"
    if r.Pagado:
        vence = "ok"
    elif not _hay(r.Limite):
        vence = "no"
    else:
        vence = {"tb-rojo": "falta", "tb-ambar": "amb"}.get(clase, "pend")
    llego = _hay(r.Llegada) and r.Llegada <= hoy_rd()
    ruta = tz.html_ruta_libre([
        ("Llegada", _fd(r.Llegada) if _hay(r.Llegada) else "", "ok" if llego else "no", "barco"),
        ("Entrega Provisional", "", "ok", "documento"),
        ("Vencimiento", _fd(r.Limite) if _hay(r.Limite) else "sin fecha", vence, "aduana"),
        ("Pagado", _fd(r.Pago), "ok final", "dinero") if r.Pagado else ("Pago", "Pendiente", "no", "dinero")])
    retraso = "" if not r.Pagado or pd.isna(r.Dias) else "ninguno" if not r.Dias else f"{int(r.Dias)} día{'' if r.Dias == 1 else 's'}"
    datos = tb.datos_fila([("Declaración", r.Declaracion, True), ("Cantidad", r.Cantidad), ("Días de retraso", retraso),
                           ("Monto pagado" if r.Pagado else "Monto por pagar", _dop(r.DOP))], amplia=True)
    estado = f'<span class="{clase}">{texto}</span>'
    return tb.html_fila(
        "tb-gE",
        [f'<span class="tb-n">{_esc(r.Declaracion)}</span>', f'<b class="tb-n">{bl}</b>', f"<b>{_esc(r.Descripcion)}</b>",
         (_fd(r.Limite) if _hay(r.Limite) else "", "tb-n"), estado, (f"<b>{monto}</b>", "tb-d tb-n")],
        [(f'<b class="tb-n">{bl}</b>', estado), (f"<b>{_esc(r.Descripcion)}</b>", ""),
         (f'<span class="tb-gris">{"Vence " + _fd(r.Limite) if _hay(r.Limite) else ""}</span>', f'<b class="tb-n">RD$ {monto}</b>' if monto else "")],
        f'<div class="tb-det">{ruta}{datos}</div>')


def _contenedores(pend: pd.DataFrame, pagados: pd.DataFrame, estatus: str, vence: str) -> None:
    """Vencidas, Por vencer y Pagadas filtran; tocar el activo quita el filtro."""
    vencidas = int(sum(_vencida(d) for d in pend["Dias"]))
    promedio, _n = tiempo_promedio_pago(pagados)
    uno = lambda n: "entrega" if n == 1 else "entregas"   # noqa: E731
    tocado = tb.contenedores("ep", [
        dict(id="vencidas", titulo="Vencidas", valor=vencidas, pie=uno(vencidas), color="rojo", activo=vence == "vencidas"),
        dict(id="por_vencer", titulo="Por vencer", valor=len(pend) - vencidas, pie=uno(len(pend) - vencidas), color="azul",
             activo=vence == "por_vencer"),
        dict(id="promedio", titulo="Promedio de pago", valor="—" if promedio is None else f"{promedio:.0f}", pie="días",
             color="indigo", fijo=True),
        dict(id="pagadas", titulo="Pagadas", valor=len(pagados), pie=uno(len(pagados)), color="verde", activo=estatus == "Pagado"),
        dict(id="total", titulo="Total por pagar", valor=_dop(total_por_pagar(pend)), pie=f"{len(pend)} {uno(len(pend))}", color="marino",
             doble=True, fijo=True),
    ])
    if tocado in ("vencidas", "por_vencer", "pagadas"):
        # el selector Estatus ya se dibujó en esta pasada: el cambio se aplica al empezar la siguiente
        st.session_state["ep_ir"] = ("Pendiente", "") if tocado in (vence, "pagadas" if estatus == "Pagado" else None) \
            else ("Pagado", "") if tocado == "pagadas" else ("Pendiente", tocado)
        tb.recargar()


def _limpiar_filtros():
    st.session_state["ep_estatus"] = st.session_state["ep_estatus_ult"] = _ESTATUS_INICIAL
    st.session_state["ep_vence"] = ""
    limpiar_filtro("ep_mes")


def _clave_mes(d) -> str:
    return f"{d.year}-{d.month:02d}"


def _etiqueta_mes(clave: str, conteo) -> str:
    """`conteo`: entregas pendientes por mes; None con otro Estatus, donde ese número confundiría."""
    if clave == "Todos":
        return "Todos"
    return f"{MESES_ES_CORTO[int(clave[5:])]} {clave[:4]}" + ("" if conteo is None else f", {conteo.get(clave, 0)}")


def panel_entrega_provisional(es_admin: bool, token: str = ""):
    """Contenido de la pestaña «Entrega Provisional» de Estatus de Pagos. `token`: hora de la
    última lectura del Sheet principal (ver _cargar_ep_remoto)."""
    datos = cargar_ep(token)
    if datos["error"]:
        st.error(datos["error"])
        return
    if not datos["existe"]:
        # Solo admin, y una vez por sesión: si falla no se entra en bucle de reintentos.
        if es_admin and not st.session_state.get("ep_creacion_intentada"):
            st.session_state["ep_creacion_intentada"] = True
            ok, mensaje = crear_pestana()
            st.session_state["ep_creacion_mensaje"] = mensaje
            if ok:
                st.rerun()
        mensaje = st.session_state.get("ep_creacion_mensaje")
        if es_admin and mensaje:
            st.warning(f"No se pudo crear la pestaña '{NOMBRE_EP}': {mensaje}")
        else:
            st.info(f"La pestaña '{NOMBRE_EP}' todavía no existe en el Sheet. Un administrador la crea "
                    "al abrir esta vista.")
        return
    if es_admin and not _validacion_revisada()["hecho"]:
        _validacion_revisada()["hecho"] = True   # sin reintentos
        try:
            quitar_validacion_fechas()
        except Exception:  # noqa: BLE001 - cosmético
            pass
    if datos["aviso"]:
        st.warning(datos["aviso"])

    df, avisos = _enriquecer_leido(datos["hora"].isoformat(), datos["df"], hoy_rd())
    if df.empty:
        st.info(f"La pestaña '{NOMBRE_EP}' todavía no tiene filas con datos. Se cargan directo en el Sheet: "
                f"{', '.join(COLUMNAS_EP)}.")
        return

    # Pendiente por mes: mes de la fecha de vencimiento y cuántas entregas PENDIENTES caen en él.
    # Las etiquetas llevan un conteo que cambia, por eso selectbox_sincronizado (decisión #25).
    claves = sorted({_clave_mes(d) for d in df["Limite"] if _hay(d)})
    conteo = {k: 0 for k in claves}
    for d in df.loc[~df["Pagado"], "Limite"]:
        if _hay(d):
            conteo[_clave_mes(d)] += 1
    opciones_mes = ["Todos"] + claves
    if st.session_state.get("ep_ir"):
        st.session_state["ep_estatus"], st.session_state["ep_vence"] = st.session_state.pop("ep_ir")
    restaurar_filtro("ep_estatus", list(_ESTATUS), _ESTATUS_INICIAL)
    with st.container(key="tbflt_ep", horizontal=True):
        estatus = st.selectbox("Estatus", _ESTATUS, key="ep_estatus")
        recordar_filtro("ep_estatus")
        mes = selectbox_sincronizado("Mes de vencimiento", opciones_mes, "ep_mes",
                                     lambda k: _etiqueta_mes(k, conteo if estatus == "Pendiente" else None),
                                     valor_previo("ep_mes", opciones_mes, "Todos"))
        st.button("Limpiar", key="ep_limpiar", on_click=_limpiar_filtros)
        st.markdown('<details class="tb-mas"><summary>Filtros</summary></details>', unsafe_allow_html=True)
    vista = df
    if mes != "Todos":
        vista = vista[vista["Limite"].apply(lambda d: _hay(d) and _clave_mes(d) == mes)]
    if estatus != "Pendiente":
        st.session_state["ep_vence"] = ""
    vence = st.session_state.get("ep_vence", "")

    pend, pagados = vista[~vista["Pagado"]], vista[vista["Pagado"]]
    _contenedores(pend, pagados, estatus, vence)
    pend = ordenar_pendientes(pend)
    if vence:
        pend = pend[[_vencida(d) == (vence == "vencidas") for d in pend["Dias"]]]
    pagados = pagados.sort_values("Pago", ascending=False)
    mostrar = {"Todos": pd.concat([pend, pagados]), "Pendiente": pend, "Pagado": pagados}[estatus]
    titulo = {"Todos": "Todas las entregas", "Pendiente": "Pendientes por vencimiento", "Pagado": "Pagadas"}[estatus]
    n = tb.filas_a_la_vista("ep", (estatus, mes, vence))
    with st.container(key="tbl_ep", gap=None):
        cabeza = tb.encabezado_tabla("tb-gE", ["Declaración", "BL", "Descripción", "Vencimiento",
                                               {"Pendiente": "Retraso", "Pagado": "Pago", "Todos": "Estado"}[estatus],
                                               ({"Pendiente": "RD$ pendiente", "Pagado": "RD$ pagado", "Todos": "RD$"}[estatus], "tb-d")], tb.titulo(titulo))
        st.markdown(cabeza + ("".join(_html_entrega(r) for r in mostrar.head(n).itertuples()) if len(mostrar)
                              else '<div class="tb-vacio">Ninguna entrega coincide con este filtro.</div>'), unsafe_allow_html=True)
    if len(mostrar) > n:
        with st.container(key="tblnk_ep", horizontal=True):
            tb.ver_mas("ep", len(mostrar), n)

    if es_admin and avisos:
        with st.container(key="tbmas_ep"):
            with st.expander(f"Datos por revisar en el Sheet ({len(avisos)})"):
                for a in avisos[:50]:
                    st.write(a)
                if len(avisos) > 50:
                    st.write(f"… y {len(avisos) - 50} más.")
