"""
ui_componentes.py — Componentes visuales reutilizables de Antillana Comercial.

Bloques HTML/CSS (encabezado, KPIs, diagrama de flujo, lista de embarques,
ficha del embarque, gráficos) y el panel del dashboard. Usa Streamlit e
importa de logica.py y sheets_io.py.
"""

from __future__ import annotations

import io
from datetime import timedelta

import pandas as pd
import streamlit as st

from ui_encabezado import encabezado_html, limpiar_filtro, selectbox_sincronizado, valor_previo
import trazabilidad as tz
import ui_historico as uh
import ui_tablero as tb

from sheets_io import (
    CACHE_TTL, CATEGORIAS, COL_ACTUALIZACION, COL_ACTUALIZADO_POR, COL_BL, COL_CANT,
    COL_CLIENTE_STOCK, COL_DESC, COL_EE, COL_ETA, COL_LLEGO, COL_MODELO,
    COL_EMPRESA_EMBARQUE, COL_FECHA_ALMACEN, COL_FECHA_DECLARACION, COL_FECHA_LLEGADA_PUERTO,
    COL_OC, COL_PAIS, COL_VIA, ETAPAS_PUERTO, INDICE_ETAPA, MESES_ES,
    MESES_ES_CORTO, VIA_MARITIMA, EMPRESAS_PAGO,
    _norm, _slug_css, avanzar_estado_puerto, columnas_extra, confirmar_llegada,
    eliminar_embarque, es_llego_si, es_numero, fijar_fecha_declaracion, formato_dinero,
    formato_eta, hoy_rd, invalidar_caches, marcar_como_recibido, marcar_no_llego,
    registrar_log, actualizar_embarque, parsear_fecha,
)
from logica import (
    CATEGORIAS_CON_OC_EE, EMPRESA_SIN_ASIGNAR, EST_PROXIMO,
    EST_PUERTO, EST_RETRASADO, EST_SIN_FECHA, EST_TRANSITO, ICONO_ALMACEN, ICONO_ETAPA, UMBRAL_PROXIMO,
    _en_proceso, _etiquetas_desambiguadas, _etiqueta_mes_eta, _lleno,
    _clave_mes_eta, clave_bl, clave_fila, empresa_de_embarque, recibidas_del_mes, enriquecer, es_aereo,
    esc, fechas_flujo_de_fila, formato_corto, ordenar_vista, texto_dias, texto_estado,
)


# ---------------------------------------------------------------------------
# CONFIGURACIÓN GENERAL
# ---------------------------------------------------------------------------
VERSION_APP = "6.4"


VISTA_EN_PROCESO_PUERTO = "Puerto/Aeropuerto · Estatus"
DIAS_ROJO_PUERTO = 15   # 15 días o más en puerto/aeropuerto salen en rojo (v5.7)
TOPE_PROCESO = 10       # filas de Puerto a la vista antes de «Ver los N restantes»


CUSTOM_CSS = """
<style>
/* Sin la línea gris que cruza todo el ancho bajo las pestañas (st.tabs); el subrayado de la activa se queda. */
[data-testid="stTabs"] [role="tablist"]::after { background-color: transparent !important; }
:root {
    --ant-azul: #0C447C;
    --ant-borde: #E5E7EB;
    --ant-texto: #111827;
    --ant-suave: #6B7280;
    --ant-hecho: #2E7D32;
    --ant-actual: #F0B90B;
}
/* El menú de secciones es el primer elemento de la página: sin este aire, en
   algunas resoluciones queda medio escondido bajo la barra fija de Streamlit.
   El padding inferior respeta el área segura del iPhone (barra de gestos). */
.block-container {
    padding-top: 3.4rem;
    padding-bottom: calc(2.5rem + env(safe-area-inset-bottom, 0px));
}
html { -webkit-text-size-adjust: 100%; }

/* Pantallas anchas (monitores de 27-34" y ultraanchos): sin tope, el contenido se
   estiraba a 3400 px con elementos diminutos. Se limita a 1580 px y se centra: es el
   aspecto de una ventana de ~1820 px con el menú lateral abierto, que es el que se
   aprobó a ojo en el monitor de 34". Sin escalar la letra. En laptops y celulares
   (< 2000 px) no cambia nada. Ver DECISIONS.md, punto 27. */
@media (min-width: 2000px) {
    .block-container, [data-testid="stMainBlockContainer"] {
        max-width: 1580px !important; margin-left:auto !important; margin-right:auto !important;
    }
}
/* Monitores grandes: la MISMA vista ampliada de forma pareja (letra base y ancho
   crecen en la misma proporción) para que ocupe más pantalla sin cambiar de aspecto.
   Se usa tamaño de letra base y no `zoom` de CSS: con zoom, las listas desplegables
   de los filtros salían desplazadas fuera de la pantalla. */
@media (min-width: 2300px) {
    html { font-size: 20px; }
    .block-container, [data-testid="stMainBlockContainer"] { max-width: 130rem !important; }
}
@media (min-width: 3000px) {
    html { font-size: 24px; }
    .block-container, [data-testid="stMainBlockContainer"] { max-width: 130rem !important; }
}

/* ---------- Encabezado ---------- */
.ant-head { text-align:center; margin: 0 0 1.1rem 0; }
.ant-eyebrow {
    display:inline-flex; align-items:center; gap:6px;
    background:#E6F1FB; color:var(--ant-azul);
    font-size:0.74rem; font-weight:700; letter-spacing:0.08em; text-transform:uppercase;
    padding:5px 16px; border-radius:999px;
}
.ant-title {
    font-size:2.2rem; font-weight:800; margin:0.6rem 0 0.3rem 0; color:var(--ant-texto);
    letter-spacing:-0.02em;
}
.ant-rule { width:52px; height:4px; background:#2E86DE; border-radius:2px; margin:0.2rem auto 0.6rem auto; }
.ant-sub { font-size:0.95rem; color:var(--ant-suave); }
.ant-stamp { display:inline-flex; align-items:center; gap:7px; font-size:0.76rem;
             color:var(--ant-suave); margin-top:0.5rem; flex-wrap:wrap; justify-content:center; }
.ant-dot { width:8px; height:8px; border-radius:50%; background:#22C55E; display:inline-block; }
.ant-logo { max-height:58px; margin-bottom:0.5rem; }

/* ---------- Diagrama de flujo (HTML puro, sin Plotly) ---------- */
.flujo { display:flex; align-items:flex-start; margin:8px 0 4px 0; }
.paso { flex:1 1 0; min-width:0; position:relative; display:flex; flex-direction:column;
        align-items:center; text-align:center; padding:0 2px; }
.paso::before { content:""; position:absolute; top:15px; left:-50%; width:100%; height:3px;
                background:var(--ant-borde); z-index:0; }
.paso:first-child::before { display:none; }
.paso.hecho::before, .paso.actual::before { background:var(--ant-hecho); }
.paso .pt { width:32px; height:32px; border-radius:50%; display:flex; align-items:center;
            justify-content:center; background:#E5E7EB; font-size:15px; z-index:1;
            border:2px solid #fff; box-shadow:0 0 0 1px #E5E7EB; }
.paso.hecho .pt { background:var(--ant-hecho); box-shadow:0 0 0 1px var(--ant-hecho); }
.paso.actual .pt { background:var(--ant-actual); box-shadow:0 0 0 3px #FEF3C7; }
.paso .et { font-size:0.68rem; color:#6B7280; margin-top:6px; line-height:1.2; }
.paso.actual .et { color:#111827; font-weight:700; }
.paso .fch { font-size:0.66rem; color:#9CA3AF; }

/* Ficha completa de un embarque */
.ficha { border:1px solid var(--ant-borde); border-radius:12px; overflow:hidden; background:#fff; }
.ficha-fila { display:grid; grid-template-columns: 210px 1fr; gap:12px;
              padding:9px 16px; border-bottom:1px solid #F3F4F6; font-size:0.9rem; }
.ficha-fila:last-child { border-bottom:none; }
.ficha-k { color:#9CA3AF; font-size:0.72rem; text-transform:uppercase; letter-spacing:0.04em;
           font-weight:700; padding-top:2px; }
.ficha-v { color:#1F2937; font-weight:600; word-break:break-word; }

/* ---------- Selector de sección / categoría ---------- */
div[data-testid="stButtonGroup"] button {
    border-radius:8px !important; border:1px solid var(--ant-borde) !important;
    color:#4B5563 !important; font-weight:600 !important;
}
div[data-testid="stButtonGroup"] button:hover { background:#F3F7FC !important; color:#0C447C !important; }
div[data-testid="stButtonGroup"] button[aria-checked="true"],
div[data-testid="stButtonGroup"] button[data-testid="stBaseButton-segmented_controlActive"],
div[data-testid="stButtonGroup"] button[kind="segmented_controlActive"],
div[data-testid="stButtonGroup"] button[aria-selected="true"] {
    background:#DCEBFA !important; color:#0C447C !important;
    border:1px solid #2E86DE !important; box-shadow:none !important;
}
div[data-testid="stButtonGroup"] button[aria-checked="true"] p,
div[data-testid="stButtonGroup"] button[data-testid="stBaseButton-segmented_controlActive"] p,
div[data-testid="stButtonGroup"] button[kind="segmented_controlActive"] p { color:#0C447C !important; }

/* Botones primarios (Entrar, Guardar, Confirmar): azul del tablero */
button[kind="primary"], button[data-testid="stBaseButton-primary"],
button[data-testid="stBaseButton-primaryFormSubmit"] {
    background:#2E86DE !important; border-color:#2E86DE !important; color:#ffffff !important;
}
button[kind="primary"]:hover, button[data-testid="stBaseButton-primary"]:hover,
button[data-testid="stBaseButton-primaryFormSubmit"]:hover {
    background:#256FB8 !important; border-color:#256FB8 !important; color:#fff !important;
}

/* Impresión: una hoja limpia para llevar a reunión. */
@media print {
    [data-testid="stSidebar"], [data-testid="stToolbar"], [data-testid="stHeader"],
    .stButton, .stDownloadButton, [data-testid="stExpander"],
    [data-testid="stTextInput"], [data-testid="stSelectbox"], [data-testid="stAlert"],
    [data-testid="stButtonGroup"], [data-testid="stNumberInput"], [data-testid="stDateInput"],
    [data-testid="stMultiSelect"], [data-testid="stRadio"], [data-testid="stCheckbox"],
    [data-testid="stFileUploader"] {
        display:none !important;
    }
    .block-container { padding:0 !important; max-width:100% !important; }
    .flujo { break-inside:avoid; }
    .paso .pt { -webkit-print-color-adjust:exact; print-color-adjust:exact; }
}

/* ==========================================================================
   CELULAR (iOS y Android). Dos cosas que rompían la experiencia:
   1) Safari hace zoom automático al enfocar un input de menos de 16px.
   2) Los botones de Streamlit quedan por debajo de los 44px que Apple pide
      como área táctil mínima; con dedo grande se falla el clic.
   ========================================================================== */
@media (max-width: 820px) {
    input, textarea, select,
    .stTextInput input, .stNumberInput input, .stDateInput input,
    div[data-baseweb="input"] input, div[data-baseweb="select"] input {
        font-size:16px !important;
    }
}
@media (max-width: 720px) {
    .block-container { padding-left:0.8rem !important; padding-right:0.8rem !important; }
    .stButton button, .stDownloadButton button,
    div[data-testid="stButtonGroup"] button { min-height:44px !important; }
    div[data-testid="stButtonGroup"] { flex-wrap:wrap !important; gap:6px !important; }

    .stTextInput input, .stNumberInput input, .stDateInput input,
    div[data-baseweb="select"] > div { min-height:44px !important; }
}
@media (max-width: 640px) {
    .ficha-fila { grid-template-columns:1fr; gap:2px; }

    .flujo { flex-direction:column; }
    .paso { flex-direction:row; align-items:center; text-align:left; gap:10px; padding:4px 0; }
    .paso::before { top:-10px; left:15px; width:3px; height:22px; }
    .paso .et { margin-top:0; font-size:0.84rem; }
    .paso .fch { font-size:0.74rem; }
}
@media (min-width:721px) and (max-width:820px) {
    .stButton button, .stDownloadButton button,
    div[data-testid="stButtonGroup"] button { min-height:44px !important; }
    .stTextInput input, .stNumberInput input, .stDateInput input,
    div[data-baseweb="select"] > div { min-height:44px !important; }
}
@media (max-width:720px) {
    .block-container { padding-left:calc(0.8rem + env(safe-area-inset-left,0px)) !important;
                       padding-right:calc(0.8rem + env(safe-area-inset-right,0px)) !important; }
}
@media (max-width:820px) {
    .block-container { padding-top:4rem; }
}
button, a, div[data-testid="stButtonGroup"] button { -webkit-tap-highlight-color:rgba(12,68,124,0.08); }
</style>
""" + tb.CSS


