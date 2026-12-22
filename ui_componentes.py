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
import plotly.graph_objects as go
import streamlit as st

from ui_encabezado import encabezado_html, limpiar_filtro, selectbox_sincronizado, valor_previo
import trazabilidad as tz

from sheets_io import (
    CACHE_TTL, CATEGORIAS, COL_ACTUALIZACION, COL_ACTUALIZADO_POR, COL_BL, COL_CANT,
    COL_CLIENTE_STOCK, COL_DESC, COL_EE, COL_ETA, COL_LLEGO, COL_MODELO,
    COL_OC, COL_PAIS, COL_VIA, ETAPAS_PUERTO, INDICE_ETAPA, MESES_ES,
    MESES_ES_CORTO, NO_ESPECIFICADO, SLA_ETAPA_DEFECTO, VIA_MARITIMA, EMPRESAS_PAGO,
    _norm, _slug_css, avanzar_estado_puerto, columnas_extra, confirmar_llegada,
    eliminar_embarque, es_llego_si, es_numero, fijar_fecha_declaracion, formato_dinero,
    formato_eta, hoy_rd, invalidar_caches, marcar_como_recibido, marcar_no_llego,
    registrar_log, sla_etapas, actualizar_embarque, parsear_fecha,
)
from logica import (
    CATEGORIAS_CON_OC_EE, EMPRESA_SIN_ASIGNAR, ETIQUETA_POR_CONFIRMAR, EST_PROXIMO,
    EST_PUERTO, EST_RETRASADO, EST_SIN_FECHA, EST_TRANSITO, ETIQUETA_CORTA_ETAPA,
    ICONO_ALMACEN, ICONO_ETAPA, PALETA_PAISES, SEMANAS_HORIZONTE, STATUS_COLOR,
    STATUS_ORDER, UMBRAL_PROXIMO,
    _cumple_filtro_puerto, _en_proceso, _etiquetas_desambiguadas, _etiqueta_mes_eta, _lleno,
    clave_bl, clave_fila, contar_recibidas_mes, enriquecer, es_aereo,
    esc, etiqueta_etapa, fechas_flujo_de_fila, formato_corto, lugar_de,
    ordenar_vista, resumen_atraso_puerto, texto_dias, texto_estado,
)


# ---------------------------------------------------------------------------
# CONFIGURACIÓN GENERAL
# ---------------------------------------------------------------------------
VERSION_APP = "5.63"


VISTA_EN_PROCESO_PUERTO = "Puerto/Aeropuerto · Estatus"
DIAS_ROJO_PUERTO = 15   # en «Detenidos»: 15 días o más en puerto/aeropuerto salen en rojo (v5.7)


TOPE_PROCESO = 8            # embarques con diagrama visible antes de paginar


COLOR_TOTAL = "#17A2B8"


COLOR_RECIBIDAS_MES = "#2E7D32"


COLOR_ALERTA = "#B45309"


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

