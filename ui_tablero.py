"""
ui_tablero.py - Piezas visuales del tablero (v6.0): contenedores, tabla con filas que se abren y curva por periodo
==================================================================================================================

Solo HTML/CSS y widgets de Streamlit: no lee datos, no escribe en el Sheet y no importa nada de la app. Las
cinco pantallas (Tránsito, Puerto/Aeropuerto, Pagos, Histórico y Analítica) usan las mismas piezas.

- contenedores(): los indicadores de color con forma de contenedor. Son st.button: tocarlos filtra.
- abrir_tabla() / fila(): la tabla. Cada fila es un <details> HTML, así que abrirla no manda nada al servidor.
  Con acciones (administrador), los botones de Streamlit van en un contenedor hermano que el CSS solo muestra
  cuando su <details> está abierto (`:has`). Un navegador sin `:has` los muestra siempre: nada se pierde.
- curva(): línea suave por semana o por mes, en SVG calculado aquí. Los toques los recibe un
  segmented_control transparente puesto encima; no hay JavaScript propio.

Medidas en rem, para que todo crezca con la letra en los monitores grandes (DECISIONS #27). Ojo al editar:
st.markdown con HTML se rompe con líneas en blanco o sangría de 4 espacios; cada bloque va en una sola cadena.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from html import escape
from urllib.parse import quote

import streamlit as st

TINTA, GRIS, LINEA, PUNTEADO = "#0F1B2D", "#5B6675", "#E8EDF3", "#C7CDD6"
AZUL, TURQUESA, AZUL_TEXTO, MARINO = "#1C69BE", "#0F7F91", "#1F5FA8", "#0C3F72"
VERDE, ROJO, AMBAR, INDIGO, NARANJA = "#1F7A4D", "#B4233A", "#8A5A00", "#4C5AAF", "#C2560C"
BORDE_PUESTO = "#7FAEE0"   # borde de un filtro que está recortando la vista
DEGRADADO = f"linear-gradient(90deg,{AZUL},{TURQUESA})"

# Color de cada contenedor. La palabra va en la clave del botón y el CSS la busca ahí.
COLORES = {"teal": "#0E7282", "ambar": "#EBB21E", "rojo": "#C22A40", "indigo": "#4C5AAF", "pizarra": "#46566C",
           "verde": "#2A7341", "marino": "#0C3F72", "azul": "#1B63B3", "naranja": "#A8480A"}

# Íconos con el mismo trazo de la ruta del encabezado (viewBox 0 0 24 24).
ICONOS = {
    "barco": "M3 17l2 3h14l2-3zM6 17V11h12v6M9 11V7h6v4",
    "documento": "M6 3h9l4 4v14H6zM14 3v5h5M9 13h6M9 17h6",
    "aduana": "M12 3l9 5H3zM5.5 8v9M10 8v9M14 8v9M18.5 8v9M3 20h18",
    "dinero": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M14.5 9.5c-.5-1-1.5-1.5-2.5-1.5-1.5 0-2.5.8-2.5 2s1 1.7 2.5 2 2.5.8 "
              "2.5 2-1 2-2.5 2c-1 0-2-.5-2.5-1.5M12 6.5V8M12 16v1.5",
    "almacen": "M3 20V9l9-5 9 5v11M7 20v-8h10v8M7 16h10",
    "listo": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M8 12l3 3 5-6",
    "grua": "M6 21V4M3 21h6M4 7h17M6 4l11 3M17 7v5M14 12h6v5h-6z",
    "camion": "M2 6h12v10H2zM14 10h4l3 3v3h-7M8 18a2 2 0 1 1-4 0 2 2 0 0 1 4 0M19 18a2 2 0 1 1-4 0 2 2 0 0 1 4 0",
    "flecha": "m6 9 6 6 6-6",
}


def mascara(icono: str, grosor: float = 1.7) -> str:
    """El ícono como url() para `mask`: toma el color del texto y no agrega marcas al HTML."""
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#000" '
           f'stroke-width="{grosor}" stroke-linecap="round" stroke-linejoin="round"><path d="{ICONOS[icono]}"/></svg>')
    return f"url(\"data:image/svg+xml,{quote(svg, safe='')}\")"


_NERVADURA = (
    "linear-gradient(180deg,rgba(255,255,255,.16) 0,rgba(255,255,255,.16) 3px,rgba(255,255,255,.07) 3px,"
    "rgba(255,255,255,0) 45%,rgba(0,0,0,.10) calc(100% - 3px),rgba(0,0,0,.22) calc(100% - 3px))")
_COSTILLAS = (
    "repeating-linear-gradient(90deg,rgba(255,255,255,.13) 0,rgba(255,255,255,.13) 1px,rgba(255,255,255,.04) 1px,"
    "rgba(255,255,255,.04) 5px,rgba(0,0,0,.13) 5px,rgba(0,0,0,.13) 6px,rgba(0,0,0,0) 6px,rgba(0,0,0,0) 11px)")
_VELO = "linear-gradient(90deg,#000 0,rgba(0,0,0,.18) 34%,rgba(0,0,0,.18) 66%,#000 100%)"

CSS = f"""<style>
/* Ancho: el contenido llega más cerca de los bordes y no pasa de 1580 px (el tope aprobado para monitores
   grandes, DECISIONS #27); de 2000 px en adelante manda la regla de ui_componentes. */
.block-container:has(.st-key-barra_secciones) {{ padding-top:4.4rem; }}
@media (max-width:1999px) {{ .block-container:has(.st-key-barra_secciones) {{ padding-left:2rem; padding-right:2rem; max-width:1580px;
    margin-left:auto; margin-right:auto; }} }}