def rerun_fragmento():
    """st.rerun(scope="fragment") solo es válido cuando el rerun lo disparó un
    widget que vive dentro del fragmento; si no, Streamlit lanza una excepción.
    Esta envoltura cae al rerun normal en ese caso. (RerunException hereda de
    BaseException, así que el except Exception no se traga el rerun bueno.)"""
    try:
        st.rerun(scope="fragment")
    except Exception:
        st.rerun()


# ---------------------------------------------------------------------------
# COMPONENTES DE UI
# ---------------------------------------------------------------------------
@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def _enriquecer_cacheado(df: pd.DataFrame) -> pd.DataFrame:
    """Envoltura cacheada de enriquecer() (logica.py es sin Streamlit a propósito,
    así que el cacheo vive aquí, no ahí). Misma ventana de 45s que ya tolera
    cargar_todo(): con varios viewers mirando el mismo tablero a la vez, solo
    la primera sesión calcula esto — las demás reciben el mismo resultado ya
    calculado en vez de repetirlo cada una por su cuenta.

    enriquecer() usa la fecha de HOY para calcular días transcurridos, así que
    cachearlo introduce hasta 45s de margen en esos contadores — la misma
    tolerancia que ya existe en el resto del tablero, no una nueva. No cambia
    QUÉ se calcula, solo evita recalcularlo de más."""
    return enriquecer(df)


def encabezado(datos: dict):
    anio = hoy_rd().year
    ultima = datos.get("ultima_carga")
    persona = str(datos.get("ultima_persona", "") or "").strip()
    if ultima:
        sello = (f"Información actualizada: {ultima.day:02d} {MESES_ES_CORTO[ultima.month]} "
                 f"{ultima.year}, {ultima.strftime('%I:%M %p').lstrip('0').lower()} (hora RD)")
        if persona:
            sello += f" · por {persona}"
    else:
        sello = "Sin registro de la última carga de información"
    st.markdown(encabezado_html("Estatus de Cargas", "transito", anio, sello), unsafe_allow_html=True)


def _rotulo_paso(indice: int, es_aerea: bool = False) -> str:
    """Texto visible de cada paso del flujo: 0 llegada, 1 declaración, 2 almacén.
    Solo cambia lo que se lee en pantalla: ETAPAS_PUERTO, ETAPA_ALMACEN y los
    nombres que se guardan en bitácora/SLA siguen igual."""
    if indice == 0:
        return "Llegada al aeropuerto" if es_aerea else "Llegada a puerto"
    return "Declaración" if indice == 1 else "Recepción en almacén"


def html_flujo(fechas: dict, etapa_actual: str, es_aerea: bool = False) -> str:
    """Diagrama de las etapas en HTML/CSS puro.

    Sustituye al diagrama Plotly: con 20 embarques en puerto se creaban 20
    figuras interactivas por pantalla, que en celular son varios segundos de
    render y mucha batería. Además, en pantalla angosta el CSS lo convierte en
    lista vertical, que sí se lee; el Plotly horizontal se solapaba.

    Muestra las 2 etapas activas más el destino final (almacén) en gris: sirve
    para que se vea a dónde va el embarque, aunque archivar no sea una etapa del
    tablero sino la salida de él."""
    idx = INDICE_ETAPA.get(etapa_actual, -1)
    partes = ['<div class="flujo">']
    for i, etapa in enumerate(ETAPAS_PUERTO):
        clase = "hecho" if i < idx else ("actual" if i == idx else "")
        etiqueta = _rotulo_paso(i, es_aerea)
        icono = "✈️" if (es_aerea and i == 0) else ICONO_ETAPA[etapa]
        fecha = fechas.get(etapa)
        partes.append(
            f'<div class="paso {clase}"><div class="pt">{icono}</div>'
            f'<div class="txt"><div class="et">{esc(etiqueta)}</div>'
            f'<div class="fch">{esc(formato_corto(fecha)) if fecha else "&nbsp;"}</div></div></div>'
        )
    partes.append(
        f'<div class="paso"><div class="pt">{ICONO_ALMACEN}</div>'
        f'<div class="txt"><div class="et">{esc(_rotulo_paso(2, es_aerea))}</div>'
        f'<div class="fch">&nbsp;</div></div></div>'
    )
    partes.append("</div>")
    return "".join(partes)


# ---------------------------------------------------------------------------
# TABLA DE TRÁNSITO
# ---------------------------------------------------------------------------
TOPE_LISTA = 10             # filas a la vista antes de «Ver los N restantes»
SEMANAS_POR_LLEGAR = 10     # ancho de la gráfica «Por llegar»

# Estado en pantalla: (texto, clase de color de ui_tablero)
ESTADO_EN_TABLA = {
    EST_PUERTO: ("Por confirmar", "tb-ambar"), EST_RETRASADO: ("Retrasado", "tb-rojo"),
    EST_PROXIMO: ("Llega pronto", "tb-ind"), EST_TRANSITO: ("En tránsito", "tb-azul"),
    EST_SIN_FECHA: ("Sin fecha", "tb-gris"),
}


def _dato(fila, columna: str) -> str:
    """Texto de una celda, o "" si no trae nada ("nan" aparece al juntar categorías sin esa columna)."""
    valor = str(fila.get(columna, "") or "").strip()
    return "" if valor.upper() in ("N/A", "NA", "NAN", "NONE", "-", "—") else valor


def _rotulo_ver(total: int, tope: int, abierto: bool) -> str:
    if abierto:
        return f"Ver solo los primeros {tope}"
    return "Ver el restante" if total - tope == 1 else f"Ver los {total - tope} restantes"


def _plazo(fila) -> tuple:
    """(texto, clase) de cuánto falta o cuánto lleva pasado el ETA."""
    if fila.get("ETAFecha") is None or pd.isna(fila.get("ETAFecha")):
        return "", ""
    dias = (fila["ETAFecha"] - hoy_rd()).days
    if dias < 0:
        return f"{texto_dias(-dias)} tarde", "tb-rojo"
    return ("hoy" if dias == 0 else "mañana" if dias == 1 else f"en {dias} días"), ""