.nav-rotulo { font-size:0.70rem; text-transform:uppercase; letter-spacing:0.08em;
              color:#9CA3AF; font-weight:700; margin:0 0 4px 2px; }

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

/* Resumen ejecutivo: una línea que responde "¿cómo vamos hoy?" sin leer nada más */
.resumen { background:#F8FAFC; border:1px solid var(--ant-borde); border-left:4px solid var(--ant-azul);
           border-radius:10px; padding:10px 14px; font-size:0.92rem; color:#1F2937; margin-bottom:12px; }
.resumen b { color:#0C447C; }

/* Panel de confirmación de llegadas */
.conf-titulo { font-size:0.78rem; text-transform:uppercase; letter-spacing:0.06em;
               font-weight:800; color:#92400E; background:#FEF7E6;
               border-left:4px solid #F0B90B; padding:8px 14px; border-radius:8px;
               margin:6px 0 10px 0; }
.conf-fila { display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:6px 2px; }
.conf-bl { font-weight:700; color:#111827; font-size:0.92rem; }
.conf-desc { color:#6B7280; font-size:0.85rem; }

/* ---------- KPIs ---------- */
.kpi-card { border-radius:14px; padding:14px 18px; min-height:92px; height:100%;
            display:flex; flex-direction:column; justify-content:center; align-items:center;
            text-align:center; box-shadow:0 2px 8px rgba(17,24,39,0.12); }
.kpi-label { font-size:0.70rem; font-weight:700; text-transform:uppercase; letter-spacing:0.06em;
             color:rgba(255,255,255,0.92); margin-bottom:6px; }
.kpi-value { font-size:2.0rem; font-weight:800; line-height:1; color:#fff; }
.kpi-sub { font-size:0.70rem; color:rgba(255,255,255,0.88); margin-top:6px; }

/* ---------- Barras por país (HTML puro: no se mueven en celular) ---------- */
.paises { margin:4px 0 10px; }
.pfila { display:grid; grid-template-columns:minmax(72px,26%) 1fr 34px;
         align-items:center; gap:8px; padding:3px 0; }
.pnom { font-size:.8rem; color:#374151; overflow:hidden; text-overflow:ellipsis;
        white-space:nowrap; }
.pbarra { background:rgba(0,0,0,.06); border-radius:6px; height:14px; overflow:hidden; }
.pbarra span { display:block; height:100%; border-radius:6px; }
.pval { font-size:.8rem; font-weight:700; color:#374151; text-align:right; }
@media (max-width: 640px) {
  .pfila { grid-template-columns:minmax(64px,34%) 1fr 28px; gap:6px; }
  .pnom { font-size:.74rem; }
}

/* ---------- Resumen ejecutivo de puerto/aeropuerto (filtro clicable) ----------
   El contador vive en el propio botón del filtro (Todos · N, Sin declarar · N)
   y clicarlo filtra el detalle de abajo: el número no es solo para mirar,
   también sirve para llegar al embarque. */
.ejec-detalle { border:1px solid var(--ant-borde); border-radius:10px; overflow:hidden; margin-top:8px; }
.ejec-detalle .atttl { padding:8px 14px; background:#F9FAFB; border-bottom:1px solid var(--ant-borde);
                        font-size:0.72rem; text-transform:uppercase; letter-spacing:0.04em;
                        color:#6B7280; font-weight:700; margin-bottom:0; }
.ejec-detalle .atfila { padding:7px 14px; }
@media (max-width: 640px) {
  .ejec-detalle .atmonto { margin-left:0; }
}

.atttl { font-size:.72rem; text-transform:uppercase; letter-spacing:.04em;
         color:#6B7280; margin-bottom:6px; }
.atfila { display:flex; flex-wrap:wrap; align-items:baseline; gap:4px 10px;
          padding:5px 0; border-bottom:1px dotted rgba(0,0,0,.08); font-size:.82rem; }
.atfila:last-child { border-bottom:0; }
.atbl { font-weight:700; color:#111827; }
.atoc { font-size:.74rem; color:#4B5563; background:rgba(0,0,0,.05);
        border-radius:5px; padding:1px 6px; }
.atoc.atsin { color:#92400E; background:rgba(146,64,14,.10); }
.atdias { color:#4B5563; }
.atdias.atdias-rojo { color:#B91C1C; font-weight:700; }
.atmonto { margin-left:auto; font-weight:700; color:#991B1B; white-space:nowrap;
           text-align:right; }
.atresto { color:#6B7280; font-style:italic; }

/* ---------- Chips de resumen por etapa ---------- */
.chips { display:flex; flex-wrap:wrap; gap:8px; margin:4px 0 10px 0; }
.chip { display:inline-flex; align-items:center; gap:7px; background:#fff;
        border:1px solid var(--ant-borde); border-radius:999px; padding:6px 13px;
        font-size:0.82rem; color:#374151; }
.chip b { font-size:0.98rem; color:#111827; }
.chip.on { border-color:#F0B90B; background:#FFFBEB; }

.alerta-fila { display:flex; gap:10px; align-items:baseline; padding:3px 0;
               font-size:0.87rem; color:#1F2937; flex-wrap:wrap; }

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
.flujo-cabeza { display:flex; justify-content:space-between; align-items:flex-start;
                gap:10px; flex-wrap:wrap; }
.flujo-que { color:#1E293B; font-weight:600; font-size:0.86rem; margin-top:2px; }
.flujo-cli { color:#0F172A; font-weight:600; font-size:0.82rem; }
.flujo-cli b { color:#64748B; font-weight:700; font-size:0.66rem; text-transform:uppercase;
               letter-spacing:0.04em; margin-right:4px; }
.flujo-bl { font-weight:700; color:#111827; }
.flujo-desc { color:#6B7280; font-size:0.86rem; }
.contador { display:inline-block; font-size:0.76rem; color:#1E4E8C; background:#EEF5FC; font-weight:600;
            box-shadow:inset 0 0 0 1px #D3E3F6; border-radius:6px; padding:2px 8px; margin:2px 6px 2px 0; }
.contador.ojo { background:#FEF3C7; color:#92400E; font-weight:700; }
.contador.mal { background:#FEE2E2; color:#991B1B; font-weight:800;
                box-shadow:inset 0 0 0 1px #FCA5A5; }
.contador.cerrado.ojo { background:#FFFBEB; box-shadow:inset 0 0 0 1px #FCD34D; font-weight:600; }
.contador.cerrado.mal { background:#FFF; box-shadow:inset 0 0 0 1px #FCA5A5; font-weight:700; }
.contador.bien { background:#DCFCE7; color:#166534; font-weight:600; }
.contador.ojo, .contador.bien { box-shadow:none; }

/* ---------- Lista de embarques: UN solo markup ----------
   Desktop: grid de 7 columnas (se ve como tabla).
   Celular (<=640px): cada fila se convierte en tarjeta y cada celda
   muestra su etiqueta vía data-l. Sin duplicar el DOM.            */
.lista { border:1px solid #E2E8F0; border-radius:14px; overflow:hidden;
         box-shadow:0 2px 12px rgba(15,23,42,0.07); background:#fff; }
.fila-head, .fila {
    display:grid;
    /* minmax(0,…): cada fila es su propia cuadrícula; sin eso, un aviso largo ensanchaba su columna y corría las demás */
    grid-template-columns: minmax(0,1.15fr) minmax(0,1.1fr) minmax(0,1.35fr) minmax(0,1.25fr) minmax(0,0.6fr) minmax(0,0.85fr) minmax(0,0.85fr) minmax(0,1.1fr);
    gap:10px; align-items:center;
}
.fila-head { padding:12px 18px; font-size:0.69rem; text-transform:uppercase; letter-spacing:0.05em;
             font-weight:700; color:#FFFFFF; background:linear-gradient(90deg,#2E86DE,#17A2B8); border-bottom:none; }
.fila { padding:14px 18px; font-size:0.88rem; color:#1E293B; background:#fff;
        border-bottom:1px solid #EEF2F6; border-left:4px solid #6B7280; transition:background .15s ease; }
.fila:hover { background:#F5F9FF; }
.fila:last-child { border-bottom:none; }
.c-bl { font-weight:700; color:#0F172A; word-break:break-all; letter-spacing:0.1px; }
.c-suave { color:#1E293B; font-weight:600; }
.fila > div[data-l="ETA"] { font-weight:600; color:#0F172A; }
.fila > div[data-l="Cantidad"], .fila > div[data-l="País"] { font-weight:600; color:#1E293B; }
/* Empresa como etiqueta de color (una por empresa, tonos suaves) */
.c-emp { line-height:1; }
@media (min-width:641px) { .fila-head > div, .fila > div { text-align:center; } }
.emp { display:inline-block; padding:4px 11px; border-radius:8px; font-size:0.78rem;
       font-weight:700; line-height:1.25; border:1px solid transparent; }
.emp-ant { background:#E8F1FC; color:#1D5FA8; border-color:#CFE2F8; }
.emp-tec { background:#E2F5F2; color:#0F766E; border-color:#C4EBE5; }
.emp-mot { background:#FCEFD9; color:#9A5B0B; border-color:#F6DDB4; }
.emp-sin { background:#F3F4F6; color:#6B7280; border:1px dashed #CBD5E1; font-style:italic; font-weight:600; }
.c-ref { font-weight:500; font-size:0.78rem; color:#64748B;
         margin-top:2px; letter-spacing:0.2px; }
.c-suave .c-ref { color:#0F172A; font-weight:600; font-size:0.82rem; }
.c-ref b { color:#64748B; font-weight:700; font-size:0.66rem; text-transform:uppercase;
           letter-spacing:0.05em; margin-right:3px; }
.badge { display:inline-block; padding:3px 11px; border-radius:999px;
         font-size:0.73rem; font-weight:700; color:#fff; white-space:nowrap; }
.fila .badge { white-space:normal; border-radius:12px; margin:1px 0; }   /* un aviso largo baja de línea, no invade la columna vecina */
.badge.linea { background:#fff !important; color:#4B5563; border:1px solid var(--ant-borde); }

/* Ficha completa de un embarque */
.ficha { border:1px solid var(--ant-borde); border-radius:12px; overflow:hidden; background:#fff; }
.ficha-fila { display:grid; grid-template-columns: 210px 1fr; gap:12px;
              padding:9px 16px; border-bottom:1px solid #F3F4F6; font-size:0.9rem; }
.ficha-fila:last-child { border-bottom:none; }
.ficha-k { color:#9CA3AF; font-size:0.72rem; text-transform:uppercase; letter-spacing:0.04em;
           font-weight:700; padding-top:2px; }
.ficha-v { color:#1F2937; font-weight:600; word-break:break-word; }
.vacio { padding:26px 18px; text-align:center; color:var(--ant-suave); font-size:0.9rem; background:#fff; }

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

/* Filtro por categoría: tono azul suave en reposo y degradado del tablero en la activa */
.st-key-categoria_activa div[data-testid="stButtonGroup"] button {
    background:#EEF5FC !important; border:1px solid #D3E3F6 !important;
    color:#1E4E8C !important; font-weight:600 !important;
}
.st-key-categoria_activa div[data-testid="stButtonGroup"] button:hover {
    background:#DFEBFA !important; border-color:#B9D4F1 !important; color:#0C447C !important;
}
.st-key-categoria_activa div[data-testid="stButtonGroup"] button[aria-checked="true"],
.st-key-categoria_activa div[data-testid="stButtonGroup"] button[data-testid="stBaseButton-segmented_controlActive"],
.st-key-categoria_activa div[data-testid="stButtonGroup"] button[kind="segmented_controlActive"],
.st-key-categoria_activa div[data-testid="stButtonGroup"] button[aria-selected="true"] {
    background:linear-gradient(90deg,#2E86DE,#17A2B8) !important; color:#fff !important;
    border:1px solid #2E86DE !important; font-weight:700 !important;
    box-shadow:0 2px 8px rgba(46,134,222,0.28) !important;
}
.st-key-categoria_activa div[data-testid="stButtonGroup"] button[aria-checked="true"] p,
.st-key-categoria_activa div[data-testid="stButtonGroup"] button[data-testid="stBaseButton-segmented_controlActive"] p,
.st-key-categoria_activa div[data-testid="stButtonGroup"] button[kind="segmented_controlActive"] p,
.st-key-categoria_activa div[data-testid="stButtonGroup"] button[aria-selected="true"] p { color:#fff !important; }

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
    .stButton, .stDownloadButton, [data-testid="stExpander"], .solo-pantalla,
    [data-testid="stTextInput"], [data-testid="stSelectbox"], [data-testid="stAlert"],
    [data-testid="stButtonGroup"], [data-testid="stNumberInput"], [data-testid="stDateInput"],
    [data-testid="stMultiSelect"], [data-testid="stRadio"], [data-testid="stCheckbox"],
    [data-testid="stFileUploader"] {
        display:none !important;
    }
    .block-container { padding:0 !important; max-width:100% !important; }
    .lista { border:1px solid #999; box-shadow:none; }
    .fila { break-inside:avoid; }
    .flujo { break-inside:avoid; }
    .badge, .kpi-card, .paso .pt, .pago-chip, .pago-estado, .chip, .contador, .resumen,
    .stMarkdown div[style*="linear-gradient"] { -webkit-print-color-adjust:exact; print-color-adjust:exact; }
}

/* ==========================================================================
   CELULAR (iOS y Android). Tres cosas que rompían la experiencia:
   1) Safari hace zoom automático al enfocar un input de menos de 16px.
   2) Los botones de Streamlit quedan por debajo de los 44px que Apple pide
      como área táctil mínima; con dedo grande se falla el clic.
   3) Cinco columnas de KPI en una pantalla de 380px son ilegibles.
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

    div[class*="st-key-kpirow_"] div[data-testid="stHorizontalBlock"],
    div[class*="st-key-pagokpirow"] div[data-testid="stHorizontalBlock"],
    div[class*="st-key-bikpirow"] div[data-testid="stHorizontalBlock"] {
        display:flex !important; flex-direction:row !important; flex-wrap:wrap !important; gap:8px !important;
    }
    div[class*="st-key-kpirow_"] div[data-testid="stColumn"],
    div[class*="st-key-kpirow_"] div[data-testid="column"],
    div[class*="st-key-pagokpirow"] div[data-testid="stColumn"],
    div[class*="st-key-pagokpirow"] div[data-testid="column"],
    div[class*="st-key-bikpirow"] div[data-testid="stColumn"],
    div[class*="st-key-bikpirow"] div[data-testid="column"] {
        flex:1 1 calc(50% - 8px) !important; min-width:calc(50% - 8px) !important;
        width:calc(50% - 8px) !important;
    }
}
@media (max-width: 640px) {
    .fila-head { display:none; }
    .lista { border:none; box-shadow:none; background:transparent; }
    .fila { display:block; border:1px solid var(--ant-borde); border-left-width:5px;
            border-radius:12px; margin-bottom:10px; padding:13px 16px;
            box-shadow:0 1px 4px rgba(17,24,39,0.06); }
    .fila > div { padding:2px 0; }
    .fila > div[data-l]:not(.c-bl):not(.c-badge)::before {
        content: attr(data-l) ": "; font-size:0.68rem; text-transform:uppercase;
        letter-spacing:0.04em; color:#9CA3AF; font-weight:700;
    }
    .c-bl { font-size:1.0rem; margin-bottom:2px; }
    .ant-title { font-size:1.55rem; }
    .kpi-value { font-size:1.55rem; }
    .ficha-fila { grid-template-columns:1fr; gap:2px; }

    .flujo { flex-direction:column; }
    .paso { flex-direction:row; align-items:center; text-align:left; gap:10px; padding:4px 0; }
    .paso::before { top:-10px; left:15px; width:3px; height:22px; }
    .paso .et { margin-top:0; font-size:0.84rem; }
    .paso .fch { font-size:0.74rem; }
}
@media (min-width:641px) and (max-width:820px) {
    .fila-head, .fila { gap:6px; padding-left:12px; padding-right:12px; }
    .badge { font-size:0.68rem; padding:3px 8px; }
}
@media (min-width:721px) and (max-width:820px) {
    .stButton button, .stDownloadButton button,
    div[data-testid="stButtonGroup"] button { min-height:44px !important; }
    .stTextInput input, .stNumberInput input, .stDateInput input,
    div[data-baseweb="select"] > div { min-height:44px !important; }
}
@media (max-width:720px) {
    div[class*="st-key-pagokpi_"] button p:last-of-type { font-size:1.05rem !important; }
    .block-container { padding-left:calc(0.8rem + env(safe-area-inset-left,0px)) !important;
                       padding-right:calc(0.8rem + env(safe-area-inset-right,0px)) !important; }
}
@media (max-width:820px) {
    .block-container { padding-top:4rem; }
}
.badge { text-shadow:0 1px 2px rgba(0,0,0,0.35); }
button, a, div[data-testid="stButtonGroup"] button { -webkit-tap-highlight-color:rgba(12,68,124,0.08); }
</style>
"""


def html_atraso_puerto(df, contexto: str = "") -> None:
    """Filtro clicable de lo que está parado en puerto/aeropuerto: el contador
    vive en el propio botón (Todos · N, Sin declarar · N) y clicarlo filtra el
    detalle de abajo, así el número también sirve para llegar al embarque.

    Ya no muestra dinero. El costo de la demora no se estima con una tarifa por
    día —varía por naviera, terminal, volumen y espacio— sino que se observa
    comparando estimado contra pagado, y eso vive en el módulo de Estatus de
    Pago. Mostrar aquí un peso calculado con una tarifa inventada era peor que
    no mostrar nada.

    Tampoco queda la pestaña "Atrasados": comparaba los días en puerto contra
    un umbral fijo, igual para barco y avión, que no correspondía a ningún
    plazo real. El único corte que este dato sostiene es declarado / sin
    declarar.

    `contexto` distingue el filtro cuando el mismo bloque aparece en más de una
    vista: sin esto, el estado de un filtro se pisaría con el de otro."""
    r = resumen_atraso_puerto(df)
    if not r["n_puerto"]:
        return

    clave_estado = f"filtro_puerto_{_slug_css(contexto)}"
    clave_click = f"filtro_puerto_click_{_slug_css(contexto)}"
    actual = st.session_state.get(clave_estado, "todos")

    opciones = [
        ("todos", f'Todos · {r["n_puerto"]}', "#0C447C"),
        ("sin_declarar", f'Sin declarar · {r["n_sin_declarar"]}', "#B45309"),
    ]

    slug_ctx = _slug_css(contexto)
    estilos = "".join(
        f'.st-key-fpuerto_{slug_ctx}_{op} button {{'
        f'border:1.5px solid {color} !important; border-radius:999px !important;'
        f'background:{color if actual == op else "#fff"} !important;'
        f'font-weight:700 !important;}} '
        f'.st-key-fpuerto_{slug_ctx}_{op} button p {{'
        f'color:{"#fff" if actual == op else color} !important;}} '
        for op, _, color in opciones
    )
    st.markdown(f"<style>{estilos}</style>", unsafe_allow_html=True)

    cols = st.columns(len(opciones))
    for col, (op, etiqueta, _color) in zip(cols, opciones):
        with col:
            with st.container(key=f"fpuerto_{slug_ctx}_{op}"):
                if st.button(etiqueta, key=f"btn_{clave_estado}_{op}", width="stretch"):
                    st.session_state[clave_estado] = op
                    st.session_state[clave_click] = True
                    rerun_fragmento()

    st.caption(f"Promedio: {r['dias_promedio']:.0f} días en puerto/aeropuerto")

    # El detalle se queda oculto hasta que se clickee alguno de los botones de
    # arriba, aunque sea "Todos": antes se desplegaba de una vez y era la tabla
    # más larga de la pantalla sin que nadie la hubiera pedido todavía.
    if not st.session_state.get(clave_click, False):
        return

    detalle = r["detalle"]
    if actual == "sin_declarar":
        detalle = [d for d in detalle if d["sin_declarar"]]

    if not detalle:
        st.caption("No hay embarques que coincidan con este filtro.")
        return

    filas = []
    for d in detalle[:10]:
        ref = esc(d["bl"]) or "&mdash;"
        oc = (f' <span class="atoc">OC {esc(d["oc"])}</span>' if d["oc"]
              else ' <span class="atoc atsin">sin OC</span>')
        # d["lugar"] sale de la Via_Transporte real de ESA fila (lugar_de en
        # logica.py): un embarque aéreo dice "aeropuerto" aquí aunque su
        # Categoria del Sheet no sea "Aéreos", y viceversa.
        estado = ('<span class="atmonto">Sin declarar</span>' if d["sin_declarar"]
                  else '<span class="atmonto" style="color:#4B5563;">Declarado</span>')
        filas.append(
            f'<div class="atfila">'
            f'<span class="atbl">{ref}</span>{oc}'
            f'<span class="atdias{" atdias-rojo" if d["dias"] >= DIAS_ROJO_PUERTO else ""}">'
            f'{d["dias"]} días en {d["lugar"]}</span>'
            f'{estado}</div>'
        )
    resto = len(detalle) - 10
    if resto > 0:
        filas.append(f'<div class="atfila atresto">y {resto} más</div>')

    st.markdown(
        '<div class="ejec-detalle"><div class="atttl" style="text-align:center;">'
        'Detenidos en puerto/aeropuerto</div>' + "".join(filas) + "</div>",
        unsafe_allow_html=True,
    )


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


def tarjeta_kpi(label: str, valor, color: str, sub: str = "") -> str:
    extra = f'<div class="kpi-sub">{esc(sub)}</div>' if sub else ""
    return (
        f'<div class="kpi-card" style="background:{color};">'
        f'<div class="kpi-label">{esc(label)}</div>'
        f'<div class="kpi-value">{valor}</div>{extra}</div>'
    )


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


def html_chips(conteos: dict, resaltar: str = "") -> str:
    """Resumen por etapa como chips que se acomodan solos. Reemplaza a varios
    st.metric en fila, que en un celular de 380px quedaban ilegibles."""
    piezas = ['<div class="chips">']
    for etapa in ETAPAS_PUERTO:
        clase = "chip on" if etapa == resaltar else "chip"
        piezas.append(
            f'<span class="{clase}">{ICONO_ETAPA[etapa]} '
            f'{esc(ETIQUETA_CORTA_ETAPA.get(etapa, etapa))} <b>{int(conteos.get(etapa, 0))}</b></span>'
        )
    piezas.append("</div>")
    return "".join(piezas)


def marca(clase: str) -> str:
    if "mal" in clase:
        return "⚠ "
    if "ojo" in clase:
        return "● "
    # El ✓ acompaña al verde por la misma razón que el ⚠ acompaña al rojo: esto
    # se ve en celular y se imprime, y el color solo no alcanza.
    return "✓ " if "bien" in clase else ""


def _clase_contador(dias, limite, cerrado: bool = False) -> str:
    """Gris dentro del plazo, ámbar apenas lo pasa, rojo cuando ya se fue de las
    manos. Dos niveles y no uno para que el rojo signifique algo: si todo lo
    vencido sale rojo, en dos semanas nadie lo mira.

    Una etapa cerrada DENTRO del plazo sale en verde: ahí ya hay un veredicto
    ("esto salió bien") y el gris no lo dice. Mientras la etapa sigue abierta se
    queda en gris, porque todavía no hay nada que juzgar."""
    if not es_numero(dias) or not limite:
        return "contador"
    if dias <= limite:
        return "contador bien" if cerrado else "contador"
    nivel = "mal" if dias > limite * 2 else "ojo"
    return f"contador {nivel} cerrado" if cerrado else f"contador {nivel}"


def _chip(clase: str, etiqueta: str, dias) -> str:
    """Todos los contadores con el mismo formato 'Etiqueta: N días'."""
    return f'<span class="{clase}">{marca(clase)}{etiqueta}: {texto_dias(dias)}</span>'


def html_contadores(fila) -> str:
    """Los contadores operativos de un embarque, en línea."""
    piezas = []
    sla = sla_etapas()
    transito = fila.get("DiasTransito")
    if es_numero(transito):
        etiqueta = "Duración del tránsito" if fila.get("F_Puerto") else "En tránsito"
        piezas.append(_chip("contador", etiqueta, transito))
    dias_puerto = fila.get("DiasEnPuerto")
    if es_numero(dias_puerto):
        # El tiempo total en puerto abarca las dos etapas, así que se compara
        # contra la suma de sus plazos, no contra el de una sola.
        lugar = lugar_de(fila.get(COL_VIA, ""))
        clase = _clase_contador(dias_puerto, sum(v for k, v in sla.items()
                                                 if k in SLA_ETAPA_DEFECTO))
        piezas.append(_chip(clase, f"En {lugar}", dias_puerto))
    declarado = fila.get("F_Declaracion")
    dias_etapa = fila.get("DiasEnEtapa")
    if declarado and es_numero(dias_etapa):
        piezas.append(_chip(_clase_contador(dias_etapa, sla.get("Recepción y declaración")),
                            "Declarado sin retirar", dias_etapa))
    return "".join(piezas)


def _ref_oc_ee(fila) -> str:
    """OC y EE son los números con los que el equipo realmente rastrea la carga
    suelta y la aérea; no verlos en la lista obligaba a abrir cada embarque."""
    piezas = []
    for columna in (COL_OC, COL_EE):
        valor = str(fila.get(columna, "") or "").strip()
        # "nan" aparece cuando se concatenan categorías cuyas pestañas no tienen
        # la columna; mostrarlo sería peor que no mostrar nada.
        if valor and valor.upper() not in ("N/A", "NA", "NAN", "NONE", "-", "—"):
            piezas.append(f"{columna} {esc(valor)}")
    return f'<div class="c-ref">{" · ".join(piezas)}</div>' if piezas else ""


def _celda_referencia(r) -> str:
    """La 3ra columna de la lista. Antes elegía UN dato para mostrar (Modelo/
    Serie si había, si no Cliente/Stock, si no un guion bajo un encabezado
    genérico 'Referencia' cuando la vista mezclaba categorías) — y eso
    escondía el dato que no ganaba la elección, aunque estuviera lleno en el
    Sheet. Ahora se muestran los DOS, siempre, cada uno con su propia
    etiqueta: si alguno está vacío en esa fila, se ve un guion solo en ese,
    nunca se oculta la fila entera ni el otro dato."""
    modelo = str(r.get(COL_MODELO, "") or "").strip()
    cliente = str(r.get(COL_CLIENTE_STOCK, "") or "").strip()
    return (
        '<div class="c-suave">'
        f'<div class="c-ref"><b>Modelo/Serie:</b> {esc(modelo) if modelo else "—"}</div>'
        f'<div class="c-ref"><b>Cliente:</b> {esc(cliente) if cliente else "—"}</div>'
        "</div>"
    )


def render_lista(df: pd.DataFrame):
    """Un solo bloque HTML: tabla en desktop, tarjetas en celular (lo decide el CSS)."""
    if df.empty:
        st.markdown('<div class="lista"><div class="vacio">No hay embarques que coincidan con el filtro.</div></div>',
                    unsafe_allow_html=True)
        return

    partes = [
        '<div class="lista"><div class="fila-head">'
        "<div>Empresa</div><div>BL</div><div>Descripción</div><div>Modelo/Serie · Cliente</div><div>Cant.</div>"
        "<div>País</div><div>ETA</div><div>Estado</div></div>"
    ]
    for _, r in df.iterrows():
        color = STATUS_COLOR.get(r["EstadoTexto"], "#6B7280")
        etapa = str(r.get("EtapaActual", "")).strip()
        etiqueta = texto_estado(r["EstadoTexto"], r["DiasRel"], r.get(COL_VIA, ""),
                                sin_confirmar=not etapa)
        badge_etapa = ""
        if etapa:
            icono = "✈️" if (etapa == ETAPAS_PUERTO[0] and es_aereo(r.get(COL_VIA, ""))) \
                else ICONO_ETAPA[etapa]
            badge_etapa = (f'<span class="badge linea">{icono} '
                           f'{esc(etiqueta_etapa(etapa, r.get(COL_VIA, "")))}</span>')
        alerta = str(r.get("Alerta", "") or "").strip()
        badge_alerta = f'<span class="badge" style="background:{COLOR_ALERTA};">⚠ {esc(alerta)}</span>' if alerta else ""
        if r.get("BLRepetido"):
            badge_alerta += ('<span class="badge" style="background:#7C3AED;" '
                             'title="Este BL aparece en más de una fila">⧉ BL repetido</span>')
        empresa = str(r.get("EmpresaTransito", "") or "").strip() or EMPRESA_SIN_ASIGNAR
        clase_emp = dict(zip(EMPRESAS_PAGO, ("emp-ant", "emp-tec", "emp-mot"))).get(empresa, "emp-sin")
        partes.append(
            f'<div class="fila" style="border-left-color:{color};">'
            f'<div class="c-emp" data-l="Empresa"><span class="emp {clase_emp}">{esc(empresa)}</span></div>'
            f'<div class="c-bl" data-l="BL">{esc(r[COL_BL]) if str(r[COL_BL]).strip() else "(sin BL)"}'
            f'{_ref_oc_ee(r)}</div>'
            f'<div class="c-suave" data-l="Descripción">{esc(r[COL_DESC])}</div>'
            f'{_celda_referencia(r)}'
            f'<div data-l="Cantidad">{esc(r[COL_CANT])}</div>'
            f'<div data-l="País">{esc(r[COL_PAIS])}</div>'
            f'<div data-l="ETA">{esc(formato_eta(r[COL_ETA]))}</div>'
            f'<div class="c-badge" data-l="Estado">'
            f'<span class="badge" style="background:{color};">{esc(etiqueta)}</span> '
            f'{badge_etapa} {badge_alerta}</div>'
            f"</div>"
        )
    partes.append("</div>")
    st.markdown("".join(partes), unsafe_allow_html=True)


# cache_resource y no cache_data (v5.35): cache_data re-crea y re-valida la figura en cada lectura; nadie
# la modifica después de leerla, así que no hace falta copia.
@st.cache_resource(ttl=CACHE_TTL, show_spinner=False)
def _figura_linea_tiempo(df: pd.DataFrame) -> go.Figure:
    """Arma la figura (sin dibujarla) — cacheada porque no depende de los
    filtros de más abajo (buscador, país, etapa, orden): usa el df completo de
    la categoría, así que antes se reconstruía en cada tecla del buscador sin
    necesidad. Misma ventana de 45s que el resto del tablero."""
    hoy = hoy_rd()
    inicio_semana = hoy - timedelta(days=hoy.weekday())
    etiquetas, valores, colores = [], [], []

    retrasados = int((df["EstadoTexto"] == EST_RETRASADO).sum())
    if retrasados:
        etiquetas.append("Retrasados")
        valores.append(retrasados)
        colores.append(STATUS_COLOR[EST_RETRASADO])

    vencidos = int((df["EstadoTexto"] == EST_PUERTO).sum())
    if vencidos:
        etiquetas.append("Por confirmar")
        valores.append(vencidos)
        colores.append(STATUS_COLOR[EST_PUERTO])

    con_fecha = df[df["ETAFecha"].notna() & ~df["EstadoTexto"].isin([EST_PUERTO, EST_RETRASADO])]
    for i in range(SEMANAS_HORIZONTE):
        desde = inicio_semana + timedelta(weeks=i)
        hasta = desde + timedelta(days=6)
        n = int(sum(1 for f in con_fecha["ETAFecha"] if desde <= f <= hasta))
        if i == 0:
            etiqueta = "Esta semana"
        elif i == 1:
            etiqueta = "Próxima semana"
        else:
            etiqueta = f"{desde.day} {MESES_ES_CORTO[desde.month]}"
        etiquetas.append(etiqueta)
        valores.append(n)
        colores.append(STATUS_COLOR[EST_PROXIMO] if i == 0 else STATUS_COLOR[EST_TRANSITO])

    lejanos = int(sum(1 for f in con_fecha["ETAFecha"]
                      if f > inicio_semana + timedelta(weeks=SEMANAS_HORIZONTE) - timedelta(days=1)))
    if lejanos:
        etiquetas.append(f"+{SEMANAS_HORIZONTE} sem")
        valores.append(lejanos)
        colores.append("#9CA3AF")

    fig = go.Figure(
        data=[go.Bar(x=etiquetas, y=valores, marker=dict(color=colores),
                     text=[v if v else "" for v in valores], textposition="outside",
                     hovertemplate="%{x}: %{y} embarque(s)<extra></extra>")]
    )
    fig.update_layout(
        margin=dict(t=18, b=10, l=10, r=10), height=260,
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#374151", size=11), showlegend=False,
        xaxis=dict(showgrid=False, title=""),
        yaxis=dict(showgrid=True, gridcolor="#F3F4F6", showticklabels=False, title=""),
        bargap=0.35, dragmode=False,
    )
    return fig


def grafico_linea_tiempo(df: pd.DataFrame, key: str):
    """Qué viene encima, semana por semana. Responde la pregunta que un gerente
    hace de verdad ('¿qué me llega en las próximas semanas?')."""
    fig = _figura_linea_tiempo(df)
    st.plotly_chart(fig, width="stretch",
                    config={"displayModeBar": False, "staticPlot": True, "responsive": True},
                    key=f"tl_{key}")


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def _html_paises(df: pd.DataFrame) -> str:
    """Arma el HTML de las barras por país — cacheado por la misma razón que
    la gráfica de llegadas: no depende de los filtros de más abajo. Cadena
    vacía cuando no hay nada que mostrar, para no complicarle la vida al
    llamador con un None."""
    if COL_PAIS not in df.columns or df.empty:
        return ""
    serie = df[COL_PAIS].replace("", NO_ESPECIFICADO).value_counts()
    if serie.empty:
        return ""
    tope = int(serie.max()) or 1
    piezas = ['<div class="paises"><div class="atttl">Por país de origen</div>']
    for i, (pais, n) in enumerate(serie.items()):
        ancho = max(4.0, (int(n) / tope) * 100.0)
        color = PALETA_PAISES[i % len(PALETA_PAISES)]
        piezas.append(
            f'<div class="pfila"><div class="pnom">{esc(str(pais))}</div>'
            f'<div class="pbarra"><span style="width:{ancho:.1f}%;background:{color}"></span></div>'
            f'<div class="pval">{int(n)}</div></div>'
        )
    piezas.append("</div>")
    return "".join(piezas)


def grafico_paises(df: pd.DataFrame, key: str):
    """Barras por país en HTML/CSS, no en Plotly.

    Plotly recalcula el ancho del eje según el largo de las etiquetas y lo vuelve
    a hacer en cada redibujado: en celular eso es lo que hacía que las barras se
    movieran solas al girar el teléfono o al abrir el teclado. Estas barras miden
    en porcentaje del ancho disponible, así que no dependen del texto ni de
    JavaScript, y se imprimen bien."""
    html = _html_paises(df)
    if html:
        st.markdown(html, unsafe_allow_html=True)


def _ficha_embarque(fila):
    """Todos los campos del embarque, incluidas las columnas que alguien haya
    agregado en el Sheet y que la app no gestiona."""
    categoria = fila["Categoria"]
    via = str(fila.get(COL_VIA, "") or "").strip()
    es_aerea = es_aereo(via)
    campos = [
        ("BL", fila[COL_BL]),
        ("Descripción", fila[COL_DESC]),
    ]
    if str(fila.get(COL_MODELO, "")).strip():
        campos.append(("Modelo / Serie", fila[COL_MODELO]))
    campos += [
        ("Cantidad", fila[COL_CANT]),
        ("País de origen", fila[COL_PAIS]),
        ("Categoría", categoria),
        ("Empresa", fila.get("EmpresaTransito", "") or EMPRESA_SIN_ASIGNAR),
        ("Vía", via or VIA_MARITIMA),
        ("ETA", formato_eta(fila[COL_ETA])),
        ("Estado", texto_estado(fila["EstadoTexto"], fila["DiasRel"], via,
                                sin_confirmar=not str(fila.get("EtapaActual", "")).strip())),
    ]
    if categoria in CATEGORIAS_CON_OC_EE:
        if str(fila.get(COL_OC, "")).strip():
            campos.append(("OC", fila[COL_OC]))
        if str(fila.get(COL_EE, "")).strip():
            campos.append(("EE", fila[COL_EE]))
    if str(fila.get(COL_CLIENTE_STOCK, "")).strip():
        campos.append(("Cliente / Stock", fila[COL_CLIENTE_STOCK]))
    if fila.get("F_Salida"):
        campos.append(("Fecha de salida", formato_eta(fila["F_Salida"])))
    if es_numero(fila.get("DiasTransito")):
        etiqueta = "Duración del tránsito" if fila.get("F_Puerto") else "En tránsito"
        campos.append((etiqueta, texto_dias(fila["DiasTransito"])))

    llego = str(fila.get(COL_LLEGO, "") or "").strip()
    campos.append(("¿Llegó?", llego or "Sin revisar"))

    etapa = str(fila.get("EtapaActual", "")).strip()
    if etapa:
        etiqueta_actual = "Llegada al aeropuerto" if (es_aerea and etapa == ETAPAS_PUERTO[0]) else etapa
        campos.append(("Etapa actual", etiqueta_actual))
        fechas = fechas_flujo_de_fila(fila)
        rotulos = {
            "Llegada a puerto": "Llegada al aeropuerto" if es_aerea else "Llegada a puerto",
            "Recepción y declaración": "Declaración",
        }
        for nombre_etapa, fecha in fechas.items():
            if fecha:
                campos.append((rotulos[nombre_etapa], formato_eta(fecha)))
        if es_numero(fila.get("DiasEnPuerto")):
            campos.append((f"En {lugar_de(via)}", texto_dias(fila["DiasEnPuerto"])))
    if str(fila.get("Alerta", "") or "").strip():
        campos.append(("⚠ Atención", fila["Alerta"]))

    for extra in columnas_extra(fila.to_frame().T):
        campos.append((extra.replace("_", " "), fila[extra]))
    if str(fila.get(COL_ACTUALIZACION, "")).strip():
        autor = str(fila.get(COL_ACTUALIZADO_POR, "")).strip()
        campos.append(("Última actualización",
                       f"{fila[COL_ACTUALIZACION]}" + (f" · {autor}" if autor else "")))
    campos.append(("Fila en el Sheet", fila.get("FilaSheet", "—")))

    filas_html = "".join(
        f'<div class="ficha-fila"><div class="ficha-k">{esc(k)}</div>'
        f'<div class="ficha-v">{esc(v)}</div></div>'
        for k, v in campos
    )
    st.markdown(f'<div class="ficha">{filas_html}</div>', unsafe_allow_html=True)
    if etapa:
        st.markdown(html_flujo(fechas_flujo_de_fila(fila), etapa, es_aerea=es_aerea),
                    unsafe_allow_html=True)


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


def _resumen_ejecutivo(df: pd.DataFrame, recibidas_mes: int) -> str:
    """Una línea que contesta '¿cómo vamos hoy?' sin obligar a leer el tablero
    entero. Es lo primero que ve el presidente al abrir desde el celular."""
    hoy = hoy_rd()
    fin_semana = hoy + timedelta(days=(6 - hoy.weekday()))
    esta_semana = int(sum(1 for f in df["ETAFecha"] if f and hoy <= f <= fin_semana))
    por_confirmar = int(((df["EstadoTexto"] == EST_PUERTO) &
                         (df["EtapaActual"].astype(str).str.strip() == "")).sum())
    retrasados = int((df["EstadoTexto"] == EST_RETRASADO).sum())
    en_puerto = len(_en_proceso(df))
    trabados = int((df["Alerta"].astype(str).str.strip() != "").sum())

    # No se repite aquí el total de embarques: ya es el KPI "Total en tránsito".
    piezas = []
    if esta_semana:
        piezas.append(f"<b>{esta_semana}</b> con llegada esta semana")
    if en_puerto:
        piezas.append(f"<b>{en_puerto}</b> en proceso en puerto")
    if por_confirmar:
        piezas.append(f"<b>{por_confirmar}</b> por confirmar llegada")
    if retrasados:
        piezas.append(f"<b>{retrasados}</b> retrasados")
    if trabados:
        piezas.append(f"<b>{trabados}</b> pasados de tiempo en su etapa")
    if recibidas_mes:
        piezas.append(f"<b>{recibidas_mes}</b> recibidos en {MESES_ES[hoy.month].lower()}")
    if not piezas:
        return ""
    return f'<div class="resumen">{" · ".join(piezas)}.</div>'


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


def _paso_declaracion(fila, clave: str, bl: str, categoria: str, compacto: bool = False, salida=st):
    """Paso azul 'Declaración': la fecha va junto al botón, en el mismo renglón.
    Dentro de un form, cambiar la fecha no recarga la pantalla: solo el botón escribe.
    `compacto` es la fila de la tarjeta de trazabilidad; `salida` es dónde se pinta un error."""
    with st.form(f"form_decl_{clave}", border=False):
        c1, c2 = st.columns([1.1, 2.6] if compacto else [1, 1.6], vertical_alignment="bottom")
        fecha = c1.date_input("Fecha de declaración", value=hoy_rd(), format="DD/MM/YYYY",
                              key=f"fdecl_{clave}")
        icono = "" if compacto else f"{ICONO_ETAPA['Recepción y declaración']} "
        enviar = c2.form_submit_button(f"{icono}Confirmar declaración", type="primary", width="stretch")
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


def _paso_almacen(fila, clave: str, bl: str, categoria: str, compacto: bool = False, salida=st):
    """Paso azul 'Recepción en almacén' (archiva). Misma idea: fecha + botón en un renglón.
    Venta CIF y Enviado al Cliente (decisión #30) quedan en un desplegable aparte y son
    excluyentes entre sí; con cualquiera de los dos no hay fecha de almacén.
    En la tarjeta de trazabilidad (`compacto`) el destino es una lista en el mismo renglón."""
    with st.form(f"form_alm_{clave}", border=False):
        if compacto:
            c1, c2, c3 = st.columns([1.1, 1.3, 1.3], vertical_alignment="bottom")
            fecha = c1.date_input("Fecha de recepción", value=hoy_rd(), format="DD/MM/YYYY",
                                  key=f"alm_{clave}")
            destino = c2.selectbox("Destino", DESTINOS_RECEPCION, key=f"dest_{clave}", help=AYUDA_DESTINO)
            enviar = c3.form_submit_button("Confirmar recepción", type="primary", width="stretch")
        else:
            c1, c2 = st.columns([1, 1.6], vertical_alignment="bottom")
            fecha = c1.date_input("Fecha de recepción en almacén", value=hoy_rd(), format="DD/MM/YYYY",
                                  key=f"alm_{clave}")
            enviar = c2.form_submit_button(f"{ICONO_ALMACEN} Confirmar recepción en almacén",
                                           type="primary", width="stretch")
            with st.expander("¿No entró a almacén? (Venta CIF / Enviado al Cliente)"):
                destino = st.radio("Destino", DESTINOS_RECEPCION, key=f"dest_{clave}",
                                   label_visibility="collapsed")
                st.caption(AYUDA_DESTINO.replace("de recepción se", "de arriba se"))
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


def _estancia(fila, es_aerea: bool) -> dict:
    """Los días en puerto (o aeropuerto) para la línea del BL, con los mismos umbrales de color
    que los contadores. Es lo único que se muestra de la estancia (v5.52)."""
    sla = sla_etapas()

    def _nivel(dias, limite):
        clase = _clase_contador(dias, limite)
        return "mal" if "mal" in clase else "ojo" if "ojo" in clase else ""

    notas = []
    dias = fila.get("DiasEnPuerto")
    if es_numero(dias):
        lugar = "aeropuerto" if es_aerea else "puerto"
        notas.append((f"{texto_dias(dias)} en {lugar}",
                      _nivel(dias, sum(v for k, v in sla.items() if k in SLA_ETAPA_DEFECTO))))
    return {"aerea": es_aerea, "notas": notas}


def _tarjeta_rastreador(fila, clave: str, bl: str, categoria: str, es_aerea: bool, cargo, es_admin: bool):
    """Tarjeta de un embarque en Puerto/Aeropuerto: cinta de pasos y estatus, avisos y una fila de acciones."""
    fechas = fechas_flujo_de_fila(fila)
    insignia = (f'<span class="badge" style="background:#7C3AED;">⧉ BL repetido · '
                f'fila {esc(fila.get("FilaSheet", "?"))}</span>' if fila.get("BLRepetido") else "")
    avisos = []
    # La alerta de etapa ya la dicen los días en puerto de la primera línea; solo queda la de un embarque sin llegada.
    if not str(fila.get("EtapaActual", "")).strip() and str(fila.get("Alerta", "") or "").strip():
        avisos.append(esc(fila.get("Alerta")))
    transito = fila.get("DiasTransito")
    if es_numero(transito) and transito < 0:
        avisos.append("La fecha de salida es posterior a la llegada: corrígela en el Sheet.")
    raro = str(fila.get("FlujoRaro", "") or "").strip()
    if raro:
        avisos.append(f"Fechas fuera de orden: {esc(raro)} Los contadores de este embarque no son confiables.")

    with st.container(border=True, key=f"tzcard_{clave}"):
        st.markdown(
            tz.html_tarjeta(bl, (fila.get(COL_DESC, ""), fila.get(COL_CLIENTE_STOCK, ""), categoria),
                            tz.liquidacion_de(fila)[0], fechas[ETAPAS_PUERTO[0]], fechas[ETAPAS_PUERTO[1]], None,
                            cargo, estancia=_estancia(fila, es_aerea), insignia=insignia, avisos=avisos,
                            siguiente=("Almacén" if _lleno(fila.get("F_Declaracion")) else "Declaración")
                            if es_admin and bl else ""),
            unsafe_allow_html=True,
        )
        if not (es_admin and bl):
            return
        declarado = _lleno(fila.get("F_Declaracion"))
        acciones = st.container(key=f"tzacc_{clave}")
        error = st.empty()   # fuera de la fila de acciones para que no la descuadre
        with acciones:
            principal, mas = st.columns([3.7, 0.8], vertical_alignment="bottom")
            with principal:
                paso = _paso_almacen if declarado else _paso_declaracion
                paso(fila, clave, bl, categoria, compacto=True, salida=error)
            with mas:
                with st.popover("Más", width="stretch"):
                    _panel_correccion(fila, clave, bl, categoria, declarado, es_aerea)
                    tz.control_liquidacion(fila, clave, categoria, categoria, cargo)


def _panel_en_proceso(df: pd.DataFrame, rol: str, contexto: str, cargos: dict = None):
    """Un diagrama por embarque, siempre visible. El admin avanza con un solo
    botón (la etapa siguiente, que es el 95% de los casos) y corrige fechas o
    retrocede desde el desplegable, que es lo raro.

    'contexto' identifica desde dónde se llama: el mismo embarque puede aparecer
    en más de una vista y sin esto las claves de sus widgets chocan.

    Con `cargos` (ver trazabilidad.leer_cargos) cada embarque sale como tarjeta de
    trazabilidad (_tarjeta_rastreador); con None, el diagrama de siempre."""
    es_admin = rol == "admin"
    if cargos is not None:
        st.markdown(tz.CSS, unsafe_allow_html=True)
    filtro_activo = st.session_state.get(f"filtro_puerto_{_slug_css(contexto)}", "todos")
    df = df.copy()
    # Con el filtro en "todos" (el estado por defecto) _cumple_filtro_puerto()
    # siempre da True, así que se evita el .apply() fila por fila en el caso más
    # común, que es también el que se repite en cada tecla del buscador.
    if filtro_activo == "todos":
        df["_NoCumpleFiltro"] = False
    else:
        df["_NoCumpleFiltro"] = ~df.apply(lambda f: _cumple_filtro_puerto(f, filtro_activo), axis=1)
    orden = df.sort_values(["_NoCumpleFiltro", "AlertaDias", "EtapaIdx", COL_ETA],
                           ascending=[True, False, True, True], na_position="last")

    if filtro_activo != "todos":
        n_cumple = int((~orden["_NoCumpleFiltro"]).sum())
        if n_cumple:
            st.caption(f"Mostrando primero los {n_cumple} embarque(s) que cumplen el filtro activo de arriba.")

    clave_ver = f"ver_todos_{_slug_css(contexto)}"
    ver_todos = st.session_state.get(clave_ver, False)
    visibles = orden if ver_todos else orden.head(TOPE_PROCESO)

    for _, fila in visibles.iterrows():
        bl = str(fila[COL_BL]).strip()
        categoria = fila["Categoria"]
        etapa = str(fila.get("EtapaActual", "")).strip()
        es_aerea = es_aereo(fila.get(COL_VIA, ""))
        clave = clave_fila(contexto, categoria, bl or "sin_bl", fila.get("FilaSheet", ""))
        if cargos is not None:
            _tarjeta_rastreador(fila, clave, bl, categoria, es_aerea, cargos.get(clave_bl(bl)), es_admin)
            continue
        alerta = str(fila.get("Alerta", "") or "").strip()
        # Con dos filas del mismo BL es fácil trabajar sobre la equivocada y creer
        # que la app "no guardó". El número de fila del Sheet lo desambigua.
        marca_dup = (f'<span class="badge" style="background:#7C3AED;">⧉ BL repetido · '
                     f'fila {esc(fila.get("FilaSheet", "?"))}</span>'
                     if fila.get("BLRepetido") else "")
        raro = str(fila.get("FlujoRaro", "") or "").strip()
        cliente = str(fila.get(COL_CLIENTE_STOCK, "") or "").strip()

        lado = f'<span class="flujo-desc">{esc(categoria)}</span>'
        diagrama = html_flujo(fechas_flujo_de_fila(fila), etapa, es_aerea=es_aerea)

        st.markdown(
            f'<div class="flujo-cabeza"><div><span class="flujo-bl">{esc(bl) if bl else "(sin BL)"} '
            f'{marca_dup}</span>'
            f'<div class="flujo-que">{esc(fila[COL_DESC]) or "—"}</div>'
            f'<div class="flujo-cli"><b>Cliente:</b> {esc(cliente) if cliente else "—"}</div></div>'
            f'{lado}</div>'
            + diagrama
            + html_contadores(fila)
            + (f'<div class="alerta-fila" style="color:#B45309;font-weight:600;">⚠ {esc(alerta)}</div>'
               if alerta else "")
            + (f'<div class="alerta-fila" style="color:#991B1B;font-weight:600;">⚠ Fechas fuera de '
               f'orden: {esc(raro)} Los contadores de este embarque no son confiables.</div>'
               if raro else ""),
            unsafe_allow_html=True,
        )

        if es_admin and bl:
            declarado = _lleno(fila.get("F_Declaracion"))
            if not declarado:
                _paso_declaracion(fila, clave, bl, categoria)
            else:
                _paso_almacen(fila, clave, bl, categoria)
            _panel_correccion(fila, clave, bl, categoria, declarado, es_aerea)
        st.divider()

    if len(orden) > TOPE_PROCESO:
        etiqueta = (f"Mostrar los {len(orden) - TOPE_PROCESO} restantes" if not ver_todos
                    else f"Mostrar solo los {TOPE_PROCESO} más urgentes")
        if st.button(etiqueta, key=f"btn_{clave_ver}", width="stretch"):
            st.session_state[clave_ver] = not ver_todos
            rerun_fragmento()


def _panel_confirmacion(df: pd.DataFrame, tab_key: str):
    """El ETA vencido no dice si la mercancía llegó, solo que la fecha pasó.
    Este panel hace la pregunta directa —¿llegó, sí o no?— y con la respuesta el
    embarque entra al flujo (SI) o queda registrado como retrasado (NO).

    Confirmar con SI toma el ETA de la fila como fecha de llegada: no hay que
    teclear la fecha dos veces. Si la carga llegó un día distinto al ETA, hay
    que corregir el ETA primero desde 'Editar' — por eso no hay un selector de
    fecha aquí que pudiera contradecir al Sheet."""
    tiene_etapa = df["EtapaActual"].astype(str).str.strip().ne("")
    pendientes = df[(df["EstadoTexto"] == EST_PUERTO) & ~tiene_etapa]
    retrasados = df[(df["EstadoTexto"] == EST_RETRASADO) & ~tiene_etapa]
    if pendientes.empty and retrasados.empty:
        return

    TOPE = 12
    # v5.63: con más de 12 pendientes, el resto no tenía forma de confirmarse desde aquí: el aviso mandaba a
    # filtrar por estado, pero ese filtro recorta la lista de abajo, no este panel.
    clave_todos = f"conf_todos_{_slug_css(tab_key)}"
    tope_pend = len(pendientes) if st.session_state.get(clave_todos) else TOPE
    if not pendientes.empty:
        st.markdown(
            f'<div class="conf-titulo">¿Llegó a Puerto/Aeropuerto? · {len(pendientes)} '
            f'embarque(s) con la fecha vencida</div>',
            unsafe_allow_html=True,
        )
        st.caption("Al confirmar, el ETA de la fila queda como fecha de llegada. Si llegó otro día, "
                   "corrige el ETA en 'Editar' antes de confirmar.")

    def _fila_confirmacion(r, ya_retrasado: bool):
        bl = str(r[COL_BL]).strip()
        categoria = r["Categoria"]
        etiqueta = texto_estado(r["EstadoTexto"], r["DiasRel"], r.get("Categoria", ""))
        if r["EstadoTexto"] == EST_PUERTO and r["DiasRel"] is not None:
            # Aquí no hay alerta al lado: se dicen los días del ETA vencido en vez de "En Puerto".
            etiqueta = f"ETA vencido hace {texto_dias(r['DiasRel'])} · sin confirmar"
        color = STATUS_COLOR.get(r["EstadoTexto"], "#6B7280")
        c1, c2, c3 = st.columns([3.2, 1.3, 1.5])
        c1.markdown(
            f'<div class="conf-fila"><span class="conf-bl">{esc(bl or "(sin BL)")}</span>'
            f'<span class="conf-desc">{esc(r[COL_DESC])} · {esc(categoria)}</span>'
            f'<span class="badge" style="background:{color};">{esc(etiqueta)}</span></div>',
            unsafe_allow_html=True,
        )
        if not bl:
            c2.caption("Sin BL: no se puede gestionar")
            return
        clave = clave_fila(tab_key, categoria, bl, r.get("FilaSheet", ""))
        es_aerea = es_aereo(r.get(COL_VIA, ""))
        texto_si = "Sí, llegó al aeropuerto" if es_aerea else "Sí, llegó a puerto"
        if c2.button(texto_si, key=f"si_llego_{clave}", type="primary", width="stretch"):
            ok, mensaje = confirmar_llegada(bl, categoria, fila_sugerida=r.get("FilaSheet"),
                                            sello_esperado=r.get(COL_ACTUALIZACION))
            if ok:
                registrar_log("Llegada confirmada", bl, categoria, f"ETA {r[COL_ETA]}")
                invalidar_caches()
                st.rerun()
            else:
                st.error(mensaje)
                st.caption("Marca '¿Llegó? SI/NO', ya sea corrigiendo esa celda en la pestaña "
                          f"'{categoria}' del Sheet, o actualizando los datos y repitiendo la "
                          "acción aquí en la aplicación.")
        if ya_retrasado:
            c3.button("Sigue retrasado", key=f"sigue_{clave}", width="stretch", disabled=True)
            c3.caption("Actualiza el ETA en Editar")
        elif c3.button("No, está retrasado", key=f"no_llego_{clave}", width="stretch"):
            ok, mensaje = marcar_no_llego(bl, categoria, fila_sugerida=r.get("FilaSheet"),
                                          sello_esperado=r.get(COL_ACTUALIZACION))
            if ok:
                registrar_log("Marcado como retrasado", bl, categoria, f"ETA {r[COL_ETA]}")
                invalidar_caches()
                st.rerun()
            else:
                st.error(mensaje)
                st.caption("Marca '¿Llegó? SI/NO', ya sea corrigiendo esa celda en la pestaña "
                          f"'{categoria}' del Sheet, o actualizando los datos y repitiendo la "
                          "acción aquí en la aplicación.")

    for _, r in pendientes.head(tope_pend).iterrows():
        _fila_confirmacion(r, False)
    if len(pendientes) > TOPE:
        abierto = tope_pend > TOPE
        if st.button(f"Mostrar solo {TOPE}" if abierto else f"Mostrar los {len(pendientes) - TOPE} restantes",
                     key=f"btn_{clave_todos}", width="stretch"):
            st.session_state[clave_todos] = not abierto
            rerun_fragmento()

    if not retrasados.empty:
        st.markdown(
            f'<div class="conf-titulo" style="margin-top:14px;">Ya verificados como retrasados · {len(retrasados)}</div>',
            unsafe_allow_html=True,
        )
        for _, r in retrasados.head(TOPE).iterrows():
            _fila_confirmacion(r, True)
        if len(retrasados) > TOPE:
            st.caption(f"…y {len(retrasados) - TOPE} más.")
    st.write("")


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


@st.fragment
def _render_categoria(df: pd.DataFrame, rol: str, tab_key: str, recibidas_mes: int):
    if df.empty:
        st.info("No hay embarques en tránsito en esta categoría.")
        return

    conteo = df["EstadoTexto"].value_counts().to_dict()
    proximos_n = conteo.get(EST_PROXIMO, 0)
    # "Por confirmar llegada" cuenta solo lo que de verdad falta por responder,
    # no todo lo que tiene el ETA vencido: un embarque con ETA vencido que ya
    # entró al flujo no está pendiente de nada.
    etapa_col = df["EtapaActual"].astype(str).str.strip()
    en_puerto_n = int(((df["EstadoTexto"] == EST_PUERTO) & (etapa_col == "")).sum())
    sin_fecha_n = conteo.get(EST_SIN_FECHA, 0)

    valores = [v for v in df.get("ValorNum", []) if es_numero(v)]
    valor_total = sum(valores) if valores else None
    valor_puerto = sum(v for v, e, et in zip(df.get("ValorNum", []), df["EstadoTexto"], etapa_col)
                       if es_numero(v) and e == EST_PUERTO and et == "") if valores else None

    resumen = _resumen_ejecutivo(df, recibidas_mes)
    if resumen:
        st.markdown(resumen, unsafe_allow_html=True)

    # -------------------- KPIs --------------------
    kpis = [
        ("Total en tránsito", len(df), COLOR_TOTAL, "Todos", "total"),
        (f"Próximos {UMBRAL_PROXIMO} días", proximos_n, STATUS_COLOR[EST_PROXIMO], EST_PROXIMO, "proximos"),
        ("Por confirmar llegada", en_puerto_n, STATUS_COLOR[EST_PUERTO], EST_PUERTO, "enpuerto"),
        (f"Recibidas en {MESES_ES[hoy_rd().month]}", recibidas_mes, COLOR_RECIBIDAS_MES, "__historico__", "recibidas"),
    ]
    # OJO con la clave del contenedor: Streamlit la usa TAL CUAL como clase CSS
    # (st-key-<clave>). Con espacios o acentos el selector no engancha, por eso
    # se construye con un slug ASCII.
    clave = _slug_css(tab_key)
    estado_activo = st.session_state.get(f"estado_{tab_key}", "Todos")
    estilos = "".join(
        f".st-key-kpi_{clave}_{slug} button {{"
        f"background:{color} !important; color:#fff !important; border:none !important;"
        f"border-radius:14px !important; width:100% !important; min-height:92px !important;"
        f"text-align:center !important; padding:14px 10px !important;"
        f"box-shadow:0 2px 8px rgba(17,24,39,0.12) !important; transition:filter .15s ease;"
        # Tarjeta del filtro vigente: borde oscuro, para que se vea qué está recortando la lista.
        f"{'outline:4px solid #111827 !important; outline-offset:2px !important;' if filtro == estado_activo and filtro != 'Todos' else ''}}} "
        f".st-key-kpi_{clave}_{slug} button > div {{"
        f"display:flex !important; flex-direction:column !important; align-items:center !important;"
        f"justify-content:center !important; width:100% !important;}} "
        f".st-key-kpi_{clave}_{slug} button p {{margin:0 !important; color:#fff !important;"
        f"text-align:center !important; width:100% !important;}} "
        f".st-key-kpi_{clave}_{slug} button p:first-of-type {{"
        f"font-size:0.68rem !important; font-weight:700 !important; letter-spacing:0.05em !important;"
        f"opacity:0.92 !important; line-height:1.2 !important;}} "
        f".st-key-kpi_{clave}_{slug} button p:last-of-type {{"
        f"font-size:1.9rem !important; font-weight:800 !important; line-height:1.05 !important;"
        f"margin-top:6px !important;}} "
        f".st-key-kpi_{clave}_{slug} button:hover {{filter:brightness(0.93); color:#fff !important;}} "
        f".st-key-kpi_{clave}_{slug} button:focus {{color:#fff !important;"
        f"box-shadow:0 0 0 3px rgba(17,24,39,0.15) !important;}}"
        for _, _, color, filtro, slug in kpis
    )
    st.markdown(f"<style>{estilos}</style>", unsafe_allow_html=True)

    # El contenedor con clave permite que el CSS los ponga en rejilla de 2 en celular.
    with st.container(key=f"kpirow_{clave}"):
        cols = st.columns(len(kpis))
        for col, (label, valor, color, filtro, slug) in zip(cols, kpis):
            with col:
                with st.container(key=f"kpi_{clave}_{slug}"):
                    if st.button(f"{label.upper()}\n\n{valor}", key=f"btn_{clave}_{slug}", width="stretch"):
                        if filtro == "__historico__":
                            st.session_state["seccion"] = "Histórico"
                            st.rerun()
                        # Pulsar otra vez la tarjeta vigente quita el filtro.
                        st.session_state[f"estado_{tab_key}"] = "Todos" if filtro == estado_activo else filtro
                        rerun_fragmento()

    # -------------------- Valor en tránsito (solo si el Sheet lo trae) --------------------
    if valor_total:
        v1, v2 = st.columns(2)
        v1.markdown(
            tarjeta_kpi("Valor en tránsito", formato_dinero(valor_total), "#0C447C",
                        f"{len(valores)} de {len(df)} embarque(s) con valor declarado"),
            unsafe_allow_html=True,
        )
        v2.markdown(
            tarjeta_kpi("Valor detenido en puerto", formato_dinero(valor_puerto or 0), "#B45309",
                        "mercancía llegada y sin confirmar recepción"),
            unsafe_allow_html=True,
        )
        st.write("")

    st.write("")
    if rol == "admin":
        _panel_confirmacion(df, tab_key)
        if sin_fecha_n:
            st.warning(
                f"{sin_fecha_n} embarque(s) tienen un ETA que la app no puede interpretar y quedan fuera de "
                "los conteos por fecha. Revísalos en Herramientas → Normalizar fechas."
            )

    # -------------------- GRÁFICOS --------------------
    with st.container():
        st.markdown('<div class="solo-pantalla">', unsafe_allow_html=True)
        g1, g2 = st.columns([1.5, 1])
        with g1:
            st.caption("Llegadas previstas")
            grafico_linea_tiempo(df, tab_key)
        with g2:
            st.caption("Origen")
            grafico_paises(df, tab_key)
        st.markdown("</div>", unsafe_allow_html=True)

    # -------------------- EN PROCESO EN PUERTO --------------------
    # Se lee el filtro de Estado ANTES de que el selectbox se instancie más
    # abajo: el valor ya vive en session_state desde el render anterior (o
    # desde que un botón de KPI lo puso ahí), así que no hace falta esperar a
    # dibujar el selector para saber qué está activo.
    #
    # Esta sección es, por definición, sobre lo que está EN PUERTO — no debe
    # aparecer primero por defecto, ni con "Todos": solo cuando el usuario
    # pide puntualmente ver ese estado con el filtro de abajo.
    estado_filtro_actual = st.session_state.get(f"estado_{tab_key}", "Todos")
    # Solo se muestra cuando el filtro dice EXPLÍCITAMENTE "En Puerto" — ni
    # siquiera con "Todos" (el estado por defecto). Así nunca aparece primero
    # a menos que el usuario haya pedido puntualmente ver eso.
    mostrar_en_proceso = estado_filtro_actual == EST_PUERTO
    en_proceso = _en_proceso(df)
    if mostrar_en_proceso and not en_proceso.empty:
        st.markdown("**En proceso en puerto**")
        st.markdown(html_chips(en_proceso["EtapaActual"].value_counts().to_dict()), unsafe_allow_html=True)
        html_atraso_puerto(en_proceso, contexto=tab_key)
        _panel_en_proceso(en_proceso, rol, contexto=tab_key)

    st.divider()

    # -------------------- FILTROS --------------------
    # Todos los controles de filtro (incluido el Mes ETA, también en la vista
    # "Todos") viven DENTRO de este fragmento: antes el de Todos estaba fuera y
    # esta lista lo leía por session_state a través del límite del fragmento.
    paises = ["Todos"] + sorted({p for p in df[COL_PAIS] if str(p).strip()})
    # "Retrasado" ya no se ofrece como filtro (v5.0). El estado se sigue
    # calculando y se ve en cada fila; solo salió de este desplegable.
    estados = ["Todos"] + [e for e in STATUS_ORDER if e != EST_RETRASADO]

    # Las OPCIONES de Mes y Empresa salen de todo lo que hay en esta vista (no
    # cambian al filtrar, para que la opción elegida nunca desaparezca); lo que
    # sí cambia son los CONTEOS de cada opción, más abajo.
    existentes_mes = set(df["MesETA"])
    meses_presentes = sorted(k for k in existentes_mes if k != "sin_eta")
    mes_opciones = ["Todos"] + meses_presentes + (["sin_eta"] if "sin_eta" in existentes_mes else [])

    existentes_emp = set(df["EmpresaTransito"]) if "EmpresaTransito" in df.columns else set()
    empresas_orden = [e for e in EMPRESAS_PAGO if e in existentes_emp]
    empresas_orden += sorted(e for e in existentes_emp if e not in EMPRESAS_PAGO and e != EMPRESA_SIN_ASIGNAR)
    if EMPRESA_SIN_ASIGNAR in existentes_emp:
        empresas_orden.append(EMPRESA_SIN_ASIGNAR)
    empresa_opciones = ["Todas"] + empresas_orden

    # Un valor que quedó guardado en la sesión pero ya no es una opción (el mes
    # se vació tras un refresco, o es un orden/estado que ya no existe) se
    # descarta: si no, el selectbox falla o muestra algo distinto a lo filtrado.
    # (Mes ETA y Empresa no van aquí: su valor se valida con valor_previo, más abajo.)
    if st.session_state.get(f"estado_{tab_key}", "Todos") not in estados:
        st.session_state.pop(f"estado_{tab_key}", None)

    f1, f2 = st.columns([2, 1])
    busqueda = f1.text_input("Buscar", key=f"busca_{tab_key}",
                             placeholder="BL, descripción, modelo, OC, cliente…", label_visibility="collapsed")
    pais_sel = f2.selectbox("País", paises, key=f"pais_{tab_key}", label_visibility="collapsed")
    # El Estado ya no tiene desplegable (v5.8): lo fijan las tarjetas-botón de
    # arriba y vive en session_state; "Limpiar filtros" lo reinicia.
    estado_sel = st.session_state.get(f"estado_{tab_key}", "Todos")

    # Conteos dinámicos: cada número de Mes ETA y de Empresa dice cuántos
    # embarques quedarían AL ELEGIR esa opción, con los DEMÁS filtros ya
    # aplicados (búsqueda, país, estado y el otro de los dos). Así, con "oct 2026"
    # elegido, Empresa reparte esos 19 entre las empresas; y al revés. La
    # selección vigente de Mes/Empresa se lee de session_state porque estos dos
    # widgets todavía no se dibujaron en esta pasada.
    mes_vigente = valor_previo(f"mes_eta_{tab_key}", mes_opciones, "Todos")
    empresa_vigente = valor_previo(f"empresa_{tab_key}", empresa_opciones, "Todas")

    def _recortar(excluir: str) -> pd.DataFrame:
        d = df
        if pais_sel != "Todos":
            d = d[d[COL_PAIS] == pais_sel]
        if estado_sel != "Todos":
            d = d[d["EstadoTexto"] == estado_sel]
        if busqueda and busqueda.strip():
            d = d[d["Buscar"].str.contains(_norm(busqueda), regex=False, na=False)]
        if excluir != "mes" and mes_vigente != "Todos":
            d = d[d["MesETA"] == mes_vigente]
        if excluir != "empresa" and empresa_vigente != "Todas" and "EmpresaTransito" in d.columns:
            d = d[d["EmpresaTransito"] == empresa_vigente]
        return d

    base_mes = _recortar("mes")
    conteo_mes = base_mes["MesETA"].value_counts().to_dict()
    base_emp = _recortar("empresa")
    conteo_emp = base_emp["EmpresaTransito"].value_counts().to_dict() if "EmpresaTransito" in base_emp.columns else {}

    f4, f5, f7 = st.columns([1, 1, 1])
    # selectbox_sincronizado: estas etiquetas llevan conteos que cambian con los demás
    # filtros y, con clave fija, el navegador dejaba el texto viejo ('Todos · 10' con
    # 0 embarques). Ver DECISIONS.md, punto 25.
    with f4:
        mes_sel = selectbox_sincronizado(
            "Llegada por Mes", mes_opciones, f"mes_eta_{tab_key}",
            lambda k: (f"Todos · {len(base_mes)}" if k == "Todos"
                       else f"{_etiqueta_mes_eta(k)} · {conteo_mes.get(k, 0)}"),
            mes_vigente)
    with f5:
        empresa_sel = selectbox_sincronizado(
            "Empresa", empresa_opciones, f"empresa_{tab_key}",
            lambda e: (f"Todas · {len(base_emp)}" if e == "Todas" else f"{e} · {conteo_emp.get(e, 0)}"),
            empresa_vigente)
    with f7:
        st.write("")
        st.write("")
        if st.button("Limpiar filtros", key=f"limpiar_{tab_key}", width="stretch"):
            for k in (f"busca_{tab_key}", f"pais_{tab_key}", f"estado_{tab_key}"):
                st.session_state.pop(k, None)
            limpiar_filtro(f"mes_eta_{tab_key}")
            limpiar_filtro(f"empresa_{tab_key}")
            rerun_fragmento()

    filtrado = df
    activos_txt = []
    if pais_sel != "Todos":
        filtrado = filtrado[filtrado[COL_PAIS] == pais_sel]
        activos_txt.append(f"país: {pais_sel}")
    if estado_sel != "Todos":
        filtrado = filtrado[filtrado["EstadoTexto"] == estado_sel]
        activos_txt.append(f"estado: {ETIQUETA_POR_CONFIRMAR if estado_sel == EST_PUERTO else estado_sel}")
    if mes_sel != "Todos":
        filtrado = filtrado[filtrado["MesETA"] == mes_sel]
        activos_txt.append(f"mes ETA: {_etiqueta_mes_eta(mes_sel)}")
    if empresa_sel != "Todas":
        filtrado = filtrado[filtrado["EmpresaTransito"] == empresa_sel]
        activos_txt.append(f"empresa: {empresa_sel}")
    if busqueda and busqueda.strip():
        filtrado = filtrado[filtrado["Buscar"].str.contains(_norm(busqueda), regex=False, na=False)]
        activos_txt.append(f"búsqueda: {busqueda.strip()}")
    filtrado = ordenar_vista(filtrado, "ETA más próximo")

    resumen_valor = ""
    if valor_total:
        parcial = sum(v for v in filtrado.get("ValorNum", []) if es_numero(v))
        if parcial:
            resumen_valor = f" · {formato_dinero(parcial)}"
    # Lista los filtros que están recortando la lista: así un Estado o un País
    # que quedó puesto de antes no pasa desapercibido cuando "faltan" embarques.
    detalle_filtros = f" · filtros activos → {'; '.join(activos_txt)}" if activos_txt else ""
    st.caption(f"Mostrando {len(filtrado)} de {len(df)} embarque(s){resumen_valor}{detalle_filtros}")

    render_lista(filtrado)

    # -------------------- EXPORTAR Y VER DETALLE --------------------
    e1, e2 = st.columns([1, 2])
    with e1:
        st.download_button(
            "Descargar esta vista",
            data=lambda: _df_a_excel(tabla_exportable(filtrado), f"{tab_key}"[:28] or "Vista"),
            on_click="ignore",
            file_name=f"embarques_{_slug_css(tab_key)}_{hoy_rd().isoformat()}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key=f"dl_vista_{tab_key}",
            width="stretch",
        )

    if not filtrado.empty:
        with st.expander("Ver ficha completa de un embarque", expanded=False):
            opciones_det = _etiquetas_desambiguadas(filtrado, con_categoria=False, largo_desc=40)
            elegido = st.selectbox("Embarque", opciones_det, key=f"detalle_{tab_key}",
                                   label_visibility="collapsed")
            _ficha_embarque(filtrado.iloc[opciones_det.index(elegido)])

    # -------------------- ACCIONES DE ADMIN --------------------
    if rol == "admin":
        st.write("")
        with st.expander("Acciones sobre un embarque", expanded=False):
            _panel_acciones(filtrado, tab_key)


def _panel_acciones(df: pd.DataFrame, tab_key: str):
    """Un selector y tres botones, en vez de una lista infinita de botones fila
    por fila (que con 50 embarques hacía la página inusable)."""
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
    etapa = str(fila.get("EtapaActual", "")).strip()
    clave = clave_fila("acc", tab_key, bl, n_fila)

    if etapa:
        st.markdown(html_flujo(fechas_flujo_de_fila(fila), etapa,
                               es_aerea=es_aereo(fila.get(COL_VIA, ""))) + html_contadores(fila),
                    unsafe_allow_html=True)
    elif fila["EstadoTexto"] in (EST_PUERTO, EST_RETRASADO):
        texto = "'Sí, llegó al aeropuerto'" if es_aereo(fila.get(COL_VIA, "")) else "'Sí, llegó a puerto'"
        st.caption(f"Llegada sin confirmar todavía — usa {texto} en la sección de confirmación, arriba.")
    st.write("")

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
        bl_pend, cat_pend, fila_pend, sello_pend = pendiente
        st.warning(f"¿Eliminar definitivamente el BL {bl_pend} (fila {fila_pend} de {cat_pend})? "
                   "No se puede deshacer. Si el embarque llegó, confirma la recepción en almacén para "
                   "conservarlo en el histórico.")
        d1, d2, _ = st.columns([1, 1, 3])
        if d1.button("Sí, eliminar", key=f"si_del_{tab_key}", type="primary"):
            ok, mensaje = eliminar_embarque(bl_pend, cat_pend, fila_sugerida=fila_pend, sello_esperado=sello_pend)
            st.session_state.pop(f"confirmar_del_{tab_key}", None)
            if ok:
                registrar_log("Eliminado", bl_pend, cat_pend, f"fila {fila_pend}")
                invalidar_caches()
                st.rerun()
            else:
                st.error(mensaje)
        if d2.button("Cancelar", key=f"no_del_{tab_key}"):
            st.session_state.pop(f"confirmar_del_{tab_key}", None)
            rerun_fragmento()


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
    recibidas_mes = contar_recibidas_mes(datos["historico"])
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
    if not en_proceso_df.empty:
        opciones.append(VISTA_EN_PROCESO_PUERTO)
    conteos = df_transito["Categoria"].value_counts().to_dict()
    etiquetas = {
        c: (f"{c} · {len(df_transito)}" if c == "Todos"
            else f"{c} · {len(en_proceso_df)}" if c == VISTA_EN_PROCESO_PUERTO
            else f"{c} · {conteos.get(c, 0)}")
        for c in opciones
    }
    seleccion = selector_horizontal(
        "Categoría", opciones, key="categoria_activa", formato=lambda c: etiquetas.get(c, c),
    )

    # Una confirmación de eliminación abierta en otra categoría no debe
    # sobrevivir al cambio: solo se pierde una confirmación abandonada.
    for k in [k for k in st.session_state
              if k.startswith("confirmar_del_") and k != f"confirmar_del_{seleccion}"]:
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
            # Filtros de la vista: Empresa manda y Categoría la sigue. Las opciones de Empresa
            # salen de todo lo que hay en puerto; las de Categoría, solo de lo que tiene la
            # Empresa elegida (así nunca ofrece una categoría vacía). Si al cambiar de Empresa
            # la Categoría elegida ya no existe en ella, vuelve a «Todas». Los conteos de cada
            # selector: Empresa siempre cuenta el total de lo que hay en puerto (así 'Todas · 13'
            # no se vuelve 'Todas · 1' al elegir una categoría y no parece un error) y Categoría
            # cuenta dentro de la Empresa elegida. Lo que se ve filtrado lo dicen la línea
            # «Mostrando N de M» y los botones Todos · N.
            # selectbox_sincronizado: las etiquetas llevan conteos que cambian y, con clave
            # fija, el navegador dejaba el texto viejo ('Todas · 13' con 8 filas); además
            # conserva el valor tras ↻ Actualizar (que hace st.rerun() antes de dibujarlos).
            existentes_emp = set(en_proceso_df["EmpresaTransito"]) if "EmpresaTransito" in en_proceso_df.columns else set()
            emp_puerto = [e for e in EMPRESAS_PAGO if e in existentes_emp]
            emp_puerto += sorted(e for e in existentes_emp if e not in EMPRESAS_PAGO and e != EMPRESA_SIN_ASIGNAR)
            if EMPRESA_SIN_ASIGNAR in existentes_emp:
                emp_puerto.append(EMPRESA_SIN_ASIGNAR)
            opciones_emp = ["Todas"] + emp_puerto
            emp_vigente = valor_previo("puerto_empresa", opciones_emp, "Todas")

            de_la_empresa = (en_proceso_df if emp_vigente == "Todas" or "EmpresaTransito" not in en_proceso_df.columns
                             else en_proceso_df[en_proceso_df["EmpresaTransito"] == emp_vigente])
            existentes_cat = set(de_la_empresa["Categoria"])
            cats_puerto = [c for c in CATEGORIAS if c in existentes_cat]
            cats_puerto += sorted(c for c in existentes_cat if c not in CATEGORIAS)
            opciones_cat = ["Todas"] + cats_puerto
            cat_vigente = valor_previo("puerto_categoria", opciones_cat, "Todas")

            def _recorte_puerto(cat, emp):
                d = en_proceso_df
                if cat != "Todas":
                    d = d[d["Categoria"] == cat]
                if emp != "Todas" and "EmpresaTransito" in d.columns:
                    d = d[d["EmpresaTransito"] == emp]
                return d

            base_cat = _recorte_puerto("Todas", emp_vigente)    # conteos de Categoría: con Empresa aplicada
            base_emp = en_proceso_df                             # conteos de Empresa: SIEMPRE el total (Empresa manda)
            conteo_cat = base_cat["Categoria"].value_counts().to_dict()
            conteo_emp = (base_emp["EmpresaTransito"].value_counts().to_dict()
                          if "EmpresaTransito" in base_emp.columns else {})

            # Empresa primero y Categoría al lado, del mismo tamaño y a la izquierda; la
            # tercera columna queda vacía a propósito para que no se estiren.
            fe, fc, _resto = st.columns([1, 1, 2])
            with fe:
                emp_sel = selectbox_sincronizado(
                    "Empresa", opciones_emp, "puerto_empresa",
                    lambda e: (f"Todas · {len(base_emp)}" if e == "Todas" else f"{e} · {conteo_emp.get(e, 0)}"),
                    emp_vigente)
            with fc:
                cat_sel = selectbox_sincronizado(
                    "Categoría", opciones_cat, "puerto_categoria",
                    lambda c: (f"Todas · {len(base_cat)}" if c == "Todas" else f"{c} · {conteo_cat.get(c, 0)}"),
                    cat_vigente)
            vista_puerto = _recorte_puerto(cat_sel, emp_sel)
            if vista_puerto.empty:
                st.info("No hay embarques en puerto/aeropuerto con esa combinación de Categoría y Empresa.")
                return
            if emp_sel != "Todas" or cat_sel != "Todas":
                filtros_txt = " · ".join(t for t in (f"Empresa: {emp_sel}" if emp_sel != "Todas" else "",
                                                     f"Categoría: {cat_sel}" if cat_sel != "Todas" else "") if t)
                st.caption(f"Mostrando {len(vista_puerto)} de {len(en_proceso_df)} en puerto/aeropuerto · {filtros_txt}")
            st.markdown(html_chips(vista_puerto["EtapaActual"].value_counts().to_dict()),
                        unsafe_allow_html=True)
            html_atraso_puerto(vista_puerto, contexto=VISTA_EN_PROCESO_PUERTO)
            st.divider()
            # El rol "compras" no ve Estatus de Pago: conserva el diagrama de siempre.
            cargos = None
            if rol != "compras":
                cargos, aviso_cargos = tz.leer_cargos(datos, vista_puerto[COL_BL])
                if aviso_cargos:
                    st.caption(aviso_cargos)
            _panel_en_proceso(vista_puerto, rol, contexto=VISTA_EN_PROCESO_PUERTO, cargos=cargos)
            return

        sub = df_transito if seleccion == "Todos" else df_transito[df_transito["Categoria"] == seleccion]
        _render_categoria(sub, rol, seleccion, recibidas_mes)