@media (max-width:1240px) {{ .block-container:has(.st-key-barra_secciones) {{ padding-left:1.125rem; padding-right:1.125rem; }} }}
/* Un solo azul en toda la app: el de los enlaces, el degradado de las tablas y el botón que guarda (v7.0) */
button[kind="primary"], button[kind="primaryFormSubmit"] {{ background:{AZUL} !important; border-color:{AZUL} !important; color:#fff !important; }}
button[kind="primary"]:hover, button[kind="primaryFormSubmit"]:hover {{ background:{MARINO} !important; border-color:{MARINO} !important; }}
/* Lo que no se ve no ocupa renglón: bloques que solo traen CSS y controles de la otra medida de pantalla */
[data-testid="stElementContainer"]:has([data-testid="stMarkdownContainer"] > style:first-child):has([data-testid="stMarkdownContainer"] > style:last-child) {{ display:none; }}
.tb-sr {{ position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); white-space:nowrap; }}
/* ---------- Menú de secciones: sin recuadros; la activa en azul claro ---------- */
.st-key-barra_secciones {{ flex-wrap:nowrap; gap:.75rem !important; }}
.st-key-barra_secciones > .st-key-seccion_actual {{ flex:1 1 0; min-width:0; width:auto !important; }}
.st-key-barra_secciones > .st-key-refrescar_top {{ flex:0 0 auto; }}
.st-key-seccion_actual div[data-testid="stButtonGroup"] > div {{ gap:2px !important; justify-content:flex-start; }}
.st-key-seccion_actual div[data-testid="stButtonGroup"] button[role="radio"] {{ border:0 !important; background:transparent !important; flex:0 0 auto;
    color:#4B5563 !important; font-weight:400 !important; border-radius:8px !important; min-height:2.5rem !important; padding:0 .8rem; }}
.st-key-seccion_actual div[data-testid="stButtonGroup"] button[role="radio"]:hover {{ background:#F1F5F9 !important; }}
.st-key-seccion_actual div[data-testid="stButtonGroup"] button[role="radio"][aria-checked="true"] {{ background:#DCEBFA !important; }}
.st-key-seccion_actual div[data-testid="stButtonGroup"] button p {{ font-size:1rem; }}
.st-key-seccion_actual div[data-testid="stButtonGroup"] button[aria-checked="true"] p {{ font-weight:600; color:#0C447C !important; }}
.st-key-refrescar_top button {{ border:0; background:#F1F5F9; border-radius:8px; min-height:2.5rem; padding:0 1rem; }}
.st-key-refrescar_top button p {{ font-size:1rem; white-space:nowrap; }}
@media (max-width:1240px) {{
  .st-key-seccion_actual div[data-testid="stButtonGroup"] {{ flex-wrap:nowrap !important; }}
  .st-key-seccion_actual div[data-testid="stButtonGroup"] > div {{ flex-wrap:nowrap !important; overflow-x:auto; scrollbar-width:none; }}
  .st-key-seccion_actual div[data-testid="stButtonGroup"] > div::-webkit-scrollbar {{ display:none; }}
  /* La activa se queda pegada al borde y nunca sale de la vista. Sin esto, al entrar al menú desde otro
     control el navegador deslizaba la fila hasta ella a mitad del toque, y el toque se perdía. */
  .st-key-seccion_actual div[data-testid="stButtonGroup"] button[role="radio"][aria-checked="true"] {{ position:sticky; left:0; right:0; z-index:1; }}
}}
@media (max-width:780px) {{ .st-key-refrescar_top button {{ width:2.75rem; min-height:2.75rem !important; padding:0; overflow:hidden; }}
  .st-key-refrescar_top button p {{ font-size:0; }} .st-key-refrescar_top button p::before {{ content:"↻"; font-size:1.25rem; }} }}
/* ---------- Pestañas en una barra (categorías, listas del Histórico) ---------- */
[class*="st-key-tbseg_"] [data-testid="stButtonGroup"] > div {{ display:flex; flex-wrap:nowrap; justify-content:space-between; gap:2px;
    background:#EDF4FC; border:1px solid #D3E3F6; border-radius:12px; padding:3px; width:100%; box-sizing:border-box; }}
[class*="st-key-tbseg_"] div[data-testid="stButtonGroup"] button[role="radio"] {{ flex:1 1 auto; min-width:0; min-height:2.6rem; border:0 !important;
    background:transparent !important; border-radius:9px !important; padding:0 .45rem; color:#1E4E8C !important;
    font-weight:400 !important; box-shadow:none !important; }}
[class*="st-key-tbseg_"] [data-testid="stButtonGroup"] button p {{ font-size:.9rem; white-space:nowrap; }}
[class*="st-key-tbseg_"] div[data-testid="stButtonGroup"] button[role="radio"]:hover {{ background:#DFEBFA !important; }}
[class*="st-key-tbseg_"] div[data-testid="stButtonGroup"] button[role="radio"][aria-checked="true"] {{ background:{DEGRADADO} !important; }}
[class*="st-key-tbseg_"] div[data-testid="stButtonGroup"] button[role="radio"][aria-checked="true"] p {{ color:#fff !important; font-weight:600; }}
[class*="st-key-tbseg_corta"] {{ align-items:center; }} [class*="st-key-tbseg_corta"] [data-testid="stButtonGroup"] > div {{ width:fit-content !important; max-width:100%; margin:0 auto; }}
[class*="st-key-tbseg_corta"] [data-testid="stElementContainer"] {{ width:auto !important; max-width:100%; }}
[class*="st-key-tbseg_corta"] div[data-testid="stButtonGroup"] button[role="radio"] {{ padding:0 1.25rem; }}
[class*="st-key-tbseg_corta"] [data-testid="stButtonGroup"] button p {{ font-size:1rem; }}
@media (min-width:1241px) {{ [data-testid="stLayoutWrapper"]:has(> [class*="st-key-tbseg_"][class*="_movil"]) {{ display:none; }} }}
@media (min-width:1241px) and (max-width:1400px) {{
  .st-key-tbseg_categorias_ancha div[data-testid="stButtonGroup"] button[role="radio"] {{ padding:0 .25rem; }}
  .st-key-tbseg_categorias_ancha div[data-testid="stButtonGroup"] button p {{ font-size:.82rem; letter-spacing:-.01em; }}
}}
@media (max-width:1240px) {{
  [data-testid="stLayoutWrapper"]:has(> [class*="st-key-tbseg_"][class*="_ancha"]) {{ display:none; }}
  [class*="st-key-tbseg_"][class*="_movil"] [data-testid="stButtonGroup"] button {{ flex:1 1 0; min-height:2.9rem; }}
  [class*="st-key-tbseg_"][class*="_movil"] [data-testid="stButtonGroup"] button p {{ font-size:1rem; }}
}}
@media (max-width:780px) {{
  [class*="st-key-tbseg_corta"] [data-testid="stElementContainer"] {{ width:100% !important; }}
  [class*="st-key-tbseg_corta"] [data-testid="stButtonGroup"] > div {{ overflow-x:auto; scrollbar-width:none; }}
  [class*="st-key-tbseg_corta"] div[data-testid="stButtonGroup"] button[role="radio"] {{ padding:0 .6rem; flex:1 0 max-content; min-height:2.75rem; }}
  [class*="st-key-tbseg_corta"] [data-testid="stButtonGroup"] button p {{ font-size:.92rem; }}
  [class*="st-key-tbseg_corta"] div[data-testid="stButtonGroup"] button[role="radio"][aria-checked="true"],
  [class*="st-key-tbtabs_"] [data-testid="stTab"][aria-selected="true"] {{ position:sticky; left:0; right:0; z-index:1; }}
}}
[class*="st-key-tbtabs_"] [role="tablist"] {{ width:fit-content; max-width:100%; margin:0 auto; gap:2px !important; background:#EDF4FC; border:1px solid #D3E3F6;
    border-radius:12px; padding:3px !important; box-sizing:border-box; overflow-x:auto; scrollbar-width:none; }}
[class*="st-key-tbtabs_"] [data-testid="stTab"] {{ min-height:2.6rem; height:auto; padding:0 1.35rem !important; border-radius:9px; color:#1E4E8C; display:flex; align-items:center; }}
[class*="st-key-tbtabs_"] [data-testid="stTab"] p {{ font-size:1rem !important; white-space:nowrap; }}
[class*="st-key-tbtabs_"] [data-testid="stTab"]:hover {{ background:#DFEBFA; color:#0C447C; }}
[class*="st-key-tbtabs_"] [data-testid="stTab"][aria-selected="true"] {{ background:{DEGRADADO}; color:#fff !important; }}
[class*="st-key-tbtabs_"] [data-testid="stTab"][aria-selected="true"] p {{ color:#fff !important; font-weight:600; }}
[class*="st-key-tbtabs_"] .react-aria-SelectionIndicator {{ display:none !important; }}
[class*="st-key-tbtabs_"] [data-testid="stTabsScrollRight"], [class*="st-key-tbtabs_"] [data-testid="stTabsScrollLeft"] {{ display:none !important; }}
[class*="st-key-tbtabs_"] [data-testid="stTabPanel"] {{ padding-top:1rem; }}
[class*="st-key-tbtabs_"] [data-testid="stTabPanel"] :is(.eh-marca,.eh-ruta,.eh-titulo) {{ display:none; }}
@media (max-width:780px) {{ [class*="st-key-tbtabs_"] [data-testid="stTab"] {{ padding:0 .5rem !important; min-height:2.75rem; }}
  [class*="st-key-tbtabs_"] [data-testid="stTab"] p {{ font-size:.86rem !important; }} }}
/* ---------- Filtros en una sola barra ---------- */
[class*="st-key-tbflt_"] {{ background:#fff; border-radius:14px; box-shadow:0 0 0 1px #E2E8F0,0 2px 12px rgba(15,23,42,.07); gap:0 !important;
    align-items:stretch !important; flex-wrap:nowrap; }}
[class*="st-key-tbflt_"] > [data-testid="stElementContainer"] {{ flex:1 1 0; min-width:0; width:auto !important; padding:.55rem 1.1rem .45rem;
    box-sizing:border-box; border-left:1px solid #E2E8F0; }}
[class*="st-key-tbflt_"] > [data-testid="stElementContainer"]:first-child {{ border-left:0; }}
[class*="st-key-tbflt_"] > [data-testid="stElementContainer"]:has([data-testid="stTextInput"]) {{ flex:1.9 1 0; }}
[class*="st-key-tbflt_"] > [data-testid="stElementContainer"]:has([data-testid="stButton"]) {{ flex:0 0 auto; display:flex; align-items:center;
    padding:0 1.1rem; }}
[class*="st-key-tbflt_"] > [data-testid="stElementContainer"]:has(.tb-mas) {{ display:none; }}
[class*="st-key-tbflt_"] [data-testid="stWidgetLabel"] {{ min-height:0; margin:0; padding:0; }}
[class*="st-key-tbflt_"] [data-testid="stWidgetLabel"] p {{ font-size:.875rem; color:{GRIS}; font-weight:400; line-height:1.35; }}
[class*="st-key-tbflt_"] [data-testid="stTextInputRootElement"], [class*="st-key-tbflt_"] [data-testid="stSelectbox"] div:has(> input) {{
    border:0 !important; background:transparent !important; box-shadow:none !important; min-height:1.75rem !important; height:1.75rem;
    padding:0 !important; }}
[class*="st-key-tbflt_"] input {{ padding:0 !important; font-size:1rem !important; min-height:0 !important; height:1.7rem; color:{TINTA}; }}
[class*="st-key-tbflt_"] [data-testid="stSelectbox"] input {{ font-weight:600; text-overflow:ellipsis; cursor:pointer; }}
[class*="st-key-tbflt_"] [data-testid="stSelectbox"] button {{ height:1.7rem; min-height:0 !important; padding:0; }}
[class*="st-key-tbflt_"] [data-testid="InputInstructions"] {{ display:none; }}
[class*="st-key-tbflt_"] > [data-testid="stElementContainer"]:focus-within {{ box-shadow:inset 0 0 0 1.5px {BORDE_PUESTO}; border-radius:12px; }}
[class*="st-key-tbflt_"] [data-testid="stButton"] button, [class*="st-key-tblnk_"] button {{ border:0 !important; background:transparent !important;
    color:{AZUL} !important; box-shadow:none !important; min-height:2.75rem; padding:0 .65rem; }}
[class*="st-key-tbflt_"] [data-testid="stButton"] button p, [class*="st-key-tblnk_"] button p {{ font-weight:600; font-size:1rem; white-space:nowrap; }}
[class*="st-key-tbflt_"] [data-testid="stButton"] button:hover p, [class*="st-key-tblnk_"] button:hover p {{ text-decoration:underline;
    text-underline-offset:4px; }}
[class*="st-key-tbflt_"] [data-testid="stMarkdownContainer"] {{ margin:0 !important; }}
.tb-mas summary {{ list-style:none; cursor:pointer; text-align:center; color:{AZUL}; font-weight:600; min-height:2.75rem; display:flex;
    align-items:center; justify-content:center; }}
.tb-mas summary::-webkit-details-marker {{ display:none; }}
.tb-mas.puesto:not([open]) summary {{ box-shadow:inset 0 0 0 1.5px {BORDE_PUESTO}; border-radius:12px; background:#F6FAFF; }}
@media (max-width:1240px) {{
  [class*="st-key-tbflt_"] {{ flex-wrap:wrap; }}
  [class*="st-key-tbflt_"] > [data-testid="stElementContainer"] {{ flex:1 1 7.5rem; padding:.5rem .85rem .4rem; border-left:1px solid #E2E8F0; }}
  [class*="st-key-tbflt_"] > [data-testid="stElementContainer"]:has([data-testid="stTextInput"]) {{ flex:1 1 100%; border-left:0;
      border-bottom:1px solid #E2E8F0; }}
  [class*="st-key-tbflt_"] > [data-testid="stElementContainer"]:has([data-testid="stTextInput"]) + [data-testid="stElementContainer"] {{ border-left:0; }}
}}
@media (max-width:780px) {{
  [class*="st-key-tbflt_"] > [data-testid="stElementContainer"]:has(.tb-mas) {{ display:block; flex:1 1 100%; padding:0; border:0; order:9; }}
  [class*="st-key-tbflt_"]:not(:has(.tb-mas[open])) > [data-testid="stElementContainer"]:has([data-testid="stSelectbox"]):not([class*="st-key-tbfijo"]),
  [class*="st-key-tbflt_"]:not(:has(.tb-mas[open])) > [data-testid="stElementContainer"]:has([data-testid="stButton"]) {{ display:none; }}
  [class*="st-key-tbflt_"] > [data-testid="stElementContainer"]:has([data-testid="stSelectbox"]) {{ flex:1 1 calc(50% - 1px); border-left:0;
      border-top:1px solid #EEF2F6; }}
  [class*="st-key-tbflt_"] > [class*="st-key-tbfijo"] {{ flex:1 1 100%; border-top:0; }}
  [class*="st-key-tbflt_"] > [data-testid="stElementContainer"]:has([data-testid="stButton"]) {{ flex:1 1 100%; justify-content:center;
      border-top:1px solid #EEF2F6; border-left:0; }}
}}
[class*="st-key-tbfijo_movil"] {{ display:none; }}
@media (max-width:1240px) {{ [class*="st-key-tbfijo_movil"] {{ display:block; }} }}
/* Todo título va centrado, con su valor debajo (v6.6). El relleno de la izquierda iguala el ancho de la flecha. */
[class*="st-key-tbflt_"] [data-testid="stWidgetLabel"] {{ width:100%; justify-content:center; text-align:center; }}
[class*="st-key-tbflt_"] [data-testid="stWidgetLabel"] > span {{ width:100%; }}
[class*="st-key-tbflt_"] input {{ text-align:center; text-overflow:ellipsis; }}
[class*="st-key-tbflt_"] [data-testid="stSelectbox"] input {{ padding-left:1.35rem !important; }}
[data-testid="stAlert"] [data-testid="stMarkdownContainer"] {{ text-align:center; width:100%; }}
/* Un formulario no se estira a todo el ancho: se lee mejor y es lo que ya hacen los de las filas (v7.0) */
.st-key-tbadm {{ max-width:66rem; margin-left:auto; margin-right:auto; }}
/* Streamlit trae el cargador de archivos en inglés */
[data-testid="stFileUploaderDropzone"] {{ justify-content:center !important; align-items:center !important; }}
[data-testid="stFileUploaderDropzoneInstructions"] {{ flex:0 0 auto !important; width:auto !important; margin:0 !important; align-self:center !important; }}
[data-testid="stFileUploaderDropzone"] button p, [data-testid="stFileUploaderDropzoneInstructions"] span {{ font-size:0 !important; }}
[data-testid="stFileUploaderDropzone"] button p::before {{ content:"Elegir archivo"; font-size:1rem; }}
[data-testid="stFileUploaderDropzoneInstructions"] span::before {{ content:"o suéltalo aquí, hasta 10 MB"; font-size:.94rem; }}
:is(.st-key-tbadm,.st-key-tbcargar) [data-testid="stCaptionContainer"] {{ text-align:center; max-width:60rem; margin-left:auto; margin-right:auto; }}
:is(.st-key-tbadm,.st-key-tbcargar) [data-testid="stElementContainer"]:has(:is([data-testid="stButton"],[data-testid="stDownloadButton"],[data-testid="stFormSubmitButton"],[data-testid="stCheckbox"])) {{
    width:100% !important; display:flex; justify-content:center; }}
:is(.st-key-tbadm,.st-key-tbcargar) :is([data-testid="stButton"],[data-testid="stDownloadButton"],[data-testid="stFormSubmitButton"]) {{ width:auto !important; }}
/* Formularios: el rótulo de cada campo y lo que se escribe, también centrados */
[data-testid="stMain"] :is([data-testid="stTextInput"],[data-testid="stSelectbox"],[data-testid="stDateInput"],[data-testid="stNumberInput"],[data-testid="stTextArea"],[data-testid="stFileUploader"]) > label {{
    width:100%; justify-content:center; text-align:center; }}
[data-testid="stMain"] :is([data-testid="stTextInput"],[data-testid="stSelectbox"],[data-testid="stDateInput"],[data-testid="stNumberInput"]) input {{ text-align:center; }}
[data-testid="stMain"] [data-testid="stSelectbox"] input {{ padding-left:1.75rem; }}
[data-testid="stMain"] label > div:has([data-testid="stTooltipIcon"]) {{ flex:0 0 auto; margin-left:.35rem; }}
/* La pantalla del PIN se queda a la izquierda (v6.7) */
.st-key-login_card [data-testid="stTextInput"] > label {{ justify-content:flex-start !important; text-align:left !important; }}
.st-key-login_card [data-testid="stTextInput"] input {{ text-align:left !important; }}
/* ---------- Contenedores ---------- */
[class*="st-key-tbk_"] {{ gap:.75rem !important; flex-wrap:nowrap; align-items:stretch; }}
[class*="st-key-tbk_"] > [data-testid="stElementContainer"] {{ flex:1 1 0; min-width:0; width:auto !important; }}
[class*="st-key-tbk_"] > [class*="_doble_"] {{ flex:1.43 1 0; }}
[class*="st-key-tbk_"] .stButton, [class*="st-key-tbk_"] button {{ width:100%; }}
[class*="st-key-tbk_"] button {{ position:relative; min-height:6.5rem !important; height:6.5rem; border:0 !important; border-radius:6px; padding:6px 4px;
    color:#fff !important; overflow:hidden; box-shadow:none; transition:filter .18s ease,opacity .18s ease; }}
[class*="st-key-tbk_"] button::before {{ content:""; position:absolute; inset:0; pointer-events:none; background:{_NERVADURA}; }}
[class*="st-key-tbk_"] button::after {{ content:""; position:absolute; inset:3px 0; pointer-events:none; background:{_COSTILLAS};
    -webkit-mask-image:{_VELO}; mask-image:{_VELO}; }}
[class*="st-key-tbk_"] button:hover {{ filter:brightness(1.08); }}
[class*="st-key-tbk_"] button:focus-visible {{ outline:3px solid #F0B90B !important; outline-offset:2px; }}
[class*="st-key-tbk_"] button > div, [class*="st-key-tbk_"] button > div > span {{ position:relative; z-index:1; width:100%; display:block; }}
[class*="st-key-tbk_"] button p {{ margin:0 !important; text-align:center; color:inherit !important; line-height:1.2; white-space:nowrap; }}
[class*="st-key-tbk_"] button p:nth-of-type(1) {{ font-size:.94rem; font-weight:600; }}
[class*="st-key-tbk_"] button p:nth-of-type(2) {{ font-size:2.5rem; font-weight:600; line-height:1.1; letter-spacing:-.02em; font-variant-numeric:tabular-nums; }}
[class*="st-key-tbk_"] button p:nth-of-type(3) {{ font-size:.875rem; }}
[class*="st-key-tbk_"] [class*="_doble_"] button p:nth-of-type(2) {{ font-size:1.7rem; line-height:1.25; }}
[class*="st-key-tbk_"] [class*="_doble_"] button p:nth-of-type(3) {{ font-size:.97rem; }}
{"".join(f'[class*="st-key-tbk_"] [class*="_{n}_"] button, [class*="st-key-tbk_"] [class*="_{n}_"] button:is(:hover,:focus,:active) {{ background:{c} !important; }}' + chr(10) for n, c in COLORES.items())}[class*="st-key-tbk_"] [class*="_ambar_"] button {{ color:#2A1D00 !important; }}
[class*="st-key-tbk_"] > [data-testid="stElementContainer"]:has(style) {{ display:none; }}
[class*="st-key-tbk_"] > [class*="_fijo_"] button {{ cursor:default; }}
@media (max-width:1240px) {{
  [class*="st-key-tbk_"] {{ gap:.5rem !important; }}
  [class*="st-key-tbk_"] button {{ min-height:5.5rem !important; height:5.5rem; padding:4px 2px; }}
  [class*="st-key-tbk_"] button p:nth-of-type(1), [class*="st-key-tbk_"] button p:nth-of-type(3) {{ font-size:.85rem !important; }}
  [class*="st-key-tbk_"] button p:nth-of-type(2) {{ font-size:2.25rem; }}
  [class*="st-key-tbk_"] [class*="_doble_"] button p:nth-of-type(2) {{ font-size:1.35rem; }}
}}
@media (max-width:780px) {{
  [class*="st-key-tbk_"] {{ flex-wrap:wrap; }}
  [class*="st-key-tbk_"] > [data-testid="stElementContainer"] {{ flex:1 1 calc(50% - .5rem); }}
  [class*="st-key-tbk_"] > [class*="_doble_"] {{ flex:1 1 100%; }}
  [class*="st-key-tbk_"] [class*="_doble_"] button p:nth-of-type(2) {{ font-size:1.7rem; }}
}}
/* ---------- Tabla ---------- */
[class*="st-key-tbl_"] {{ background:#fff; border-radius:12px; box-shadow:0 0 0 1px #E3E9F0,0 14px 34px -22px rgba(12,63,114,.38); gap:0 !important; }}
[class*="st-key-tbl_"] [data-testid="stMarkdownContainer"] {{ margin:0 !important; overflow:visible; }}
[class*="st-key-tbl_"] > [data-testid="stElementContainer"], [class*="st-key-tbf_"] > [data-testid="stElementContainer"] {{ margin:0; }}
.tb-tit {{ padding:1rem 1rem .85rem; }}
.tb-h2 {{ text-align:center; }} [data-testid="stMarkdownContainer"]:has(> .tb-h2) {{ margin-bottom:0 !important; }}
.tb-h2 + div {{ margin-top:.7rem; }} .tb-h2:not(:first-child) {{ margin-top:1.4rem; }}
.tb-h2 b {{ display:block; font-size:1.25rem; font-weight:700; letter-spacing:-.01em; color:{TINTA}; line-height:1.3; }}
.tb-via {{ display:flex; justify-content:center; gap:2.4rem; font-size:1.0625rem; color:{GRIS}; margin:.2rem 0 .1rem; }}
.tb-via b {{ font-weight:700; color:{TINTA}; }}
.tb-h2 span {{ display:block; margin-top:2px; font-size:.94rem; color:{GRIS}; line-height:1.35; }}
.tb-g {{ display:grid; gap:0 .75rem; align-items:center; text-align:center; padding:0 1.25rem; box-sizing:border-box; width:100%; }}
.tb-gT {{ grid-template-columns:minmax(0,1.1fr) minmax(8.5rem,1.1fr) minmax(0,1.6fr) minmax(0,1.05fr) 4.8rem minmax(0,.95fr) minmax(0,.95fr) minmax(7.75rem,1fr) 1rem; }}
.tb-gP {{ grid-template-columns:minmax(8.75rem,1.05fr) minmax(0,1.6fr) minmax(0,1.25fr) 5.4rem minmax(11rem,1.2fr) minmax(0,1.2fr) 1rem; }}
.tb-gG {{ grid-template-columns:minmax(8.75rem,1.05fr) minmax(0,1.05fr) 5.6rem minmax(0,1.6fr) minmax(0,.8fr) minmax(0,.85fr) minmax(6rem,.8fr) minmax(7.2rem,.9fr) 1rem; }}
.tb-gH {{ grid-template-columns:minmax(0,1.15fr) minmax(8.75rem,1.1fr) minmax(0,1.6fr) minmax(0,.95fr) minmax(0,.9fr) minmax(0,1fr) minmax(7rem,1fr) 1rem; }}
.tb-gL {{ grid-template-columns:minmax(8.75rem,1.05fr) minmax(0,1.6fr) minmax(0,1.1fr) 5.4rem minmax(11rem,1.2fr) minmax(0,1.25fr) 1rem; }}
/* v6.2: E = Entrega Provisional, R = Repuesto y Taller, O = órdenes, A = responsables, D = líneas de orden */
.tb-gE {{ grid-template-columns:minmax(11.5rem,1.15fr) minmax(8.75rem,1fr) minmax(0,1.6fr) minmax(0,.9fr) minmax(0,1.05fr) minmax(7.2rem,.9fr) 1rem; }}
.tb-gR {{ grid-template-columns:minmax(0,1.5fr) minmax(0,1.1fr) 5.6rem minmax(0,1.2fr) minmax(0,.9fr) minmax(0,.9fr) minmax(6.4rem,.85fr) minmax(7.2rem,.9fr) 1rem; }}
.tb-gO {{ grid-template-columns:minmax(7rem,.95fr) minmax(0,1.3fr) minmax(0,1.15fr) minmax(0,1fr) minmax(11rem,1.15fr) minmax(0,1.1fr) minmax(0,.85fr) 1rem; }}
.tb-gA {{ grid-template-columns:minmax(0,1.6fr) repeat(4,minmax(0,1fr)) 1rem; }}
.tb-gD {{ grid-template-columns:var(--d); }}
.tb-dias b {{ font-size:1.12rem; }}
.tb-enc {{ min-height:2.75rem; background:{DEGRADADO}; color:#fff; font-size:.94rem; font-weight:600; line-height:1.15; border-radius:12px 12px 0 0;
    -webkit-print-color-adjust:exact; print-color-adjust:exact; }}
.tb-tit + .tb-enc {{ border-radius:0; }}
.tb-f {{ border-bottom:1px solid {LINEA}; }}
.tb-f > summary {{ list-style:none; cursor:pointer; color:{TINTA}; font-size:1rem; line-height:1.25; transition:background .15s ease; }}
.tb-f > summary::-webkit-details-marker {{ display:none; }}
.tb-f[open] > summary {{ background:#F6F9FD; }}
@media (hover:hover) {{ .tb-f > summary:hover {{ background:#F6F9FD; }} }}
.tb-f > summary:focus-visible {{ outline:3px solid #F0B90B; outline-offset:-3px; }}
.tb-f > summary > .tb-g {{ min-height:3.9rem; padding-top:.4rem; padding-bottom:.4rem; }}
.tb-f > summary > .tb-g > span {{ min-width:0; overflow-wrap:break-word; }}
.tb-f b, .tb-m b {{ font-weight:600; }}
.tb-f small {{ display:block; font-size:.875rem; font-weight:400; color:{GRIS}; line-height:1.3; }}
.tb-f small.tb-rojo {{ font-weight:600; }}
.tb-n {{ font-variant-numeric:tabular-nums; }}
/* Montos: centrados bajo su encabezado, como las demás columnas */
.tb-d {{ text-align:center; }}
.tb-ch {{ width:1rem; height:1rem; background:#8A97A6; -webkit-mask:{mascara("flecha", 1.8)} center/contain no-repeat;
    mask:{mascara("flecha", 1.8)} center/contain no-repeat; transition:transform .18s ease; }}
.tb-f[open] > summary .tb-ch {{ transform:rotate(180deg); }}
.tb-m {{ display:none; padding:.85rem .875rem; }}
.tb-m > span {{ display:flex; justify-content:space-between; gap:.75rem; line-height:1.45; }}
.tb-m > span > :last-child:not(:first-child) {{ text-align:right; flex:none; }}
.tb-m > span > :first-child {{ min-width:0; overflow-wrap:anywhere; }}
.tb-rojo {{ color:{ROJO} !important; font-weight:600; }} .tb-ambar {{ color:{AMBAR} !important; font-weight:600; }}
.tb-azul {{ color:{AZUL_TEXTO} !important; font-weight:600; }} .tb-ind {{ color:{INDIGO} !important; font-weight:600; }}
.tb-verde {{ color:{VERDE} !important; font-weight:600; }} .tb-ab {{ white-space:nowrap; }} .tb-gris {{ color:{GRIS} !important; }}
.tb-aviso {{ color:{ROJO}; font-weight:600; font-size:.94rem; text-align:center; padding:.5rem 1rem 0; }}
.tb-vacio {{ padding:2.4rem 1rem; text-align:center; color:{GRIS}; font-size:1rem; }}
.tb-prio {{ display:inline-flex; align-items:center; justify-content:center; min-width:2rem; height:2rem; padding:0 .35rem; box-sizing:border-box;
    border-radius:1rem; border:1.5px solid #E08A97; background:#FCE8EB; color:{ROJO}; font-weight:700; font-size:1.0625rem; font-variant-numeric:tabular-nums; }}
.tb-prio.uno {{ background:{ROJO}; border-color:{ROJO}; color:#fff; }}
.tb-prio.media {{ border-color:#DDB95E; background:#FDF4DC; color:{AMBAR}; }}
/* Fila abierta: datos y acciones. Un punto más discreta que la tabla, que es lo principal (v6.4) */
.tb-det .tb-dl > span {{ font-size:.94rem; font-weight:500; }} .tb-det .tb-dl > span > small {{ font-size:.8125rem; }}
[class*="st-key-tbd_"] button[kind="secondary"] {{ background:#EDF4FC !important; border:1px solid #D3E3F6 !important; color:{AZUL_TEXTO} !important;
    min-height:2.5rem; border-radius:8px; box-shadow:none !important; }}
[class*="st-key-tbd_"] button[kind="secondary"]:hover {{ background:#DFEBFA !important; }}
[class*="st-key-tbd_"] button:is([kind="secondary"],[kind="tertiary"]) p {{ font-size:.94rem !important; }}
.tb-det {{ padding:.9rem 1.5rem .4rem; }}
.tb-dl {{ display:flex; flex-wrap:wrap; justify-content:center; gap:.5rem 2.1rem; margin:0; }}
.tb-dl > span {{ text-align:center; font-weight:600; color:{TINTA}; }}
.tb-dl > span > small {{ font-weight:400; }}
.tb-dl .tb-solo-m {{ display:none; }}
@media (min-width:781px) {{
  .tb-dl.amplia {{ flex-wrap:nowrap; gap:0; max-width:56rem; margin:1.9rem auto .9rem; }}
  .tb-dl.amplia > span {{ flex:0 1 15rem; min-width:0; padding:.15rem 1rem; }}
  .tb-dl.amplia > span > small {{ margin-bottom:.35rem; }}
  .tb-dl.muchos {{ flex-wrap:wrap; row-gap:1.1rem; max-width:62rem; margin-top:1.1rem; }} .tb-dl.muchos > span {{ flex:0 0 12rem; }}
}}
@media (max-width:780px) {{ .tb-det .tb-dl.amplia {{ margin:1.5rem 0 .7rem; row-gap:1rem; }} }}
/* Lista dentro de una fila abierta: las líneas de una orden (L) o las órdenes de una persona (R) */
.tb-li {{ max-width:66rem; margin:1.1rem auto .3rem; font-size:.94rem; color:{TINTA}; line-height:1.3; }}
.tb-li .r {{ display:grid; gap:0 .8rem; align-items:center; text-align:center; padding:.5rem .4rem; border-top:1px solid {LINEA}; }}
.tb-li .r > span {{ min-width:0; overflow-wrap:break-word; }}
.tb-li .cab {{ border-top:0; color:{GRIS}; font-size:.875rem; padding:.15rem .4rem .35rem; }}
.tb-li.L > .r {{ grid-template-columns:var(--c); }} .tb-li.corta {{ max-width:38rem; }}
.tb-li.R > .r, .tb-li.R > details > .r {{ grid-template-columns:minmax(7rem,1fr) minmax(0,1.5fr) minmax(0,1.1fr) minmax(0,1fr) 1rem; }}
.tb-li b {{ font-weight:600; }} .tb-li .tx {{ display:none; }}
.tb-so > summary {{ list-style:none; cursor:pointer; }} .tb-so > summary::-webkit-details-marker {{ display:none; }}
.tb-so > summary:hover, .tb-so[open] > summary {{ background:#F6F9FD; }}
.tb-so > summary:focus-visible {{ outline:3px solid #F0B90B; outline-offset:-3px; }}
.tb-so .tb-ch {{ transform:none; }} .tb-so[open] > summary .tb-ch {{ transform:rotate(180deg); }}
.tb-so .tb-li {{ margin:.3rem 0 .9rem; padding:0 1rem; background:#FBFCFE; }}
.tb-nota {{ text-align:center; color:{GRIS}; padding:.35rem 1rem .3rem; font-size:.94rem; }} .tb-nota b {{ color:{TINTA}; font-weight:600; }}
.tb-av {{ display:inline-flex; width:2rem; height:2rem; border-radius:50%; align-items:center; justify-content:center; background:#E6F0FB;
    color:{AZUL_TEXTO}; font-weight:600; font-size:.8rem; margin-right:.6rem; }}
@media (max-width:780px) {{
  .tb-li .cab {{ display:none; }} .tb-li {{ margin-top:.8rem; }} .tb-so .tb-li {{ padding:0 .3rem; }}
  .tb-li.L > .r, .tb-li.R > .r, .tb-li.R > details > .r {{ grid-template-columns:minmax(0,1fr) auto; text-align:left; gap:.2rem .8rem; padding:.7rem .1rem; }}
  .tb-li .r > .der {{ text-align:right; }} .tb-li .solo-pc {{ display:none; }} .tb-li .tx {{ display:inline; }}
  .tb-li.R .tb-ch {{ display:none; }}
}}
/* La barra de categorías no muestra «Todos»: el total ya sale en los filtros (v6.1) */
.st-key-tbseg_categorias_ancha div[data-testid="stButtonGroup"] button:first-of-type {{ display:none; }}
.tb-ficha > summary {{ list-style:none; cursor:pointer; text-align:center; color:{AZUL}; font-weight:600; padding:.7rem 0 .55rem; }}
.tb-ficha > summary::-webkit-details-marker {{ display:none; }}
.tb-ficha > summary:hover {{ text-decoration:underline; text-underline-offset:4px; }}
.tb-ficha .ficha {{ text-align:left; margin-bottom:.8rem; }}
[class*="st-key-tbd_"] {{ display:none; }}
@supports not selector(:has(*)) {{ [class*="st-key-tbd_"] {{ display:flex; }} }}
[class*="st-key-tbf_"]:has(> [data-testid="stElementContainer"] .tb-f[open]) [class*="st-key-tbd_"] {{ display:flex; }}
[class*="st-key-tbf_"]:has(> [data-testid="stElementContainer"] .tb-f[open]) .tb-f {{ border-bottom:0; }}
[class*="st-key-tbd_"] {{ gap:.4rem .6rem !important; padding:.35rem 1.5rem 1.1rem; box-sizing:border-box; border-bottom:1px solid {LINEA}; }}
[class*="st-key-tbl_"] > [data-testid="stElementContainer"]:last-child [data-testid="stMarkdownContainer"] > :last-child:is(.tb-f, .pago-tarjeta), [class*="st-key-tbl_"] > [data-testid="stElementContainer"]:last-child .pago-tarjeta:last-child .tb-f, [data-testid="stLayoutWrapper"]:last-child > [class*="st-key-tbf_"] .tb-f,
[data-testid="stLayoutWrapper"]:last-child > [class*="st-key-tbf_"] [class*="st-key-tbd_"] {{ border-bottom:0; }}
[class*="st-key-tbd_"] button[kind="primary"], [class*="st-key-tbd_"] button[kind="primaryFormSubmit"], [class*="st-key-tbconf_"] button[kind="primary"] {{
    min-height:2.75rem; border-radius:8px; }}
[class*="st-key-tbd_"] button[kind="primary"] p, [class*="st-key-tbd_"] button[kind="primaryFormSubmit"] p {{ font-weight:600; white-space:nowrap; }}
@media (max-width:1240px) {{
  .tb-g {{ gap:0 .5rem; padding:0 .75rem; }} .tb-enc {{ font-size:.88rem; }} .tb-f > summary {{ font-size:.94rem; }}
  .tb-gT {{ grid-template-columns:5.5rem 8.4rem minmax(0,1.5fr) 4.2rem minmax(0,.75fr) 5.8rem 7rem .9rem; }}
  .tb-gP, .tb-gL {{ grid-template-columns:8.4rem minmax(0,1.5fr) minmax(0,1.05fr) 4.2rem 9.6rem minmax(0,1.05fr) .9rem; }} .tz-mini {{ width:9.4rem; }}
  .tb-gG {{ grid-template-columns:8.4rem 5rem minmax(0,1.3fr) 5.4rem 4.6rem 5.4rem 6.5rem .9rem; }}
  .tb-gH {{ grid-template-columns:5.5rem 8.4rem minmax(0,1.5fr) minmax(0,.8fr) 5.8rem 5rem 6.2rem .9rem; }}
  .tb-gE {{ grid-template-columns:9.8rem 7.9rem minmax(0,1fr) 5.6rem 6rem 6rem .9rem; }}
  .tb-gR {{ grid-template-columns:minmax(0,1.5fr) 4.4rem 5.8rem 4.8rem 5.8rem 8.6rem .9rem; }}
  .tb-gO {{ grid-template-columns:6.6rem minmax(0,1.3fr) minmax(0,1fr) 7.6rem minmax(0,1.1fr) 5.8rem .9rem; }}
  .tb-gD {{ grid-template-columns:var(--dm); }}
  .tb-gO .tz-mini {{ width:6.8rem; }}
  .tb-dq {{ display:none !important; }}
}}
@media (min-width:1241px) {{ .tb-cq {{ display:none !important; }} }}
@media (max-width:780px) {{
  .tb-f > summary > .tb-g, .tb-enc {{ display:none; }} .tb-m {{ display:block; }} .tb-f > summary {{ font-size:1rem; }}
  .tb-det {{ padding:.35rem .875rem .3rem; }} .tb-dl .tb-solo-m {{ display:block; }}
  .tb-dl {{ display:grid; grid-template-columns:1fr 1fr; gap:.6rem 1rem; }} .tb-dl > span {{ text-align:left; overflow-wrap:anywhere; }}
  [class*="st-key-tbd_"] {{ padding:.35rem .875rem 1.1rem; }}
}}
/* Enlaces debajo de la tabla */
[class*="st-key-tblnk_"] {{ justify-content:center; gap:0 .9rem !important; flex-wrap:wrap; }}
[class*="st-key-tblnk_"] > [data-testid="stElementContainer"] {{ width:auto !important; }}
/* ---------- ¿Ya llegó? ---------- */
[class*="st-key-tbconf_"] {{ background:#F4F8FC; border-radius:12px; padding:.5rem 1rem; gap:.3rem 1.1rem !important; justify-content:center; align-items:center;
    flex-wrap:wrap; }}
[class*="st-key-tbconf_"] > * {{ width:auto !important; flex:0 1 auto !important; }}
[class*="st-key-tbpag_"] {{ gap:1.1rem !important; flex-wrap:nowrap; }} [class*="st-key-tbpag_"] > * {{ width:auto !important; flex:0 0 auto !important; }}
[class*="st-key-tbconf_"] [data-testid="stMarkdownContainer"] {{ margin:0 !important; }}
.tb-conf {{ display:flex; flex-wrap:wrap; align-items:baseline; justify-content:center; gap:.15rem .65rem; font-size:1rem; color:{TINTA}; text-align:center; }}
.tb-conf > b:first-child {{ font-size:1.06rem; font-weight:700; margin-right:.5rem; }} .tb-conf > b {{ font-weight:600; }}
[class*="st-key-tbconf_"] button[kind="secondary"] {{ border:0 !important; background:transparent !important; color:{AZUL} !important; min-height:2.75rem; padding:0 .4rem; }}
[class*="st-key-tbconf_"] button p, [class*="st-key-tbd_"] button p {{ font-weight:600; font-size:1rem; white-space:nowrap; }}
[class*="st-key-franja_"] button p {{ font-size:1.6rem !important; line-height:1; }}
[class*="st-key-tbd_"] [data-baseweb="input"], [class*="st-key-tbd_"] [data-testid="stSelectbox"] div:has(> input) {{ background:#fff !important;
    border:1px solid #C9D3DE !important; border-radius:8px !important; min-height:2.75rem !important; }}
[class*="st-key-tbd_"] [data-baseweb="input"] > div {{ background:#fff !important; }}
[class*="st-key-tbd_"] input {{ font-size:1rem !important; font-weight:600; color:{TINTA}; }}
[class*="st-key-tbd_"] button[kind="tertiary"] {{ color:{AZUL} !important; min-height:2.75rem; }}
[class*="st-key-tbform_ancho"] {{ max-width:none !important; }}
[class*="st-key-tbform_"] {{ max-width:46rem; margin:.3rem auto 0; background:#F8FAFD; border-color:#E2E8F0; }}
[class*="st-key-tbpie_"] [data-testid="stCaptionContainer"] {{ text-align:center; }}
[class*="st-key-tbpie_"] {{ align-items:center; }} [class*="st-key-tbpie_"] [data-testid="stElementContainer"] {{ width:auto !important; }}
/* Lo que se usa poco, al pie y sin recuadro */
[class*="st-key-tbmas_"] details {{ border:0 !important; }}
[class*="st-key-tbmas_"] summary {{ display:flex; justify-content:center; color:{GRIS}; background:transparent !important; }}
[class*="st-key-tbmas_"] summary > span {{ display:flex; justify-content:center; width:100%; }} [class*="st-key-tbmas_"] summary > span > div {{ flex:0 0 auto; width:auto; }}
@media (max-width:780px) {{
  [class*="st-key-tbconf_"] > [data-testid="stElementContainer"]:has(.tb-conf) {{ flex:1 1 100% !important; }}
  .tb-conf {{ flex-direction:column; align-items:center; }} .tb-conf > b:first-child {{ margin-right:0; }}
}}
/* ---------- Curva por semana o por mes ---------- */
[class*="st-key-tbcv_"] {{ position:relative; gap:0 !important; padding:.3rem 0 .2rem; }}
[class*="st-key-tbcv_"] [data-testid="stMarkdownContainer"] {{ margin:0 !important; }}
.tb-cv {{ position:relative; margin-top:.6rem; height:var(--h); }}
.tb-cv svg {{ position:absolute; left:0; top:0; width:100%; height:13.625rem; overflow:visible; filter:drop-shadow(0 9px 8px rgba(12,63,114,.20)); }}
.tb-cv > span {{ position:absolute; top:0; bottom:0; pointer-events:none; color:{TINTA}; }}
.tb-cv .v {{ position:absolute; left:-.6rem; right:-.6rem; text-align:center; line-height:1; font-weight:600; font-variant-numeric:tabular-nums; }}
.tb-cv .v i {{ font-style:normal; display:inline-block; padding:2px 4px; border-radius:9px; background:rgba(255,255,255,.7); }}
.tb-cv .on .v i, .tb-cv .v.on i {{ background:{MARINO}; color:#fff; padding:5px 8px; }}
.tb-cv .cero {{ color:#6B7785; }}
.tb-cv .p {{ position:absolute; left:50%; width:.7rem; height:.7rem; transform:translate(-50%,-50%); box-sizing:border-box; border-radius:50%; background:#fff;
    border:2.5px solid var(--c); box-shadow:0 2px 6px rgba(15,27,45,.18); }}
.tb-cv .p.nada {{ width:.5rem; height:.5rem; background:#C9D3DE; border-color:#C9D3DE; }}
.tb-cv .p.on {{ width:1rem; height:1rem; background:var(--c); border:3px solid #fff; }}
.tb-cv .e {{ position:absolute; left:-.6rem; right:-.6rem; top:12.65rem; text-align:center; font-size:.94rem; line-height:1.15; white-space:nowrap; font-weight:600; }}
.tb-cv .e small {{ display:block; font-size:.875rem; font-weight:400; color:{GRIS}; min-height:1.1em; }}
.tb-leyenda {{ display:flex; flex-wrap:wrap; justify-content:center; gap:.2rem 1.4rem; margin-top:.5rem; font-size:.94rem; color:{GRIS}; }}
.tb-leyenda i {{ display:inline-block; width:1.15rem; height:0; border-top:3px solid var(--c); vertical-align:middle; margin-right:.5rem; }}
.tb-leyenda i.pt {{ border-top-style:dashed; border-top-width:2px; }}
.tb-cv.eje > span.y {{ left:0; right:0; bottom:auto; height:0; border-top:1px solid {LINEA}; }}
.tb-cv.eje > span.y i {{ position:absolute; left:0; bottom:.15rem; font-style:normal; font-size:.875rem; color:{GRIS}; line-height:1; }}
.tb-cv.eje svg {{ filter:none; }}
.tb-cv .p.vs {{ width:.62rem; height:.62rem; border-width:2.2px; box-shadow:none; }} .tb-cv .p.vs.luz {{ opacity:.55; }}
.tb-cv.eje > span.on {{ background:rgba(28,105,190,.07); border-radius:10px; }}
.tb-cv.eje .e {{ font-weight:400; }} .tb-cv.eje .on .e {{ font-weight:700; }}
[class*="st-key-tbcv_"] > [class*="st-key-tbtoque_"] {{ position:absolute; left:0; right:0; bottom:0; width:100% !important; height:var(--h, 15rem); z-index:3; }}
[class*="st-key-tbtoque_"] .stButtonGroup, [class*="st-key-tbtoque_"] .stButtonGroup > div {{ height:100%; width:100%; gap:0 !important; display:flex;
    flex-wrap:nowrap !important; }}
[class*="st-key-tbtoque_"] div[data-testid="stButtonGroup"] button[aria-checked], [class*="st-key-tbtoque_"] div[data-testid="stButtonGroup"] button {{ flex:1 1 0; min-width:0 !important; height:100%; min-height:0 !important; padding:0 !important; border:0 !important;
    background:transparent !important; box-shadow:none !important; border-radius:10px !important; }}
[class*="st-key-tbtoque_"] div[data-testid="stButtonGroup"] button:hover {{ background:rgba(28,105,190,.05) !important; }}
[class*="st-key-tbtoque_"] button p {{ font-size:0 !important; }}
@media (max-width:780px) {{ .tb-cv .im {{ visibility:hidden; }} }}
/* ---------- Barras finas ---------- */
[class*="st-key-tbba_"] {{ position:relative; gap:0 !important; }}
[class*="st-key-tbba_"] [data-testid="stMarkdownContainer"] {{ margin:0 !important; }}
.tb-ba {{ display:grid; grid-template-columns:minmax(0,11rem) minmax(0,1fr) 6.6rem; gap:0 .875rem; align-items:center; height:2.5rem; color:{TINTA}; font-size:1rem; }}
.tb-ba > span:first-child {{ text-align:right; line-height:1.15; overflow:hidden; text-overflow:ellipsis; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; }}
.tb-ba .r {{ height:.62rem; border-radius:1rem; background:#EEF3F9; overflow:hidden; }}
.tb-ba .r i {{ display:block; height:100%; border-radius:1rem; background:{DEGRADADO}; }}
.tb-ba b {{ font-weight:600; font-variant-numeric:tabular-nums; }} .tb-ba small {{ font-size:.875rem; color:{GRIS}; }}
.tb-ba.no {{ opacity:.4; }} .tb-ba.on > span:first-child {{ font-weight:600; }}
.tb-bat {{ text-align:center; font-size:1.06rem; font-weight:600; color:{TINTA}; height:2.4rem; }}
[class*="st-key-tbba_"] > [class*="st-key-tbtoque_"] {{ position:absolute; left:0; right:0; bottom:0; top:2.4rem; width:100% !important; z-index:3; }}
[class*="st-key-tbba_"] > [class*="st-key-tbtoque_"] .stButtonGroup > div {{ flex-direction:column; }}
@media (max-width:780px) {{ .tb-ba {{ grid-template-columns:minmax(0,7.4rem) minmax(0,1fr) 5.4rem; gap:0 .6rem; font-size:.94rem; }} }}
/* ---------- Tramos del ciclo y cruce ---------- */
.tb-tr {{ display:flex; align-items:flex-start; justify-content:center; max-width:52rem; margin:1.1rem auto .4rem; }}
.tb-tr > .n {{ flex:none; width:5.6rem; text-align:center; font-size:.94rem; font-weight:600; color:{TINTA}; padding-top:3.4rem; }}
.tb-tr > .n i {{ display:flex; width:2.9rem; height:2.9rem; margin:0 auto .45rem; border-radius:50%; border:1.5px solid #BFD3EA; box-sizing:border-box; align-items:center; justify-content:center; }}
.tb-tr > .n i::before {{ content:""; width:1.35rem; height:1.35rem; background:{AZUL_TEXTO}; -webkit-mask:var(--ic) center/contain no-repeat; mask:var(--ic) center/contain no-repeat; }}
.tb-tr > .t {{ flex:1 1 0; min-width:0; text-align:center; position:relative; height:6.4rem; margin:0 -1.2rem; }}
.tb-tr > .t b {{ display:block; font-size:1.9rem; font-weight:600; line-height:1.1; font-variant-numeric:tabular-nums; }} .tb-tr > .t small {{ font-size:.94rem; color:{GRIS}; }}
.tb-tr > .t svg {{ position:absolute; left:0; bottom:0; width:100%; height:1.5rem; overflow:visible; }}
.tb-cz {{ overflow-x:auto; }} .tb-cz table {{ border-collapse:separate; border-spacing:3px; margin:0 auto; font-size:.94rem; }}
.tb-cz th {{ font-weight:400; color:{GRIS}; padding:.35rem .5rem; border:0; text-align:center; font-size:.875rem; }} .tb-cz th[scope="row"] {{ text-align:right; color:{TINTA}; font-size:.94rem; white-space:nowrap; }}
.tb-cz td {{ border:0; min-width:4.2rem; height:2.5rem; text-align:center; border-radius:6px; font-variant-numeric:tabular-nums; font-weight:600; }}
@media (prefers-reduced-motion:reduce) {{ .tb-f > summary, .tb-ch, [class*="st-key-tbk_"] button {{ transition:none; }} }}
@media print {{
  [class*="st-key-tbk_"] .stButton {{ display:block !important; }} [class*="st-key-tbk_"] button {{ -webkit-print-color-adjust:exact; print-color-adjust:exact; }}
  [class*="st-key-tbflt_"], [class*="st-key-tbconf_"], [class*="st-key-tblnk_"], [class*="st-key-tbd_"] {{ display:none !important; }}
  .tb-f {{ break-inside:avoid; }}
}}
</style>"""


# ---------------------------------------------------------------------------
# CONTENEDORES
# ---------------------------------------------------------------------------
def contenedores(clave: str, piezas: list, al_tocar=None) -> None:
    """Fila de contenedores. piezas: [dict(id, titulo, valor, pie, color, activo=False, base=False, doble=False, fijo=False)].
    `al_tocar(id)` se llama antes de volver a dibujar, así que un toque cuesta una sola pasada (v7.0; antes eran
    dos). `fijo` = informativo: tocarlo no hace nada. El `activo` lleva
    el mismo borde suave que un filtro puesto; los demás se aclaran apenas, salvo que el activo sea `base` (la vista con
    la que abre la pantalla, que no está filtrando nada)."""
    resalte = ""
    with st.container(key=f"tbk_{clave}", horizontal=True):
        for p in piezas:
            llave = f"tbk{clave}_{p['color']}_{'doble_' if p.get('doble') else ''}{'fijo_' if p.get('fijo') else ''}{p['id']}"
            # sin pie queda un renglón en blanco: los números de la fila siguen a la misma altura
            st.button(f"{p['titulo']}\n\n{p['valor']}\n\n{p['pie'] or '&nbsp;'}", key=llave, width="stretch",
                      on_click=None if p.get("fijo") else al_tocar, args=(p["id"],))
            if p.get("activo"):   # por CSS y no en la clave: si la clave cambiara, el botón perdería el foco del teclado
                resalte = (("" if p.get("base") else f".st-key-tbk_{clave} button{{opacity:.8}} ")
                           + f".st-key-tbk_{clave} .st-key-{re.sub(r'[^a-zA-Z0-9_-]', '-', llave)} button{{opacity:1;"
                           f"box-shadow:0 0 0 2px #fff,0 0 0 4px {BORDE_PUESTO} !important}}")
        st.markdown(f"<style>{resalte}</style>", unsafe_allow_html=True)


def alternar(clave: str, inicial):
    """`al_tocar` de siempre: tocar un contenedor lo pone en session_state[clave]; tocar el activo vuelve a `inicial`."""
    def tocar(elegido):
        st.session_state[clave] = inicial if st.session_state.get(clave, inicial) == elegido else elegido
    return tocar


# ---------------------------------------------------------------------------
# TABLA
# ---------------------------------------------------------------------------
def titulo(texto: str, detalle: str = "") -> str:
    return (f'<div class="tb-h2"><b>{escape(texto)}</b>' + (f"<span>{escape(detalle)}</span>" if detalle else "")
            + "</div>")


def encabezado_tabla(rejilla: str, columnas: list, arriba: str = "") -> str:
    """columnas: texto, o (texto, clase). `arriba`: HTML de un título dentro de la tabla."""
    celdas = "".join(f'<span class="{c[1]}">{escape(c[0])}</span>' if isinstance(c, tuple) else f"<span>{escape(c)}</span>"
                     for c in columnas)
    return ((f'<div class="tb-tit">{arriba}</div>' if arriba else "")
            + f'<div class="tb-g tb-enc {rejilla}" aria-hidden="true">{celdas}<span></span></div>')


def html_fila(rejilla: str, celdas: list, movil: list, detalle: str = "", abierta: bool = False) -> str:
    """Una fila que se abre. celdas y movil ya vienen escapados. celdas: HTML, o (HTML, clase).
    movil: renglones de la versión de teléfono, cada uno (izquierda, derecha)."""
    ancho = "".join(f'<span class="{c[1]}">{c[0]}</span>' if isinstance(c, tuple) else f"<span>{c}</span>" for c in celdas)
    corto = "".join(f"<span><span>{a}</span>" + (f"<span>{b}</span>" if b else "") + "</span>" for a, b in movil)
    return (f'<details class="tb-f"{" open" if abierta else ""}><summary><span class="tb-g {rejilla}">{ancho}'
            f'<span class="tb-ch"></span></span><span class="tb-m">{corto}</span></summary>{detalle}</details>')


def datos_fila(pares: list, amplia: bool = False) -> str:
    """Datos de la fila abierta: [(rótulo, valor[, solo_en_teléfono])]. Escapa aquí; lo vacío no se muestra.
    `amplia`: repartidos a lo ancho y separados de lo de arriba (debajo de una ruta); con más de seis, en dos renglones."""
    muchos = sum(1 for p in pares if str(p[1] or "").strip() and not (len(p) > 2 and p[2])) > 6
    return f'<div class="tb-dl{" amplia" if amplia else ""}{" muchos" if amplia and muchos else ""}">' + "".join(
        f'<span{" class=" + chr(34) + "tb-solo-m" + chr(34) if len(p) > 2 and p[2] else ""}><small>{escape(p[0])}</small>'
        f'{escape(str(p[1]))}</span>' for p in pares if str(p[1] or "").strip()) + "</div>"


@contextmanager
def fila_con_acciones(clave: str, html: str, horizontal: bool = True):
    """Fila con widgets de Streamlit dentro. Lo que se dibuje en el `with` solo se ve con la fila abierta."""
    with st.container(key=f"tbf_{clave}", gap=None):
        st.markdown(html, unsafe_allow_html=True)
        with st.container(key=f"tbd_{clave}", horizontal=horizontal, horizontal_alignment="center",
                          vertical_alignment="bottom" if horizontal else "top"):
            yield


def pie_filtros(neutros: dict) -> None:
    """Cierra una barra de filtros: el «Filtros» que la despliega en teléfono y el borde suave de los que están
    puestos. `neutros`: {clave del widget: valor que no filtra}. Va después de crear los widgets.
    Los `tbfijo…` y el de buscar se ven siempre en el teléfono: llevan su borde, pero no marcan el botón «Filtros»."""
    puestos = [k for k, neutro in neutros.items() if str(st.session_state.get(k, neutro) or "").strip() != str(neutro or "").strip()]
    borde = f"{{box-shadow:inset 0 0 0 1.5px {BORDE_PUESTO};border-radius:12px;background:#F6FAFF}}"
    css = "".join(f'[class*="st-key-tbflt_"] > .st-key-{re.sub(r"[^a-zA-Z0-9_-]", "-", k.strip())}{borde}' for k in puestos)
    plegados = [k for k in puestos if not k.startswith(("tbfijo", "busca", "hist_busca", "oc_g_q", "oc_r_q", "oc_d_q"))]
    st.markdown(f'<details class="tb-mas{" puesto" if plegados else ""}"><summary>Filtros</summary></details>'
                + (f"<style>{css}</style>" if css else ""), unsafe_allow_html=True)


FILAS_POR_PAGINA = 20


def filas_a_la_vista(clave: str, firma, por_pagina: int = FILAS_POR_PAGINA) -> int:
    """Cuántas filas dibujar. Cambiar un filtro (`firma`) vuelve a la primera página."""
    if st.session_state.get(f"tbn_{clave}_firma") != firma:
        st.session_state[f"tbn_{clave}_firma"] = firma
        st.session_state[f"tbn_{clave}"] = por_pagina
    return max(por_pagina, int(st.session_state.get(f"tbn_{clave}", por_pagina)))


def _fijar_filas(clave: str, n: int):
    st.session_state[f"tbn_{clave}"] = n


def pie_de_tabla(clave: str, total: int, n: int, por_pagina: int = FILAS_POR_PAGINA, descarga: dict | None = None):
    """Lo que va debajo de toda tabla (v7.0, igual en todas las pantallas): «Mostrar N más», «Mostrar todos (N)» o
    «Mostrar menos», y la descarga. `descarga`: argumentos del botón, con `data` como función para que el archivo
    se arme al pulsarlo y no en cada clic de la pantalla."""
    if total <= por_pagina and not descarga:
        return
    with st.container(key=f"tblnk_{clave}", horizontal=True):
        if total > n:
            st.button(f"Mostrar {min(por_pagina, total - n)} más", key=f"tbn_{clave}_mas",
                      on_click=_fijar_filas, args=(clave, n + por_pagina))
            st.button(f"Mostrar todos ({total})", key=f"tbn_{clave}_todos", on_click=_fijar_filas, args=(clave, total))
        elif total > por_pagina:
            st.button("Mostrar menos", key=f"tbn_{clave}_menos", on_click=_fijar_filas, args=(clave, por_pagina))
        if descarga:
            st.download_button(on_click="ignore", **descarga)
    if total > n:
        with st.container(key=f"tbpie_{clave}"):
            st.caption(f"Mostrando {n} de {total}.")


def datos_por_revisar(clave: str, avisos: list, tope: int = 50):
    """Lo que el administrador debe corregir en el Sheet, siempre igual: cerrado al pie de su pantalla."""
    if not avisos:
        return
    with st.container(key=f"tbmas_{clave}"), st.expander(f"Datos por revisar en el Sheet ({len(avisos)})"):
        for a in avisos[:tope]:
            st.write(a.replace("$", "\\$"))
        if len(avisos) > tope:
            st.write(f"… y {len(avisos) - tope} más.")


# ---------------------------------------------------------------------------
# CURVA
# ---------------------------------------------------------------------------
_BASE, _TOPE, _ALTO = 190, 62, 218       # coordenadas del SVG (16 = 1 rem)


def _suave(puntos: list) -> str:
    """Trazo SVG que pasa por todos los puntos sin pasarse de ellos (interpolación cúbica monótona):
    entre dos semanas nunca dibuja un valor que no existe."""
    n = len(puntos)
    if n == 1:
        return f"M{puntos[0][0]:.1f} {puntos[0][1]:.1f}"
    d = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(puntos, puntos[1:])]
    m = [0.0] * n
    for i in range(1, n - 1):
        if d[i - 1] * d[i] > 0:
            h0, h1 = puntos[i][0] - puntos[i - 1][0], puntos[i + 1][0] - puntos[i][0]
            p = (d[i - 1] * h1 + d[i] * h0) / (h0 + h1)
            m[i] = (1 if d[i] > 0 else -1) * 2 * min(abs(d[i - 1]), abs(d[i]), abs(p) / 2)
    m[0] = (3 * d[0] - m[1]) / 2 if n > 2 else d[0]
    m[-1] = (3 * d[-1] - m[-2]) / 2 if n > 2 else d[0]
    trazo = f"M{puntos[0][0]:.1f} {puntos[0][1]:.1f}"
    for i in range(n - 1):
        (x0, y0), (x1, y1) = puntos[i], puntos[i + 1]
        h = (x1 - x0) / 3
        trazo += f"C{x0 + h:.1f} {y0 + m[i] * h:.1f} {x1 - h:.1f} {y1 - m[i + 1] * h:.1f} {x1:.1f} {y1:.1f}"
    return trazo


def html_curva(clave: str, puntos: list, tramos: list, elegido=None, promedio=None) -> str:
    """puntos: [dict(n, eje, sub="", texto=None)] a distancias iguales; tramos: [(desde, hasta, color, color final)]
    (hasta sin incluir). `elegido`: índice resaltado. `promedio`: valor de la línea de guiones."""
    n = len(puntos)
    tope = max([3] + [p["n"] for p in puntos])
    x = lambda i: (i + .5) / n * 1000                                        # noqa: E731
    y = lambda v: _BASE - v / tope * (_BASE - _TOPE - 14)                    # noqa: E731
    defs = trazos = ""
    color = {}
    for k, (a, b, c0, c1) in enumerate(tramos):
        if b <= a:
            continue
        ident = f"tb{clave}{k}"
        linea = _suave([(x(i), y(puntos[i]["n"])) for i in range(a, b)])
        defs += (f'<linearGradient id="{ident}g" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="1000" y2="0"><stop offset="0" '
                 f'stop-color="{c0}"/><stop offset="1" stop-color="{c1}"/></linearGradient><linearGradient id="{ident}f" '
                 f'gradientUnits="userSpaceOnUse" x1="0" y1="{_TOPE}" x2="0" y2="{_BASE}"><stop offset="0" stop-color="{c0}" '
                 f'stop-opacity=".34"/><stop offset=".65" stop-color="{c0}" stop-opacity=".10"/><stop offset="1" '
                 f'stop-color="{c0}" stop-opacity="0"/></linearGradient>')
        trazos += (f'<path d="{linea}V{_BASE}H{x(a):.1f}Z" fill="url(#{ident}f)"/><path d="{linea}" fill="none" '
                   f'stroke="url(#{ident}g)" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" '
                   f'vector-effect="non-scaling-stroke"/>')
        for i in range(a, b):
            color[i] = c0 if i - a < (b - a) / 2 else c1
    if promedio is not None:
        trazos += (f'<path d="M0 {y(promedio):.1f}H1000" fill="none" stroke="#9AA7B5" stroke-width="1.5" '
                   f'stroke-dasharray="2 6" vector-effect="non-scaling-stroke"/>')
    borde = {a for a, *_ in tramos} | {b for _, b, *_ in tramos}
    columnas = ""
    for i, p in enumerate(puntos):
        antes = puntos[i - 1]["n"] if i and i not in borde else -1
        luego = puntos[i + 1]["n"] if i + 1 < n and i + 1 not in borde else -1
        pico = p["n"] > 0 and p["n"] > antes and p["n"] >= luego
        on = i == elegido
        alto = y(p["n"]) / 16
        clases = f'v{"" if on or pico else " im"}{"" if p["n"] else " cero"}'
        columnas += (f'<span class="{"on" if on else ""}" style="left:{i * 100 / n:.3f}%;width:{100 / n:.3f}%;--c:{color.get(i, AZUL)}">'
                     f'<span class="{clases}" style="top:{alto - (2.4 if on else 2.1):.2f}rem"><i>{escape(str(p.get("texto") or p["n"]))}</i></span>'
                     f'<span class="p{" on" if on else "" if p["n"] else " nada"}" style="top:{alto:.2f}rem"></span>'
                     f'<span class="e{" im" if n > 13 and i % 2 else ""}">{escape(str(p["eje"]))}<small>{escape(str(p.get("sub", "")))}</small></span></span>')
    return (f'<div class="tb-cv" style="--h:15.2rem"><svg aria-hidden="true" viewBox="0 0 1000 {_ALTO}" preserveAspectRatio="none">'
            f'<defs>{defs}</defs><path d="M0 {_BASE}H1000" stroke="#E3E9F0" stroke-width="1" vector-effect="non-scaling-stroke"/>'
            f'{trazos}</svg>{columnas}</div>')


def curva(clave: str, encabezado: str, html: str, opciones: list, rotulo, al_tocar=None, args=()) -> object:
    """Dibuja la curva y devuelve la opción tocada (o None). `encabezado`: HTML del título, encima del dibujo.
    `rotulo(opcion)`: texto de cada punto para lectores de pantalla. `al_tocar(*args)`: se llama antes de
    volver a dibujar; la opción nueva está en st.session_state[f"tbtoque_{clave}"]."""
    with st.container(key=f"tbcv_{clave}", gap=None):
        st.markdown(encabezado + html, unsafe_allow_html=True)
        return st.segmented_control("Elegir en la gráfica", opciones, key=f"tbtoque_{clave}", format_func=rotulo,
                                    label_visibility="collapsed", width="stretch", on_change=al_tocar, args=args)


def _escala(tope: float) -> tuple:
    """(máximo, paso) redondos para un eje de unas cuatro líneas."""
    for paso in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if tope <= paso * 4:
            break
    return max(paso * -(-tope // paso), paso * 2), paso


def html_lineas(ejes: list, series: list, elegido=None, leyenda: list = ()) -> str:
    """Varias líneas sobre el mismo eje. ejes: [(rótulo, sub)] por mes. series: [dict(valores, color,
    punteada=False, relleno=False)], con None donde no hay dato: la línea une los meses que sí lo tienen.
    leyenda: [(texto, color, punteada)]."""
    n = len(ejes)
    maximo, paso = _escala(max([1] + [v for s in series for v in s["valores"] if v is not None]))
    x = lambda i: (i + .5) / n * 1000                              # noqa: E731
    y = lambda v: _BASE - v / maximo * (_BASE - 24)                # noqa: E731
    rejilla = "".join(f'<span class="y" style="top:{y(v) / 16:.2f}rem"><i>{v:g}</i></span>'
                      for v in range(0, int(maximo) + 1, paso))
    trazos, puntos = "", [""] * n
    for s in series:
        con_dato = [(x(i), y(v)) for i, v in enumerate(s["valores"]) if v is not None]
        if not con_dato:
            continue
        linea = _suave(con_dato)
        if s.get("relleno") and len(con_dato) > 1:
            trazos += f'<path d="{linea}V{_BASE}H{con_dato[0][0]:.1f}Z" fill="{s["color"]}" fill-opacity=".13"/>'
        trazos += (f'<path d="{linea}" fill="none" stroke="{s["color"]}" stroke-width="{2 if s.get("punteada") else 2.8}" '
                   f'stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke"'
                   + (' stroke-dasharray="5 5" stroke-opacity=".8"' if s.get("punteada") else "") + "/>")
        for i, v in enumerate(s["valores"]):
            if v is not None and i >= s.get("puntos_desde", 0):
                puntos[i] += (f'<span class="p vs{" luz" if s.get("punteada") else ""}" '
                              f'style="top:{y(v) / 16:.2f}rem;--c:{s["color"]}"></span>')
    columnas = "".join(
        f'<span class="{"on" if i == elegido else ""}" style="left:{i * 100 / n:.3f}%;width:{100 / n:.3f}%">{puntos[i]}'
        f'<span class="e{" im" if n > 13 and i % 2 else ""}">{escape(str(a))}<small>{escape(str(b))}</small></span></span>'
        for i, (a, b) in enumerate(ejes))
    pie = "".join(f'<span><i class="{"pt" if punteada else ""}" style="--c:{color}"></i>{escape(texto)}</span>'
                  for texto, color, punteada in leyenda)
    return ((f'<div class="tb-leyenda">{pie}</div>' if pie else "")
            + f'<div class="tb-cv eje" style="--h:15.2rem">{rejilla}<svg aria-hidden="true" viewBox="0 0 1000 {_ALTO}" '
              f'preserveAspectRatio="none">{trazos}</svg>{columnas}</div>')


def barras(clave: str, encabezado: str, filas: list, elegido=None, al_tocar=None, args=()) -> None:
    """Barras finas horizontales; tocar una llama a `al_tocar(*args)` con la opción nueva en
    st.session_state[f"tbtoque_{clave}"]. filas: [(nombre, valor, texto del valor, texto chico)]."""
    tope = max([f[1] for f in filas] + [0]) or 1
    cuerpo = "".join(
        f'<div class="tb-ba{"" if elegido is None else " on" if nombre == elegido else " no"}"><span>{escape(str(nombre))}</span>'
        f'<span class="r"><i style="width:{max(2.5, valor / tope * 100):.1f}%"></i></span><span><b>{escape(texto)}</b> '
        f'<small>{escape(chico)}</small></span></div>' for nombre, valor, texto, chico in filas)
    with st.container(key=f"tbba_{clave}", gap=None):
        st.markdown(f'<div class="tb-bat">{escape(encabezado)}</div>{cuerpo}', unsafe_allow_html=True)
        nombres = [f[0] for f in filas]
        st.session_state[f"tbtoque_{clave}"] = elegido if elegido in nombres else None   # sigue al filtro de arriba
        st.segmented_control(encabezado, nombres, key=f"tbtoque_{clave}", label_visibility="collapsed", width="stretch",
                             format_func=lambda n: f"{n}: {next(f[2] for f in filas if f[0] == n)}", on_change=al_tocar, args=args)


def html_tramos(pasos: list, tramos: list) -> str:
    """pasos: [(nombre, ícono)]; tramos: días entre cada dos pasos (uno menos que pasos)."""
    curva_ = ('<svg viewBox="0 0 100 24" preserveAspectRatio="none" aria-hidden="true"><path d="M12 21C36 21 40 5 50 5S64 21 88 21" '
              f'fill="none" stroke="{PUNTEADO}" stroke-width="2" stroke-dasharray="7 6" vector-effect="non-scaling-stroke"/></svg>')
    html = ""
    for i, (nombre, icono) in enumerate(pasos):
        html += f"<div class=\"n\"><i style='--ic:{mascara(icono)}'></i>{escape(nombre)}</div>"
        if i < len(tramos):
            html += f'<div class="t"><b>{tramos[i]}</b><small>{"día" if str(tramos[i]) == "1" else "días"}</small>{curva_}</div>'
    return f'<div class="tb-tr">{html}</div>'


def html_cruce(filas: list, columnas: list, valores: list) -> str:
    """Tabla de doble entrada; el azul de cada celda crece con su valor. Un cero queda vacío."""
    tope = max([v for f in valores for v in f] + [1])
    celda = lambda v: (f'<td style="background:rgba(28,105,190,{.08 + .82 * v / tope:.2f});color:{"#fff" if v / tope > .5 else TINTA}">{v}</td>'   # noqa: E731
                       if v else '<td style="background:#F6F9FC"></td>')
    return ('<div class="tb-cz"><table><thead><tr><th></th>' + "".join(f'<th scope="col">{escape(str(c))}</th>' for c in columnas)
            + "</tr></thead><tbody>" + "".join(f'<tr><th scope="row">{escape(str(f))}</th>{"".join(celda(v) for v in vs)}</tr>'
                                               for f, vs in zip(filas, valores)) + "</tbody></table></div>")