def _html_ficha(fila, extras: list) -> str:
    """Todos los campos del embarque, incluidas las columnas (`extras`) que alguien haya
    agregado en el Sheet y que la app no gestiona."""
    categoria = fila["Categoria"]
    via = str(fila.get(COL_VIA, "") or "").strip()
    campos = [("BL", fila[COL_BL]), ("Descripción", fila[COL_DESC])]
    if _dato(fila, COL_MODELO):
        campos.append(("Modelo / Serie", fila[COL_MODELO]))
    campos += [
        ("Cantidad", fila[COL_CANT]),
        ("País de origen", fila[COL_PAIS]),
        ("Categoría", categoria),
        ("Empresa", fila.get("EmpresaTransito", "") or EMPRESA_SIN_ASIGNAR),
        ("Vía", via or VIA_MARITIMA),
        ("ETA", formato_eta(fila[COL_ETA])),
        ("Estado", texto_estado(fila["EstadoTexto"], fila["DiasRel"], via, sin_confirmar=True)),
    ]
    for columna in (COL_OC, COL_EE):
        if categoria in CATEGORIAS_CON_OC_EE and _dato(fila, columna):
            campos.append((columna, fila[columna]))
    if _dato(fila, COL_CLIENTE_STOCK):
        campos.append(("Cliente / Stock", fila[COL_CLIENTE_STOCK]))
    if fila.get("F_Salida"):
        campos.append(("Fecha de salida", formato_eta(fila["F_Salida"])))
    if es_numero(fila.get("DiasTransito")):
        campos.append(("En tránsito", texto_dias(fila["DiasTransito"])))
    campos.append(("¿Llegó?", str(fila.get(COL_LLEGO, "") or "").strip() or "Sin revisar"))
    if str(fila.get("Alerta", "") or "").strip():
        campos.append(("Atención", fila["Alerta"]))
    for extra in extras:
        campos.append((extra.replace("_", " "), fila[extra]))
    if str(fila.get(COL_ACTUALIZACION, "")).strip():
        autor = str(fila.get(COL_ACTUALIZADO_POR, "")).strip()
        campos.append(("Última actualización", f"{fila[COL_ACTUALIZACION]}" + (f" · {autor}" if autor else "")))
    campos.append(("Fila en el Sheet", fila.get("FilaSheet", "—")))
    return '<div class="ficha">' + "".join(
        f'<div class="ficha-fila"><div class="ficha-k">{esc(k)}</div><div class="ficha-v">{esc(v)}</div></div>'
        for k, v in campos) + "</div>"


def _html_fila_transito(fila, extras: list, abierta: bool = False) -> str:
    """Una fila de la tabla: los campos de siempre y, al abrirla, el resto."""
    bl, desc = _dato(fila, COL_BL) or "(sin BL)", _dato(fila, COL_DESC)
    referencias = " · ".join(f"{c} {_dato(fila, c)}" for c in (COL_OC, COL_EE) if _dato(fila, c))
    modelo, cliente = _dato(fila, COL_MODELO), _dato(fila, COL_CLIENTE_STOCK)
    cantidad, pais = _dato(fila, COL_CANT), _dato(fila, COL_PAIS)
    empresa = str(fila.get("EmpresaTransito", "") or "").strip() or EMPRESA_SIN_ASIGNAR
    estado, color = ESTADO_EN_TABLA.get(fila["EstadoTexto"], (fila["EstadoTexto"], ""))
    plazo, color_plazo = _plazo(fila)
    eta = formato_eta(fila[COL_ETA])
    via = _dato(fila, COL_VIA) or VIA_MARITIMA
    repetido = (f'<small class="tb-rojo" title="Este BL aparece en más de una fila">BL repetido, fila '
                f'{esc(fila.get("FilaSheet", "?"))}</small>' if fila.get("BLRepetido") else "")
    junto = ", ".join(t for t in (modelo, cliente) if t)
    chico = lambda t, c="": f'<small class="{c}">{esc(t)}</small>' if t else ""   # noqa: E731
    # esc() convierte lo vacío en «—»; en la tabla un dato que no se llenó queda en blanco.
    celdas = [
        esc(empresa),
        f'<b class="tb-n">{esc(bl)}</b>{chico(referencias)}{repetido}',
        f"<b>{esc(desc)}</b>{chico(junto, 'tb-cq')}",
        (f"{esc(modelo) if modelo else ''}{chico(cliente)}", "tb-dq"),
        (esc(cantidad) if cantidad else "", "tb-n"),
        esc(pais) if pais else "",
        (f"{esc(eta)}{chico(plazo, color_plazo)}", "tb-n"),
        f'<span class="{color}">{esc(estado)}</span>',
    ]
    movil = [
        (f'<b class="tb-n">{esc(bl)}</b>', f'<span class="{color}">{esc(estado)}</span>'),
        (f"<b>{esc(desc)}</b>", ""),
        (f'<span class="tb-gris">{esc(empresa)}</span>', f'<span class="tb-gris">{esc(pais)}</span>' if pais else ""),
        (f'<span class="tb-gris">ETA {esc(eta)}</span>', f'<span class="{color_plazo or "tb-gris"}">{esc(plazo)}</span>' if plazo else ""),
    ]
    dias_transito = fila.get("DiasTransito")
    detalle = tb.datos_fila([
        ("OC y EE", referencias, True), ("Modelo o serie", modelo, True), ("Cliente", cliente, True),
        ("Cantidad", cantidad, True),
        ("Categoría", fila["Categoria"]), ("Vía", via),
        ("Fecha de salida", formato_eta(fila["F_Salida"]) if fila.get("F_Salida") else ""),
        ("En tránsito", texto_dias(dias_transito) if es_numero(dias_transito) else ""),
    ])
    aviso = str(fila.get("Alerta", "") or "").strip()
    return tb.html_fila("tb-gT", celdas, movil,
                        f'<div class="tb-det">{detalle}'
                        + (f'<div class="tb-aviso">{esc(aviso)}</div>' if aviso else "")
                        + f'<details class="tb-ficha"><summary>Ver ficha completa</summary>{_html_ficha(fila, extras)}</details></div>',
                        abierta)


COLUMNAS_TRANSITO = ["Empresa", "BL y OC", "Descripción", ("Modelo y cliente", "tb-dq"), "Cant.", "País", "ETA", "Estado"]


def _tabla_transito(df: pd.DataFrame, tab_key: str, es_admin: bool):
    """La tabla de embarques. El administrador tiene además Editar y Eliminar dentro de cada fila abierta."""
    clave = _slug_css(tab_key)
    with st.container(key=f"tbl_{clave}", gap=None):
        encabezado_html_ = tb.encabezado_tabla("tb-gT", COLUMNAS_TRANSITO)
        if df.empty:
            st.markdown(encabezado_html_ + '<div class="tb-vacio">No hay embarques que coincidan con el filtro.</div>',
                        unsafe_allow_html=True)
            return
        ver_todos = st.session_state.get(f"ver_lista_{tab_key}", False)
        visibles = df if ver_todos else df.head(TOPE_LISTA)
        extras = columnas_extra(df)
        if not es_admin:
            st.markdown(encabezado_html_ + "".join(_html_fila_transito(r, extras) for _, r in visibles.iterrows()),
                        unsafe_allow_html=True)
            return
        st.markdown(encabezado_html_, unsafe_allow_html=True)
        por_borrar = st.session_state.get(f"borrar_fila_{tab_key}")
        for _, r in visibles.iterrows():
            bl, categoria = str(r[COL_BL]).strip(), r["Categoria"]
            clave_f = clave_fila("lst", tab_key, categoria, bl or "sin_bl", r.get("FilaSheet", ""))
            borrando = bool(por_borrar) and por_borrar[0] == clave_f
            with tb.fila_con_acciones(clave_f, _html_fila_transito(r, extras, borrando)):
                if not bl:
                    st.caption("Sin BL: no se puede gestionar desde aquí.")
                    continue
                if borrando:
                    _confirmar_eliminacion(por_borrar[1:], f"borrar_fila_{tab_key}", clave_f)
                    continue
                if st.button("Editar o cambiar ETA", key=f"lst_edit_{clave_f}", type="secondary"):
                    st.session_state["editar_bl"] = bl
                    st.session_state["editar_fila"] = r.get("FilaSheet")
                    st.session_state["seccion"] = "Editar"
                    st.rerun()
                with st.container(key=f"tblnk_{clave_f}", width="content"):
                    if st.button("Eliminar", key=f"lst_borrar_{clave_f}"):
                        st.session_state[f"borrar_fila_{tab_key}"] = (clave_f, bl, categoria, r.get("FilaSheet"),
                                                                      r.get(COL_ACTUALIZACION))
                        rerun_fragmento()


def _confirmar_eliminacion(pendiente, clave_estado: str, clave: str):
    """Segundo paso de Eliminar: el primer clic solo pregunta."""
    bl, categoria, n_fila, sello = pendiente
    st.warning(f"¿Eliminar definitivamente el BL {bl} (fila {n_fila} de {categoria})? "
               "No se puede deshacer. Si el embarque llegó, confirma la recepción en almacén para "
               "conservarlo en el histórico.")
    si = st.button("Sí, eliminar", key=f"si_del_{clave}", type="primary")
    no = st.button("Cancelar", key=f"no_del_{clave}")
    if si:
        ok, mensaje = eliminar_embarque(bl, categoria, fila_sugerida=n_fila, sello_esperado=sello)
        st.session_state.pop(clave_estado, None)
        if ok:
            registrar_log("Eliminado", bl, categoria, f"fila {n_fila}")
            invalidar_caches()
            st.rerun()
        else:
            st.error(mensaje)
    if no:
        st.session_state.pop(clave_estado, None)
        rerun_fragmento()


# ---------------------------------------------------------------------------
# GRÁFICA «POR LLEGAR»
# ---------------------------------------------------------------------------
def _semana_por_llegar(f, hoy):
    """0 = de hoy a dentro de 6 días. La última semana junta todo lo que llega después. None si ya venció."""
    if f is None or pd.isna(f) or f < hoy:
        return None
    return min((f - hoy).days // 7, SEMANAS_POR_LLEGAR - 1)


def _grafica_semanas(por_llegar: pd.DataFrame, clave: str, elegida):
    """Curva de lo que viene, por semana de 7 días desde hoy. Devuelve la semana tocada."""
    hoy = hoy_rd()
    semanas = [_semana_por_llegar(f, hoy) for f in por_llegar["ETAFecha"]]
    conteo = [semanas.count(i) for i in range(SEMANAS_POR_LLEGAR)]
    aereos = sum(es_aereo(v) for v in por_llegar[COL_VIA]) if COL_VIA in por_llegar.columns else 0
    por_via = (f'<div class="tb-via"><span>Marítimo: <b class="tb-n">{len(por_llegar) - aereos}</b></span>'
               f'<span>Aéreo: <b class="tb-n">{aereos}</b></span></div>')
    if sum(conteo) < 2:
        st.markdown(por_via, unsafe_allow_html=True)
        return None
    inicio = [hoy + timedelta(days=7 * i) for i in range(SEMANAS_POR_LLEGAR)]
    limite = hoy + timedelta(days=7 * SEMANAS_POR_LLEGAR)
    hay_despues = any(f is not None and not pd.isna(f) and f >= limite for f in por_llegar["ETAFecha"])
    ultima = SEMANAS_POR_LLEGAR - 1
    puntos = []
    for i, f in enumerate(inicio):
        nuevo_mes = i == 0 or f.month != inicio[i - 1].month
        puntos.append({"n": conteo[i], "eje": f"{f.day}+" if hay_despues and i == ultima else f.day,
                       "sub": MESES_ES_CORTO[f.month] if nuevo_mes else ""})

    cuantos = lambda n: f"{n} embarque{'' if n == 1 else 's'}"   # noqa: E731
    encabezado_ = por_via   # sin título (v6.1); al tocar una semana, qué llega en ella
    if elegida is not None:
        f = inicio[elegida]
        desde = f"{'Desde el' if hay_despues and elegida == ultima else 'Semana del'} {f.day} {MESES_ES_CORTO[f.month]}"
        nombres = list(dict.fromkeys(d for d, s in zip(por_llegar[COL_DESC], semanas) if s == elegida))
        lista = ", ".join(nombres[:3]) + (f" y {len(nombres) - 3} más" if len(nombres) > 3 else "")
        encabezado_ += f'<div class="tb-h2"><span>{esc(f"{desde}, {cuantos(conteo[elegida])}" + (f": {lista}" if lista else ""))}</span></div>'

    html = tb.html_curva(clave, puntos, [(0, SEMANAS_POR_LLEGAR, tb.AZUL, tb.TURQUESA)], elegida)
    return tb.curva(clave, encabezado_, html, list(range(SEMANAS_POR_LLEGAR)),
                    lambda i: f"Semana del {inicio[i].day} {MESES_ES_CORTO[inicio[i].month]}: {cuantos(conteo[i])} por llegar")


# ---------------------------------------------------------------------------
# DASHBOARD
# ---------------------------------------------------------------------------
def selector_horizontal(label: str, opciones: list, key: str, default=None, formato=None,
                        ancho: str = "stretch"):
    """Segmented control cuando la versión de Streamlit lo trae; radio horizontal
    si no. Sustituye a st.tabs para las categorías: con tabs, Streamlit ejecuta el
    cuerpo de TODAS las pestañas en cada rerun aunque el usuario vea una sola."""
    formato = formato or (lambda x: str(x))
    extra = {} if key in st.session_state else {"default": default or opciones[0]}
    if hasattr(st, "segmented_control"):
        # required=True: pulsar la opción ya elegida no la deselecciona. Sin esto, tocar la
        # sección activa mandaba al Dashboard y tocar la categoría activa dejaba el control sin
        # nada marcado mientras se mostraba «Todos».
        elegido = st.segmented_control(
            label, opciones, key=key, format_func=formato,
            label_visibility="collapsed", width=ancho, required=True, **extra,
        )
    else:
        elegido = st.radio(label, opciones, key=key, horizontal=True,
                           format_func=formato, label_visibility="collapsed")
    return elegido or (default or opciones[0])


def _archivar(fila, clave: str, df=None):
    """Indicación en «Acciones sobre un embarque» de dónde se pasa a almacén.

    Antes aquí había un botón «Marcar como recibido» con su propio formulario.
    Pero estas listas solo contienen embarques en TRÁNSITO (sin '¿Llegó?' en SI),
    así que el botón nunca podía archivar: siempre terminaba en el aviso de que
    falta la llegada. La declaración y la recepción en almacén se registran en
    «Puerto/Aeropuerto · Estatus», con la fecha junto al botón azul."""
    lugar = "aeropuerto" if es_aereo(fila.get(COL_VIA, "")) else "puerto"
    if es_llego_si(fila.get(COL_LLEGO, "")):
        st.caption(f"La declaración y la recepción en almacén se confirman en «{VISTA_EN_PROCESO_PUERTO}».")
    else:
        st.caption(f"Cuando llegue a {lugar}: confirma la llegada ('¿Llegó?' en SI) y después registra la "
                   f"declaración y la recepción en almacén en «{VISTA_EN_PROCESO_PUERTO}».")


def _paso_declaracion(fila, clave: str, bl: str, categoria: str, salida=st):
    """Paso 'Declaración': la fecha va junto al botón, en el mismo renglón. Dentro de un form, cambiar la
    fecha no recarga la pantalla: solo el botón escribe. `salida` es dónde se pinta un error."""
    with st.form(f"form_decl_{clave}", border=False, width="content"):
        with st.container(horizontal=True, vertical_alignment="bottom", horizontal_alignment="center"):
            fecha = st.date_input("Fecha de declaración", value=hoy_rd(), format="DD/MM/YYYY", key=f"fdecl_{clave}", width=172)
            enviar = st.form_submit_button("Confirmar declaración", type="primary")
    if enviar:
        ok, mensaje = fijar_fecha_declaracion(bl, categoria, fecha=fecha,
                                              fila_sugerida=fila.get("FilaSheet"),
                                              sello_esperado=fila.get(COL_ACTUALIZACION))
        if ok:
            registrar_log("Declaración registrada", bl, categoria, fecha.isoformat())
            invalidar_caches()
            st.rerun()
        else:
            salida.error(mensaje)


DESTINOS_RECEPCION = ["Entró a almacén", "Venta CIF", "Enviado al Cliente"]
AYUDA_DESTINO = ("Con Venta CIF o Enviado al Cliente se archiva con la fecha de declaración, "
                 "sin fecha de almacén (la fecha de recepción se ignora).")


def _paso_almacen(fila, clave: str, bl: str, categoria: str, salida=st):
    """Paso 'Recepción en almacén' (archiva): fecha, destino y botón en un renglón. Venta CIF y Enviado al
    Cliente (decisión #30) son excluyentes entre sí; con cualquiera de los dos no hay fecha de almacén."""
    with st.form(f"form_alm_{clave}", border=False, width="content"):
        with st.container(horizontal=True, vertical_alignment="bottom", horizontal_alignment="center"):
            fecha = st.date_input("Fecha de recepción", value=hoy_rd(), format="DD/MM/YYYY", key=f"alm_{clave}", width=172)
            destino = st.selectbox("Destino", DESTINOS_RECEPCION, key=f"dest_{clave}", help=AYUDA_DESTINO, width=212)
            enviar = st.form_submit_button("Confirmar recepción", type="primary")
    if enviar:
        venta_cif = destino == "Venta CIF"
        enviado = destino == "Enviado al Cliente"
        ok, mensaje = marcar_como_recibido(bl, categoria, fila_sugerida=fila.get("FilaSheet"),
                                           fecha_almacen=None if (venta_cif or enviado) else fecha,
                                           venta_cif=venta_cif, enviado_cliente=enviado,
                                           sello_esperado=fila.get(COL_ACTUALIZACION))
        if ok:
            registrar_log("Recibido", bl, categoria,
                          "Venta CIF" if venta_cif else "Enviado al Cliente" if enviado
                          else f"almacén={fecha.isoformat()}")
            invalidar_caches()
            st.rerun()
        elif str(mensaje).startswith("FALTAN_ETAPAS::"):
            if ETAPAS_PUERTO[0] in str(mensaje):
                # Declaración puesta a mano en el Sheet sin '¿Llegó?' en SI.
                salida.error("Este embarque tiene fecha de declaración pero no la llegada confirmada. "
                         f"Pon '¿Llegó?' en SI en la pestaña '{categoria}' del Sheet (o quita la "
                         "declaración) y pulsa ↻ Actualizar.")
            else:
                salida.error("La pantalla estaba desactualizada: a este embarque le falta la "
                         "declaración. Pulsa ↻ Actualizar y vuelve a intentarlo.")
        else:
            salida.error(mensaje)


def _panel_correccion(fila, clave: str, bl: str, categoria: str, declarado: bool, es_aerea: bool):
    """Corregir = elegir QUÉ se corrige y se ve solo ese campo con su botón.
    Antes eran una etapa en radio, una fecha, 'Ir a esta etapa' y, más abajo, otra
    fecha y otro botón: no quedaba claro cuál tocar."""
    nombre_llegada = "llegada al aeropuerto" if es_aerea else "llegada a puerto"
    llegada = parsear_fecha(fila.get(COL_ETA, ""))
    decl = fila.get("F_Declaracion") if declarado else None
    opciones = {"llegada": f"Cambiar la fecha de {nombre_llegada}"
                           + (f" (hoy: {formato_eta(llegada)})" if llegada else "")}
    if declarado:
        opciones["declaracion"] = "Cambiar la fecha de declaración" + (f" (hoy: {formato_eta(decl)})" if decl else "")
        opciones["quitar_decl"] = "Quitar la declaración (volver a «Llegada»)"
    opciones["no_llego"] = "Esta carga todavía no ha llegado (deshacer llegada)"
    sello = fila.get(COL_ACTUALIZACION)
    n_fila = fila.get("FilaSheet")

    def _listo(ok, mensaje, accion, detalle=""):
        if ok:
            registrar_log(accion, bl, categoria, detalle)
            invalidar_caches()
            st.rerun()
        else:
            st.error(mensaje)

    with st.expander("✏️ Corregir fechas"):
        que = st.radio("¿Qué quieres corregir?", list(opciones), index=None,
                       format_func=opciones.get, key=f"corr_que_{clave}")
        if que == "llegada":
            nueva = st.date_input(f"Fecha de {nombre_llegada}", value=llegada or hoy_rd(),
                                  format="DD/MM/YYYY", key=f"fll_{clave}_{llegada}")
            st.caption("Es el ETA ya confirmado del embarque. No puede ser futura ni posterior a la declaración.")
            if st.button("Guardar fecha de llegada", key=f"fll_btn_{clave}", width="stretch",
                         disabled=nueva == llegada):
                ok, mensaje = actualizar_embarque(bl, categoria, {COL_ETA: nueva.isoformat()},
                                                  fila_sugerida=n_fila,
                                                  sello_esperado=str(sello or "").strip())
                _listo(ok, mensaje, "Llegada a puerto corregida",
                       f"{llegada.isoformat() if llegada else 'vacío'} → {nueva.isoformat()}")
        elif que == "declaracion":
            nueva = st.date_input("Fecha de declaración", value=decl or hoy_rd(),
                                  format="DD/MM/YYYY", key=f"fdc_{clave}_{decl}")
            if st.button("Guardar fecha de declaración", key=f"fdc_btn_{clave}", width="stretch",
                         disabled=nueva == decl):
                ok, mensaje = fijar_fecha_declaracion(bl, categoria, fecha=nueva, fila_sugerida=n_fila,
                                                      sobrescribir=True, sello_esperado=sello)
                _listo(ok, mensaje, "Declaración corregida", nueva.isoformat())
        elif que == "quitar_decl":
            st.caption("Borra la fecha de declaración y deja el embarque en «Llegada», "
                       "conservando la llegada ya confirmada.")
            if st.button("Quitar declaración", key=f"qd_btn_{clave}", width="stretch"):
                ok, mensaje = avanzar_estado_puerto(bl, categoria, ETAPAS_PUERTO[0], fila_sugerida=n_fila,
                                                    sello_esperado=sello)
                _listo(ok, mensaje, f"Etapa ajustada a '{ETAPAS_PUERTO[0]}'")
        elif que == "no_llego":
            st.caption("Va más atrás todavía: borra la declaración y marca «¿Llegó?» en NO. "
                       "Úsalo cuando la llegada misma se confirmó por error.")
            if st.button("Deshacer llegada", key=f"undo_{clave}", width="stretch"):
                ok, mensaje = marcar_no_llego(bl, categoria, fila_sugerida=n_fila, sello_esperado=sello)
                _listo(ok, mensaje, "Llegada deshecha")


# ---------------------------------------------------------------------------
# PUERTO / AEROPUERTO
# ---------------------------------------------------------------------------
def _que_falta(fila, cargo) -> tuple:
    """(texto, clase) del siguiente pendiente del embarque, para la columna «Qué falta»."""
    if not _lleno(fila.get("F_Declaracion")):
        return "Declarar", "tb-ambar"
    pendientes = tz.pendientes_de(cargo)
    adicionales = len([p for p in pendientes if p != "IMPUESTOS"])
    partes = (["Impuestos"] if "IMPUESTOS" in pendientes else []) + (
        [f"{adicionales} adicional{'' if adicionales == 1 else 'es'}"] if adicionales else [])
    return (" y ".join(partes), "") if partes else ("Recibir en almacén", "tb-verde")


def _html_fila_puerto(fila, cargo, es_admin: bool, con_pagos: bool) -> str:
    """Una fila de Puerto/Aeropuerto; al abrirla, la ruta de pasos. `con_pagos=False` (rol compras, que
    no ve Estatus de Pago): el diagrama de tres pasos de siempre, sin impuestos ni adicionales."""
    es_aerea = es_aereo(fila.get(COL_VIA, ""))
    bl = _dato(fila, COL_BL)
    cliente, categoria = _dato(fila, COL_CLIENTE_STOCK), fila["Categoria"]
    empresa = str(fila.get("EmpresaTransito", "") or "").strip() or EMPRESA_SIN_ASIGNAR
    fechas = fechas_flujo_de_fila(fila)
    llegada, declaracion = fechas[ETAPAS_PUERTO[0]], fechas[ETAPAS_PUERTO[1]]
    fecha_liq = tz.liquidacion_de(fila)[0]
    dias = fila.get("DiasEnPuerto")
    lugar = "aeropuerto" if es_aerea else "puerto"
    rojo = es_numero(dias) and dias >= DIAS_ROJO_PUERTO
    cuanto = (f'<b class="{"tb-rojo " if rojo else ""}tb-n" title="{esc(texto_dias(dias))} en {lugar}">{int(dias)}</b> '
              f'<span class="tb-gris">{"día" if dias == 1 else "días"}</span>' if es_numero(dias) else "")
    falta, color = _que_falta(fila, cargo)
    repetido = (f'<small class="tb-rojo">BL repetido, fila {esc(fila.get("FilaSheet", "?"))}</small>'
                if fila.get("BLRepetido") else "")

    avisos = []
    if not str(fila.get("EtapaActual", "")).strip() and str(fila.get("Alerta", "") or "").strip():
        avisos.append(esc(fila.get("Alerta")))
    transito = fila.get("DiasTransito")
    if es_numero(transito) and transito < 0:
        avisos.append("La fecha de salida es posterior a la llegada: corrígela en el Sheet.")
    raro = str(fila.get("FlujoRaro", "") or "").strip()
    if raro:
        avisos.append(f"Fechas fuera de orden: {esc(raro)} Los contadores de este embarque no son confiables.")

    if con_pagos:
        siguiente = ("Almacén" if _lleno(declaracion) else "Declaración") if es_admin and bl else ""
        ruta = tz.html_cinta(llegada, declaracion, None, cargo, "", fecha_liq, siguiente)
        pasos = tz.pasos_ruta(llegada, declaracion, None, cargo, "", fecha_liq)
        if pasos[1][1] == "no":   # sin declarar es lo primero que hay que hacer: en ámbar, como «Declarar»
            pasos[1] = (pasos[1][0], "amb", *pasos[1][2:])
        mini = tz.html_mini(pasos)
    else:
        ruta = html_flujo(fechas, str(fila.get("EtapaActual", "")).strip(), es_aerea=es_aerea)
        mini = f"{'Declarado' if _lleno(declaracion) else 'Sin declarar'}"
    detalle = ('<div class="tb-det">' + ruta + "".join(f'<div class="tb-aviso">{a}</div>' for a in avisos)
               + '<div style="height:.7rem"></div>'
               + tb.datos_fila([("Empresa", empresa, True), ("Cliente", cliente, True)]) + "</div>")
    celdas = [
        f'<b class="tb-n">{esc(bl) or "(sin BL)"}</b><small>{esc(empresa)}</small>{repetido}',
        f"<b>{esc(_dato(fila, COL_DESC))}</b>" + (f"<small>{esc(cliente)}</small>" if cliente else ""),
        esc(categoria), (cuanto, "tb-dias"), mini, f'<span class="{color}">{esc(falta)}</span>',
    ]
    movil = [(f'<b class="tb-n">{esc(bl) or "(sin BL)"}</b>', cuanto),
             (f"<b>{esc(_dato(fila, COL_DESC))}</b>", ""),
             (f'<span class="tb-gris">{esc(categoria)}</span>', f'<span class="{color}">{esc(falta)}</span>')]
    return tb.html_fila("tb-gP", celdas, movil, detalle)


def _acciones_puerto(fila, clave: str, bl: str, categoria: str, cargo):
    """La fecha y el botón del paso que toca, y «Más» con lo que es raro: corregir y liquidar."""
    declarado = _lleno(fila.get("F_Declaracion"))
    es_aerea = es_aereo(fila.get(COL_VIA, ""))
    with st.container(key=f"tzacc_{clave}", horizontal=True, horizontal_alignment="center", vertical_alignment="bottom"):
        error = st.empty()   # antes del formulario: el mensaje sale encima y no descuadra los botones
        paso = _paso_almacen if declarado else _paso_declaracion
        paso(fila, clave, bl, categoria, salida=error)
        with st.popover("Más"):
            _panel_correccion(fila, clave, bl, categoria, declarado, es_aerea)
            tz.control_liquidacion(fila, clave, categoria, categoria, cargo)


@st.fragment
def _vista_puerto(df: pd.DataFrame, rol: str, datos: dict):
    """Lo que ya llegó y sigue en puerto o aeropuerto. Empresa manda y Categoría la sigue: las opciones de
    Categoría salen de la Empresa elegida (así nunca ofrece una vacía) y, si la elegida ya no existe en
    ella, vuelve a «Todas». Empresa siempre cuenta el total, para que elegir una categoría no parezca un error."""
    es_admin = rol == "admin"
    con_pagos = rol != "compras"   # ese rol no ve Estatus de Pago: conserva el diagrama de siempre
    if con_pagos:
        st.markdown(tz.CSS, unsafe_allow_html=True)
    opciones_emp = _opciones_empresa(df)
    emp = valor_previo("puerto_empresa", opciones_emp, "Todas")
    de_la_empresa = df if emp == "Todas" else df[df["EmpresaTransito"] == emp]
    existentes = set(de_la_empresa["Categoria"])
    opciones_cat = (["Todas"] + [c for c in CATEGORIAS if c in existentes]
                    + sorted(c for c in existentes if c not in CATEGORIAS))
    cat = valor_previo("puerto_categoria", opciones_cat, "Todas")
    with st.container(key="tbflt_puerto", horizontal=True):
        emp_sel = selectbox_sincronizado("Empresa", opciones_emp, "puerto_empresa", str, emp)
        cat_sel = selectbox_sincronizado("Categoría", opciones_cat, "puerto_categoria", str, cat)
        if st.button("Limpiar", key="limpiar_puerto"):
            if (emp_sel, cat_sel, st.session_state.get("filtro_puerto", "todos")) == ("Todas", "Todas", "todos"):
                st.session_state["ir_a_categoria"] = "Todos"   # nada que limpiar: vuelve a Tránsito (v6.1)
                st.rerun()
            limpiar_filtro("puerto_empresa")
            limpiar_filtro("puerto_categoria")
            st.session_state.pop("filtro_puerto", None)
            rerun_fragmento()
        tb.pie_filtros({st.session_state["puerto_empresa_wk"]: "Todas", st.session_state["puerto_categoria_wk"]: "Todas"})
    vista = df if emp_sel == "Todas" else df[df["EmpresaTransito"] == emp_sel]
    if cat_sel != "Todas":
        vista = vista[vista["Categoria"] == cat_sel]

    # -------------------- CONTENEDORES --------------------
    dias = pd.Series([d if es_numero(d) else -1 for d in vista["DiasEnPuerto"]], index=vista.index, dtype=float)
    sin_declarar = pd.Series([not _lleno(f) for f in vista["F_Declaracion"]], index=vista.index, dtype=bool)
    con_dias = dias[dias >= 0]
    filtro = st.session_state.get("filtro_puerto", "todos")
    tocado = tb.contenedores("puerto", [
        dict(id="todos", titulo="En puerto", valor=len(vista), pie="embarque" if len(vista) == 1 else "embarques", color="teal",
             activo=filtro == "todos", base=True),
        dict(id="viejos", titulo=f"{DIAS_ROJO_PUERTO} días o más", valor=int((dias >= DIAS_ROJO_PUERTO).sum()), pie="en puerto",
             color="rojo", activo=filtro == "viejos"),
        dict(id="sin_declarar", titulo="Sin declarar", valor=int(sin_declarar.sum()), pie="falta la declaración", color="ambar",
             activo=filtro == "sin_declarar"),
        dict(id="promedio", titulo="Promedio", valor=f"{con_dias.mean():.0f}" if len(con_dias) else "—", pie="días en puerto",
             color="indigo", fijo=True),
    ])
    if tocado and tocado != "promedio":
        st.session_state["filtro_puerto"] = "todos" if tocado == filtro else tocado
        rerun_fragmento()
    if filtro != "todos":
        vista = vista[dias >= DIAS_ROJO_PUERTO] if filtro == "viejos" else vista[sin_declarar]
    orden = vista.loc[dias.loc[vista.index].sort_values(ascending=False, kind="stable").index]

    cargos = {}
    if con_pagos:
        cargos, aviso_cargos = tz.leer_cargos(datos, orden[COL_BL])
        if aviso_cargos:
            st.caption(aviso_cargos)

    # -------------------- TABLA --------------------
    ver_todos = st.session_state.get("ver_todos_puerto", False)
    visibles = orden if ver_todos else orden.head(TOPE_PROCESO)
    with st.container(key="tbl_puerto", gap=None):
        cabeza = tb.encabezado_tabla("tb-gP", ["BL y empresa", "Descripción y cliente", "Categoría", "En puerto",
                                               "Ruta" if con_pagos else "Declaración", "Qué falta"])
        filas = [(r, cargos.get(clave_bl(str(r[COL_BL]).strip()))) for _, r in visibles.iterrows()]
        if not filas:
            cabeza += '<div class="tb-vacio">No hay embarques en puerto o aeropuerto con ese filtro.</div>'
        if not es_admin:
            st.markdown(cabeza + "".join(_html_fila_puerto(r, c, False, con_pagos) for r, c in filas), unsafe_allow_html=True)
        else:
            st.markdown(cabeza, unsafe_allow_html=True)
            for r, cargo in filas:
                bl = str(r[COL_BL]).strip()
                clave = clave_fila(VISTA_EN_PROCESO_PUERTO, r["Categoria"], bl or "sin_bl", r.get("FilaSheet", ""))
                with tb.fila_con_acciones(clave, _html_fila_puerto(r, cargo, True, True)):
                    if bl:
                        _acciones_puerto(r, clave, bl, r["Categoria"], cargo)
                    else:
                        st.caption("Sin BL: no se puede gestionar desde aquí.")
    if len(orden) > TOPE_PROCESO:
        with st.container(key="tblnk_puerto", horizontal=True):
            if st.button(_rotulo_ver(len(orden), TOPE_PROCESO, ver_todos), key="btn_ver_todos_puerto"):
                st.session_state["ver_todos_puerto"] = not ver_todos
                rerun_fragmento()


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def tabla_exportable(df: pd.DataFrame) -> pd.DataFrame:
    """La vista tal como se está viendo, lista para Excel: sin columnas internas,
    con el estado ya redactado, las fechas legibles y los contadores del flujo."""
    if df.empty:
        return pd.DataFrame(columns=[COL_BL, "Descripción", "Estado"])
    salida = pd.DataFrame({
        "BL": df[COL_BL],
        "OC": df[COL_OC] if COL_OC in df.columns else "",
        "EE": df[COL_EE] if COL_EE in df.columns else "",
        "Cliente / Stock": df[COL_CLIENTE_STOCK] if COL_CLIENTE_STOCK in df.columns else "",
        "Descripción": df[COL_DESC],
        "Modelo/Serie": df[COL_MODELO] if COL_MODELO in df.columns else "",
        "Cantidad": df[COL_CANT],
        "País de origen": df[COL_PAIS],
        "Vía": (df[COL_VIA].replace("", VIA_MARITIMA) if COL_VIA in df.columns
               else VIA_MARITIMA),
        "ETA": [formato_eta(v) for v in df[COL_ETA]],
        "¿Llegó?": df[COL_LLEGO] if COL_LLEGO in df.columns else "",
        "Estado": [texto_estado(e, d, v, sin_confirmar=not str(et).strip()) for e, d, v, et in
                   zip(df["EstadoTexto"], df["DiasRel"],
                       df[COL_VIA] if COL_VIA in df.columns else [""] * len(df),
                       df["EtapaActual"])],
        "Etapa": df["EtapaActual"],
        "Categoría": df["Categoria"],
        "Salida": [formato_eta(f) if f else "" for f in df["F_Salida"]],
        "Llegada a puerto": [formato_eta(f) if f else "" for f in df["F_Puerto"]],
        "Declaración": [formato_eta(f) if f else "" for f in df["F_Declaracion"]],
        "Días en tránsito": df["DiasTransito"],
        "Días en puerto": df["DiasEnPuerto"],
        "Alerta operativa": df["Alerta"],
    })
    for extra in columnas_extra(df):
        salida[extra] = df[extra]
    if COL_ACTUALIZACION in df.columns:
        salida["Última actualización"] = df[COL_ACTUALIZACION]
    if COL_ACTUALIZADO_POR in df.columns:
        salida["Actualizado por"] = df[COL_ACTUALIZADO_POR]
    return salida.reset_index(drop=True)


@st.cache_data(show_spinner=False, ttl=600)
def _df_a_excel(df: pd.DataFrame, hoja: str) -> bytes:
    """Cacheado a propósito: st.download_button exige los bytes por adelantado,
    así que sin caché se reconstruía el Excel completo en CADA rerun de la
    pantalla (cada tecla del buscador, cada clic de filtro)."""
    buffer = io.BytesIO()
    nombre = "".join(c for c in hoja if c.isalnum() or c == " ")[:28] or "Datos"
    # Una cadena que empieza por =, +, - o @ la interpreta Excel como fórmula al
    # abrir el archivo; se prefija con ' para que quede como texto literal.
    df = df.map(lambda v: f"'{v}" if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v)
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=nombre)
    return buffer.getvalue()


def _franja_llegadas(df: pd.DataFrame, tab_key: str):
    """El ETA vencido no dice si la mercancía llegó, solo que la fecha pasó. Esta franja hace la
    pregunta directa —¿llegó, sí o no?— de un embarque a la vez, y con la respuesta el embarque
    entra al flujo (SI) o queda registrado como retrasado (NO). Primero los que nadie ha revisado y
    después los ya verificados como retrasados, que solo pueden confirmarse o cambiar de ETA.

    Confirmar con SI toma el ETA de la fila como fecha de llegada: no hay que teclear la fecha dos
    veces. Por eso el ETA va a la vista, y si llegó otro día se corrige antes desde 'Editar'."""
    pendientes = df[(df["EstadoTexto"] == EST_PUERTO) & (df[COL_BL].astype(str).str.strip() != "")]
    retrasados = df[(df["EstadoTexto"] == EST_RETRASADO) & (df[COL_BL].astype(str).str.strip() != "")]
    cola = pd.concat([pendientes, retrasados])
    if cola.empty:
        return
    clave_i = f"franja_{tab_key}"
    i = min(max(int(st.session_state.get(clave_i, 0)), 0), len(cola) - 1)
    r = cola.iloc[i]
    bl, categoria = str(r[COL_BL]).strip(), r["Categoria"]
    clave = clave_fila(tab_key, categoria, bl, r.get("FilaSheet", ""))
    plazo, _ = _plazo(r)
    with st.container(key=f"tbconf_{_slug_css(tab_key)}", horizontal=True, vertical_alignment="center",
                      horizontal_alignment="center"):
        st.markdown(f'<div class="tb-conf"><b>¿Ya llegó?</b><b>{esc(r[COL_DESC])}</b><span class="tb-gris tb-n">{esc(bl)}</span>'
                    f'<span class="tb-gris">ETA {esc(formato_eta(r[COL_ETA]))}</span><span class="tb-rojo">{esc(plazo)}</span></div>',
                    unsafe_allow_html=True)
        lugar = "al aeropuerto" if es_aereo(r.get(COL_VIA, "")) else "a puerto"
        si = st.button(f"Sí, llegó {lugar}", key=f"si_llego_{clave}", type="primary",
                       help="El ETA queda como fecha de llegada. Si llegó otro día, corrige antes el ETA en «Editar».")
        no = (st.button("No, está retrasado", key=f"no_llego_{clave}") if r["EstadoTexto"] == EST_PUERTO else False)
        if len(cola) > 1:
            # Contenedor propio: si no caben en el renglón, las dos flechas bajan juntas.
            with st.container(key=f"tbpag_{_slug_css(tab_key)}", horizontal=True, vertical_alignment="center", width="content"):
                if st.button("‹", key=f"franja_ant_{_slug_css(tab_key)}", help="Anterior", disabled=i == 0):
                    st.session_state[clave_i] = i - 1
                    rerun_fragmento()
                st.markdown(f'<div class="tb-gris tb-n">{i + 1} de {len(cola)}</div>', unsafe_allow_html=True)
                if st.button("›", key=f"franja_sig_{_slug_css(tab_key)}", help="Siguiente", disabled=i == len(cola) - 1):
                    st.session_state[clave_i] = i + 1
                    rerun_fragmento()
    if not (si or no):
        return
    accion = confirmar_llegada if si else marcar_no_llego
    ok, mensaje = accion(bl, categoria, fila_sugerida=r.get("FilaSheet"), sello_esperado=r.get(COL_ACTUALIZACION))
    if ok:
        registrar_log("Llegada confirmada" if si else "Marcado como retrasado", bl, categoria, f"ETA {r[COL_ETA]}")
        invalidar_caches()
        st.rerun()
    st.error(mensaje)
    st.caption(f"Marca '¿Llegó? SI/NO', ya sea corrigiendo esa celda en la pestaña '{categoria}' del Sheet, "
               "o actualizando los datos y repitiendo la acción aquí en la aplicación.")


def _opciones_empresa(df: pd.DataFrame) -> list:
    """Empresas presentes: primero las del Grupo en su orden, después otras y al final «Sin empresa»."""
    existentes = set(df["EmpresaTransito"]) if "EmpresaTransito" in df.columns else set()
    orden = [e for e in EMPRESAS_PAGO if e in existentes]
    orden += sorted(e for e in existentes if e not in EMPRESAS_PAGO and e != EMPRESA_SIN_ASIGNAR)
    return ["Todas"] + orden + ([EMPRESA_SIN_ASIGNAR] if EMPRESA_SIN_ASIGNAR in existentes else [])


def _limpiar_transito(tab_key: str):
    """Se asigna el valor vacío en vez de borrar la clave: así el navegador también borra lo escrito
    (con la clave borrada, el texto se quedaba en la caja y volvía a filtrar con el siguiente toque)."""
    st.session_state[f"busca_{tab_key}"] = ""
    st.session_state[f"tbtoque_sem_{_slug_css(tab_key)}"] = None
    st.session_state.pop(f"estado_{tab_key}", None)
    for k in ("pais", "mes_eta", "empresa"):
        limpiar_filtro(f"{k}_{tab_key}")


VER_RECIBIDAS = "Recibidas"   # contenedor de Tránsito que muestra lo archivado este mes, sin salir de la pantalla


def _tabla_recibidas(df: pd.DataFrame, clave: str, vigente: dict, buscado: str, datos: dict):
    """Lo recibido en el mes en curso, con los filtros de Tránsito. Solo consulta: liquidar, corregir fechas o
    devolver a puerto se hace en el Histórico."""
    st.markdown(uh.CSS + tz.CSS, unsafe_allow_html=True)
    filas = []
    for f in df.to_dict("records"):
        llegada = parsear_fecha(f.get(COL_FECHA_LLEGADA_PUERTO, "")) or parsear_fecha(f.get(COL_ETA, ""))
        almacen = parsear_fecha(f.get(COL_FECHA_ALMACEN, ""))
        empresa = empresa_de_embarque(str(f.get("Categoria_Origen", "")).strip(), f.get(COL_EMPRESA_EMBARQUE, ""))
        texto = _norm(" ".join(str(f.get(c, "") or "") for c in (COL_BL, COL_DESC, COL_MODELO, COL_CLIENTE_STOCK, COL_OC)))
        if (vigente["pais"] not in ("Todos", str(f.get(COL_PAIS, "")).strip()) or vigente["empresa"] not in ("Todas", empresa)
                or vigente["mes_eta"] not in ("Todos", _clave_mes_eta(llegada)) or buscado not in texto):
            continue
        dias = (almacen - llegada).days if almacen and llegada and almacen >= llegada else None
        filas.append((f, empresa, dias, (llegada, parsear_fecha(f.get(COL_FECHA_DECLARACION, "")), almacen)))
    cargos, aviso = tz.leer_cargos(datos, [f.get(COL_BL) for f, *_ in filas]) if filas else ({}, "")
    if aviso:
        st.caption(aviso)
    with st.container(key=f"tbl_rec_{clave}", gap=None):
        st.markdown(tb.encabezado_tabla("tb-gH", ["Empresa", "BL", "Descripción", "Origen", "Recibido", "Puerto a almacén", "Estado"])
                    + ("".join(uh.html_fila_recibido(f, empresa, f["FechaParsed"], tz.liquidacion_de(f)[0], dias,
                                                     cargos.get(clave_bl(str(f.get(COL_BL, "")).strip())), fechas)
                               for f, empresa, dias, fechas in filas)
                       or '<div class="tb-vacio">Nada recibido este mes con ese filtro.</div>'), unsafe_allow_html=True)
    with st.container(key=f"tblnk_rec_{clave}", horizontal=True):
        if st.button("Ver en Histórico", key=f"ir_historico_{clave}"):
            st.session_state["seccion"] = "Histórico"
            st.rerun()


@st.fragment
def _render_categoria(df: pd.DataFrame, rol: str, tab_key: str, recibidas: pd.DataFrame, conteo_categorias: dict, datos: dict):
    es_admin = rol == "admin"
    if tab_key != "Todos" and "Categoria_Origen" in recibidas.columns:
        recibidas = recibidas[recibidas["Categoria_Origen"].astype(str).str.strip() == tab_key]
    clave = _slug_css(tab_key)
    hoy = hoy_rd()

    # -------------------- FILTROS --------------------
    # Las OPCIONES salen de todo lo que hay en esta vista (no cambian al filtrar, para que la opción
    # elegida nunca desaparezca). Sin cantidades: ya las dicen los contenedores (v6.3). La selección
    # vigente se lee con valor_previo porque los widgets todavía no se han dibujado en esta pasada.
    existentes_mes = set(df["MesETA"])
    opciones = {
        "pais": ["Todos"] + sorted({p for p in df[COL_PAIS] if str(p).strip()}),
        "mes_eta": ["Todos"] + sorted(k for k in existentes_mes if k != "sin_eta")
                   + (["sin_eta"] if "sin_eta" in existentes_mes else []),
        "empresa": _opciones_empresa(df),
    }
    columnas = {"pais": COL_PAIS, "mes_eta": "MesETA", "empresa": "EmpresaTransito"}
    vigente = {k: valor_previo(f"{k}_{tab_key}", o, o[0]) for k, o in opciones.items()}
    estado_sel = st.session_state.get(f"estado_{tab_key}", "Todos")
    buscado = _norm(str(st.session_state.get(f"busca_{tab_key}", "") or ""))
    semana = st.session_state.get(f"tbtoque_sem_{clave}") if tab_key == "Todos" else None

    def _recortar(d, con_estado: bool = True):
        """`d` con los filtros vigentes. `con_estado` incluye contenedor y semana."""
        for k, columna in columnas.items():
            if vigente[k] != opciones[k][0] and columna in d.columns:
                d = d[d[columna] == vigente[k]]
        if buscado:
            d = d[d["Buscar"].str.contains(buscado, regex=False, na=False)]
        if con_estado and "EstadoTexto" in d.columns:
            if estado_sel != "Todos":
                d = d[d["EstadoTexto"] == estado_sel]
            if semana is not None:
                d = d[[_semana_por_llegar(f, hoy) == semana for f in d["ETAFecha"]]]
        return d

    rotulos = {"pais": "País", "mes_eta": "Llegada por mes", "empresa": "Empresa"}
    with st.container(key=f"tbflt_{clave}", horizontal=True):
        st.text_input("Buscar", key=f"busca_{tab_key}", placeholder="BL, descripción, modelo, OC o cliente")
        # Solo en teléfono y tableta: allá la barra de categorías no cabe (el CSS la oculta).
        otra = selectbox_sincronizado("Categoría", list(conteo_categorias), f"tbfijo_movil_{tab_key}",
                                      lambda c: f"{c}, {conteo_categorias[c]}", tab_key)
        if otra != tab_key:
            st.session_state["ir_a_categoria"] = otra
            st.rerun()
        for k, o in opciones.items():
            selectbox_sincronizado(rotulos[k], o, f"{k}_{tab_key}",
                                   lambda v, k=k: _etiqueta_mes_eta(v) if k == "mes_eta" and v != "Todos" else v, vigente[k])
        if st.button("Limpiar", key=f"limpiar_{tab_key}", on_click=_limpiar_transito, args=(tab_key,)) and tab_key != "Todos":
            st.session_state["ir_a_categoria"] = "Todos"   # la barra no trae «Todos» (v6.1): se vuelve por aquí
            st.rerun()
        tb.pie_filtros({f"busca_{tab_key}": "", st.session_state[f"tbfijo_movil_{tab_key}_wk"]: "Todos"} | {st.session_state[f"{k}_{tab_key}_wk"]: o[0] for k, o in opciones.items()})

    # -------------------- CONTENEDORES --------------------
    conteo_estado = df["EstadoTexto"].value_counts().to_dict()
    pieza = lambda i, t, v, p, c, **k: dict(id=i, titulo=t, valor=v, pie=p, color=c, activo=i == estado_sel, **k)   # noqa: E731
    tocado = tb.contenedores(clave, [
        dict(id="Todos", titulo="En tránsito", valor=len(df), pie="embarque" if len(df) == 1 else "embarques", color="teal",
             activo=estado_sel == "Todos", base=True),
        pieza(EST_PUERTO, "Por confirmar", conteo_estado.get(EST_PUERTO, 0), "", "ambar"),
        pieza(EST_RETRASADO, "Retrasados", conteo_estado.get(EST_RETRASADO, 0), "", "rojo"),
        pieza(EST_PROXIMO, f"Próximos {UMBRAL_PROXIMO} días", conteo_estado.get(EST_PROXIMO, 0), "", "indigo"),
        # El rol compras no ve el Histórico ni los pagos: para él sigue siendo solo un número.
        pieza(VER_RECIBIDAS, "Recibidas", len(recibidas), f"en {MESES_ES[hoy.month].lower()}", "verde", fijo=rol == "compras"),
    ])
    if tocado == VER_RECIBIDAS and rol == "compras":
        tocado = None
    if tocado:
        # Pulsar otra vez el contenedor vigente quita el filtro.
        st.session_state[f"estado_{tab_key}"] = "Todos" if tocado == estado_sel else tocado
        st.session_state[f"tbtoque_sem_{clave}"] = None
        rerun_fragmento()

    if estado_sel == VER_RECIBIDAS:
        _tabla_recibidas(recibidas, clave, vigente, buscado, datos)
        return

    # -------------------- Valor en tránsito (solo si el Sheet lo trae) --------------------
    valores = [v for v in df.get("ValorNum", []) if es_numero(v)]
    if sum(valores):
        por_confirmar = sum(v for v, e in zip(df["ValorNum"], df["EstadoTexto"]) if es_numero(v) and e == EST_PUERTO)
        st.caption(f"Valor en tránsito: {formato_dinero(sum(valores))} ({len(valores)} de {len(df)} con valor declarado). "
                   f"Con ETA vencido y sin confirmar: {formato_dinero(por_confirmar)}.")

    if es_admin:
        _franja_llegadas(df, tab_key)
        if conteo_estado.get(EST_SIN_FECHA):
            st.warning(
                f"{conteo_estado[EST_SIN_FECHA]} embarque(s) tienen un ETA que la app no puede interpretar y quedan fuera de "
                "los conteos por fecha. Revísalos en Herramientas → Normalizar fechas."
            )

    # -------------------- LO QUE VIENE --------------------
    if tab_key == "Todos":
        _grafica_semanas(_recortar(df, con_estado=False), f"sem_{clave}", semana)

    # -------------------- TABLA --------------------
    filtrado = ordenar_vista(_recortar(df), "ETA más próximo")
    _tabla_transito(filtrado, tab_key, es_admin)

    with st.container(key=f"tblnk_pie_{clave}", horizontal=True):
        if len(filtrado) > TOPE_LISTA:
            abierto = st.session_state.get(f"ver_lista_{tab_key}", False)
            if st.button(_rotulo_ver(len(filtrado), TOPE_LISTA, abierto), key=f"btn_ver_lista_{tab_key}"):
                st.session_state[f"ver_lista_{tab_key}"] = not abierto
                rerun_fragmento()
        st.download_button(
            "Descargar esta vista",
            data=lambda: _df_a_excel(tabla_exportable(filtrado), f"{tab_key}"[:28] or "Vista"),
            on_click="ignore",
            file_name=f"embarques_{_slug_css(tab_key)}_{hoy.isoformat()}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key=f"dl_vista_{tab_key}",
        )

    # -------------------- ACCIONES DE ADMIN --------------------
    if es_admin:
        with st.container(key=f"tbmas_{clave}"):
            with st.expander("Acciones sobre un embarque", expanded=False):
                _panel_acciones(filtrado, tab_key)


def _panel_acciones(df: pd.DataFrame, tab_key: str):
    """Un selector y dos botones, para llegar a un embarque sin buscarlo en la tabla."""
    con_bl = df[df[COL_BL].astype(str).str.strip() != ""]
    sin_bl = df[df[COL_BL].astype(str).str.strip() == ""]

    if not sin_bl.empty:
        nombres = ", ".join(str(d)[:40] for d in sin_bl[COL_DESC].head(5))
        st.caption(f"{len(sin_bl)} fila(s) sin BL asignado no se pueden gestionar desde aquí ({nombres}).")

    if con_bl.empty:
        st.info("No hay embarques con BL en la vista actual.")
        return

    opciones = _etiquetas_desambiguadas(con_bl)
    elegido = st.selectbox("Embarque", opciones, key=f"sel_accion_{tab_key}")
    fila = con_bl.iloc[opciones.index(elegido)]
    bl, categoria = str(fila[COL_BL]).strip(), fila["Categoria"]
    n_fila = fila.get("FilaSheet")
    clave = clave_fila("acc", tab_key, bl, n_fila)

    if fila["EstadoTexto"] in (EST_PUERTO, EST_RETRASADO):
        texto = "'Sí, llegó al aeropuerto'" if es_aereo(fila.get(COL_VIA, "")) else "'Sí, llegó a puerto'"
        st.caption(f"Llegada sin confirmar todavía — usa {texto} en «¿Ya llegó?», arriba.")
    _archivar(fila, clave, df=df)
    c2, c3 = st.columns(2)
    if c2.button("Editar", key=f"edit_{clave}", width="stretch"):
        st.session_state["editar_bl"] = bl
        st.session_state["editar_fila"] = n_fila
        st.session_state["seccion"] = "Editar"
        st.rerun()
    if c3.button("Eliminar", key=f"del_{clave}", width="stretch"):
        st.session_state[f"confirmar_del_{tab_key}"] = (bl, categoria, n_fila, fila.get(COL_ACTUALIZACION))
        rerun_fragmento()

    pendiente = st.session_state.get(f"confirmar_del_{tab_key}")
    if pendiente:
        _confirmar_eliminacion(pendiente, f"confirmar_del_{tab_key}", tab_key)


def _ver_transito_o_puerto():
    """Los dos botones de teléfono y tableta mandan sobre la barra de categorías (es el mismo dato)."""
    st.session_state["categoria_activa"] = (VISTA_EN_PROCESO_PUERTO if st.session_state.get("vista_movil") == "puerto" else "Todos")


def mostrar_dashboard(datos: dict):
    encabezado(datos)

    # Los avisos técnicos son instrucciones de trabajo: solo los ve quien puede
    # ejecutarlas. Al espectador no le sirven y le restan confianza en el dato.
    es_admin = st.session_state.get("rol") == "admin"
    if datos["error"]:
        st.error(datos["error"] if es_admin
                 else "No se pudieron leer todos los datos en este momento. Intenta recargar en unos segundos.")
    if es_admin:
        for aviso in datos.get("avisos", []):
            st.warning(aviso)

    df_todo = datos["activos"]
    if df_todo.empty:
        st.info("Todavía no hay embarques cargados.")
        return

    df_todo = _enriquecer_cacheado(df_todo)
    recibidas = recibidas_del_mes(datos["historico"])
    rol = st.session_state.get("rol", "viewer")

    # Tránsito = salió y NO tiene confirmada su llegada a puerto/aeropuerto. En
    # cuanto se confirma, deja de ser tránsito: sale de "Todos" y de cada
    # categoría y pasa a la vista Puerto/Aeropuerto, donde se ve su estatus
    # hasta que se reciba en almacén (ahí se archiva, como siempre).
    en_proceso_df = _en_proceso(df_todo)
    df_transito = df_todo[df_todo["EtapaActual"].astype(str).str.strip() == ""]
    # Las pestañas salen de TODO lo activo (no solo del tránsito), para que una
    # categoría cuya carga ya llegó entera no desaparezca bajo los pies de quien
    # la tenía seleccionada; muestra su conteo de tránsito (0 si ya no hay).
    opciones = ["Todos"] + [c for c in CATEGORIAS if (df_todo["Categoria"] == c).any()]
    por_categoria = df_transito["Categoria"].value_counts().to_dict()
    conteos = {c: len(df_transito) if c == "Todos" else por_categoria.get(c, 0) for c in opciones}
    etiquetas = {c: f"{c} · {n}" for c, n in conteos.items()}
    if not en_proceso_df.empty:
        opciones.append(VISTA_EN_PROCESO_PUERTO)
        etiquetas[VISTA_EN_PROCESO_PUERTO] = f"{VISTA_EN_PROCESO_PUERTO} · {len(en_proceso_df)}"

    destino = st.session_state.pop("ir_a_categoria", None)
    if destino in opciones:
        st.session_state["categoria_activa"] = destino
    with st.container(key="tbseg_categorias_ancha"):
        seleccion = selector_horizontal(
            "Categoría", opciones, key="categoria_activa",
            formato=lambda c: etiquetas.get(c, c),
        )
    if not en_proceso_df.empty:
        st.session_state["vista_movil"] = "puerto" if seleccion == VISTA_EN_PROCESO_PUERTO else "transito"
        with st.container(key="tbseg_vista_movil"):
            st.segmented_control(
                "Vista", ["transito", "puerto"], key="vista_movil", required=True, label_visibility="collapsed",
                width="stretch", on_change=_ver_transito_o_puerto,
                format_func=lambda v: (f"En tránsito **{len(df_transito)}**" if v == "transito"
                                       else f"En puerto **{len(en_proceso_df)}**"))

    # Una confirmación de eliminación abierta en otra categoría no debe
    # sobrevivir al cambio: solo se pierde una confirmación abandonada.
    for k in [k for k in st.session_state
              if k.startswith(("confirmar_del_", "borrar_fila_")) and not k.endswith(f"_{seleccion}")]:
        st.session_state.pop(k, None)

    # Al cambiar de categoría (sobre todo de una categoría a Puerto/Aeropuerto, que tiene otra
    # distribución), la vista anterior desaparece de una vez en vez de quedarse atenuada y mezclarse
    # con la nueva: sus botones y avisos acababan dentro de las columnas de la otra vista, con el
    # texto en vertical. Misma técnica que el cambio de sección en app.main (dos huecos que se turnan;
    # el de la vista vieja recibe un st.empty(), que la borra de inmediato). v5.40.
    hueco = st.session_state.get("_hueco_categoria", 0)
    if st.session_state.get("_categoria_pintada", seleccion) != seleccion:
        hueco = 1 - hueco
    st.session_state["_hueco_categoria"] = hueco
    st.session_state["_categoria_pintada"] = seleccion
    cuerpo = None
    for i in (0, 1):
        if i == hueco:
            cuerpo = st.container()
        else:
            st.empty()

    with cuerpo:
        if seleccion == VISTA_EN_PROCESO_PUERTO:
            _vista_puerto(en_proceso_df, rol, datos)
            return
        sub = df_transito if seleccion == "Todos" else df_transito[df_transito["Categoria"] == seleccion]
        if sub.empty:
            st.info("No hay embarques en tránsito en esta categoría.")
            return
        _render_categoria(sub, rol, seleccion, recibidas, conteos, datos)
